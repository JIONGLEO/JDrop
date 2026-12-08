# -*- coding: utf-8 -*-
"""V4.6.11 项1 真机：IPC open 直达会话 + 截图。"""
import ctypes, json, os, socket, subprocess, time
from pathlib import Path
from PIL import Image
BASE = Path(r"E:\JDrop_V4.7.2")
EXE = BASE / "dist" / "JDrop（原局域网传输助手）_V4.7.2.exe"
subprocess.run(["taskkill", "/F", "/IM", EXE.name], capture_output=True)
time.sleep(1)
proc = subprocess.Popen([str(EXE)])
time.sleep(6)
data = json.load(open(os.path.join(os.environ["LOCALAPPDATA"], "XiaoJiong", "LANDrop",
                                   "lan_drop_messages.json"), encoding="utf-8"))
convs = list(data.get("conversations", {}))
conv = convs[0]
with socket.create_connection(("127.0.0.1", 39877), timeout=3) as s:
    s.sendall((json.dumps({"cmd": "open", "conv": conv}) + "\n").encode())
print("IPC open sent:", conv)
time.sleep(2)
u = ctypes.windll.user32
found = []
@ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
def cb(h, _):
    if u.IsWindowVisible(h):
        n = u.GetWindowTextLengthW(h)
        if n:
            b = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(h, b, n + 1)
            if "V4.7.2" in b.value:
                found.append((h, b.value))
    return True
u.EnumWindows(cb, 0)
assert found, "main window not visible after IPC open"
h, title = found[0]
print("window:", title)
u.ShowWindow(h, 9); time.sleep(0.5)
class RECT(ctypes.Structure):
    _fields_ = [("l", ctypes.c_long), ("t", ctypes.c_long), ("r", ctypes.c_long), ("b", ctypes.c_long)]
rc = RECT(); u.GetWindowRect(h, ctypes.byref(rc))
w, hh = rc.r - rc.l, rc.b - rc.t
g = ctypes.windll.gdi32
hdc = u.GetWindowDC(h); mfc = g.CreateCompatibleDC(hdc)
bmp = g.CreateCompatibleBitmap(hdc, w, hh); g.SelectObject(mfc, bmp)
u.PrintWindow(h, mfc, 2)
class BI(ctypes.Structure):
    _fields_ = [("s", ctypes.c_uint32), ("w", ctypes.c_long), ("h", ctypes.c_long),
                ("p", ctypes.c_uint16), ("bc", ctypes.c_uint16), ("c", ctypes.c_uint32),
                ("sz", ctypes.c_uint32), ("x", ctypes.c_long), ("y", ctypes.c_long),
                ("cu", ctypes.c_uint32), ("ci", ctypes.c_uint32)]
bi = BI(); bi.s = ctypes.sizeof(BI); bi.w = w; bi.h = -hh; bi.p = 1; bi.bc = 32; bi.c = 0
buf = ctypes.create_string_buffer(w * hh * 4)
g.GetDIBits(mfc, bmp, 0, hh, buf, ctypes.byref(bi), 0)
Image.frombuffer("RGB", (w, hh), buf, "raw", "BGRX", 0, 1).save(BASE / "tests" / "25z_IPC直达会话_V4611.png")
print("PASS: IPC open conversation, screenshot saved")