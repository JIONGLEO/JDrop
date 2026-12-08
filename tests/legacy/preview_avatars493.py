# -*- coding: utf-8 -*-
"""V4.9.3 头像库 12×3 预览页（浅色 + 深色），供目视验收。"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src"))
from PIL import Image, ImageDraw, ImageFont
import avatar_library as al

OUT = os.path.dirname(os.path.abspath(__file__))
CELL, PAD, LBL = 96, 10, 26
cols = len(al.PALETTE_IDS)
rows = len(al.AVATAR_IDS)
W = PAD + cols * (CELL + PAD) + 160
H = PAD + rows * (CELL + LBL + PAD) + PAD
font = None
for fp in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"):
    if os.path.exists(fp):
        font = ImageFont.truetype(fp, 16); break

def sheet(theme, bg, fg, name):
    im = Image.new("RGB", (W, H), bg)
    d = ImageDraw.Draw(im)
    for j, pid in enumerate(al.PALETTE_IDS):
        d.text((PAD + j * (CELL + PAD), 2), al.PALETTE_NAMES[pid], fill=fg, font=font)
    for i, aid in enumerate(al.AVATAR_IDS):
        y = PAD + LBL + i * (CELL + LBL + PAD)
        d.text((PAD, y + CELL + 2), al.AVATAR_NAMES[aid], fill=fg, font=font)
        for j, pid in enumerate(al.PALETTE_IDS):
            av = al.render(aid, CELL, pid, theme)
            im.paste(av, (PAD + j * (CELL + PAD), y), av)
    # 旧 ID 兼容示例
    x0 = PAD + cols * (CELL + PAD) + 10
    d.text((x0, PAD + LBL - 22), "旧ID映射", fill=fg, font=font)
    for k, (old, new) in enumerate(al._LEGACY_AVATAR_MAP.items()):
        av = al.render(old, 48, "cream", theme)
        y = PAD + LBL + k * 54
        im.paste(av, (x0, y), av)
        d.text((x0 + 54, y + 14), f"{old}→{al.normalize_avatar(old)}", fill=fg, font=font)
    p = os.path.join(OUT, name)
    im.save(p)
    return p

print(sheet("light", "#F7F8FA", "#2B3442", "v493_avatars_light.png"))
print(sheet("dark", "#1B1D21", "#E6E8EC", "v493_avatars_dark.png"))
