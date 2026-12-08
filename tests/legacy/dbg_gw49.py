# -*- coding: utf-8 -*-
import json, sys, time, tempfile, os
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
from routing_v49 import GW, wait
tmp = Path(tempfile.mkdtemp(prefix="jdrop49_dbg_"))
a = b = None
try:
    a = GW(tmp, "gwA", 8911); b = GW(tmp, "gwB", 8912)
    print("paths:", a.cmd("info")["data"]["devices_path"], a.cmd("info")["data"]["localappdata"])
    a.cmd("add_peer", ip="127.0.0.1", port=b.port)
    b.cmd("add_peer", ip="127.0.0.1", port=a.port)
    wait(lambda: (b.cmd("confirm_trust", gw_id=a.did)["data"]["confirmed"] and
                  a.cmd("confirm_trust", gw_id=b.did)["data"]["confirmed"] and
                  a.cmd("trust")["data"].get(b.did) and b.cmd("trust")["data"].get(a.did)))
    print("trust", a.cmd("trust"), b.cmd("trust"))
    x = a.pair("X"); y = b.pair("Y")
    print("right after pair: A dir =", json.dumps(a.cmd("directory")["data"], ensure_ascii=False))
    time.sleep(7)
    print("A remote:", json.dumps(a.cmd("remote")["data"], ensure_ascii=False))
    st, d = a.http("POST", "/api/gw/sync", {})
    print("unsigned sync:", st, d)
    st, d = a.http("GET", "/api/m/devices", token=x["token"])
    print("devices:", st, json.dumps(d, ensure_ascii=False)[:400])
    st, d = a.http("POST", "/api/m/upload/init", {"name": "t.bin", "size": 10,
                                                 "targets": [y["device_id"]]}, x["token"])
    print("upload init:", st, d)
    crash = Path(a.cmd("info")["data"]["localappdata"]) / "XiaoJiong" / "LANDrop"
    for f in crash.glob("*crash*"):
        print("CRASH:", f.read_text(encoding="utf-8", errors="ignore")[-1500:])
finally:
    for g in (a, b):
        if g:
            g.stop()
    import shutil; shutil.rmtree(tmp, ignore_errors=True)
