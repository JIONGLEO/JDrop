# -*- coding: utf-8 -*-
"""
glass_widgets.py — JDrop（原局域网传输助手）V4.7.2 全局玻璃组件库

依据开发规范第 2 章、第 13.2 节与 docs/模块接口契约.md 实现：
- FlatButton（主 / 次 / 危险 / 图标）、GlassToggle、GlassSegment（三态权限分段 + 玻璃滑块）、
  GlassInput、GlassMenu、FlatDialog、GlassProgress、FlatCard、NavItem。
- 六态：正常 / 悬停 / 按下 / 焦点 / 禁用 / 加载；按压反馈用 ``after()`` 100–160ms 实现，
  禁止阻塞 ``sleep``；Tab/Shift+Tab、Enter、Space、Esc 按控件语义工作。
- 三档材质：标准玻璃 ``standard`` / 轻量玻璃 ``light`` / 纯色高对比 ``solid``；
  远程桌面、系统高对比、低性能环境自动降级；支持减少动态效果。
- 不做整窗透明、不逐帧全屏截图；内容区保持高可读面板。后台线程不得直接操作控件，
  本库所有控件均为 Tk 主线程对象。

版本：V4.2.1
署名：小囧同学
"""

from __future__ import annotations

import os
import sys
import tkinter as tk
from typing import Callable, Optional, Sequence

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageTk
    _PIL_OK = True
except Exception:  # pragma: no cover - 降级：无 PIL 时退回纯色矩形
    Image = ImageDraw = ImageFilter = ImageTk = None
    _PIL_OK = False

# ---------------------------------------------------------------------------
# V4.7：抗锯齿圆角位图（4× 超采样 → LANCZOS 缩回，边缘灰度由 Tk alpha 混合）
# ---------------------------------------------------------------------------

_AA_SS = 4
_aa_photo_cache: dict = {}


