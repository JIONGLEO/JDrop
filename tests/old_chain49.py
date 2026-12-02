# -*- coding: utf-8 -*-
"""V4.9 F：旧版 4.8.4 更新链路真实验证（真实 GitHub Release，不应用安装）。

验证：旧版资产选择规则识别 V4.9 新包 → 下载 → SHA256SUMS 校验 → ready。
"""
import hashlib
import os
import queue
import sys
from pathlib import Path

OLD = Path(r"E:\JDrop\V4.8.4")
TMP = Path(__file__).parent / "tmp_oldchain49"
TMP.mkdir(parents=True, exist_ok=True)
os.environ["LOCALAPPDATA"] = str(TMP)
os.environ.setdefault("HTTPS_PROXY", "http://127.0.0.1:10809")
os.environ.setdefault("HTTP_PROXY", "http://127.0.0.1:10809")
sys.path.insert(0, str(OLD / "src"))

import update_checker as uc

PASS, FAIL = [], []


def check(name, ok, extra=""):
    (PASS if ok else FAIL).append(name)
    print(("PASS " if ok else "FAIL ") + name + (f" | {extra}" if extra else ""))


class Ctx:
    event_queue = queue.Queue()
    cfg = {}


u = uc.UpdateChecker(Ctx())
u._check(manual=True)
check("旧版检测到 V4.9.4 正式版", u.state == "available" and u.latest.get("version") == "v4.9.4",
      f"{u.state} {u.latest.get('version')} {u.error}")
check("旧版资产规则选中 JDrop.exe", bool(u.latest.get("assets", {}).get("JDrop.exe")))
u._download()
check("下载+SHA256 校验通过 ready", u.state == "ready", f"{u.state} {u.error}")
if u.downloaded_path:
    got = hashlib.sha256(Path(u.downloaded_path).read_bytes()).hexdigest()
    want = hashlib.sha256((Path(__file__).resolve().parents[1] / "dist" / "JDrop.exe").read_bytes()).hexdigest()
    check("下载包与本地构建 SHA 一致", got == want, got[:16])
print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
sys.exit(1 if FAIL else 0)