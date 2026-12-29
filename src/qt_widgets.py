# -*- coding: utf-8 -*-
"""qt_widgets —— V4.8.0 现代化自定义组件库。

全部组件遵循统一令牌（qt_theme），自绘关键视觉（头像 / 开关 / 分段控件 / 徽标 / 提示），
不直接暴露任何默认 Qt 控件外观。
署名：小囧同学
"""
from __future__ import annotations

import time
from typing import Optional

from PySide6.QtCore import (Qt, QSize, QRectF, QPointF, Signal, QTimer, QPropertyAnimation,
                            QEasingCurve, Property, QRect)
from PySide6.QtGui import (QPainter, QPixmap, QColor, QPen, QBrush, QPainterPath, QFont,
                           QFontMetrics, QIcon, QCursor, QImage)
from PySide6.QtWidgets import (QWidget, QLabel, QPushButton, QToolButton, QLineEdit, QFrame,
                               QVBoxLayout, QHBoxLayout, QSizePolicy, QGraphicsOpacityEffect,
                               QLayout, QScrollArea, QStyleOption, QStyle, QComboBox)

import qt_icons
import avatar_library
import app_icon
from qt_theme import (palette, current_palette, SP_1, SP_2, SP_3, SP_4,
                      SP_5, SP_6, PAGE_PAD_H, R_MD, H_ROW, FONT_MD,
                      make_font, FONT_BASE, FONT_AUX, FONT_SECTION, FONT_BODY,
                      FONT_BADGE, W_SEMI)


