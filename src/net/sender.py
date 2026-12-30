# -*- coding: utf-8 -*-
"""发送引擎与撤回。"""

import copy
import ctypes
import hashlib
import html
import http.client
import ipaddress
import json
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import time as _t
import urllib.parse
import uuid
from collections import deque
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


try:
    import winsound
except Exception:
    winsound = None

# ---- V4.6.7 已交付逻辑 / 资源模块（同目录，打包后位于 _MEIPASS 根） ----
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    import file_categories
    import time_service
    import single_instance
    import system_info
    import avatar_library
    import app_icon
    import system_notify
except Exception:  # pragma: no cover - 模块缺失时退化为内置最小桩，避免 import 崩溃
    file_categories = None
    time_service = None
    single_instance = None
    system_info = None
    avatar_library = None
    app_icon = None
    system_notify = None

from core.base import *  # noqa: F401,F403  基础层全量再导出
from .files import *  # noqa: F401,F403
from core.fs import *  # noqa: F401,F403
from core.tasks import *  # noqa: F401,F403

def friendly_send_error(e: BaseException) -> str:
    """把连接类异常翻译成用户能读懂的失败原因（V4.9.4）。"""
    s = str(e)
    if isinstance(e, ConnectionError) or any(k in s for k in ("10061", "10054", "10053")) \
            or "refused" in s.lower() or "reset" in s.lower():
        return "目标设备离线或连接中断"
    if isinstance(e, socket.timeout) or isinstance(e, TimeoutError) or "timed out" in s.lower() or "超时" in s:
        return "连接目标设备超时"
    if "No route" in s or "10051" in s or "10065" in s or "unreachable" in s.lower() or "Name or service" in s:
        return "无法到达目标设备（网络不可达）"
    if "WinError" in s:
        return f"网络错误（{s.split(']')[0].strip('[')}）"
    return s[:120] or "发送失败"


def adaptive_chunk_size(speed_win, cfg: dict) -> int:
    """V5.3 / T-09：按实测吞吐自适应 1~8 MiB 块；设置 chunk_size_lock=1 时锁定。"""
    if cfg and cfg.get("chunk_size_lock"):
        return int(CHUNK_SIZE)
    if not speed_win or len(speed_win) < 3:
        return CHUNK_SIZE
    try:
        t0, b0 = speed_win[0]
        t1, b1 = speed_win[-1]
        dt = t1 - t0
        if dt <= 0:
            return CHUNK_SIZE
        mbps = (b1 - b0) / dt / (1024 * 1024)
        if mbps < 8:
            return 1024 * 1024       # 弱网 1 MiB，降低单片重传代价
        if mbps > 60:
            return 8 * 1024 * 1024   # 千兆局域网 8 MiB，降低 syscall 开销
    except Exception:
        pass
    return CHUNK_SIZE


