# -*- coding: utf-8 -*-
"""V4.6.11 源码冒烟：启动 src/lan_drop.py，截图主窗口；单测 grapheme 删除逻辑。"""
import ctypes, subprocess, sys, time, os, re
from pathlib import Path
from PIL import Image

BASE = Path(r"E:\JDrop_V4.7.2")
SRC = BASE / "src"
PY = r"C:\Users\abgji\AppData\Local\Programs\Python\Python313\python.exe"
OUT = BASE / "tests"
u = ctypes.windll.user32

# ---------- 1) 纯逻辑单测：split_graphemes / utf16_len ----------
sys.path.insert(0, str(SRC))
import importlib.util
spec = importlib.util.spec_from_file_location("ld", SRC / "lan_drop.py")
# 只取模块级函数，不执行 main：用 ast 抽取两段源码
import ast
tree = ast.parse((SRC / "lan_drop.py").read_text(encoding="utf-8"))
ns = {"re": re}
for node in tree.body:
    if isinstance(node, (ast.FunctionDef, ast.Assign)) and getattr(node, "name", "") in ("split_graphemes", "utf16_len") \
       or isinstance(node, ast.Assign) and any(getattr(t, "id", "") in ("_EMOJI_BASE", "_CLUSTER_RE") for t in node.targets):
        exec(compile(ast.Module([node], []), "ld", "exec"), ns)
sg, u16 = ns["split_graphemes"], ns["utf16_len"]
cases = {
    "ab😀cd": ["a", "b", "😀", "c", "d"],
    "👨‍👩‍👧‍👦ok": ["👨‍👩‍👧‍👦", "o", "k"],
    "👍🏽!": ["👍🏽", "!"],
    "🇨🇳X": ["🇨🇳", "X"],
    "1️⃣2": ["1️⃣", "2"],
    "❤️a": ["❤️", "a"],
    "中文😀": ["中", "文", "😀"],
}
for text, expect in cases.items():
    got = sg(text)
    assert got == expect, (text, got, expect)
print("PASS grapheme unit tests")

# ---------- 2) 启动源码程序并截图 ----------
subprocess.run(["taskkill", "/F", "/FI", "WINDOWTITLE eq *JDrop*"], capture_output=True)
proc = subprocess.Popen([PY, str(SRC / "lan_drop.py")], cwd=str(SRC),
                        env={**os.environ, "PYTHONIOENCODING": "utf-8"})

def find_window(substr, pid=None):
    result = []
    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _):
        if u.IsWindowVisible(hwnd):
            n = u.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, buf, n + 1)
                if substr in buf.value:
                    if pid is None:
                        result.append((hwnd, buf.value))
                    else:
                        owner = ctypes.c_ulong()
                        u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
                        if owner.value == pid:
                            result.append((hwnd, buf.value))
        return True
    u.EnumWindows(cb, 0)
    return result

def shot(hwnd, name):
    u.ShowWindow(hwnd, 9); time.sleep(0.5)
    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
    rc = RECT(); u.GetWindowRect(hwnd, ctypes.byref(rc))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    g = ctypes.windll.gdi32
    hdc = u.GetWindowDC(hwnd); mdc = g.CreateCompatibleDC(hdc); bmp = g.CreateCompatibleBitmap(hdc, w, h)
    g.SelectObject(mdc, bmp); u.PrintWindow(hwnd, mdc, 2)
    class BIH(ctypes.Structure):
        _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                    ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                    ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
                    ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]
    bi = BIH(); bi.biSize = ctypes.sizeof(BIH); bi.biWidth = w; bi.biHeight = -h; bi.biPlanes = 1; bi.biBitCount = 32
    buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1).save(OUT / name)
    g.DeleteObject(bmp); g.DeleteDC(mdc); u.ReleaseDC(hwnd, hdc)

wins = []
deadline = time.monotonic() + 30
while not wins and time.monotonic() < deadline:
    time.sleep(0.5)
    if proc.poll() is not None:
        break
    wins = find_window("JDrop", pid=proc.pid)
if not wins:
    print("exit code:", proc.poll())
    print("titles:", [t for _, t in find_window("")][:30])
assert wins, "主窗口未出现"
hwnd, title = wins[0]
print("window:", title)
time.sleep(1.5)
shot(hwnd, "30_源码冒烟_V471.png")
print("PASS smoke screenshot saved")
proc.terminate()
