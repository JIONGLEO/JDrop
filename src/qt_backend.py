# -*- coding: utf-8 -*-
"""qt_backend —— V4.8.0 后端编排 + 线程安全事件适配层。

架构约束（规范）：
- Backend 为纯 Python（无 Qt 依赖），在主线程创建，内部服务各自跑后台线程；
- 所有后台线程只向 event_queue 投递事件，**绝不**直接操作 UI；
- EventBridge 为 QObject，在主线程用 QTimer 以 120ms 节拍泵队列，经 Signal 投递给 UI；
  Signal 跨线程自动排队（Qt::QueuedConnection），UI 更新永远发生在主线程。
署名：小囧同学
"""
from __future__ import annotations

import json
import os
import queue
import socket
import sys
import threading
import time
import uuid
from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Signal

import lan_core as core
from lan_core import (load_config, save_config, human_size, now_str, sha256_file,
                      scan_folder, DiscoveryService, QuotaManager, TaskManager,
                      SenderEngine, MessageManager, start_http_server, http_post_json,
                      create_grant, load_requests, save_requests, load_json,
                      save_json_atomic, play_alert, clamp_display_name,
                      POLICY_OPEN, POLICY_ASK, POLICY_CONDITIONAL, POLICY_LABELS, POLICY_MODES,
                      MSG_MAX_CHARS, MSG_MAX_BYTES, MSG_RECALL_WINDOW, PEER_TIMEOUT,
                      APP_NAME, APP_VERSION, RECV_RECORDS_PATH, SENT_RECORDS_PATH,
                      app_dir, resource_path, get_local_ips)

import network_tools
import user_data
import system_info
import mobile_web
import transfer_router
import gateway_link
import update_checker
try:
    import system_notify
except Exception:
    system_notify = None
try:
    import single_instance
except Exception:
    single_instance = None



# ---------------------------------------------------------------------------
# V4.15：诊断结果结构化（只读分类，不改检测逻辑；原始文本仍完整保留）
# ---------------------------------------------------------------------------
_DIAG_GROUPS = (
    ("网卡", "网卡枚举"),
    ("UDP 监听", "设备发现（UDP）"),
    ("UDP 广播", "设备发现（广播）"),
    ("TCP 服务", "Web 传输服务"),
    ("端口占用", "端口占用"),
    ("残留 JDrop 进程", "进程检查"),
    ("残留进程检查", "进程检查"),
    ("的 TCP：", "跨设备连通"),
    ("跨设备 TCP", "跨设备连通"),
    ("数据目录读写", "本地存储"),
    ("防火墙", "防火墙"),
    ("修复", "修复动作"),
    ("到 ", "跨设备连通"),
)
_DIAG_ERR = ("失败", "不可达", "无法", "被拒", "错误")
_DIAG_WARN = ("未启动", "未确认", "未发现", "未检测", "未修改", "第三方", "建议",
              "请", "占用", "异常", "未知", "尚未")


def classify_diag_lines(lines: list) -> list:
    """把诊断文本行归入「分组 + 状态 + 详情」，供 UI 渲染状态卡片。

    缩进行是上一条的明细（如逐个网卡），归入同组并标为 detail，
    避免被塞进「其他」造成层级混乱；收尾说明句单独归入「说明」。
    """
    items = []
    prev_group = "其他"
    for raw_line in lines:
        raw = str(raw_line).rstrip()
        line = raw.strip()
        if not line:
            continue
        if raw.startswith(("  ", "\t")) and items:
            items.append({"group": prev_group, "level": "info", "label": "明细",
                          "detail": line[:220], "raw": line})
            continue
        if line.startswith("诊断未修改") or "请由网络管理员" in line:
            items.append({"group": "说明", "level": "info", "label": "边界说明",
                          "detail": line[:220], "raw": line})
            continue
        group = "其他"
        for key, name in _DIAG_GROUPS:
            if line.startswith(key) or key in line[:12]:
                group = name
                break
        level = "ok"
        if any(k in line for k in _DIAG_ERR):
            level = "err"
        elif any(k in line for k in _DIAG_WARN):
            level = "warn"
        label, _, detail = line.partition("：")
        if not detail:
            label, _, detail = line.partition(":")
        prev_group = group
        items.append({"group": group, "level": level,
                      "label": (label or group).strip()[:40],
                      "detail": (detail or line).strip()[:220],
                      "raw": line})
    return items


