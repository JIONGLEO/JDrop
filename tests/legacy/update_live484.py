# -*- coding: utf-8 -*-
"""V4.8.4 真实更新链路验证：从 GitHub Release 真实下载 JDrop.exe 资产并 SHA256 校验。"""
import hashlib, os, queue, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
os.environ.setdefault("HTTPS_PROXY", "http://127.0.0.1:10809")
import update_checker as uc

d = uc._get_json(uc.API_LATEST)
tag = d["tag_name"]
assets = {a["name"]: a["browser_download_url"] for a in d.get("assets", [])}
print("latest:", tag, "| assets:", sorted(assets))
assert tag == "v4.8.4", tag
assert "JDrop.exe" in assets and "SHA256SUMS.txt" in assets

evq = queue.Queue()
ctx = type("C", (), {})()
ctx.event_queue = evq
checker = uc.UpdateChecker(ctx)
checker.latest = {"version": tag, "assets": assets,
                  "notes": d.get("body", ""), "html_url": d.get("html_url", "")}
checker.state = "available"
checker.download_async()
print("downloading real asset ...", flush=True)
ev = None
t0 = time.time()
while time.time() - t0 < 240:
    try:
        e = evq.get(timeout=2)
    except queue.Empty:
        print(f"  progress={checker.progress:.0%}", flush=True)
        continue
    if e["type"] == "update_progress":
        continue
    ev = e
    break
assert ev and ev["type"] == "update_ready", ev
staged = Path(ev["path"])
sha = hashlib.sha256(staged.read_bytes()).hexdigest()
sums = uc._opener().open(assets["SHA256SUMS.txt"], timeout=20).read().decode()
expect = next(l.split()[0] for l in sums.splitlines() if l.strip().endswith("JDrop.exe"))
print("staged:", staged, staged.stat().st_size, "bytes")
print("sha256:", sha)
print("expect:", expect)
assert sha == expect, "SHA MISMATCH"
print("UPDATE_LIVE_OK")