# ---------------------------------------------------------------------------
# 自绘下拉框 Combo —— 完全自己绘制边框/文字/单个矢量 chevron，
# 彻底不触发 Windows 原生 combo 箭头(SC_ComboBoxArrow)，从根上消除
# 原生蓝色实心 ▼ 与样式箭头叠加、以及长文本的 ClearType 彩色伪影。
# ---------------------------------------------------------------------------
class Combo(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._radius = 9
        self.setCursor(Qt.PointingHandCursor)
        self.setMinimumHeight(34)

    def _colors(self):
        import qt_theme
        return qt_theme.current_palette()

    def paintEvent(self, event):
        p = self._colors()
        hover = self.underMouse()
        focus = self.hasFocus() or self.view().isVisible()
        pr = QPainter(self)
        pr.setRenderHint(QPainter.Antialiasing, True)
        pr.setRenderHint(QPainter.TextAntialiasing, True)
        bg = QColor(p.get("CARD", "#FFFFFF")) if hover else QColor(p.get("INPUT", "#FFFFFF"))
        border = QColor(p.get("PRIMARY", "#007AFF")) if (focus or hover) else QColor(p.get("BORDER_STRONG", "#D5DBE5"))
        bw = 1.5 if focus else 1.0
        r = QRectF(bw / 2, bw / 2, self.width() - bw, self.height() - bw)
        pr.setPen(QPen(border, bw))
        pr.setBrush(QBrush(bg))
        pr.drawRoundedRect(r, self._radius, self._radius)
        # 文字（左对齐，elide 到不侵入箭头区）
        f = QFont(p.get("FONT_UI", "Microsoft YaHei UI") if isinstance(p.get("FONT_UI", ""), str) else "Microsoft YaHei UI")
        f = make_font(FONT_BODY)
        pr.setFont(f)
        fm = QFontMetrics(f)
        left = 12
        right_reserve = 36
        avail = max(20, self.width() - left - right_reserve)
        txt = fm.elidedText(self.currentText(), Qt.ElideRight, avail)
        pr.setPen(QColor(p.get("TEXT", "#1F2937")))
        pr.drawText(QRect(left, 0, avail, self.height()), Qt.AlignVCenter | Qt.AlignLeft, txt)
        # 单个矢量 chevron（⌄），悬停/展开用主色，否则次级灰
        col = QColor(p.get("PRIMARY", "#007AFF")) if (hover or focus) else QColor(p.get("TEXT_2", "#6B7280"))
        pen = QPen(col, 1.6)
        pen.setCapStyle(Qt.RoundCap)
        pen.setJoinStyle(Qt.RoundJoin)
        pr.setPen(pen)
        pr.setBrush(Qt.NoBrush)
        cx = self.width() - 20
        cy = self.height() // 2
        path = QPainterPath()
        path.moveTo(cx - 5, cy - 2)
        path.lineTo(cx, cy + 3)
        path.lineTo(cx + 5, cy - 2)
        pr.drawPath(path)
        pr.end()

    def sizeHint(self):
        s = super().sizeHint()
        s.setHeight(max(34, s.height()))
        return s



# ---------------------------------------------------------------------------
# 头像（自绘圆形裁切 + 在线状态点）
# ---------------------------------------------------------------------------
_AVATAR_CACHE: dict = {}


def _pil_to_pixmap(img) -> QPixmap:
    """PIL RGBA → QPixmap（零拷贝行转换，避免逐像素 setPixel）。"""
    if img.mode != "RGBA":
        img = img.convert("RGBA")
    w, h = img.size
    data = img.tobytes()
    qimg = QImage(data, w, h, w * 4, QImage.Format_RGBA8888)
    return QPixmap.fromImage(qimg.copy())


def avatar_pixmap(peer: dict, size: int, theme: str, dpr: float = 1.0) -> QPixmap:
    """按 (avatar_id, palette, bg, size, theme, dpr) 缓存。圆形裁切。

    V4.9.9.1：官方资产（resources/avatars_v2/png/<id>.png，透明底）优先，
    Qt 原生 QPixmap 加载（零 PIL 依赖）；用户可选背景色（12 色）叠加在
    资产下方；无官方资产的形象（cow/sheep/eagle/shark 等）回退 PIL 绘制。
    加载失败回退绘制，绝不影响启动。"""
    aid = avatar_library.normalize_avatar(peer.get("avatar_id"))
    pal = avatar_library.normalize_eye_color(peer.get("eye_color_id"))
    bg = avatar_library.normalize_bg(peer.get("avatar_bg"))
    key = (aid, pal, bg, int(size), theme, round(dpr, 2))
    pm = _AVATAR_CACHE.get(key)
    if pm is not None:
        return pm
    px = int(size * dpr)
    pm = None
    asset = avatar_library.asset_png_path(aid)
    if asset is not None:
        try:
            pm = QPixmap(str(asset))
        except Exception:
            pm = None
    if pm is None or pm.isNull():
        img = avatar_library.render(aid, px, pal, theme)
        pm = _pil_to_pixmap(img)
    # V4.10-beta2 P0：官方资产是 128×128 原图——必须缩放到请求尺寸，
    # 否则 out 直接沿用原图尺寸（dpr=1 时 128 逻辑像素），设备行/
    # 设置页预览全部溢出堆叠（Beta1 事故根因）
    if pm.width() != px or pm.height() != px:
        pm = pm.scaled(px, px, Qt.KeepAspectRatioByExpanding,
                       Qt.SmoothTransformation)
    out = QPixmap(pm.size())
    out.fill(Qt.transparent)
    q = QPainter(out)
    q.setRenderHint(QPainter.Antialiasing, True)
    q.setClipPath(_ellipse_path(QRectF(0, 0, pm.width(), pm.height())))
    if asset is not None:
        # 官方资产透明底 → 用户选择的背景色垫底
        q.setBrush(QBrush(QColor(avatar_library.bg_color(bg))))
        q.setPen(Qt.NoPen)
        q.drawEllipse(QRectF(0, 0, pm.width(), pm.height()))
    q.drawPixmap(0, 0, pm)
    q.end()
    out.setDevicePixelRatio(dpr)
    _AVATAR_CACHE[key] = out
    return out


def _ellipse_path(rect: QRectF) -> QPainterPath:
    p = QPainterPath()
    p.addEllipse(rect)
    return p


def app_logo_pixmap(size: int, dpr: float = 1.0) -> QPixmap:
    """V4.9.9：官方 Logo 改 Qt 原生加载（QPixmap 自带 PNG 解码器 / QSvgRenderer /
    纯绘制三级降级）——4.9.7.1/4.9.9 两次事故证明 frozen 下 PIL PNG 解码不可靠。"""
    try:
        import logo
        return logo.logo_pixmap(size, dpr)
    except Exception:
        pass
    try:
        img = app_icon.render(int(size * dpr))
        pm = _pil_to_pixmap(img)
        pm.setDevicePixelRatio(dpr)
        return pm
    except Exception:
        pm = QPixmap(int(size * dpr), int(size * dpr))
        pm.fill(Qt.transparent)
        pm.setDevicePixelRatio(dpr)
        return pm


def clear_avatar_cache():
    _AVATAR_CACHE.clear()


class Avatar(QWidget):
    """圆形头像 + 右下在线状态点。全自绘，无 QLabel 背景残留。"""

    def __init__(self, size: int = 36, show_status: bool = False, parent=None):
        super().__init__(parent)
        self._size = size
        self._show_status = show_status
        self._online = False
        self._peer: dict = {}
        self._theme = "light"
        self._pm: QPixmap | None = None
        pad = 4 if show_status else 0
        self.setFixedSize(size + pad, size + pad)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    def set_peer(self, peer: dict, theme: str, online: bool | None = None):
        self._peer = peer or {}
        self._theme = theme
        if online is not None:
            self._online = online
        dpr = self.devicePixelRatioF() if self.screen() else 1.0
        self._pm = avatar_pixmap(self._peer, self._size, self._theme, dpr)
        self.update()

    def paintEvent(self, e):
        if self._pm is None:
            return
        q = QPainter(self)
        q.setRenderHint(QPainter.Antialiasing, True)
        q.drawPixmap(0, 0, self._pm)
        if self._show_status:
            p = palette(self._theme)
            dpr = self.devicePixelRatioF() if self.screen() else 1.0
            r = 5
            cx, cy = self._size - 2, self._size - 2
            q.setBrush(QBrush(QColor(p["CARD"])))
            q.setPen(Qt.NoPen)
            q.drawEllipse(QPointF(cx, cy), r + 1.5, r + 1.5)
            q.setBrush(QBrush(QColor("#16A34A" if self._online else "#D64545")))
            q.drawEllipse(QPointF(cx, cy), r, r)
        q.end()


# ---------------------------------------------------------------------------
# 按钮
# ---------------------------------------------------------------------------
def button(text: str, kind: str = "default", icon: Optional[str] = None,
           icon_color: Optional[str] = None, fixed_width: Optional[int] = None) -> QPushButton:
    b = QPushButton(text)
    b.setProperty("kind", kind)
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedHeight(32)
    if fixed_width:
        b.setFixedWidth(fixed_width)
    if icon:
        b.setIcon(QIcon(qt_icons.icon_pixmap(icon, icon_color or "#646A73", 16,
                                             b.devicePixelRatioF() if b.screen() else 1.0)))
        b.setIconSize(QSize(16, 16))
    return b


def icon_button(icon: str, tip: str = "", size: int = 16) -> QToolButton:
    b = QToolButton()
    b.setObjectName("icon_btn")
    b.setCursor(Qt.PointingHandCursor)
    b.setFixedSize(32, 32)
    b.setToolTip(tip)
    b._icon_name = icon
    return b


def set_tool_icon(btn: QToolButton, icon: str, color: str, size: int = 16):
    dpr = btn.devicePixelRatioF() if btn.screen() else 1.0
    btn.setIcon(QIcon(qt_icons.icon_pixmap(icon, color, size, dpr)))
    btn.setIconSize(QSize(size, size))


# ---------------------------------------------------------------------------
# 搜索框（内嵌放大镜图标）
# ---------------------------------------------------------------------------
class SearchBox(QLineEdit):
    def __init__(self, placeholder: str = "搜索", parent=None):
        super().__init__(parent)
        self.setObjectName("search")
        self.setPlaceholderText(placeholder)
        self.setFixedHeight(32)
        self._theme = "light"

    def set_theme(self, theme: str):
        self._theme = theme
        self.update()

    def paintEvent(self, e):
        super().paintEvent(e)
        p = palette(self._theme)
        dpr = self.devicePixelRatioF() if self.screen() else 1.0
        pm = qt_icons.icon_pixmap("search", p["TEXT_3"], 14, dpr)
        q = QPainter(self)
        q.drawPixmap(10, (self.height() - 14) // 2, pm)
        q.end()


# ---------------------------------------------------------------------------
# 徽标
# ---------------------------------------------------------------------------
def badge_label(text: str = "", kind: str = "badge") -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName(kind)
    lbl.setAlignment(Qt.AlignCenter)
    lbl.setFixedHeight(18)
    if kind == "badge":
        lbl.setMinimumWidth(18)
    return lbl


class ClickableFrame(QFrame):
    """V4.10-beta4：整行可点击的 QFrame（发 clicked 信号），用于分区标题条。"""
    clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.PointingHandCursor)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(e)


def status_pill(text: str) -> QLabel:
    from qt_theme import status_pill as _sp
    lbl = QLabel(text)
    lbl.setObjectName(_sp(text, None))
    lbl.setAlignment(Qt.AlignCenter)
    lbl.setFixedHeight(20)
    return lbl


def status_led(online: bool, online_text: str = "在线",
               offline_text: str = "离线") -> QLabel:
    """V4.10-beta2：红绿灯状态点（绿=在线 / 红=离线），替代灰底 pill。

    固定色在深浅主题下均可读；QLabel 富文本单行。"""
    lbl = QLabel()
    dot = "#16A34A" if online else "#D64545"
    lbl.setText(f'<span style="color:{dot};">●</span> '
                f'{online_text if online else offline_text}')
    lbl.setTextFormat(Qt.RichText)
    lbl.setAlignment(Qt.AlignCenter)
    lbl.setFixedHeight(20)
    return lbl


# ---------------------------------------------------------------------------
# 开关（替代 QCheckBox 的场景化开关）
# ---------------------------------------------------------------------------
class Switch(QWidget):
    toggled = Signal(bool)

    def __init__(self, checked: bool = False, parent=None):
        super().__init__(parent)
        self._checked = checked
        self._theme = "light"
        self.setFixedSize(40, 22)
        self.setCursor(Qt.PointingHandCursor)
        self._pos = 1.0 if checked else 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(140)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)

    def _get_knob(self):
        return self._pos

    def _set_knob(self, v):
        self._pos = v
        self.update()

    knob = Property(float, _get_knob, _set_knob)

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, on: bool, emit: bool = False):
        if on == self._checked:
            return
        self._checked = on
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if on else 0.0)
        self._anim.start()
        if emit:
            self.toggled.emit(on)

    def set_theme(self, theme: str):
        self._theme = theme
        self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.setChecked(not self._checked, emit=True)
            e.accept()
            return
        super().mousePressEvent(e)

    def paintEvent(self, e):
        p = palette(self._theme)
        q = QPainter(self)
        q.setRenderHint(QPainter.Antialiasing, True)
        on = self._checked
        track = QColor(p["PRIMARY"]) if on else QColor(p["BORDER_STRONG"])
        q.setBrush(QBrush(track))
        q.setPen(Qt.NoPen)
        q.drawRoundedRect(QRectF(0.5, 0.5, self.width() - 1, self.height() - 1),
                          self.height() / 2, self.height() / 2)
        r = (self.height() - 6) / 2
        x = 3 + r + self._pos * (self.width() - 6 - 2 * r)
        q.setBrush(QBrush(QColor("#FFFFFF")))
        q.drawEllipse(QPointF(x, self.height() / 2), r, r)
        q.end()


