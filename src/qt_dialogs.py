# -*- coding: utf-8 -*-
"""qt_dialogs —— V4.8.0 统一对话框。

- ChangelogDialog：更新日志（版本粗体 + 当前徽标 + 日期 + 条目 + 分隔线），数据来自 lan_core.CHANGELOG
- confirm()：统一确认框（替代 QMessageBox 默认样式）
- input_text()：统一单行输入框
署名：小囧同学
"""
from __future__ import annotations

import html

from PySide6.QtCore import Qt, QSize, QRectF
from PySide6.QtGui import QIcon, QFont, QPainter, QColor, QBrush, QPen
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QTextBrowser,
                               QLineEdit, QDialogButtonBox, QScrollArea, QWidget, QFrame,
                               QSizePolicy)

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
        self.resize(660, 600)
        self.setMinimumSize(480, 380)
        self.setWindowIcon(QIcon(app_logo_pixmap(64, self.devicePixelRatioF())))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)
        t = QLabel("更新日志")
        t.setObjectName("h1")
        lay.addWidget(t)
        self.sub = QLabel(f"当前版本 {APP_VERSION} · 从 V1.0 到现在的全部迭代")
        self.sub.setObjectName("muted")
        lay.addWidget(self.sub)
        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(False)
        self.view.setFrameShape(QFrame.NoFrame)
        lay.addWidget(self.view, 1)
        row = QHBoxLayout()
        row.addStretch(1)
        b = button("关闭", "default", fixed_width=96)
        b.clicked.connect(self.close)
        row.addWidget(b)
        lay.addLayout(row)
        self.set_theme(theme)

    def set_theme(self, theme: str):
        self._theme = theme
        p = palette(theme)
        self.setStyleSheet(f"QDialog#changelog {{ background: {p['BG']}; }}")
        self.view.setStyleSheet(
            f"QTextBrowser {{ background: {p['CARD']}; color: {p['TEXT']}; "
            f"border: 1px solid {p['BORDER']}; border-radius: 10px; padding: 14px; }}")
        self.view.setHtml(self._html(p))

    def _html(self, p: dict) -> str:
        """V4.9.7 重设计：卡片式版本块 + 左侧时间线圆点；条目按前缀分类着色
        （修复=橙、新增/优化=绿、双平台/其他=主题蓝），阅读层级更清晰。"""
        parts = [
            f'<style>hr {{ border:none;border-top:1px solid {p["DIVIDER"]}; }}</style>']
        n = len(core.CHANGELOG)
        for idx, (ver, date, items) in enumerate(core.CHANGELOG):
            first = idx == 0
            badge = (f'<span style="background:{p["PRIMARY"]};color:#ffffff;font-size:11px;'
                     f'font-weight:600;border-radius:4px;padding:1px 6px;margin-left:8px;">当前版本</span>'
                     if first else "")
            card_bg = p.get("CARD", "#FFFFFF") if first else p.get("CARD_ALT", p["CARD"])
            dot_color = p["PRIMARY"] if first else p["TEXT_3"]
            parts.append(
                f'<table style="margin-top:{0 if first else 14}px;" cellspacing="0" cellpadding="0"><tr>'
                # 时间线：圆点 + 竖线
                f'<td style="width:20px;vertical-align:top;padding-top:6px;">'
                f'<span style="display:inline-block;width:10px;height:10px;border-radius:5px;'
                f'background:{dot_color};"></span></td>'
                f'<td style="padding-left:6px;">'
                f'<div style="background:{card_bg};border:1px solid {p["BORDER"]};'
                f'border-radius:10px;padding:12px 14px;">'
                f'<p style="margin:0;">'
                f'<span style="font-size:17px;font-weight:700;color:{p["PRIMARY"]};">{html.escape(ver)}</span>'
                f'<span style="color:{p["TEXT_2"]};font-size:12px;margin-left:10px;">{html.escape(date)}</span>'
                f'{badge}</p>')
            for line in items:
                color = p["PRIMARY"]
                for pre, c in (("修复", p["WARNING"]), ("优化", p["SUCCESS"]),
                               ("新增", p["SUCCESS"])):
                    if line.startswith(pre):
                        color = c
                        break
                parts.append(
                    f'<p style="margin:6px 0 0 0;color:{p["TEXT"]};font-size:13px;line-height:1.5;">'
                    f'<span style="color:{color};font-weight:700;">●</span>&nbsp;&nbsp;'
                    f'{html.escape(line)}</p>')
            parts.append("</div></td></tr></table>")
        return "".join(parts)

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
    row = QHBoxLayout()
    row.addStretch(1)
    cancel = button("取消", "ghost", fixed_width=84)
    ok = button("确定", "primary", fixed_width=84)
    row.addWidget(cancel)
    row.addWidget(ok)
    lay.addLayout(row)
    cancel.clicked.connect(dlg.reject)
    ok.clicked.connect(dlg.accept)
    edit.returnPressed.connect(dlg.accept)
    edit.setFocus()
    ok_flag = (dlg.exec() == QDialog.Accepted)
    return edit.text(), ok_flag
