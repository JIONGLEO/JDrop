# -*- coding: utf-8 -*-
"""V4.9.8：JDrop 应用图标 / Logo 重设计 ——「纸飞机 · 传输」（一切以传输为主）。

单一数据源：render(size) 任意尺寸 4× 超采样 LANCZOS，16px 仍清晰。
设计语言：主题蓝渐变圆角方底（#3370FF → #1E4FC4，与界面主色一致）+
白色纸飞机（右上进、左下出，折面双色区分层次）+ 左下两道速度线，
寓意「局域网内即点即达」。替代 V4.7.2 的「双气泡 · J」（对话语义）。
署名：小囧同学
"""
from __future__ import annotations

import threading
from typing import Dict

from PIL import Image, ImageDraw, ImageFilter

VERSION = "V4.9.8"
_SS = 4
_CANVAS = 100

TOP = (51, 112, 255)        # #3370FF 渐变顶（界面主色）
BOTTOM = (30, 79, 196)      # #1E4FC4 渐变底
WHITE = (255, 255, 255, 255)
FOLD = (219, 234, 254)      # #DBEAFE 折面（浅一档，区分层次）
SHADOW = (15, 23, 42, 55)   # 新拟态轻投影

_cache: Dict[int, Image.Image] = {}
_lock = threading.Lock()


def _cap(d, x, y, r, fill):
    d.ellipse([x - r, y - r, x + r, y + r], fill=fill)


def _stroke(d, pts, width, fill):
    """圆头粗笔画（折线 + 端点圆帽）。"""
    d.line(pts, fill=fill, width=width, joint="curve")
    for x, y in (pts[0], pts[-1]):
        _cap(d, x, y, width / 2, fill)


def _gradient_base(im: Image.Image, f: float):
    """逐行插值的主题蓝渐变圆角底。"""
    mask = Image.new("L", im.size, 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([0, 0, 99 * f, 96 * f], radius=24 * f, fill=255)
    grad = Image.new("RGBA", im.size)
    gd = ImageDraw.Draw(grad)
    for y in range(0, 97 * int(f) + 1):
        t = min(1.0, y / (96 * f))
        c = tuple(int(TOP[i] + (BOTTOM[i] - TOP[i]) * t) for i in range(3)) + (255,)
        gd.line([(0, y), (im.size[0], y)], fill=c)
    im.paste(grad, (0, 0), mask)


def render(size: int) -> Image.Image:
    """渲染 size×size RGBA 图标。"""
    if not isinstance(size, int) or size <= 0:
        raise ValueError("size 必须为正整数")
    with _lock:
        hit = _cache.get(size)
        if hit is not None:
            return hit.copy()
    f = size * _SS / _CANVAS
    ss = size * _SS
    im = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))

    # 1) 新拟态轻投影（向下 2.5 单位，高斯模糊）
    sh = Image.new("RGBA", (ss, ss), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    sd.rounded_rectangle([3 * f, 5 * f, 97 * f, 99 * f], radius=24 * f, fill=SHADOW)
    sh = sh.filter(ImageFilter.GaussianBlur(max(1.0, 2.2 * f)))
    im.alpha_composite(sh)

    d = ImageDraw.Draw(im)
    # 2) 主题蓝渐变圆角方底
    _gradient_base(im, f)

    # 3) 白色纸飞机：主体大三角 + 下折面（浅一档区分层次）
    d.polygon([(84 * f, 14 * f), (14 * f, 48 * f), (44 * f, 58 * f)],
              fill=WHITE)
    d.polygon([(84 * f, 14 * f), (48 * f, 60 * f), (52 * f, 86 * f)],
              fill=FOLD + (255,))

    # 4) 左下两道速度线（圆头短横，示意即点即达）
    lw = max(1, round(6 * f))
    _stroke(d, [(14 * f, 70 * f), (38 * f, 70 * f)], lw, WHITE)
    _stroke(d, [(22 * f, 82 * f), (46 * f, 82 * f)], lw, WHITE)

    out = im.resize((size, size), Image.LANCZOS)
    with _lock:
        _cache[size] = out.copy()
    return out


def clear_cache():
    with _lock:
        _cache.clear()


def _tray_variant(kind: str) -> Image.Image:
    """托盘状态图标：64px  Logo + 右下角状态徽章（白色隔离环）。"""
    base = render(64).convert("RGBA")
    d = ImageDraw.Draw(base)
    cx, cy = 49, 49
    d.ellipse([cx - 15, cy - 15, cx + 15, cy + 15], fill=WHITE)
    color = {"ask": (217, 119, 6), "transfer": (22, 163, 74),
             "unread": (220, 38, 38)}[kind]
    d.ellipse([cx - 12, cy - 12, cx + 12, cy + 12], fill=color + (255,))
    if kind == "ask":
        # 白色问号（几何绘制，不依赖字体）
        d.arc([cx - 6, cy - 8, cx + 6, cy + 2], start=180, end=90, fill=WHITE, width=3)
        d.line([(cx + 5, cy - 3), (cx + 5, cy - 1), (cx, cy + 2)], fill=WHITE, width=3)
        d.ellipse([cx - 2, cy + 5, cx + 2, cy + 9], fill=WHITE)
    elif kind == "transfer":
        # 白色上下双箭头
        d.polygon([(cx - 7, cy - 2), (cx - 1, cy - 2), (cx - 4, cy - 8)], fill=WHITE)
        d.rectangle([cx - 5, cy - 2, cx - 3, cy + 5], fill=WHITE)
        d.polygon([(cx + 1, cy + 2), (cx + 7, cy + 2), (cx + 4, cy + 8)], fill=WHITE)
        d.rectangle([cx + 3, cy - 5, cx + 5, cy + 2], fill=WHITE)
    else:
        d.ellipse([cx - 4, cy - 4, cx + 4, cy + 4], fill=WHITE)
    return base


def write_assets(base):
    """生成 resources/app_icon.png（512 母版）、app_icon.ico（全 10 档）与托盘三态。"""
    from pathlib import Path
    res = Path(base) / "resources"
    res.mkdir(parents=True, exist_ok=True)
    render(512).save(res / "app_icon.png")
    # V4.7：ICO 显式写全 10 档（含 20/40/96），并逐档用 PNG 编码（无损）；
    # Pillow 默认 append_images 会把非 2 的幂尺寸丢掉，只剩 7 档。
    sizes = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
    imgs = [render(s) for s in sizes]
    imgs[-1].save(res / "app_icon.ico", format="ICO", sizes=[(s, s) for s in sizes],
                   append_images=imgs[:-1], bitmap_format="png")
    for s in sizes:
        render(s).save(res / f"app_icon_{s}.png")
    for kind in ("ask", "transfer", "unread"):
        _tray_variant(kind).save(res / f"tray_{kind}.png")
    return res / "app_icon.png", res / "app_icon.ico"