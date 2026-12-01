# -*- coding: utf-8 -*-
"""V4.7.2 Windows 真机验证：启动 exe、标题/版本、截图、强杀旧版 V4.7(G)。"""
import ctypes, subprocess, sys, time
from pathlib import Path
from PIL import ImageGrab
u = ctypes.windll.user32
BASE = Path(r"E:\JDrop_V4.7.2")
EXE = BASE / "dist" / "JDrop（原局域网传输助手）_V4.7.2.exe"
OLD = Path(r"E:\JDrop_V4.7\dist\JDrop（原局域网传输助手）_V4.7.exe")
OUT = BASE / "tests"

def find_window(substr):
    result = []
    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _):
        if u.IsWindowVisible(hwnd):
            n = u.GetWindowTextLengthW(hwnd)
            if n:
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, buf, n + 1)
                if substr in buf.value:
                    result.append((hwnd, buf.value))
        return True
    u.EnumWindows(cb, 0)
    return result

def find_window_by_pid(pid):
    result = []
    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _):
        if u.IsWindowVisible(hwnd):
            owner = ctypes.c_ulong()
            u.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == pid and u.GetWindowTextLengthW(hwnd):
                n = u.GetWindowTextLengthW(hwnd)
                buf = ctypes.create_unicode_buffer(n + 1)
                u.GetWindowTextW(hwnd, buf, n + 1)
                result.append((hwnd, buf.value))
        return True
    u.EnumWindows(cb, 0)
    return result

def shot(hwnd, name):
    u.ShowWindow(hwnd, 9)  # SW_RESTORE
    time.sleep(0.4)
    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                    ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
    rc = RECT()
    u.GetWindowRect(hwnd, ctypes.byref(rc))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    g = ctypes.windll.gdi32
    hwndDC = u.GetWindowDC(hwnd)
    mfcDC = g.CreateCompatibleDC(hwndDC)
    bmp = g.CreateCompatibleBitmap(hwndDC, w, h)
    g.SelectObject(mfcDC, bmp)
    # PW_RENDERFULLCONTENT=2，抓取窗口自身内容（不受遮挡影响）
    u.PrintWindow(hwnd, mfcDC, 2)
    from PIL import Image
    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_long),
                    ("biHeight", ctypes.c_long), ("biPlanes", ctypes.c_uint16),
                    ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                    ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_long),
                    ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", ctypes.c_uint32),
                    ("biClrImportant", ctypes.c_uint32)]
    bi = BITMAPINFOHEADER()
    bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.biWidth = w; bi.biHeight = -h; bi.biPlanes = 1; bi.biBitCount = 32
    bi.biCompression = 0
    buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(mfcDC, bmp, 0, h, buf, ctypes.byref(bi), 0)
    img = Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1)
    img.save(OUT / name)
    g.DeleteObject(bmp); g.DeleteDC(mfcDC); u.ReleaseDC(hwnd, hwndDC)

# 清残留
subprocess.run(["taskkill", "/F", "/IM", EXE.name], capture_output=True)
subprocess.run(["taskkill", "/F", "/IM", OLD.name], capture_output=True)
time.sleep(1)

# G：先起旧版 V4.7，再启 V4.7.2，应零弹窗强杀旧版
old_proc = subprocess.Popen([str(OLD)])
time.sleep(4)
old_alive_before = old_proc.poll() is None
print("old V4.7 running before:", old_alive_before)
new_proc = subprocess.Popen([str(EXE)])
deadline = time.monotonic() + 6
while old_proc.poll() is None and time.monotonic() < deadline:
    time.sleep(0.2)
old_gone = old_proc.poll() is not None
print("old V4.7 force-killed by V4.7.2 (G):", old_gone)
assert old_gone, "G 强杀旧版失败"
wins = []
deadline = time.monotonic() + 20
while not wins and time.monotonic() < deadline:
    time.sleep(0.5)
    wins = find_window("V4.7.2") or find_window_by_pid(new_proc.pid)
if not wins:
    print("visible titles:", [t for _, t in find_window("")][:40])
assert wins, "未找到 V4.7.2 主窗口"
hwnd, title = wins[0]
print("main window title:", title)
assert "V4.7.2" in title, title
shot(hwnd, "24_exe真机_V471.png")
print("PASS: Windows exe real-machine, title V4.7.2, G force-kill old V4.7, screenshot saved")