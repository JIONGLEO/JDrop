# -*- coding: utf-8 -*-
"""JDrop V4.7.3 —— 内置头像库（完全重绘）。

15 个动物形象 × 6 套可选配色（中文命名），扁平萌系矢量风格，PIL 超采样渲染。
对外 API 与 V4.7.2 保持兼容：render / AVATAR_IDS / EYE_COLOR_IDS / is_valid_* /
DEFAULT_*；其中 eye_color_id 字段自 V4.7.3 起承载「配色方案 ID」（协议字段不变，
旧版 peer 传来瞳色 ID 时自动回落默认配色）。

署名：小囧同学
"""
from __future__ import annotations

import math
from typing import Tuple

from PIL import Image, ImageDraw

# ---------------------------------------------------------------------------
# 配色方案（6 套，中文命名）
# ---------------------------------------------------------------------------
PALETTE_IDS: Tuple[str, ...] = ("natural", "cream", "sakura", "mint", "taro", "lemon")
PALETTE_NAMES = {
    "natural": "自然本色",
    "cream": "奶油橘",
    "sakura": "樱花粉",
    "mint": "薄荷蓝",
    "taro": "香芋紫",
    "lemon": "柠檬黄",
}
_PALETTES = {
    "cream": {"face": "#F6C89F", "ear": "#E8A96B", "inner": "#F7B8C4", "belly": "#FFF3E6"},
    "sakura": {"face": "#F9C6D0", "ear": "#F2A0B2", "inner": "#FDE7EC", "belly": "#FFF0F3"},
    "mint": {"face": "#A8D8CF", "ear": "#7FBFB4", "inner": "#E4F5F1", "belly": "#F0FAF7"},
    "taro": {"face": "#C9B8E8", "ear": "#A992D4", "inner": "#EFE8FA", "belly": "#F6F1FC"},
    "lemon": {"face": "#F7D774", "ear": "#E8B84B", "inner": "#FCEFC7", "belly": "#FFF8E1"},
}

# ---------------------------------------------------------------------------
# 15 个动物（中文名 + 自然本色 + 形态参数）
# ---------------------------------------------------------------------------
_AVATARS = {
    "cat":     {"name": "小猫",   "ear": "point",  "nat": {"face": "#F4C58C", "ear": "#E8B271", "inner": "#F7A9B8", "belly": "#FFF3E6"}, "extra": "whisker"},
    "dog":     {"name": "小狗",   "ear": "flop",   "nat": {"face": "#E8A96B", "ear": "#C98A4E", "inner": "#F7B8C4", "belly": "#FFF3E6"}, "extra": "tongue"},
    "rabbit":  {"name": "兔子",   "ear": "long",   "nat": {"face": "#F4F6FA", "ear": "#E4E8F0", "inner": "#F7B8C4", "belly": "#FFFFFF"}, "extra": "buck"},
    "panda":   {"name": "熊猫",   "ear": "round",  "nat": {"face": "#F4F6FA", "ear": "#2B3442", "inner": "#F7B8C4", "belly": "#FFFFFF"}, "extra": "patch"},
    "fox":     {"name": "狐狸",   "ear": "point",  "nat": {"face": "#F08A4B", "ear": "#D9702F", "inner": "#FFF3E6", "belly": "#FFF3E6"}, "extra": "foxcheek"},
    "bear":    {"name": "小熊",   "ear": "round",  "nat": {"face": "#B9825A", "ear": "#A8744C", "inner": "#EBC9A0", "belly": "#EBC9A0"}, "extra": "muzzle"},
    "tiger":   {"name": "老虎",   "ear": "round",  "nat": {"face": "#F5A63B", "ear": "#D97E1F", "inner": "#FFF3E6", "belly": "#FFF3E6"}, "extra": "stripe"},
    "frog":    {"name": "青蛙",   "ear": "topeye", "nat": {"face": "#6FCF7A", "ear": "#5BB968", "inner": "#E8F7EA", "belly": "#E8F7EA"}, "extra": "wide"},
    "penguin": {"name": "企鹅",   "ear": "none",   "nat": {"face": "#3B4A63", "ear": "#3B4A63", "inner": "#F59E3B", "belly": "#F4F6FA"}, "extra": "peng"},
    "chick":   {"name": "小鸡",   "ear": "tuft",   "nat": {"face": "#FFD966", "ear": "#F5C94B", "inner": "#F59E3B", "belly": "#FFF8E1"}, "extra": "beak"},
    "koala":   {"name": "考拉",   "ear": "big",    "nat": {"face": "#A8B2C2", "ear": "#98A3B5", "inner": "#F7B8C4", "belly": "#E7EBF2"}, "extra": "bignose"},
    "pig":     {"name": "小猪",   "ear": "point",  "nat": {"face": "#F7B8C4", "ear": "#F2A0B2", "inner": "#F296AC", "belly": "#FDE7EC"}, "extra": "snout"},
    "lion":    {"name": "狮子",   "ear": "mane",   "nat": {"face": "#EBB35C", "ear": "#D98E32", "inner": "#FFF3E6", "belly": "#FFF3E6"}, "extra": "muzzle"},
    "hamster": {"name": "仓鼠",   "ear": "round",  "nat": {"face": "#F2D8A7", "ear": "#E4C088", "inner": "#F7B8C4", "belly": "#FFF8E1"}, "extra": "chubby"},
    "bee":     {"name": "蜜蜂",   "ear": "antenna","nat": {"face": "#F5C94B", "ear": "#3B4A63", "inner": "#EAF1FB", "belly": "#FFF8E1"}, "extra": "beestripe"},
}
AVATAR_IDS: Tuple[str, ...] = tuple(_AVATARS.keys())
AVATAR_NAMES = {k: v["name"] for k, v in _AVATARS.items()}
DEFAULT_AVATAR_ID = "cat"

