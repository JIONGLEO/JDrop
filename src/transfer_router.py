# -*- coding: utf-8 -*-
"""transfer_router —— V4.9 统一传输路由（规范 §5 / §6 / §10.3）。

六路径复用现有引擎，不另起传输栈：
- 原生→原生：SenderEngine 直传（保留）；
- 网页→原生：上传暂存后由网关 SenderEngine 发起原生发送；
- 原生→网页：网关暂存 + 会话发件箱领取；
- 网页→网页（同网关）：暂存 + 领取；
- 网页→网页（跨网关）：网关间流式中继（gateway_link）；
- 多目标：逐目标子任务，独立授权 / 状态 / 取消 / 失败。

暂存按任务隔离、引用计数、配额预检、过期 / 取消清理、流式摘要，
禁止整文件入内存。上传至网关 ≠ 接收完成：网页目标仅在下载成功确认后标记完成。

署名：小囧同学
"""
from __future__ import annotations

import os
import shutil
import threading
import time
import uuid
from pathlib import Path

import lan_core as core

STAGING_DIR = core.user_data.data_dir() / "staging"
TRANSFERS_PATH = core.user_data.data_dir() / "lan_drop_transfers.json"
STAGING_TTL = 24 * 3600          # 暂存最长保留 24 小时
TERMINAL = ("完成", "拒绝", "失败", "取消")


