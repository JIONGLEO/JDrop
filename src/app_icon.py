# -*- coding: utf-8 -*-
"""V4.7.2：JDrop 应用图标 / Logo 完全重设计 ——「双气泡 · J」（用户选定 B 案）。

单一数据源：render(size) 任意尺寸 4× 超采样 LANCZOS，16px 仍清晰。
设计语言：白色圆角方底（新拟态轻投影 + 发丝描边）+ 两个相互咬合的圆角对话气泡
（左下亮蓝 #3B82F6 / 右上深海军蓝 #1E3A8A），中央白色粗笔画字母 J 坐在两气泡
交叠区上，寓意「双向沟通 + JDrop」。替代 V4.6.11 的「渐变蓝囧脸传送气泡」。
署名：小囧同学
"""
from __future__ import annotations

import threading
from typing import Dict

from PIL import Image, ImageDraw, ImageFilter

VERSION = "V4.8.2"
_SS = 4
_CANVAS = 100

NAVY = (30, 58, 138)        # #1E3A8A 右上气泡
BLUE = (59, 130, 246)       # #3B82F6 左下气泡
WHITE = (255, 255, 255, 255)
EDGE = (203, 213, 225)      # 白底发丝描边 #CBD5E1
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
    # 2) 白色圆角方底 + 发丝描边（浅色任务栏下保持轮廓）
    d.rounded_rectangle([0, 0, 99 * f, 96 * f], radius=24 * f, fill=WHITE,
                        outline=EDGE + (255,), width=max(1, round(0.8 * f)))

    # 3) 右上深海军蓝气泡（先画，被左下气泡压住交叠区）
    d.rounded_rectangle([42 * f, 18 * f, 86 * f, 60 * f], radius=13 * f, fill=NAVY + (255,))
    d.polygon([(72 * f, 58 * f), (82 * f, 58 * f), (78 * f, 70 * f)], fill=NAVY + (255,))
    # 4) 左下亮蓝气泡 + 左下尾翼
    d.rounded_rectangle([14 * f, 32 * f, 62 * f, 76 * f], radius=13 * f, fill=BLUE + (255,))
    d.polygon([(22 * f, 74 * f), (34 * f, 74 * f), (20 * f, 88 * f)], fill=BLUE + (255,))

    # 5) 白色粗笔画 J：顶横 + 竖笔 + 底部左钩 + 左端短挑，
    #    全部落在两气泡并集内，16px 下笔画约 1.3px 仍可辨。
    lw = max(1, round(8 * f))
    _stroke(d, [(48 * f, 30 * f), (60 * f, 30 * f)], lw, WHITE)          # 顶横
    _stroke(d, [(56 * f, 30 * f), (56 * f, 50 * f)], lw, WHITE)          # 竖笔
    d.arc([40 * f, 42 * f, 56 * f, 58 * f], start=0, end=180, fill=WHITE, width=lw)  # 底钩
    _stroke(d, [(40 * f, 50 * f), (40 * f, 45 * f)], lw, WHITE)          # 左挑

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