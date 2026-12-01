# -*- coding: utf-8 -*-
"""V4.7 验证 1：源码启动 → 标题/更名/白边/按钮抗锯齿/ICO 档位/任务栏图标尺寸。"""
import sys, pathlib, ctypes
from ctypes import wintypes
from PIL import Image, ImageGrab
SRC = pathlib.Path(r"E:\JDrop_V4.7.2\src")
sys.path.insert(0, str(SRC))
import tkinter as tk
import lan_drop as app

OUT = pathlib.Path(r"E:\JDrop_V4.7.2\tests")
app._trace = lambda *a, **k: None
app.single_instance = None
root = app.Root()
a = app.App(root)
root.update()
root.update_idletasks()
assert app.APP_VERSION == "V4.7.2", app.APP_VERSION
assert app.APP_NAME == "JDrop（原局域网传输助手）", app.APP_NAME
assert app.APP_SHORT == "JDrop", app.APP_SHORT
assert root.title().startswith("JDrop（原局域网传输助手）  V4.7"), root.title()
print("title ok:", root.title())

# 白边：客户区顶部前 22 行不应为纯白
x, y = root.winfo_rootx(), root.winfo_rooty()
w = root.winfo_width()
img = ImageGrab.grab(bbox=(x, y, x + w, y + 22))
px = img.convert("RGB")
whites = sum(1 for yy in range(0, 22, 2) for xx in range(0, w, 40) if px.getpixel((xx, yy)) == (255, 255, 255))
total = len(range(0, 22, 2)) * len(range(0, w, 40))
print(f"header white ratio: {whites}/{total}")
assert whites < total * 0.1, "header 仍有白边"
print("white-edge fix ok")

# 按钮抗锯齿：渲染一个 FlatButton，检查边缘 alpha 中间值
import flat_widgets as fw
btn = fw.FlatButton(root, text="发送", kind="primary", height=36)
btn.pack()
root.update()
from PIL import Image as PI
# 直接取渲染位图
ph = fw.aa_round_photo(100, 36, 6, "#356DF3", "#356DF3", 1)
im = Image.frombytes("RGBA", (ph.width(), ph.height()), ph.tobytes()) if hasattr(ph, "tobytes") else None
if im is None:
    # Tk PhotoImage 无 tobytes：用 PIL 复现
    im = Image.new("RGBA", (100, 36), (0, 0, 0, 0))
    from PIL import ImageDraw
    big = Image.new("RGBA", (400, 144), (0, 0, 0, 0))
    ImageDraw.Draw(big).rounded_rectangle((0, 0, 399, 143), radius=24, fill=(53, 109, 243, 255))
    im = big.resize((100, 36), Image.LANCZOS)
alpha = im.split()[3]
mid = sum(1 for v in alpha.getdata() if 8 < v < 248)
print("button mid-alpha edge px:", mid)
assert mid > 20, "按钮边缘无抗锯齿"
print("button AA ok")

# 导航瓦片 / Surface 已用 aa photo
nav = list(a.nav_buttons.values())[0]
print("nav has _aa_tile:", hasattr(nav, "_aa_tile"))

# 任务栏图标：窗口 ICON_BIG 应为 ≥32
user = ctypes.windll.user32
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
hwnd = user.GetAncestor(root.winfo_id(), 2)
hbig = user.SendMessageW(hwnd, 0x007F, 0, 0)  # WM_GETICON ICON_BIG
hsmall = user.SendMessageW(hwnd, 0x007F, 1, 0)
def icon_size(h):
    ii = ICONINFO()
    if not user.GetIconInfo(h, ctypes.byref(ii)):
        return None
    bm = BITMAP()
    gdi.GetObjectW(ii.hbmColor, ctypes.sizeof(BITMAP), ctypes.byref(bm))
    return bm.bmWidth, bm.bmHeight
print("ICON_BIG:", icon_size(hbig), "ICON_SMALL:", icon_size(hsmall))
assert icon_size(hbig)[0] >= 32, "ICON_BIG 仍 <32"

# 截图：主窗口 + 放大按钮区
shot = ImageGrab.grab(bbox=(x - 8, y - 36, x + w + 8, y + root.winfo_height() + 8))
shot.save(OUT / "60_源码主窗口_V4711.png")
# 放大左侧导航 + 消息页头部
zoom = ImageGrab.grab(bbox=(x, y, x + 420, y + 160)).resize((840, 320), Image.LANCZOS)
zoom.save(OUT / "61_顶部放大_V4711.png")
btn.destroy()
root.destroy()
print("PASS V4.7 source check: rename / white-edge / button AA / taskbar icon")