class Backend:
    """提供与旧 ctx 相同的表面，驱动 lan_core 全部服务。纯 Python，无 Qt。"""

    def __init__(self):
        self.cfg = load_config()
        self.device_id = self.cfg["device_id"]
        self.host_name = self.cfg.get("nickname") or socket.gethostname()
        self.event_queue: queue.Queue = queue.Queue()
        self.tasks = TaskManager(self.event_queue)
        self.quota = QuotaManager(self.cfg)
        self.engine = SenderEngine(self, self.tasks)
        # V4.9.5：retry_task 统一负责重新拉起 worker
        self.tasks.engine = self.engine
        self.messages = MessageManager(self)
        # V4.8.3：手机网页接入管理器（会话/配对/上传/发件箱）
        self.mobile = mobile_web.get_manager(self)
        # V4.9：统一传输路由 + 跨网关目录同步
        self.router = transfer_router.TransferRouter(self)
        # V4.9.5：启动对账——清除崩溃/重启泄漏的配额预留
        # （桌面任务重启即失败、手机上传从 meta 恢复时重新预留，
        #  仅仍在途的路由暂存保留预留）
        try:
            keep = ["rt:" + tid for tid, tr in self.router.transfers.items()
                  if not all(s.get("state") in transfer_router.TERMINAL
                             for s in tr.get("targets", {}).values())]
            self.quota.prune_stale(keep)
        except Exception:
            pass
        self.federation = gateway_link.GatewayLink(self)
        # V4.8.3：GitHub 更新检查器
        self.updater = update_checker.UpdateChecker(self)
        self.http_error = ""
        try:
            self.http_server, self.http_port = start_http_server(self)
        except OSError as e:
            self.http_server, self.http_port = None, 0
            self.http_error = str(e)
        self.discovery = DiscoveryService(
            self.cfg["device_id"], self.host_name, self.http_port,
            self.cfg.get("receive_mode", POLICY_OPEN))
        self.discovery.include_virtual = bool(self.cfg.get("include_virtual_interfaces", False))
        self.discovery.set_profile({
            "avatar_id": self.cfg.get("avatar_id", ""),
            "eye_color_id": self.cfg.get("eye_color_id", ""),
            "avatar_bg": self.cfg.get("avatar_bg", ""),   # V4.9.9.1
            "profile_revision": int(self.cfg.get("profile_revision", 0) or 0),
        })
        if self.http_port:
            self.discovery.start()
        self.incoming_views: dict = {}
        self.diagnostic_running = False
        self.diagnostic_text = "尚未检测"
        self.diagnostic_items: list = []   # V4.15：结构化诊断结果
        self.hardware = None
        self.hardware_pending = False
        self._attachment_retry: dict = {}

    # ------------------------------------------------------------------
    # V4.9：统一设备目录与路由解析（桌面 / 网页同一语义）
    # ------------------------------------------------------------------
    def device_directory(self, include_offline_web: bool = False) -> list:
        """V4.9.9：默认不再把历史（离线）手机混入可选目录。

        V4.15：改由统一视图模型（qt_device_card）产出——
        ① 电脑在线状态按 discovery 心跳真实判定（此前硬编码 True，
           导致离线的 manual 设备混入首页可选接收目标）；
        ② 手机按长期身份 device_id 归并（不按名称/IP 误合并），
           并带出真实的待领取队列长度与授权状态；
        ③ 可选目标仅在线且未撤销授权。
        """
        import qt_device_card as dcard
        out = []
        native, web = dcard.devices_of(self, include_offline_web=include_offline_web)
        for d in native + web:
            out.append({"id": d["identity"], "name": d["name"], "kind": d["kind"],
                        "online": d["online"], "gateway_id": self.cfg["device_id"],
                        "sid": d.get("sid", ""),
                        "transferring": d.get("transferring", False),
                        "pending": d.get("pending", 0),
                        "revoked": d.get("revoked", False),
                        "ip": d.get("ip", ""), "port": d.get("port", 0),
                        "version": d.get("version", ""),
                        "platform": d.get("platform", ""),
                        "last_seen": d.get("last_seen", 0),
                        "avatar_id": d.get("avatar_id", ""),
                        "eye_color_id": d.get("eye_color_id", ""),
                        "avatar_bg": d.get("avatar_bg", "")})
        for d in self.federation.remote_devices():
            if any(x["id"] == d["id"] for x in out):
                continue
            out.append(d)
        return out

    # ------------------------------------------------------------------
    # V4.9：接入服务重试（首页二维码区「重试」）
    # ------------------------------------------------------------------
    def retry_http(self) -> tuple:
        if self.http_server and self.http_port:
            return True, ""
        try:
            self.http_server, self.http_port = start_http_server(self)
            self.http_error = ""
        except OSError as e:
            self.http_error = str(e)
            return False, str(e)
        self.discovery.http_port = self.http_port
        if not getattr(self.discovery, "_threads", None):
            self.discovery.start()
        else:
            self.discovery._announce_now.set()
        return True, ""

    def resolve_route(self, target: str) -> dict | None:
        if target == self.cfg["device_id"]:
            return {"kind": "native-local", "online": True, "name": self.host_name}
        peer = self.discovery.resolve_target(target)
        if peer:
            return {"kind": "native", "online": True, "ip": peer["ip"],
                    "port": peer["port"], "name": self.peer_display(peer)}
        for s in self.mobile.sessions.values():
            if s.get("device_id") == target:
                dev = self.mobile.registry.get(target) or {}
                if dev.get("revoked"):
                    return None
                return {"kind": "web", "gateway_id": self.cfg["device_id"],
                        "sid": s["id"], "name": s["name"],
                        "online": time.time() - s.get("last_seen", 0) < 120}
        for d in self.federation.remote_devices():
            if d["id"] == target:
                return {"kind": "web", "gateway_id": d["gateway_id"],
                        "name": d["name"], "online": d["online"]}
        return None

    # ------------------------------------------------------------------
    # V4.9.7a：文件撤回确认（接收方）——4.9.6 删除对话弹窗时把确认入口带走了
    # ------------------------------------------------------------------
    def recall_pending(self) -> list:
        from lan_core import RECALL_PENDING_PATH
        pend = load_json(RECALL_PENDING_PATH, {})
        return [dict(v) for v in pend.values() if v.get("status") == "等待确认"]

    def respond_recall(self, fid: str, accept: bool, on_done=None):
        """V4.9.8：确认移到后台线程（服务端确认前还要移动回收站，
        大文件/慢盘时 UI 线程同步等待会冻结窗口）。"""
        def worker():
            from lan_core import RECALL_PENDING_PATH, http_post_json
            pend = load_json(RECALL_PENDING_PATH, {})
            pnd = pend.get(fid)
            if not pnd:
                ok, msg = False, "撤回请求不存在或已处理"
            else:
                body = {"file_id": fid, "from_id": pnd.get("sender_id", ""),
                        "accept": bool(accept)}
                try:
                    http_post_json("127.0.0.1", self.http_port,
                                   "/api/recall/confirm", body)
                    ok, msg = True, ("已允许撤回，文件移入回收站" if accept
                                     else "已拒绝撤回")
                except Exception as e:
                    ok, msg = False, f"确认失败：{e}"
            if on_done:
                self.event_queue.put({"type": "recall_done", "ok": ok, "msg": msg})
        threading.Thread(target=worker, daemon=True).start()

    def send_text_to(self, sender_id: str, sender_name: str, targets: list,
                     text: str) -> tuple:
        """文字/链接按授权路由：原生走 MessageManager，网页走 inbox / 网关中继。"""
        native, failed = [], []
        msg = {"message_id": str(uuid.uuid4()), "from_id": sender_id,
               "from_name": sender_name, "text": text, "ts": time.time()}
        for t in targets:
            route = self.resolve_route(t)
            if route is None or not route.get("online"):
                failed.append(t)
                continue
            if route["kind"] in ("native", "native-local"):
                native.append(t)
            elif route.get("gateway_id") == self.cfg["device_id"]:
                self.mobile.push_message(route["sid"], dict(msg))
            else:
                peer = self.discovery.get_peer(route["gateway_id"])
                if not peer:
                    failed.append(t)
                    continue
                try:
                    st, res = self.federation._post(
                        route["gateway_id"], peer, "/api/gw/message",
                        json.dumps({"target_device_id": t, "msg": msg}).encode())
                    if st != 200 or not res.get("ok"):
                        failed.append(t)
                except Exception:
                    failed.append(t)
        if native:
            self.messages.compose_out(native, text)
        ok = not failed
        return ok, ("已发送" if ok else f"部分目标不可达：{len(failed)} 台")

    # ------------------------------------------------------------------
    # 发送（后台线程准备 → 事件回主线程提交）
    # ------------------------------------------------------------------
    def build_and_start_async(self, files, targets, message="", conversation=None):
        threading.Thread(target=self.build_and_start,
                         args=(files, targets, message, conversation), daemon=True).start()

    def build_and_start(self, files, targets, message="", conversation=None):
        prepared, dirs = [], []
        singles = []
        for fp in files:
            p = Path(fp)
            try:
                if p.is_dir():
                    manifest = scan_folder(p)
                    base = p.name
                    dirs.extend(f"{base}/{d}" for d in manifest["dirs"])
                    for ff in manifest["files"]:
                        prepared.append({"file_id": str(uuid.uuid4()),
                                         "name": Path(ff["rel"]).name, "path": str(p / ff["rel"]),
                                         "rel": f"{base}/{ff['rel']}", "size": ff["size"],
                                         "sha256": ff["sha256"], "done_bytes": 0, "status": "排队",
                                         "src_mtime": ff.get("mtime", 0)})
                else:
                    singles.append(p)
            except Exception as e:
                self.event_queue.put({"type": "send_prepared", "error": str(e)})
                return
        # V4.9.4 速度：多个散文件的摘要并行计算（4 线程），不再逐个串行等待
        if singles:
            from concurrent.futures import ThreadPoolExecutor
            def _hash_one(p: Path):
                st_ = p.stat()
                return {"file_id": str(uuid.uuid4()), "name": p.name,
                        "path": str(p), "rel": p.name, "size": st_.st_size,
                        "sha256": sha256_file(p), "done_bytes": 0, "status": "排队",
                        "src_mtime": st_.st_mtime}
            try:
                with ThreadPoolExecutor(max_workers=4) as ex:
                    prepared.extend(ex.map(_hash_one, singles))
            except Exception as e:
                self.event_queue.put({"type": "send_prepared", "error": str(e)})
                return
        self.event_queue.put({"type": "send_prepared", "files": files, "prepared": prepared,
                              "dirs": dirs, "targets": targets or {}, "message": message,
                              "conversation": conversation})

    def submit_prepared(self, ev):
        if "error" in ev:
            return f"读取文件失败：{ev['error']}"
        submitted = set()
        web_targets = []
        for pid, selected in ev["targets"].items():
            route = self.resolve_route(pid)
            if route is None:
                continue
            if route["kind"] == "web":
                web_targets.append(pid)
                continue
            peer = self.discovery.resolve_target(pid)
            if peer is None:
                continue
            task = self.tasks.create_task("send", pid, self.peer_display(selected),
                                          peer["ip"], peer["port"],
                                          [dict(f) for f in ev["prepared"]], ev["message"])
            task["dirs"] = ev["dirs"]
            self.engine.start_task(task)
            self.add_file_msg(pid, "out", ev["prepared"], task["task_id"], "sending")
            submitted.add(pid)
        if web_targets:
            # V4.9：网页目标走统一路由（暂存 / 领取 / 跨网关中继）
            tr = self.router.create(self.cfg["device_id"], "native",
                                    [dict(f) for f in ev["prepared"]], web_targets)
            if not tr.get("error"):
                self.router.dispatch(tr["transfer_id"])
                for pid in web_targets:
                    self.add_file_msg(pid, "out", ev["prepared"],
                                      tr["transfer_id"], "sending")
                submitted.update(web_targets)
        conv = ev["conversation"]
        if submitted and len(submitted) < len(ev["targets"]):
            self._attachment_retry[conv] = (tuple(ev["files"]), set(ev["targets"]) - submitted)
        elif submitted:
            self._attachment_retry.pop(conv, None)
        return f"已提交 {len(submitted)}/{len(ev['targets'])} 位成员"

    def peer_display(self, p: dict) -> str:
        notes = self.cfg.get("notes", {})
        return (notes.get(p.get("ip")) or notes.get(p.get("id"))
                or p.get("name") or p.get("peer_name") or "同事")

    def cache_peer_meta(self):
        """V4.8.3：把在线对端的版本/平台缓存进会话，离线后聊天窗仍可显示。"""
        changed = False
        with self.messages.lock:
            for peer in self.discovery.snapshot():
                conv = self.messages.store.get("conversations", {}).get(peer["id"])
                if conv is None:
                    continue
                if conv.get("peer_version") != peer.get("version", "") or \
                        conv.get("peer_platform") != peer.get("platform", ""):
                    conv["peer_version"] = peer.get("version", "")
                    conv["peer_platform"] = peer.get("platform", "")
                    changed = True
            if changed:
                self.messages._persist()

    # ------------------------------------------------------------------
    # 会话内文件消息（本地记录，不上协议）
    # ------------------------------------------------------------------
    _SUB_STATE_TO_MSG = {"排队": "sending", "待分发": "sending", "传输中": "sending", "完成": "done",
                         "失败": "failed", "待领取": "pending", "已领取": "done", "取消": "cancelled",
                         "拒绝": "rejected", "过期": "failed"}

    def sync_msg_from_transfer(self, transfer_id):
        """V4.9.4：网页/路由传输（tr）→ 对话消息状态。按各目标状态聚合取最差；原生目标深挖其任务进度。"""
        if not transfer_id:
            return False
        tr = self.router.get(transfer_id)
        if not tr:
            return False
        subs = list(tr.get("targets", {}).values())
        states, done, msgs = [], 0, []
        for s in subs:
            st = s.get("state", "")
            states.append(self._SUB_STATE_TO_MSG.get(st, "sending"))
            if st == "失败":
                msgs.append(s.get("msg", ""))
            t = self.tasks.get(s.get("task_id", "")) if s.get("task_id") else None
            if t:
                done += sum(f.get("done_bytes", 0) for f in t.get("files", []))
                if t.get("status") == "失败":
                    msgs.append(t.get("message", ""))
                    states.append("failed")
            elif st == "完成":
                done += sum(f.get("size", 0) for f in tr.get("files", []))
        order = ["failed", "rejected", "cancelled", "sending", "pending", "done"]
        st = next((s for s in order if s in states), "sending")
        total = sum(f.get("size", 0) for f in tr.get("files", [])) * max(1, len(subs))
        changed = False
        with self.messages.lock:
            for conv in self.messages.store["conversations"].values():
                for m in conv.get("messages", []):
                    if m.get("kind") == "file" and m.get("task_id") == transfer_id:
                        m["status"] = st
                        m["done"] = min(done, total or done)
                        if total:
                            m["total"] = total
                        m["fail_reason"] = "；".join(x for x in msgs if x)[:120]
                        changed = True
            if changed:
                self._persist_messages(force=st in self._MSG_TERMINAL)
        return changed

    def add_file_msg(self, pid, direction, files, task_id, status):
        entry = {
            "message_id": str(uuid.uuid4()), "kind": "file", "direction": direction,
            "from_id": self.cfg["device_id"] if direction == "out" else pid,
            "to_id": pid if direction == "out" else self.cfg["device_id"],
            "text": "", "ts": time.time(), "status": status, "task_id": task_id,
            "files": [{"name": f.get("name", ""), "size": f.get("size", 0),
                       "path": f.get("path", "")} for f in files],
            "done": 0, "total": sum(f.get("size", 0) for f in files),
            "recalled": False,
        }
        with self.messages.lock:
            conv = self.messages._conv(pid)
            conv["messages"].append(entry)
            self.messages._persist()
        return entry

    # V4.9.4：任务表中文状态 → 对话消息英文状态（此前两边各说各话，对话永远显示不出状态）
    _TASK_STATUS_TO_MSG = {
        "待发送": "sending", "等待同意": "sending", "等待接收": "sending", "排队": "sending",
        "发送中": "sending", "传输中": "sending", "校验中": "sending", "已暂停": "paused",
        "重连中": "sending", "等待重连": "sending", "已完成": "done", "失败": "failed",
        "已拒绝": "rejected", "已取消": "cancelled",
    }
    _MSG_TERMINAL = ("done", "failed", "cancelled", "rejected")

    def _persist_messages(self, force=False):
        """V4.9.6：只置脏标记——旧实现在 messages.lock 内做全量原子写，
        大消息库时每次落盘都是全局停顿。真正写盘由 process_events 末尾
        的 _flush_messages 在锁外执行。终态强制落盘。"""
        self._msg_dirty = True
        if force:
            self._msg_force = True

    def _flush_messages(self):
        if not getattr(self, "_msg_dirty", False):
            return
        now = time.monotonic()
        if getattr(self, "_msg_force", False) or \
                now - getattr(self, "_msg_persist_last", 0.0) >= 1.5:
            self._msg_persist_last = now
            # V4.9.9：仅写盘成功才清除脏标记（失败保留、下轮重试，
            # 防止"看似已更新、重启后历史回退"）
            if self.messages._persist():
                self._msg_dirty = False
                self._msg_force = False

    def update_file_msg(self, task_id, status=None, done=None, path=None, name=None,
                        file_id=None):
        """V4.9.6：新增 file_id 精确匹配（recv:file_id 键）——同名文件并发接收
        不再互相串写状态与路径；文件名匹配仅在无 file_id/task_id 时兜底。"""
        changed = False
        if status is not None and task_id:
            status = self._TASK_STATUS_TO_MSG.get(status, status)
        with self.messages.lock:
            for conv in self.messages.store["conversations"].values():
                for m in conv.get("messages", []):
                    if m.get("kind") != "file":
                        continue
                    hit = bool(task_id and m.get("task_id") == task_id)
                    if not hit and file_id:
                        hit = m.get("task_id") == "recv:" + file_id
                    if not hit and not task_id and not file_id and name and \
                            m.get("direction") == "in" and \
                            m.get("status") in ("receiving", "sending") and \
                            any(f.get("name") == name for f in m.get("files", [])):
                        hit = True
                    if not hit:
                        continue
                    if status is not None:
                        m["status"] = status
                    if done is not None:
                        m["done"] = done
                    if path:
                        for f in m.get("files", []):
                            if not name or f.get("name") == name:
                                f["path"] = path
                    changed = True
        if changed:
            force = status in self._MSG_TERMINAL
            self._persist_messages(force=force)
            if force:
                self._flush_messages()
        return changed

    def sync_msg_from_task(self, task_id):
        """V4.9.4：任务终态/进度 → 对话消息（状态、进度、失败原因），单一入口。
        同时匹配 task_id 与所属 transfer_id（路由传输的原生子任务按 transfer 挂在对话里）。"""
        task = self.tasks.get(task_id)
        if not task or task.get("direction") != "send":
            return False
        done = sum(f.get("done_bytes", 0) for f in task.get("files", []))
        total = sum(f.get("size", 0) for f in task.get("files", []))
        st = self._TASK_STATUS_TO_MSG.get(task.get("status", ""), task.get("status", ""))
        keys = {task_id}
        # V4.9.5：持路由锁取快照——巡检线程并发 pop 会让主线程迭代崩溃、整泵事件丢失
        router = getattr(self, "router", None)
        if router is not None:
            with router.lock:
                items = list(router.transfers.items())
            for tid, tr in items:
                if any(s.get("task_id") == task_id for s in tr.get("targets", {}).values()):
                    keys.add(tid)
                    return self.sync_msg_from_transfer(tid)
        changed = False
        with self.messages.lock:
            for conv in self.messages.store["conversations"].values():
                for m in conv.get("messages", []):
                    if m.get("kind") != "file" or m.get("task_id") not in keys:
                        continue
                    m["status"] = st
                    m["done"] = done
                    m["total"] = total
                    failed = [f.get("name", "") for f in task.get("files", []) if f.get("status") == "失败"]
                    m["fail_reason"] = task.get("message", "") or (f"{len(failed)} 个文件发送失败" if failed else "")
                    m["file_states"] = {f.get("name", ""): self._TASK_STATUS_TO_MSG.get(
                        f.get("status", ""), f.get("status", "")) for f in task.get("files", [])}
                    changed = True
            if changed:
                self._persist_messages(force=st in self._MSG_TERMINAL)
        return changed

    # ------------------------------------------------------------------
    # 事件泵（主线程调用；返回 refresh 集合 / 通知 / 状态文案）
    # ------------------------------------------------------------------
    def process_events(self):
        refresh, notes, statuses = set(), [], []
        # V4.9.6：先取批 + 合流——进度类事件按 (type,task,key,file) 只保留最新，
        # 小文件碎片洪泛时事件泵不再积压；同键 transfer_update 幂等可合并
        raw = []
        for _ in range(400):
            try:
                raw.append(self.event_queue.get_nowait())
            except queue.Empty:
                break
        drop = set()
        last_idx = {}
        for i, ev in enumerate(raw):
            t = ev.get("type")
            if t in ("progress", "incoming_progress", "transfer_update"):
                k = (t, ev.get("task_id"), ev.get("key"), ev.get("file_id"))
                if k in last_idx:
                    drop.add(last_idx[k])
                last_idx[k] = i
        for _i, ev in enumerate(raw):
            if _i in drop:
                continue
            t = ev["type"]
            if t == "incoming_start":
                # V4.9.5：接收消息按 file_id 建唯一键——旧实现同一发送任务的
                # 所有文件共享 recv:task_id，进度串扰、第一个完成全部标完成
                recv_key = "recv:" + ev["file_id"]
                self.incoming_views[ev["key"]] = {
                    "task_id": ev.get("task_id") or recv_key, "view_key": recv_key,
                    "target_id": ev["peer_id"], "peer_ip": ev.get("peer_ip", ""),
                    "peer_port": int(ev.get("peer_port") or 0),
                    "target_name": ev["peer"], "direction": "receive", "status": "传输中",
                    "files": [{"file_id": "recv:" + ev["file_id"], "name": ev["name"],
                               "size": ev["size"], "done_bytes": ev["offset"], "status": "传输中"}]}
                self.add_file_msg(ev["peer_id"], "in",
                                  [{"name": ev["name"], "size": ev["size"], "path": ""}],
                                  recv_key, "receiving")
                refresh.update(("transfer", "messages"))
            elif t == "incoming_progress":
                v = self.incoming_views.get(ev["key"])
                if v:
                    f = v["files"][0]
                    f.update(done_bytes=ev["done_bytes"], speed=ev["speed"])
                    self.update_file_msg(v.get("view_key", v["task_id"]),
                                         done=ev["done_bytes"])
                refresh.update(("transfer", "messages"))
            elif t == "incoming_end":
                v = self.incoming_views.pop(ev["key"], None)
                if v:
                    # V4.9.5：按真实结果收口——中断/校验失败不再误标"完成"
                    # V5.3 / C-01：区分「已停止接收」与「失败」
                    reason = str(ev.get("reason") or "")
                    ok = ev.get("ok", False)
                    st = "done" if ok else ("cancelled" if reason else "failed")
                    self.update_file_msg(v.get("view_key", v["task_id"]), status=st)
                refresh.update(("transfer", "messages"))
            elif t == "transfer_cancelled":
                # V5.3 / C-01 + C-10：发送端取消已通知到接收端，同步文件消息状态
                tid = ev.get("task_id") or ""
                if tid:
                    self.update_file_msg("recv:" + tid, status="cancelled")
                refresh.update(("transfer", "messages"))
            elif t == "recall_result":
                # V5.3 / C-05 + C-09：撤回最终结果回传发送方
                state = str(ev.get("state") or "")
                notes.append(("撤回结果",
                              f"「{ev.get('name', '文件')}」{state}",
                              "recall", ""))
                refresh.update(("transfer", "messages"))
            elif t == "recall_request_in":
                refresh.add("receive")
            elif t == "received":
                if self.cfg.get("message_sound", True):
                    play_alert()
                recs = load_json(RECV_RECORDS_PATH, {})
                # V4.9.6：路径优先按 task_id/记录 id 精确取，再按名称兜底——
                # 同名文件并发接收不再互相取错路径
                path = ""
                tid = ev.get("task_id", "")
                for rec in recs.values():
                    if tid and rec.get("task_id") == tid and rec.get("path"):
                        path = rec["path"]
                        break
                if not path:
                    for rec in recs.values():
                        if rec.get("name") == ev["name"] and rec.get("path"):
                            path = rec["path"]
                            break
                self.update_file_msg(None, status="done", path=path, name=ev["name"],
                                     file_id=ev.get("id", ""))
                conv = ("file:" + path) if path and Path(path).exists() else ("dir:" + self.cfg["share_dir"])
                notes.append((f"收到 {ev['from']} 的文件",
                              f"{ev['name']}（{human_size(ev['size'])}）已保存，点击打开",
                              "recv", conv))
                refresh.update(("receive", "messages"))
            elif t == "request_in":
                if not self.cfg.get("message_mute", False):
                    play_alert()
                refresh.add("receive")
                refresh.add("messages")   # V4.8.3：手机网页申请也走消息页审批横幅
            elif t == "mobile_session":
                # V4.9：会话条目以长期 device_id 为键（旧 web:sid 会话原子改名）
                did = ev.get("device_id", "")
                pid = did or ("web:" + ev["sid"])
                with self.messages.lock:
                    old_key = "web:" + ev["sid"]
                    convs = self.messages.store.get("conversations", {})
                    if did and old_key in convs and did not in convs:
                        convs[did] = convs.pop(old_key)
                    conv = self.messages._conv(pid, ev.get("name", "手机") + "（手机）")
                    conv["peer_platform"] = "web"
                    conv["peer_version"] = ""
                    self.messages._persist()
                if ev.get("action") == "new":
                    statuses.append(f"手机 {ev.get('name', '')} 已扫码接入（{ev.get('ip', '')}）")
                    self.last_mobile_sid = ev["sid"]
                    self.last_mobile_name = ev.get("name", "")
                    refresh.add("mobile_new")
                elif ev.get("action") == "resume":
                    statuses.append(f"设备 {ev.get('name', '')} 已恢复原身份接入")
                else:
                    statuses.append(f"网页设备 {ev.get('name', '')} 已断开")
                refresh.update(("messages", "members", "webdevices", "devices"))
            elif t == "mobile_inbox":
                refresh.update(("messages", "webdevices"))
            elif t == "transfer_update":
                if self.sync_msg_from_transfer(ev.get("transfer_id", "")):
                    refresh.add("messages")
                refresh.update(("transfer", "records", "devices"))
            elif t == "gw_trust_request":
                refresh.add("gwtrust")   # V4.9.4：提示由主窗口负责（可点击 Toast 一次 + 首页常驻卡片），不再逐次刷状态
            elif t == "message_in":
                if not self.cfg.get("message_mute", False):
                    if self.cfg.get("message_sound", True):
                        play_alert()
                    notes.append((f"{ev.get('peer_name') or '同事'} 发来消息",
                                  ev.get("text", "收到新消息").replace("\n", " ")[:100],
                                  "msg:" + ev["peer_id"], ev["peer_id"]))
                refresh.add("messages")
            elif t in ("message_status", "message_recalled"):
                refresh.add("messages")
            elif t == "recall_request_in":
                # V4.9.7a：撤回确认入口恢复——首页常驻卡片 [允许撤回][拒绝]
                if not self.cfg.get("message_mute", False):
                    play_alert()
                refresh.update(("receive", "recall"))
            elif t == "recall_refused":
                statuses.append(f"对方拒绝了撤回请求（{ev.get('name', '')}）")
                refresh.update(("recall", "messages"))
            elif t == "recall_done":
                statuses.append(ev.get("msg", ""))
                refresh.update(("recall", "receive"))
            elif t in ("progress", "task_update", "task_terminal"):
                # V4.9.4：发送任务 → 对话消息单一同步入口（状态/进度/失败原因）
                if t != "progress" and self.sync_msg_from_task(ev.get("task_id", "")):
                    refresh.add("messages")
                elif t == "progress":
                    task = self.tasks.get(ev.get("task_id", ""))
                    if task and task.get("direction") == "send":
                        done = sum(f.get("done_bytes", 0) for f in task.get("files", []))
                        self.update_file_msg(task["task_id"], done=done)
                        refresh.add("messages")
                if t == "task_terminal":
                    refresh.update(("transfer", "records"))
                refresh.add("transfer")
            elif t == "send_prepared":
                msg = self.submit_prepared(ev)
                if msg:
                    statuses.append(msg)
                refresh.update(("transfer", "messages"))
            elif t == "network_report":  # V4.15 结构化
                self.diagnostic_running = False
                self.diagnostic_text = ev["text"]
                self.diagnostic_items = ev.get("items") or []
                refresh.add("diagnostic")
            elif t == "hardware":
                self.hardware_pending = False
                self.hardware = ev["data"]
                refresh.add("hardware")
            elif t == "recalled":
                notes.append(("文件被撤回", f"{ev['from']} 撤回了 {ev['name']}，文件已移入回收站",
                              "recall", None))
                refresh.update(("recall", "records"))
            elif t == "recall_failed":
                statuses.append(f"撤回失败：{ev.get('name', '')} 文件已不在原位置")
            elif t == "manual_probe":
                if ev["error"]:
                    statuses.append(f"无法连接 {ev['ip']}:{ev['port']} · {ev['error']}")
                else:
                    self.discovery.add_manual(ev["ip"], ev["port"])
                    statuses.append(f"地址已添加，端口可达 · {ev['ip']}:{ev['port']}")
                    refresh.add("members")
            elif t == "firewall_result":
                statuses.append(ev["text"])
            elif t in ("update_available", "update_none", "update_error",
                       "update_progress", "update_ready"):
                # V4.8.3：更新链路事件 → 设置页/更新弹窗
                if t == "update_none":
                    statuses.append(f"已是最新版本（{ev.get('version', '')}）")
                elif t == "update_error":
                    err = str(ev.get("error", ""))
                    # V4.9.8：限流与真失败分开提示（403 是 GitHub 匿名配额按
                    # IP 共享，不是软件故障）
                    if "403" in err or "rate limit" in err.lower():
                        statuses.append("GitHub 更新源限流，稍后自动重试；不影响任何传输功能")
                    else:
                        statuses.append(f"更新失败：{err}")
                refresh.add("update")
        # V4.9.6：消息库脏标记统一在锁外落盘
        self._flush_messages()
        return refresh, notes, statuses

    # ------------------------------------------------------------------
    # 诊断 / 硬件信息 / 手动连接（均后台线程）
    # ------------------------------------------------------------------
    def diagnose(self, repair=False):
        if self.diagnostic_running:
            return
        self.diagnostic_running = True
        self.diagnostic_text = "正在后台检测…"
        self.event_queue.put({"type": "network_report", "text": self.diagnostic_text})
        threading.Thread(target=self._diag_worker, args=(repair,), daemon=True).start()

    def _diag_worker(self, repair):
        from tempfile import TemporaryDirectory
        service = self.discovery
        generation = service.broadcast_generation
        lines = [f"{APP_NAME} {APP_VERSION} · {now_str()}", f"程序位置：{app_dir()}"]
        # V4.10.1：端口占用自动修复——若发现/Web 端口被"其它残留 JDrop 进程"
        # 占用（本实例因此 bind 失败），自动结束那些残留进程并立即重绑监听；
        # 第三方程序占用只如实提示，绝不擅自结束。
        if repair:
            try:
                import network_tools as _nt
                me = os.getpid()
                watch = {core.DISCOVERY_PORT, self.http_port or 0,
                         getattr(core, "IPC_PORT", 39877)}
                watch = {p for p in watch if p}
                table = _nt.port_owners(sorted(watch))
                killed = []
                for port, rows in table.items():
                    for r in rows:
                        pid = int(r.get("pid", 0) or 0)
                        if pid and pid != me and _nt.port_owner_is_jdrop(r.get("name", "")):
                            if _nt.kill_pid(pid):
                                killed.append(f"PID {pid}（端口 {port}）")
                if killed:
                    lines.append("修复：已结束占用端口的残留 JDrop 进程 → " + "、".join(killed))
                    # 唤醒监听线程立即重绑（socket 已由系统释放）
                    time.sleep(1.0)
                    service.refresh_now()
                    if self.http_port:
                        try:
                            service.restart()
                        except (OSError, RuntimeError):
                            pass
                    # 等待重绑结果（最多 6s）
                    deadline = time.monotonic() + 6
                    while time.monotonic() < deadline and not service.listen_ready:
                        time.sleep(0.3)
                    lines.append(f"修复后 UDP {core.DISCOVERY_PORT} 监听：{'已恢复' if service.listen_ready else (service.listen_error or '仍在重试')}")
                elif table:
                    third = [f"端口 {p}←PID {r['pid']}（{r['name']}）"
                             for p, rows in table.items() for r in rows
                             if int(r.get('pid', 0) or 0) != me
                             and not _nt.port_owner_is_jdrop(r.get('name', ''))]
                    if third:
                        lines.append("端口被第三方程序占用（不擅自结束）：" + "、".join(third[:4]))
                    else:
                        lines.append("修复：端口占用来自本程序，已尝试重启监听线程")
                else:
                    lines.append("修复：未发现端口被其它进程占用")
            except Exception as e:
                lines.append(f"端口修复未完成：{type(e).__name__}: {e}")
        try:
            if repair and self.http_port:
                service.restart()
                lines.append("修复：已重启本程序发现线程")
            generation = service.broadcast_generation
            service.refresh_now()
            deadline = time.monotonic() + 8
            while self.http_port and generation == service.broadcast_generation and time.monotonic() < deadline:
                time.sleep(.1)
        except (OSError, RuntimeError) as e:
            lines.append(f"修复失败：{e}")
        lines.append(f"网卡：{len(service.interfaces)} 个 · {service.interface_error or '枚举完成'}")
        for card in service.interfaces:
            lines.append(f"  {card['IP']}/{card['Prefix']} → {card['Broadcast']} · "
                         f"{card.get('Profile') or '配置未知'} · 网关 {card.get('Gateway') or '无'}")
        lines.append(f"UDP 监听 {core.DISCOVERY_PORT}：{service.listen_error or ('正常' if service.listen_ready else '未启动')}")
        sent = service.broadcast_generation > generation
        lines.append(f"UDP 广播：{service.broadcast_error or ('已发送' if sent else '未确认')} · 已接收 {service.announcements_received} 次")
        lines.append(f"TCP 服务：{self.http_error or (f'监听 0.0.0.0:{self.http_port}' if self.http_port else '未启动')}")
        # V4.10：端口占用进程 + 残留进程检测（只读，不结束任何进程）
        try:
            import network_tools as _nt
            watch = [p for p in {core.DISCOVERY_PORT, self.http_port or 0} if p]
            table = _nt.port_owners(watch)
            _labels = {core.DISCOVERY_PORT: f"UDP/TCP {core.DISCOVERY_PORT}（设备发现）",
                       self.http_port or 0: f"TCP {self.http_port or 0}（Web 传输）"}
            for port, rows in sorted(table.items()):
                mine = _labels.get(port, f"端口 {port}")
                for r in rows:
                    is_self = r["name"].lower().startswith("jdrop")
                    lines.append(f"端口占用：{mine} ← PID {r['pid']}（{r['name']}）"
                                 + ("（本程序）" if is_self else "（第三方——如非本人软件请核对）"))
            if watch and not table:
                lines.append("端口占用检查：目标端口无其他监听进程")
            stale = [p for p in _nt.jdrop_processes() if p["pid"] != os.getpid()]
            if stale:
                names = ", ".join(f"PID {p['pid']}（{p['name']}）" for p in stale[:5])
                lines.append(f"发现疑似残留 JDrop 进程：{names}；建议手动关闭后重试")
            else:
                lines.append("残留进程检查：无其他 JDrop 进程")
        except Exception as e:
            lines.append(f"端口占用检查：未能完成（{type(e).__name__}）")
        peers = [p for p in service.snapshot_groups() if not p["id"].startswith("manual:")]
        if peers:
            peer = peers[0]
            try:
                with socket.create_connection((peer["ip"], peer["port"]), timeout=2):
                    pass
                lines.append(f"到 {peer['ip']}:{peer['port']} 的 TCP：可达。请对端验证本机入站。")
            except OSError as e:
                lines.append(f"到 {peer['ip']}:{peer['port']} 的 TCP：不可达（{e}）")
        else:
            lines.append("跨设备 TCP：未检测，暂未发现在线设备。")
        try:
            with TemporaryDirectory(prefix=".probe-", dir=user_data.data_dir()) as probe:
                path = Path(probe) / "test"
                path.write_bytes(b"ok")
                assert path.read_bytes() == b"ok"
            lines.append("数据目录读写：正常")
        except (OSError, AssertionError):
            lines.append("数据目录读写：失败")
        try:
            firewall = network_tools.firewall_summary(sys.executable)
            profiles = ", ".join(f"{i['Name']}={i['Enabled']}" for i in firewall.get("Profiles", []))
            rules = firewall.get("Rules", [])
            lines.append(f"防火墙配置：{profiles or '未知'}")
            lines.append(f"当前应用的入站规则：{len(rules)} 条")
        except Exception:
            lines.append("防火墙规则：未能读取，请由网络管理员核对。")
        lines.append("诊断未修改系统规则。公用网络的入站权限请由管理员核对。")
        self.event_queue.put({"type": "network_report", "text": "\n".join(lines),
                              "items": classify_diag_lines(lines)})

    def request_hardware(self):
        if self.hardware_pending:
            return
        self.hardware_pending = True
        threading.Thread(target=self._read_hw, args=(self.cfg["share_dir"],), daemon=True).start()

    def _read_hw(self, directory):
        import shutil
        try:
            info = system_info.computer_info() if system_info else {}
        except Exception:
            info = {}
        try:
            disk = human_size(shutil.disk_usage(directory).free)
        except OSError:
            disk = "无法读取"
        try:
            address = ", ".join(get_local_ips()) or "未发现可用 IPv4"
        except OSError:
            address = "无法读取"
        self.event_queue.put({"type": "hardware", "directory": directory,
                              "data": (info, disk, address)})

    def probe_manual_async(self, ip, port):
        def probe():
            try:
                with socket.create_connection((ip, port), timeout=2.0):
                    err = ""
            except OSError as e:
                err = str(e)
            self.event_queue.put({"type": "manual_probe", "ip": ip, "port": port, "error": err})
        threading.Thread(target=probe, daemon=True).start()

    def firewall_fix_async(self):
        """V4.15.1 F3\uff1a\u4fee\u590d\u60ac\u7a7a\u8c03\u7528\u3002

        \u65e7\u5b9e\u73b0\u8c03\u7528 network_tools.ensure_firewall_rule\uff0c\u800c\u8be5\u51fd\u6570\u5e76\u4e0d\u5b58\u5728\uff0c\u5fc5\u7136\u843d\u5165
        except \u5206\u652f\u56de\u6295\u201c\u6dfb\u52a0\u5931\u8d25\u201d\uff0c\u5c5e\u4e8e\u529f\u80fd\u6027\u8bef\u5bfc\u3002\u672c\u7248\u91c7\u7528\u4e0d\u63d0\u6743\u3001\u4e0d\u4fee\u6539\u7cfb\u7edf\u7b56\u7565\u7684
        \u53ea\u8bfb\u6458\u8981 + \u53ef\u7c98\u8d34\u547d\u4ee4 + \u64cd\u4f5c\u5f15\u5bfc\uff1b\u771f\u6b63\u4f1a\u5f39 UAC \u7684 firewall_tools.windows_apply_firewall
        \u4fdd\u7559\u4f46\u672a\u63a5\u5165\uff08\u5f85\u4ea7\u54c1\u51b3\u7b56\uff09\u3002
        """
        def run():
            try:
                summary = network_tools.firewall_summary(sys.executable)
            except Exception as e:
                self.event_queue.put({"type": "firewall_result",
                                      "text": "firewall read failed: %s: %s" % (type(e).__name__, e)})
                return
            profiles = summary.get("Profiles") or []
            rules = summary.get("Rules") or []
            lines = ["FIREWALL (read-only, JDrop does not modify system rules)"]
            if profiles:
                lines.append("profiles: " + ", ".join(
                    "%s=%s" % (i.get("Name"), i.get("Enabled")) for i in profiles[:4]))
            lines.append("inbound rules for this program: %d" % len(rules))
            if not rules:
                lines.append("NO inbound rule found - LAN peers may not see this machine")
            try:
                import lan_core as _core
                dp = int(getattr(_core, "DISCOVERY_PORT", 39876))
                hp = int(self.http_port or getattr(_core, "HTTP_BASE_PORT", 8765))
            except Exception:
                dp, hp = 39876, (self.http_port or 8765)
            lines.append('run as admin in PowerShell if you choose to allow it:')
            lines.append('  New-NetFirewallRule -DisplayName "JDrop" -Direction Inbound '
                         '-Program "%s" -Action Allow -Profile Private' % sys.executable)
            lines.append("  (ports: UDP %d discovery / TCP %d transfer)" % (dp, hp))
            self.event_queue.put({"type": "firewall_result", "text": "\n".join(lines)})
        threading.Thread(target=run, daemon=True).start()

    def shutdown(self):
        try:
            self.discovery.stop()
        except Exception:
            pass
        try:
            self.router.stop()
            self.federation.stop()
        except Exception:
            pass
        try:
            if self.http_server:
                self.http_server.shutdown()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 线程安全事件桥：主线程 QTimer 泵队列 → Signal → UI Slot
