# -*- coding: utf-8 -*-
"""JDrop V4.9.3 —— 内置头像库（重设计）。

仅保留 12 个形象：猫、狗、猪、牛、羊、熊猫、狮子、蜜蜂、青蛙、老鹰、兔子、鲨鱼。
每个形象支持 3 种换肤（协议字段 eye_color_id 自 V4.7.3 起即承载换肤 ID，不变）。
V4.7.x 的 15 形象 / 6 配色中已移除的 ID 在此做兼容映射，旧版对端资料仍可正常显示。
扁平萌系矢量风格，PIL 超采样渲染。对外 API：render / AVATAR_IDS / EYE_COLOR_IDS /
is_valid_* / DEFAULT_* / normalize_*。

署名：小囧同学
"""
from __future__ import annotations

import math
import sys
from pathlib import Path
from typing import Tuple

from PIL import Image, ImageDraw

# ---------------------------------------------------------------------------
# 换肤（3 套）
# ---------------------------------------------------------------------------
PALETTE_IDS: Tuple[str, ...] = ("natural", "sakura", "mint")
PALETTE_NAMES = {
    "natural": "自然本色",
    "sakura": "樱花粉",
    "mint": "薄荷蓝",
}
# 通用换肤：不依赖物种，统一覆盖 face/ear/inner/belly（物种专属色如鬃毛/喙/斑纹保留）
_SKINS = {
    "sakura": {"face": "#F7C4D0", "ear": "#EEA3B5", "inner": "#FBE3E9", "belly": "#FFF1F4"},
    "mint":   {"face": "#A9D9D3", "ear": "#7FC0B8", "inner": "#E3F4F1", "belly": "#F1FAF8"},
}

