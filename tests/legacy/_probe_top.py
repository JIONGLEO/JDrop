# -*- coding: utf-8 -*-
"""V4.7 探针：启动 App，量 header 实际高度 / 各接缝 y 坐标 / 截图顶部 120px。"""
import sys, pathlib, ctypes
SRC = pathlib.Path(r"E:\JDrop_V4.7.2\src")
sys.path.insert(0, str(SRC))
import tkinter as tk
from PIL import ImageGrab
import lan_drop as app

app._trace = lambda *a, **k: None
try:
    app.single_instance = None
except Exception:
    pass
root = app.Root()
a = app.App(root)
root.update()
h = a.shell.header
print("header req/act height:", h.winfo_reqheight(), h.winfo_height())
print("header y(root):", h.winfo_rooty() - root.winfo_rooty())
print("header children:", [(c.winfo_class(), c.winfo_height(), c.winfo_y(), c.winfo_manager()) for c in h.winfo_children()])
nav = a.shell.navigation
print("nav y/height:", nav.winfo_y(), nav.winfo_height())
content = a.shell.content
print("content y/height:", content.winfo_y(), content.winfo_height())
print("root winfo y/height:", root.winfo_y(), root.winfo_height())
print("shell y/height:", a.shell.winfo_y(), a.shell.winfo_height())
# 截图顶部 160 px 放大
x, y = root.winfo_rootx(), root.winfo_rooty()
w = root.winfo_width()
img = ImageGrab.grab(bbox=(x, y - 40, x + w, y + 120))
img = img.resize((img.width * 2, img.height * 2))
out = pathlib.Path(r"E:\JDrop_V4.7.2\tests\_probe_top.png")
img.save(out)
# 采样标题栏下方各列像素
img2 = ImageGrab.grab(bbox=(x, y - 40, x + w, y + 120))
for yy in range(0, 160, 4):
    row = [img2.getpixel((xx, yy)) for xx in (5, 40, 300, 700, 1200)]
    print(yy - 40, row)
root.destroy()
