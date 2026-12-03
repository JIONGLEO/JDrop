# -*- coding: utf-8 -*-
"""logo —— V4.9.9 官方品牌 Qt 原生加载（GUI 运行时零 PIL 依赖）。

三级降级，保证任何资源缺失/损坏都不影响启动：
1. QPixmap.loadFromData 官方 PNG（Qt 自带 PNG 解码器，与 PIL 无关）；
2. QSvgRenderer 渲染设计母版 master.svg（QtSvg）；
3. 纯绘制兜底（主题蓝圆角 + 白色 J→ 双箭头几何）。

官方资产（resources/brand/）：master.svg 设计母版、JDrop_Logo_V2.png 官方栅格
1024、JDrop_Logo_V2.ico 官方 ICO（16..256）、brand_png_b64（内嵌 PNG 兜底）。
"""
from __future__ import annotations

import base64
from pathlib import Path

from PySide6.QtCore import QByteArray, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPixmap

_DIR_CANDS = []
try:
    _here = Path(__file__).resolve().parent
    _DIR_CANDS = [_here / "resources" / "brand", _here.parent / "resources" / "brand"]
except Exception:
    pass


def _brand_bytes(name: str) -> bytes:
    """读取打包/源码目录下的官方品牌文件；失败返回空。"""
    for d in _DIR_CANDS:
        try:
            p = d / name
            if p.is_file():
                return p.read_bytes()
        except OSError:
            pass
    return b""


def _png_bytes() -> bytes:
    """官方栅格 PNG 字节：磁盘优先，内嵌 b64 兜底（打包由 spec hiddenimports 保证）。"""
    data = _brand_bytes("JDrop_Logo_V2.png")
    if data[:8] == bytes.fromhex("89504e47"):
        return data
    try:
        from brand_png_b64 import PNG_B64
        raw = base64.b64decode(PNG_B64)
        if raw[:8] == bytes.fromhex("89504e47"):
            return raw
    except Exception:
        pass
    return b""


def _svg_bytes() -> bytes:
    return _brand_bytes("master.svg")


def _fallback_pixmap(size: int) -> QPixmap:
    """纯绘制兜底：主题蓝圆角 + 白色 J 与双向箭头（官方 Logo 几何近似）。"""
    pm = QPixmap(size, size)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#2159D9"))
    p.drawRoundedRect(QRectF(size * .03, size * .03, size * .94, size * .94),
                      size * .22, size * .22)
    p.setBrush(QColor("#FFFFFF"))
    u = size / 512.0
    # J：顶横 + 右竖 + 底部圆钩
    p.drawRoundedRect(QRectF(104 * u, 139 * u, 142 * u, 51 * u), 10 * u, 10 * u)
    p.drawRect(QRectF(194 * u, 139 * u, 52 * u, 160 * u))
    p.drawRoundedRect(QRectF(80 * u, 246 * u, 166 * u, 140 * u), 70 * u, 70 * u)
    p.drawRect(QRectF(132 * u, 246 * u, 62 * u, 94 * u))
    # 双向箭头：上（右向）与下（左向）
    arrow_w, arrow_h = 160 * u, 40 * u
    p.drawRect(QRectF(288 * u, 146 * u, arrow_w, arrow_h))
    p.drawPolygon([QPointF(448 * u, 106 * u), QPointF(352 * u, 166 * u),
                   QPointF(448 * u, 226 * u)])
    p.drawRect(QRectF(288 * u, 289 * u, arrow_w, arrow_h))
    p.drawPolygon([QPointF(288 * u, 249 * u), QPointF(384 * u, 309 * u),
                   QPointF(288 * u, 369 * u)])
    p.end()
    return pm


def logo_pixmap(size: int, dpr: float = 1.0) -> QPixmap:
    """官方品牌 QPixmap（多级降级，绝不抛异常）。"""
    size = max(1, int(size * max(0.1, dpr)))
    # 1) Qt 原生解码官方 PNG
    data = _png_bytes()
    if data:
        pm = QPixmap()
        if pm.loadFromData(QByteArray(data)):
            out = pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            out.setDevicePixelRatio(dpr)
            return out
    # 2) QSvgRenderer 渲染设计母版
    svg = _svg_bytes()
    if svg:
        try:
            from PySide6.QtSvg import QSvgRenderer
            r = QSvgRenderer(QByteArray(svg))
            if r.isValid():
                pm = QPixmap(size, size)
                pm.fill(Qt.transparent)
                p = QPainter(pm)
                p.setRenderHint(QPainter.Antialiasing, True)
                r.render(p, QRectF(0, 0, size, size))
                p.end()
                out = pm.scaled(size, size, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                out.setDevicePixelRatio(dpr)
                return out
        except Exception:
            pass
    # 3) 纯绘制兜底
    out = _fallback_pixmap(size)
    out.setDevicePixelRatio(dpr)
    return out
