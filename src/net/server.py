# -*- coding: utf-8 -*-
"""HTTP 服务：路由、上传接收、预检、暂停。"""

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
from .sender import *  # noqa: F401,F403
from core.grants import *  # noqa: F401,F403
from core.quota import *  # noqa: F401,F403
from core.tasks import *  # noqa: F401,F403
from core.fs import *  # noqa: F401,F403
from core.messages import *  # noqa: F401,F403

def make_handler(ctx):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        rbufsize = 4 * 1024 * 1024   # V4.9.4 速度：接收缓冲 4MiB，减少小读次数
        wbufsize = 256 * 1024
        # V4.9.5：socket 读超时——对端休眠/拔网线（无 FIN/RST）时，
        # 旧实现 rfile.read 无限阻塞，接收线程/.part/配额预留永久挂起。
        # 超时走"中断保留续传"路径，释放预留，线程回收。
        timeout = 120

        def setup(self):
            super().setup()
            # V4.9.4 速度：接收端 TCP_NODELAY + 4MiB 接收缓冲，与发送端对齐
            try:
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
            except OSError:
                pass

        def log_message(self, *args):
            pass

        def handle_one_request(self):
            """V4.6.7：单请求级兜底。任何未预期异常都回 500 并记录，不让 ThreadingHTTPServer
            的工作线程因 traceback 直接断连，保证后续请求继续被服务。"""
            try:
                super().handle_one_request()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                raise
            except Exception as error:
                log_crash("http", error, f"{self.command} {self.path}")
                try:
                    self._json(500, {"ok": False, "code": "INTERNAL",
                                     "msg": "服务端内部错误", "data": {}})
                except Exception:
                    pass

        def _share_dir(self) -> Path:
            return Path(ctx.cfg["share_dir"])

        def _safe_path(self, name: str):
            p = (self._share_dir() / Path(name).name).resolve()
            base = self._share_dir().resolve()
            if base not in p.parents and p != base:
                return None
            return p

        def _json(self, code: int, obj: dict, keep: bool = False):
            """keep=True 时保持 HTTP/1.1 连接（V4.9.8：仅用于已完整消费
            请求体的 200 成功响应——/upload 多文件 keep-alive 热路径；
            错误/策略路径仍断开，防止未排空的请求体导致连接失步）。"""
            out = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(out)))
            if not keep:
                self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(out)
            except Exception:
                pass

        def _respond_policy(self, code: int, msg: str):
            code_map = {"UNTRUSTED": 403, "LOCKED": 403, "NEED_CONFIRM": 409,
                        "GRANT_INVALID": 403, "BAD_REQUEST": 400,
                        "HASH_MISMATCH": 500, "RATE_LIMITED": 429,
                        "HASH_RECALL_WINDOW": 403, "INTERNAL": 500}
            self._json(code_map.get(code, 403),
                       {"ok": False, "code": code, "msg": msg, "data": {}})

        # ---------- V4.9：Host / Origin 校验（防 DNS rebinding / 跨站，规范 §6） ----------
        def _allowed_hosts(self) -> set:
            hosts = {"127.0.0.1", "localhost", "::1", "[::1]",
                     socket.gethostname().lower()}
            for card in getattr(ctx.discovery, "interfaces", ()) or ():
                ip = str(card.get("IP", "")).lower()
                if ip:
                    hosts.add(ip)
            for extra in (ctx.cfg.get("qr_bind_ip", ""), get_default_ip() or ""):
                if extra:
                    hosts.add(str(extra).lower())
            hosts.discard("")
            return hosts

        @staticmethod
        def _host_only(value: str) -> str:
            v = value.strip().lower()
            if v.startswith("["):
                return v[1:v.index("]")] if "]" in v else v
            if v.count(":") == 1:
                return v.split(":", 1)[0]
            return v

        def _guard(self) -> bool:
            host = self._host_only(self.headers.get("Host") or "")
            if not host or host not in self._allowed_hosts():
                self._json(403, {"ok": False, "code": "BAD_HOST",
                                 "msg": "Host 不在本机允许入口内", "data": {}})
                return False
            origin = self.headers.get("Origin")
            if origin:
                try:
                    pu = urllib.parse.urlparse(origin)
                    oh = self._host_only(pu.netloc)
                    port = pu.port or (80 if pu.scheme == "http" else 443)
                    listen = self.server.server_address[1]
                    if pu.scheme != "http" or oh not in self._allowed_hosts() or port != listen:
                        raise ValueError(origin)
                except Exception:
                    self._json(403, {"ok": False, "code": "BAD_ORIGIN",
                                     "msg": "跨站请求被拒绝", "data": {}})
                    return False
            return True

        # ---------- GET ----------
        def do_GET(self):
            if not self._guard():
                return
            parsed = urllib.parse.urlparse(self.path)
            # V4.9：跨网关控制通道（HMAC 签名 + 信任记忆）
            if parsed.path.startswith("/api/gw/"):
                import gateway_link
                ctx.federation.handle(self, ctx, parsed)
                return
            # V4.9：手动直连 / 网关发现的身份探针（仅私网）
            if parsed.path == "/api/whoami":
                import ipaddress
                try:
                    addr = ipaddress.ip_address(self.client_address[0])
                    priv = addr.is_private or addr.is_loopback or addr.is_link_local
                except ValueError:
                    priv = False
                if not priv:
                    self._json(403, {"ok": False, "msg": "仅限局域网"})
                    return
                self._json(200, {"ok": True, "data": {
                    "id": ctx.cfg["device_id"], "name": ctx.host_name,
                    "fp": device_fingerprint(), "version": APP_VERSION,
                    "platform": APP_PLATFORM}})
                return
            # V4.8.3：手机网页接入（PWA）——独立模块处理，含私有网段/凭证校验
            if parsed.path == "/m" or parsed.path.startswith("/m/") \
                    or parsed.path.startswith("/api/m/"):
                import mobile_web
                mobile_web.handle(self, ctx, parsed)
                return
            share_on = bool(ctx.cfg.get("web_share_enabled", False))
            if parsed.path in ("/", "/index.html"):
                if not share_on:
                    body = ("<!doctype html><meta charset='utf-8'>"
                            "<h3>网页临时共享已关闭</h3>"
                            "<div>仅在明确开启并选定文件后，方可通过凭证访问。</div>")
                    body = body.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    try:
                        self.wfile.write(body)
                    except Exception:
                        pass
                    return
                body = build_index_html(ctx.cfg, ctx.host_name)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except Exception:
                    pass
                return
            if parsed.path == "/api/resume":
                self._handle_resume_query(parsed)
                return
            if parsed.path.startswith("/download/"):
                name = urllib.parse.unquote(parsed.path[len("/download/"):])
                token = urllib.parse.parse_qs(parsed.query).get("token", [""])[0]
                if not share_on or not verify_web_share(token, name):
                    self._json(403, {"ok": False, "code": "UNTRUSTED",
                                     "msg": "共享凭证无效或已过期/撤销", "data": {}})
                    return
                p = self._safe_path(name)
                if not p or not p.is_file():
                    self.send_error(404, "File Not Found")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition",
                                 "attachment; filename*=UTF-8''" + urllib.parse.quote(p.name))
                self.send_header("Content-Length", str(p.stat().st_size))
                self.end_headers()
                # V4.13.2：零拷贝推流（Windows TransmitFile / POSIX sendfile）
                try:
                    with open(p, "rb") as f:
                        stream_file_to_socket(self, f, p.stat().st_size)
                except OSError:
                    pass
                return
            self.send_error(404)

        # ---------- POST ----------
        def do_POST(self):
            if not self._guard():
                return
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/whoami":
                self._json(200, {"ok": True, "data": {
                    "id": ctx.cfg["device_id"], "name": ctx.host_name,
                    "fp": device_fingerprint(), "version": APP_VERSION,
                    "platform": APP_PLATFORM,
                    # V4.9.5：手动直连也能拿到接收策略与群聊能力
                    "mode": ctx.cfg.get("receive_mode", POLICY_OPEN),
                    "group_chat": 1}})
                return
            # V4.9：跨网关控制通道
            if path.startswith("/api/gw/"):
                import gateway_link
                ctx.federation.handle(self, ctx, urllib.parse.urlparse(self.path))
                return
            # V4.8.3：手机网页接入 API
            if path.startswith("/api/m/") or path == "/m" or path.startswith("/m/"):
                import mobile_web
                mobile_web.handle(self, ctx, urllib.parse.urlparse(self.path))
                return
            # V4.13.2：暂停声明——让接收端不要把"用户暂停"当成连接中断
            if path == "/api/pause":
                self._handle_pause()
                return
            # V5.3 / C-01：双向取消（发送端取消通知接收端 / 接收端停止通知发送端）
            if path == "/api/transfer/cancel":
                self._handle_transfer_cancel()
                return
            # V5.3 / C-05：撤回结果回传发送方 + 撤销待确认撤回
            if path == "/api/recall/callback":
                self._handle_recall_callback()
                return
            if path == "/api/recall/cancel":
                self._handle_recall_cancel()
                return
            if path == "/recall":
                self._handle_recall()
                return
            if path == "/api/recall/confirm":
                self._handle_recall_confirm()
                return
            if path == "/upload":
                self._handle_upload()
                return
            # V4.13.2：准入预检——只带元数据，不产生文件、不占配额
            if path == "/api/upload/preflight":
                self._handle_preflight()
                return
            if path == "/api/request":
                self._handle_request()
                return
            if path == "/api/request/callback":
                self._handle_callback()
                return
            if path == "/api/folder-manifest":
                self._handle_folder_manifest()
                return

            # >>> MSG_ROUTES_BEGIN
            if path == "/api/message":
                self._handle_message()
                return
            if path == "/api/message/receipt":
                self._handle_message_receipt()
                return
            if path == "/api/message/recall":
                self._handle_message_recall()
                return
            # <<< MSG_ROUTES_END

            self.send_error(404)

        # ---------- /api/resume 断点续传偏移协商 ----------
        def _handle_resume_query(self, parsed):
            qs = urllib.parse.parse_qs(parsed.query)
            task_id = qs.get("task_id", [""])[0]
            file_id = qs.get("file_id", [""])[0]
            try:
                size = int(qs.get("size", ["0"])[0])
            except ValueError:
                size = 0
            sha = qs.get("sha", [""])[0].strip().lower()
            # V4.7.1（V47-04）：file_id 参与路径拼接，非法直接拒绝，杜绝 ../ 穿越
            if not is_valid_file_id(file_id):
                self._respond_policy("BAD_REQUEST", "文件标识非法")
                return
            share_dir = self._share_dir()
            # V4.13.2：命名与上传路径保持一致（有摘要即内容寻址）
            part, meta = part_paths(share_dir, file_id, sha, size)
            offset = calc_resume_offset(part, load_json(meta, {}), size, sha, task_id)
            self._json(200, {"ok": True, "code": "OK",
                             "data": {"offset": offset}})

        # ---------- /api/folder-manifest 文件夹清单（建空目录 + 校验相对路径） ----------
        def _handle_folder_manifest(self):
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "清单不是合法 JSON")
                return
            dirs = body.get("dirs", []) or []
            files = body.get("files", []) or []
            if not isinstance(dirs, list) or not isinstance(files, list):
                self._respond_policy("BAD_REQUEST", "清单结构不正确")
                return
            for d in dirs:
                dp, reason = self._resolve_rel_dir(str(d))
                if dp is None:
                    self._respond_policy("BAD_REQUEST", f"目录非法：{reason}")
                    return
            for f in files:
                rel = str(f.get("rel", ""))
                parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
                dp, reason = self._resolve_rel_dir(parent)
                if dp is None:
                    self._respond_policy("BAD_REQUEST", f"文件路径非法：{reason}")
                    return
            self._json(200, {"ok": True, "code": "OK", "msg": "目录清单已接收",
                             "data": {"dirs": len(dirs), "files": len(files)}})

        # ---------- /api/pause 暂停声明（V4.13.2） ----------
        def _handle_pause(self):
            """发送端暂停/恢复时声明，避免接收端把暂停当断连。

            请求体：{"task_id": "...", "file_id": "...", "paused": true|false}
            发送端每 30 秒续期一次；进程消失后登记 75 秒自动失效。
            """
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "暂停声明不是合法 JSON")
                return
            key = str(body.get("task_id") or body.get("file_id") or "")
            if not key:
                self._respond_policy("BAD_REQUEST", "缺少任务标识")
                return
            mark_pause(key, bool(body.get("paused", True)))
            self._json(200, {"ok": True, "code": "OK", "msg": "ok", "data": {}})

        def _await_pause_release(self, key: str, token=None) -> bool:
            """读超时后调用：若对端在暂停，阻塞等待直到恢复或登记过期。

            V5.3 / C-03：等待可被 CancelToken 在 0.5s 内打断。
            返回 True 表示"对方仍在暂停且登记有效，可以继续读"；
            返回 False 表示登记已失效（对端进程消失或从未声明/已取消），按原逻辑判中断。
            """
            if not is_paused(key):
                return False
            deadline = time.monotonic() + PAUSE_MAX_WAIT
            while time.monotonic() < deadline:
                if token is not None and token.cancelled:
                    return False
                time.sleep(0.25)
                if not is_paused(key):
                    # 恢复：重置 socket 超时，继续本次读取
                    try:
                        self.connection.settimeout(self.timeout)
                    except OSError:
                        pass
                    return True
            return False

        # ---------- V5.3 / C-01 双向取消 ----------
        def _handle_transfer_cancel(self):
            """{"task_id"|"file_id", "scope", "from_id", "reason"} → 幂等收口。"""
            import net.cancel_registry as creg
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "取消请求不是合法 JSON")
                return
            tid = str(body.get("task_id") or "")
            fid = str(body.get("file_id") or "")
            if not tid and not fid:
                self._respond_policy("BAD_REQUEST", "缺少任务或文件标识")
                return
            reason = str(body.get("reason") or "user_cancel")
            CANCELS.cancel(tid or fid, reason)
            res = creg.cancel_active(tid, fid, reason)
            ctx.event_queue.put({
                "type": "transfer_cancelled", "task_id": tid, "file_id": fid,
                "reason": reason, "from": str(body.get("from_id", "")),
                "count": res["cancelled"]})
            self._json(200, {"ok": True, "code": "OK", "msg": "已取消",
                             "data": res})

        # ---------- V5.3 / C-05 撤回结果回传与撤销 ----------
        def _handle_recall_callback(self):
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "撤回回调不是合法 JSON")
                return
            fid = str(body.get("file_id") or "")
            state = str(body.get("state") or "")
            if not fid:
                self._respond_policy("BAD_REQUEST", "缺少文件标识")
                return
            ctx.event_queue.put({
                "type": "recall_result", "file_id": fid, "state": state,
                "name": str(body.get("name", "")),
                "from": str(body.get("sender_id", ""))})
            self._json(200, {"ok": True, "code": "OK", "data": {}})

        def _handle_recall_cancel(self):
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "撤销撤回请求不是合法 JSON")
                return
            fid = str(body.get("file_id") or "")
            from_id = str(body.get("from_id") or "")
            state = RECALLS.cancel_request(fid, from_id)
            pending = load_json(RECALL_PENDING_PATH, {})
            if fid in pending and pending[fid].get("sender_id") == from_id:
                pending.pop(fid, None)
                save_json_atomic(RECALL_PENDING_PATH, pending)
            ctx.event_queue.put({"type": "recall_result", "file_id": fid,
                                 "state": state, "name": ""})
            self._json(200, {"ok": True, "code": "OK", "data": {"state": state}})

        # ---------- /api/upload/preflight 准入预检（V4.13.2） ----------
        def _handle_preflight(self):
            """只收元数据、不读文件体，回答"能不能发、要不要申请、磁盘够不够"。

            动机：旧流程下超过当日阈值的文件，发送端必须先把整个文件推完，
            接收端 decide_policy() 才返回 NEED_CONFIRM 并把 body 全部排空丢弃；
            用户批准后发送端再从 0 重传一遍——一个大文件白跑两趟。预检把
            这个判断提前到 0 字节处。
            """
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "预检内容不是合法 JSON")
                return
            files = body.get("files") or []
            if not isinstance(files, list):
                files = []
            from_id = str(body.get("from_id", ""))
            task_id = str(body.get("task_id", ""))
            grant_id = str(body.get("grant_id", "") or "")
            quota = getattr(ctx, "quota", None)
            limit = single_file_limit(ctx.cfg)

            decision, code, msg = "accept", "OK", "可以接收"
            needed = 0
            for f in files[:512]:
                if not isinstance(f, dict):
                    continue
                name = str(f.get("name", ""))
                try:
                    size = int(f.get("size") or 0)
                except (TypeError, ValueError):
                    size = 0
                sha = str(f.get("sha256", "") or "").strip().lower()
                ok_name, safe_name, reason = sanitize_received_name(name)
                if not ok_name:
                    decision, code, msg = "reject", "BAD_REQUEST", reason
                    break
                if limit > 0 and size > limit:
                    decision, code, msg = ("reject", "BAD_REQUEST",
                                           f"单个文件超过接收上限（{limit / 1024 ** 3:.0f} GB）")
                    break
                meta = {"name": safe_name, "size": size, "sha256": sha,
                        "file_id": "", "rel": str(f.get("rel", "") or "")}
                ok, c, m = decide_policy(ctx.cfg, quota, from_id, task_id, meta, grant_id)
                if not ok:
                    decision = "need_confirm" if c == "NEED_CONFIRM" else "reject"
                    code, msg = c, m
                    break
                needed += max(0, size)

            free = 0
            try:
                share_dir = self._share_dir()
                share_dir.mkdir(parents=True, exist_ok=True)
                free = shutil.disk_usage(share_dir).free
                parts_bytes = 0
                for pp in share_dir.glob("*.part"):
                    try:
                        parts_bytes += pp.stat().st_size
                    except OSError:
                        pass
                reserved_bytes = 0
                if quota is not None:
                    try:
                        reserved_bytes = int(quota.reserved_total() or 0)
                    except Exception:
                        reserved_bytes = 0
                free -= max(parts_bytes, reserved_bytes)
            except Exception:
                free = needed
            if decision == "accept" and needed > free:
                decision, code, msg = "reject", "INTERNAL", "磁盘空间不足，无法接收"

            self._json(200, {"ok": True, "code": "OK", "msg": msg,
                             "data": {"decision": decision, "code": code,
                                      "msg": msg, "needed_bytes": needed,
                                      "free_bytes": max(0, int(free)),
                                      "single_limit": limit}})

        # ---------- /upload 流式接收 ----------
        def _handle_upload(self):
            headers = self.headers
            file_id = headers.get("X-File-Id", "") or str(uuid.uuid4())
            # V4.7.1（V47-04）：白名单校验，拒绝目录穿越字符
            if not is_valid_file_id(file_id):
                self._drain_body(int(headers.get("Content-Length", 0) or 0))
                self._respond_policy("BAD_REQUEST", "文件标识非法")
                return
            from_id = headers.get("X-From-Id", "")
            from_name = clamp_display_name(urllib.parse.unquote(headers.get("X-From", "同事")))
            task_id = headers.get("X-Task-Id", "")
            grant_id = headers.get("X-Grant-Id", "")
            fname = urllib.parse.unquote(headers.get("X-File-Name", "received.bin"))
            try:
                declared_size = int(headers.get("X-Size", "0") or "0")
            except ValueError:
                declared_size = 0
            declared_sha = headers.get("X-Sha256", "").strip().lower()

            file_meta = {"name": fname, "size": declared_size,
                         "sha256": declared_sha, "file_id": file_id}

            # 1. 文件名 / 路径安全校验（先于策略，拒绝越界与设备名）
            ok_name, safe_name, reason = sanitize_received_name(fname)
            if not ok_name:
                self._drain_body(int(headers.get("Content-Length", 0) or 0))
                self._respond_policy("BAD_REQUEST", reason)
                return
            fname = safe_name

            rel_raw = urllib.parse.unquote(headers.get("X-Rel-Path", "") or "")
            # V4.9.7：备注独立解析——不再借用 clamp_display_name（空值 fallback
            # "同事" 污染台账、32 字截断破坏 200 字语义），两端显示保持一致
            note = urllib.parse.unquote(headers.get("X-Note", "") or "")
            # V4.9.8：与发送端一致按感知簇截 200（旧字符切片会把 emoji 截半）
            note = "".join(split_graphemes(note)[:200]).replace("\x00", "").strip()
            # V4.9.5：授权清单按相对路径建键，文件夹内同名文件不再互相串扰
            file_meta["rel"] = rel_raw
            rel_parent = rel_raw.rsplit("/", 1)[0] if "/" in rel_raw else ""
            dest_dir, rel_reason = self._resolve_rel_dir(rel_parent)
            if dest_dir is None:
                self._drain_body(int(headers.get("Content-Length", 0) or 0))
                self._respond_policy("BAD_REQUEST", rel_reason)
                return
            # 可选分类归档：单文件按类型落子目录；文件夹清单保持原相对结构
            if ctx.cfg.get("archive_by_category") and not rel_parent \
                    and file_categories is not None:
                cat = file_categories.classify(fname)
                sub = file_categories.CATEGORY_NAMES.get(cat, "其他")
                dest_dir = dest_dir / sub
                dest_dir.mkdir(parents=True, exist_ok=True)

            # 2. 三态策略校验，先于读取 body
            quota = getattr(ctx, "quota", None)
            ok, code, msg = decide_policy(
                ctx.cfg, quota, from_id, task_id, file_meta, grant_id)
            if not ok:
                # V4.9.5：按 Content-Length 排空（续传时 body 只有 size-offset，
                # 旧实现按 declared_size 多读 offset 字节，挂到对端超时且错误原因失真）
                self._drain_body(int(headers.get("Content-Length", 0) or 0))
                self._respond_policy(code, msg)
                return

            share_dir = self._share_dir()
            share_dir.mkdir(parents=True, exist_ok=True)

            part_path, meta_path = part_paths(share_dir, file_id,
                                              declared_sha, declared_size)
            stem = part_path.name[:-len(".part")]

            # V4.9.5：同一临时文件互斥，拒绝在途重复请求（防 .part 交叉写入）
            # V4.13.2：锁键由 file_id 改为临时文件主名——内容寻址后两个不同
            # file_id 可能指向同一个 .part，仍按 file_id 加锁会双双写坏文件。
            up_lock = _upload_lock(stem)
            if not up_lock.acquire(blocking=False):
                self._drain_body(int(headers.get("Content-Length", 0) or 0))
                self._respond_policy("INTERNAL", "同一文件正在接收中，请稍后重试")
                return

            # 断点续传：比对已存在 .part 的任务元数据（大小/摘要），一致则续传偏移
            # V4.9.7：前缀哈希改后台线程——旧实现同步整读 .part，1GB 残留阻塞
            # 接收 5~15 秒且期间连接无人读；改为收数与哈希并行，最终摘要汇合校验
            # V4.13.2：若新命名下没有残留，尝试从旧命名（. <file_id>.part）迁移，
            # 让升级前未完成的续传点不丢失。
            _migrate_legacy_part(share_dir, file_id, part_path, meta_path,
                                 declared_sha, declared_size)
            resume_offset = 0
            meta = {}
            if part_path.exists() and meta_path.exists():
                meta = load_json(meta_path, {})
                resume_offset = calc_resume_offset(part_path, meta, declared_size,
                                                   declared_sha, task_id)

            length = int(headers.get("Content-Length", 0) or 0)
            expected_length = max(0, declared_size - resume_offset)
            if length != expected_length:
                up_lock.release()
                self._drain_body(length)
                self._respond_policy("BAD_REQUEST",
                                     "Content-Length 与本次待发字节数不一致")
                return

            # 传输前磁盘空间检查（并发预留由配额层负责）
            # V4.13.2（P0 修复）：旧实现把同一批在途数据扣了两次——
            #   ① 扣本目录全部 .part 已落盘的字节；② 又扣 quota.reserved_total()
            #   而预留记录的正是这些任务【完整的声明大小】。于是在途 10GB/已写 5GB
            #   时，磁盘真实剩 10GB 却被算成 0GB，并发第二个任务必被误判“磁盘不足”。
            # 现只按在途预留扣减；预留缺失（如配额未启用）时再用 .part 实际占用兜底，
            # 二者取大而非相加。
            try:
                free = shutil.disk_usage(share_dir).free
                parts_bytes = 0
                for pp in share_dir.glob("*.part"):
                    try:
                        parts_bytes += pp.stat().st_size
                    except OSError:
                        pass
                reserved_bytes = 0
                if quota is not None:
                    try:
                        reserved_bytes = int(quota.reserved_total() or 0)
                    except Exception:
                        reserved_bytes = 0
                free -= max(parts_bytes, reserved_bytes)
            except Exception:
                free = expected_length
            if expected_length > free:
                up_lock.release()
                self._drain_body(length)
                self._respond_policy("INTERNAL", "磁盘空间不足，无法接收")
                return

            # 3. 原子检查 + 在途预留；条件模式超限在此拦截
            reserved = False
            if quota is not None:
                # V4.9.5：已授权任务豁免条件阈值（审批通过后不再被拦截）
                rok, rcode, rmsg, _ = quota.reserve(
                    file_id, declared_size, grant_ok=bool(grant_id and ok))
                if not rok:
                    up_lock.release()
                    self._drain_body(length)
                    self._respond_policy(rcode, rmsg)
                    return
                reserved = True

            view_key = uuid.uuid4().hex
            # V4.13.2：暂停登记键（发送端按同一规则声明：task_id 优先，退化到 file_id）
            pause_key = task_id or file_id
            # V5.3 / C-01 + T-04：登记在途接收，取消可在 0.5s 内打断读循环
            import net.cancel_registry as creg
            cancel_tok = creg.register_upload(task_id, file_id, view_key)
            ctx.event_queue.put({"type":"incoming_start", "key":view_key, "task_id":task_id or file_id,
                                 "peer_id":from_id, "peer":from_name,
                                 "peer_ip": str(self.client_address[0]),
                                 "peer_port": int(self.headers.get("X-JDrop-Sender-Port") or 0),
                                 "name":fname, "file_id":file_id,
                                 "size":declared_size, "offset":resume_offset})
            success = False
            try:
                received = resume_offset
                # V4.9.7：哈希线程——先吞前缀，再消费入块队列（有界 256×2MiB，
                # 哈希跟不上时背压阻塞收包，内存有上限）；摘要在线程内汇合
                # V4.9.8：停止契约改 Event + get(timeout) 轮询——旧哨兵 None
                # 入队在队列满时丢失，导致 hash_done 永不置位（假死 300s + 线程泄漏）
                # V4.13.2：上限按块数算死过 1GiB（256 × CHUNK_SIZE(4MiB)）。
                # 慢盘 + 高速网络时收包远快于写盘+哈希，队列会一路涨到上限，
                # 与“接收端内存增量约 4MB”的对外说法矛盾。改为 8 块 = 32MiB 硬顶。
                h_q: queue.Queue = queue.Queue(maxsize=HASH_QUEUE_CHUNKS)
                hash_stop = threading.Event()
                hash_done = threading.Event()
                hash_result = {"digest": None}

                def _hash_worker():
                    try:
                        h = hashlib.sha256()
                        if resume_offset > 0:
                            with open(part_path, "rb") as rf:
                                left = resume_offset
                                while left > 0:
                                    c = rf.read(min(CHUNK_SIZE * 4, left))
                                    if not c:
                                        break
                                    h.update(c)
                                    left -= len(c)
                        while not hash_stop.is_set():
                            try:
                                item = h_q.get(timeout=0.5)
                            except queue.Empty:
                                continue
                            if item is None:   # 正常收尾哨兵（队列有空间时）
                                break
                            h.update(item)
                        hash_result["digest"] = h.hexdigest()
                    except Exception:
                        hash_result["digest"] = None
                    finally:
                        hash_done.set()

                threading.Thread(target=_hash_worker, daemon=True).start()
                last_push = 0.0
                last_meta = time.monotonic()
                meta_dirty = False
                started = time.monotonic()
                interrupted = False
                try:
                    with open(part_path, "ab" if resume_offset > 0 else "wb") as out:
                        while received < declared_size:
                            if cancel_tok.cancelled:
                                raise CancelledError(cancel_tok.reason)
                            want = min(CHUNK_SIZE, declared_size - received)
                            # V4.13.2：读超时先看"对端是否在暂停"。发送端暂停时
                            # 一个字节都不发，旧实现 120s 后直接判死断连，用户
                            # 暂停超过两分钟就必然看到一次"等待重连"。现在命中
                            # 暂停登记表就继续等，直到对方续期失效或恢复。
                            # V5.3 / T-04：读超时从 120s 降到 15s，快收口
                            try:
                                self.connection.settimeout(15)
                                chunk = self.rfile.read(want)
                            except (socket.timeout, TimeoutError):
                                if cancel_tok.cancelled:
                                    raise CancelledError(cancel_tok.reason)
                                if self._await_pause_release(pause_key, cancel_tok):
                                    continue
                                raise
                            if not chunk:
                                break
                            out.write(chunk)
                            h_q.put(chunk)   # 队列满即背压（哈希线程追上为止）
                            received += len(chunk)
                            # V4.9.4 速度修复：断点元数据改为每 2s 落盘一次（原先每 2MiB 块都
                            # 原子写+fsync，直接卡在 socket 读循环里，是局域网速度的主要瓶颈）。
                            # 元数据只用于崩溃后续传，2s 粒度最多重传 2s 数据，可接受。
                            meta_dirty = True
                            now_mono = time.monotonic()
                            if now_mono - last_meta >= 2.0:
                                last_meta = now_mono
                                save_json_atomic(meta_path, part_meta_dict(
                                    file_id, fname, declared_size, received,
                                    sha=declared_sha, task_id=task_id,
                                    from_id=from_id))
                                meta_dirty = False
                            now = time.time()
                            if now - last_push >= 0.2:
                                last_push = now
                                ctx.event_queue.put({
                                    "type": "incoming_progress", "key": view_key,
                                    "speed": (received-resume_offset)/max(.001,now_mono-started),
                                    "file_id": file_id, "done_bytes": received,
                                    "total_bytes": declared_size, "t": now})
                        out.flush()
                except Exception:
                    interrupted = True
                # V4.9.8 停止契约：
                # - 正常完成 → 阻塞投递哨兵（线程按序消化完全部积压块后才轮到
                #   哨兵，digest 完整；队列满时 put 随线程消化依次腾位不死锁），
                #   【不得】置 stop——过早置位会让线程带着未消化数据退出，摘要缺尾；
                # - 中断 → stop Event 放行轮询退出（digest 作废，走中断分支）
                if interrupted or hash_done.is_set():
                    hash_stop.set()
                else:
                    h_q.put(None)
                if meta_dirty and received < declared_size:
                    # 中断且未落盘：补写一次元数据保证续传点准确
                    try:
                        save_json_atomic(meta_path, part_meta_dict(
                            file_id, fname, declared_size, received,
                            sha=declared_sha, task_id=task_id,
                            from_id=from_id))
                    except Exception:
                        pass

                hash_done.wait(timeout=15)   # V5.3 / T-04：120s→15s，杜绝线程滞留
                actual_sha = hash_result["digest"]
                if cancel_tok.cancelled:
                    interrupted = True
                if interrupted or actual_sha is None:
                    # 中断 / 哈希线程异常：保留 .part 与元数据待续传；释放本次预留
                    if reserved and quota is not None:
                        quota.release(file_id)
                    self._respond_policy("INTERNAL", "传输中断，临时文件保留可续传")
                    return

                # 4. 长度 / 摘要校验
                if received < declared_size:
                    # 连接中断 / 未传完：保留 .part 与元数据待续传，释放本次预留
                    if reserved and quota is not None:
                        quota.release(file_id)
                    self._respond_policy("INTERNAL", "传输中断，临时文件保留可续传")
                    return
                if declared_sha and actual_sha != declared_sha:
                    self._cleanup_part(part_path)
                    self._cleanup_part(meta_path)
                    if reserved and quota is not None:
                        quota.release(file_id)
                    self._respond_policy("HASH_MISMATCH", "文件摘要校验失败，临时文件已清理")
                    return

                # 5. 原子改名；同名自动重命名，绝不静默覆盖
                final_name = self._unique_dest(fname, dest_dir)
                try:
                    os.replace(part_path, final_name)
                    self._cleanup_part(meta_path)
                except Exception as e:
                    # V4.9.5：落盘失败时清掉 O_EXCL 占位的空文件
                    try:
                        if final_name.exists() and final_name.stat().st_size == 0:
                            final_name.unlink()
                    except OSError:
                        pass
                    self._cleanup_part(part_path)
                    self._cleanup_part(meta_path)
                    if reserved and quota is not None:
                        quota.release(file_id)
                    self._respond_policy("INTERNAL", f"落盘失败：{e}")
                    return

                if reserved and quota is not None:
                    # 完成：V4.9.8 改原子结算（预留存在才计入，崩溃重启不重复）
                    quota.settle(file_id, received)

                if grant_id:
                    # V4.9.5：按相对路径消费授权（与清单键一致）
                    consume_grant_file(grant_id, rel_raw or fname)

                # 写接收台账（V4.9.5：路径锁内读-改-写，多接收线程不再互相覆盖）
                def _put_record(records):
                    records[file_id] = {
                        "name": final_name.name,
                        "path": str(final_name),
                        "from": from_name,
                        "sender_id": from_id,
                        "time": now_str(),
                        # V4.15.1 F5：新增机器可读时间基准（毫秒），旧字段保留兼容；
                        # 文本时间存在跨时区/夏令时歧义，排序与 TTL 判定应优先用它
                        "ts_epoch": int(time.time() * 1000),
                        "size": received,
                        "unread": True,
                        "task_id": task_id,
                        "note": note,   # V4.9.6：发送方随文件携带的文字备注
                    }
                update_json(RECV_RECORDS_PATH, {}, _put_record)
                ctx.event_queue.put({
                    "type": "received", "from": from_name, "from_id": from_id,
                    "name": final_name.name, "size": received, "id": file_id,
                    "task_id": task_id})
                success = True
                # V4.9.8：请求体已完整消费 → keep-alive（多文件热路径复用连接）
                self._json(200, {"ok": True, "code": "OK", "msg": "接收成功",
                                 "data": {"name": final_name.name}}, keep=True)
            finally:
                creg.unregister_upload(view_key)
                up_lock.release()
                # V4.9.5：携带成功标志——中断/校验失败不再被 UI 误标"完成"
                # V5.3 / C-01：携带取消原因，UI 显示「已停止接收」而非「失败」
                ctx.event_queue.put({"type":"incoming_end", "key":view_key,
                                     "ok": success,
                                     "reason": cancel_tok.reason if cancel_tok.cancelled else "",
                                     "task_id": task_id or file_id})

        def _cleanup_part(self, part_path: Path):
            # V4.7.1（V47-04）第二道防线：只允许删除共享目录内的续传临时文件
            # （.part 与 .part.meta 两种），即便上游校验被绕过也不会误删目录外文件。
            try:
                share = self._share_dir().resolve()
                target = Path(part_path).resolve()
                if share not in target.parents:
                    return
                if not target.name.endswith((".part", ".part.meta")):
                    return
                if target.exists():
                    target.unlink()
            except Exception:
                pass

        def _drain_body(self, length: int):
            try:
                remaining = max(0, int(length or 0))
                while remaining > 0:
                    chunk = self.rfile.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
            except Exception:
                pass

        # ---------- /api/request 申请（仅元数据，不产生文件） ----------
        def _handle_request(self):
            # V4.7.1（V47-05）：改用带上限的统一 JSON 入口
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "申请内容不是合法 JSON")
                return

            from_id = str(body.get("from_id", ""))
            # 规范 2.6：申请在任何模式下都不被阻断；身份仅记录，不作准入硬拦截。
            if not from_id:
                self._respond_policy("BAD_REQUEST", "缺少发送设备标识")
                return

            task_id = str(body.get("task_id", ""))
            files = body.get("files", [])
            if not isinstance(files, list):
                files = []
            now = time.time()
            # V4.9.5：按 (from_id, task_id) 维护申请——同设备并发两批不再互相
            # 覆盖 task_id（旧实现第一批永远等不到批准）；限流只约束提醒频率。
            # 读-改-写全程持路径锁，防并发丢申请。
            with _path_lock(REQUESTS_PATH):
                requests = load_requests()
                existing = next((r for r in requests
                                 if r.get("from_id") == from_id
                                 and r.get("task_id") == task_id
                                 and r.get("state") == "等待确认"), None)
                should_notify = True
                if existing:
                    if now - existing.get("last_notify", 0) < NOTIFY_RATE_LIMIT:
                        should_notify = False
                    existing["files"] = files
                    existing["message"] = body.get("message", "")
                    existing["sent_at"] = now
                    if should_notify:
                        existing["last_notify"] = now
                else:
                    requests = [r for r in requests
                                if not (r.get("from_id") == from_id
                                        and r.get("task_id") == task_id)]
                    requests.append({
                        "task_id": task_id,
                        "from_id": from_id,
                        "from_name": clamp_display_name(body.get("from_name", "同事")),
                        "files": files,
                        "message": str(body.get("message", ""))[:MSG_MAX_CHARS],
                        "sent_at": now,
                        "state": "等待确认",
                        "last_notify": now,
                    })
                save_requests(requests)

            if should_notify:
                ctx.event_queue.put({"type": "request_in", "from_id": from_id,
                                     "from_name": clamp_display_name(body.get("from_name", "同事")),
                                     "task_id": task_id, "files": files,
                                     "message": body.get("message", "")})
            self._json(202, {"ok": True, "code": "OK", "msg": "申请已受理",
                             "data": {"task_id": task_id}})

        # ---------- /api/request/callback 决定回送 ----------
        def _handle_callback(self):
            # V4.7.1（V47-05）：改用带上限的统一 JSON 入口
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "回调内容不是合法 JSON")
                return
            task_id = str(body.get("task_id", ""))
            decision = str(body.get("decision", ""))
            grant_id = str(body.get("grant_id", "") or "")
            state_map = {"allow": "已允许", "deny": "已拒绝", "later": "等待确认"}
            state = state_map.get(decision)
            if state is None:
                self._respond_policy("BAD_REQUEST", "decision 取值非法")
                return
            ctx.tasks.mark_request_state(task_id, state, grant_id)
            self._json(200, {"ok": True, "code": "OK", "msg": "决定已送达", "data": {}})

        # ---------- 消息中心三条路由（契约 8.2） ----------
        def _read_json_body(self):
            # V4.7.1（V47-05）：统一 JSON 入口，超限立即断开，不再按对端声明的
            # Content-Length 无上限 read()，避免单个请求拖死 handler 线程。
            try:
                length = int(self.headers.get("Content-Length", 0) or 0)
                if not 0 < length <= JSON_BODY_MAX:
                    self.close_connection = True
                    return None
                raw = self.rfile.read(length)
                if len(raw) != length:
                    self.close_connection = True
                    return None
                return json.loads(raw.decode("utf-8"))
            except Exception:
                self.close_connection = True
                return None

        def _handle_message(self):
            body = self._read_json_body()
            if body is None:
                self._respond_policy("BAD_REQUEST", "消息不是合法 JSON")
                return
            ok, code, msg = ctx.messages.add_incoming(body)
            if not ok:
                self._respond_policy(code, msg)
                return
            self._json(200, {"ok": True, "code": "OK", "msg": msg, "data": {}})

        def _handle_message_receipt(self):
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "回执不是合法 JSON")
                return
            ok, code, msg = ctx.messages.apply_receipt(
                str(body.get("message_id", "")), str(body.get("from_id", "")),
                str(body.get("status", "")))
            if not ok:
                self._respond_policy(code, msg)
                return
            self._json(200, {"ok": True, "code": "OK", "msg": msg, "data": {}})

        def _handle_message_recall(self):
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "撤回请求不是合法 JSON")
                return
            ok, code, msg = ctx.messages.recall(
                str(body.get("message_id", "")), str(body.get("from_id", "")))
            if not ok:
                self._respond_policy(code, msg)
                return
            self._json(200, {"ok": True, "code": "OK", "msg": msg, "data": {}})

        # ---------- /recall 文件撤回：仅发起请求，须接收方确认（规范 5.7） ----------
        def _handle_recall(self):
            # V4.7.1（V47-05）：第四处裸读一并收口到带上限的统一 JSON 入口
            req = self._read_json_body()
            if not isinstance(req, dict):
                self._respond_policy("BAD_REQUEST", "撤回请求不是合法 JSON")
                return
            fid = str(req.get("file_id", ""))
            from_id = str(req.get("from_id", ""))
            records = load_json(RECV_RECORDS_PATH, {})
            rec = records.get(fid)
            if not rec:
                self._json(404, {"ok": False, "code": "BAD_REQUEST",
                                 "msg": "记录不存在", "data": {}})
                return
            if rec.get("sender_id") and rec.get("sender_id") != from_id:
                self._respond_policy("UNTRUSTED", "撤回设备与原发送设备不匹配")
                return
            p = Path(rec["path"])
            if not p.exists():
                self._json(409, {"ok": False, "code": "BAD_REQUEST",
                                 "msg": "文件已被移动或删除", "data": {}})
                ctx.event_queue.put({"type": "recall_failed", "name": rec["name"],
                                     "from": rec.get("from", "")})
                return
            # V5.3 / C-05：去重 + 5 分钟 TTL + 过期自动清理
            import net.cancel_registry as creg
            creg.sweep_expired_recalls(ctx.event_queue)
            pending = load_json(RECALL_PENDING_PATH, {})
            existing = pending.get(fid)
            if existing and existing.get("sender_id") == from_id:
                age = time.monotonic() - float(existing.get("_mono", time.monotonic()))
                if age > 300:
                    pending.pop(fid, None)
                    save_json_atomic(RECALL_PENDING_PATH, pending)
                else:
                    self._json(202, {"ok": True, "code": "OK",
                                     "msg": "撤回请求等待确认中",
                                     "data": {"remaining": max(0, int(300 - age))}})
                    return
            RECALLS.start(fid, from_id, rec["name"], ttl=300.0)
            # 已接收文件不得被远程静默删除：挂起待接收方确认
            pending[fid] = {"file_id": fid, "sender_id": from_id,
                            "sender_name": rec.get("from", ""),
                            "name": rec["name"], "path": rec["path"],
                            "status": "等待确认", "time": now_str(),
                            "_mono": time.monotonic(),
                            "sender_ip": str(self.client_address[0]),
                            "sender_port": int(self.headers.get("X-JDrop-Sender-Port") or 0)}
            save_json_atomic(RECALL_PENDING_PATH, pending)
            ctx.event_queue.put({"type": "recall_request_in", "file_id": fid,
                                 "from": rec.get("from", "同事"), "name": rec["name"],
                                 "remaining": 300})
            self._json(202, {"ok": True, "code": "OK",
                             "msg": "撤回请求已送达，待接收方确认",
                             "data": {"remaining": 300}})

        # ---------- /api/recall/confirm 接收方确认文件撤回 ----------
        def _handle_recall_confirm(self):
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "确认内容不是合法 JSON")
                return
            fid = str(body.get("file_id", ""))
            from_id = str(body.get("from_id", ""))
            accept = bool(body.get("accept", False))
            pending = load_json(RECALL_PENDING_PATH, {})
            pnd = pending.get(fid)
            if not pnd:
                self._json(404, {"ok": False, "code": "BAD_REQUEST",
                                 "msg": "撤回请求不存在或已处理", "data": {}})
                return
            if pnd.get("sender_id") != from_id:
                self._respond_policy("UNTRUSTED", "确认设备与撤回发起设备不匹配")
                return
            records = load_json(RECV_RECORDS_PATH, {})
            rec = records.get(fid)
            import net.cancel_registry as creg
            def _cb(state):
                creg.recall_callback(str(pnd.get("sender_ip", "")),
                                     int(pnd.get("sender_port") or 8765),
                                     {"file_id": fid, "sender_id": from_id,
                                      "name": pnd.get("name", ""), "state": state})
                RECALLS.confirm(fid, from_id, accept)
            if not accept:
                pnd["status"] = "已拒绝"
                save_json_atomic(RECALL_PENDING_PATH, pending)
                ctx.event_queue.put({"type": "recall_refused",
                                     "name": pnd.get("name", ""),
                                     "from": pnd.get("sender_name", "")})
                _cb("已拒绝")
                self._json(200, {"ok": True, "code": "OK", "msg": "已拒绝撤回", "data": {}})
                return
            p = Path(pnd["path"])
            if not p.exists():
                self._json(409, {"ok": False, "code": "BAD_REQUEST",
                                 "msg": "文件已被移动或删除", "data": {}})
                _cb("失败")
                return
            if move_to_recycle_bin(p):
                records.pop(fid, None)
                save_json_atomic(RECV_RECORDS_PATH, records)
                pending.pop(fid, None)   # V4.9.8：已处理即清除（pending 文件不再膨胀）
                save_json_atomic(RECALL_PENDING_PATH, pending)
                self._json(200, {"ok": True, "code": "OK", "msg": "已确认撤回", "data": {}})
                ctx.event_queue.put({"type": "recalled",
                                     "from": pnd.get("sender_name", "同事"),
                                     "name": pnd.get("name", "")})
                _cb("已同意")
            else:
                self._json(500, {"ok": False, "code": "INTERNAL",
                                 "msg": "回收站操作失败", "data": {}})
                _cb("失败")

        def _unique_dest(self, fname: str, base: Path = None) -> Path:
            """V4.9.5：O_EXCL 占位防并发竞态——两台设备同时传同名文件时，
            旧实现都探测到"不存在"拿同一路径，os.replace 静默覆盖先到文件。"""
            base = base or self._share_dir()
            base.mkdir(parents=True, exist_ok=True)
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
                    # 占位失败（权限等）：退回存在性探测，交由上层落盘报错
                    if not p.exists():
                        return p
                    continue
            raise OSError("无法生成唯一接收文件名")

        def _resolve_rel_dir(self, rel_raw: str):
            """校验相对路径：拒绝越界/设备名/分隔符穿越；返回 (dir_path, None) 或 (None, reason)。"""
            share_dir = self._share_dir()
            if not rel_raw:
                return share_dir, None
            rel_norm = rel_raw.replace("\\", "/").strip("/")
            if not rel_norm:
                return share_dir, None
            parts = rel_norm.split("/")
            for p in parts:
                ok, _, reason = sanitize_received_name(p)
                if not ok:
                    return None, f"相对路径非法：{reason}"
            dp = safe_join(share_dir, rel_norm)
            if dp is None:
                return None, "相对路径越界"
            dp.mkdir(parents=True, exist_ok=True)
            return dp, None

    return Handler


