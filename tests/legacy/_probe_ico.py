# -*- coding: utf-8 -*-
"""V4.7 探针：ICO 各档尺寸/像素质量 + 任务栏 DPI 下系统实际取用尺寸。"""
import sys, pathlib, ctypes
from PIL import Image
ico = pathlib.Path(r"E:\JDrop_V4.7.2\resources\app_icon.ico")
im = Image.open(ico)
print("ICO sizes:", sorted(im.ico.sizes()))
for s in sorted(im.ico.sizes()):
    fr = im.ico.getimage(s)
    # 采样中心区 alpha 变化率，粗判清晰度：统计非 0/255 中间 alpha 像素占比（抗锯齿边缘）
    a = fr.convert("RGBA").split()[3]
    px = list(a.getdata())
    mid = sum(1 for v in px if 8 < v < 248)
    print(f"  {s}: mode={fr.mode} mid-alpha={mid}/{len(px)}")
# 任务栏图标尺寸
u = ctypes.windll.user32
try:
    u.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    pass
print("SM_CXICON(11):", u.GetSystemMetrics(11), "SM_CXSMICON(49):", u.GetSystemMetrics(49))
hdc = u.GetDC(0)
g = ctypes.windll.gdi32
print("LOGPIXELSX:", g.GetDeviceCaps(hdc, 88), "-> DPI", g.GetDeviceCaps(hdc, 88))
u.ReleaseDC(0, hdc)
# 源码 app_icon.render 的尺寸链
sys.path.insert(0, r"E:\JDrop_V4.7.2\src")
import app_icon
print("render sizes:", [s for s in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)])
img16 = app_icon.render(16); img32 = app_icon.render(32)
print("render(16) size:", img16.size, "render(32):", img32.size)