# ---------------------------------------------------------------------------
# 分段控件（胶囊页签）
# ---------------------------------------------------------------------------
class Segmented(QFrame):
    changed = Signal(str)

    def __init__(self, items, current: str = "", parent=None):
        super().__init__(parent)
        self._items = list(items)
        self._current = current or (self._items[0][0] if self._items else "")
        self._theme = "light"
        self.setFixedHeight(34)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(3, 3, 3, 3)
        lay.setSpacing(2)
        self._btns: dict = {}
        for key, label in self._items:
            b = QPushButton(label)
            b.setProperty("kind", "tab")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(28)
            b.clicked.connect(lambda _, k=key: self.set_current(k, emit=True))
            lay.addWidget(b)
            self._btns[key] = b
        lay.addStretch(1)
        self._sync()

    def set_theme(self, theme: str):
        self._theme = theme
        self.update()

    def current(self) -> str:
        return self._current

    def set_current(self, key: str, emit: bool = False):
        self._current = key
        self._sync()
        if emit:
            self.changed.emit(key)

    def _sync(self):
        for k, b in self._btns.items():
            b.setChecked(k == self._current)

    def paintEvent(self, e):
        p = palette(self._theme)
        q = QPainter(self)
        q.setRenderHint(QPainter.Antialiasing, True)
        q.setBrush(QBrush(QColor(p["SIDEBAR_ACTIVE"])))
        q.setPen(Qt.NoPen)
        q.drawRoundedRect(QRectF(0, 0, self.width(), self.height()), 17, 17)
        q.end()


