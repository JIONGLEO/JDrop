# -*- coding: utf-8 -*-
"""V4.9 双网关工作进程：独立 LOCALAPPDATA 数据目录，真实 HTTP 服务。

父进程通过控制端口下发指令（加直连 / 确认信任 / 查目录 / 发送），
手机网页端由父进程直接走 /api/m 真实 HTTP 模拟。
"""
import json
import os
import sys
import threading
import http.server
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))

import lan_core as core
import mobile_web
from qt_backend import Backend

CTL_PORT = int(sys.argv[1])
NAME = sys.argv[2]

be = Backend()
be.host_name = NAME
be.cfg["nickname"] = NAME
# 隔离接收目录，避免测试文件落入真实桌面
_share = Path(os.environ["LOCALAPPDATA"]) / "share"
_share.mkdir(parents=True, exist_ok=True)
be.cfg["share_dir"] = str(_share)
be.cfg["auto_accept"] = True   # 路由自动化：原生接收免审批（审批流在 E 阶段另测）


class Ctl(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0) or 0)
        req = json.loads(self.rfile.read(n) or b"{}")
        cmd = req.get("cmd", "")
        out = {"ok": True}
        try:
            if cmd == "info":
                out["data"] = {"http_port": be.http_port, "device_id": be.cfg["device_id"],
                               "http_error": be.http_error, "share": be.cfg["share_dir"],
                               "devices_path": str(be.mobile.registry.path),
                               "sessions_path": str(mobile_web.SESSIONS_PATH),
                               "localappdata": os.environ.get("LOCALAPPDATA", "")}
            elif cmd == "add_peer":
                be.discovery.add_manual(req["ip"], req["port"])
                out["data"] = be.discovery.snapshot()
            elif cmd == "pair_code":
                out["data"] = be.mobile.new_pair_code()
            elif cmd == "confirm_trust":
                out["data"] = {"confirmed": be.federation.confirm_trust(req["gw_id"])}
            elif cmd == "trust":
                out["data"] = {k: bool(v.get("confirmed")) for k, v in be.federation.trust.items()}
            elif cmd == "directory":
                out["data"] = be.device_directory()
            elif cmd == "remote":
                out["data"] = be.federation.remote_devices()
            elif cmd == "send_files":
                be.build_and_start(req["paths"], {t: {"name": t} for t in req["targets"]})
                import time as _t
                deadline = _t.time() + 30
                ev = None
                while _t.time() < deadline:
                    e2 = be.event_queue.get(timeout=max(0.1, deadline - _t.time()))
                    if e2.get("type") == "send_prepared":
                        ev = e2
                        break
                out["msg"] = be.submit_prepared(ev) if ev else "准备超时"
            elif cmd == "send_text":
                ok, msg = be.send_text_to(be.cfg["device_id"], NAME, req["targets"], req["text"])
                out["ok"], out["msg"] = ok, msg
            elif cmd == "transfer":
                tr = be.router.get(req["tid"])
                out["data"] = tr
            elif cmd == "all_transfers":
                out["data"] = be.router.transfers
            elif cmd == "tasks":   # V4.9.4
                out["data"] = {k: {"status": v.get("status"), "message": v.get("message", ""),
                                   "files": [{kk: f.get(kk) for kk in ("name", "status", "size", "done_bytes")}
                                             for f in v.get("files", [])]}
                               for k, v in be.tasks.tasks.items()}
            elif cmd == "sent_records":   # V4.9.4
                import lan_core as _c
                out["data"] = _c.load_json(_c.SENT_RECORDS_PATH, [])
            elif cmd == "recv_records":   # V4.9.4
                import lan_core as _c
                out["data"] = _c.load_json(_c.RECV_RECORDS_PATH, {})
            elif cmd == "messages":   # V4.9.4：仅文件消息关键字段
                out["data"] = {k: [{kk: m.get(kk) for kk in ("message_id", "kind", "direction", "status",
                                                            "receipt", "done", "total", "task_id",
                                                            "fail_reason", "files")}
                                   for m in v.get("messages", []) if m.get("kind") == "file"]
                               for k, v in be.messages.store.get("conversations", {}).items()}
            elif cmd == "receipt":   # V4.9.4：模拟对端已读回执（与 /api/message/receipt 同一入口）
                ok, code, msg = be.messages.apply_receipt(req["mid"], req["from_id"], req.get("status", "read"))
                out["data"] = {"ok": ok, "code": code, "msg": msg}
            elif cmd == "drain_events":   # V4.9.4：走与 UI 完全相同的后端事件泵
                n = 0
                for _ in range(50):
                    refresh, notes, statuses = be.process_events()
                    if not refresh and not notes and not statuses:
                        break
                    n += 1
                out["data"] = {"n": n}
            elif cmd == "sign":
                body = req.get("body", "").encode()
                out["data"] = {"headers": be.federation._signed_headers(
                    req["gw"], req.get("method", "POST"), req["path"], body)}
            elif cmd == "stop":
                threading.Thread(target=self._bye, daemon=True).start()
            else:
                out = {"ok": False, "msg": "unknown cmd"}
        except Exception as e:
            out = {"ok": False, "msg": str(e)}
        body = json.dumps(out, ensure_ascii=False).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _bye(self):
        import time
        time.sleep(0.3)
        be.shutdown()
        os._exit(0)


srv = http.server.ThreadingHTTPServer(("127.0.0.1", CTL_PORT), Ctl)
srv.daemon_threads = True
print(f"READY {CTL_PORT} http={be.http_port} id={be.cfg['device_id']}", flush=True)
srv.serve_forever()
