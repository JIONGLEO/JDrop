# -*- coding: utf-8 -*-
"""mobile_web —— V4.8.3 手机扫码互传（PWA 轻量网页端）。

安全设计（V4.8.3 规格第二节，10 条要求）：
1  接入码 5 分钟有效、单次兑换；会话凭证只存 SHA256；
2  仅私有网段来源可访问 /m 与 /api/m/*；
3  下载列表 = 桌面端明确推送给该会话的文件，逐文件绑定会话，无目录浏览；
4  上传复用桌面三态接收策略 decide_policy + QuotaManager（open/ask/conditional）；
5  4 MiB 分块流式落盘 .part，不整文件入内存；
6  offset 断点续传，会话有效期内重连免扫码；
7  会话可查看 / 断开（吊销凭证立即失效）；
8  复用现有 HTTP 端口，不新增端口不动防火墙开关；
9  页面全部本机托管，零 CDN / 零统计 / 零云端；
10 页面明示 HTTP 明文传输边界，不虚假宣称加密。

署名：小囧同学
"""
from __future__ import annotations

import hashlib
import html
import ipaddress
import json
import os
import re
import secrets
import shutil
import threading
import time
import urllib.parse
import uuid
from pathlib import Path

import lan_core as core
import device_registry

PAIR_TTL = 300                    # 接入码有效期 5 分钟
SESSION_IDLE_MAX = 7 * 86400      # 会话 7 天无活动视为离线（不删除设备身份）
MOBILE_CHUNK = 4 * 1024 * 1024    # 前端分片 4 MiB
UPLOAD_STALE = 30 * 60            # V5.3 / M-11：孤儿上传 30 分钟清理（原 6 小时）

SESSIONS_PATH = core.user_data.data_dir() / "lan_drop_mobile_sessions.json"