class StrictHTTPServer(ThreadingHTTPServer):
    # 关闭默认 REUSEADDR，端口占用即顺延
    allow_reuse_address = False
    # V4.8.2：accept 队列由默认 5 提升到 64。macOS(BSD) 内核 backlog 上限 128，
    # 多人同时传输时 5 个槽位瞬间打满会直接 reset 连接（Errno 55/54）。
    request_queue_size = 64
    listen_rcvbuf = 4 * 1024 * 1024   # V4.13.2：监听套接字接收缓冲

    def server_bind(self):
        """V4.13.2：接收缓冲必须在 listen() 之前设置。

        旧实现在 handler.setup()（即 accept 之后）才设 SO_RCVBUF，而 TCP 窗口
        缩放在 SYN 阶段就已协商完成，对已建立的连接基本无效；被 accept 的套接字
        会继承监听套接字的缓冲设置，所以这里设一次即可覆盖全部连接。
        """
        try:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF,
                                   self.listen_rcvbuf)
        except OSError:
            pass
        super().server_bind()


def _serve_forever_guarded(server):
    """V4.6.7：serve_forever 守护。select/poll 级异常若让服务循环退出，
    记录后 1 秒重新进入循环，而不是让 HTTP 接收能力静默消失。"""
    backoff = 1.0
    while True:
        try:
            server.serve_forever(poll_interval=0.5)
            return  # 正常 shutdown() 退出
        except Exception as error:
            log_crash("http-serve", error, "serve_forever")
            time.sleep(backoff)
            backoff = min(backoff * 2, 8.0)

def start_http_server(ctx):
    last_err = None
    for port in range(HTTP_BASE_PORT, HTTP_BASE_PORT + 10):
        try:
            server = StrictHTTPServer(("0.0.0.0", port), make_handler(ctx))
            server.daemon_threads = True
            threading.Thread(target=_serve_forever_guarded, args=(server,),
                             daemon=True, name="http-serve").start()
            start_part_sweeper(ctx)
            return server, port
        except OSError as e:
            last_err = e
    raise last_err

__all__ = [k for k in list(globals()) if not k.startswith('__')]