# ---------------------------------------------------------------------------
# 导航导轨按钮（图标 + 文字 + 可选徽标）
# ---------------------------------------------------------------------------
class NavButton(QToolButton):
    def __init__(self, icon: str, label: str, parent=None):
        super().__init__(parent)
        self.setObjectName("nav")
        self._icon = icon
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.setText(label)
        self.setIconSize(QSize(22, 22))
        self.setFixedSize(100, 40)
        self._badge = 0
        self._theme = "light"

    def set_theme(self, theme: str):
        self._theme = theme
        self._recolor()

    def _recolor(self):
        p = palette(self._theme)
        color = p["PRIMARY"] if self.isChecked() else p["TEXT_2"]
        set_tool_icon(self, self._icon, color, 22)

    def set_badge(self, n: int):
        self._badge = int(n)
        self.update()

    def paintEvent(self, e):
        super().paintEvent(e)
        if self._badge > 0:
            q = QPainter(self)
            q.setRenderHint(QPainter.Antialiasing, True)
            p = palette(self._theme)
            txt = str(self._badge) if self._badge < 100 else "99+"
            f = make_font(FONT_BADGE, W_SEMI)
            f.setWeight(QFont.DemiBold)
            q.setFont(f)
            fm = QFontMetrics(f)
            w = max(16, fm.horizontalAdvance(txt) + 10)
            x = self.width() - w - 8
            q.setBrush(QBrush(QColor(p["BADGE"])))
            q.setPen(Qt.NoPen)
            q.drawRoundedRect(QRectF(x, 6, w, 16), 8, 8)
            q.setPen(QPen(QColor("#FFFFFF")))
            q.drawText(QRectF(x, 6, w, 16), Qt.AlignCenter, txt)
            q.end()