class SenderEngine:
    """发送端：每任务一个 worker，目标维度并发 2，同一目标内文件串行。"""

    def __init__(self, ctx, tasks: TaskManager):
        self.ctx = ctx
        self.tasks = tasks
        self._cancel = set()
        self._pause = {}
        self._lock = threading.Lock()

    def request_cancel(self, task_id: str, notify_peer: bool = True):
        """V5.3 / C-01 + C-03：置代次取消令牌 + 唤醒全部等待点 + 通知接收端。"""
        with self._lock:
            self._cancel.add(task_id)
        CANCELS.cancel(task_id, "user_cancel")
        # V4.9.5：暂停中的任务必须被唤醒，否则 worker 永远卡在 pause_ev.wait()，
        # 信号量泄漏，两个并发槽占满后所有发送全局停摆
        ev = self._pause.get(task_id)
        if ev is not None:
            ev.set()
        # V4.9.6："等待接收"阶段取消——置终态并唤醒 wait_request 事件，
        # worker 不再空等 REQUEST_TTL（300s）占住并发槽
        try:
            with self.tasks.lock:
                t = self.tasks.tasks.get(task_id)
                if t and t.get("request_state") == "等待确认":
                    t["request_state"] = "已取消"
                    t["updated"] = now_str()
                    self.tasks._persist()
            self.tasks.wake_request(task_id)
        except Exception:
            pass
        # V5.3 / C-01：通知对端立即释放 .part / 配额 / incoming_views
        if notify_peer:
            try:
                t = self.tasks.get(task_id) or {}
                ip, port = t.get("target_ip"), t.get("target_port")
                if ip and port:
                    import net.cancel_registry as creg
                    threading.Thread(
                        target=creg.cancel_remote,
                        args=(ip, port, {"task_id": task_id,
                                         "scope": "whole",
                                         "from_id": self.ctx.cfg.get("device_id", ""),
                                         "reason": "user_cancel"}),
                        daemon=True).start()
            except Exception:
                pass

    def clear_flags(self, task_id: str):
        """V4.9.5：重试前清除取消/暂停残留（旧实现 _cancel 只增不减）。"""
        with self._lock:
            self._cancel.discard(task_id)
        self._pause.pop(task_id, None)
        CANCELS.clear(task_id)
        REGISTRY.clear(task_id)
        EVENTS.reset(task_id)

    def request_stop_receive(self, task_id: str, peer_ip: str = "",
                             peer_port: int = 0, file_id: str = ""):
        """V5.3 / C-06：接收端停止接收，通知发送端立即中断。"""
        CANCELS.cancel(task_id, "receiver_stop")
        if peer_ip and peer_port:
            import net.cancel_registry as creg
            return creg.cancel_remote(
                peer_ip, peer_port,
                {"task_id": task_id, "file_id": file_id, "scope": "whole",
                 "from_id": self.ctx.cfg.get("device_id", ""),
                 "reason": "receiver_stop"})
        return {"ok": False, "reason": "no_target"}

    def toggle_pause(self, task_id: str, pause: bool):
        ev = self._pause.setdefault(task_id, threading.Event())
        if pause:
            ev.clear()
        else:
            ev.set()

    def _is_cancelled(self, task_id: str) -> bool:
        with self._lock:
            return task_id in self._cancel

    def start_task(self, task: dict):
        threading.Thread(target=self._worker, args=(task,), daemon=True).start()

    def _worker(self, task: dict):
        task_id = task["task_id"]
        sem = self.tasks._sem
        conn_holder = {}   # V4.9.7：keep-alive 连接持有（finally 兜底关闭）
        sem.acquire()
        try:
            if self._is_cancelled(task_id):
                self._finalize_terminal(task_id, STATUS_CANCELLED, "已取消")
                return

            # 目标需要申请：先 /api/request，等待回调
            # V4.9.5：条件模式不再每批都弹确认——先直传，接收端超限回
            # NEED_CONFIRM 时才转申请流程（三态策略恢复设计语义）
            peer = self.ctx.discovery.resolve_target(task["target_id"])
            peer_mode = (peer or {}).get("mode", POLICY_OPEN)

            # V4.13.2：准入预检（P0）。先在 0 字节处问清楚"能不能发"，
            # 取代"整包推完 → 被拒 → 排空 → 批准 → 从 0 重传一遍"的旧路径。
            # 对端为旧版本（无此接口）时返回 unknown，退回下面的 peer_mode 推断。
            decision, pre_msg, _pre = self._preflight(task)
            if decision == "reject":
                self._finalize_terminal(task_id, STATUS_FAILED,
                                        pre_msg or "对方拒绝接收")
                return
            if decision == "need_confirm" and not task.get("grant_id"):
                if not self._request_and_wait(task):
                    return
            elif decision == "unknown" and peer_mode == POLICY_ASK \
                    and not task.get("grant_id"):
                if not self._request_and_wait(task):
                    return

            self.tasks.update(task_id, status="排队")

            # 文件夹整包：先同步目录清单（建空目录 + 校验相对路径）
            if task.get("dirs") or any(f.get("rel") for f in task["files"]):
                manifest_payload = {
                    "task_id": task_id, "from_id": self.ctx.cfg["device_id"],
                    "dirs": task.get("dirs", []),
                    "files": [{"rel": f.get("rel", f["name"]), "name": f["name"],
                               "size": f["size"], "sha256": f["sha256"]}
                              for f in task["files"]],
                }
                try:
                    http_post_json(task["target_ip"], task["target_port"],
                                   "/api/folder-manifest", manifest_payload)
                except Exception:
                    pass

            speed_win = deque(maxlen=30)
            self.tasks.update(task_id, status="传输中")
            recorded: set = set()
            for f in task["files"]:
                if self._is_cancelled(task_id):
                    self._finalize_terminal(task_id, STATUS_CANCELLED, "已取消")
                    return
                if f.get("status") == "已完成":
                    continue
                ok, reason = self._send_one_retry(task, f, speed_win, conn_holder)
                # V4.9.5：条件模式超限被拒 → 转申请流程，批准后自动续发
                if not ok and reason == "NEED_CONFIRM" and not task.get("grant_id"):
                    if self._request_and_wait(task):
                        ok, reason = self._send_one_retry(task, f, speed_win, conn_holder)
                if not ok:
                    # V4.9.4：失败/取消都写台账——记录页必须能看见"发了什么、结果如何"
                    if self._is_cancelled(task_id):
                        self._finalize_terminal(task_id, STATUS_CANCELLED, "已取消")
                    else:
                        # V4.9.6：内部哨兵串不再原样漏给用户
                        if reason == "NEED_CONFIRM":
                            reason = "对方授权已失效，请重新发送申请"
                        self._finalize_terminal(task_id, STATUS_FAILED, reason)
                    return
                self.tasks.set_file(task_id, f["file_id"], status="已完成",
                                    done_bytes=f["size"])
                self._record_sent(task_id, only_status="已完成", skip=recorded)
                recorded.add(f["file_id"])
            self.tasks.update(task_id, status="已完成")
            self._emit_terminal(task_id)
        except Exception as exc:
            # V4.9.6：worker 顶层兜底——任何未捕获异常不能再让线程静默死亡
            # （任务永久卡"传输中"、不发终态、占住并发槽）
            network_tools.log.error("sender worker crashed: %s", exc, exc_info=True)
            try:
                self._finalize_terminal(
                    task_id, STATUS_FAILED,
                    f"内部错误：{exc.__class__.__name__}")
            except Exception:
                pass
        finally:
            if hasattr(self, "_watchdog"):
                self._watchdog.unwatch(task_id)
            self._drop_conn(conn_holder)
            sem.release()
            # V4.9.5：终态后清理标志，避免 _cancel/_pause 无界增长与重试残留
            with self._lock:
                self._cancel.discard(task_id)
            self._pause.pop(task_id, None)

    def _notify_pause(self, task: dict, paused: bool) -> None:
        """V4.13.2：把暂停/恢复状态通知接收端（失败静默，不影响主流程）。"""
        try:
            key = str(task.get("task_id") or "")
            if not key:
                return
            p = {"task_id": key, "paused": bool(paused),
                 "from_id": self.ctx.cfg["device_id"]}
            http_post_json(task["target_ip"], task["target_port"],
                           "/api/pause", p, timeout=3)
        except Exception:
            pass

    def _preflight(self, task: dict) -> tuple:
        """V4.13.2：发送前准入预检。返回 (decision, msg, data)。

        decision: "accept" / "need_confirm" / "reject" / "unknown"
        - 对端不支持该接口（404/异常/非本协议响应）→ "unknown"，调用方走旧流程；
        - 预检失败不阻塞传输：任何异常都降级为 unknown，绝不因预检本身导致发不出去。
        """
        files = [f for f in task.get("files", []) if f.get("status") != "已完成"]
        if not files:
            return "accept", "", {}
        payload = {
            "task_id": task["task_id"],
            "from_id": self.ctx.cfg["device_id"],
            "grant_id": task.get("grant_id", ""),
            "files": [{"name": f.get("name", ""),
                       "size": f.get("size", 0),
                       "sha256": f.get("sha256", ""),
                       "rel": f.get("rel", "")} for f in files[:512]],
        }
        try:
            status, res = http_post_json(task["target_ip"], task["target_port"],
                                         "/api/upload/preflight", payload, timeout=8)
        except Exception:
            return "unknown", "", {}
        if status != 200 or not isinstance(res, dict):
            return "unknown", "", {}
        data = res.get("data") or {}
        decision = str(data.get("decision") or "").strip().lower()
        if decision not in ("accept", "need_confirm", "reject"):
            return "unknown", "", {}
        return decision, str(data.get("msg") or res.get("msg") or ""), data

    def _request_and_wait(self, task: dict) -> bool:
        """V4.9.5：发送申请并等待接收方决定；批准返回 True（grant_id 已写入任务）。"""
        task_id = task["task_id"]
        self.tasks.update(task_id, status="等待接收", request_state="等待确认")
        files_meta = [{"name": f["name"], "size": f["size"],
                       "sha256": f["sha256"], "rel": f.get("rel", f["name"])}
                      for f in task["files"]]
        payload = {
            "task_id": task_id, "from_id": self.ctx.cfg["device_id"],
            "from_name": self.ctx.host_name, "files": files_meta,
            "message": task.get("message", ""), "sent_at": time.time(),
        }
        try:
            http_post_json(task["target_ip"], task["target_port"],
                           "/api/request", payload)
        except Exception:
            self._finalize_terminal(task_id, STATUS_FAILED, "申请发送失败（目标离线）")
            return False
        self.tasks.update(task_id, status="等待接收")
        got = self.tasks.wait_request(task_id, REQUEST_TTL)
        t = self.tasks.get(task_id)
        if not got or not t or t.get("request_state") != "已允许":
            state = t.get("request_state") if t else "已过期"
            if state in ("null", "等待确认"):
                state = "已过期"
            # V4.9.6：等待中取消即时收口，不再卡满 300 秒占并发槽
            if state == "已取消" or self._is_cancelled(task_id):
                self._finalize_terminal(task_id, STATUS_CANCELLED, "已取消")
                return False
            self._finalize_terminal(
                task_id,
                STATUS_REFUSED if state == "已拒绝" else STATUS_FAILED,
                "对方未允许本次发送")
            return False
        return True

    def _finalize_terminal(self, task_id: str, status: str, message: str = ""):
        """V4.9.4：任务进入非完成终态的统一收口。
        - 把所有未完成的文件标成同一终态（否则后面未轮到的文件永远停在"排队"，
          记录页/对话框都看不到它们）；
        - 全量写台账（已完成的保留"已送达"，其余按终态）；
        - 推 task_terminal 事件让对话框/记录页立刻刷新。"""
        t = self.tasks.get(task_id)
        if not t:
            return
        file_status = STATUS_CANCELLED if status == STATUS_CANCELLED else (
            STATUS_REFUSED if status == STATUS_REFUSED else STATUS_FAILED)
        for f in t.get("files", []):
            if f.get("status") != "已完成":
                self.tasks.set_file(task_id, f["file_id"], status=file_status)
        self.tasks.update(task_id, status=status, message=message)
        self._record_sent(task_id)
        self._emit_terminal(task_id)

    def _emit_terminal(self, task_id: str):
        """V4.9.4：任务终态显式推事件，对话框/记录页同步收口。"""
        t = self.tasks.get(task_id)
        if t:
            self.tasks.event_queue.put({"type": "task_terminal", "task_id": task_id,
                                        "status": t.get("status", "")})

    def _negotiate_resume(self, task: dict, f: dict) -> int:
        """向接收端协商断点偏移；失败/无残留返回 0。"""
        try:
            conn = http.client.HTTPConnection(
                task["target_ip"], task["target_port"], timeout=15)
            q = (f"/api/resume?task_id={urllib.parse.quote(task['task_id'])}"
                 f"&file_id={urllib.parse.quote(f['file_id'])}"
                 f"&size={f['size']}&sha={f['sha256']}")
            conn.request("GET", q)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", "ignore")
            conn.close()
            data = json.loads(raw)
            return int((data.get("data") or {}).get("offset", 0) or 0)
        except Exception:
            return 0

    @staticmethod
    def _drop_conn(conn_holder):
        if conn_holder is not None:
            conn = conn_holder.pop("conn", None)
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def _send_one(self, task, f, speed_win):
        ok, reason, _transient = self._send_one_ex(task, f, speed_win)
        return ok, reason

    def _send_one_ex(self, task, f, speed_win, conn_holder=None):
        """V4.9.7：返回 (ok, reason, transient)——瞬态网络错误由
        _send_one_retry 自动重试续传（STATUS_RECONNECT 语义落地）。"""
        task_id = task["task_id"]
        path = Path(f["path"])
        if not path.is_file():
            return False, "本地文件不存在或已被删除", False
        # 发送前校验源文件未变，变更/删除则拒绝续发
        # V4.9.4 速度：准备阶段已算过 sha256，这里不再对整个文件重算（1.2GB 多读两遍）；
        # 改为"大小 + 修改时间 + 文件名"三重比对，任一变化才回退到全量摘要校验。
        try:
            st_ = path.stat()
            cur_size = st_.st_size
            if cur_size != f["size"]:
                return False, "源文件大小已变化，已取消发送", False
            if f.get("src_mtime") and abs(float(f["src_mtime"]) - st_.st_mtime) < 0.01:
                pass   # 未修改，沿用准备阶段摘要
            elif sha256_file(path) != f["sha256"]:
                return False, "源文件内容已变更，已取消发送", False
        except Exception as e:
            return False, f"源文件校验失败：{e}", False

        resume_offset = self._negotiate_resume(task, f)
        if resume_offset > f["size"]:
            resume_offset = 0
        # V5.3 / C-03 + T-02：代次取消令牌 + 无进展看门狗
        tok = CANCELS.get(task_id, create=True)
        if tok.cancelled:
            return False, "已取消", False
        if not hasattr(self, "_watchdog"):
            self._watchdog = ProgressWatchdog(
                lambda tid: self.request_cancel(tid, notify_peer=False))
            self._watchdog.start()
        self._watchdog.watch(task_id, CHUNK_SIZE)
        # V4.9.5：不再无条件 set()——传输开始前/文件间隙点的"暂停"必须保留
        pause_ev = self._pause.get(task_id)
        if pause_ev is None:
            pause_ev = threading.Event()
            pause_ev.set()
            self._pause[task_id] = pause_ev
        conn = None
        if conn_holder is not None:
            conn = conn_holder.get("conn")   # V4.9.7：同任务多文件复用 keep-alive
        try:
            if conn is None:
                conn = http.client.HTTPConnection(
                    task["target_ip"], task["target_port"], timeout=60)
                # V4.9.4 速度：TCP_NODELAY 关 Nagle（2MiB 块本身就是大包，Nagle 只增加延迟），
                # 发送缓冲提到 4MiB 减少阻塞等待
                try:
                    conn.connect()
                    sock = conn.sock
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    try:
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 * 1024 * 1024)
                    except OSError:
                        pass
                except Exception:
                    pass
            rel = f.get("rel", "")
            headers = {
                "Content-Type": "application/octet-stream",
                "X-Task-Id": task_id,
                "X-File-Id": f["file_id"],
                "X-File-Name": urllib.parse.quote(f["name"]),
                "X-Rel-Path": urllib.parse.quote(rel),
                "X-From": urllib.parse.quote(self.ctx.host_name),
                "X-From-Id": self.ctx.cfg["device_id"],
                "X-JDrop-Sender-Port": str(getattr(self.ctx, "http_port", 8765) or 8765),
                "X-Size": str(f["size"]),
                "X-Sha256": f["sha256"],
                "X-Resume": "1" if resume_offset > 0 else "0",
            }
            # V4.9.7：文件可携带文字备注（随传输头送达，接收台账/记录页显示）；
            # 按感知簇截断，避免把 emoji/ZWJ 序列切出孤立代理对
            note = str(task.get("note", "") or task.get("message", "") or "").strip()
            if note:
                note = "".join(split_graphemes(note)[:200])
                headers["X-Note"] = urllib.parse.quote(note)
            if task.get("grant_id"):
                headers["X-Grant-Id"] = task["grant_id"]
            remaining = f["size"] - resume_offset
            conn.putrequest("POST", "/upload")
            for k, v in headers.items():
                conn.putheader(k, v)
            conn.putheader("Content-Length", str(max(0, remaining)))
            conn.endheaders()

            sent = 0
            t0 = time.time()
            last_push = 0.0
            with open(path, "rb") as fp:
                if resume_offset > 0:
                    fp.seek(resume_offset)
                while sent < remaining:
                    if not pause_ev.is_set():
                        self.tasks.update(task_id, status=STATUS_PAUSED)
                        # V4.13.2：声明暂停并每 30 秒续期，接收端据此跳过 120s
                        # 读超时判死，暂停再久也不会被踢下线。
                        self._notify_pause(task, True)
                        last_hb = time.monotonic()
                        # V4.9.5：带超时轮询，暂停中也能响应取消（双保险）
                        # V5.3 / C-03：用 CancelToken.sleep 保证 0.5s 内收口
                        while not pause_ev.is_set():
                            if self._is_cancelled(task_id) or tok.cancelled:
                                self._notify_pause(task, False)
                                self._drop_conn(conn_holder)
                                return False, "已取消", False
                            if time.monotonic() - last_hb >= PAUSE_NOTIFY_INTERVAL:
                                last_hb = time.monotonic()
                                self._notify_pause(task, True)
                            pause_ev.wait(0.25)
                        self._notify_pause(task, False)
                        self.tasks.update(task_id, status="传输中")
                    if self._is_cancelled(task_id) or tok.cancelled:
                        # V4.9.7：取消路径显式关闭连接（不再积压半开 socket）
                        self._drop_conn(conn_holder)
                        return False, "已取消", False
                    # V5.3 / T-09：按实测吞吐自适应块大小（1MiB ~ 8MiB），
                    # 弱网降块降延迟，千兆局域网升块减 syscall；设置可锁定
                    chunk_sz = adaptive_chunk_size(speed_win, self.ctx.cfg)
                    chunk = fp.read(min(chunk_sz, remaining - sent))
                    if not chunk:
                        break
                    # V5.3 / T-03：发送超时与总时长上限，避免假死链路卡满并发槽
                    conn.sock.settimeout(max(30.0, min(120.0, len(chunk) / 65536.0)))
                    conn.send(chunk)
                    sent += len(chunk)
                    self._watchdog.progress(task_id, len(chunk))
                    done = resume_offset + sent
                    speed_win.append((time.time(), done))
                    speed = 0.0
                    if len(speed_win) >= 2:
                        _t0, b0 = speed_win[0]
                        t1, b1 = speed_win[-1]
                        dt = t1 - _t0
                        if dt > 0:
                            speed = (b1 - b0) / dt
                    eta = (f["size"] - done) / speed if speed > 0 else None
                    # V4.9.7：进度字段一律走持锁 set_file（250ms 节流）——
                    # 彻底移除 worker 对 f 的无锁直写（持久化竞态根因）
                    now_t = time.monotonic()
                    if now_t - last_push >= 0.25 or done >= f["size"]:
                        last_push = now_t
                        self.tasks.set_file(task_id, f["file_id"], done_bytes=done,
                                            speed=speed, eta=eta)
                        self.ctx.event_queue.put({
                            "type": "progress", "task_id": task_id,
                            "file_id": f["file_id"], "done_bytes": done,
                            "total_bytes": f["size"], "t": time.time()})
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", "ignore")
            # V4.9.8：keep-alive 真生效——服务端对 /upload 成功响应保持连接，
            # will_close=False 时把【打开的】连接存回 holder（4.9.7 误存已关闭连接）
            if not resp.will_close and conn_holder is not None:
                conn_holder["conn"] = conn
            else:
                try:
                    conn.close()
                except Exception:
                    pass
                if conn_holder is not None:
                    conn_holder["conn"] = None
            try:
                result = json.loads(raw)
            except Exception:
                result = {"ok": False, "msg": raw}
            if resp.status == 200 and result.get("ok"):
                return True, "ok", False
            # V4.9.5：条件模式超限哨兵，worker 据此转申请流程
            if result.get("code") == "NEED_CONFIRM":
                return False, "NEED_CONFIRM", False
            return False, result.get("msg", f"HTTP {resp.status}"), False
        except Exception as e:
            self._drop_conn(conn_holder)
            # V4.9.4：对话里给用户看的是可读原因，不裸露 WinError/套接字错误码
            reason = friendly_send_error(e)
            s = str(e).lower()
            transient = isinstance(e, (socket.timeout, TimeoutError, ConnectionError,
                                       ConnectionResetError, BrokenPipeError)) or any(
                m in s for m in ("timed out", "timeout", "10054", "10060", "10053",
                                 "connection reset", "broken pipe",
                                 "connection aborted", "远程主机强迫关闭"))
            return False, reason, transient

    def _send_one_retry(self, task, f, speed_win, conn_holder):
        """V4.9.7 稳定性双星：瞬态网络错误（WiFi 抖动/半开连接）自动重试，
        接收端已有 .part 偏移，重发经 X-Resume 断点续传；取消随时中断。
        V4.9.8：成功即恢复「传输中」（4.9.7 卡在「等待重连」的显示失真修复）。"""
        reason = ""
        for attempt in range(4):   # V5.0.3：瞬态重试 3→4 次，弱网/WiFi 抖动更稳
            ok, reason, transient = self._send_one_ex(task, f, speed_win, conn_holder)
            if ok:
                self.tasks.update(task["task_id"], status="传输中")
                return True, "ok"
            if not transient or attempt == 3:
                return False, reason
            if self._is_cancelled(task["task_id"]):
                return False, "已取消"
            self.tasks.update(task["task_id"], status=STATUS_RECONNECT)
            delay = min(4.0, 1.0 * (2 ** attempt))   # 退避封顶 4s，避免长断连时干等
            tok = CANCELS.get(task["task_id"], create=True)
            if not tok.sleep(delay):
                self._drop_conn(conn_holder)
                return False, "已取消"
        return False, reason

    _FILE_STATUS_TO_RECORD = {"已完成": "已送达", STATUS_FAILED: "发送失败",
                              STATUS_CANCELLED: "已取消", STATUS_REFUSED: "已拒绝"}

    def _record_sent(self, task_id: str, only_status=None, skip: set = ()):
        """V4.9.4：写发送台账（幂等，按 file_id 去重）。
        - 每个文件完成即落一条（不再等整包成功），失败/取消也落一条带状态；
        - 从 TaskManager 实时读取，不依赖 worker 持有的快照。"""
        task = self.tasks.get(task_id)
        if not task:
            return
        # V4.9.5：路径锁内读-改-写，多发送 worker 并发完成不再互相覆盖丢记录
        with _path_lock(SENT_RECORDS_PATH):
            records = load_json(SENT_RECORDS_PATH, [])
            existing = {r.get("id") for r in records}
            now = now_str()
            n = 0
            for f in task.get("files", []):
                fid = f.get("file_id")
                if not fid or fid in existing or fid in skip:
                    continue
                st = f.get("status")
                rec_status = self._FILE_STATUS_TO_RECORD.get(st)
                if rec_status is None:
                    continue
                if only_status is not None and st != only_status:
                    continue
                records.append({
                    "id": fid, "name": f.get("name", ""),
                    "target_name": task.get("target_name", ""),
                    "target_id": task.get("target_id", ""),   # V4.9.7：peer 过滤按 id
                    "target_ip": task.get("target_ip", ""),
                    "target_port": task.get("target_port", 0),
                    "time": now, "size": f.get("size", 0),
                    "ts_epoch": int(_t.time() * 1000),   # V4.15.1 F5
                    "status": rec_status, "sender_id": self.ctx.cfg["device_id"],
                    "task_id": task_id,
                    "note": str(task.get("note", "") or "")[:200],   # V4.9.6
                    "fail_reason": task.get("message", "") if st == STATUS_FAILED else "",
                })
                existing.add(fid)
                n += 1
            if n:
                save_json_atomic(SENT_RECORDS_PATH, records)


