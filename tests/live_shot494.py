# -*- coding: utf-8 -*-
"""只截正式版主窗口（不安装、不重启），用于目视设备列表。"""
import ctypes
import ctypes.wintypes as wt
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import exe_accept49 as A

for h, title, pid in A.all_windows():
    if "JDrop" in title:
        print("window:", title, pid)
        size = A.shot(h, "v494_live_home.png")
        print("SHOT v494_live_home.png", size)
        break
else:
    print("no JDrop window found; visible titles:", [t for _, t, _ in A.all_windows()][:15])