# ---------------------------------------------------------------------------
# Toast（主窗口内浮动提示）
# ---------------------------------------------------------------------------
class Toast(QLabel):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("toast")
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self._on_click = None
        self.hide()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._fade_out)
        self._eff = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self._eff)
        self._anim = QPropertyAnimation(self._eff, b"opacity", self)
        self._anim.setDuration(160)
        self._anim.finished.connect(self._after_fade)

    def show_text(self, text: str, ms: int = 2400, on_click=None):
        """V4.9.4：on_click 不为空时 Toast 可点击（手型光标、常驻直到点击或超时），
        用于"网关请求信任"这类需要用户进一步操作的提示。"""
        self._on_click = on_click
        if on_click:
            self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
            self.setCursor(Qt.PointingHandCursor)
            ms = max(ms, 10000)
        else:
            self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self.unsetCursor()
        self.setText(text)
        self.adjustSize()
        host = self.parentWidget()
        if host:
            # V4.9.1：顶部居中，避免遮挡底部"正在传输"进度与取消按钮
            self.move((host.width() - self.width()) // 2, 14)
        self._anim.stop()
        self._eff.setOpacity(1.0)
        self.show()
        self.raise_()
        self._timer.start(ms)

    def _fade_out(self):
        self._anim.stop()
        self._anim.setStartValue(1.0)
        self._anim.setEndValue(0.0)
        self._anim.start()

    def _after_fade(self):
        if self._eff.opacity() < 0.05:
            self.hide()

    def dismiss(self):
        self._timer.stop()
        self._anim.stop()
        self.hide()

    def mousePressEvent(self, ev):
        cb = getattr(self, "_on_click", None)
        if cb and ev.button() == Qt.LeftButton:
            self._on_click = None
            self.dismiss()
            cb()
            ev.accept()
            return
        super().mousePressEvent(ev)


# ---------------------------------------------------------------------------
# 空状态
# ---------------------------------------------------------------------------
class EmptyState(QWidget):
    def __init__(self, icon: str, title: str, subtitle: str = "", parent=None):
        super().__init__(parent)
        self._icon = icon
        self._title = title
        self._sub = subtitle
        self._theme = "light"
        self.setMinimumHeight(160)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)

    def set_theme(self, theme: str):
        self._theme = theme
        self.update()

    def paintEvent(self, e):
        p = palette(self._theme)
        q = QPainter(self)
        q.setRenderHint(QPainter.Antialiasing, True)
        dpr = self.devicePixelRatioF() if self.screen() else 1.0
        pm = qt_icons.icon_pixmap(self._icon, p["TEXT_DISABLED"], 44, dpr)
        cx = self.width() / 2
        q.drawPixmap(int(cx - 22), int(self.height() / 2 - 54), pm)
        f1 = make_font(FONT_SECTION, W_SEMI)
        f1.setWeight(QFont.DemiBold)
        q.setFont(f1)
        q.setPen(QPen(QColor(p["TEXT_2"])))
        q.drawText(QRectF(0, self.height() / 2 + 2, self.width(), 22), Qt.AlignCenter, self._title)
        if self._sub:
            f2 = make_font(FONT_AUX)
            q.setFont(f2)
            q.setPen(QPen(QColor(p["TEXT_3"])))
            q.drawText(QRectF(0, self.height() / 2 + 26, self.width(), 20), Qt.AlignCenter, self._sub)
        q.end()