# ---------------------------------------------------------------------------
# 12 个形象（中文名 + 自然本色 + 形态参数）
# ---------------------------------------------------------------------------
_INK = "#2B3442"
_AVATARS = {
    "cat":    {"name": "猫",   "ear": "point",   "nat": {"face": "#F4C58C", "ear": "#E8B271", "inner": "#F7A9B8", "belly": "#FFF3E6"}, "extra": "whisker"},
    "dog":    {"name": "狗",   "ear": "flop",    "nat": {"face": "#E8A96B", "ear": "#C98A4E", "inner": "#F7B8C4", "belly": "#FFF3E6"}, "extra": "tongue"},
    "pig":    {"name": "猪",   "ear": "point",   "nat": {"face": "#F7B8C4", "ear": "#F2A0B2", "inner": "#F296AC", "belly": "#FDE7EC"}, "extra": "snout"},
    "cow":    {"name": "牛",   "ear": "cowear",  "nat": {"face": "#F4F6FA", "ear": "#D9DEE8", "inner": "#F7B8C4", "belly": "#F4C58C"}, "extra": "cowpatch"},
    "sheep":  {"name": "羊",   "ear": "wool",    "nat": {"face": "#E9ECF2", "ear": "#CDD3DE", "inner": "#F7B8C4", "belly": "#D9B98C"}, "extra": "sheepface"},
    "panda":  {"name": "熊猫", "ear": "round",   "nat": {"face": "#F4F6FA", "ear": "#2B3442", "inner": "#F7B8C4", "belly": "#FFFFFF"}, "extra": "patch"},
    "lion":   {"name": "狮子", "ear": "mane",    "nat": {"face": "#EBB35C", "ear": "#D98E32", "inner": "#FFF3E6", "belly": "#FFF3E6"}, "extra": "muzzle"},
    "bee":    {"name": "蜜蜂", "ear": "antenna", "nat": {"face": "#F5C94B", "ear": "#3B4A63", "inner": "#EAF1FB", "belly": "#FFF8E1"}, "extra": "beestripe"},
    "frog":   {"name": "青蛙", "ear": "topeye",  "nat": {"face": "#6FCF7A", "ear": "#5BB968", "inner": "#E8F7EA", "belly": "#E8F7EA"}, "extra": "wide"},
    "eagle":  {"name": "老鹰", "ear": "eagleear", "nat": {"face": "#6B4B35", "ear": "#4F3826", "inner": "#F5C94B", "belly": "#F4F6FA"}, "extra": "eagle"},
    "rabbit": {"name": "兔子", "ear": "long",    "nat": {"face": "#F4F6FA", "ear": "#E4E8F0", "inner": "#F7B8C4", "belly": "#FFFFFF"}, "extra": "buck"},
    "shark":  {"name": "鲨鱼", "ear": "fin",     "nat": {"face": "#7C93B5", "ear": "#5F7798", "inner": "#E6EEF7", "belly": "#F4F6FA"}, "extra": "shark"},
    # V4.9.9.1：官方资产新增/恢复的形象（resources/avatars_v2 提供 PNG/SVG）
    "bear":    {"name": "熊",   "ear": "round",   "nat": {"face": "#A9714B", "ear": "#8E5B3A", "inner": "#E8C9A0", "belly": "#E8C9A0"}, "extra": ""},
    "tiger":   {"name": "老虎", "ear": "point",   "nat": {"face": "#F0A94F", "ear": "#D98E32", "inner": "#FFF3E6", "belly": "#FFF3E6"}, "extra": ""},
    "fox":     {"name": "狐狸", "ear": "point",   "nat": {"face": "#F09A5A", "ear": "#D97E42", "inner": "#FFF3E6", "belly": "#FFF3E6"}, "extra": ""},
    "penguin": {"name": "企鹅", "ear": "round",   "nat": {"face": "#3B4A63", "ear": "#2B3442", "inner": "#F4F6FA", "belly": "#FFFFFF"}, "extra": ""},
    "chick":   {"name": "小鸡", "ear": "antenna", "nat": {"face": "#FFE066", "ear": "#F5C94B", "inner": "#FFF8E1", "belly": "#FFF8E1"}, "extra": ""},
    "koala":   {"name": "考拉", "ear": "round",   "nat": {"face": "#B9C4D6", "ear": "#9AA8BF", "inner": "#F4F6FA", "belly": "#FFFFFF"}, "extra": ""},
    "hamster": {"name": "仓鼠", "ear": "round",   "nat": {"face": "#F7D9A8", "ear": "#E8B271", "inner": "#FFF3E6", "belly": "#FFF3E6"}, "extra": ""},
    "alien":   {"name": "外星人", "ear": "antenna", "nat": {"face": "#9BE8C8", "ear": "#7BD4B0", "inner": "#EAFBF3", "belly": "#EAFBF3"}, "extra": ""},
    "bot":     {"name": "机器人", "ear": "antenna", "nat": {"face": "#C9D4E4", "ear": "#8F9FB8", "inner": "#EAF1FB", "belly": "#EAF1FB"}, "extra": ""},
    "egg":     {"name": "彩蛋", "ear": "round",   "nat": {"face": "#FDF6E3", "ear": "#F2E3B8", "inner": "#FFFDF5", "belly": "#FFFDF5"}, "extra": ""},
    "monkey":  {"name": "猴子", "ear": "round",   "nat": {"face": "#C98A6B", "ear": "#A9714B", "inner": "#E8C9A0", "belly": "#E8C9A0"}, "extra": ""},
    "owl":     {"name": "猫头鹰", "ear": "point",  "nat": {"face": "#A9906B", "ear": "#8E7350", "inner": "#F5E7D8", "belly": "#F5E7D8"}, "extra": ""},
}
AVATAR_IDS: Tuple[str, ...] = tuple(_AVATARS.keys())
AVATAR_NAMES = {k: v["name"] for k, v in _AVATARS.items()}
DEFAULT_AVATAR_ID = "cat"

# V4.9.9.1：官方提供 PNG/SVG 资产的形象（渲染优先用官方资产，Qt 原生加载）
ASSET_IDS: Tuple[str, ...] = ("alien", "bear", "bee", "bot", "cat", "chick", "dog",
                              "egg", "fox", "frog", "hamster", "koala", "lion",
                              "monkey", "owl", "panda", "penguin", "pig",
                              "rabbit", "tiger")
# 形象背景色（12 选 1，叠加在透明底官方资产下方）
BG_COLOR_IDS: Tuple[str, ...] = ("sky", "mint", "sakura", "lemon", "peach",
                                 "lavender", "sand", "gray", "teal", "ocean",
                                 "rose", "navy")
BG_COLOR_NAMES = {
    "sky": "天空蓝", "mint": "薄荷绿", "sakura": "樱花粉", "lemon": "柠檬黄",
    "peach": "蜜桃橙", "lavender": "薰衣草", "sand": "沙杏", "gray": "岩灰",
    "teal": "湖绿", "ocean": "海蓝", "rose": "玫红", "navy": "深蓝",
}
BG_COLORS = {
    "sky": "#DCEAFB", "mint": "#DFF3EC", "sakura": "#FBE1EA", "lemon": "#FFF3C9",
    "peach": "#FFE4D6", "lavender": "#E8E4F9", "sand": "#F5E7D8", "gray": "#ECEFF3",
    "teal": "#D8EEF2", "ocean": "#C9DAFA", "rose": "#F9DCE4", "navy": "#2B4A8A",
}
DEFAULT_BG_ID = "sky"


