# -*- coding: utf-8 -*-
"""brand_gen —— V4.9.9 官方品牌资产自动化生成脚本。

SVG（resources/brand/master.svg）为唯一设计母版，派生：
- Windows：resources/app_icon.ico（16..256 全 10 档 PNG 编码）+ app_icon.png（512 母版）
- PySide6：resources/app_icon_<size>.png（16..512）
- Web（PWA）：resources/web/icon-192.png / icon-512.png / apple-touch-icon.png
- macOS：resources/brand/JDrop.icns（Pillow ICNS，多档）+ menubar_template.png（单色模板）
- 生成清单：resources/brand/manifest.json（文件/尺寸/SHA256），供发布核验。

用法：python build/brand_gen.py   （在仓库根目录或任意目录均可）
"""
from __future__ import annotations

import hashlib
import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PIL import Image  # noqa: E402
import brand  # noqa: E402

ICO_SIZES = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
PNG_SIZES = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256, 512]
WEB_SIZES = [192, 512]
MANIFEST: list = []


def sha(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def emit(dest: Path, img: Image.Image = None, data: bytes = None):
    dest.parent.mkdir(parents=True, exist_ok=True)
    if img is not None:
        img.save(dest)
    elif data is not None:
        dest.write_bytes(data)
    data = dest.read_bytes()
    MANIFEST.append({"file": str(dest.relative_to(ROOT)).replace("\\", "/"),
                     "bytes": len(data), "sha256": sha(data)})


def main():
    # V4.9.9b：官方资产原样入库（SVG/PNG/ICO 三件套，禁止重绘）
    brand_dir = ROOT / "resources" / "brand"
    for name in ("JDrop_Logo_V2.svg", "JDrop_Logo_V2.png", "JDrop_Logo_V2.ico"):
        emit(brand_dir / name, data=(brand._brand_asset(name).read_bytes()
             if brand._brand_asset(name).is_file() else None))
    print("OFFICIAL_ASSETS", [a["file"] for a in MANIFEST[-3:]])

    res = ROOT / "resources"
    # app_icon.png：官方 PNG 1024 原样拷贝（运行时按需缩放）
    emit(res / "app_icon.png", brand.official_logo(512))
    # ICO：直接采用官方 ICO（含官方 16..256 七档，零变形）
    emit(res / "app_icon.ico",
         data=brand._brand_asset("JDrop_Logo_V2.ico").read_bytes())
    # V4.9.9b：全档位重生成（16/24/32/48 取官方 ICO 帧；20/40 及更大从
    # 官方 PNG 1024 缩放）——任何旧档位文件不得残留
    for s in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256, 512):
        emit(res / f"app_icon_{s}.png", brand.official_logo(s))

    # Web（PWA）
    web = res / "web"
    for s in WEB_SIZES:
        emit(web / f"icon-{s}.png", brand.official_logo(s))
    emit(web / "apple-touch-icon.png", brand.official_logo(180))

    # macOS：ICNS（Pillow 写多档）+ 菜单栏单色模板（黑色透明底，setIsMask 用）
    try:
        icns_sizes = [16, 32, 64, 128, 256, 512, 1024]
        imgs = [brand.official_logo(s) for s in icns_sizes]
        ib = io.BytesIO()
        imgs[-1].save(ib, format="ICNS",
                      sizes=[(s, s) for s in icns_sizes],
                      append_images=imgs[:-1])
        emit(res / "brand" / "JDrop.icns", data=ib.getvalue())
        print("ICNS_OK", ib.getbuffer().nbytes)
    except Exception as e:
        print("ICNS_SKIP", e)
    sil = brand.official_logo(44).convert("RGBA")
    mono = Image.new("RGBA", sil.size, (0, 0, 0, 0))
    px, pa = sil.load(), mono.load()
    for y in range(sil.size[1]):
        for x in range(sil.size[0]):
            r, g, b, a = px[x, y]
            pa[x, y] = (0, 0, 0, a)
    emit(res / "brand" / "menubar_template.png", mono)

    mf = res / "brand" / "manifest.json"
    mf.write_text(json.dumps({"master": "resources/brand/master.svg",
                              "primary": "#2159D9",
                              "assets": MANIFEST}, ensure_ascii=False, indent=1),
                  encoding="utf-8")
    total = sum(a["bytes"] for a in MANIFEST)
    print(f"BRAND_GEN_OK {len(MANIFEST)} files, {total/1024:.0f} KiB -> {mf}")

    # 托盘全态（彩色 Logo + 状态徽章）：png + ico 全尺寸；normal 无徽章
    sys.path.insert(0, str(ROOT / "src"))
    import app_icon  # noqa: E402
    for kind in ("normal", "ask", "transfer", "unread"):
        img = app_icon._tray_variant(kind)
        emit(res / f"tray_{kind}.png", img)
        sizes = [16, 20, 24, 32, 40, 48, 64]
        imgs = [img.resize((s, s), Image.LANCZOS) for s in sizes]
        ib = io.BytesIO()
        imgs[-1].save(ib, format="ICO", sizes=[(s, s) for s in sizes],
                      append_images=imgs[:-1], bitmap_format="png")
        emit(res / f"tray_{kind}.ico", data=ib.getvalue())
    print("TRAY_OK")


if __name__ == "__main__":
    main()