# ---------------------------------------------------------------------------
class EventBridge(QObject):
    """后台线程 → 主线程的唯一通道。后台线程只允许调用 post(fn) / be.event_queue.put()。"""
    refresh = Signal(set)                   # {'messages','transfer','receive','members','diagnostic','hardware'}
    notify = Signal(str, str, str, object)   # title, body, tag, conv
    status = Signal(str)                     # toast 文案
    call = Signal(object)                    # 任意可调用 → 主线程执行

    def __init__(self, be: Backend, parent=None):
        super().__init__(parent)
        self.be = be
        self._timer = QTimer(self)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self.pump)
        self._last_members = None
        # Signal 默认 AutoConnection：跨线程 emit 自动走 Queued，fn 在主线程执行
        self.call.connect(self._run_main)

    @staticmethod
    def _run_main(fn):
        try:
            fn()
        except Exception:
            pass

    def start(self):
        self._timer.start()

    def stop(self):
        self._timer.stop()

    def pump(self):
        refresh, notes, statuses = self.be.process_events()
        members = tuple(sorted(p["id"] for p in self.be.discovery.snapshot()))
        if members != self._last_members:
            self._last_members = members
            refresh.add("members")
            self.be.cache_peer_meta()   # V4.8.3：缓存对端版本/平台供离线显示
        directory = tuple(sorted((d["id"], bool(d["online"]))
                                 for d in self.be.device_directory()))
        if directory != getattr(self, "_last_directory", None):
            self._last_directory = directory
            refresh.add("devices")
        for title, body, tag, conv in notes:
            self.notify.emit(title, body, tag, conv)
        for s in statuses:
            self.status.emit(s)
        if refresh:
            self.refresh.emit(refresh)

    def post(self, fn):
        """任意线程调用：把可调用投递到主线程执行。"""
        self.call.emit(fn)
