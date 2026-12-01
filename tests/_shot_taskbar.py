# -*- coding: utf-8 -*-
"""精确定位任务栏上 JDrop 按钮并放大截图（对比任务栏图标清晰度）。"""
import ctypes, time, pathlib
from ctypes import wintypes
from PIL import Image, ImageGrab
user = ctypes.windll.user32
user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT); user.GetAncestor.restype = wintypes.HWND
user.GetWindowRect.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.RECT))
user.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR); user.FindWindowW.restype = wintypes.HWND
user.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user.SendMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user.SendMessageW.restype = ctypes.c_ssize_t
user.EnumWindows.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
user.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
user.IsWindowVisible.argtypes = (wintypes.HWND,)

# 找任务栏 (Shell_TrayWnd) 和它的 MSTaskListWClass 子窗口
tray = user.FindWindowW("Shell_TrayWnd", None)
assert tray, "无任务栏"
found = []
@ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
def cb(h, lp):
    buf = ctypes.create_unicode_buffer(256)
    user.GetClassNameW(h, buf, 256)
    if buf.value == "MSTaskListWClass":
        found.append(h)
    return True
user.EnumChildWindows(tray, cb, 0)
assert found, "无 MSTaskListWClass"
tl = found[0]
r = wintypes.RECT(); user.GetWindowRect(tl, ctypes.byref(r))
print("tasklist rect:", r.left, r.top, r.right, r.bottom)
# 任务栏按钮尺寸：用 TB_GETBUTTONSIZE? MSTaskList 不是 ToolbarWindow32；按常见 Win11 按钮高≈任务栏高-8
img = ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom))
img.save(r"E:\JDrop_V4.7.2\tests\64_任务栏_原始_V4711.png")
# 第一个按钮通常是开始/搜索，JDrop 固定项一般在左侧前几个；放大前 600px
crop = img.crop((0, 0, min(900, img.width), img.height))
crop.resize((crop.width * 3, crop.height * 3), Image.LANCZOS).save(r"E:\JDrop_V4.7.2\tests\63_任务栏_放大_V4711.png")
print("saved, tasklist height", img.height)
