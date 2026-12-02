# -*- coding: utf-8 -*-
"""对比 4.9.3 / 4.9.4 的 Backend.shutdown() 是否能在 8s 内返回。隔离 LOCALAPPDATA。"""
import os
import shutil
import sys
import threading
import time
from pathlib import Path

ver = sys.argv[1]
root = Path(r"E:\JDrop") / ver
tmp = Path(r"E:\JDrop\V4.9.4\tests") / f"tmp_shutdown_{ver}"
shutil.rmtree(tmp, ignore_errors=True)
tmp.mkdir(parents=True)
os.environ["LOCALAPPDATA"] = str(tmp)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, str(root / "src"))
import lan_core as core
print(ver, "APP_VERSION", core.APP_VERSION, flush=True)
from qt_backend import Backend
be = Backend()
time.sleep(2)
done = threading.Event()


def run():
    be.shutdown()
    done.set()


t0 = time.time()
threading.Thread(target=run, daemon=True).start()
ok = done.wait(8)
print(f"{ver} shutdown returned={ok} in {time.time()-t0:.1f}s", flush=True)
sys.stdout.flush()
os._exit(0)