class TransferRouter:
    def __init__(self, ctx):
        self.ctx = ctx
        self.lock = threading.RLock()
        self.transfers: dict = core.load_json(TRANSFERS_PATH, {})
        if not isinstance(self.transfers, dict):
            self.transfers = {}
        STAGING_DIR.mkdir(parents=True, exist_ok=True)
        self._stop = threading.Event()
        threading.Thread(target=self._sweep_loop, daemon=True).start()

    # ---------------- 基础 ----------------
    def _persist(self):
        core.save_json_atomic(TRANSFERS_PATH, self.transfers)

    def get(self, tid: str) -> dict | None:
        with self.lock:
            return self.transfers.get(tid)

    def _dir(self, tid: str) -> Path:
        return STAGING_DIR / tid

    def create(self, sender_id: str, sender_kind: str, files: list,
               targets: list, tid: str = "") -> dict:
        """files: [{name,size,sha256,path?}]；targets: [device_id]。"""
        with self.lock:
            tid = tid or uuid.uuid4().hex
            if tid in self.transfers:      # 幂等：重试不重建
                return self.transfers[tid]
            total = sum(int(f.get("size", 0)) for f in files)
            ok, _code, msg, _extra = self.ctx.quota.reserve("rt:" + tid, total)
            if not ok:
                return {"error": msg or "配额不足", "transfer_id": tid}
            sub = {}
            for t in targets:
                sub[t] = {"state": "排队", "msg": "", "task_id": "",
                          "outbox_ids": [], "fetched": [], "updated": time.time()}
            tr = {"transfer_id": tid, "sender_id": sender_id,
                  "sender_kind": sender_kind, "files": files,
                  "targets": sub, "created": time.time(),
                  "state": "排队", "quota": total}
            self.transfers[tid] = tr
            self._persist()
            return tr

    def ingest_file(self, tid: str, name: str, src: Path, sha: str, size: int) -> Path:
        """暂存手机上传 / 接收文件。V4.13.4：.part（share_dir）与暂存目录同在
        用户数据盘——优先 os.replace 改名秒移（原实现整文件拷贝，一个 4 GB
        视频要多读多写 8 GB），跨盘才回退为流式拷贝。"""
        d = self._dir(tid)
        d.mkdir(parents=True, exist_ok=True)
        dst = d / core.sanitize_received_name(name)[1]
        if dst.exists():
            dst = d / f"{uuid.uuid4().hex[:6]}_{dst.name}"
        try:
            os.replace(src, dst)
        except OSError:
            with open(src, "rb") as fi, open(dst, "wb") as fo:
                shutil.copyfileobj(fi, fo, 4 * 1024 * 1024)
        return dst

    # ---------------- 路由分发 ----------------
    def dispatch(self, tid: str):
        """V4.9.6 重构：锁内只做状态抢占（"分发中"防并发重复分发），
        网络中继 / 磁盘拷贝 / push_files 全部移出全局锁——一个慢网关
        不再阻塞状态轮询、TTL 巡检与其他任务的分发（队头阻塞修复）。"""
        with self.lock:
            tr = self.transfers.get(tid)
            if not tr:
                return
            jobs = []
            now = time.time()
            for target, sub in tr["targets"].items():
                if sub["state"] == "排队":
                    sub["state"] = "分发中"
                    sub["dispatch_at"] = now
                    jobs.append((target, sub))
            if jobs:
                self._persist()
        for target, sub in jobs:
            try:
                self._dispatch_one(tr, target, sub)
            except Exception as exc:
                core.log_crash("router_dispatch", exc)
                sub.update(state="失败", msg=f"分发异常：{exc.__class__.__name__}")
            self.ctx.event_queue.put({"type": "transfer_update", "transfer_id": tid})
        with self.lock:
            tr = self.transfers.get(tid)
            if tr:
                self._rollup(tr)
                self._persist()

    def _dispatch_one(self, tr: dict, target: str, sub: dict):
        ctx = self.ctx
        route = ctx.resolve_route(target)
        if route is None:
            sub.update(state="失败", msg="目标不可达：设备离线或路由失效")
            return
        paths = [f.get("path", "") for f in tr["files"] if f.get("path")]
        if route["kind"] == "native-local":
            # 网页 → 所属网关本机：暂存落盘到接收目录（等同_legacy 接收）
            share = Path(ctx.cfg["share_dir"])
            share.mkdir(parents=True, exist_ok=True)
            for f in tr["files"]:
                src = Path(f.get("path", ""))
                if not src.is_file():
                    sub.update(state="失败", msg="暂存文件缺失")
                    return
                # V5.3 / T-06：流式分块落盘 + 磁盘预检 + 可中断，
                # 取代整文件 shutil.copyfile 阻塞 dispatch 线程
                import net.cancel_registry as _creg
                _tok = _creg.CANCELS.get(tr["transfer_id"], create=True)
                try:
                    free = shutil.disk_usage(share).free
                    if int(f.get("size", 0)) > free:
                        sub.update(state="失败", msg="磁盘空间不足，无法暂存")
                        return
                except OSError:
                    pass
                dst = ctx.mobile._unique_dest(f["name"], share)
                try:
                    with open(src, "rb") as _rf, open(dst, "wb") as _wf:
                        while True:
                            if _tok.cancelled:
                                try:
                                    dst.unlink()
                                except OSError:
                                    pass
                                sub.update(state="取消", msg="已取消")
                                return
                            _b = _rf.read(4 * 1024 * 1024)
                            if not _b:
                                break
                            _wf.write(_b)
                except OSError as exc:
                    try:
                        if dst.exists():
                            dst.unlink()
                    except OSError:
                        pass
                    sub.update(state="失败", msg=f"暂存失败：{exc}")
                    return
                rid = uuid.uuid4().hex[:16]

                # V4.9.5：路径锁内写台账，防并发覆盖
                def _put(records, rid=rid, dst=dst, f=f):
                    records[rid] = {
                        "name": dst.name, "path": str(dst), "from": tr["sender_id"],
                        "sender_id": tr["sender_id"], "time": core.now_str(),
                        "size": f.get("size", 0), "unread": True,
                        "task_id": tr["transfer_id"]}
                core.update_json(core.RECV_RECORDS_PATH, {}, _put)
                ctx.event_queue.put({
                    "type": "received", "from": tr["sender_id"],
                    "from_id": tr["sender_id"], "name": dst.name,
                    "size": f.get("size", 0), "id": rid,
                    "task_id": tr["transfer_id"]})
            sub.update(state="完成", msg="已保存到本机接收目录")
            return
        if route["kind"] == "native":
            if not route.get("online"):
                sub.update(state="失败", msg="目标离线，未假装发送")
                return
            files = [dict(f, file_id=f.get("file_id") or uuid.uuid4().hex,
                          rel=f.get("rel") or f["name"],
                          done_bytes=0, status="排队") for f in tr["files"]]
            task = ctx.tasks.create_task("send", target, route["name"],
                                         route["ip"], route["port"], files, "")
            sub["task_id"] = task["task_id"]
            sub.update(state="传输中", msg="网关直传中")
            ctx.engine.start_task(task)
        elif route["kind"] == "web" and route["gateway_id"] == ctx.cfg["device_id"]:
            # V4.9.5：按 push 前后差集取 outbox_ids——旧实现按 path 匹配，
            # 同一文件先后发两次会串入其他任务的条目，子任务永远卡"待领取"
            before = {f["id"] for f in ctx.mobile.outbox(route["sid"])}
            ok, msg, _n = ctx.mobile.push_files(route["sid"], paths,
                                                transfer_id=tr["transfer_id"],
                                                target_device_id=target)
            if not ok:
                sub.update(state="失败", msg=msg)
                return
            ids = [f["id"] for f in ctx.mobile.outbox(route["sid"])
                   if f["id"] not in before]
            sub["outbox_ids"] = ids
            sub.update(state="待领取", msg="已上传网关，等待对方领取")
        elif route["kind"] == "web":
            fed = getattr(ctx, "federation", None)
            if fed is None:
                sub.update(state="失败", msg="跨网关服务未启用")
                return
            ok, msg = fed.relay_transfer(tr, target, route)
            sub.update(state="传输中" if ok else "失败", msg=msg)
        else:
            sub.update(state="失败", msg="未知目标类型")

    def _rollup(self, tr: dict):
        states = [s["state"] for s in tr["targets"].values()]
        if all(s == "完成" for s in states):
            tr["state"] = "完成"
        elif all(s in TERMINAL for s in states):
            tr["state"] = "失败" if any(s == "失败" for s in states) else states[0]
        elif any(s in ("传输中", "分发中") for s in states):
            tr["state"] = "传输中"
        elif any(s == "待领取" for s in states):
            tr["state"] = "待领取"
        else:
            tr["state"] = "排队"
        # V4.9.5：记录全终态时刻，清理留 60s 宽限（下载确认后立即删暂存
        # 会让手机断线续传 404）
        if all(s in TERMINAL for s in states) and "finished" not in tr:
            tr["finished"] = time.time()

    # ---------------- 状态 / 取消 ----------------
    def _settle_quota(self, tr: dict):
        """V4.9.7：终态结算——按完成目标占比 commit；改用 quota.settle 原子
        结算（预留存在才计入），崩溃重启不再重复计入当日累计。"""
        if tr.get("quota_settled"):
            return
        tr["quota_settled"] = True
        tid = tr["transfer_id"]
        subs = list(tr["targets"].values())
        done = sum(1 for s in subs if s["state"] == "完成")
        quota = int(tr.get("quota", 0))
        if done and subs:
            self.ctx.quota.settle("rt:" + tid, quota * done // len(subs))
        else:
            self.ctx.quota.release("rt:" + tid)

    def mark_fetched(self, tid: str, target: str, fid: str):
        with self.lock:
            tr = self.transfers.get(tid)
            if not tr:
                return
            sub = tr["targets"].get(target)
            if not sub:
                return
            if fid not in sub["fetched"]:
                sub["fetched"].append(fid)
            # V4.9.6：outbox_ids 为空时区分场景——待领取(网页直推)判失败
            # （push 异常返回空差集，文件从未交付）；跨网关中继的发起侧
            # 子任务无 outbox，ack 到达即完成
            done_now = False
            if sub.get("outbox_ids"):
                if set(sub["outbox_ids"]) <= set(sub["fetched"]):
                    sub.update(state="完成", msg="对方已下载确认")
                    done_now = True
            elif sub["state"] == "待领取":
                sub.update(state="失败", msg="发件箱条目缺失，未能交付")
            elif sub["state"] == "传输中":
                sub.update(state="完成", msg="对方已下载确认")
                done_now = True
            if done_now:
                # V4.9.7：全部确认即清发件箱条目——手机列表不再残留已领文件
                route = self.ctx.resolve_route(target)
                if route and route.get("sid"):
                    for oid in sub.get("outbox_ids", []):
                        try:
                            self.ctx.mobile.remove_outbox(route["sid"], oid)
                        except Exception:
                            pass
            self._rollup(tr)
            self._persist()
            origin = tr.get("origin_gateway", "")
        self.ctx.event_queue.put({"type": "transfer_update", "transfer_id": tid})
        # 跨网关：领取确认回传发起网关，状态端到端一致
        # V4.9.5：失败不再发后不管——记入待确认队列，由巡检补发
        fed = getattr(self.ctx, "federation", None)
        if origin and origin != self.ctx.cfg["device_id"] and fed is not None:
            ack = {"target": target, "fid": fid, "ts": time.time()}
            peer = self.ctx.discovery.get_peer(origin)
            sent = False
            if peer:
                try:
                    fed._post(origin, peer, "/api/gw/transfer_ack",
                              __import__("json").dumps(
                                  {"transfer_id": tid, "target": target,
                                   "fid": fid}).encode())
                    sent = True
                except Exception:
                    pass
            if not sent:
                with self.lock:
                    tr = self.transfers.get(tid)
                    if tr:
                        tr.setdefault("pending_acks", []).append(ack)
                        self._persist()

    def cancel(self, tid: str) -> bool:
        """V4.9.6：锁内只改状态，远端取消 / 发件箱清理移出全局锁。"""
        jobs = []   # (target, sub, task_id, outbox[(sid, fid)], remote(tr,target,route))
        with self.lock:
            tr = self.transfers.get(tid)
            if not tr:
                return False
            # V5.3 / C-03 + C-04：取消令牌先落定，通知所有在途中继
            try:
                import net.cancel_registry as _creg
                _creg.CANCELS.cancel(tid, "user_cancel")
            except Exception:
                pass
            for target, sub in tr["targets"].items():
                if sub["state"] in TERMINAL:
                    continue
                if sub.get("task_id"):
                    self.ctx.engine.request_cancel(sub["task_id"])  # 轻量，锁内安全
                route = self.ctx.resolve_route(target)
                if route and route.get("sid"):
                    jobs.append((target, sub, None,
                                 [(route["sid"], fid) for fid in sub.get("outbox_ids", [])],
                                 None))
                elif route and route["kind"] == "web":
                    jobs.append((target, sub, None, [], (tr, target, route)))
                elif route and route["kind"] == "native" and route.get("ip"):
                    jobs.append((target, sub, None, [], None))
                    # V5.3 / C-04：向原生对端发送双向取消通知
                    try:
                        import net.cancel_registry as _creg
                        threading.Thread(
                            target=_creg.cancel_remote,
                            args=(route["ip"], route["port"],
                                  {"task_id": sub.get("task_id", ""),
                                   "scope": "whole", "reason": "user_cancel"}),
                            daemon=True).start()
                    except Exception:
                        pass
                else:
                    jobs.append((target, sub, None, [], None))
                sub.update(state="取消", msg="已取消")
            tr["state"] = "取消"
            self._settle_quota(tr)
            self._persist()
        for target, sub, _t, outbox, remote in jobs:
            for sid, fid in outbox:
                try:
                    self.ctx.mobile.remove_outbox(sid, fid)
                except Exception:
                    pass
            if remote is not None:
                fed = getattr(self.ctx, "federation", None)
                if fed is not None:
                    try:
                        fed.cancel_remote(remote[0], remote[1], remote[2])
                    except Exception:
                        pass
        self._cleanup(tid)
        return True

    def _cleanup(self, tid: str):
        with self.lock:
            tr = self.transfers.get(tid)
            if tr:
                self._settle_quota(tr)
        shutil.rmtree(self._dir(tid), ignore_errors=True)

    # ---------------- 巡检：状态同步 / 租约 / 清理 ----------------
    def _sweep_loop(self):
        while not self._stop.wait(3):
            try:
                self._sweep()
            except Exception as e:
                core.log_crash("router_sweep", e)

    def _sweep(self):
        """V4.9.6：锁内只做状态同步与决策；发件箱磁盘检查、跨网关 ack 补发、
        暂存目录删除全部移出全局锁（原来一次巡检可能串行等待多个网络超时）。"""
        now = time.time()
        dirty = False
        changed_tids = set()
        pickup_checks = []   # (tid, target, sub)
        ack_jobs = []        # (tid, origin, peer, acks)
        cleanups = []        # tid
        with self.lock:
            for tid, tr in list(self.transfers.items()):
                for target, sub in tr["targets"].items():
                    if sub["state"] == "分发中":
                        # V4.9.6：分发卡死防护——I/O 在锁外执行，异常可能丢失收口
                        if now - sub.get("dispatch_at", now) > 120:
                            sub.update(state="失败", msg="分发超时")
                            dirty = True
                            changed_tids.add(tid)
                        continue
                    if sub["state"] in TERMINAL:
                        continue
                    if sub.get("task_id"):
                        task = self.ctx.tasks.get(sub["task_id"])
                        if task:
                            st = task.get("status", "")
                            if st in ("已完成", "完成"):
                                sub.update(state="完成", msg="已传输")
                                dirty = True
                                changed_tids.add(tid)
                            elif st in ("失败", "已拒绝", "已取消"):
                                sub.update(state={"失败": "失败", "已拒绝": "拒绝",
                                                  "已取消": "取消"}[st],
                                           msg=task.get("message", "")
                                           or task.get("error", "") or st)
                                dirty = True
                                changed_tids.add(tid)
                    elif sub["state"] == "待领取":
                        pickup_checks.append((tid, target, sub))
                self._rollup(tr)
                if tr.get("pending_acks"):
                    origin = tr.get("origin_gateway", "")
                    fed = getattr(self.ctx, "federation", None)
                    peer = self.ctx.discovery.get_peer(origin) if origin else None
                    if fed is not None and peer:
                        ack_jobs.append((tid, origin, peer, list(tr["pending_acks"])))
                if all(s["state"] in TERMINAL for s in tr["targets"].values()):
                    pending_pickup = any(s["state"] == "待领取"
                                         for s in tr["targets"].values())
                    grace_ok = now - tr.get("finished", now) > 60
                    if grace_ok and (not pending_pickup
                                     or now - tr["created"] > STAGING_TTL):
                        self._settle_quota(tr)
                        cleanups.append(tid)
                        dirty = True
                        changed_tids.add(tid)
                elif now - tr["created"] > STAGING_TTL:
                    for target, sub in tr["targets"].items():
                        if sub["state"] not in TERMINAL:
                            route = self.ctx.resolve_route(target)
                            # V4.9.6：TTL 同步取消远端（远端暂存不再等对端 24h TTL）
                            if route and route.get("sid"):
                                for fid in sub.get("outbox_ids", []):
                                    self.ctx.mobile.remove_outbox(route["sid"], fid)
                            elif route and route["kind"] == "web":
                                fed = getattr(self.ctx, "federation", None)
                                if fed is not None:
                                    try:
                                        fed.cancel_remote(tr, target, route)
                                    except Exception:
                                        pass
                            sub.update(state="失败", msg="暂存过期清理")
                    tr["state"] = "失败"
                    self._settle_quota(tr)
                    cleanups.append(tid)
                    dirty = True
                    changed_tids.add(tid)
        # ---- 锁外 I/O ----
        pickup_done = set()
        for tid, target, sub in pickup_checks:
            try:
                route = self.ctx.resolve_route(target)
                if route and route.get("sid"):
                    left = {f["id"] for f in self.ctx.mobile.outbox(route["sid"])}
                    if not (set(sub["outbox_ids"]) & left):
                        pickup_done.add((tid, target))
            except Exception:
                pass
        ack_kept = {}
        for tid, origin, peer, acks in ack_jobs:
            fed = getattr(self.ctx, "federation", None)
            kept = []
            for ack in acks:
                try:
                    fed._post(origin, peer, "/api/gw/transfer_ack",
                              __import__("json").dumps(
                                  {"transfer_id": tid,
                                   "target": ack["target"],
                                   "fid": ack["fid"]}).encode())
                except Exception:
                    if now - ack.get("ts", now) < STAGING_TTL:
                        kept.append(ack)
            ack_kept[tid] = kept
        removed = set()
        for tid in cleanups:
            shutil.rmtree(self._dir(tid), ignore_errors=True)
            removed.add(tid)
        # ---- 回锁应用结果 ----
        with self.lock:
            for tid, target in pickup_done:
                tr = self.transfers.get(tid)
                sub = tr["targets"].get(target) if tr else None
                if sub and sub["state"] == "待领取":
                    # V4.9.6：空 outbox_ids 判失败而非"完成"
                    if sub.get("outbox_ids"):
                        sub.update(state="完成", msg="领取完成或已移除")
                    else:
                        sub.update(state="失败", msg="发件箱条目缺失，未能交付")
                    dirty = True
                    changed_tids.add(tid)
            for tid, kept in ack_kept.items():
                tr = self.transfers.get(tid)
                if tr is not None:
                    tr["pending_acks"] = kept
                    dirty = True
            for tid in removed:
                if self.transfers.pop(tid, None) is not None:
                    dirty = True
            if dirty:
                self._persist()
            for tid in changed_tids:
                if tid in self.transfers or True:
                    self.ctx.event_queue.put({"type": "transfer_update",
                                              "transfer_id": tid})

    def stop(self):
        self._stop.set()
