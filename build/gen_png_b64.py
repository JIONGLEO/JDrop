# -*- coding: utf-8 -*-
"""生成 src/brand_png_b64.py：官方 PNG 内嵌 base64 兜底（防运行时文件读取失败）。"""
import base64
from pathlib import Path

data = (Path(__file__).resolve().parents[1] / "resources" / "brand" / "JDrop_Logo_V2.png").read_bytes()
b64 = base64.b64encode(data).decode("ascii")
lines = [b64[i:i + 96] for i in range(0, len(b64), 96)]
out = ('# 官方 PNG（1024x1024 RGBA）内嵌兜底，由 build/brand_gen.py 生成，勿手改\n'
       'PNG_B64 = (\n' + '\n'.join(f'    "{ln}"' for ln in lines) + '\n)\n')
(Path(__file__).resolve().parents[1] / "src" / "brand_png_b64.py").write_text(out, encoding="utf-8")
print("EMBED_OK", len(data), "->", len(b64))