def aa_round_photo(w, h, r, fill, edge=None, edge_width=1):
    """返回 (w, h) 的 PhotoImage：抗锯齿圆角实色块。
    fill / edge 为 #RRGGBB；edge=None 表示无描边。超采样 4×，缩回后边缘像素
    带灰度过渡，消除 Canvas polygon 的硬边「狗牙」。"""
    if not _PIL_OK:
        return None
    w, h = max(2, int(w)), max(2, int(h))
    key = (w, h, r, fill, edge, edge_width)
    cached = _aa_photo_cache.get(key)
    if cached is not None:
        return cached
    W, H = w * _AA_SS, h * _AA_SS
    R = r * _AA_SS
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, W - 1, H - 1), radius=R, fill=(*_rgb(fill), 255))
    if edge and edge_width:
        d.rounded_rectangle((edge_width * _AA_SS // 2, edge_width * _AA_SS // 2,
                             W - 1 - edge_width * _AA_SS // 2, H - 1 - edge_width * _AA_SS // 2),
                            radius=max(0, R - edge_width * _AA_SS // 2),
                            outline=(*_rgb(edge), 255), width=edge_width * _AA_SS)
    img = img.resize((w, h), Image.LANCZOS)
    photo = ImageTk.PhotoImage(img)
    if len(_aa_photo_cache) > 600:
        _aa_photo_cache.clear()
    _aa_photo_cache[key] = photo
    return photo


def aa_oval_photo(w, h, fill, edge=None, edge_width=1):
    """抗锯齿椭圆实色块（用于圆形按钮 / 圆点 / 开关轨道）。"""
    if not _PIL_OK:
        return None
    w, h = max(2, int(w)), max(2, int(h))
    key = ("oval", w, h, fill, edge, edge_width)
    cached = _aa_photo_cache.get(key)
    if cached is not None:
        return cached
    W, H = w * _AA_SS, h * _AA_SS
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((0, 0, W - 1, H - 1), fill=(*_rgb(fill), 255))
    if edge and edge_width:
        d.ellipse((edge_width * _AA_SS // 2, edge_width * _AA_SS // 2,
                   W - 1 - edge_width * _AA_SS // 2, H - 1 - edge_width * _AA_SS // 2),
                  outline=(*_rgb(edge), 255), width=edge_width * _AA_SS)
    img = img.resize((w, h), Image.LANCZOS)
    photo = ImageTk.PhotoImage(img)
    if len(_aa_photo_cache) > 600:
        _aa_photo_cache.clear()
    _aa_photo_cache[key] = photo
    return photo


# ---------------------------------------------------------------------------
# 设计令牌（规范 2.1；浅色默认，深色由 set_palette 覆盖）
# ---------------------------------------------------------------------------

LIGHT_PALETTE = dict(
    BG="#E8EEF6", BG_TOP="#E9EFF8", BG_BOTTOM="#F7F9FC",
    CARD="#FFFFFF", CARD_TOP="#FFFFFF", CARD_BOTTOM="#E7EEF7",
    PRIMARY="#356DF3", PRIMARY_DARK="#2B5BD0",
    TEXT="#172033", MUTED="#64748B", BORDER="#D3DCE9", SUCCESS="#15803D",
    WARNING="#B45309", DANGER="#DC2626", SOFT_BG="#EAF0FE", INPUT_BG="#F8FAFC",
    TOGGLE_OFF="#CBD5E1", HOVER_OVERLAY="", FOCUS_RING="#356DF3")

DARK_PALETTE = dict(
    BG="#10141C", BG_TOP="#10141C", BG_BOTTOM="#151B24",
    CARD="#1A2029", CARD_TOP="#1F2630", CARD_BOTTOM="#161D26",
    PRIMARY="#356DF3", PRIMARY_DARK="#5B86F7",
    TEXT="#E6ECF5", MUTED="#8FA1B8", BORDER="#2A3240", SUCCESS="#34D399",
    WARNING="#F59E0B", DANGER="#F87171", SOFT_BG="#1E2A3F", INPUT_BG="#151B24",
    TOGGLE_OFF="#3A4556", HOVER_OVERLAY="", FOCUS_RING="#729BFF")

# 材质阴影参数：扩散 / 模糊在卡片边界内绘制，避免被 Canvas 裁切；
# 低不透明度 + 轻模糊，方向统一向下，克制不厚重（Liquid Glass）。
SHADOW_RGBA = (30, 50, 90, 48)   # ≈ rgba(30,50,90,0.19)
SHADOW_BLUR = 6
SHADOW_INSET = 4

# 按压反馈与过渡时长（毫秒）；减少动态效果时降为 0
PRESS_FEEDBACK_MS = 120
TRANSITION_MS = 140

# 材质档位
TIER_STANDARD = "standard"
TIER_LIGHT = "light"
TIER_SOLID = "solid"
TIERS = (TIER_STANDARD, TIER_LIGHT, TIER_SOLID)

_palette: dict = dict(LIGHT_PALETTE)
_tier: str = TIER_STANDARD
_reduced_motion: bool = False


# ---------------------------------------------------------------------------
# 环境探测与全局配置
# ---------------------------------------------------------------------------

def detect_tier() -> str:
    """根据运行环境选择材质档位；远程桌面 / 高对比 / 低性能降级到纯色或轻量档。"""
    try:
        if os.environ.get("LANDROP_FORCE_TIER") in TIERS:
            return os.environ["LANDROP_FORCE_TIER"]
        # 远程桌面会话
        if os.environ.get("SESSIONNAME", "").startswith("RDP"):
            return TIER_LIGHT
        # 系统高对比（Windows 注册表）
        try:
            import winreg
            k = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                               r"Software\Microsoft\Windows\DWM")
            val, _ = winreg.QueryValueEx(k, "ColorizationColor")
            winreg.CloseKey(k)
            if val == 0xFFFFFFFF:
                return TIER_SOLID
        except Exception:
            pass
    except Exception:
        pass
    return TIER_STANDARD


def configure(palette: Optional[dict] = None, tier: Optional[str] = None,
              reduced_motion: Optional[bool] = None) -> None:
    """更新全局令牌；App 在换肤 / 启动时调用。"""
    global _palette, _tier, _reduced_motion
    if palette:
        new_palette = dict(palette)
        # V4.7.1（V47-10）：换肤时旧配色的抗锯齿位图不再有用，直接清空，
        # 避免旧色图滞留内存直到 600 条上限被动全清。
        if new_palette != _palette:
            _aa_photo_cache.clear()
        _palette = new_palette
    if tier in TIERS:
        _tier = tier
    if reduced_motion is not None:
        _reduced_motion = bool(reduced_motion)


def set_palette(palette: dict) -> None:
    configure(palette=palette)


def set_reduced_motion(flag: bool) -> None:
    global _reduced_motion
    _reduced_motion = bool(flag)


def palette() -> dict:
    return dict(_palette)


def reduced_motion() -> bool:
    return _reduced_motion


# ---------------------------------------------------------------------------
# 绘制辅助
# ---------------------------------------------------------------------------

def round_points(x1: float, y1: float, x2: float, y2: float,
                 r: float) -> list[float]:
    """圆角多边形顶点列表（Canvas polygon smooth 用）。"""
    r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    return [x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r, x2, y2 - r,
            x2, y2, x2 - r, y2, x1 + r, y2, x1, y2, x1, y2 - r,
            x1, y1 + r, x1, y1]


def round_rect_points(x1: float, y1: float, x2: float, y2: float,
                      r: float, steps: int = 6) -> list[float]:
    """V4.6.11（项 2）：密采样圆角矩形顶点（Canvas polygon smooth=False 用）。

    直边为单一长线段、圆角为折线弧，避免 smooth=True 的样条把直边拉弯
    （macOS Tk 下表现为「方框边不是直线」）。
    """
    import math
    r = max(0.0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    pts = [x1 + r, y1, x2 - r, y1]
    for cx, cy, a0, a1 in ((x2 - r, y1 + r, -90, 0), (x2 - r, y2 - r, 0, 90),
                           (x1 + r, y2 - r, 90, 180), (x1 + r, y1 + r, 180, 270)):
        for i in range(steps + 1):
            a = math.radians(a0 + (a1 - a0) * i / steps)
            pts.extend((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


# ---------------------------------------------------------------------------
# PIL 玻璃材质：圆角 / 垂直渐变 / 顶部高光 / 柔和投影（不依赖真模糊、不整窗透明）
# ---------------------------------------------------------------------------

def _rgb(hex_color: str) -> tuple[int, int, int]:
    h = (hex_color or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _blend(a: tuple[int, int, int], b: tuple[int, int, int], t: float):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _shade(hex_color: str, factor: float) -> str:
    """按因子压暗（<1）或提亮（>1）一个十六进制颜色。"""
    r, g, b = _rgb(hex_color)
    r = max(0, min(255, int(r * factor)))
    g = max(0, min(255, int(g * factor)))
    b = max(0, min(255, int(b * factor)))
    return f"#{r:02X}{g:02X}{b:02X}"


_panel_image_cache: dict = {}


def _rounded_mask(w: int, h: int, r: int):
    m = Image.new("L", (w, h), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, w - 1, h - 1], radius=r, fill=255)
    return m


def _vertical_grad(w: int, h: int, top: str, bottom: str) -> Image.Image:
    """V4.6.8 起仅返回纯色填充（保留接口兼容，不再绘制渐变/高光）。"""
    grad = Image.new("RGBA", (w, h), (*_rgb(top), 255))
    return grad


def glass_panel_image(w: int, h: int, radius: int, top: str, bottom: str,
                      edge: str, highlight: bool = True, shadow: int = 5,
                      edge_alpha: int = 180) -> Image.Image:
    """返回与控件同尺寸的 RGBA 图：圆角 + 三段式渐变 + 顶部细高光 + 内嵌柔和投影。

    阴影在边界内绘制（内缩 + 高斯模糊），不依赖外部留白，避免被 Canvas 裁切。
    """
    w, h = max(2, int(w)), max(2, int(h))
    radius = max(0, min(radius, w // 2, h // 2))
    image = Image.new("RGB", (w, h), _palette["BG"])
    ImageDraw.Draw(image).rounded_rectangle(
        (0, 0, w - 1, h - 1), radius=min(radius, 8),
        fill=top, outline=edge)
    return image


def panel_photo(w: int, h: int, radius: int, top: str, bottom: str, edge: str,
                highlight: bool = True, shadow: int = 5,
                edge_alpha: int = 200) -> Optional[object]:
    """返回可放入 Canvas/Label 的 PhotoImage（与控件同尺寸）。"""
    if not _PIL_OK:
        return None
    img = glass_panel_image(w, h, radius, top, bottom, edge, highlight,
                            shadow, edge_alpha)
    return ImageTk.PhotoImage(img)


def gradient_photo(w: int, h: int, top: str, bottom: str) -> Optional[object]:
    """整幅垂直渐变 PhotoImage（窗口底色 / 磨砂条 / 胶囊用）。"""
    if not _PIL_OK:
        return None
    return ImageTk.PhotoImage(_vertical_grad(w, h, top, bottom))


def _kind_scheme(kind: str, state: str) -> dict:
    """统一实色按钮及交互状态。"""
    palette = _palette
    color, text = {
        "primary": (palette["PRIMARY"], "#FFFFFF"),
        # V4.7.2：tab_active 并入 secondary 视觉（浅主色底 + 主色字），
        # 不再单独一套「白底主色字」，按钮语言收敛为 primary/secondary/ghost 三级。
        "tab_active": (palette["SOFT_BG"], palette["PRIMARY"]),
        "danger": ("#B4232A", "#FFFFFF"),
        "soft": (palette["SOFT_BG"], palette["TEXT"]),
        "secondary": (palette["SOFT_BG"], palette["PRIMARY"]),
        "rail": (palette["BG"], palette["MUTED"]),
    }.get(kind, (palette["CARD_TOP"], palette["TEXT"]))
    if state in ("disabled", "loading"):
        color, text = palette["BG"], palette["MUTED"]
    elif state == "hover" and kind == "primary":
        color = palette.get("PRIMARY_HOVER", palette["PRIMARY"])
    elif state == "hover":
        color = palette["SOFT_BG"] if kind in ("ghost", "icon") else _shade(color, 0.96)
    elif state == "pressed" and kind == "primary":
        color = palette["PRIMARY_DARK"]
    elif state == "pressed":
        color = _shade(color, 0.88)
    edge = palette["BORDER"] if kind == "outline" else color
    return dict(top=color, bottom=color, edge=edge, fg=text, shadow=0)


# ---------------------------------------------------------------------------
# FlatButton —— 主 / 次 / 危险 / 图标
# ---------------------------------------------------------------------------

class FlatButton(tk.Canvas):
    """
    实色高对比圆角按钮，六态齐全；按压反馈 100–160ms（``after`` 实现，无 sleep）。

    :param parent: 父容器
    :param text: 文案
    :param command: 点击回调（无参）
    :param kind: primary / secondary(soft) / danger / ghost / icon
    :param icon: 预留（字符占位，App 可另挂 PhotoImage）
    :param disabled: 初始禁用
    :param loading: 加载态（文案与禁用外观，不可点击）
    :param height: 逻辑高度，重要按钮 40–44
    :param width: 可选固定宽度
    :param anchor: 文本对齐
    """

    def __init__(self, parent, text: str = "", command: Optional[Callable] = None,
                 kind: str = "primary", icon: Optional[str] = None,
                 disabled: bool = False, loading: bool = False,
                 height: int = 36, width: Optional[int] = None,
                 anchor: str = "center", **kw):
        super().__init__(parent, height=height, bg=_palette["BG"],
                         highlightthickness=0, takefocus=True, **kw)
        self.kind = kind
        self.image = None
        self._command = command
        self._text = text
        self._icon = icon
        self._disabled = disabled
        self._loading = loading
        self._height = height
        self._width = width
        self._anchor = anchor
        self._state = "disabled" if disabled else "normal"
        if disabled:
            self.configure(takefocus=False)
        self._press_after: Optional[str] = None
        self._photo: Optional[object] = None
        self._text_id: Optional[int] = None
        self._img_id: Optional[int] = None

        self._render()
        self.bind("<Button-1>", self._press)
        self.bind("<ButtonRelease-1>", self._activate_pointer)
        self.bind("<Enter>", self._on_enter)
        self.bind("<Leave>", self._on_leave)
        self.bind("<Return>", self._on_key_activate)
        self.bind("<space>", self._on_key_activate)
        self.bind("<FocusIn>", lambda _e: self._render())
        self.bind("<FocusOut>", self._on_leave)

    @staticmethod
    def _is_glyph(text: str) -> bool:
        """纯图标 / 单字符（emoji、符号）判定：无中日韩文字与全角字符、长度 ≤3。"""
        t = (text or "").strip()
        if not t:
            return True
        if len(t) > 3:
            return False
        for ch in t:
            o = ord(ch)
            if 0x4E00 <= o <= 0x9FFF or 0x3000 <= o <= 0x303F or 0xFF00 <= o <= 0xFFEF:
                return False
        return True

    # -- 配色 ---------------------------------------------------------
    def _scheme(self) -> dict:
        return _kind_scheme(self.kind, self._state)

    def _cursor(self) -> str:
        return "arrow" if self._disabled or self._loading else "hand2"

    # -- 状态视觉 -----------------------------------------------------
    def _set_state(self, state: str) -> None:
        if self._disabled or self._loading:
            self._state = "disabled"
        else:
            self._state = state
        self._render()

    def _render(self) -> None:
        sc = self._scheme()
        h = self._height
        glyph = self._is_glyph(self._text)
        if self._width:
            w = self._width
        elif glyph:
            w = h  # 图标按钮方形，与文字按钮同高、同圆角、同材质
        else:
            w = max(70, len(self._text) * 12 + 24)
        self.configure(width=w, height=h, cursor=self._cursor())
        self.delete("all")
        self.configure(bg=self.master.cget("background"))
        # V4.7：抗锯齿圆角位图（4× 超采样），替代 smooth=True polygon 的硬边狗牙
        bg_here = self.master.cget("background")
        # V4.7.2（UI 批次②）：ghost 常态透明融入父底；禁用态统一向父色混合，
        # 不再出现「灰白老按钮」。圆角统一 8px。
        if self.kind == "ghost" and self._state == "normal":
            sc = dict(sc, top=bg_here, bottom=bg_here, edge=bg_here, fg=_palette["MUTED"])
        if self._state == "disabled":
            base = _kind_scheme(self.kind, "normal")
            if self.kind == "ghost":
                base = dict(base, top=bg_here, fg=_palette["MUTED"])
            top = "#%02X%02X%02X" % _blend(_rgb(base["top"]), _rgb(bg_here), 0.62)
            fg = "#%02X%02X%02X" % _blend(_rgb(base["fg"]), _rgb(bg_here), 0.25)
            sc = dict(sc, top=top, bottom=top, edge=top, fg=fg)
        photo = aa_round_photo(w, h, 8, sc["top"], sc["edge"], 1)
        if photo is not None:
            self._aa_photo = photo
            self.create_image(0, 0, image=photo, anchor="nw")
        else:
            self.create_polygon(round_points(.5, .5, w-1, h-1, 8), smooth=True,
                                fill=sc["top"], outline=sc["edge"])
        if self.focus_get() is self and not (self._disabled or self._loading):
            # V4.7.2（UI 批次①）：焦点环改圆角描边，替代直角矩形「Win95 焦点框」
            ring = "#FFFFFF" if self.kind in ("primary", "danger") else _palette["PRIMARY"]
            self.create_polygon(round_rect_points(2.5, 2.5, w - 2.5, h - 2.5, 6),
                                fill="", outline=ring, width=1, smooth=False)
        if self.image is not None:
            self.create_image(w // 2, h // 2, image=self.image)
            return
        shown = (f"{self._icon}  {self._text}".strip() if self._icon else self._text)
        self._text_id = self.create_text(
            12 if self._anchor == "w" else w // 2, h // 2, text=shown, fill=sc["fg"],
            font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 10), anchor="w" if self._anchor == "w" else "center")

    def _on_enter(self, _evt=None):
        if self._disabled or self._loading:
            return
        self._set_state("hover")

    def _on_leave(self, _evt=None):
        if self._disabled or self._loading:
            return
        self._set_state("normal")

    def _press(self, _event):
        if not (self._disabled or self._loading):
            self.focus_set()
            self._set_state("pressed")

    def _activate_pointer(self, event):
        if self._state == "pressed" and 0 <= event.x < self.winfo_width() and 0 <= event.y < self.winfo_height():
            self._on_click()

    def _on_click(self, _event=None):
        if self._disabled or self._loading:
            return
        self._set_state("hover" if _event else "normal")
        if self._command:
            self._command()
    def _release_press(self):
        self._press_after = None
        self._set_state("normal")

    def _on_key_activate(self, evt):
        if evt.keysym in ("Return", "space"):
            self._on_click()
            return "break"

    # -- 对外 API ------------------------------------------------------
    def set_enabled(self, enabled: bool) -> None:
        if self._disabled == (not enabled) and not self._loading:
            return
        self._disabled = not enabled
        self.configure(takefocus=enabled)
        self._loading = False if enabled else self._loading
        self._set_state("normal" if enabled else "disabled")

    def set_loading(self, loading: bool) -> None:
        self._loading = bool(loading)
        if loading:
            self._set_state("disabled")
        else:
            self._set_state("normal")

    def set_text(self, text: str) -> None:
        if text == self._text:
            return
        self._text = text
        self._render()

    def set_command(self, command: Optional[Callable]) -> None:
        self._command = command

    def configure(self, **kw):  # type: ignore[override]
        if "text" in kw:
            self.set_text(kw.pop("text"))
        if "state" in kw:
            self.set_enabled(str(kw.pop("state")) != "disabled")
        if "kind" in kw:
            kind = kw.pop("kind")
            if self.kind != kind:
                self.kind = kind
                self._render()
        if "command" in kw:
            self.set_command(kw.pop("command"))
        super().configure(**kw)

    # 兼容旧调用方读取
    @property
    def _disabled_palette(self):
        return ("#CBD5E1", "#F1F5F9")

    def winfo_exists(self) -> bool:  # type: ignore[override]
        try:
            return bool(self.winfo_manager()) or True
        except Exception:
            return False


# ---------------------------------------------------------------------------
# GlassToggle —— iOS 风格二态滑动开关
# ---------------------------------------------------------------------------

class GlassToggle(tk.Canvas):
    """二态开关，文字在外由父级布局；支持键盘 Space 切换。"""

    def __init__(self, parent, on: bool = False, command: Optional[Callable] = None,
                 **kw):
        super().__init__(parent, width=46, height=26, bg=_palette["BG"],
                         highlightthickness=0, **kw)
        self.on = bool(on)
        self.command = command
        self._hover = False
        for evt in ("<Button-1>", "<space>"):
            self.bind(evt, self._toggle)
        self.bind("<Enter>", lambda _e: self._mark(True))
        self.bind("<Leave>", lambda _e: self._mark(False))
        self.focus_set()
        self._draw()

    def _mark(self, hover: bool):
        self._hover = hover
        self._draw()

    def _toggle(self, _evt=None):
        self.on = not self.on
        self._draw()
        if self.command:
            self.command(self.on)
        return "break"

    def set_state(self, on: bool):
        self.on = bool(on)
        self._draw()

    def _draw(self):
        self.delete("all")
        p = _palette
        track = p["PRIMARY"] if self.on else p["TOGGLE_OFF"]
        r = 11
        track_photo = aa_round_photo(42, 22, r, track, track, 0)
        if track_photo is not None:
            self._aa_track = track_photo
            self.create_image(2, 2, image=track_photo, anchor="nw")
        else:
            self.create_polygon(round_points(2, 2, 44, 24, r), smooth=True,
                                fill=track, outline=track)
        kx = 26 if self.on else 4
        knob = aa_oval_photo(16, 16, "#FFFFFF", "#FFFFFF", 0)
        if knob is not None:
            self._aa_knob = knob
            self.create_image(kx, 4, image=knob, anchor="nw")
        else:
            self.create_oval(kx, 4, kx + 16, 20, fill="#FFFFFF", outline="#FFFFFF")


# ---------------------------------------------------------------------------
# GlassSegment —— 分段选择器（三态权限 + 玻璃滑块）
# ---------------------------------------------------------------------------

class GlassSegment(tk.Frame):
    """
    胶囊分段控件；选中项由玻璃滑块定位。

    :param options: ``[(value, label), ...]``
    :param value: 当前值
    :param command: 回调 ``callback(value)``
    """

    def __init__(self, parent, options: Sequence[tuple[str, str]],
                 value: str = "", command: Optional[Callable[[str], None]] = None,
                 **kw):
        super().__init__(parent, bg=_palette["BG"], **kw)
        self.options = list(options)
        self._command = command
        self._value = value or self.options[0][0] if self.options else ""
        self._index = self._index_of(self._value)
        self._labels: list[tk.Label] = []
        self._pill: Optional[tk.Canvas] = None
        self._build()
        self._move_pill(animate=False)

    def _index_of(self, value: str) -> int:
        for i, (v, _) in enumerate(self.options):
            if v == value:
                return i
        return 0

    def _build(self) -> None:
        n = len(self.options)
        seg_w = 120
        h = 36
        self.configure(height=h, width=seg_w * n)
        self._pill = tk.Canvas(self, width=seg_w, height=h,
                               bg=_palette["SOFT_BG"], highlightthickness=0)
        self._pill.place(x=0, y=0)
        for i, (value, label) in enumerate(self.options):
            lbl = tk.Label(self, text=label, bg=_palette["BG"], fg=_palette["MUTED"],
                           font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 10), cursor="hand2")
            lbl.place(x=i * seg_w, y=0, width=seg_w, height=h)
            lbl.bind("<Button-1>", lambda _e, v=value: self.set_value(v))
            self._labels.append(lbl)
        self.bind("<Left>", lambda _e: self._step(-1))
        self.bind("<Right>", lambda _e: self._step(1))
        self.focus_set()

    def _step(self, delta: int):
        n = len(self.options)
        self.set_value(self.options[(self._index + delta) % n][0])

    def value(self) -> str:
        return self._value

    def set_value(self, value: str, silent: bool = False) -> None:
        if not any(v == value for v, _ in self.options):
            return
        self._value = value
        self._index = self._index_of(value)
        self._move_pill(animate=not reduced_motion())
        if not silent and self._command:
            self._command(value)

    def _move_pill(self, animate: bool = True) -> None:
        if not self._pill:
            return
        seg_w = 120
        target_x = self._index * seg_w
        active_fg = _palette["PRIMARY"]
        for i, lbl in enumerate(self._labels):
            lbl.configure(fg=active_fg if i == self._index else _palette["MUTED"])
        if not animate or _reduced_motion:
            self._pill.place(x=target_x, y=0)
            return
        # after 步进实现滑块过渡（无 sleep）
        cur = self._pill.winfo_x()
        step = 6 if target_x > cur else -6
        def _slide():
            nonlocal cur
            if abs(target_x - cur) <= abs(step):
                self._pill.place(x=target_x, y=0)
                return
            cur += step
            self._pill.place(x=cur, y=0)
            self.after(TRANSITION_MS // 12, _slide)
        _slide()


# ---------------------------------------------------------------------------
# GlassInput —— 搜索 / 输入框（清除按钮、焦点描边、占位提示、错误说明）
# ---------------------------------------------------------------------------

class GlassInput(tk.Frame):
    def __init__(self, parent, textvariable: Optional[tk.StringVar] = None,
                 placeholder: str = "", password: bool = False,
                 on_return: Optional[Callable[[str], None]] = None,
                 height: int = 36, **kw):
        super().__init__(parent, bg=_palette["BG"], **kw)
        self._placeholder = placeholder
        self._on_return = on_return
        self._var = textvariable or tk.StringVar()
        self._err: Optional[tk.Label] = None

        box = tk.Frame(self, bg=_palette["INPUT_BG"],
                       highlightthickness=1, highlightbackground=_palette["BORDER"])
        box.pack(fill="x")
        self._box = box
        self._entry = tk.Entry(box, textvariable=self._var, bg=_palette["INPUT_BG"],
                               fg=_palette["TEXT"], relief="flat",
                               font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 10),
                               show="*" if password else "")
        self._entry.pack(side="left", fill="both", expand=True, padx=10, pady=8)
        self._clear = tk.Label(box, text="✕", bg=_palette["INPUT_BG"],
                               fg=_palette["MUTED"], cursor="hand2", padx=6)
        self._clear.pack(side="right")
        self._clear.bind("<Button-1>", lambda _e: self._var.set(""))
        self._entry.bind("<FocusIn>", self._focus_in)
        self._entry.bind("<FocusOut>", self._focus_out)
        self._entry.bind("<Return>", self._return)
        self._var.trace_add("write", lambda *_: self._refresh_clear())
        self._refresh_clear()

    def _focus_in(self, _e=None):
        self._box.configure(highlightbackground=_palette["FOCUS_RING"])

    def _focus_out(self, _e=None):
        self._box.configure(highlightbackground=_palette["BORDER"])

    def _return(self, _e=None):
        if self._on_return:
            self._on_return(self._var.get())
        return "break"

    def _refresh_clear(self):
        self._clear.pack_forget() if not self._var.get() else self._clear.pack(side="right")

    def get(self) -> str:
        return self._var.get()

    def set(self, text: str):
        self._var.set(text)

    def set_error(self, message: str = ""):
        if self._err is None:
            self._err = tk.Label(self, text="", bg=_palette["BG"], fg=_palette["DANGER"],
                                 font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 8), anchor="w")
            self._err.pack(fill="x", pady=(2, 0))
        self._err.configure(text=message)


# ---------------------------------------------------------------------------
# GlassMenu —— 悬浮圆角菜单（键盘导航、点击外部关闭）
# ---------------------------------------------------------------------------

class GlassMenu(tk.Toplevel):
    """V4.7.2（UI 批次①）：自绘浮层菜单，全面替代原生 tk.Menu。

    扁平卡片 + 1px 描边 + 悬停浅主色行 + 键盘导航 + 点击外部关闭；
    popup 时按当前主题重刷配色，换肤后复用不串色。
    """

    def __init__(self, parent):
        super().__init__(parent)
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.withdraw()
        self._parent = parent
        self._items: list[tuple[str, Callable]] = []
        self._row_widgets: list[tk.Frame] = []
        self._row_labels: list[tk.Label] = []
        self._pad_frames: list[tk.Frame] = []
        self._hover_idx = -1
        self._body = tk.Frame(self, bg=_palette["CARD"], highlightthickness=1,
                              highlightbackground=_palette["BORDER"])
        self._body.pack(fill="both", expand=True)
        top_pad = tk.Frame(self._body, bg=_palette["CARD"], height=4)
        top_pad.pack(fill="x")
        self._pad_frames.append(top_pad)
        self.bind("<Escape>", lambda _e: self.close())
        self.bind("<Up>", lambda _e: self._move(-1))
        self.bind("<Down>", lambda _e: self._move(1))
        self.bind("<Return>", lambda _e: self._activate())
        self._outside = self._parent.winfo_toplevel().bind(
            "<Button-1>", self._check_outside, add="+")
        self.bind("<Destroy>", self._unbind_outside, add="+")

    def _unbind_outside(self, _e=None):
        try:
            self._parent.winfo_toplevel().unbind("<Button-1>", self._outside)
        except Exception:
            pass

    def add_command(self, label: str, command: Callable):
        self._items.append((label, command))
        row = tk.Frame(self._body, bg=_palette["CARD"], cursor="hand2")
        row.pack(fill="x", padx=4)
        lbl = tk.Label(row, text=label, bg=_palette["CARD"], fg=_palette["TEXT"],
                       font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 10),
                       anchor="w", padx=12, pady=7)
        lbl.pack(fill="x")
        idx = len(self._items) - 1
        for w in (row, lbl):
            w.bind("<Button-1>", lambda _e, i=idx: self._pick(i))
            w.bind("<Enter>", lambda _e, i=idx: self._hover(i))
        self._row_widgets.append(row)
        self._row_labels.append(lbl)

    def add_separator(self):
        sep = tk.Frame(self._body, bg=_palette["BORDER"], height=1)
        sep.pack(fill="x", padx=10, pady=4)
        self._pad_frames.append(sep)

    def popup(self, x: int, y: int):
        self._refresh_palette()
        # 底部留白行（与顶部 pad 对称）
        if len(self._pad_frames) < 2 or self._pad_frames[-1] is not getattr(self, "_bottom_pad", None):
            self._bottom_pad = tk.Frame(self._body, bg=_palette["CARD"], height=4)
            self._bottom_pad.pack(fill="x")
            self._pad_frames.append(self._bottom_pad)
        self.update_idletasks()
        # 防出屏：右侧/下方放不下时向左/上收
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        x = max(0, min(int(x), sw - w - 4))
        y = max(0, min(int(y), sh - h - 4))
        self.geometry(f"+{x}+{y}")
        self.deiconify()
        self.lift()
        self.focus_set()

    def popup_below(self, widget):
        self.popup(widget.winfo_rootx(), widget.winfo_rooty() + widget.winfo_height() + 4)

    def _refresh_palette(self):
        p = _palette
        self._body.configure(bg=p["CARD"], highlightbackground=p["BORDER"])
        for f in self._pad_frames:
            try:
                f.configure(bg=p["BORDER"] if int(f.cget("height")) == 1 else p["CARD"])
            except tk.TclError:
                pass
        for row, lbl in zip(self._row_widgets, self._row_labels):
            try:
                row.configure(bg=p["CARD"])
                lbl.configure(bg=p["CARD"], fg=p["TEXT"])
            except tk.TclError:
                pass
        self._hover_idx = -1

    def close(self):
        try:
            self.withdraw()
        except Exception:
            pass

    def _check_outside(self, evt):
        try:
            if not self.winfo_ismapped():
                return
            wx, wy = self.winfo_rootx(), self.winfo_rooty()
            ww, wh = self.winfo_width(), self.winfo_height()
            if not (wx <= evt.x_root <= wx + ww and wy <= evt.y_root <= wy + wh):
                self.close()
        except Exception:
            self.close()

    def _hover(self, idx: int):
        self._hover_idx = idx
        self._paint()

    def _move(self, delta: int):
        if not self._items:
            return
        self._hover_idx = (self._hover_idx + delta) % len(self._items)
        self._paint()

    def _activate(self):
        if 0 <= self._hover_idx < len(self._items):
            self._pick(self._hover_idx)

    def _pick(self, idx: int):
        self.close()
        _, cmd = self._items[idx]
        if cmd:
            cmd()

    def _paint(self):
        for i, (row, lbl) in enumerate(zip(self._row_widgets, self._row_labels)):
            bg = _palette["SOFT_BG"] if i == self._hover_idx else _palette["CARD"]
            try:
                row.configure(bg=bg)
                lbl.configure(bg=bg)
            except tk.TclError:
                pass


# ---------------------------------------------------------------------------
# FlatTabs —— V4.7.2（UI 批次①）：胶囊分段页签，替代 ghost 按钮 + 下划线组合
# ---------------------------------------------------------------------------

class FlatTabs(tk.Canvas):
    """圆角轨道 + 白色浮起胶囊选中态；单 Canvas 绘制，无原生焦点框。

    API：select(label) / set_text(label, text) / value()；command(label) 回调。
    """

    def __init__(self, parent, labels, command=None, height=36, **kw):
        super().__init__(parent, height=height, bg=parent.cget("bg"),
                         highlightthickness=0, bd=0, cursor="hand2", takefocus=True, **kw)
        self._labels = list(labels)
        self._texts = {l: l for l in self._labels}
        self._command = command
        self._selected = self._labels[0] if self._labels else ""
        self._hover = None
        self._h = height
        self._ranges = []
        self._font = (("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 10)
        self.bind("<Button-1>", self._click)
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda _e: self._set_hover(None))
        self.bind("<Configure>", lambda _e: self._paint())
        self.bind("<Left>", lambda _e: self._step(-1))
        self.bind("<Right>", lambda _e: self._step(1))
        self._paint()

    def _widths(self):
        import tkinter.font as tkfont
        f = tkfont.Font(font=self._font)
        return [f.measure(self._texts[l]) + 28 for l in self._labels]

    def _paint(self):
        self.delete("all")
        p = _palette
        widths = self._widths()
        total = sum(widths) + 8
        h = self._h
        self.configure(width=total)
        track = aa_round_photo(total, h, h // 2, p["INPUT_BG"], p["INPUT_BG"], 0)
        if track is not None:
            self._aa_track = track
            self.create_image(0, 0, image=track, anchor="nw")
        else:
            self.create_polygon(round_points(0, 0, total, h, h // 2), smooth=True,
                                fill=p["INPUT_BG"], outline=p["INPUT_BG"])
        x = 4
        self._ranges = []
        for label, w in zip(self._labels, widths):
            selected = label == self._selected
            if selected:
                pill = aa_round_photo(w, h - 8, (h - 8) // 2, p["CARD"], p["BORDER"], 1)
            elif label == self._hover:
                pill = aa_round_photo(w, h - 8, (h - 8) // 2, p["HOVER_BG"], p["HOVER_BG"], 0)
            else:
                pill = None
            if pill is not None:
                setattr(self, "_aa_pill_%d" % x, pill)
                self.create_image(x, 4, image=pill, anchor="nw")
            fg = p["PRIMARY"] if selected else (p["TEXT"] if label == self._hover else p["MUTED"])
            self.create_text(x + w / 2, h / 2, text=self._texts[label], fill=fg, font=self._font)
            self._ranges.append((x, x + w, label))
            x += w

    def _hit(self, x):
        for x0, x1, label in self._ranges:
            if x0 <= x < x1:
                return label
        return None

    def _click(self, event):
        label = self._hit(event.x)
        if label:
            self.select(label)
            if self._command:
                self._command(label)
        return "break"

    def _motion(self, event):
        self._set_hover(self._hit(event.x))

    def _set_hover(self, label):
        if label != self._hover:
            self._hover = label
            self._paint()

    def _step(self, delta):
        if not self._labels:
            return
        i = self._labels.index(self._selected) if self._selected in self._labels else 0
        label = self._labels[(i + delta) % len(self._labels)]
        self.select(label)
        if self._command:
            self._command(label)

    def select(self, label):
        if label in self._texts:
            self._selected = label
            self._paint()

    def set_text(self, label, text):
        if label in self._texts and self._texts[label] != text:
            self._texts[label] = text
            self._paint()

    def value(self):
        return self._selected


# ---------------------------------------------------------------------------
# FlatDialog —— 局部磨砂浮层弹窗（明确主次操作）
# ---------------------------------------------------------------------------

class FlatDialog(tk.Toplevel):
    """
    :param actions: ``[(label, kind, callback), ...]``；callback 返回后自动关闭。
    """

    def __init__(self, parent, title: str, message: str = "",
                 actions: Optional[list[tuple[str, str, Optional[Callable]]]] = None,
                 width: int = 420):
        super().__init__(parent)
        self.transient(parent)
        self.resizable(False, False)
        self.configure(bg=_palette["BG"])
        self.title(title)
        self._actions = actions or [("确定", "primary", None)]
        self._body: Optional[tk.Frame] = None

        outer = tk.Frame(self, bg=_palette["BG"], padx=12, pady=12)
        outer.pack(fill="both", expand=True)
        card = FlatCard(outer, expand=True)
        inner = card.body
        tk.Label(inner, text=title, bg=_palette["CARD_TOP"], fg=_palette["TEXT"],
                 font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 12, "bold"), anchor="w"
                 ).pack(fill="x", padx=18, pady=(16, 6))
        if message:
            tk.Label(inner, text=message, bg=_palette["CARD_TOP"], fg=_palette["MUTED"],
                     font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 10), anchor="w", wraplength=width - 60,
                     justify="left").pack(fill="x", padx=18, pady=(0, 12))
        self._body = tk.Frame(inner, bg=_palette["CARD_TOP"])
        self._body.pack(fill="x", padx=18)
        row = tk.Frame(inner, bg=_palette["CARD_TOP"])
        row.pack(fill="x", padx=18, pady=(12, 16))
        for label, kind, cb in self._actions:
            btn = FlatButton(row, text=label, kind=kind,
                              command=(lambda c=cb: self._on_action(c)), height=36)
            btn.pack(side="right", padx=(8, 0))
        self.bind("<Escape>", lambda _e: self.close())
        self.protocol("WM_DELETE_WINDOW", self.close)

    def _on_action(self, cb: Optional[Callable]):
        self.close()
        if cb:
            cb()

    def body_frame(self) -> tk.Frame:
        return self._body or self

    def show(self):
        self.grab_set()
        self.deiconify()

    def close(self):
        try:
            self.grab_release()
        except Exception:
            pass
        self.destroy()


# ---------------------------------------------------------------------------
# GlassProgress —— 圆润轨道真实进度（暂停 / 失败 / 成功状态）
# ---------------------------------------------------------------------------

class GlassProgress(tk.Frame):
    STATES = ("running", "paused", "failed", "success", "idle")

    def __init__(self, parent, value: int = 0, maximum: int = 100,
                 status: str = "", **kw):
        super().__init__(parent, bg=_palette["BG"], **kw)
        self._maximum = max(1, maximum)
        self._value = value
        self._state = "idle"
        track = tk.Canvas(self, height=10, bg=_palette["BG"], highlightthickness=0)
        track.pack(fill="x")
        self._track = track
        self._status_lbl = tk.Label(self, text=status, bg=_palette["BG"],
                                    fg=_palette["MUTED"], font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 8),
                                    anchor="w")
        self._status_lbl.pack(fill="x", pady=(2, 0))
        self._draw()

    def set_value(self, value: int, maximum: Optional[int] = None):
        if maximum is not None:
            self._maximum = max(1, maximum)
        self._value = max(0, min(int(value), self._maximum))
        self._draw()

    def set_status(self, text: str):
        self._status_lbl.configure(text=text)

    def set_state(self, state: str):
        if state in self.STATES:
            self._state = state
            self._draw()

    def _draw(self):
        self._track.delete("all")
        p = _palette
        w = max(10, self._track.winfo_width() or 300)
        self._track.configure(width=w)
        bg_photo = aa_round_photo(w, 10, 5, p["INPUT_BG"], p["INPUT_BG"], 0)
        if bg_photo is not None:
            self._aa_bg = bg_photo
            self._track.create_image(0, 0, image=bg_photo, anchor="nw")
        else:
            self._track.create_polygon(round_points(0, 0, w, 10, 5), smooth=True,
                                       fill=p["INPUT_BG"], outline=p["INPUT_BG"])
        ratio = self._value / self._maximum
        color = {"running": p["PRIMARY"], "paused": p["WARNING"],
                 "failed": p["DANGER"], "success": p["SUCCESS"],
                 "idle": p["TOGGLE_OFF"]}[self._state]
        # V4.7.1（V47-09）：进度宽度量化到 4px 栅格。此前每帧进度值都产生一个
        # 新的缓存 key，一次传输上百个 key，很快触发 600 条上限把其它控件正在
        # 使用的位图一起清掉，导致全窗口重渲染。量化后同一条进度最多几十种宽度。
        fw = max(0, int((w - 2) * ratio))
        fw = (fw // 4) * 4 if fw < (w - 2) else (w - 2)
        if fw > 4:
            fg_photo = aa_round_photo(fw, 8, 4, color, color, 0)
            if fg_photo is not None:
                self._aa_fg = fg_photo
                self._track.create_image(1, 1, image=fg_photo, anchor="nw")
            else:
                self._track.create_polygon(round_points(1, 1, 1 + fw, 9, 4), smooth=True,
                                           fill=color, outline=color)


# ---------------------------------------------------------------------------
# FlatCard —— 内容卡片（圆角面板）
# ---------------------------------------------------------------------------

class FlatCard(tk.Frame):
    """圆角玻璃内容卡片：垂直渐变 + 顶部高光 + 柔和投影；``body`` 为内容容器。"""

    def __init__(self, parent, title: Optional[str] = None, expand: bool = False,
                 radius: int = 16, **kw):
        super().__init__(parent, bg=_palette["BG"], **kw)
        self.configure(background=_palette["BORDER"])
        self.body = tk.Frame(self, background=_palette["CARD_TOP"])
        self.body.pack(fill="both", expand=True, padx=1, pady=1)
        if title:
            tk.Label(self.body, text=title, bg=_palette["CARD_TOP"], fg=_palette["TEXT"],
                     font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 11, "bold"), anchor="w"
                     ).pack(fill="x", padx=12, pady=(8, 4))


# ---------------------------------------------------------------------------
# NavItem —— 统一导航项（规范 13.2：行高 44、图标 20、图文间距 10、固定选中位）
# ---------------------------------------------------------------------------

class NavItem(tk.Frame):
    ROW_HEIGHT = 44
    ICON_SIZE = 20
    GAP = 10

    def __init__(self, parent, key: str, label: str, icon: str = "",
                 active: bool = False, badge: Optional[int] = None,
                 collapsed: bool = False, command: Optional[Callable[[str], None]] = None,
                 **kw):
        super().__init__(parent, bg=_palette["BG"], height=self.ROW_HEIGHT, **kw)
        self.key = key
        self.label = label
        self._active = active
        self._command = command
        self._collapsed = collapsed
        self._badge = badge
        self._icon_lbl: Optional[tk.Label] = None
        self._text_lbl: Optional[tk.Label] = None
        self._badge_canvas: Optional[tk.Canvas] = None
        self._build()
        self.set_active(active)

    def _build(self):
        self.pack_propagate(False)
        # 单一 Canvas 同时承担背景胶囊与文字，避免背景层遮挡文字
        self._bg = tk.Canvas(self, bg=_palette["BG"], highlightthickness=0)
        self._bg.pack(fill="both", expand=True)
        self._cap_photo: Optional[object] = None
        self._text_item: Optional[int] = None
        self._badge_items: list = []
        self._hover = False
        for w in (self, self._bg):
            w.bind("<Button-1>", lambda _e: self._activate())
            w.bind("<Enter>", lambda _e: self._hover(True))
            w.bind("<Leave>", lambda _e: self._hover(False))
        self.bind("<Return>", lambda _e: self._activate())
        self.bind("<space>", lambda _e: self._activate())
        self.bind("<Configure>", lambda _e: self._paint())
        self.set_badge(self._badge)

    def _fg(self) -> str:
        if self._active:
            return _palette["TEXT"]
        return _palette["TEXT"] if self._hover else _palette["MUTED"]

    def _paint(self, _e=None):
        c = self._bg
        w = max(20, self.winfo_width())
        h = self.ROW_HEIGHT
        c.delete("cap"); c.delete("txt"); c.delete("badge")
        if self._active:
            mx, my = 6, 5
            cw, ch = w - mx * 2, h - my * 2
            cap = aa_round_photo(cw, ch, 10, _palette.get("SOFT_BG", "#E8F0FF"),
                                 _palette["BORDER"], 1)
            if cap is not None:
                self._cap_photo = cap
                c.create_image(mx, my, image=cap, anchor="nw", tags="cap")
        state = "hidden" if self._collapsed else "normal"
        self._text_item = c.create_text(
            20, h / 2, anchor="w", text=self.label, fill=self._fg(),
            font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 10), tags="txt", state=state)
        self._draw_badge(c, w, h)

    def _draw_badge(self, c, w, h):
        self._badge_items = []
        if not self._badge:
            return
        bx, by, br = w - 24, h / 2, 9
        self._badge_items.append(
            c.create_oval(bx - br, by - br, bx + br, by + br,
                          fill=_palette["DANGER"], outline=_palette["DANGER"],
                          tags="badge"))
        self._badge_items.append(
            c.create_text(bx, by, text=str(self._badge), fill="#FFFFFF",
                          font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 8, "bold"), tags="badge"))

    def _hover(self, hover: bool):
        self._hover = hover
        if not self._active:
            self._paint()

    def set_active(self, active: bool):
        self._active = active
        self._paint()

    def set_badge(self, count: Optional[int]):
        self._badge = count
        self._paint()

    def set_collapsed(self, collapsed: bool):
        self._collapsed = collapsed
        self._paint()

    def _activate(self):
        if self._command:
            self._command(self.key)
