# -*- coding: utf-8 -*-
"""qt_dialogs —— V4.8.0 统一对话框。

- ChangelogDialog：V4.9.9 重设计——真实 Widget 版本卡片（时间线圆点 + 卡片 +
  条目分类着色），非 QTextBrowser 富文本（不再有"蓝底复制文本"观感）；
  主题切换仅刷新配色、滚动位置保留；提供"复制全部"。
- confirm() / input_text()：统一确认 / 输入框。
署名：小囧同学
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QSize, QRectF
from PySide6.QtGui import QIcon, QFont, QPainter, QColor, QBrush, QPen, QGuiApplication
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QTextBrowser,
                               QLineEdit, QDialogButtonBox, QScrollArea, QWidget, QFrame,
                               QSizePolicy, QGridLayout)

import qt_theme
from qt_theme import palette
from qt_widgets import button, app_logo_pixmap, hline
import lan_core as core
from lan_core import APP_NAME, APP_VERSION


class ChangelogDialog(QDialog):
    def __init__(self, theme: str, parent=None):
        super().__init__(parent)
        self.setObjectName("changelog")
        self._theme = theme
        self.setWindowTitle(f"更新日志 · {APP_NAME}")
        self.resize(680, 620)
        self.setMinimumSize(480, 380)
        self.setWindowIcon(QIcon(app_logo_pixmap(64, self.devicePixelRatioF())))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)
        head = QHBoxLayout()
        t = QLabel("更新日志")
        t.setObjectName("h1")
        head.addWidget(t)
        head.addStretch(1)
        self.copy_btn = button("复制全部", "soft", icon="copy", fixed_width=104)
        self.copy_btn.clicked.connect(self._copy_all)
        head.addWidget(self.copy_btn)
        lay.addLayout(head)
        self.sub = QLabel(f"当前版本 {APP_VERSION} · 从 V1.0 到现在的全部迭代")
        self.sub.setObjectName("muted")
        lay.addWidget(self.sub)
        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.NoFrame)
        # V4.13.4：日志条目自动换行——禁用横向滚动条（此前长条目把卡片撑宽，
        # 出现左右滚动条，用户需左右滑动才能读完）
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(2, 0, 10, 0)
        self.body_lay.setSpacing(14)
        self.area.setWidget(self.body)
        lay.addWidget(self.area, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        b = button("关闭", "default", fixed_width=96)
        b.clicked.connect(self.close)
        row.addWidget(b)
        lay.addLayout(row)
        self._cards: list = []
        self._ver_labels: list = []
        self._date_labels: list = []
        self._item_labels: list = []
        self._card_frames: list = []
        self._dots: list = []
        self._lines: list = []
        self._build_cards()
        self.set_theme(theme)

    # ---------------- 构建 ----------------
    def _dot(self, color: str) -> QLabel:
        d = QLabel()
        d.setFixedSize(12, 12)
        d.setStyleSheet(f"background: {color}; border-radius: 6px;")
        return d

    def _line(self, color: str) -> QFrame:
        f = QFrame()
        f.setFixedWidth(2)
        f.setStyleSheet(f"background: {color};")
        return f

    def _build_cards(self):
        p = palette(self._theme)
        n = len(core.CHANGELOG)
        for idx, (ver, date, items) in enumerate(core.CHANGELOG):
            row = QGridLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setHorizontalSpacing(10)
            dot_color = p["PRIMARY"] if idx == 0 else p["TEXT_3"]
            col0 = QVBoxLayout()
            col0.setSpacing(0)
            dot = self._dot(dot_color)
            self._dots.append(dot)
            col0.addWidget(dot, 0, Qt.AlignHCenter)
            if idx != n - 1:
                ln = self._line(p["DIVIDER"])
                ln.setMinimumHeight(1)
                self._lines.append(ln)
                col0.addWidget(ln, 1)
            row.addLayout(col0, 0, 0)

            cardw = QFrame()
            cardw.setObjectName("clcard")
            cl = QVBoxLayout(cardw)
            cl.setContentsMargins(16, 12, 16, 12)
            cl.setSpacing(6)
            headw = QHBoxLayout()
            v = QLabel(ver)
            self._ver_labels.append(v)
            headw.addWidget(v)
            dt = QLabel(date)
            self._date_labels.append(dt)
            headw.addWidget(dt)
            if idx == 0:
                headw.addWidget(self._badge())
            headw.addStretch(1)
            cl.addLayout(headw)
            for line in items:
                lb = self._item(line)
                self._item_labels.append(lb)
                cl.addWidget(lb)
            row.addWidget(cardw, 0, 1)

            wrap = QWidget()
            wrap.setLayout(row)
            self.body_lay.addWidget(wrap)
            self._card_frames.append(cardw)
        self.body_lay.addStretch(1)

    def _badge(self) -> QLabel:
        return QLabel("当前版本")   # 样式由 set_theme 统一刷新

    def _item(self, line: str) -> QLabel:
        lb = QLabel(f"● {line}")   # 样式由 set_theme 统一刷新
        lb.setWordWrap(True)       # V4.13.4：长条目自动换行，纵向滚动阅读
        return lb

    def _copy_all(self):
        lines = []
        for ver, date, items in core.CHANGELOG:
            lines.append(f"{ver} ({date})")
            lines.extend(f"  · {i}" for i in items)
        QGuiApplication.clipboard().setText("\n".join(lines))
        self.copy_btn.setText("已复制")

    # ---------------- 主题 ----------------
    def set_theme(self, theme: str):
        """仅刷新配色令牌，不重建卡片（滚动位置保留）。"""
        self._theme = theme
        p = palette(theme)
        self.setStyleSheet(f"QDialog#changelog {{ background: {p['BG']}; }}")
        for i, (ver, date, items) in enumerate(core.CHANGELOG):
            first = i == 0
            self._dots[i].setStyleSheet(
                f"background: {p['PRIMARY'] if first else p['TEXT_3']}; border-radius: 6px;")
            if i < len(self._lines):
                self._lines[i].setStyleSheet(f"background: {p['DIVIDER']};")
            self._card_frames[i].setStyleSheet(
                f"QFrame#clcard {{ background: {p['CARD']}; border: 1px solid {p['BORDER']}; "
                f"border-radius: 10px; }}")
            self._ver_labels[i].setStyleSheet(
                f"font-size: 17px; font-weight: 700; color: {p['PRIMARY']};")
            self._date_labels[i].setStyleSheet(
                f"color: {p['TEXT_2']}; font-size: 12px;")
        for lb in self._item_labels:
            line = lb.text()[2:]
            color = p["PRIMARY"]
            for pre, c in (("修复", p["WARNING"]), ("优化", p["SUCCESS"]),
                           ("新增", p["SUCCESS"])):
                if line.startswith(pre):
                    color = c
                    break
            lb.setStyleSheet(
                f"color: {p['TEXT']}; font-size: 13px; padding-left: 6px;")
            # 着色点单独画：直接重设整行（● 与文字同色系主色，正文保持 TEXT）
            lb.setText(f"● {line}")
        # 徽标（当前版本）
        for lb in self.body.findChildren(QLabel):
            if lb.text() == "当前版本":
                lb.setStyleSheet(
                    f"background: {p['PRIMARY']}; color: #FFFFFF; font-size: 11px; "
                    f"font-weight: 600; border-radius: 4px; padding: 2px 8px;")

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(e)

def confirm(parent, title: str, text: str, ok_text: str = "确定", cancel_text: str = "取消",
            danger: bool = False, theme: str = "light") -> bool:
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setModal(True)
    dlg.setFixedWidth(380)
    p = palette(theme)
    dlg.setStyleSheet(f"QDialog {{ background: {p['CARD']}; }}")
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(24, 22, 24, 18)
    lay.setSpacing(12)
    t = QLabel(title)
    t.setStyleSheet(f"font-size: 15px; font-weight: 600; color: {p['TEXT']};")
    lay.addWidget(t)
    b = QLabel(text)
    b.setWordWrap(True)
    b.setStyleSheet(f"color: {p['TEXT_2']}; font-size: 13px;")
    lay.addWidget(b)
    row = QHBoxLayout()
    row.addStretch(1)
    cancel = button(cancel_text, "ghost", fixed_width=84)
    ok = button(ok_text, "danger" if danger else "primary", fixed_width=84)
    row.addWidget(cancel)
    row.addWidget(ok)
    lay.addLayout(row)
    cancel.clicked.connect(dlg.reject)
    ok.clicked.connect(dlg.accept)
    return dlg.exec() == QDialog.Accepted


def input_text(parent, title: str, label: str, text: str = "", theme: str = "light") -> tuple[str, bool]:
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setModal(True)
    dlg.setFixedWidth(400)
    p = palette(theme)
    dlg.setStyleSheet(f"QDialog {{ background: {p['CARD']}; }}")
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(24, 22, 24, 18)
    lay.setSpacing(12)
    t = QLabel(title)
    t.setStyleSheet(f"font-size: 15px; font-weight: 600; color: {p['TEXT']};")
    lay.addWidget(t)
    if label:
        lb = QLabel(label)
        lb.setStyleSheet(f"color: {p['TEXT_2']}; font-size: 13px;")
        lay.addWidget(lb)
    edit = QLineEdit(text)
    edit.setFixedHeight(32)
    lay.addWidget(edit)
