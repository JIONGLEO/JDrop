# -*- coding: utf-8 -*-
"""qt_icons —— V4.8.0 统一 SVG 矢量图标系统。

设计规范：
- 24×24 网格、2px 圆头线性（stroke），与微信 PC / 飞书的线性图标语言一致；
- 颜色通过 currentColor 注入，按主题色板实时渲染；
- 按 (name, color, size, dpr) 缓存 QPixmap，避免重复光栅化；
- 不依赖任何外部 svg 文件，所有图形内联，打包零资源开销。
署名：小囧同学
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QRectF, QSize
from PySide6.QtGui import QPixmap, QPainter, QColor, QImage, QPainterPath
from PySide6.QtSvg import QSvgRenderer

# ---------------------------------------------------------------------------
# 图标库（path d 值；stroke 线性图标；部分为 fill）
# ---------------------------------------------------------------------------
_SVG_STROKE = {
    "chat": '<path d="M4 6.5A2.5 2.5 0 0 1 6.5 4h11A2.5 2.5 0 0 1 20 6.5v7a2.5 2.5 0 0 1-2.5 2.5H10l-4.2 3.4c-.5.4-1.3 0-1.3-.7V16H6.5A2.5 2.5 0 0 1 4 13.5v-7z"/>',
    "qr": '<rect x="4" y="4" width="6" height="6" rx="1"/><rect x="14" y="4" width="6" height="6" rx="1"/><rect x="4" y="14" width="6" height="6" rx="1"/><path d="M14 14h2.5v2.5H14zM17.5 17.5H20V20h-2.5zM14 19h1.5M19 14h1"/>',
    "phone": '<rect x="7" y="3" width="10" height="18" rx="2.5"/><path d="M10.5 5.5h3"/><circle cx="12" cy="17.8" r=".9" fill="currentColor" stroke="none"/>',
    "folder": '<path d="M3.5 7.5A2 2 0 0 1 5.5 5.5h4l2 2.2h7a2 2 0 0 1 2 2v7.3a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2V7.5z"/>',
    "settings": '<circle cx="12" cy="12" r="3.2"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1.1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1.1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9a1.7 1.7 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>',
    "file": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5z"/><path d="M14 3v5h5"/>',
    "send": '<path d="M4 12l16-7-5 16-3.5-6.5L4 12z"/>',
    "emoji": '<circle cx="12" cy="12" r="8.5"/><path d="M8.5 14.5a4.5 4.5 0 0 0 7 0"/><circle cx="9" cy="10" r=".8" fill="currentColor" stroke="none"/><circle cx="15" cy="10" r=".8" fill="currentColor" stroke="none"/>',
    "paperclip": '<path d="M20 11.5l-8.2 8.2a5 5 0 0 1-7-7l8.5-8.5a3.3 3.3 0 0 1 4.7 4.7L9.5 17.4a1.7 1.7 0 0 1-2.4-2.4l7.6-7.6"/>',
    "search": '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>',
    "more": '<circle cx="6" cy="12" r="1.3" fill="currentColor" stroke="none"/><circle cx="12" cy="12" r="1.3" fill="currentColor" stroke="none"/><circle cx="18" cy="12" r="1.3" fill="currentColor" stroke="none"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "close": '<path d="M6 6l12 12M18 6L6 18"/>',
    "pause": '<path d="M9 6v12M15 6v12"/>',
    "play": '<path d="M8 5.5v13l10-6.5-10-6.5z"/>',
    "refresh": '<path d="M20 11a8 8 0 0 0-14.5-4.5L4 8"/><path d="M4 4v4h4"/><path d="M4 13a8 8 0 0 0 14.5 4.5L20 16"/><path d="M20 20v-4h-4"/>',
    "folder-open": '<path d="M3.5 7.5A2 2 0 0 1 5.5 5.5h4l2 2.2h7a2 2 0 0 1 2 2v1H3.5v-3.2z"/><path d="M3.5 10.7h17l-1.6 7a2 2 0 0 1-2 1.6H5.6a2 2 0 0 1-2-1.6l-.1-7z"/>',
    "copy": '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/>',
    "recall": '<path d="M4 12a8 8 0 1 0 2.5-5.8"/><path d="M4 4v5h5"/><path d="M12 8v4l3 2"/>',
    "retry": '<path d="M20 11a8 8 0 0 0-14.5-4.5L4 8"/><path d="M4 4v4h4"/><path d="M4 13a8 8 0 0 0 14.5 4.5L20 16"/><path d="M20 20v-4h-4"/>',
    "download": '<path d="M12 4v11"/><path d="M7.5 11.5L12 16l4.5-4.5"/><path d="M4 19h16"/>',
    "upload": '<path d="M12 16V5"/><path d="M7.5 9.5L12 5l4.5 4.5"/><path d="M4 19h16"/>',
    "warning": '<path d="M12 4l9 16H3L12 4z"/><path d="M12 10v4.5"/><circle cx="12" cy="17.2" r=".8" fill="currentColor" stroke="none"/>',
    "info": '<circle cx="12" cy="12" r="8.5"/><path d="M12 11v5.5"/><circle cx="12" cy="8" r=".9" fill="currentColor" stroke="none"/>',
    "pc": '<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M9 21h6M12 17v4"/>',
    "wifi": '<path d="M3 9.5a13 13 0 0 1 18 0"/><path d="M6.5 13a8.5 8.5 0 0 1 11 0"/><path d="M9.8 16.3a4 4 0 0 1 4.4 0"/><circle cx="12" cy="19.3" r="1" fill="currentColor" stroke="none"/>',
    "bell": '<path d="M6 16V11a6 6 0 0 1 12 0v5l1.5 2h-15L6 16z"/><path d="M10 21a2 2 0 0 0 4 0"/>',
    "brush": '<path d="M4 20l3.5-1 10.8-10.8a2.3 2.3 0 0 0-3.3-3.3L4.2 15.7 3.5 19.2 4 20z"/><path d="M14 6l3.5 3.5"/>',
    "history": '<path d="M4 12a8 8 0 1 0 2.5-5.8"/><path d="M4 4v5h5"/><path d="M12 8v4l3 2"/>',
    "user": '<circle cx="12" cy="8.5" r="3.8"/><path d="M4.5 20a7.5 7.5 0 0 1 15 0"/>',
    "trash": '<path d="M5 7h14"/><path d="M9 7V5a1.5 1.5 0 0 1 1.5-1.5h3A1.5 1.5 0 0 1 15 5v2"/><path d="M6.5 7l.8 12a2 2 0 0 0 2 1.8h5.4a2 2 0 0 0 2-1.8l.8-12"/>',
    "edit": '<path d="M4 20l3.5-1 10.8-10.8a2.3 2.3 0 0 0-3.3-3.3L4.2 15.7 3.5 19.2 4 20z"/>',
    "link": '<path d="M10 14a4 4 0 0 0 5.7 0l3-3a4 4 0 0 0-5.7-5.7l-1 1"/><path d="M14 10a4 4 0 0 0-5.7 0l-3 3a4 4 0 0 0 5.7 5.7l1-1"/>',
    "shield": '<path d="M12 3l8 3v6c0 5-3.5 8.5-8 9.5C7.5 20.5 4 17 4 12V6l8-3z"/><path d="M9 12l2 2 4-4"/>',
    "cpu": '<rect x="6" y="6" width="12" height="12" rx="2"/><rect x="9.5" y="9.5" width="5" height="5" rx="1"/><path d="M9 3v3M15 3v3M9 18v3M15 18v3M3 9h3M3 15h3M18 9h3M18 15h3"/>',
    "image": '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/><circle cx="9" cy="10" r="1.6"/><path d="M20 16l-4.5-4.5-8 8"/>',
    "video": '<rect x="3.5" y="5.5" width="13" height="13" rx="2"/><path d="M16.5 10l4-2.5v9l-4-2.5"/>',
    "music": '<path d="M9 18V6l10-2v12"/><circle cx="6.8" cy="18" r="2.2"/><circle cx="16.8" cy="16" r="2.2"/>',
    "zip": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5z"/><path d="M12 6v2M12 10v2M12 14v2"/>',
    "doc": '<path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8l-5-5z"/><path d="M9 13h6M9 17h6"/>',
    "arrow-right": '<path d="M5 12h14"/><path d="M13 6l6 6-6 6"/>',
    "pin": '<path d="M12 21s-6-5.3-6-10.5a6 6 0 0 1 12 0C18 15.7 12 21 12 21z"/><circle cx="12" cy="10.5" r="2.2"/>',
}
_SVG_FILL = {
    "dot": '<circle cx="12" cy="12" r="6"/>',
    "play-fill": '<path d="M8 5.5v13l10-6.5-10-6.5z"/>',
}

_CACHE: dict = {}


def _svg(name: str, color: str) -> str:
    stroke = _SVG_STROKE.get(name)
    if stroke is not None:
        return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" '
                f'fill="none" stroke="{color}" stroke-width="1.9" stroke-linecap="round" '
                f'stroke-linejoin="round">{stroke}</svg>')
    fill = _SVG_FILL.get(name)
    if fill is None:
        raise KeyError(f"unknown icon: {name}")
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" width="24" height="24" '
            f'fill="{color}">{fill}</svg>')


def icon_pixmap(name: str, color: str, size: int = 20, dpr: float = 1.0) -> QPixmap:
    """光栅化 SVG 图标，按 (name,color,size,dpr) 缓存。返回 QPixmap 已设 devicePixelRatio。"""
    color = QColor(color).name()
    dpr = max(1.0, float(dpr))
    key = (name, color, int(size), round(dpr, 2))
    pm = _CACHE.get(key)
    if pm is not None:
        return pm
    px = int(round(size * dpr))
    renderer = QSvgRenderer(_svg(name, color).encode("utf-8"))
    img = QImage(px, px, QImage.Format_ARGB32_Premultiplied)
    img.fill(0)
    painter = QPainter(img)
    painter.setRenderHint(QPainter.Antialiasing, True)
    painter.setRenderHint(QPainter.SmoothPixmapTransform, True)
    renderer.render(painter, QRectF(0, 0, px, px))
    painter.end()
    pm = QPixmap.fromImage(img)
    pm.setDevicePixelRatio(dpr)
    _CACHE[key] = pm
    return pm


def clear_cache():
    _CACHE.clear()


def icon_names():
    return sorted(set(_SVG_STROKE) | set(_SVG_FILL))


def file_icon_name(name: str) -> str:
    """按扩展名选择文件类型图标（线性风格）。"""
    ext = (name.rsplit(".", 1)[-1] if "." in name else "").lower()
    if ext in ("png", "jpg", "jpeg", "gif", "bmp", "webp", "svg", "ico", "heic"):
        return "image"
    if ext in ("mp4", "mov", "avi", "mkv", "wmv", "flv", "webm", "m4v"):
        return "video"
    if ext in ("mp3", "wav", "flac", "aac", "ogg", "m4a", "wma"):
        return "music"
    if ext in ("zip", "rar", "7z", "tar", "gz", "bz2", "xz"):
        return "zip"
    if ext in ("doc", "docx", "pdf", "txt", "md", "ppt", "pptx", "xls", "xlsx", "csv", "rtf"):
        return "doc"
    return "file"


__all__ = ["icon_pixmap", "clear_cache", "icon_names", "file_icon_name", "QSize"]