# ---------------------------------------------------------------------------
# 分隔线
# ---------------------------------------------------------------------------
def hline() -> QFrame:
    f = QFrame()
    f.setObjectName("divider")
    f.setFixedHeight(1)
    return f


# ---------------------------------------------------------------------------
# 设置行（标签 + 控件 + 说明）
# ---------------------------------------------------------------------------
class SettingRow(QWidget):
    def __init__(self, title: str, desc: str = "", parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 10, 0, 10)
        lay.setSpacing(16)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        t = QLabel(title)
        t.setStyleSheet(f"font-weight: {W_SEMI}; font-size: {FONT_BODY}px;")
        col.addWidget(t)
        if desc:
            d = QLabel(desc)
            d.setObjectName("muted")
            d.setWordWrap(True)
            col.addWidget(d)
        lay.addLayout(col, 1)
        self.body = QHBoxLayout()
        self.body.setSpacing(8)
        lay.addLayout(self.body)

    def add(self, w):
        """V4.9.9.1：QWidget 走 addWidget，嵌套 QLayout 走 addLayout。"""
        if w is None:
            return
        if hasattr(w, "addWidget"):
            self.body.addLayout(w)
        else:
            self.body.addWidget(w)
        return w


# ---------------------------------------------------------------------------
# 滚动区域（透明背景）
# ---------------------------------------------------------------------------
def scroll_area(widget: QWidget) -> QScrollArea:
    sa = QScrollArea()
    sa.viewport().setAutoFillBackground(False)  # V4.9.1 深色防白块
    sa.setWidgetResizable(True)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    sa.setFrameShape(QFrame.NoFrame)
    widget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
    sa.setWidget(widget)
    widget.setAutoFillBackground(False)  # V4.9.2 setWidget 默认置True会按旧palette填色
    return sa


def clear_layout(lay: QLayout):
    while lay.count():
        item = lay.takeAt(0)
        w = item.widget()
        if w is not None:
            w.setParent(None)
            w.deleteLater()
        else:
            sub = item.layout()
            if sub is not None:
                clear_layout(sub)


def elide(text: str, width: int, font: Optional[QFont] = None) -> str:
    fm = QFontMetrics(font or make_font(FONT_BASE))
    return fm.elidedText(text or "", Qt.ElideRight, max(10, width))


def fmt_time(ts: float) -> str:
    if not ts:
        return ""
    t = time.localtime(ts)
    now = time.time()
    if now - ts < 86400 and time.strftime("%Y-%m-%d", t) == time.strftime("%Y-%m-%d"):
        return time.strftime("%H:%M", t)
    if now - ts < 86400 * 7:
        return ["周一", "周二", "周三", "周四", "周五", "周六", "周日"][t.tm_wday]
    return time.strftime("%m/%d", t)