def _is_private_ip(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return addr.is_private or addr.is_loopback or addr.is_link_local


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class MobileWebManager:
    """会话 / 接入码 / 上传状态 / 会话发件箱。线程安全（单锁）。"""

    def __init__(self, ctx):
        self.ctx = ctx
        self.lock = threading.Lock()
        self.sessions: dict = core.load_json(SESSIONS_PATH, {})
        if not isinstance(self.sessions, dict):
            self.sessions = {}
        # V4.9：长期设备身份 + 旧 sessions 可重入迁移（备份在 registry 内完成）
        self.registry = device_registry.get_registry()
        if self.registry.migrate_sessions(self.sessions, SESSIONS_PATH):
            self._persist()
        self.pair_code = ""
        self.pair_expires = 0.0
        self._pair_fail = 0          # V4.13.4：当前接入码连续兑换失败计数（防爆破）
        self.uploads: dict = {}     # upload_id -> 状态（内存 + .part.meta 落盘）
        self._pair_attempts: dict = {}  # ip -> [count, first_ts] 防爆破
        self._chunk_locks: dict = {}    # V4.9.5：uid -> 分片写锁
        self._outbox_cache: dict = {}   # V4.9.6：sid -> (ts, outbox 快照)
        self._dl_tickets: dict = {}     # V4.9.6：ticket -> (sid, fid, expires)
        # V4.9.5：重启后从 .part.meta 恢复未完成上传（续传承诺不再落空），
        # 并定期清扫孤儿 .part（吊销/过期），释放磁盘与配额预留
        self._restore_uploads()
        self._cleanup_stop = threading.Event()
        threading.Thread(target=self._cleanup_loop, daemon=True).start()

    def _restore_uploads(self):
        try:
            share = Path(self.ctx.cfg.get("share_dir", ""))
            if not share.is_dir():
                return
            for meta_p in share.glob(". *.part.meta"):
                meta = core.load_json(meta_p, {})
                uid = str(meta.get("file_id", ""))
                if not uid or uid in self.uploads:
                    continue
                part = share / f". {uid}.part"
                if not part.exists():
                    continue
                if time.time() - float(meta.get("updated", 0)) > UPLOAD_STALE:
                    continue
                from_id = str(meta.get("from_id", ""))
                sid = from_id[4:] if from_id.startswith("web:") else ""
                sess = self.sessions.get(sid)
                if not sess:
                    continue
                dev = self.registry.get(sess.get("device_id", ""))
                if dev is None or dev.get("revoked"):
                    continue
                self.uploads[uid] = {
                    "uid": uid, "sid": sid, "name": str(meta.get("name", "")),
                    "size": int(meta.get("size", 0)), "from_id": from_id,
                    "state": "receiving", "grant_id": "",
                    "received": part.stat().st_size,
                    "created": float(meta.get("updated", time.time())),
                    "reserved": False, "view_key": "",
                    # V4.9.6：恢复 targets——否则带路由目标的续传 finish
                    # 会误走"本机落盘"分支，文件没有送到目标设备
                    "targets": [str(t) for t in meta.get("targets", []) if t],
                    "device_id": sess.get("device_id", "")}
        except Exception as e:
            core.log_crash("mobile_restore_uploads", e)

    def _cleanup_loop(self):
        while not self._cleanup_stop.wait(600):
            try:
                self._cleanup_orphans()
            except Exception as e:
                core.log_crash("mobile_cleanup", e)

    def _cleanup_orphans(self):
        """清扫无主/过期 .part：会话不存在、设备吊销或超 UPLOAD_STALE。"""
        share = Path(self.ctx.cfg.get("share_dir", ""))
        if not share.is_dir():
            return
        with self.lock:
            active = set(self.uploads)
        # V4.9.6：init 后从未收到分片的上传（内存条目）超龄清扫——
        # 旧实现只扫 .part.meta，self.uploads/_chunk_locks 永久增长
        now_t = time.time()
        with self.lock:
            stale_mem = [uid for uid, up in self.uploads.items()
                         if now_t - float(up.get("created", now_t)) > UPLOAD_STALE
                         and not self._part_path(uid).exists()]
        for uid in stale_mem:
            self._release_upload(uid)
            with self.lock:
                self.uploads.pop(uid, None)
                self._chunk_locks.pop(uid, None)
        for meta_p in share.glob(". *.part.meta"):
            meta = core.load_json(meta_p, {})
            uid = str(meta.get("file_id", ""))
            if not uid or uid in active:
                continue
            part = share / f". {uid}.part"
            stale = time.time() - float(meta.get("updated", 0)) > UPLOAD_STALE
            from_id = str(meta.get("from_id", ""))
            sid = from_id[4:] if from_id.startswith("web:") else ""
            sess = self.sessions.get(sid)
            dev = self.registry.get(sess.get("device_id", "")) if sess else None
            orphan = sess is None or dev is None or dev.get("revoked")
            if stale or orphan:
                for p in (part, meta_p):
                    try:
                        if p.exists():
                            p.unlink()
                    except OSError:
                        pass
                if self.ctx.quota is not None:
                    self.ctx.quota.release(uid)

    # ---------------- 接入码 ----------------
    @staticmethod
    def _rand_pair_code() -> str:
        """V4.13.4：随机 4 位数字接入码（1000–9999）。"""
        return str(secrets.randbelow(9000) + 1000)

    @staticmethod
    def _valid_custom_code(code) -> bool:
        """自定义接入码必须是 4 位数字。"""
        return (isinstance(code, str) and len(code) == 4
                and code.isdigit())

    def new_pair_code(self) -> dict:
        with self.lock:
            self.pair_code = self._rand_pair_code()
            self.pair_expires = time.time() + PAIR_TTL
            self._pair_fail = 0
            return {"code": self.pair_code, "expires": self.pair_expires}

    def set_pair_code(self, code: str) -> tuple:
        """V4.13.4：自定义 4 位数字接入码（重置有效期并清零失败计数）。
        返回 (ok, msg, data)。"""
        if not self._valid_custom_code(code):
            return False, "BAD_REQUEST", {"msg": "接入码必须是 4 位数字"}
        with self.lock:
            self.pair_code = code
            self.pair_expires = time.time() + PAIR_TTL
            self._pair_fail = 0
            return True, "OK", {"code": self.pair_code, "expires": self.pair_expires}

    def pair_status(self) -> dict:
        with self.lock:
            valid = bool(self.pair_code) and time.time() < self.pair_expires
            return {"active": valid, "expires": self.pair_expires if valid else 0}

    def _pair_rate_ok(self, ip: str) -> bool:
        now = time.time()
        if len(self._pair_attempts) > 4096:
            self._pair_attempts.clear()   # V4.9.6：防伪造 IP 撑爆内存
        bucket = self._pair_attempts.setdefault(ip, [0, now])
        if now - bucket[1] > 60:
            bucket[0], bucket[1] = 0, now
        bucket[0] += 1
        return bucket[0] <= 10          # 每 IP 每分钟最多 10 次兑换尝试

    def exchange(self, code: str, device_name: str, ip: str, ua: str,
                 credential: str = "") -> tuple:
        """接入码 / 长期凭证 → 会话。返回 (ok, code, data)。

        V4.9：已有有效长期凭证时走「恢复原设备」分支，绝不创建新设备；
        仅无凭证或凭证失效时才消费一次性接入码创建新设备。
        兑换成功后接入码自动轮换（事件驱动，非定时重绘）。
        """
        with self.lock:
            if not self._pair_rate_ok(ip):
                return False, "RATE_LIMITED", {}
            dev = self.registry.by_credential(credential) if credential else None
            if dev is not None:
                # 重扫 / 恢复：同一 device_id，刷新连接，不新建身份
                sess = self._ensure_session(dev, ip, ua)
                token = credential
                reused = True
            else:
                if (not self.pair_code or time.time() >= self.pair_expires
                        or not secrets.compare_digest(str(code), self.pair_code)):
                    # V4.13.4：4 位数字码可枚举空间小——连续错 5 次即作废当前码，
                    # 逼迫重新扫码/重设，杜绝局域网内爆破。
                    self._pair_fail = getattr(self, "_pair_fail", 0) + 1
                    if self.pair_code and self._pair_fail >= 5:
                        self.pair_code = ""
                    return False, "UNTRUSTED", {}
                self.pair_code = ""          # 单次使用，兑换即作废
                self._pair_fail = 0
                token = secrets.token_urlsafe(32)
                name = core.clamp_display_name(device_name, "手机")
                dev = self.registry.create(name, _sha256_text(token),
                                           gateway_id=self.ctx.device_id)
                sess = self._ensure_session(dev, ip, ua)
                reused = False
            self.registry.touch(dev["id"], self.ctx.device_id)
            # V4.9.5：仅新设备兑换才轮换接入码；老设备凭证重连不再把
            # 桌面正在展示的二维码作废（第二台手机扫到死码）
            if not reused:
                self.pair_code = self._rand_pair_code()
                self.pair_expires = time.time() + PAIR_TTL
                self._pair_fail = 0
            self._persist()
            data = {"token": token, "session_id": sess["id"],
                    "device_id": dev["id"], "name": dev["name"],
                    "reused": reused}
        self.ctx.event_queue.put({"type": "mobile_session",
                                  "action": "resume" if reused else "new",
                                  "sid": sess["id"], "device_id": dev["id"],
                                  "name": dev["name"], "ip": ip})
        return True, "OK", data

    def _ensure_session(self, dev: dict, ip: str, ua: str) -> dict:
        """一个设备一条活跃会话（sid 稳定），多标签共享身份不重复列表。"""
        for s in self.sessions.values():
            if s.get("device_id") == dev["id"]:
                s["last_seen"] = time.time()
                s["ip"] = ip
                s["ua"] = str(ua)[:200] or s.get("ua", "")
                s["name"] = dev["name"]
                return s
        sid = uuid.uuid4().hex[:12]
        sess = {"id": sid, "device_id": dev["id"], "name": dev["name"],
                "ip": ip, "ua": str(ua)[:200],
                "token_sha": dev.get("credential_hash", ""),
                "created": dev.get("created_at", time.time()),
                "last_seen": time.time(), "outbox": [], "inbox": []}
        self.sessions[sid] = sess
        dev["gen"] = int(dev.get("gen", 1)) + 1   # 连接代次：跨网关路由去重
        self.registry._persist()
        return sess

    # ---------------- 文字 / 链接（次级入口，按授权路由） ----------------
    def push_message(self, sid: str, msg: dict) -> bool:
        with self.lock:
            s = self.sessions.get(sid)
            if s is None:
                return False
            s.setdefault("inbox", []).append(msg)
            s["inbox"] = s["inbox"][-200:]
            self._persist()
        self.ctx.event_queue.put({"type": "mobile_inbox", "sid": sid})
        return True

    def inbox(self, sid: str) -> list:
        with self.lock:
            return list((self.sessions.get(sid) or {}).get("inbox", []))

    # ---------------- 跨 origin 一次性恢复授权 ----------------
    def new_recovery_code(self, sess: dict) -> tuple:
        dev = self.registry.get(sess.get("device_id", ""))
        if dev is None or dev.get("revoked"):
            return False, "UNTRUSTED", {}
        code = secrets.token_urlsafe(12)
        with self.lock:
            dev["recovery_hash"] = _sha256_text(code)
            dev["recovery_expires"] = time.time() + 300
            self.registry._persist()
        return True, "OK", {"code": code, "expires": dev["recovery_expires"]}

    def recover(self, code: str, device_name: str, ip: str, ua: str) -> tuple:
        """恢复已有设备：device_id 不变，轮换凭证并吊销旧凭证，代次+1。

        V4.9.5：查找+清除+轮换在同一把锁内一次完成（旧实现跨两段锁，
        并发提交可双花恢复码）；套用兑换限流；轮换失败即拒绝。"""
        digest = _sha256_text(str(code))
        dev = None
        token = ""
        old_gateway = ""
        sess = None
        with self.lock:
            if not self._pair_rate_ok(ip):
                return False, "RATE_LIMITED", {}
            for d in self.registry.devices.values():
                if d.get("revoked"):
                    continue
                if d.get("recovery_hash") and \
                        time.time() < d.get("recovery_expires", 0) and \
                        secrets.compare_digest(digest, d["recovery_hash"]):
                    dev = d
                    break
            if dev is not None:
                token = secrets.token_urlsafe(32)
                old_gateway = dev.get("last_gateway", "")
                dev["recovery_hash"] = ""
                dev["recovery_expires"] = 0
                if not self.registry.rotate_credential(dev["id"], _sha256_text(token)):
                    return False, "UNTRUSTED", {}
                dev["gen"] = int(dev.get("gen", 1)) + 1
                if device_name:
                    dev["name"] = core.clamp_display_name(device_name, dev["name"])
                sess = self._ensure_session(dev, ip, ua)
                self._persist()
        if dev is None:
            # 跨网关：由持有该设备的网关执行恢复授权（原子轮换 + 路由迁移）
            fed = getattr(self.ctx, "federation", None)
            if fed is not None:
                for peer in self.ctx.discovery.snapshot():
                    if not fed.trusted(peer["id"]):
                        continue
                    try:
                        st, res = fed._post(peer["id"], peer, "/api/gw/recover_exec",
                                            json.dumps({
                                                "code_hash": digest,
                                                "new_gateway": self.ctx.cfg["device_id"],
                                                "name": device_name}).encode())
                    except Exception:
                        continue
                    if st == 200 and res.get("ok"):
                        d = res["data"]
                        with self.lock:
                            self.registry.adopt(d["device_id"], d["name"],
                                                _sha256_text(d["token"]),
                                                gen=int(d.get("gen", 2)))
                            dev = self.registry.get(d["device_id"])
                            sess = self._ensure_session(dev, ip, ua)
                            self._persist()
                        self.ctx.event_queue.put({
                            "type": "mobile_session", "action": "resume",
                            "sid": sess["id"], "device_id": dev["id"],
                            "name": dev["name"], "ip": ip})
                        return True, "OK", {"token": d["token"],
                                            "session_id": sess["id"],
                                            "device_id": dev["id"],
                                            "name": dev["name"], "reused": True,
                                            "old_gateway_files": True}
            return False, "UNTRUSTED", {}
        self.ctx.event_queue.put({"type": "mobile_session", "action": "resume",
                                  "sid": sess["id"], "device_id": dev["id"],
                                  "name": dev["name"], "ip": ip})
        return True, "OK", {"token": token, "session_id": sess["id"],
                            "device_id": dev["id"], "name": dev["name"],
                            "reused": True,
                            "old_gateway_files": bool(old_gateway and
                                                      old_gateway != self.ctx.cfg["device_id"])}

    def resume_session(self, credential: str, ip: str, ua: str) -> tuple:
        """网页启动优先路径：长期凭证恢复原 device_id，无需接入码。"""
        with self.lock:
            dev = self.registry.by_credential(credential)
            if dev is None:
                return False, "UNTRUSTED", {}
            sess = self._ensure_session(dev, ip, ua)
            self.registry.touch(dev["id"], self.ctx.device_id)
            self._persist()
            data = {"token": credential, "session_id": sess["id"],
                    "device_id": dev["id"], "name": dev["name"], "reused": True}
        self.ctx.event_queue.put({"type": "mobile_session", "action": "resume",
                                  "sid": sess["id"], "device_id": dev["id"],
                                  "name": dev["name"], "ip": ip})
        return True, "OK", data

    # ---------------- 会话 ----------------
    def _persist(self):
        core.save_json_atomic(SESSIONS_PATH, self.sessions)

    def auth(self, token: str, ip: str) -> dict | None:
        """V4.9：凭证不再绑定 IP（DHCP 变更不丢身份）；空闲只影响在线状态，
        不删除设备。会话凭证未命中时回落到长期凭证恢复连接。"""
        if not token:
            return None
        digest = _sha256_text(str(token))
        with self.lock:
            for s in self.sessions.values():
                dev = self.registry.get(s.get("device_id", ""))
                if dev is None or dev.get("revoked"):
                    continue
                # 以设备当前凭证哈希为准：轮换后旧会话凭证立即失效
                if secrets.compare_digest(digest, dev.get("credential_hash", "")):
                    s["last_seen"] = time.time()
                    s["ip"] = ip
                    s["token_sha"] = digest
                    self.registry.touch(dev["id"])
                    return s
            dev = self.registry.by_credential(token)
            if dev is not None:
                sess = self._ensure_session(dev, ip, "")
                self._persist()
                return sess
        return None

    def forget_session(self, sid: str) -> bool:
        """V4.9.9：忘记离线历史设备——仅删除会话记录（不吊销长期凭证），
        设备重新扫码即可回来；清理未完成上传残留。"""
        with self.lock:
            s = self.sessions.pop(sid, None)
            if s is None:
                return False
            self._persist()
        with self.lock:
            stale_uids = [uid for uid, up in self.uploads.items()
                          if up.get("sid") == sid]
        for uid in stale_uids:
            self._release_upload(uid)
            for p in (self._part_path(uid), self._meta_path(uid)):
                try:
                    if p.exists():
                        p.unlink()
                except OSError:
                    pass
            with self.lock:
                self.uploads.pop(uid, None)
                self._chunk_locks.pop(uid, None)
        self.ctx.event_queue.put({"type": "mobile_session", "action": "revoked",
                                  "sid": sid, "device_id": s.get("device_id", ""),
                                  "name": s.get("name", "")})
        return True

    def revoke(self, sid: str) -> bool:
        with self.lock:
            s = self.sessions.pop(sid, None)
            if s is None:
                return False
            did = s.get("device_id", "")
            if did:
                self.registry.revoke(did)   # 吊销长期凭证：立即拒绝所有新请求
            self._persist()
        # 清理该会话未完成上传的预留与 .part 残留
        # V4.9.6：锁内先收集，锁外处理——裸迭代 self.uploads 与并发
        # upload_chunk/finish 的字典写竞争会抛 RuntimeError
        with self.lock:
            stale_uids = [uid for uid, up in self.uploads.items()
                          if up.get("sid") == sid]
        for uid in stale_uids:
            self._release_upload(uid)
            for p in (self._part_path(uid), self._meta_path(uid)):
                try:
                    if p.exists():
                        p.unlink()
                except OSError:
                    pass
            with self.lock:
                self.uploads.pop(uid, None)
                self._chunk_locks.pop(uid, None)
        self.ctx.event_queue.put({"type": "mobile_session", "action": "revoked",
                                  "sid": sid, "device_id": did,
                                  "name": s.get("name", "")})
        return True

    @staticmethod
    def _ua_platform(ua: str) -> str:
        """V4.10：从 User-Agent 提取设备平台描述（不猜测，识别不出为空）。"""
        u = str(ua or "")
        if "iPhone" in u:
            return "iPhone"
        if "iPad" in u:
            return "iPad"
        if "Android" in u:
            m = re.search(r"Android ([0-9.]+)", u)
            return "Android" + (f" {m.group(1)}" if m else "")
        for label, key in (("Windows", "Windows"), ("macOS", "Mac OS"),
                           ("Linux", "Linux")):
            if key in u:
                return label
        return ""

    def snapshot(self) -> list:
        with self.lock:
            now = time.time()
            out = []
            for s in self.sessions.values():
                active = any(u.get("sid") == s["id"] and u.get("state") == "receiving"
                             for u in self.uploads.values())
                out.append({"id": s["id"], "device_id": s.get("device_id", ""),
                            "name": s["name"], "ip": s["ip"],
                            "kind": "web",
                            "platform": self._ua_platform(s.get("ua", "")),   # V4.10
                            "created": s.get("created", 0),
                            "last_seen": s.get("last_seen", 0),
                            "online": now - s.get("last_seen", 0) < 120,
                            "transferring": active,
                            "outbox_count": len(s.get("outbox", []))})
            return sorted(out, key=lambda x: -x["created"])

    # ---------------- 会话发件箱（桌面 → 手机） ----------------
    def push_files(self, sid: str, paths: list, transfer_id: str = "",
                   target_device_id: str = "") -> tuple:
        """桌面端 / 路由明确推送文件给会话。返回 (ok, msg, count)。"""
        prepared = []
        for fp in paths:
            p = Path(fp)
            if not p.is_file():
                continue
            prepared.append({"id": uuid.uuid4().hex[:16], "name": p.name,
                             "path": str(p), "size": p.stat().st_size,
                             "added": time.time(),
                             "transfer_id": transfer_id,
                             "target_device_id": target_device_id})
        if not prepared:
            return False, "没有可发送的文件（暂不支持文件夹）", 0
        with self.lock:
            s = self.sessions.get(sid)
            if s is None:
                return False, "会话不存在或已断开", 0
            s.setdefault("outbox", []).extend(prepared)
            self._persist()
        self._outbox_cache.pop(sid, None)   # V4.9.6：推入后失效缓存
        return True, f"已推送 {len(prepared)} 个文件", len(prepared)

    def outbox(self, sid: str) -> list:
        # V4.9.6：2s 结果缓存——exists 对每条目 stat，巡检(3s)×前端轮询(5s)
        # 放大后是热点；结果仅在极短窗口内可能过期，无实质影响
        now = time.monotonic()
        cached = self._outbox_cache.get(sid)
        if cached and now - cached[0] < 2.0:
            return cached[1]
        with self.lock:
            s = self.sessions.get(sid) or {}
            result = [{"id": f["id"], "name": f["name"], "size": f["size"],
                       "added": f.get("added", 0),
                       "exists": Path(f["path"]).is_file()}
                      for f in s.get("outbox", [])]
        if len(self._outbox_cache) > 256:
            self._outbox_cache.clear()
        self._outbox_cache[sid] = (now, result)
        return result

    def outbox_file(self, sid: str, fid: str) -> dict | None:
        with self.lock:
            s = self.sessions.get(sid) or {}
            for f in s.get("outbox", []):
                if f["id"] == fid:
                    return dict(f)
        return None

    def new_dl_ticket(self, sid: str, fid: str) -> str:
        """V4.9.7：下载票据（5 分钟窗口内可复用）——长期凭证不进 URL。
        V4.9.6 的单次消费打断了浏览器 Range 断点续传（第二次 GET 403）。"""
        now = time.time()
        for k in [k for k, v in self._dl_tickets.items() if v[2] < now]:
            self._dl_tickets.pop(k, None)
        for t, v in self._dl_tickets.items():
            if v[0] == sid and v[1] == fid and v[2] > now:
                return t   # 同文件有效期内复用同一票据
        ticket = secrets.token_urlsafe(24)
        self._dl_tickets[ticket] = (sid, fid, now + 300)
        return ticket

    def check_dl_ticket(self, ticket: str, dev=None):
        """V4.9.7：验票不消费（窗口内可多次使用，支持 Range 续传）。
        dev 为设备注册表（可选）——吊销设备即时拒绝。"""
        now = time.time()
        with self.lock:
            entry = self._dl_tickets.get(ticket)
            if entry and entry[2] < now:
                self._dl_tickets.pop(ticket, None)   # 过期惰性清理
                entry = None
        if not entry:
            return None
        if dev is not None:
            sess = self.sessions.get(entry[0])
            d = self.registry.get((sess or {}).get("device_id", "")) if sess else None
            if d is None or d.get("revoked"):
                self._dl_tickets.pop(ticket, None)
                return None
        return entry   # (sid, fid, expires)

    def remove_outbox(self, sid: str, fid: str) -> bool:
        with self.lock:
            s = self.sessions.get(sid)
            if not s:
                return False
            before = len(s.get("outbox", []))
            s["outbox"] = [f for f in s.get("outbox", []) if f["id"] != fid]
            self._persist()
        self._outbox_cache.pop(sid, None)   # V4.9.6：移除后失效缓存
        return len(s["outbox"]) < before

    # ---------------- 上传（手机 → 桌面） ----------------
    def upload_init(self, sess: dict, name: str, size: int, targets=None) -> tuple:
        ok_name, safe_name, reason = core.sanitize_received_name(name)
        if not ok_name:
            return False, "BAD_REQUEST", {"msg": reason}
        if not isinstance(size, int) or size <= 0:
            return False, "BAD_REQUEST", {"msg": "文件大小非法"}
        if size > core.single_file_limit(self.ctx.cfg):
            return False, "BAD_REQUEST", {"msg": "超过单文件容量上限"}
        targets = [str(t) for t in (targets or []) if t]
        uid = uuid.uuid4().hex[:16]
        from_id = "web:" + sess["id"]
        meta = {"name": safe_name, "size": size, "sha256": "", "file_id": uid}
        ok, code, msg = core.decide_policy(self.ctx.cfg, self.ctx.quota,
                                           from_id, uid, meta, "")
        grant_id = ""
        state = "receiving" if ok else "pending"
        if not ok and code not in ("NEED_CONFIRM",):
            if code == "GRANT_INVALID":
                return False, code, {"msg": msg}
            # conditional 超限 → 走申请（与桌面 /api/request 同一台账）
            if code in ("QUOTA_EXCEEDED", "NEED_REQUEST"):
                state = "pending"
            else:
                return False, code, {"msg": msg}
        if state == "pending":
            self._create_request(sess, uid, safe_name, size)
        up = {"uid": uid, "sid": sess["id"], "name": safe_name, "size": size,
              "from_id": from_id, "state": state, "grant_id": grant_id,
              "received": 0, "created": time.time(), "reserved": False,
              "view_key": "", "targets": targets,
              "device_id": sess.get("device_id", "")}
        with self.lock:
            self.uploads[uid] = up
        return True, "OK", {"upload_id": uid, "offset": 0, "state": state,
                            "chunk_size": MOBILE_CHUNK}

    def _create_request(self, sess: dict, uid: str, name: str, size: int):
        """ask / conditional 超限：进入桌面审批台账（与桌面申请同界面处理）。"""
        requests = core.load_requests()
        now = time.time()
        requests = [r for r in requests if r.get("task_id") != uid]
        requests.append({
            "task_id": uid, "from_id": "web:" + sess["id"],
            "from_name": sess["name"] + "（手机）",
            "files": [{"name": name, "size": size, "sha256": ""}],
            "message": "手机网页上传", "sent_at": now,
            "state": "等待确认", "last_notify": now,
        })
        core.save_requests(requests)
        self.ctx.event_queue.put({
            "type": "request_in", "from_id": "web:" + sess["id"],
            "from_name": sess["name"] + "（手机）", "task_id": uid,
            "files": [{"name": name, "size": size}], "message": "手机网页上传"})

    def _grant_for(self, uid: str) -> str:
        """审批通过后查授权（桌面同意时 create_grant 以 task_id=uid 建立）。
        V4.9.5：校验未过期/未撤销——过期授权不再可随时续传。"""
        now = time.time()
        grants = core.load_grants()
        cands = []
        for gid, g in grants.items():
            if g.get("task_id") != uid:
                continue
            if g.get("revoked") or now > g.get("expires", 0):
                continue
            cands.append((gid, g))
        for gid, g in cands:
            if g.get("to_id") == core.load_config().get("device_id", ""):
                return gid
        # 兼容：不校验 to_id 方向（授权在本机即接收方）
        return cands[0][0] if cands else ""

    def upload_status(self, sess: dict, uid: str) -> tuple:
        with self.lock:
            up = self.uploads.get(uid)
        if not up or up["sid"] != sess["id"]:
            return False, "BAD_REQUEST", {}
        if up["state"] == "pending":
            req = next((r for r in core.load_requests() if r.get("task_id") == uid), None)
            state = (req or {}).get("state", "等待确认")
            if state == "已允许":
                gid = self._grant_for(uid)
                if gid:
                    with self.lock:
                        up["state"] = "receiving"
                        up["grant_id"] = gid
            elif state == "已拒绝":
                with self.lock:
                    up["state"] = "denied"
        part = self._part_path(uid)
        offset = part.stat().st_size if part.exists() else 0
        with self.lock:
            up["received"] = offset
        # V5.3 / M-11：返回分片位图、服务端偏移、最后心跳与状态
        bitmap = []
        try:
            n = (offset + MOBILE_CHUNK - 1) // MOBILE_CHUNK if offset > 0 else 0
            bitmap = [1] * n
        except Exception:
            bitmap = []
        return True, "OK", {"state": up["state"], "offset": offset,
                            "size": up["size"], "name": up["name"],
                            "bitmap": bitmap, "chunk_size": MOBILE_CHUNK,
                            "last_heartbeat": int(up.get("touched", up.get("created", 0))),
                            "targets": up.get("targets", [])}

    def upload_cancel(self, sess: dict, uid: str) -> tuple:
        """V5.3 / C-02 + M-11：取消单个上传，立即释放登记/配额/.part。"""
        with self.lock:
            up = self.uploads.get(uid)
            if not up or up["sid"] != sess["id"]:
                return False, "BAD_REQUEST", {"msg": "上传不存在"}
            up["state"] = "cancelled"
        self._release_upload(uid)
        part, meta = self._part_path(uid), self._meta_path(uid)
        for p in (part, meta):
            try:
                if p.exists():
                    p.unlink()
            except OSError:
                pass
        with self.lock:
            self.uploads.pop(uid, None)
            self._chunk_locks.pop(uid, None)
        vk = up.get("view_key") or ""
        if vk:
            self.ctx.event_queue.put({"type": "incoming_end", "key": vk,
                                      "ok": False, "reason": "cancelled",
                                      "task_id": uid})
        return True, "OK", {"upload_id": uid, "state": "cancelled"}

    def _part_path(self, uid: str) -> Path:
        return Path(self.ctx.cfg["share_dir"]) / f". {uid}.part"

    def _meta_path(self, uid: str) -> Path:
        return Path(self.ctx.cfg["share_dir"]) / f". {uid}.part.meta"

    def _release_upload(self, uid: str):
        with self.lock:
            up = self.uploads.get(uid)
        if up and up.get("reserved") and self.ctx.quota is not None:
            self.ctx.quota.release(uid)
            up["reserved"] = False

    def upload_chunk(self, sess: dict, uid: str, offset: int, rfile,
                     length: int) -> tuple:
        """流式写一个分片。返回 (ok, code, data)。

        V4.9.5：每 uid 一把写锁串行化分片（并发同 offset 双追加会损坏文件）；
        conditional 超限预留失败 → 转审批（旧实现直接拒绝，前端死循环）。"""
        with self.lock:
            up = self.uploads.get(uid)
            clk = self._chunk_locks.setdefault(uid, threading.Lock())
        if not up or up["sid"] != sess["id"]:
            return False, "BAD_REQUEST", {"msg": "上传不存在"}
        if up["state"] != "receiving":
            return False, "NEED_CONFIRM", {"msg": "等待桌面端确认", "state": up["state"]}
        if length <= 0 or length > MOBILE_CHUNK + 65536:
            return False, "BAD_REQUEST", {"msg": "分片大小非法"}
        if not clk.acquire(blocking=False):
            return False, "BAD_REQUEST", {"msg": "同一文件分片正在写入，请稍后重试"}
        try:
            return self._upload_chunk_locked(sess, up, uid, offset, rfile, length)
        finally:
            clk.release()

    def _upload_chunk_locked(self, sess, up, uid, offset, rfile, length):
        share = Path(self.ctx.cfg["share_dir"])
        share.mkdir(parents=True, exist_ok=True)
        part = self._part_path(uid)
        cur = part.stat().st_size if part.exists() else 0
        if offset > cur:
            return False, "BAD_REQUEST", {"msg": "偏移超前", "offset": cur}
        if offset < cur:
            # 幂等：重复分片直接确认（客户端重试场景），丢弃 body
            return True, "OK", {"offset": cur, "duplicate": True}
        if cur + length > up["size"]:
            return False, "BAD_REQUEST", {"msg": "超出声明大小"}
        # 首片时原子预留配额
        if not up["reserved"] and self.ctx.quota is not None:
            rok, rcode, rmsg, _ = self.ctx.quota.reserve(
                uid, up["size"], grant_ok=bool(up.get("grant_id")))
            if not rok:
                if rcode == "NEED_CONFIRM":
                    # V4.9.5：超限转审批台账，批准后 upload_status 置 receiving
                    with self.lock:
                        up["state"] = "pending"
                    self._create_request(sess, uid, up["name"], up["size"])
                    return False, "NEED_CONFIRM", {"msg": rmsg, "state": "pending"}
                return False, rcode, {"msg": rmsg}
            up["reserved"] = True
        if not up["view_key"]:
            up["view_key"] = uuid.uuid4().hex
            self.ctx.event_queue.put({
                "type": "incoming_start", "key": up["view_key"], "task_id": uid,
                "peer_id": up["from_id"], "peer": sess["name"] + "（手机）",
                "name": up["name"], "file_id": uid, "size": up["size"], "offset": cur})
        received = cur
        started = time.monotonic()
        up["touched"] = time.time()   # V5.3 / M-11：服务端心跳
        try:
            with open(part, "ab" if cur else "wb") as out:
                remaining = length
                while remaining > 0:
                    chunk = rfile.read(min(2 * 1024 * 1024, remaining))
                    if not chunk:
                        break
                    out.write(chunk)
                    received += len(chunk)
                    remaining -= len(chunk)
        except Exception:
            return False, "INTERNAL", {"msg": "分片写入中断", "offset": received}
        # V4.13.4：元数据落盘降频——此前每 4 MiB 分片都原子写一次 meta
        #（临时文件 + fsync + replace，Windows 上每次几十毫秒且全程持锁），
        # 一个 4 GB 视频 = 1000 次纯元数据开销，是"发送慢"的主因之一。
        # 断点续传的 offset 以真实 .part 文件大小为准（upload_status），
        # meta 降频不影响正确性。首片必写，之后每 ≥64 MiB 补写一次。
        last = up.get("_meta_at_bytes", -1)
        if cur == 0 or last < 0 or received - last >= 64 * 1024 * 1024:
            core.save_json_atomic(self._meta_path(uid), core.part_meta_dict(
                uid, up["name"], up["size"], received,
                sha="", task_id=uid, from_id=up["from_id"],
                targets=up.get("targets", [])))
            up["_meta_at_bytes"] = received
        self.ctx.event_queue.put({
            "type": "incoming_progress", "key": up["view_key"],
            "speed": (received - cur) / max(.001, time.monotonic() - started),
            "file_id": uid, "done_bytes": received,
            "total_bytes": up["size"], "t": time.time()})
        return True, "OK", {"offset": received}

    def upload_finish(self, sess: dict, uid: str) -> tuple:
        """V4.9.6：finish 与分片写入互斥（同一把 uid 锁）——客户端重试中的
        迟到分片不再与 stat/hash/os.replace 竞态（Windows 共享冲突报错、
        routed 分支拷入仍在增长的部分文件、重复 ingest 产生双份）。"""
        with self.lock:
            up = self.uploads.get(uid)
            clk = self._chunk_locks.get(uid)
        if not up or up["sid"] != sess["id"]:
            return False, "BAD_REQUEST", {"msg": "上传不存在"}
        if clk is not None:
            with clk:
                return self._upload_finish_locked(sess, up, uid)
        return self._upload_finish_locked(sess, up, uid)

    def _upload_finish_locked(self, sess, up, uid) -> tuple:
        part = self._part_path(uid)
        if not part.exists() or part.stat().st_size != up["size"]:
            return False, "BAD_REQUEST", {"msg": "文件未传完",
                                          "offset": part.stat().st_size if part.exists() else 0}
        sha = core.sha256_file(part)
        # V4.9：带目标列表 → 网关暂存 + 统一路由（上传至网关 ≠ 接收完成）
        if up.get("targets"):
            router = getattr(self.ctx, "router", None)
            if router is None:
                return False, "INTERNAL", {"msg": "路由服务未启用"}
            # V4.9.5：先建路由预留成功，再拷入暂存/删源——旧实现先删 .part
            # 后预留，失败时文件滞留孤儿暂存目录且只能整文件重传
            tr = router.create(up.get("device_id", ""), "web",
                               [{"name": up["name"], "size": up["size"],
                                 "sha256": sha, "path": ""}],
                               up["targets"], tid=uid)
            if tr.get("error"):
                return False, "BAD_REQUEST", {"msg": tr["error"]}
            staged = router.ingest_file(uid, up["name"], part, sha, up["size"])
            with router.lock:
                for f in tr["files"]:
                    f["path"] = str(staged)
                router._persist()
            try:
                part.unlink()
                self._meta_path(uid).unlink()
            except OSError:
                pass
            if up["reserved"] and self.ctx.quota is not None:
                self.ctx.quota.release(uid)   # 暂存配额由 router 接管
                up["reserved"] = False
            if up["grant_id"]:
                core.consume_grant_file(up["grant_id"], up["name"])
            router.dispatch(uid)
            if up["view_key"]:
                self.ctx.event_queue.put({"type": "incoming_end",
                                          "key": up["view_key"], "ok": True})
            with self.lock:
                self.uploads.pop(uid, None)
                self._chunk_locks.pop(uid, None)
            return True, "OK", {"name": up["name"], "sha256": sha,
                                "transfer_id": uid, "routed": True,
                                "state": tr.get("state", "排队")}
        share = Path(self.ctx.cfg["share_dir"])
        # 分类归档（与桌面接收一致）
        dest_dir = share
        if self.ctx.cfg.get("archive_by_category") and core.file_categories is not None:
            cat = core.file_categories.classify(up["name"])
            dest_dir = share / core.file_categories.CATEGORY_NAMES.get(cat, "其他")
            dest_dir.mkdir(parents=True, exist_ok=True)
        final = self._unique_dest(up["name"], dest_dir)
        try:
            os.replace(part, final)
        except Exception as e:
            try:
                if final.exists() and final.stat().st_size == 0:
                    final.unlink()
            except OSError:
                pass
            return False, "INTERNAL", {"msg": f"落盘失败：{e}"}
        try:
            self._meta_path(uid).unlink()
        except OSError:
            pass
        if up["reserved"] and self.ctx.quota is not None:
            self.ctx.quota.commit(uid, up["size"])
            up["reserved"] = False
        if up["grant_id"]:
            core.consume_grant_file(up["grant_id"], up["name"])

        def _put(records):
            records[uid] = {"name": final.name, "path": str(final),
                            "from": sess["name"] + "（手机）",
                            "sender_id": up["from_id"], "time": core.now_str(),
                            "size": up["size"], "unread": True, "task_id": uid}
        core.update_json(core.RECV_RECORDS_PATH, {}, _put)
        if up["view_key"]:
            self.ctx.event_queue.put({"type": "incoming_end",
                                      "key": up["view_key"], "ok": True})
        self.ctx.event_queue.put({
            "type": "received", "from": sess["name"] + "（手机）",
            "from_id": up["from_id"], "name": final.name,
            "size": up["size"], "id": uid, "task_id": uid})
        with self.lock:
            self.uploads.pop(uid, None)
            self._chunk_locks.pop(uid, None)
        return True, "OK", {"name": final.name, "sha256": sha}

    @staticmethod
    def _unique_dest(fname: str, base: Path) -> Path:
        # V4.9.5：O_EXCL 占位防并发同名覆盖（与 lan_core 接收端一致）
        stem, suffix = Path(fname).stem, Path(fname).suffix
        candidates = [base / Path(fname).name]
        candidates += (base / f"{stem}({i}){suffix}" for i in range(1, 10000))
        for p in candidates:
            try:
                fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.close(fd)
                return p
            except FileExistsError:
                continue
            except OSError:
                if not p.exists():
                    return p
                continue
        raise OSError("无法生成唯一接收文件名")


# ---------------------------------------------------------------------------
# HTTP 路由入口（由 lan_core.make_handler 委托）
# ---------------------------------------------------------------------------

def get_manager(ctx) -> MobileWebManager:
    mgr = getattr(ctx, "mobile", None)
    if mgr is None:
        mgr = MobileWebManager(ctx)
        ctx.mobile = mgr
    return mgr


def handle(handler, ctx, parsed):
    """处理 /m 与 /api/m/*。handler 为 BaseHTTPRequestHandler 实例。

    V4.9.6：顶层异常兜底——任何未预期异常返回 500 JSON 而非裸断连接
    （前端只看到网络错误的黑盒问题）。"""
    try:
        _handle_dispatch(handler, ctx, parsed)
    except Exception as e:
        try:
            core.log_crash("mobile_handle", e)
        except Exception:
            pass
        try:
            handler._json(500, {"ok": False, "code": "INTERNAL",
                                "msg": "服务器内部错误", "data": {}})
        except Exception:
            pass


def _handle_dispatch(handler, ctx, parsed):
    mgr = get_manager(ctx)
    ip = handler.client_address[0]
    path = parsed.path

    def j(code, obj):
        handler._json(code, obj)

    def err(code, msg, http=403):
        j(http, {"ok": False, "code": code, "msg": msg, "data": {}})

    # 要求 2：仅私有网段
    if not _is_private_ip(ip):
        err("UNTRUSTED", "仅限局域网访问")
        return
    # 总开关
    if not ctx.cfg.get("mobile_web_enabled", True):
        err("LOCKED", "手机接入已在桌面端关闭")
        return

    # ---- 静态资源（无需凭证）----
    if handler.command == "GET":
        if path in ("/m", "/m/", "/m/index.html"):
            _serve_bytes(handler, 200, "text/html; charset=utf-8", build_mobile_html(ctx))
            return
        if path == "/m/manifest.webmanifest":
            _serve_bytes(handler, 200, "application/manifest+json",
                         json.dumps(MANIFEST, ensure_ascii=False).encode("utf-8"))
            return
        if path == "/m/sw.js":
            _serve_bytes(handler, 200, "application/javascript", SW_JS.encode("utf-8"))
            return
        if path in ("/m/icon-192.png", "/m/icon-512.png", "/m/apple-touch-icon.png"):
            size = 180 if "apple" in path else (192 if "192" in path else 512)
            data = _icon_png(size)
            if data:
                _serve_bytes(handler, 200, "image/png", data)
            else:
                handler.send_error(404)
            return

    if handler.command != "POST" and handler.command != "GET":
        handler.send_error(405)
        return

    # ---- 配对 / 身份恢复（无需会话凭证）----
    if path == "/api/m/pair" and handler.command == "POST":
        body = handler._read_json_body()
        if not isinstance(body, dict):
            err("BAD_REQUEST", "请求非法", 400)
            return
        ok, code, data = mgr.exchange(str(body.get("code", "")),
                                      str(body.get("device_name", "")),
                                      ip, handler.headers.get("User-Agent", ""),
                                      credential=str(body.get("credential", "")))
        if not ok:
            err(code, "接入码无效、已过期或已使用，请在桌面端刷新二维码", 429 if code == "RATE_LIMITED" else 403)
            return
        data["host"] = _host_info(ctx)
        j(200, {"ok": True, "code": "OK", "data": data})
        return

    if path == "/api/m/resume_session" and handler.command == "POST":
        # V4.9.6：恢复凭证探测同样限流（与兑换尝试共用桶，防穷举）
        if not mgr._pair_rate_ok(ip):
            err("RATE_LIMITED", "尝试过于频繁", 429)
            return
        body = handler._read_json_body()
        if not isinstance(body, dict):
            err("BAD_REQUEST", "请求非法", 400)
            return
        ok, code, data = mgr.resume_session(str(body.get("credential", "")),
                                            ip, handler.headers.get("User-Agent", ""))
        if not ok:
            err("UNTRUSTED", "凭证已失效或被吊销，请重新扫码授权")
            return
        data["host"] = _host_info(ctx)
        j(200, {"ok": True, "code": "OK", "data": data})
        return

    if path == "/api/m/recover" and handler.command == "POST":
        body = handler._read_json_body()
        if not isinstance(body, dict):
            err("BAD_REQUEST", "请求非法", 400)
            return
        ok, code, data = mgr.recover(str(body.get("code", "")),
                                     str(body.get("device_name", "")),
                                     ip, handler.headers.get("User-Agent", ""))
        if not ok:
            err("UNTRUSTED", "恢复码无效、过期或已使用")
            return
        data["host"] = _host_info(ctx)
        j(200, {"ok": True, "code": "OK", "data": data})
        return

    # ---- 一次性票据下载（V4.9.6：凭证不进 URL；先于会话凭证校验）----
    if path == "/api/m/download" and handler.command == "GET":
        qs = urllib.parse.parse_qs(parsed.query)
        ticket = qs.get("ticket", [""])[0]
        if ticket:
            # V4.9.7：验票不消费（5 分钟窗口内可复用，支持 Range 续传），
            # 并即时校验设备未吊销
            entry = mgr.check_dl_ticket(ticket, dev=getattr(mgr, "registry", None))
            if entry is None:
                err("UNTRUSTED", "下载票据无效或已过期，请刷新列表重试")
                return
            tsid, tfid, _exp = entry
            f = mgr.outbox_file(tsid, tfid)
            if f is None:
                err("UNTRUSTED", "文件不存在或未发送给本设备")
                return
            p = Path(f["path"])
            if not p.is_file():
                err("BAD_REQUEST", "文件已被移动或删除", 404)
                return
            complete = _serve_file_range(handler, p)
            if complete and f.get("transfer_id") and getattr(ctx, "router", None):
                ctx.router.mark_fetched(f["transfer_id"],
                                        f.get("target_device_id", "") or
                                        (mgr.sessions.get(tsid) or {}).get("device_id", ""),
                                        tfid)
            return

    # ---- 以下全部需要会话凭证 ----
    # V4.9.7：凭证只走请求头（下载走一次性票据）——旧 query ?token= 回落
    # 会让长期凭证留在浏览器历史/日志中，与本版安全目标相悖
    token = handler.headers.get("X-M-Token", "")
    sess = mgr.auth(token, ip)
    if sess is None:
        err("UNTRUSTED", "会话无效或已断开，请重新扫码")
        return

    if path == "/api/m/devices" and handler.command == "GET":
        me = sess.get("device_id", "")
        devs = [d for d in ctx.device_directory() if d["id"] != me]
        # 网页视角：所属网关本身也是一台可达原生设备
        if ctx.cfg["device_id"] != me:
            devs.append({"id": ctx.cfg["device_id"], "name": ctx.host_name,
                         "kind": "native", "online": True, "is_host": True,
                         "gateway_id": ctx.cfg["device_id"],
                         "ip": handler.client_address[0], "port": ctx.http_port,
                         "version": core.APP_VERSION, "platform": core.APP_PLATFORM})
        j(200, {"ok": True, "code": "OK", "data": {"devices": devs}})
        return

    if path == "/api/m/message/send" and handler.command == "POST":
        body = handler._read_json_body()
        if not isinstance(body, dict):
            err("BAD_REQUEST", "请求非法", 400)
            return
        text = str(body.get("text", "")).strip()
        targets = [str(t) for t in body.get("targets", []) if t]
        if not text or not targets:
            err("BAD_REQUEST", "消息或目标为空", 400)
            return
        if len(text) > core.MSG_MAX_CHARS or len(text.encode("utf-8")) > core.MSG_MAX_BYTES:
            err("BAD_REQUEST", "消息超过上限", 400)
            return
        ok, msg = ctx.send_text_to(sess.get("device_id", ""), sess["name"],
                                   targets, text)
        j(200 if ok else 403, {"ok": ok, "code": "OK" if ok else "ROUTE",
                               "msg": msg, "data": {}})
        return

    if path == "/api/m/message/inbox" and handler.command == "GET":
        j(200, {"ok": True, "code": "OK",
                "data": {"messages": mgr.inbox(sess["id"])}})
        return

    if path == "/api/m/recovery_code" and handler.command == "POST":
        ok, code, data = mgr.new_recovery_code(sess)
        if not ok:
            err(code, "设备已吊销")
            return
        j(200, {"ok": True, "code": "OK", "data": data})
        return

    if path == "/api/m/transfer/status" and handler.command == "GET":
        qs = urllib.parse.parse_qs(parsed.query)
        tid = qs.get("transfer_id", [""])[0]
        tr = ctx.router.get(tid) if getattr(ctx, "router", None) else None
        if tr is None:
            err("BAD_REQUEST", "任务不存在", 404)
            return
        if sess.get("device_id") not in (tr["sender_id"], *tr["targets"]):
            err("UNTRUSTED", "无权查看该任务")
            return
        j(200, {"ok": True, "code": "OK", "data": {
            "transfer_id": tid, "state": tr["state"],
            "targets": {k: {"state": v["state"], "msg": v["msg"]}
                        for k, v in tr["targets"].items()}}})
        return

    if path == "/api/m/transfer/cancel" and handler.command == "POST":
        body = handler._read_json_body() or {}
        tid = str(body.get("transfer_id", ""))
        tr = ctx.router.get(tid) if getattr(ctx, "router", None) else None
        if tr is None:
            err("BAD_REQUEST", "任务不存在", 404)
            return
        if sess.get("device_id") not in (tr["sender_id"], *tr["targets"]):
            err("UNTRUSTED", "无权取消该任务")
            return
        ctx.router.cancel(tid)
        j(200, {"ok": True, "code": "OK", "data": {}})
        return

    if path == "/api/m/info" and handler.command == "GET":
        j(200, {"ok": True, "code": "OK", "data": {
            "host": _host_info(ctx), "session": {"id": sess["id"], "name": sess["name"],
                                                 "device_id": sess.get("device_id", "")},
            "policy": ctx.cfg.get("receive_mode", "open"),
            "policy_label": core.POLICY_LABELS.get(ctx.cfg.get("receive_mode", "open"), ""),
            "chunk_size": MOBILE_CHUNK}})
        return

    if path == "/api/m/dlticket" and handler.command == "POST":
        body = handler._read_json_body() or {}
        fid = str(body.get("id", ""))
        if not core.is_valid_file_id(fid):
            err("BAD_REQUEST", "文件标识非法", 400)
            return
        if mgr.outbox_file(sess["id"], fid) is None:
            err("UNTRUSTED", "文件不存在或未发送给本设备")
            return
        j(200, {"ok": True, "code": "OK",
                "data": {"ticket": mgr.new_dl_ticket(sess["id"], fid)}})
        return

    if path == "/api/m/files" and handler.command == "GET":
        j(200, {"ok": True, "code": "OK", "data": {"files": mgr.outbox(sess["id"])}})
        return

    if path == "/api/m/download" and handler.command == "GET":
        qs = urllib.parse.parse_qs(parsed.query)
        fid = qs.get("id", [""])[0]
        if not core.is_valid_file_id(fid):
            err("BAD_REQUEST", "文件标识非法", 400)
            return
        f = mgr.outbox_file(sess["id"], fid)
        if f is None:
            err("UNTRUSTED", "文件不存在或未发送给本设备")
            return
        p = Path(f["path"])
        if not p.is_file():
            err("BAD_REQUEST", "文件已被移动或删除", 404)
            return
        complete = _serve_file_range(handler, p)
        # V4.9.5：仅完整下载（非 Range 片段且全部字节写出无异常）才算确认。
        # 旧实现任意 GET（含 bytes=0-1 预览/断管）即 mark_fetched，
        # 暂存数秒后被清理，手机续传 404，文件永久丢失
        if complete and f.get("transfer_id") and getattr(ctx, "router", None):
            ctx.router.mark_fetched(f["transfer_id"],
                                    f.get("target_device_id", "") or sess.get("device_id", ""),
                                    fid)
        return

    if path == "/api/m/upload/init" and handler.command == "POST":
        body = handler._read_json_body()
        if not isinstance(body, dict):
            err("BAD_REQUEST", "请求非法", 400)
            return
        try:
            size = int(body.get("size", 0))
        except (TypeError, ValueError):
            size = 0
        ok, code, data = mgr.upload_init(sess, str(body.get("name", "")), size,
                                         targets=body.get("targets"))
        if not ok:
            err(code, data.get("msg", "初始化失败"), 400 if code == "BAD_REQUEST" else 403)
            return
        j(200, {"ok": True, "code": "OK", "data": data})
        return

    if path == "/api/m/upload/status" and handler.command == "GET":
        qs = urllib.parse.parse_qs(parsed.query)
        uid = qs.get("upload_id", [""])[0]
        if not core.is_valid_file_id(uid):
            err("BAD_REQUEST", "上传标识非法", 400)
            return
        ok, code, data = mgr.upload_status(sess, uid)
        if not ok:
            err(code, "上传不存在", 404)
            return
        j(200, {"ok": True, "code": "OK", "data": data})
        return

    if path == "/api/m/upload/chunk" and handler.command == "POST":
        qs = urllib.parse.parse_qs(parsed.query)
        uid = qs.get("upload_id", [""])[0]
        try:
            offset = int(qs.get("offset", ["-1"])[0])
        except ValueError:
            offset = -1
        try:
            length = int(handler.headers.get("Content-Length", 0) or 0)
        except (TypeError, ValueError):
            length = -1
        if not core.is_valid_file_id(uid) or offset < 0 or length < 0:
            handler._drain_body(length if length > 0 else 0)
            err("BAD_REQUEST", "上传标识、偏移或长度非法", 400)
            return
        ok, code, data = mgr.upload_chunk(sess, uid, offset, handler.rfile, length)
        if not ok:
            handler._drain_body(max(0, length))
            http = 409 if code == "NEED_CONFIRM" else (400 if code == "BAD_REQUEST" else 403)
            err(code, data.get("msg", "分片失败"), http)
            return
        if data.get("duplicate"):
            handler._drain_body(length)
        j(200, {"ok": True, "code": "OK", "data": data})
        return

    if path == "/api/m/upload/cancel" and handler.command == "POST":
        body = handler._read_json_body() or {}
        uid = str(body.get("upload_id", ""))
        if not core.is_valid_file_id(uid):
            err("BAD_REQUEST", "上传标识非法", 400)
            return
        ok, code, data = mgr.upload_cancel(sess, uid)
        if not ok:
            err(code, data.get("msg", "取消失败"), 404)
            return
        j(200, {"ok": True, "code": "OK", "data": data})
        return

    if path == "/api/m/upload/finish" and handler.command == "POST":
        body = handler._read_json_body()
        uid = str((body or {}).get("upload_id", ""))
        if not core.is_valid_file_id(uid):
            err("BAD_REQUEST", "上传标识非法", 400)
            return
        ok, code, data = mgr.upload_finish(sess, uid)
        if not ok:
            err(code, data.get("msg", "完成失败"), 400)
            return
        j(200, {"ok": True, "code": "OK", "data": data})
        return

    handler.send_error(404)


def _host_info(ctx) -> dict:
    return {"name": ctx.host_name, "version": core.APP_VERSION,
            "platform": core.APP_PLATFORM,
            "platform_label": core.PLATFORM_LABELS.get(core.APP_PLATFORM, core.APP_PLATFORM),
            "app": core.APP_NAME, "subtitle": core.APP_SUBTITLE}


def _serve_bytes(handler, code, ctype, data: bytes):
    handler.send_response(code)
    handler.send_header("Content-Type", ctype)
    handler.send_header("Content-Length", str(len(data)))
    handler.send_header("Cache-Control", "no-store")
    handler.send_header("Connection", "close")
    handler.end_headers()
    try:
        handler.wfile.write(data)
    except Exception:
        pass


def _serve_file_range(handler, p: Path) -> bool:
    """流式下载，支持 Range（断点续传 / 播放器拖动）。

    V4.9.5：返回"是否完整交付"——仅非 Range 全量请求且全部字节写出无异常
    才返回 True，供下载确认使用；片段请求/写失败一律 False。"""
    size = p.stat().st_size
    rng = handler.headers.get("Range", "")
    start, end = 0, size - 1
    partial = False
    if rng.startswith("bytes="):
        try:
            spec = rng[6:].split(",")[0].strip()
            a, _, b = spec.partition("-")
            if a:
                start = int(a)
                end = int(b) if b else size - 1
            elif b:
                start = max(0, size - int(b))
            partial = True
        except ValueError:
            start, end, partial = 0, size - 1, False
    if start >= size or start > end:
        handler.send_response(416)
        handler.send_header("Content-Range", f"bytes */{size}")
        handler.send_header("Connection", "close")
        handler.end_headers()
        return False
    end = min(end, size - 1)
    length = end - start + 1
    handler.send_response(206 if partial else 200)
    handler.send_header("Content-Type", "application/octet-stream")
    handler.send_header("Accept-Ranges", "bytes")
    handler.send_header("Content-Length", str(length))
    handler.send_header("Content-Disposition",
                        "attachment; filename*=UTF-8''" + urllib.parse.quote(p.name))
    if partial:
        handler.send_header("Content-Range", f"bytes {start}-{end}/{size}")
    handler.end_headers()
    written = 0
    try:
        with open(p, "rb") as f:
            f.seek(start)
            # V4.13.2：零拷贝推流（Windows TransmitFile / POSIX sendfile），
            # 手机端下载大文件时显著降低 CPU 占用；不可用自动回退分块读写。
            written = core.stream_file_to_socket(handler, f, length)
    except Exception:
        return False
    return (not partial) and written == length


_ICON_CACHE: dict = {}


def _icon_png(size: int) -> bytes:
    if size in _ICON_CACHE:
        return _ICON_CACHE[size]
    try:
        from PIL import Image
        import io
        src = core.resource_path("app_icon.png")
        img = Image.open(str(src)).convert("RGBA").resize((size, size), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, "PNG")
        data = buf.getvalue()
        _ICON_CACHE[size] = data
        return data
    except Exception:
        return b""


MANIFEST = {
    "name": "JDrop · 局域网传输助手",
    "short_name": "JDrop",
    "start_url": "/m",
    "scope": "/m",
    "display": "standalone",
    "background_color": "#E8EEF6",
    "theme_color": "#007AFF",
    "icons": [
        {"src": "/m/icon-192.png", "sizes": "192x192", "type": "image/png"},
        {"src": "/m/icon-512.png", "sizes": "512x512", "type": "image/png"},
    ],
}

# HTTP 环境下 Service Worker 不可注册（浏览器安全策略），注册失败静默降级；
# iOS 添加到主屏幕不依赖 SW。SW 仅做外壳缓存，不缓存任何文件数据。
SW_JS = """self.addEventListener('install',e=>self.skipWaiting());
self.addEventListener('activate',e=>e.waitUntil(clients.claim()));
self.addEventListener('fetch',e=>{const u=new URL(e.request.url);
if(u.pathname==='/m'||u.pathname.startsWith('/m/icon')||u.pathname==='/m/manifest.webmanifest'){
e.respondWith(caches.open('jdrop-shell-v530').then(c=>c.match(e.request).then(r=>{
const f=fetch(e.request).then(resp=>{if(resp.ok)c.put(e.request,resp.clone());return resp;}).catch(()=>r);
return r||f;})));}});"""


def build_mobile_html(ctx) -> bytes:
    host = _host_info(ctx)
    title = html.escape(f"{host['name']} · {host['platform_label']} · {host['version']}")
    # V5.3 / M-01：手机端四 Tab 原生 App 式页面独立维护，缺失时降级旧版
    try:
        v3 = Path(__file__).resolve().parent / "mobile_v3.html"
        if v3.is_file():
            return v3.read_text(encoding="utf-8").replace("__HOST__", title).encode("utf-8")
    except Exception:
        pass
    return (MOBILE_HTML.replace("__HOST__", title)).encode("utf-8")


MOBILE_HTML = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="default">
<meta name="apple-mobile-web-app-title" content="JDrop">
<meta name="theme-color" content="#007AFF">
<meta name="color-scheme" content="light dark">
<link rel="manifest" href="/m/manifest.webmanifest">
<link rel="apple-touch-icon" href="/m/apple-touch-icon.png">
<title>JDrop · 局域网传输助手</title>
<style>
:root{--bg:#E8EEF6;--card:#fff;--pri:#007AFF;--text:#172033;--muted:#64748B;--border:#D3DCE9;--ok:#15803D;--warn:#B45309;--danger:#DC2626}
@media(prefers-color-scheme:dark){:root{--bg:#10141C;--card:#1A2130;--text:#E6EAF2;--muted:#8B95A7;--border:#2A3346}}
*{box-sizing:border-box;margin:0;padding:0;-webkit-tap-highlight-color:transparent}
body{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;background:var(--bg);color:var(--text);min-height:100vh;padding:env(safe-area-inset-top) 16px calc(env(safe-area-inset-bottom) + 96px)}
.wrap{max-width:560px;margin:0 auto}
header{padding:20px 4px 12px}
header h1{font-size:20px;display:flex;align-items:center;gap:8px}
header .sub{color:var(--muted);font-size:12px;margin-top:4px}
.card{background:var(--card);border:1px solid var(--border);border-radius:16px;padding:16px;margin-top:12px}
.card h2{font-size:15px;margin-bottom:10px}
.muted{color:var(--muted);font-size:12px;line-height:1.6}
button{font:inherit;border:none;border-radius:12px;padding:12px 18px;background:var(--pri);color:#fff;font-size:15px;cursor:pointer}
button.ghost{background:transparent;color:var(--pri);border:1px solid var(--pri)}
button:disabled{opacity:.5}
input[type=text]{width:100%;font:inherit;padding:12px;border:1px solid var(--border);border-radius:12px;background:var(--bg);color:var(--text)}
.row{display:flex;gap:10px;align-items:center}
.file{display:flex;align-items:center;gap:10px;padding:10px 0;border-bottom:1px solid var(--border)}
.file:last-child{border-bottom:none}
.file .nm{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:14px}
.file .sz{color:var(--muted);font-size:12px;flex-shrink:0}
.file a{color:var(--pri);text-decoration:none;font-size:14px;flex-shrink:0}
.bar{height:6px;background:var(--bg);border-radius:3px;overflow:hidden;margin-top:6px}
.bar i{display:block;height:100%;background:var(--pri);width:0;transition:width .2s}
.tag{display:inline-block;font-size:11px;padding:2px 8px;border-radius:8px;background:var(--bg);color:var(--muted)}
.tag.ok{color:var(--ok)}.tag.warn{color:var(--warn)}.tag.err{color:var(--danger)}
#toast{position:fixed;left:50%;bottom:calc(env(safe-area-inset-bottom) + 32px);transform:translateX(-50%);background:rgba(23,32,51,.92);color:#fff;padding:10px 18px;border-radius:12px;font-size:13px;opacity:0;transition:opacity .25s;pointer-events:none;max-width:86vw;text-align:center}
#toast.show{opacity:1}
.hidden{display:none!important}
/* V4.15.1：file input 不再用 display:none —— 部分 iOS Safari/WebView 会拒绝
   对不可渲染 input 的程序化 click；改为视觉裁剪但仍参与渲染。*/
.pickfile{position:absolute;width:1px;height:1px;opacity:0;border:0;padding:0;margin:-1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap}
.stage{margin-top:12px}
.stage .hd{display:flex;justify-content:space-between;align-items:center;font-size:13px;color:var(--muted);margin-bottom:2px}
.stage .it{display:flex;gap:8px;align-items:center;padding:8px 10px;border:1px solid var(--border);border-radius:10px;margin-top:6px;font-size:14px}
.stage .it b{flex:1;min-width:0;font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.stage .it span{color:var(--muted);font-size:12px;flex:none}
.stage .it i{font-style:normal;color:var(--muted);font-size:12px;flex:none;padding:2px 8px;border:1px solid var(--border);border-radius:8px}
.notice{font-size:11px;color:var(--muted);line-height:1.7;padding:10px 4px}
.upitem{padding:10px 0;border-bottom:1px solid var(--border)}
.upitem:last-child{border-bottom:none}
.upitem .row{justify-content:space-between}
.dev{display:flex;align-items:center;gap:10px;min-height:48px;padding:10px 12px;border:1px solid var(--border);border-radius:12px;margin-top:8px;cursor:pointer;background:var(--card);color:var(--text)}
.dev.sel{border-color:var(--pri);box-shadow:0 0 0 1px var(--pri) inset}
.dev.off{opacity:.55}
.dev .nm{flex:1;min-width:0;font-size:14px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--text);font-weight:500}
.dev .ck{width:22px;height:22px;border-radius:50%;border:2px solid var(--muted);flex-shrink:0;display:flex;align-items:center;justify-content:center;font-size:13px;font-weight:700;color:#fff}
.dev.sel .ck{background:var(--pri);border-color:var(--pri)}
/* V4.16：固定发送栏——把「选文件→选设备→发送」三步收敛成一条常驻底栏 */
.sendbar{position:fixed;left:0;right:0;bottom:0;background:var(--card);border-top:1px solid var(--border);padding:12px 16px calc(env(safe-area-inset-bottom) + 12px);display:flex;gap:12px;align-items:center;box-shadow:0 -2px 14px rgba(0,0,0,.08);z-index:50}
.sendbar.hidden{display:none}
.sb-txt{flex:1;min-width:0;font-size:14px;color:var(--text);font-weight:500;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.sb-txt b{color:var(--pri)}
.sb-txt .off{color:var(--warn);font-weight:400;font-size:12px}
.sendbar button{flex-shrink:0;padding:12px 24px;font-size:15px}
.step{display:inline-flex;align-items:center;justify-content:center;width:22px;height:22px;border-radius:50%;background:var(--pri);color:#fff;font-size:13px;font-weight:700;margin-right:6px;vertical-align:middle}
</style>
</head>
<body>
<div class="wrap">
<header>
  <h1>📲 JDrop <span class="tag">局域网传输助手</span></h1>
  <div class="sub" id="hostline">__HOST__</div>
</header>

<!-- 配对页 -->
<div id="pair" class="card">
  <h2>接入这台电脑</h2>
  <p class="muted">在电脑端打开「手机互传」，用相机扫描二维码即可自动接入；若手动打开本页，请输入二维码下方显示的接入码。同一浏览器会自动恢复原设备；清除浏览器数据、无痕模式或换浏览器需重新扫码授权。</p>
  <div style="height:10px"></div>
  <input type="text" id="code" placeholder="接入码" autocomplete="off" autocapitalize="off">
  <div style="height:10px"></div>
  <div class="row">
    <input type="text" id="devname" placeholder="设备名称（如：我的 iPhone）" autocomplete="off">
  </div>
  <div style="height:12px"></div>
  <button id="pairbtn" style="width:100%">接 入</button>
</div>

<!-- 工作台 -->
<div id="app" class="hidden">
  <div class="card">
    <h2><span class="step">1</span>选择要发送的文件 <span class="tag" id="policy"></span></h2>
    <p class="muted">支持多选、拍照/录像；大文件自动分块，中断后回到本页可断点续传。</p>
    <div style="height:10px"></div>
    <div class="row">
      <button id="pick" style="flex:1">＋ 选择文件</button>
      <button id="pickcam" class="ghost" style="flex:1">📷 拍照 / 录像</button>
    </div>
    <input type="file" id="fileinput" multiple class="pickfile">
    <input type="file" id="caminput" accept="image/*,video/*" capture="environment" class="pickfile">
    <div class="stage" id="stage" style="display:none">
      <div class="hd"><span id="stagecount">待发送 0 个</span><span id="stageremove" style="cursor:pointer">清空</span></div>
      <div id="stagelist"></div>
    </div>
  </div>

  <div class="card">
    <h2><span class="step">2</span>选择接收设备 <span class="muted" id="selcount"></span></h2>
    <div id="devs"><p class="muted">设备列表加载中…</p></div>
  </div>

  <div class="card" id="upcard" style="display:none">
    <h2>传输进度</h2>
    <div id="uploads"></div>
  </div>

  <div class="card">
    <h2>电脑发来的文件</h2>
    <div id="downloads"><p class="muted">暂无文件。在电脑端「手机互传」窗口选择文件推送给本设备。</p></div>
  </div>

  <div class="card">
    <h2 style="font-size:14px">发文字 / 链接 <span class="tag">次级入口</span></h2>
    <div class="row">
      <input type="text" id="msgtext" placeholder="短文本或链接，发给已选设备" autocomplete="off">
      <button id="msgsend" class="ghost" style="flex-shrink:0">发送</button>
    </div>
    <div id="inbox" style="margin-top:8px"></div>
  </div>

  <div class="card">
    <div class="row" style="justify-content:space-between">
      <span class="muted" id="sessinfo"></span>
      <button class="ghost" id="leave" style="padding:8px 14px;font-size:13px">断开连接</button>
    </div>
  </div>
</div>

<!-- V4.16：固定发送栏（第 3 步，选够文件与设备后常驻底部） -->
<div id="sendbar" class="sendbar hidden">
  <div class="sb-txt" id="sbtxt"></div>
  <button id="stageconfirm" disabled>发送</button>
</div>

<p class="notice">🔒 数据仅在局域网内直传，不经过云端，无第三方统计。<br>
⚠️ 本连接为 HTTP 明文传输：接入码是访问授权，不是加密。请在可信的家庭 / 办公 WiFi 下使用，勿在公共陌生网络传输敏感文件。</p>
</div>
<div id="toast"></div>
<script>
'use strict';
const $=id=>document.getElementById(id);
// V4.9：长期身份优先。jdrop_cred/jdrop_dev 为长期凭证与设备 ID；旧 jdrop_token 自动升级。
if(!localStorage.getItem('jdrop_cred')&&localStorage.getItem('jdrop_token')){localStorage.setItem('jdrop_cred',localStorage.getItem('jdrop_token'));localStorage.removeItem('jdrop_token');localStorage.removeItem('jdrop_sid');}
const S={cred:localStorage.getItem('jdrop_cred')||'',dev:localStorage.getItem('jdrop_dev')||'',token:localStorage.getItem('jdrop_cred')||'',sid:localStorage.getItem('jdrop_sid')||'',chunk:4*1024*1024};
function toast(t){const e=$('toast');e.textContent=t;e.classList.add('show');clearTimeout(e._t);e._t=setTimeout(()=>e.classList.remove('show'),2600);}
function fmt(n){if(n>=1<<30)return(n/(1<<30)).toFixed(2)+' GB';if(n>=1<<20)return(n/(1<<20)).toFixed(1)+' MB';if(n>=1024)return(n/1024).toFixed(1)+' KB';return n+' B';}
async function api(path,opt={}){opt.headers=Object.assign({'X-M-Token':S.token},opt.headers||{});const r=await fetch(path,opt);let d={};try{d=await r.json();}catch(e){}if(r.status===403&&d.code==='UNTRUSTED'){clearAuth('凭证已失效或被吊销，请重新扫码授权');throw new Error(d.msg||'会话失效');}if(!r.ok)throw new Error(d.msg||('请求失败 '+r.status));return d.data;}
function clearAuth(msg){S.token='';S.sid='';S.cred='';S.dev='';localStorage.removeItem('jdrop_cred');localStorage.removeItem('jdrop_dev');localStorage.removeItem('jdrop_sid');for(const k in UPS)delete UPS[k];$('app').classList.add('hidden');$('pair').classList.remove('hidden');if(msg)toast(msg);}
function guessName(){const ua=navigator.userAgent;if(/iPhone/.test(ua))return'iPhone';if(/iPad/.test(ua))return'iPad';if(/Android/.test(ua)){const m=ua.match(/;\s*([^;)]+?)\s*(Build|\))/);return m?m[1].slice(0,24):'Android 手机';}return'手机浏览器';}
function saveIdentity(d){S.token=d.token;S.sid=d.session_id;S.cred=d.token;S.dev=d.device_id||'';localStorage.setItem('jdrop_cred',S.cred);localStorage.setItem('jdrop_dev',S.dev);localStorage.setItem('jdrop_sid',S.sid);}
async function pair(code){const name=$('devname').value.trim()||guessName();try{const r=await fetch('/api/m/pair',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({code,device_name:name,credential:S.cred})});const d=await r.json();if(!r.ok){toast(d.msg||'接入失败');return;}saveIdentity(d.data);enter(d.data);}catch(e){toast('网络错误：'+e.message);}}
async function resume(){const r=await fetch('/api/m/resume_session',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({credential:S.cred})});const d=await r.json();if(!r.ok){const e=new Error(d.msg||'恢复失败');e.code=d.code;throw e;}saveIdentity(d.data);enter(d.data);}
function enter(data){$('pair').classList.add('hidden');$('app').classList.remove('hidden');if(data&&data.host)$('hostline').textContent=data.host.name+' · '+data.host.platform_label+' · '+data.host.version;$('sessinfo').textContent='已接入 · '+(data&&data.name?data.name+' · ':'')+'身份长期保存于本浏览器';refreshInfo();refreshFiles();restoreUploads();refreshDevs();refreshInbox();}
async function refreshInfo(){try{const d=await api('/api/m/info');$('policy').textContent='接收策略：'+d.policy_label;$('hostline').textContent=d.host.name+' · '+d.host.platform_label+' · '+d.host.version;}catch(e){}}
async function refreshFiles(){try{const d=await api('/api/m/files');const box=$('downloads');if(!d.files.length){box.innerHTML='<p class="muted">暂无文件。在电脑端「手机互传」窗口选择文件推送给本设备。</p>';return;}box.innerHTML='';for(const f of d.files){const div=document.createElement('div');div.className='file';const nm=document.createElement('span');nm.className='nm';nm.textContent=f.name;const sz=document.createElement('span');sz.className='sz';sz.textContent=fmt(f.size);div.append(nm,sz);if(f.exists){const a=document.createElement('a');a.textContent='下载';a.href='#';a.download=f.name;a.onclick=async(ev)=>{ev.preventDefault();try{const t=await api('/api/m/dlticket',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:f.id})});const link=document.createElement('a');link.href='/api/m/download?id='+encodeURIComponent(f.id)+'&ticket='+encodeURIComponent(t.ticket);link.download=f.name;document.body.append(link);link.click();link.remove();}catch(e){toast('下载失败：'+e.message);}};div.append(a);}else{const t=document.createElement('span');t.className='tag err';t.textContent='已失效';div.append(t);}box.append(div);}}catch(e){}}
// ---- V4.9 统一设备列表与多目标（规范 §52/§92）----
const SEL=new Set();let DEVS=[];let HOSTDEV='';const OFFWARN={};
async function refreshDevs(){try{const d=await api('/api/m/devices');DEVS=d.devices||[];
if(!HOSTDEV){const h=DEVS.find(x=>x.is_host);HOSTDEV=h?h.id:'';if(HOSTDEV&&!SEL.size)SEL.add(HOSTDEV);}
for(const s of SEL){const dv=DEVS.find(x=>x.id===s);if(dv&&!dv.online&&!OFFWARN[s]){OFFWARN[s]=1;toast('已选设备「'+dv.name+'」离线：发送时将失败或等待其恢复，不会静默改目标');}}
renderDevs();}catch(e){}}
function renderDevs(){const box=$('devs');box.innerHTML='';
if(!DEVS.length){box.innerHTML='<p class="muted">暂无其他可达设备。</p>';}
for(const d of DEVS){const row=document.createElement('div');row.className='dev'+(SEL.has(d.id)?' sel':'')+(d.online?'':' off');
row.innerHTML='<span class="ck">'+(SEL.has(d.id)?'✓':'')+'</span><span class="nm"></span><span class="tag">'+(d.kind==='web'?'网页设备':'电脑')+'</span><span class="tag '+(d.online?'ok':'err')+'">'+(d.online?'● 在线':'● 离线')+'</span>';
row.querySelector('.nm').textContent=d.name;
row.onclick=()=>{if(!d.online){toast('「'+d.name+'」离线，不能选为目标');return;}if(SEL.has(d.id))SEL.delete(d.id);else SEL.add(d.id);renderDevs();};
box.append(row);}
$('selcount').textContent='已选 '+SEL.size+' 台';updateSendBar();}
function devName(id){const d=DEVS.find(x=>x.id===id);return d?d.name:id.slice(0,6);}
async function pollTransfer(u,tid){const t0=Date.now();const tick=async()=>{if(!UPS[u.uid])return;if(Date.now()-t0>24*3600*1000){u.msg='投递仍在后台进行，结果稍后在电脑记录中查看';upRow(u);saveUps();return;}try{const d=await api('/api/m/transfer/status?transfer_id='+encodeURIComponent(tid));
const ent=Object.entries(d.targets||{});const term=ent.filter(([k,v])=>['完成','失败','拒绝','取消'].includes(v.state));
u.msg=ent.map(([k,v])=>devName(k)+'：'+v.state+(v.msg&&v.state==='失败'?'（'+v.msg+'）':'')).join('；');
if(term.length===ent.length&&ent.length){const bad=term.filter(([k,v])=>v.state!=='完成').length;u.state=bad?'partial':'done';u.msg=(bad?'部分目标未完成：':'全部目标已接收：')+u.msg;upRow(u);saveUps();return;}
upRow(u);}catch(e){if(/不存在|404|失效/.test(e.message||'')){u.state='error';u.msg='任务已过期或被清理';upRow(u);saveUps();return;}}setTimeout(tick,2000);};tick();}// ---- 上传队列（含断点续传）----
const UPS={};
function saveUps(){const o={};for(const k in UPS){const u=UPS[k];if(u.file)o[k]={uid:u.uid,name:u.name,size:u.size,state:u.state};}sessionStorage.setItem('jdrop_ups',JSON.stringify(o));}
function upRow(u){let row=$('up_'+u.uid);if(!row){row=document.createElement('div');row.className='upitem';row.id='up_'+u.uid;row.innerHTML='<div class="row"><span class="nm" style="flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;font-size:14px"></span><span class="tag"></span></div><div class="bar"><i></i></div><div class="muted st" style="margin-top:4px"></div>';$('uploads').prepend(row);}row.querySelector('.nm').textContent=u.name;const tag=row.querySelector('.tag');tag.textContent=u.state==='done'?'已完成':u.state==='partial'?'部分失败':u.state==='routed'?'投递中':u.state==='pending'?'等待电脑确认':u.state==='denied'?'已拒绝':u.state==='error'?'失败':fmt(u.size);tag.className='tag '+(u.state==='done'?'ok':u.state==='pending'||u.state==='routed'?'warn':u.state==='denied'||u.state==='error'||u.state==='partial'?'err':'');row.querySelector('.bar i').style.width=(u.size?Math.min(100,(u.offset||0)*100/u.size):0)+'%';row.querySelector('.st').textContent=u.msg||'';const uc=$('upcard');if(uc)uc.style.display=Object.keys(UPS).length?'':'none';return row;}
async function startUpload(file,existingUid){if(!SEL.size){toast('请先选择接收设备');return;}const uid=existingUid||null;let d=null;if(uid){try{d=await api('/api/m/upload/status?upload_id='+uid);d.upload_id=uid;d.size=file.size;d.name=file.name;d.chunk_size=S.chunk;}catch(e){delete UPS[uid];d=null;}}if(!d){try{d=await api('/api/m/upload/init',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name:file.name,size:file.size,targets:Array.from(SEL)})});}catch(e){toast(file.name+'：'+e.message);return;}}const u=UPS[d.upload_id]={uid:d.upload_id,file,name:file.name,size:file.size,offset:d.offset||0,state:d.state||'receiving',msg:''};upRow(u);saveUps();if(u.state==='pending'){pollPending(u);return;}runUpload(u);}
async function pollPending(u){upRow(u);const tick=async()=>{if(!UPS[u.uid])return;try{const d=await api('/api/m/upload/status?upload_id='+u.uid);u.offset=d.offset;if(d.state==='receiving'){u.state='receiving';u.msg='电脑已同意，开始传输';upRow(u);runUpload(u);return;}if(d.state==='denied'){u.state='denied';u.msg='电脑端已拒绝接收';upRow(u);saveUps();return;}u.msg='等待电脑端确认…';upRow(u);}catch(e){u.state='error';u.msg=e.message;upRow(u);return;}setTimeout(tick,2500);};tick();}
async function runUpload(u){u.state='receiving';while(u.offset<u.size){const end=Math.min(u.offset+S.chunk,u.size);const blob=u.file.slice(u.offset,end);try{const r=await fetch('/api/m/upload/chunk?upload_id='+u.uid+'&offset='+u.offset,{method:'POST',headers:{'X-M-Token':S.token,'Content-Type':'application/octet-stream'},body:blob});const d=await r.json();if(!r.ok){if(r.status===409){u.state='pending';u.msg='等待电脑端确认…';upRow(u);setTimeout(()=>pollPending(u),1500);return;}throw new Error(d.msg||'分片失败');}u.offset=d.data.offset;u.msg='传输中 '+fmt(u.offset)+' / '+fmt(u.size);upRow(u);}catch(e){u.state='error';u.msg='中断：'+e.message+'（回到本页可续传）';upRow(u);saveUps();const retry=async()=>{await new Promise(r=>setTimeout(r,3000));if(!UPS[u.uid]||u.state!=='error')return;try{const d=await api('/api/m/upload/status?upload_id='+u.uid);if(d.state==='receiving'){u.offset=d.offset;u.state='receiving';u.msg='已重连，续传中';runUpload(u);return;}if(d.state==='pending'){u.state='pending';pollPending(u);return;}}catch(e2){}retry();};retry();return;}}
try{const d=await api('/api/m/upload/finish',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({upload_id:u.uid})});u.offset=u.size;
if(d.routed){u.state='routed';u.msg='已上传网关，正在投递到目标…';upRow(u);saveUps();toast(u.name+' 已上传网关');pollTransfer(u,d.transfer_id);}
else{u.state='done';u.msg='已保存到电脑接收目录';upRow(u);saveUps();toast(u.name+' 发送完成');}
refreshInfo();}catch(e){u.state='error';u.msg=e.message;upRow(u);}}
function restoreUploads(){try{const o=JSON.parse(sessionStorage.getItem('jdrop_ups')||'{}');const pend=Object.values(o).filter(x=>x.state!=='done'&&x.state!=='denied'&&x.state!=='routed'&&x.state!=='partial');if(pend.length)toast('有 '+pend.length+' 个未完成任务：重新选择同一文件即可断点续传');for(const p of pend){const u=UPS[p.uid]={uid:p.uid,file:null,name:p.name,size:p.size,offset:0,state:'error',msg:'中断任务：重新选择同一文件续传'};upRow(u);}}catch(e){}}
$('pick').onclick=()=>$('fileinput').click();
$('pickcam').onclick=()=>$('caminput').click();
const UPQ=[];let upRunning=false;const sleepMs=ms=>new Promise(r=>setTimeout(r,ms));
/* V4.15.1：先入「待发送清单」，用户点确认后才入队上传 */
const STAGE=[];
function fmtSize(n){if(n>=1073741824)return (n/1073741824).toFixed(2)+' GB';if(n>=1048576)return (n/1048576).toFixed(1)+' MB';if(n>=1024)return (n/1024).toFixed(0)+' KB';return n+' B';}
function renderStage(){const box=$('stage'),list=$('stagelist');if(!STAGE.length){box.style.display='none';list.innerHTML='';updateSendBar();return;}box.style.display='';let total=0;list.innerHTML='';for(let i=0;i<STAGE.length;i++){const it=STAGE[i];total+=it.file.size;const d=document.createElement('div');d.className='it';const b=document.createElement('b');b.textContent=it.file.name;const sz=document.createElement('span');sz.textContent=fmtSize(it.file.size);const rm=document.createElement('i');rm.textContent='移除';rm.onclick=(()=>{const idx=i;return()=>{STAGE.splice(idx,1);renderStage();};})();d.append(b,sz,rm);list.append(d);}$('stagecount').textContent='待发送 '+STAGE.length+' 个 · '+fmtSize(total);updateSendBar();}
/* V4.16：固定发送栏——实时汇总「N 个文件 · M 台设备」，缺条件即禁用并提示 */
function updateSendBar(){const bar=$('sendbar'),btn=$('stageconfirm'),txt=$('sbtxt');if(!bar||!btn||!txt)return;if(!STAGE.length){bar.classList.add('hidden');btn.disabled=true;return;}bar.classList.remove('hidden');const nd=SEL.size;let off=false;for(const id of SEL){const dv=DEVS.find(x=>x.id===id);if(dv&&!dv.online){off=true;break;}}let t='<b>'+STAGE.length+'</b> 个文件 · <b>'+nd+'</b> 台设备';if(!nd)t+=' <span class="off">请先选接收设备</span>';else if(off)t+=' <span class="off">含离线设备</span>';txt.innerHTML=t;btn.textContent='发送 '+STAGE.length;btn.disabled=!nd;}
function stageFiles(list,kind){const arr=Array.from(list||[]);let skip=0;for(const f of arr){if(!f.size){skip++;continue;}if(STAGE.some(x=>x.file===f))continue;STAGE.push({file:f,kind:kind||'file'});}if(skip)toast(skip+' 个文件大小为 0（可能 iCloud/云盘未下载），已跳过；请先下载到本机再发送');renderStage();}
function handleFiles(list){stageFiles(list,'file');}
function waitUp(uid){return new Promise(res=>{const t=()=>{const u=UPS[uid];if(!u||u.state==='done'||u.state==='error'||u.state==='denied'||u.state==='partial'){res();return;}setTimeout(t,400);};t();});}
async function pumpUp(){if(upRunning)return;upRunning=true;try{while(UPQ.length){const f=UPQ.shift();const dup=Object.values(UPS).find(u=>u.name===f.name&&u.size===f.size&&(u.state==='receiving'||u.state==='pending'||u.state==='error'));const before=new Set(Object.keys(UPS));await startUpload(f,dup?dup.uid:null);let uid=dup?dup.uid:null;for(const k of Object.keys(UPS)){if(!before.has(k)){uid=k;break;}}if(uid&&UPS[uid])await waitUp(uid);await sleepMs(400);}}finally{upRunning=false;}}
$('fileinput').onchange=e=>{const fs=Array.from(e.target.files||[]);e.target.value='';stageFiles(fs,'file');};
$('caminput').onchange=e=>{const fs=Array.from(e.target.files||[]);e.target.value='';stageFiles(fs,'photo');};
$('stageremove').onclick=()=>{if(!STAGE.length)return;STAGE.length=0;renderStage();toast('已清空待发送清单');};
$('stageconfirm').onclick=()=>{if(!SEL.size){toast('请先选择接收设备');return;}if(!STAGE.length){toast('请先选择文件');return;}const n=STAGE.length;for(const it of STAGE){UPQ.push(it.file);}STAGE.length=0;renderStage();toast('已加入上传队列：'+n+' 个文件');pumpUp();};
$('pairbtn').onclick=()=>{const c=$('code').value.trim();if(!c){toast('请输入接入码');return;}pair(c);};
$('leave').onclick=()=>{clearAuth();toast('已断开本设备连接');};
$('msgsend').onclick=async()=>{const t=$('msgtext').value.trim();if(!t){toast('请输入文字或链接');return;}if(!SEL.size){toast('请先选择接收设备');return;}try{await api('/api/m/message/send',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({text:t,targets:Array.from(SEL)})});$('msgtext').value='';toast('文字已发送');refreshInbox();}catch(e){toast(e.message);}};
async function refreshInbox(){try{const d=await api('/api/m/message/inbox');const box=$('inbox');const ms=(d.messages||[]).slice(-5).reverse();box.innerHTML='';for(const m of ms){const p=document.createElement('p');p.className='muted';p.textContent=(m.from_name||'对方')+'：'+(m.text||'');box.append(p);}}catch(e){}}
// 扫码直达：#c=<接入码>；已有长期凭证时随码提交，服务端恢复原设备而非新建
const m=location.hash.match(/c=([A-Za-z0-9_-]+)/);
if(m){history.replaceState(null,'',location.pathname);pair(m[1]);}
else if(S.cred){resume().catch(e=>{if(e.code==='UNTRUSTED'){clearAuth('凭证已失效，请重新扫码');}else{$('pair').classList.remove('hidden');toast('网络暂不可用：身份已保留，正在自动重试');let delay=4000;const rt=()=>{if(!S.cred)return;resume().then(()=>{}).catch(()=>{delay=Math.min(delay*2,60000);setTimeout(rt,delay);});};setTimeout(rt,delay);}});}
// V4.9.7：前后台感知——后台暂停轮询省电，回前台立即刷新（网络恢复感知更快）
setInterval(()=>{if(S.token&&!document.hidden){refreshFiles();refreshDevs();}},5000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&S.token){refreshInfo();refreshFiles();refreshDevs();refreshInbox();}});
window.addEventListener('online',()=>{if(S.token){refreshInfo();refreshFiles();refreshDevs();}});
if('serviceWorker'in navigator){navigator.serviceWorker.register('/m/sw.js').catch(()=>{});}
</script>
</body>
</html>"""
