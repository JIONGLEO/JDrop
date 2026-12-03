# -*- coding: utf-8 -*-
"""V4.9.9：应用图标 / Logo 全部来自官方品牌母版（resources/brand/master.svg，
唯一设计源由 src/brand.py 渲染，build/brand_gen.py 生成全平台资产）。

本模块仅保留运行时接口：render(size)（任意尺寸，带缓存）与托盘三态徽章。
禁止在本模块重新设计图形。
"""
from __future__ import annotations

import threading
from typing import Dict

from PIL import Image, ImageDraw

import brand

_cache: Dict[int, Image.Image] = {}
_lock = threading.Lock()


def render(size: int) -> Image.Image:
    """渲染 size×size 官方 Logo（自母版等比缩放）。"""
    if not isinstance(size, int) or size <= 0:
        raise ValueError("size 必须为正整数")
    with _lock:
        hit = _cache.get(size)
        if hit is not None:
            return hit.copy()
        out = brand.official_logo(size)
        _cache[size] = out.copy()
    return out


def clear_cache():
    with _lock:
        _cache.clear()


def _tray_variant(kind: str) -> Image.Image:
    """托盘状态图标：官方 Logo + 右下角状态徽章（白色隔离环）；normal 无徽章。"""
    base = render(64).convert("RGBA")
    if kind == "normal":
        return base
    d = ImageDraw.Draw(base)
    cx, cy = 49, 49
    d.ellipse([cx - 15, cy - 15, cx + 15, cy + 15], fill=(255, 255, 255, 255))
    color = {"ask": (217, 119, 6), "transfer": (22, 163, 74),
             "unread": (220, 38, 38)}[kind]
    d.ellipse([cx - 12, cy - 12, cx + 12, cy + 12], fill=color + (255,))
    if kind == "ask":
        d.arc([cx - 6, cy - 8, cx + 6, cy + 2], start=180, end=90, fill=(255, 255, 255, 255), width=3)
        d.line([(cx + 5, cy - 3), (cx + 5, cy - 1), (cx, cy + 2)], fill=(255, 255, 255, 255), width=3)
        d.ellipse([cx - 2, cy + 5, cx + 2, cy + 9], fill=(255, 255, 255, 255))
    elif kind == "transfer":
        d.polygon([(cx - 7, cy - 2), (cx - 1, cy - 2), (cx - 4, cy - 8)], fill=(255, 255, 255, 255))
        d.rectangle([cx - 5, cy - 2, cx - 3, cy + 5], fill=(255, 255, 255, 255))
        d.polygon([(cx + 1, cy + 2), (cx + 7, cy + 2), (cx + 4, cy + 8)], fill=(255, 255, 255, 255))
        d.rectangle([cx + 3, cy - 5, cx + 5, cy + 2], fill=(255, 255, 255, 255))
    else:
        d.ellipse([cx - 4, cy - 4, cx + 4, cy + 4], fill=(255, 255, 255, 255))
    return base


def write_assets(base):
    """兼容入口：委托 build/brand_gen.py 重新生成全平台资产（含托盘三态）。"""
    from pathlib import Path
    import subprocess
    res = Path(base) / "resources"
    script = Path(__file__).resolve().parents[1] / "build" / "brand_gen.py"
    subprocess.run([sys.executable, str(script)], check=True,
                   cwd=str(Path(__file__).resolve().parents[1]))
    for kind in ("ask", "transfer", "unread"):
        _tray_variant(kind).save(res / f"tray_{kind}.png")
    return res / "app_icon.png", res / "app_icon.ico"


import sys  # noqa: E402