def normalize_bg(bg_id):
    """背景色 ID 归一化（未知回退 sky）。"""
    return bg_id if bg_id in BG_COLORS else DEFAULT_BG_ID


def bg_color(bg_id: str) -> str:
    return BG_COLORS[normalize_bg(bg_id)]


_ASSET_BASE_CACHE: list = []


def _asset_base_dirs() -> list:
    """V4.10.1：官方头像资产的候选根目录，覆盖三种运行布局：
    - Windows onefile：__file__ 在 _MEIPASS 根 → _MEIPASS/resources
    - macOS bundle：模块在 Resources/src，资源在 Resources/resources
    - 源码运行：src 与 resources 同级
    旧实现只试 __file__.parent/resources，导致 mac 找不到头像回退旧绘制。"""
    if _ASSET_BASE_CACHE:
        return _ASSET_BASE_CACHE
    here = Path(__file__).resolve().parent
    cands = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(Path(meipass) / "resources")
    cands.append(here / "resources")          # Windows onefile / 源码(src 同级)
    cands.append(here.parent / "resources")   # mac bundle(src 在 Resources/src)
    cands.append(here.parent.parent / "resources")
    _ASSET_BASE_CACHE.extend(cands)
    return cands


def asset_png_path(avatar_id: str):
    """官方资产 PNG 路径（无资产返回 None）。V4.10.1 多根查找修 mac。"""
    for base in _asset_base_dirs():
        p = base / "avatars_v2" / "png" / f"{avatar_id}.png"
        if p.is_file():
            return p
    return None

# 旧版（V4.7.x 15 形象已移除）ID → 现行 ID 映射；未知 ID 归 cat。
# V4.9.9.1：fox/bear/tiger/penguin/chick/koala/hamster 已恢复官方资产，移出映射。
_LEGACY_AVATAR_MAP = {
}
# 旧版 6 配色中已移除的 ID → 保留换肤
_LEGACY_SKIN_MAP = {"cream": "natural", "taro": "sakura", "lemon": "natural"}

# 兼容旧字段名：eye_color_id 自 V4.7.3 起承载换肤 ID
EYE_COLOR_IDS: Tuple[str, ...] = PALETTE_IDS
EYE_COLOR_NAMES = PALETTE_NAMES
DEFAULT_EYE_COLOR_ID = "natural"


def normalize_avatar(avatar_id):
    """任意输入 → 合法形象 ID（旧 ID 映射，未知回落 cat）。"""
    aid = (avatar_id or "").strip().lower()
    if aid in _AVATARS:
        return aid
    return _LEGACY_AVATAR_MAP.get(aid, DEFAULT_AVATAR_ID)


def normalize_eye_color(eye_color_id):
    pid = (eye_color_id or "").strip().lower()
    if pid in PALETTE_IDS:
        return pid
    return _LEGACY_SKIN_MAP.get(pid, DEFAULT_EYE_COLOR_ID)


def is_valid_avatar(avatar_id: str) -> bool:
    return (avatar_id or "").strip().lower() in _AVATARS


def is_valid_eye_color(eye_color_id: str) -> bool:
    return (eye_color_id or "").strip().lower() in PALETTE_IDS


def _hex(c: str):
    c = c.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _mix(a: str, b: str, t: float) -> str:
    ca, cb = _hex(a), _hex(b)
    return "#%02X%02X%02X" % tuple(round(ca[i] + (cb[i] - ca[i]) * t) for i in range(3))


# 换肤时保留物种辨识色的键（这些键始终取自然本色，不受换肤影响）
_SPECIES_LOCKED = {
    "eagle": ("inner",),   # 喙：金黄
    "bee": ("ear",),       # 条纹/触角：深色
    "panda": ("ear",),     # 黑耳
    "cow": ("belly",),     # 角：乳角色
    "sheep": ("belly",),   # 脸：浅驼
    "lion": ("ear",),      # 鬃毛：橙棕
    "shark": ("belly",),   # 口腔白
}


