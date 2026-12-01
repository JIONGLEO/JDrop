# -*- coding: utf-8 -*-
import sys
from pathlib import Path
sys.path.insert(0, str(Path(r"E:\JDrop_V4.7.2\src")))
import app_icon
from PIL import Image
sizes = [16, 20, 24, 32, 48, 64, 128, 256]
gap = 24
W = sum(sizes) + gap * (len(sizes) + 1)
band = Image.new("RGBA", (W, 300), (245, 247, 250, 255))
x = gap
for s in sizes:
    band.paste(app_icon.render(s), (x, 150 - s // 2), app_icon.render(s))
    x += s + gap
band.save(Path(r"E:\JDrop_V4.7.2\tests\50z_图标带_V4711.png"))
print("band ok", band.size)