# -*- coding: utf-8 -*-
"""V4.9 F：网页端真机验收用隔离网关（与发版同源码，无 Qt）。

info.json 输出 http_port / code / device_id；首个网页会话建立后追加 code2
（供第二台"手机"配对，验证手机→手机网关暂存转发）。stop 文件退出。
"""
import json
import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TMP = Path(__file__).parent / "tmp_web49"
TMP.mkdir(parents=True, exist_ok=True)
os.environ["LOCALAPPDATA"] = str(TMP / "data")
sys.path.insert(0, str(BASE / "src"))

cfgp = TMP / "data" / "XiaoJiong" / "LANDrop" / "lan_drop_config.json"
cfgp.parent.mkdir(parents=True, exist_ok=True)
if not cfgp.exists():
    cfgp.write_text(json.dumps({"share_dir": str(TMP / "share")}), "utf-8")
(TMP / "share").mkdir(parents=True, exist_ok=True)

from qt_backend import Backend

be = Backend()
info = {"port": be.http_port, "code": be.mobile.new_pair_code()["code"],
        "device_id": be.cfg.get("device_id", ""), "share": be.cfg.get("share_dir", "")}
(TMP / "info.json").write_text(json.dumps(info, ensure_ascii=False), "utf-8")
print("WEBGW_READY", json.dumps(info, ensure_ascii=False), flush=True)
while not (TMP / "stop").exists():
    if len(be.mobile.sessions) >= 1 and "code2" not in info:
        info["code2"] = be.mobile.new_pair_code()["code"]
        (TMP / "info.json").write_text(json.dumps(info, ensure_ascii=False), "utf-8")
        print("CODE2", info["code2"], flush=True)
    time.sleep(0.5)
be.shutdown()
print("WEBGW_STOP", flush=True)