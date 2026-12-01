# -*- coding: utf-8 -*-
"""qt_update_dialog —— V4.8.3 GitHub 更新弹窗。

状态流转：发现新版（说明 + 下载按钮）→ 下载中（进度）→ 校验完成（立即更新重启）。
便携/源码运行：提供 Release 下载页跳转，不做覆盖。
署名：小囧同学
"""
from __future__ import annotations

import html

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel,
                               QTextBrowser, QProgressBar, QFrame)

from qt_theme import palette
from qt_widgets import button, app_logo_pixmap
from qt_dialogs import confirm
import lan_core as core


class UpdateDialog(QDialog):
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.be = win.be
        self.setObjectName("updateDlg")
        self.setWindowTitle("发现新版本 · JDrop")
        self.resize(560, 480)
        self.setMinimumSize(460, 380)
        self.setWindowIcon(QIcon(app_logo_pixmap(64, self.devicePixelRatioF())))
        self._theme = "light"
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 18, 22, 16)
        lay.setSpacing(10)
        self.title = QLabel("发现新版本")
        self.title.setObjectName("h1")
        lay.addWidget(self.title)
        self.sub = QLabel()
        self.sub.setObjectName("muted")
        lay.addWidget(self.sub)
        self.notes = QTextBrowser()
        self.notes.setFrameShape(QFrame.NoFrame)
        self.notes.setOpenExternalLinks(False)
        lay.addWidget(self.notes, 1)
        self.bar = QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.hide()
        lay.addWidget(self.bar)
        row = QHBoxLayout()
        row.addStretch(1)
        self.later_btn = button("稍后", "ghost", fixed_width=88)
        self.later_btn.clicked.connect(self.close)
        row.addWidget(self.later_btn)
        self.action_btn = button("下载更新", "primary", fixed_width=140)
        self.action_btn.clicked.connect(self._action)
        row.addWidget(self.action_btn)
        lay.addLayout(row)

    def set_theme(self, theme: str):
        self._theme = theme
        p = palette(theme)
        self.setStyleSheet(
            f"QDialog#updateDlg {{ background: {p['BG']}; }} "
            f"QTextBrowser {{ background: {p['CARD']}; color: {p['TEXT']}; "
            f"border: 1px solid {p['BORDER']}; border-radius: 10px; padding: 12px; }}")

    def refresh_state(self):
        u = self.be.updater
        info = u.latest
        ver = info.get("version", "")
        self.title.setText(f"发现新版本 {ver}")
        self.sub.setText(f"当前 {core.APP_VERSION} → {ver} · 来源 GitHub Releases")
        body = html.escape(info.get("notes", "")).replace("\n", "<br>")
        self.notes.setHtml(f"<div style='font-size:13px;line-height:1.7'>{body}</div>")
        installed = info and u.ctx is not None
        from update_checker import install_dir
        is_installed = install_dir() is not None
        if u.state == "downloading":
            self.bar.show()
            self.bar.setValue(int(u.progress * 100))
            self.action_btn.setEnabled(False)
            self.action_btn.setText("下载中…")
        elif u.state == "ready":
            self.bar.show()
            self.bar.setValue(100)
            self.action_btn.setEnabled(True)
            if is_installed:
                self.action_btn.setText("立即更新重启")
            else:
                self.action_btn.setText("前往下载页")
        elif u.state == "available":
            self.bar.hide()
            self.action_btn.setEnabled(True)
            self.action_btn.setText("下载更新" if is_installed else "前往下载页")
        else:
            self.close()

    def _action(self):
        u = self.be.updater
        from update_checker import install_dir
        if install_dir() is None:
            u.open_release_page()
            self.close()
            return
        if u.state == "available":
            u.download_async()
            self.refresh_state()
        elif u.state == "ready":
            # V4.9：独立更新流程等待传输完成后再应用（规范 §7）
            active = self._active_transfers()
            if active:
                self._wait_apply = True
                self.action_btn.setEnabled(False)
                self.action_btn.setText(f"等待 {len(active)} 项传输完成…")
                QTimer.singleShot(1500, self._retry_apply)
                return
            if not confirm(self, "立即更新",
                           "更新将关闭 JDrop、覆盖安装并自动重启。\n"
                           "旧版自动备份，新版启动健康检查失败会自动回滚。确定现在更新？",
                           ok_text="更新重启", theme=self._theme):
                return
            ok, msg = u.apply_and_restart()
            self.win.toast(msg)
            if ok:
                self.close()
                self.win.quit_app()

    def _active_transfers(self) -> list:
        states = ("排队", "等待同意", "等待接收", "发送中", "传输中", "校验中", "待发送")
        return [t for t in self.be.tasks.all_tasks() if t["status"] in states] + \
            list(self.be.incoming_views.values())

    def _retry_apply(self):
        if not getattr(self, "_wait_apply", False) or not self.isVisible():
            return
        active = self._active_transfers()
        if active:
            self.action_btn.setText(f"等待 {len(active)} 项传输完成…")
            QTimer.singleShot(1500, self._retry_apply)
            return
        self._wait_apply = False
        self.refresh_state()
        self._action()

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self._wait_apply = False
            self.close()
            return
        super().keyPressEvent(e)

    def closeEvent(self, e):
        self._wait_apply = False
        super().closeEvent(e)