# 兼容旧字段名：eye_color_id 自 V4.7.3 起承载配色方案 ID
EYE_COLOR_IDS: Tuple[str, ...] = PALETTE_IDS
EYE_COLOR_NAMES = PALETTE_NAMES
DEFAULT_EYE_COLOR_ID = "natural"

_INK = "#2B3442"


def is_valid_avatar(avatar_id: str) -> bool:
    return avatar_id in _AVATARS


def is_valid_eye_color(eye_color_id: str) -> bool:
    return eye_color_id in _PALETTES or eye_color_id == "natural"


def _hex(c: str):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _mix(a: str, b: str, t: float) -> str:
    ca, cb = _hex(a), _hex(b)
    return "#%02X%02X%02X" % tuple(round(ca[i] + (cb[i] - ca[i]) * t) for i in range(3))


def _palette(aid: str, pid: str) -> dict:
    if pid == "natural" or pid not in _PALETTES:
        return dict(_AVATARS[aid]["nat"])
    return dict(_PALETTES[pid])


def render(avatar_id: str, size: int, eye_color_id: str = DEFAULT_EYE_COLOR_ID,
           theme: str = "light") -> Image.Image:
    """渲染圆形单层头像（透明底），4x 超采样保证小尺寸清晰。"""
    if avatar_id not in _AVATARS:
        avatar_id = DEFAULT_AVATAR_ID
    spec = _AVATARS[avatar_id]
    pal = _palette(avatar_id, eye_color_id)
    S = max(16, int(size)) * 4
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def E(x, y, r, fill):
        d.ellipse([x * S - r * S, y * S - r * S, x * S + r * S, y * S + r * S], fill=fill)

    def R(x0, y0, x1, y1, r, fill):
        d.rounded_rectangle([x0 * S, y0 * S, x1 * S, y1 * S], radius=r * S, fill=fill)

    # 底托：配色_face 的浅色晕（深色主题压暗）
    bg = _mix(pal["face"], "#FFFFFF", 0.80) if theme != "dark" else _mix(pal["face"], "#2A2D34", 0.72)
    E(0.5, 0.5, 0.5, bg)

    face, ear, inner, belly = pal["face"], pal["ear"], pal["inner"], pal["belly"]
    kind = spec["ear"]
    extra = spec["extra"]

    # ---- 耳朵 / 头饰（头后层）----
    if kind == "point":
        d.polygon([(0.24 * S, 0.42 * S), (0.30 * S, 0.14 * S), (0.44 * S, 0.30 * S)], fill=ear)
        d.polygon([(0.76 * S, 0.42 * S), (0.70 * S, 0.14 * S), (0.56 * S, 0.30 * S)], fill=ear)
        d.polygon([(0.28 * S, 0.38 * S), (0.32 * S, 0.22 * S), (0.40 * S, 0.31 * S)], fill=inner)
        d.polygon([(0.72 * S, 0.38 * S), (0.68 * S, 0.22 * S), (0.60 * S, 0.31 * S)], fill=inner)
    elif kind == "flop":
        R(0.16, 0.26, 0.32, 0.60, 0.08, ear)
        R(0.68, 0.26, 0.84, 0.60, 0.08, ear)
    elif kind == "long":
        R(0.30, 0.06, 0.42, 0.40, 0.06, ear)
        R(0.58, 0.06, 0.70, 0.40, 0.06, ear)
        R(0.33, 0.10, 0.39, 0.34, 0.03, inner)
        R(0.61, 0.10, 0.67, 0.34, 0.03, inner)
    elif kind == "round":
        E(0.28, 0.26, 0.10, ear)
        E(0.72, 0.26, 0.10, ear)
        E(0.28, 0.26, 0.055, inner)
        E(0.72, 0.26, 0.055, inner)
    elif kind == "big":
        E(0.22, 0.34, 0.15, ear)
        E(0.78, 0.34, 0.15, ear)
        E(0.22, 0.34, 0.09, inner)
        E(0.78, 0.34, 0.09, inner)
    elif kind == "mane":
        E(0.5, 0.52, 0.40, ear)
        for i in range(10):
            a = math.radians(i * 36)
            E(0.5 + 0.36 * math.cos(a), 0.52 + 0.36 * math.sin(a), 0.075, ear)
    elif kind == "tuft":
        d.line([(0.46 * S, 0.20 * S), (0.42 * S, 0.08 * S)], fill=ear, width=int(0.03 * S))
        d.line([(0.52 * S, 0.19 * S), (0.54 * S, 0.07 * S)], fill=ear, width=int(0.03 * S))
    elif kind == "antenna":
        d.line([(0.40 * S, 0.24 * S), (0.32 * S, 0.10 * S)], fill=ear, width=int(0.025 * S))
        d.line([(0.60 * S, 0.24 * S), (0.68 * S, 0.10 * S)], fill=ear, width=int(0.025 * S))
        E(0.32, 0.10, 0.035, ear)
        E(0.68, 0.10, 0.035, ear)
    elif kind == "topeye":
        E(0.34, 0.24, 0.10, face)
        E(0.66, 0.24, 0.10, face)

    # ---- 头 ----
    E(0.5, 0.55, 0.30, face)

    # ---- 物种特征 ----
    if extra == "patch":
        E(0.38, 0.50, 0.085, _INK)
        E(0.62, 0.50, 0.085, _INK)
    elif extra == "stripe":
        for x in (0.36, 0.5, 0.64):
            R(x - 0.02, 0.27, x + 0.02, 0.36, 0.02, ear)
    elif extra == "beestripe":
        R(0.24, 0.62, 0.76, 0.70, 0.04, ear)
        R(0.30, 0.76, 0.70, 0.83, 0.035, ear)
    elif extra == "foxcheek":
        E(0.34, 0.64, 0.10, belly)
        E(0.66, 0.64, 0.10, belly)
    elif extra == "chubby":
        E(0.32, 0.62, 0.09, belly)
        E(0.68, 0.62, 0.09, belly)
    elif extra == "muzzle":
        E(0.5, 0.64, 0.11, belly)
    elif extra == "bignose":
        R(0.44, 0.52, 0.56, 0.70, 0.06, _INK)
    elif extra == "snout":
        E(0.5, 0.62, 0.09, inner)
        E(0.465, 0.62, 0.018, _mix(inner, _INK, 0.55))
        E(0.535, 0.62, 0.018, _mix(inner, _INK, 0.55))
    elif extra == "beak":
        d.polygon([(0.44 * S, 0.58 * S), (0.56 * S, 0.58 * S), (0.50 * S, 0.68 * S)], fill=inner)
    elif extra == "peng":
        E(0.38, 0.52, 0.105, belly)
        E(0.62, 0.52, 0.105, belly)
        E(0.5, 0.66, 0.10, belly)
        d.polygon([(0.44 * S, 0.58 * S), (0.56 * S, 0.58 * S), (0.50 * S, 0.68 * S)], fill=inner)
    elif extra == "wide":
        d.arc([0.34 * S, 0.56 * S, 0.66 * S, 0.72 * S], 10, 170, fill=_INK, width=int(0.022 * S))
    elif extra == "buck":
        R(0.465, 0.62, 0.50, 0.70, 0.015, "#FFFFFF")
        R(0.50, 0.62, 0.535, 0.70, 0.015, "#FFFFFF")

    # ---- 眼睛（topeye 物种画在头顶球上）----
    ey = 0.24 if kind == "topeye" else 0.50
    ex_l, ex_r = (0.34, 0.66) if kind == "topeye" else (0.38, 0.62)
    if extra == "patch":
        E(ex_l, ey, 0.028, "#FFFFFF")
        E(ex_r, ey, 0.028, "#FFFFFF")
    else:
        E(ex_l, ey, 0.036, _INK)
        E(ex_r, ey, 0.036, _INK)
        E(ex_l + 0.012, ey - 0.012, 0.012, "#FFFFFF")
        E(ex_r + 0.012, ey - 0.012, 0.012, "#FFFFFF")

    # ---- 腮红 / 嘴 ----
    if extra not in ("wide", "beak", "peng", "snout", "bignose"):
        E(0.30, 0.60, 0.045, _mix(inner, face, 0.35))
        E(0.70, 0.60, 0.045, _mix(inner, face, 0.35))
    if extra == "whisker":
        for sx in (-1, 1):
            d.line([(0.5 + sx * 0.16) * S, 0.58 * S, (0.5 + sx * 0.30) * S, 0.56 * S],
                   fill=_mix(face, _INK, 0.45), width=int(0.012 * S))
            d.line([(0.5 + sx * 0.16) * S, 0.63 * S, (0.5 + sx * 0.30) * S, 0.64 * S],
                   fill=_mix(face, _INK, 0.45), width=int(0.012 * S))
    if extra not in ("wide", "beak", "peng", "snout", "bignose", "buck"):
        d.arc([0.455 * S, 0.58 * S, 0.545 * S, 0.66 * S], 20, 160, fill=_INK, width=int(0.018 * S))
    if extra == "tongue":
        R(0.475, 0.64, 0.525, 0.72, 0.025, "#F296AC")

    return img.resize((max(16, int(size)), max(16, int(size))), Image.LANCZOS)