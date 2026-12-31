# -*- coding: utf-8 -*-
"""V5.3 / U-03 + U-09：桌面软件六层外壳组件。

- CommandPalette：Ctrl+K 全局命令面板（含 15 条命令）
- ShellStatusBar：底部状态栏（在线设备 / 在途任务 / 实时速率 / 接收目录 / 版本）
- DesktopNav：左侧可折叠导航（分组 + 角标 + 宽度记忆）
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QSettings, QSize
from PySide6.QtGui import QAction, QKeySequence, QShortcut
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QVBoxLayout, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                               QToolButton, QWidget, QSizePolicy)

from qt_theme import palette, FONT_XS, FONT_BASE
from qt_widgets import button, NavButton, app_logo_pixmap


class CommandPalette(QDialog):
    """Ctrl+K 命令面板：键盘上下选择、回车执行。"""

    def __init__(self, win, parent=None):
        super().__init__(parent or win)
        self.win = win
        self.setObjectName("commandPalette")
        self.setWindowTitle("快速命令")
        self.setFixedWidth(520)
        self.setModal(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        self.edit = QLineEdit()
        self.edit.setObjectName("cmd_search")
        self.edit.setPlaceholderText("输入命令或搜索…（Ctrl+K 打开）")
        lay.addWidget(self.edit)
        self.list = QListWidget()
        self.list.setObjectName("cmdList")
        self.list.setMaximumHeight(340)
        lay.addWidget(self.list)
        self.cmds = self._commands()
        self._fill("")
        self.edit.textChanged.connect(self._fill)
        self.list.itemActivated.connect(self._run)
        self.edit.returnPressed.connect(lambda: self._run(self.list.currentItem()))
        self.edit.setFocus()

    def _commands(self):
        w = self.win
        return [
            ("切换到传输页", lambda: w.switch("transfer")),
            ("切换到记录页", lambda: w.switch("records")),
            ("切换到设备页", lambda: w.switch("devices")),
            ("切换到设置页", lambda: w.switch("settings")),
            ("添加文件并发送", lambda: w.home_page._pick_files()),
            ("添加文件夹", lambda: w.home_page._pick_folder()),
            ("打开手机互传", lambda: w._open_mobile()),
            ("打开更新日志", lambda: w.open_changelog()),
            ("刷新设备与记录", lambda: (w.transfer_page.refresh(), w.home_page.refresh_devices())),
            ("切换浅色/深色主题", lambda: w.apply_theme(
                "dark" if w.theme_name == "light" else "light", save=True)),
            ("自检与优化", lambda: (w.switch("settings"), w.settings_page.switch(3))),
            ("网络诊断", lambda: w.switch("diagnostics") if hasattr(w, "diagnostics_page") else w.switch("settings")),
            ("清空待发清单", lambda: w.home_page._clear_pending()),
            ("全部暂停 / 继续", lambda: w.transfer_page.select_all()),
            ("退出程序", lambda: w.quit_app()),
        ]

    def _fill(self, text: str):
        self.list.clear()
        q = (text or "").strip().lower()
        for title, fn in self.cmds:
            if q and q not in title.lower():
                continue
            it = QListWidgetItem(title)
            it.setData(Qt.UserRole, fn)
            self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)

    def _run(self, item):
        if item is None:
            return
        fn = item.data(Qt.UserRole)
        self.close()
        try:
            fn()
        except Exception:
            pass

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.close()
            return
        if e.key() == Qt.Key_Down and self.list.currentRow() < self.list.count() - 1:
            self.list.setCurrentRow(self.list.currentRow() + 1)
            return
        if e.key() == Qt.Key_Up and self.list.currentRow() > 0:
            self.list.setCurrentRow(self.list.currentRow() - 1)
            return
        super().keyPressEvent(e)

    def set_theme(self, theme: str):
        p = palette(theme)
        self.setStyleSheet(
            f"QDialog#commandPalette {{ background: {p['CARD']}; "
            f"border: 1px solid {p['BORDER']}; }} "
            f"QLineEdit#cmd_search {{ background: {p['INPUT']}; color: {p['TEXT']}; "
            f"border: 1px solid {p['BORDER']}; border-radius: 4px; padding: 0 10px; }} "
            f"QListWidget#cmdList {{ background: {p['CARD']}; color: {p['TEXT']}; "
            f"border: 1px solid {p['BORDER']}; border-radius: 4px; }}")


class ShellStatusBar(QFrame):
    """底部状态栏：关键运行信息一眼可见。"""

    def __init__(self, win, parent=None):
        super().__init__(parent)
        self.win = win
        self.setObjectName("statusbar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 4, 14, 4)
        lay.setSpacing(14)
        self.l_online = QLabel("在线设备 0")
        self.l_active = QLabel("在途任务 0")
        self.l_speed = QLabel("实时速率 0 B/s")
        self.l_dir = QLabel("接收目录 --")
        self.l_dir.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.l_ver = QLabel("V5.3.1")
        for w in (self.l_online, self.l_active, self.l_speed, self.l_dir, self.l_ver):
            w.setObjectName("status_item")
            lay.addWidget(w)
        lay.addStretch(1)
        lay.addWidget(self.l_ver)

    def update(self):
        try:
            be = self.win.be
            online = len([d for d in be.device_directory() if d.get("online")]) if hasattr(be, "device_directory") else 0
            active = len([t for t in be.tasks.all_tasks()
                          if t.get("status") in ("传输中", "发送中", "排队", "等待接收", "已暂停")])
            speeds = [float(f.get("speed") or 0) for t in be.tasks.all_tasks()
                      for f in t.get("files", []) if isinstance(f, dict)]
            sp = max(speeds) if speeds else 0
            self.l_online.setText(f"在线设备 {online}")
            self.l_active.setText(f"在途任务 {active}")
            self.l_speed.setText(f"实时速率 {sp / 1024 / 1024:.1f} MB/s" if sp > 1024 * 1024
                                 else f"实时速率 {sp / 1024:.0f} KB/s")
            d = str(be.cfg.get("share_dir", ""))
            self.l_dir.setText("接收目录 " + (d[-42:] if len(d) > 42 else d))
        except Exception:
            pass


class DesktopNav(QFrame):
    """左侧可折叠导航（分组 + 徽标 + 宽度记忆）。"""

    def __init__(self, win, logo, nav_btns, avatar_me, parent=None):
        super().__init__(parent)
        self.win = win
        self.setObjectName("navpane")
        self._settings = QSettings("XiaoJiong", "JDropShell")
        self._collapsed = bool(self._settings.value("nav_collapsed", False, type=bool))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(8, 10, 8, 10)
        lay.setSpacing(3)
        head = QHBoxLayout()
        self._logo = logo
        self._logo.setFixedHeight(30)
        head.addWidget(self._logo)
        self.brand = QLabel("JDrop")
        self.brand.setObjectName("h1")
        head.addWidget(self.brand)
        head.addStretch(1)
        self.collapse_btn = QToolButton()
        self.collapse_btn.setText("«" if not self._collapsed else "»")
        self.collapse_btn.setToolTip("折叠 / 展开导航")
        self.collapse_btn.setFixedSize(24, 24)
        self.collapse_btn.clicked.connect(self.toggle)
        head.addWidget(self.collapse_btn)
        lay.addLayout(head)
        gl = QLabel("工作区")
        gl.setObjectName("nav_group")
        lay.addWidget(gl)
        self.nav_btns = nav_btns
        for key, b in nav_btns.items():
            b.setProperty("nav_label", b.text())
            b.setFixedSize(144, 36)
            lay.addWidget(b)
        lay.addStretch(1)
        gl2 = QLabel("系统")
        gl2.setObjectName("nav_group")
        lay.addWidget(gl2)
        self.avatar_me = avatar_me
        self.avatar_me.setProperty("nav_label", self.avatar_me.text())
        self.avatar_me.setFixedSize(144, 36)
        lay.addWidget(self.avatar_me)
        self.setFixedWidth(56 if self._collapsed else 168)
        self._apply_collapse()

    def toggle(self):
        self._collapsed = not self._collapsed
        self._settings.setValue("nav_collapsed", self._collapsed)
        self.setFixedWidth(56 if self._collapsed else 168)
        self._apply_collapse()

    def _apply_collapse(self):
        self.brand.setVisible(not self._collapsed)
        self.collapse_btn.setText("»" if self._collapsed else "«")
        for lb in self.findChildren(QLabel):
            if lb.objectName() == "nav_group":
                lb.setVisible(not self._collapsed)
        for b in list(self.nav_btns.values()) + [self.avatar_me]:
            try:
                b.setText("" if self._collapsed else str(b.property("nav_label") or ""))
                b.setFixedSize(40 if self._collapsed else 144, 36)
            except Exception:
                pass
            if hasattr(b, "setToolButtonStyle"):
                b.setToolButtonStyle(Qt.ToolButtonIconOnly if self._collapsed
                                     else Qt.ToolButtonTextBesideIcon)


def install_shortcuts(win):
    """U-09：统一键盘快捷键。"""
    def sc(seq, fn):
        s = QShortcut(QKeySequence(seq), win)
        s.activated.connect(fn)
        return s
    sc("Ctrl+K", lambda: open_palette(win))
    sc("Ctrl+R", lambda: (win.transfer_page.refresh(), win.home_page.refresh_devices()))
    sc("Esc", lambda: win.close_modal() if hasattr(win, "close_modal") else None)
    sc("Space", lambda: win.transfer_page.select_all() if win.stack.currentIndex() == 1 else None)


def open_palette(win):
    p = CommandPalette(win, win)
    p.set_theme(win.theme_name)
    p.exec()
    return p

__all__ = [k for k in list(globals()) if not k.startswith("__")]
