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
            elif cmd == "set_cfg":
                be.cfg[req["key"]] = req["value"]
                out["data"] = {"ok": True, "value": be.cfg.get(req["key"])}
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
            # ---- V4.9.5 回归新增命令 ----
            elif cmd == "pause":
                be.engine.toggle_pause(req["tid"], bool(req.get("pause", True)))
            elif cmd == "cancel":
                be.engine.request_cancel(req["tid"])
            elif cmd == "retry":
                be.tasks.retry_task(req["tid"])
            elif cmd == "sem_value":
                out["data"] = {"value": be.tasks._sem._value}
            elif cmd == "quota":
                out["data"] = dict(be.quota.snapshot(),
                                   reserved_keys=list(be.quota.reserved))
            elif cmd == "set_policy":
                be.cfg["receive_mode"] = req["mode"]
                if "threshold_mb" in req:
                    be.cfg["quota_threshold_mb"] = int(req["threshold_mb"])
                be.discovery.update_policy(req["mode"])
            elif cmd == "text_msgs":
                out["data"] = {k: [{kk: m.get(kk) for kk in
                                    ("message_id", "kind", "direction", "status",
                                     "recalled", "to_id", "text", "targets")}
                                   for m in v.get("messages", [])]
                               for k, v in be.messages.store.get("conversations", {}).items()}
            elif cmd == "compose_text":
                out["data"] = {"batch_id": be.messages.compose_out(
                    req["targets"], req["text"])}
            elif cmd == "recall_text":
                ok, code, msg = be.messages.recall(req["mid"], be.cfg["device_id"])
                out["data"] = {"ok": ok, "code": code, "msg": msg}
            elif cmd == "mark_read":
                be.messages.mark_read(req["pid"])
            elif cmd == "outbox":
                out["data"] = list(be.messages.store.get("outbox", []))
            elif cmd == "requests":
                out["data"] = core.load_requests()
            elif cmd == "allow_request":
                reqs = core.load_requests()
                r = next((x for x in reqs if x.get("task_id") == req["tid"]), None)
                if r is None:
                    out = {"ok": False, "msg": "request not found"}
                else:
                    g = core.create_grant(req["tid"], r["from_id"],
                                          be.cfg["device_id"], r.get("files", []))
                    r["state"] = "已允许"
                    core.save_requests(reqs)
                    # 原生申请：与 UI 一致回送 callback（网页上传靠轮询，无需回调）
                    if not str(r.get("from_id", "")).startswith("web:"):
                        peer = be.discovery.get_peer(r["from_id"])
                        if peer:
                            core.http_post_json(
                                peer["ip"], peer["port"], "/api/request/callback",
                                {"task_id": req["tid"], "to_id": be.cfg["device_id"],
                                 "decision": "allow", "grant_id": g["grant_id"]})
                    out["data"] = {"grant_id": g["grant_id"]}
            elif cmd == "inject_event":
                be.event_queue.put(req["event"])
            elif cmd == "pair_status":
                out["data"] = be.mobile.pair_status()
            elif cmd == "pair_peek":
                out["data"] = {"code": be.mobile.pair_code,
                               "expires": be.mobile.pair_expires}
            elif cmd == "sync_debug":
                peer = be.discovery.get_peer(req["gw"])
                if peer:
                    be.federation._sync(peer)
                out["data"] = {"remote": be.federation.remote,
                               "trusted": bool(be.federation.trusted(req["gw"])),
                               "local_dir": be.federation.local_directory()}
            elif cmd == "sessions_debug":
                tok = req.get("token", "")
                sess = be.mobile.auth(tok, "127.0.0.1") if tok else None
                out["data"] = {
                    "auth_sid": sess["id"] if sess else None,
                    "sessions": {sid: {"device_id": s.get("device_id"),
                                       "outbox": [f["id"] for f in s.get("outbox", [])]}
                                 for sid, s in be.mobile.sessions.items()}}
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