def recall_file(record: dict, device_id: str, on_done, sender_port: int = 8765):
    def worker():
        try:
            body = json.dumps({"file_id": record["id"],
                                "from_id": device_id}).encode("utf-8")
            conn = http.client.HTTPConnection(
                record["target_ip"], record["target_port"], timeout=30)
            conn.putrequest("POST", "/recall")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(len(body)))
            # V5.3 / C-05：告知接收端回调地址，撤回结果才能真正回传发送方
            conn.putheader("X-JDrop-Sender-Port", str(sender_port))
            conn.endheaders()
            conn.send(body)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", "ignore")
            conn.close()
            try:
                result = json.loads(raw)
            except Exception:
                result = {"ok": False, "msg": raw}
            on_done(resp.status == 200 and result.get("ok"),
                    result.get("msg", ""))
        except Exception as e:
            on_done(False, str(e))
    threading.Thread(target=worker, daemon=True).start()


def cancel_recall_request(record: dict, device_id: str, on_done=None):
    """V5.3 / C-09：撤销待确认的撤回请求。"""
    def worker():
        ok = False
        try:
            body = json.dumps({"file_id": record.get("id", record.get("file_id", "")),
                               "from_id": device_id}).encode("utf-8")
            conn = http.client.HTTPConnection(
                record["target_ip"], record["target_port"], timeout=10)
            conn.request("POST", "/api/recall/cancel", body=body,
                         headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            resp.read(65536)
            ok = resp.status < 400
            conn.close()
        except Exception:
            pass
        if on_done:
            on_done(ok)
    threading.Thread(target=worker, daemon=True).start()

__all__ = [k for k in list(globals()) if not k.startswith('__')]