def _palette(aid: str, pid: str) -> dict:
    nat = dict(_AVATARS[aid]["nat"])
    if pid == "natural" or pid not in _SKINS:
        return nat
    pal = dict(_SKINS[pid])
    for k in _SPECIES_LOCKED.get(aid, ()):
        pal[k] = nat[k]
    return pal


def render(avatar_id: str, size: int, eye_color_id: str = DEFAULT_EYE_COLOR_ID,
           theme: str = "light") -> Image.Image:
    """渲染圆形单层头像（透明底），4x 超采样保证小尺寸清晰。"""
    avatar_id = normalize_avatar(avatar_id)
    eye_color_id = normalize_eye_color(eye_color_id)
    spec = _AVATARS[avatar_id]
    pal = _palette(avatar_id, eye_color_id)
    S = max(16, int(size)) * 4
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)

    def E(x, y, r, fill):
        d.ellipse([x * S - r * S, y * S - r * S, x * S + r * S, y * S + r * S], fill=fill)

    def R(x0, y0, x1, y1, r, fill):
        d.rounded_rectangle([x0 * S, y0 * S, x1 * S, y1 * S], radius=r * S, fill=fill)

    def P(pts, fill):
        d.polygon([(x * S, y * S) for x, y in pts], fill=fill)

    def A(x0, y0, x1, y1, a0, a1, fill, w):
        d.arc([x0 * S, y0 * S, x1 * S, y1 * S], a0, a1, fill=fill, width=max(1, int(w * S)))

    # 底托：face 的浅色晕（深色主题压暗）
    bg = _mix(pal["face"], "#FFFFFF", 0.80) if theme != "dark" else _mix(pal["face"], "#2A2D34", 0.72)
    E(0.5, 0.5, 0.5, bg)

    face, ear, inner, belly = pal["face"], pal["ear"], pal["inner"], pal["belly"]
    kind, extra = spec["ear"], spec["extra"]

    # ---- 耳朵 / 头饰（头后层）----
    if kind == "point":
        P([(0.24, 0.42), (0.30, 0.14), (0.44, 0.30)], ear)
        P([(0.76, 0.42), (0.70, 0.14), (0.56, 0.30)], ear)
        P([(0.28, 0.38), (0.32, 0.22), (0.40, 0.31)], inner)
        P([(0.72, 0.38), (0.68, 0.22), (0.60, 0.31)], inner)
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
    elif kind == "cowear":  # 牛：横向小尖耳 + 小角
        P([(0.22, 0.40), (0.08, 0.32), (0.26, 0.28)], ear)
        P([(0.78, 0.40), (0.92, 0.32), (0.74, 0.28)], ear)
        P([(0.30, 0.26), (0.28, 0.12), (0.40, 0.22)], belly)   # 角用 belly 色（自然本色下为乳角色）
        P([(0.70, 0.26), (0.72, 0.12), (0.60, 0.22)], belly)
    elif kind == "wool":  # 羊：羊毛云朵
        for (wx, wy, wr) in ((0.30, 0.30, 0.13), (0.50, 0.24, 0.14), (0.70, 0.30, 0.13),
                             (0.22, 0.48, 0.12), (0.78, 0.48, 0.12), (0.50, 0.40, 0.20)):
            E(wx, wy, wr, ear)
        E(0.26, 0.44, 0.07, inner)   # 垂耳
        E(0.74, 0.44, 0.07, inner)
    elif kind == "mane":
        E(0.5, 0.52, 0.40, ear)
        for i in range(10):
            a = math.radians(i * 36)
            E(0.5 + 0.36 * math.cos(a), 0.52 + 0.36 * math.sin(a), 0.075, ear)
    elif kind == "antenna":
        d.line([(0.40 * S, 0.24 * S), (0.32 * S, 0.10 * S)], fill=ear, width=int(0.025 * S))
        d.line([(0.60 * S, 0.24 * S), (0.68 * S, 0.10 * S)], fill=ear, width=int(0.025 * S))
        E(0.32, 0.10, 0.035, ear)
        E(0.68, 0.10, 0.035, ear)
    elif kind == "topeye":
        E(0.34, 0.24, 0.10, face)
        E(0.66, 0.24, 0.10, face)
    elif kind == "eagleear":  # 老鹰：头顶白羽 + 两侧小耳羽
        E(0.28, 0.30, 0.09, belly)
        E(0.72, 0.30, 0.09, belly)
        P([(0.46, 0.22), (0.50, 0.06), (0.56, 0.22)], belly)
    elif kind == "fin":  # 鲨鱼：背鳍
        P([(0.40, 0.30), (0.50, 0.02), (0.62, 0.30)], ear)

    # ---- 头 ----
    E(0.5, 0.55, 0.30, face)
    if kind == "wool":  # 羊：脸部再用浅色圆压出
        E(0.5, 0.58, 0.22, belly)
    if kind == "eagleear":  # 老鹰：白头
        E(0.5, 0.50, 0.22, belly)
        face = belly

    # ---- 物种特征 ----
    if extra == "patch":
        E(0.38, 0.50, 0.085, _INK)
        E(0.62, 0.50, 0.085, _INK)
    elif extra == "beestripe":
        R(0.24, 0.62, 0.76, 0.70, 0.04, ear)
        R(0.30, 0.76, 0.70, 0.83, 0.035, ear)
    elif extra == "muzzle":
        E(0.5, 0.64, 0.11, belly)
    elif extra == "snout":
        E(0.5, 0.62, 0.09, inner)
        E(0.465, 0.62, 0.018, _mix(inner, _INK, 0.55))
        E(0.535, 0.62, 0.018, _mix(inner, _INK, 0.55))
    elif extra == "wide":
        A(0.34, 0.56, 0.66, 0.72, 10, 170, _INK, 0.022)
    elif extra == "buck":
        R(0.465, 0.62, 0.50, 0.70, 0.015, "#FFFFFF")
        R(0.50, 0.62, 0.535, 0.70, 0.015, "#FFFFFF")
    elif extra == "cowpatch":  # 牛：不规则黑斑 + 大鼻镜
        E(0.30, 0.42, 0.095, _INK)
        E(0.72, 0.46, 0.07, _INK)
        E(0.5, 0.66, 0.13, inner)
        E(0.44, 0.66, 0.02, _mix(inner, _INK, 0.5))
        E(0.56, 0.66, 0.02, _mix(inner, _INK, 0.5))
    elif extra == "sheepface":  # 羊：小鼻
        E(0.5, 0.64, 0.035, _mix(inner, _INK, 0.35))
    elif extra == "eagle":  # 老鹰：钩喙 + 眉线
        P([(0.40, 0.56), (0.60, 0.56), (0.54, 0.66), (0.52, 0.74), (0.46, 0.66)], inner)
        R(0.28, 0.40, 0.46, 0.44, 0.02, ear)
        R(0.54, 0.40, 0.72, 0.44, 0.02, ear)
    elif extra == "shark":  # 鲨鱼：鳃裂 + 尖牙笑
        for gx in (0.22, 0.26, 0.30):
            d.line([(gx * S, 0.58 * S), ((gx - 0.02) * S, 0.68 * S)], fill=ear, width=int(0.018 * S))
        for gx in (0.78, 0.74, 0.70):
            d.line([(gx * S, 0.58 * S), ((gx + 0.02) * S, 0.68 * S)], fill=ear, width=int(0.018 * S))
        E(0.5, 0.66, 0.10, belly)
        P([(0.44, 0.66), (0.47, 0.72), (0.50, 0.66)], "#FFFFFF")
        P([(0.50, 0.66), (0.53, 0.72), (0.56, 0.66)], "#FFFFFF")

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
    if extra not in ("wide", "eagle", "shark", "snout", "cowpatch"):
        E(0.30, 0.60, 0.045, _mix(inner, face, 0.35))
        E(0.70, 0.60, 0.045, _mix(inner, face, 0.35))
    if extra == "whisker":
        for sx in (-1, 1):
            d.line([(0.5 + sx * 0.16) * S, 0.58 * S, (0.5 + sx * 0.30) * S, 0.56 * S],
                   fill=_mix(face, _INK, 0.45), width=int(0.012 * S))
            d.line([(0.5 + sx * 0.16) * S, 0.63 * S, (0.5 + sx * 0.30) * S, 0.64 * S],
                   fill=_mix(face, _INK, 0.45), width=int(0.012 * S))
    if extra not in ("wide", "eagle", "shark", "snout", "buck", "cowpatch"):
        A(0.455, 0.58, 0.545, 0.66, 20, 160, _INK, 0.018)
    if extra == "tongue":
        R(0.475, 0.64, 0.525, 0.72, 0.025, "#F296AC")

    return img.resize((max(16, int(size)), max(16, int(size))), Image.LANCZOS)
