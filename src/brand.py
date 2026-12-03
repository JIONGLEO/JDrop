# -*- coding: utf-8 -*-
"""brand —— V4.9.9 官方品牌资产唯一渲染源（V4.9.9b 栅格直用版）。

官方资产（resources/brand/，用户提供，禁止重绘）：
- master.svg        设计母版（原样入库）
- JDrop_Logo_V2.png 官方栅格母版 1024×1024 RGBA
- JDrop_Logo_V2.ico 官方 ICO（16/24/32/48/64/128/256 七档）

official_logo(size)：
- 16/24/32/48 → 直接取官方 ICO 对应帧（小尺寸最清晰，零变形）；
- 其余尺寸 → 官方 PNG 1024 LANCZOS 等比缩放。
"""
from __future__ import annotations

import threading
from pathlib import Path

from PIL import Image

_CACHE_DIR = Path(__file__).resolve().parent.parent / "resources" / "brand"
ICO_SIZES = (16, 24, 32, 48)

_cache: dict = {}
_lock = threading.Lock()
_ico_img: Image.Image = None
_png_img: Image.Image = None


def _brand_asset(name: str) -> Path:
    for cand in (_CACHE_DIR / name,
                 Path(__file__).resolve().parent / "resources" / "brand" / name):
        if cand.is_file():
            return cand
    return _CACHE_DIR / name


def _ico() -> Image.Image:
    global _ico_img
    with _lock:
        if _ico_img is None:
            _ico_img = Image.open(_brand_asset("JDrop_Logo_V2.ico"))
    return _ico_img


def _png() -> Image.Image:
    global _png_img
    with _lock:
        if _png_img is None:
            try:
                _png_img = Image.open(_brand_asset("JDrop_Logo_V2.png")).convert("RGBA")
            except Exception:
                # V4.9.9b 兜底：frozen 提取异常（杀软/文件锁）时使用内嵌官方 PNG
                import base64
                import io
                from brand_png_b64 import PNG_B64
                _png_img = Image.open(io.BytesIO(base64.b64decode(PNG_B64))).convert("RGBA")
    return _png_img


def official_logo(size: int) -> Image.Image:
    size = max(1, int(size))
    key = size
    with _lock:
        hit = _cache.get(key)
        if hit is not None:
            return hit.copy()
    if size in ICO_SIZES:
        ico = _ico()
        ico.size = (size, size)          # IcoImagePlugin：切换到对应帧
        out = ico.copy().convert("RGBA")
    else:
        out = _png().resize((size, size), Image.LANCZOS)
    with _lock:
        _cache[key] = out.copy()
    return out


def clear_cache():
    with _lock:
        _cache.clear()
