# -*- coding: utf-8 -*-
"""V4.7：重生成 ICO 并验证档位。"""
import sys
sys.path.insert(0, r"E:\JDrop_V4.7.2\src")
import app_icon
from PIL import Image
png, ico = app_icon.write_assets(r"E:\JDrop_V4.7.2")
im = Image.open(ico)
print("ICO sizes:", sorted(im.ico.sizes()))
for s in sorted(im.ico.sizes()):
    fr = im.ico.getimage(s)
    print(f"  {s}: {fr.mode} {fr.size}")
