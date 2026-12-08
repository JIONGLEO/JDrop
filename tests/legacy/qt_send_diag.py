# -*- coding: utf-8 -*-
"""诊断：Qt Backend 发送链路是否真实落记录（双 Backend 同进程回环）。"""
import os, sys, time, tempfile, threading
from pathlib import Path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
import lan_drop as core
import qt_ui

be_a = qt_ui.Backend()
be_b = qt_ui.Backend()
print("ports:", be_a.http_port, be_b.http_port)
be_b.discovery.add_manual("127.0.0.1", be_a.http_port)
be_a.discovery.add_manual("127.0.0.1", be_b.http_port)
time.sleep(1.0)
peers_a = be_a.discovery.snapshot()
print("A sees:", [(p["id"][:8], p["ip"], p["port"]) for p in peers_a])
target = next((p for p in peers_a if p["port"] == be_b.http_port), None)
if not target:
    print("DIAG_FAIL: A 未发现 B")
    sys.exit(1)

tmp = Path(tempfile.mkdtemp(prefix="jdrop-diag-"))
payload = tmp / "diag.bin"
payload.write_bytes(os.urandom(1024 * 512))

be_a.build_and_start([str(payload)], {target["id"]: target}, "", target["id"])
deadline = time.time() + 20
sent_ok = recv_ok = False
while time.time() < deadline:
    for be in (be_a, be_b):
        be.process_events()
    ta = [t for t in be_a.tasks.all_tasks()
          if t["direction"] == "send" and any(f.get("name") == "diag.bin" for f in t["files"])]
    if ta and ta[-1]["status"] in ("已完成", "失败"):
        sent_ok = ta[-1]["status"] == "已完成"
        print("A task status:", ta[-1]["status"], "files:", len(ta[-1]["files"]))
        break
    time.sleep(0.2)
for be in (be_a, be_b):
    be.process_events()
time.sleep(1.0)
for be in (be_a, be_b):
    be.process_events()
recv_file = next(Path(be_b.cfg["share_dir"]).rglob("diag.bin"), None)
recv_ok = recv_file is not None and recv_file.stat().st_size == payload.stat().st_size
sent_records = core.load_json(core.SENT_RECORDS_PATH, [])
recv_records = core.load_json(core.RECV_RECORDS_PATH, {})
print("recv file ok:", recv_ok)
print("sent records tail:", sent_records[-1:] if sent_records else "EMPTY")
print("recv records has diag:", any(r.get("name") == "diag.bin" for r in recv_records.values()))
print("incoming_views B:", list(be_b.incoming_views))
be_a.shutdown(); be_b.shutdown()
print("DIAG_RESULT:", "PASS" if (sent_ok and recv_ok) else "FAIL")