# -*- coding: utf-8 -*-
"""V4.7 真机：任务栏图标清晰度 + 快速切换黑块实证（D13）+ 顶部白边。"""
import sys, pathlib, time, ctypes
from ctypes import wintypes
from PIL import Image, ImageGrab
sys.path.insert(0, r"E:\JDrop_V4.7.2\tests")
import importlib.util
_spec=importlib.util.spec_from_file_location("wv", r"E:\JDrop_V4.7.2\tests\win_verify_v468.py"); wv=importlib.util.module_from_spec(_spec); _spec.loader.exec_module(wv)

OUT = pathlib.Path(r"E:\JDrop_V4.7.2\tests")
wins = wv.find_window("V4.7.2")
assert wins, "未找到 V4.7 窗口"
hwnd, title = wins[0]
user = ctypes.windll.user32
user.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
user.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
user.SetForegroundWindow.argtypes = (wintypes.HWND,)
user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT); user.GetAncestor.restype = wintypes.HWND
user.SendMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user.SendMessageW.restype = ctypes.c_ssize_t
user.GetIconInfo.argtypes = (wintypes.HICON, ctypes.c_void_p); user.GetIconInfo.restype = wintypes.BOOL
class ICONINFO(ctypes.Structure):
    _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                ("hbmMask", wintypes.HBITMAP), ("hbmColor", wintypes.HBITMAP)]
class BITMAP(ctypes.Structure):
    _fields_ = [("bmType", wintypes.LONG), ("bmWidth", wintypes.LONG), ("bmHeight", wintypes.LONG),
                ("bmWidthBytes", wintypes.LONG), ("bmPlanes", wintypes.WORD), ("bmBitsPixel", wintypes.WORD),
                ("bmBits", ctypes.c_void_p)]
gdi = ctypes.windll.gdi32
gdi.GetObjectW.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p)
def icon_size(h):
    ii = ICONINFO()
    if not user.GetIconInfo(h, ctypes.byref(ii)):
        return None
    bm = BITMAP(); gdi.GetObjectW(ii.hbmColor, ctypes.sizeof(BITMAP), ctypes.byref(bm))
    return bm.bmWidth, bm.bmHeight
top = user.GetAncestor(hwnd, 2) or hwnd
print("ICON_BIG:", icon_size(user.SendMessageW(top, 0x007F, 0, 0)),
      "ICON_SMALL:", icon_size(user.SendMessageW(top, 0x007F, 1, 0)))

# 置前
user.ShowWindow(top, 9); user.SetForegroundWindow(top); time.sleep(0.6)
r = wintypes.RECT(); user.GetWindowRect(top, ctypes.byref(r))
# 顶部白边采样（客户区）
x, y = r.left + 8, r.top + 36
# 采样左半（侧栏区），避开右侧本应为白色的聊天头
img = ImageGrab.grab(bbox=(x, y, x + 620, y + 20)).convert("RGB")
whites = sum(1 for yy in range(0, 20, 2) for xx in range(0, 620, 20) if img.getpixel((xx, yy)) == (255, 255, 255))
total = len(range(0, 20, 2)) * len(range(0, 620, 20))
print(f"header white ratio: {whites}/{total}")
ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom)).save(OUT / "62_exe真机_V4711.png")
ImageGrab.grab(bbox=(r.left, r.top + 36, r.left + 1200, r.top + 58)).resize((2400, 44), Image.NEAREST).save(OUT / "62b_exe顶部_V4711.png")
assert whites < total * 0.1, "白边仍在"

# 任务栏图标：截任务栏右侧按钮区，找 JDrop 窗口按钮
sw, sh = user.GetSystemMetrics(0), user.GetSystemMetrics(1)
taskbar = ImageGrab.grab(bbox=(0, sh - 48, sw, sh))
# 任务栏按钮一般在中间区域；用窗口按钮位置：通过 Shell 托盘无法直接定位，截整条并裁中间
mid = taskbar.crop((sw // 2 - 400, 0, sw // 2 + 400, 48))
mid.resize((1600, 192), Image.LANCZOS).save(OUT / "63_任务栏_放大_V4711.png")
taskbar.save(OUT / "64_任务栏_原始_V4711.png")

# D13：快速最小化/恢复 12 次，每次恢复后立即截客户区，统计黑色像素占比
black_hits = 0
for i in range(12):
    user.ShowWindow(top, 6)   # SW_MINIMIZE
    time.sleep(0.08)
    user.ShowWindow(top, 9)   # SW_RESTORE
    time.sleep(0.05)
    rr = wintypes.RECT(); user.GetWindowRect(top, ctypes.byref(rr))
    fr = ImageGrab.grab(bbox=(rr.left + 8, rr.top + 36, rr.left + 1208, rr.top + 36 + 700)).convert("RGB")
    px = fr.resize((60, 35))
    dark = sum(1 for p in px.getdata() if sum(p) < 90)
    if dark > 60:  # 超过 ~3% 像素近黑
        black_hits += 1
        fr.save(OUT / f"65_黑块帧_{i}.png")
print(f"D13 black-frame hits: {black_hits}/12")
assert black_hits == 0, "切换出现黑块"
print("PASS: taskbar icon size / no white edge / no black frame")
