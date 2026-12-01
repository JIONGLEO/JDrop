# -*- coding: utf-8 -*-
"""渲染全部 24 个头像成一张对比图（light / dark 两行），用于目视验收。"""
import sys, pathlib
sys.path.insert(0, r"E:\JDrop_V4.7.2\src")
import avatar_library as av
from PIL import Image, ImageDraw

ids = av.AVATAR_IDS
S, PAD = 96, 10
W = len(ids) * (S + PAD) + PAD
H = 2 * (S + PAD + 16) + PAD
img = Image.new("RGBA", (W, H), (255, 255, 255, 255))
d = ImageDraw.Draw(img)
eyes = ["blue", "green", "purple", "brown", "gray", "black", "amber", "cyan"]
for row, theme in enumerate(("light", "dark")):
    y = PAD + row * (S + PAD + 16)
    d.rectangle([0, y - 4, W, y + S + 14], fill=(248, 250, 252, 255) if theme == "light" else (30, 36, 48, 255))
    for i, aid in enumerate(ids):
        im = av.render(aid, S, eyes[i % 8], theme)
        x = PAD + i * (S + PAD)
        img.alpha_composite(im, (x, y))
        d.text((x, y + S + 1), av.AVATAR_NAMES[aid], fill=(80, 90, 110) if theme == "light" else (200, 210, 230))
out = pathlib.Path(r"E:\JDrop_V4.7.2\tests\40_头像全家福_V4.6.11.png")
img.save(out)
print(out)