# ---------------------------------------------------------------------------
# V4.13.3 统一组件：页面标题 / 卡片 / 分组标题 / 状态点
# 以前每个页面自己造 qrcard / webcard / reqcard / sechdr / sessrow，
# 29 个一次性 objectName 背后都是没进样式体系的私有内联样式。
# ---------------------------------------------------------------------------
class PageHeader(QWidget):
    """统一的页面标题区（h1 + 副标题 + 右侧操作），高度由 HEADER_H 定。"""

    def __init__(self, title: str, subtitle: str = "", actions=None, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(PAGE_PAD_H, 0, PAGE_PAD_H, 0)
        lay.setSpacing(SP_2)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        t = QLabel(title)
        t.setObjectName("h1")
        col.addWidget(t)
        if subtitle:
            st = QLabel(subtitle)
            st.setObjectName("muted")
            col.addWidget(st)
        lay.addLayout(col, 1)
        for a in (actions or []):
            if a is not None:
                lay.addWidget(a, 0, Qt.AlignRight)


class SectionHeader(QWidget):
    """卡片内的分组标题。替代 sechdr / sec_title / sec_badge 那套自绘。"""

    def __init__(self, title: str, desc: str = "", action=None, parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP_2)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(0)
        t = QLabel(title)
        t.setObjectName("h2")
        col.addWidget(t)
        if desc:
            d = QLabel(desc)
            d.setObjectName("muted")
            d.setWordWrap(True)
            col.addWidget(d)
        lay.addLayout(col, 1)
        if action is not None:
            lay.addWidget(action, 0, Qt.AlignRight)


class Card(QFrame):
    """统一卡片容器。所有面板都用它，不再裸 QFrame + 一次性 objectName。"""

    def __init__(self, title: str = "", subtitle: str = "", parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SP_4, SP_3, SP_4, SP_3)
        lay.setSpacing(SP_2)
        if title:
            lay.addWidget(SectionHeader(title, subtitle))
        self._body = QVBoxLayout()
        self._body.setContentsMargins(0, 0, 0, 0)
        self._body.setSpacing(SP_2)
        lay.addLayout(self._body, 1)

    def body(self) -> QVBoxLayout:
        return self._body

    def add(self, w, stretch: int = 0):
        if w is not None:
            self._body.addWidget(w, stretch)
        return w

    def add_layout(self, lay):
        if lay is not None:
            self._body.addLayout(lay)
        return lay


class StatusDot(QLabel):
    """在线状态点。此前 devices 页用内联三元着色写死 #16A34A / #D64545。"""

    def __init__(self, online: bool, text: str = "", parent=None):
        super().__init__(parent)
        self.set_online(online, text)

    def set_online(self, online: bool, text: str = ""):
        p = current_palette()
        color = p["SUCCESS"] if online else p["DANGER"]
        self.setStyleSheet(f"color: {color};")
        self.setText("●" + ((" " + text) if text else ""))
        self.setToolTip("在线" if online else "离线")


# ---------------------------------------------------------------------------
# V4.14 新增：自适应换行网格 / 信息徽标 / 统计胶囊
# ---------------------------------------------------------------------------
class FlowLayout(QLayout):
    """自适应换行网格：按最小卡宽自动决定列数，窄窗口折行、绝不出现横向滚动条。

    高度随宽度变化（heightForWidth），行内卡片等宽拉伸、等高对齐。
    用于设备卡片等「一行 N 张、窗口变窄自动换行」的场景。
    """

    def __init__(self, parent=None, hspace: int = 10, vspace: int = 10,
                 min_item_w: int = 260, uniform: bool = True):
        super().__init__(parent)
        self._items: list = []
        self._hs, self._vs = hspace, vspace
        self._min_w = min_item_w
        # uniform=True：行内等宽拉伸（卡片网格）
        # uniform=False：按各自 sizeHint 宽左对齐排布、放不下自动换行（角标行）
        self._uniform = uniform
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        # 进程退出 / 宿主析构后 C++ 侧已销毁，返回 None 而不是抛异常
        # （否则 Qt atexit 会打印 "QLayout::itemAt returned a result with an exception set"）
        it = self._items[i] if 0 <= i < len(self._items) else None
        try:
            import shiboken6
            if it is not None and shiboken6.isValid(it):
                return it
        except Exception:
            return it
        return None

    def takeAt(self, i):
        if 0 <= i < len(self._items):
            return self._items.pop(i)
        return None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._do(QRect(0, 0, width, 0), True)

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._do(rect, False)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        size = QSize()
        for it in self._items:
            size = size.expandedTo(it.minimumSize())
        m = self.contentsMargins()
        size += QSize(m.left() + m.right(), m.top() + m.bottom())
        return size

    def _do(self, rect, test_only: bool) -> int:
        m = self.contentsMargins()
        x0 = rect.x() + m.left()
        avail = rect.right() - m.right() - x0
        if avail <= 0 or not self._items:
            return 0
        y = rect.y() + m.top()
        if self._uniform:
            cols = max(1, int((avail + self._hs) // (self._min_w + self._hs)))
            cols = min(cols, len(self._items))
            cell_w = (avail - self._hs * (cols - 1)) / cols
            i, n = 0, len(self._items)
            while i < n:
                row = self._items[i:i + cols]
                hmax = 0
                for k, it in enumerate(row):
                    hh = max(it.sizeHint().height(), it.minimumSize().height())
                    hmax = max(hmax, hh)
                    if not test_only:
                        it.setGeometry(QRect(int(x0 + k * (cell_w + self._hs)), int(y),
                                             int(cell_w), hh))
                y += hmax
                i += cols
                if i < n:
                    y += self._vs      # 仅在还有下一行时加行间距（否则高度多算一格）
        else:
            # 自然宽左对齐 + 超宽换行（角标 / 标签行专用）
            x = x0
            row_h = 0
            for it in self._items:
                w = max(it.sizeHint().width(), it.minimumSize().width())
                h = max(it.sizeHint().height(), it.minimumSize().height())
                if x > x0 and x + w > x0 + avail:
                    x = x0
                    y += row_h + self._vs
                    row_h = 0
                if not test_only:
                    it.setGeometry(QRect(int(x), int(y), int(w), h))
                x += w + self._hs
                row_h = max(row_h, h)
            y += row_h
        return int(y - rect.y() - m.top() + m.bottom())

def chip(text: str, kind: str = "muted") -> QLabel:
    """小信息徽标（系统/版本/状态标签）。kind: muted/info/ok/warn/danger。"""
    lb = QLabel(text)
    lb.setObjectName(f"chip_{kind}")
    return lb


class StatChip(QFrame):
    """统计胶囊：色点 + 标签 + 数字，可整体点击（跳转/展开/筛选）。

    注意：不能用 QPushButton 承载子布局——QPushButton 的 sizeHint 由样式按
    文本计算，内嵌 QLabels 时宽度会塌成 34px（文字被裁）。改 QFrame +
    ClickableFrame 同款 clicked 信号，尺寸由布局正确推导。
    """

    clicked = Signal()

    def __init__(self, label: str, count: int = 0, dot: str = "info", parent=None):
        super().__init__(parent)
        self.setObjectName("statchip")
        self.setAttribute(Qt.WA_Hover, True)   # 启用 :hover 样式
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 4, 12, 4)
        lay.setSpacing(6)
        self._dot = QLabel("●")
        self._dot.setObjectName(f"statchip_dot_{dot}")
        self._lb = QLabel(label)
        self._lb.setObjectName("statchip_text")
        self._num = QLabel(str(count))
        self._num.setObjectName("statchip_num")
        lay.addWidget(self._dot)
        lay.addWidget(self._lb)
        lay.addWidget(self._num)

    def set_count(self, n: int):
        self._num.setText(str(n))

    def mouseReleaseEvent(self, e):
        if e.button() == Qt.LeftButton and self.rect().contains(e.pos()):
            self.clicked.emit()
        super().mouseReleaseEvent(e)


class ErrorState(QWidget):
    """统一异常态：图标 + 标题 + 原因 + 重试入口（与 EmptyState 同族视觉）。

    此前异常提示散落在各处裸 QLabel，字号/颜色/间距都不一致。
    """

    def __init__(self, title: str, desc: str = "", retry_cb=None,
                 retry_text: str = "重试", icon: str = "info", parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(SP_4, SP_6, SP_4, SP_6)
        v.setSpacing(SP_2)
        self._icon_name = icon
        self.ic = QLabel()
        self.ic.setAlignment(Qt.AlignCenter)
        v.addWidget(self.ic)
        self.t = QLabel(title)
        self.t.setObjectName("h2")
        self.t.setAlignment(Qt.AlignCenter)
        self.t.setWordWrap(True)
        v.addWidget(self.t)
        self.d = QLabel(desc)
        self.d.setObjectName("muted")
        self.d.setAlignment(Qt.AlignCenter)
        self.d.setWordWrap(True)
        self.d.setVisible(bool(desc))
        v.addWidget(self.d)
        self.retry = None
        if retry_cb is not None:
            self.retry = button(retry_text, "primary", fixed_width=110)
            self.retry.clicked.connect(retry_cb)
            row = QHBoxLayout()
            row.addStretch(1)
            row.addWidget(self.retry)
            row.addStretch(1)
            v.addLayout(row)
        v.addStretch(1)
        self._paint_icon()

    def set_error(self, title: str, desc: str = ""):
        self.t.setText(title)
        self.d.setText(desc)
        self.d.setVisible(bool(desc))

    def _paint_icon(self):
        import qt_icons
        p = current_palette()
        dpr = self.devicePixelRatioF() if self.screen() else 1.0
        self.ic.setPixmap(qt_icons.icon_pixmap(self._icon_name, p["WARNING"], 30, dpr))

    def showEvent(self, e):
        super().showEvent(e)
        self._paint_icon()

