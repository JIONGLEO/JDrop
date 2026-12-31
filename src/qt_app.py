# -*- coding: utf-8 -*-
"""qt_app —— V4.8.0 应用入口 + 主窗口。

职责：导航导轨 / 三页堆栈 / 托盘 / 单实例 IPC / 系统通知桥接 / 拖拽 / 主题切换 / 高 DPI。
线程规则：所有 UI 更新在主线程；后台线程只能经 EventBridge.post(fn) 或 event_queue 投递。
署名：小囧同学
"""
from __future__ import annotations

import json
import os
import socket
import sys
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal, QPoint, QSize, QRectF, QTranslator, QAbstractNativeEventFilter, QSettings
from PySide6.QtGui import (QIcon, QFont, QGuiApplication, QCursor, QAction,
                           QPixmap, QColor, QPainter, QBrush, QPen, QPalette)
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                               QLabel, QStackedWidget, QFrame, QMenu, QSystemTrayIcon,
                               QScrollArea, QLineEdit, QSizePolicy)

import qt_theme
from qt_theme import palette, build_qss, theme_palette
import qt_icons
from qt_widgets import (NavButton, Toast, button, set_tool_icon, app_logo_pixmap, avatar_pixmap)
from qt_backend import (Backend, EventBridge, system_notify, single_instance, load_requests,
                        user_data, network_tools, RECV_RECORDS_PATH, load_json)
from qt_pages_home import HomePage
from qt_pages_transfer import TransferPage
from qt_pages_devices import DevicesPage
from qt_pages_settings import SettingsPage
from qt_dialogs import ChangelogDialog
import lan_core as core
from lan_core import APP_NAME, APP_VERSION, APP_FULL_NAME, resource_path


class MainWindow(QMainWindow):
    NAV = [("transfer", "传输", "send"), ("records", "记录", "history"),
           ("devices", "设备", "wifi")]

    def __init__(self, be: Backend, bridge: EventBridge):
        super().__init__()
        self.be = be
        self.bridge = bridge
        self.theme_mode: str = be.cfg.get("theme_mode", "light")
        self.theme_name: str = self._resolve(self.theme_mode)
        self.p = palette(self.theme_name)
        self.setWindowTitle(APP_FULL_NAME)   # V4.8.3：JDrop · 局域网传输助手
        self.setWindowIcon(QIcon(app_logo_pixmap(64, self.devicePixelRatioF())))
        self.resize(1200, 810)
        self.setMinimumSize(920, 600)
        self.setAcceptDrops(True)
        self._changelog = None
        self._mobile_dlg = None
        self._update_dlg = None
        self.tray = None
        self._tray_pm = {}
        self._build_ui()
        self._setup_tray()
        self.apply_theme(self.theme_mode, save=False)
        # 事件桥接
        self.bridge.refresh.connect(self._on_refresh)
        self.bridge.notify.connect(self._notify)
        self.bridge.status.connect(self.toast)
        self.bridge.start()
        # 低频：托盘 / 导航徽标
        self._slow = QTimer(self)
        self._slow.setInterval(1500)
        self._slow.timeout.connect(self._slow_tick)
        self._slow.start()
        self.transfer_page.refresh()

    # ------------------------------------------------------------------
    @staticmethod
    def _resolve(mode: str) -> str:
        if mode == "system":
            return core.detect_system_theme()
        return mode

    def _build_ui(self):
        root = QWidget()
        root.setObjectName("root")
        lay = QVBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        """V5.3 / U-03：六层桌面软件框架
        命令栏 → 可折叠导航 + 工作区 + 详情面板 → 底部状态栏。
        """
        import qt_shell_v530 as shell
        # 1) 命令栏（V5.3.1：只保留全局命令，消除与页面内按钮的重复/重叠）
        cmdbar = QFrame()
        cmdbar.setObjectName("cmdbar")
        cmdbar.setFixedHeight(44)
        cl = QHBoxLayout(cmdbar)
        cl.setContentsMargins(14, 4, 14, 4)
        cl.setSpacing(10)
        self.cmd_title = QLabel("传输")
        self.cmd_title.setObjectName("cmd_title")
        self.cmd_title.setMinimumWidth(60)
        cl.addWidget(self.cmd_title)
        self.cmd_search = QLineEdit()
        self.cmd_search.setObjectName("cmd_search")
        self.cmd_search.setPlaceholderText("搜索文件或命令  Ctrl+K")
        self.cmd_search.setMinimumWidth(160)
        self.cmd_search.setMaximumWidth(320)
        self.cmd_search.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.cmd_search.returnPressed.connect(lambda: shell.open_palette(self))
        cl.addWidget(self.cmd_search, 1)
        cl.addStretch(1)
        self.cmd_theme = button("主题", "soft", fixed_width=68)
        self.cmd_theme.setToolTip("切换浅色 / 深色主题")
        self.cmd_theme.clicked.connect(lambda: self.apply_theme(
            "dark" if self.theme_name == "light" else "light", save=True))
        cl.addWidget(self.cmd_theme, 0, Qt.AlignRight)
        from PySide6.QtWidgets import QMenu, QToolButton
        more = QToolButton()
        more.setText("更多")
        more.setObjectName("cmd_more")
        more.setPopupMode(QToolButton.InstantPopup)
        more.setToolTip("全局操作")
        menu = QMenu(more)
        menu.addAction("自检与优化", lambda: (self.switch("settings"), self.settings_page.switch(3)))
        menu.addAction("检查更新", lambda: self.settings_page.update_update_state())
        menu.addAction("关于 JDrop", lambda: self.settings_page.switch(6))
        more.setMenu(menu)
        cl.addWidget(more, 0, Qt.AlignRight)
        lay.addWidget(cmdbar)

        # 2) 中部：导航 + 工作区 + 详情面板
        mid = QHBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(0)
        logo = QLabel()
        logo.setAlignment(Qt.AlignCenter)
        logo.setFixedHeight(30)
        self._logo = logo
        self.nav_btns = {}
        for key, label, icon in self.NAV:
            b = NavButton(icon, label)
            b.clicked.connect(lambda _, k=key: self.switch(k))
            self.nav_btns[key] = b
        self.avatar_me = NavButton("settings", "设置")
        self.avatar_me.set_theme(self.theme_name)
        self.avatar_me.clicked.connect(self._open_settings)
        self.nav = shell.DesktopNav(self, self._logo, self.nav_btns, self.avatar_me)
        mid.addWidget(self.nav)

        self._gwtrust_ignored = set()   # V4.9.4：本次运行内忽略的网关信任请求
        self.stack = QStackedWidget()
        self.home_page = HomePage(self)
        self.transfer_page = TransferPage(self)
        self.devices_page = DevicesPage(self)
        self.settings_page = SettingsPage(self)
        self.stack.addWidget(self.home_page)
        self.stack.addWidget(self.transfer_page)
        self.stack.addWidget(self.devices_page)
        self.stack.addWidget(self.settings_page)
        mid.addWidget(self.stack, 1)

        self.detail_pane = QFrame()
        self.detail_pane.setObjectName("detailpane")
        self.detail_pane.setFixedWidth(0)
        dp_lay = QVBoxLayout(self.detail_pane)
        dp_lay.setContentsMargins(12, 10, 12, 10)
        self.detail_title = QLabel("详情")
        self.detail_title.setObjectName("h2")
        dp_lay.addWidget(self.detail_title)
        self.detail_body = QLabel("选择任务或设备查看详情")
        self.detail_body.setWordWrap(True)
        self.detail_body.setObjectName("muted")
        dp_lay.addWidget(self.detail_body)
        dp_lay.addStretch(1)
        mid.addWidget(self.detail_pane)
        lay.addLayout(mid, 1)

        # 3) 底部状态栏
        self.statusbar = shell.ShellStatusBar(self)
        lay.addWidget(self.statusbar)
        # U-09：Windows 任务栏进度、跳转列表与全局热键（不可用即降级）
        try:
            import system_integration as si
            self.taskbar = si.TaskbarProgress(self)
            si.setup_jumplist(self)
            si.install_global_hotkey(self, lambda: self.showNormal() or self.raise_())
        except Exception:
            self.taskbar = None
        self.setCentralWidget(root)
        self.toast_lbl = Toast(root)
        shell.install_shortcuts(self)
        # 4) V5.3 桌面化页面增强（队列表格 / 工具栏 / 设备列表 / 应用撤销）
        try:
            import qt_pages_v530
            self._v530 = qt_pages_v530.attach(self)
        except Exception as e:
            self._v530 = None
            import network_tools
            network_tools.log.warning("v530 page attach skipped: %s", e)
        self._restore_geometry()
        self.switch("transfer")

    def _open_settings(self):
        self.switch("settings")

    def _restore_geometry(self):
        s = QSettings("XiaoJiong", "JDropShell")
        g = s.value("geometry")
        if g:
            try:
                self.restoreGeometry(g)
            except Exception:
                pass

    def _save_geometry(self):
        try:
            QSettings("XiaoJiong", "JDropShell").setValue("geometry", self.saveGeometry())
        except Exception:
            pass

    def close_modal(self):
        for attr in ("_changelog", "_mobile_dlg", "_update_dlg"):
            d = getattr(self, attr, None)
            if d is not None and d.isVisible():
                d.close()
                return True
        return False

    # ------------------------------------------------------------------
    def switch(self, key: str):
        idx = {"transfer": 0, "records": 1, "devices": 2, "settings": 3}[key]
        self.stack.setCurrentIndex(idx)
        if hasattr(self, "cmd_title"):
            self.cmd_title.setText({"transfer": "传输", "records": "记录",
                                    "devices": "设备", "settings": "设置"}.get(key, "JDrop"))
        for k, b in self.nav_btns.items():
            b.setChecked(k == key)
        self.avatar_me.setChecked(key == "settings")
        if key == "records":
            self.transfer_page.refresh()
        if key == "transfer":
            self.home_page.refresh()
        if key == "devices":
            self.devices_page.refresh_devices()
            self.devices_page.refresh_web_devices()
        if key == "settings":
            self.settings_page.switch(self.settings_page.stack.currentIndex())

    def goto_records(self, peer_id: str = "", peer_name: str = ""):
        """V4.9.7：设备双击/通知直达记录页（对话弹窗已删除，统一在记录中显示）；
        peer 过滤按 device_id（旧记录回退名称）。"""
        self.switch("records")
        if peer_id or peer_name:
            self.transfer_page.set_peer_filter(peer_id, peer_name)

    def apply_theme(self, mode: str, save: bool = False):
        self.theme_mode = mode
        self.theme_name = self._resolve(mode)
        self.p = palette(self.theme_name)
        QApplication.instance().setStyleSheet(build_qss(self.p))
        QApplication.instance().setPalette(theme_palette(self.p))  # V4.9.1 深色防白块
        # V4.9.2：滚动区视口palette缓存不随应用palette刷新，强制重polish+同步，
        # 且不得给viewport设widget级stylesheet（会级联覆盖子孙按钮背景并冻结palette）
        for w in QApplication.instance().allWidgets():
            if isinstance(w, QScrollArea):
                vp = w.viewport()
                vp.setAutoFillBackground(False)
                vp.style().unpolish(vp)
                vp.style().polish(vp)
                vp.setPalette(QApplication.instance().palette())
                vp.update()
                cw = w.widget()  # setWidget 会置 autoFill=True 且 palette 不随主题刷新
                if cw is not None:
                    cw.setAutoFillBackground(False)
                    cw.setPalette(QApplication.instance().palette())
                    cw.update()
        qt_icons.clear_cache()
        p = self.p
        for k, b in self.nav_btns.items():
            b.set_theme(self.theme_name)
            b._recolor()
        self.avatar_me.set_theme(self.theme_name)   # V4.9.9：左下设置按钮随主题
        self.home_page.set_theme(self.theme_name)
        self.transfer_page.set_theme(self.theme_name)
        self.devices_page.set_theme(self.theme_name)   # V4.9.9：设备页随主题
        self.settings_page.set_theme(self.theme_name)
        self._logo.setPixmap(app_logo_pixmap(36, self.devicePixelRatioF()))
        self.settings_page._render_about_logo()
        if self._changelog:
            self._changelog.set_theme(self.theme_name)
        if getattr(self, "_mobile_dlg", None):
            self._mobile_dlg.set_theme(self.theme_name)  # V4.9.1 开着的弹窗随主题
        if getattr(self, "_update_dlg", None):
            self._update_dlg.set_theme(self.theme_name)  # V4.9.5 更新弹窗不再遗漏
        if save:
            self.be.cfg["theme_mode"] = mode
            from qt_backend import save_config
            save_config(self.be.cfg)
        self._update_tray()

    def _on_unread_changed(self, unread: int):
        self._refresh_badges()
        self._update_tray()

    def _refresh_badges(self):
        """V4.9.4：导航角标只挂"记录"= 未读接收记录 + 未读消息。
        之前未读消息挂在"传输"上，但传输页（设备列表）里没有任何对应内容，用户看到红点却找不到东西。
        V4.9.8：加上待确认的文件撤回请求数量（否则用户不在首页时撤回请求被无限搁置）。"""
        from qt_backend import RECV_RECORDS_PATH
        try:
            unread_recv = sum(1 for r in core.load_json(RECV_RECORDS_PATH, {}).values() if r.get("unread"))
        except Exception:
            unread_recv = 0
        n = unread_recv + int(self.be.messages.unread_total()) + \
            len(self.be.recall_pending())
        self.nav_btns["records"].set_badge(n)
        self.nav_btns["transfer"].set_badge(0)

    def _on_refresh(self, keys: set):
        if "messages" in keys:
            # V4.9.6：消息统一在记录页；记录页可见时刷新消息页签，并同步角标
            # V4.16：一级导航以 _mode 判定（消息不再是二级页签）；且必须先刷新
            # （刷新会把新到的消息标记为已读）再算角标，否则停留在消息页时角标滞后
            if self.stack.currentIndex() == 1 and self.transfer_page._mode == "messages":
                self.transfer_page.refresh()
            self._refresh_badges()
        if keys & {"transfer", "receive"}:
            if self.stack.currentIndex() == 1:
                self.transfer_page.refresh()
            self.home_page.refresh_active()
            self.home_page.refresh_requests()
        if "recall" in keys:
            # V4.9.7a：撤回确认卡片 + 气泡收口
            self._refresh_badges()
            if self.stack.currentIndex() == 1:
                self.transfer_page.refresh()
            self.home_page.refresh_requests()
        if "records" in keys:
            self._refresh_badges()   # V4.9.4：记录页已读/新接收 → 角标同步
            if self.stack.currentIndex() == 1:
                self.transfer_page.refresh()
        if "devices" in keys:
            self.home_page.refresh_devices()
        if "gwtrust" in keys:
            self._ask_gw_trust()
        if "members" in keys:
            self.home_page.refresh_devices()
            # V4.9.8：设备页接替设置页；设置页保留转发兜底
            if self.stack.currentIndex() == 2:
                self.devices_page.refresh_devices()
            else:
                self.settings_page.refresh_devices()
        if "webdevices" in keys:
            self.home_page.refresh_devices()
            self.devices_page.refresh_web_devices()
            if self._mobile_dlg is not None:
                self._mobile_dlg.refresh_sessions()
            # V4.9.5：接入码兑换后立即重绘二维码（旧实现桌面仍展示已作废
            # 的旧码长达 5 分钟，第二台手机扫码必失败）
            self.home_page._refresh_qr()
        if "mobile_new" in keys:
            # V4.9：手机接入留在传输首页，设备列表增量出现，不再跳聊天窗
            self.home_page.refresh_devices()
            name = getattr(self.be, "last_mobile_name", "") or "手机"
            self.toast(f"{name} 已接入，可在首页选择其发送文件")
            self.show_front()
        if "diagnostic" in keys:
            self.settings_page.update_diagnostic()
        if "hardware" in keys:
            self.settings_page.update_hardware()
        if "update" in keys:
            self._on_update_event()

    def _ask_gw_trust(self):
        """V4.9.4：跨网关信任请求——每个网关只提醒一次（可点击 Toast + 系统通知），
        常驻确认卡片在传输首页（HomePage.refresh_requests），不再弹模态框反复打扰。"""
        seen = getattr(self, "_gwtrust_seen", None)
        if seen is None:
            seen = self._gwtrust_seen = set()
        for gw_id, t in list(self.be.federation.pending_offer.items()):
            if gw_id in seen or gw_id in self._gwtrust_ignored:
                continue
            seen.add(gw_id)
            name = (t or {}).get("name") or gw_id[:8]
            text = f"电脑「{name}」请求建立网关信任 · 点击确认"
            self.toast(text, on_click=lambda: self.open_external("gwtrust:"))
            self._notify("网关信任请求", f"「{name}」想与本机建立信任（跨网关互传）。点击查看", "gwtrust", "gwtrust:")
        self.home_page.refresh_requests()

    def _on_update_event(self):
        """V4.8.3：更新链路事件 → 弹窗/进度/就绪。"""
        u = self.be.updater
        if u.state in ("available", "downloading", "ready"):
            from qt_update_dialog import UpdateDialog
            if self._update_dlg is None:
                self._update_dlg = UpdateDialog(self)
            self._update_dlg.set_theme(self.theme_name)
            self._update_dlg.refresh_state()
            if not self._update_dlg.isVisible():
                self._update_dlg.show()
            self._update_dlg.raise_()
        elif self._update_dlg is not None:
            self._update_dlg.refresh_state()
        self.settings_page.update_update_state()

    def _slow_tick(self):
        self._update_tray()
        self._refresh_badges()
        if hasattr(self, "statusbar"):
            self.statusbar.update()
        tb = getattr(self, "taskbar", None)
        if tb is not None:
            try:
                tasks = [t for t in self.be.tasks.all_tasks()
                         if t.get("status") in ("传输中", "发送中", "排队")]
                if not tasks:
                    tb.clear()
                else:
                    tot = sum(int(f.get("size") or 0) for t in tasks
                              for f in (t.get("files") or []) if isinstance(f, dict))
                    done = sum(int(f.get("done_bytes") or 0) for t in tasks
                               for f in (t.get("files") or []) if isinstance(f, dict))
                    tb.set_progress(done / tot if tot > 0 else 0.0)
            except Exception:
                pass
        if self.stack.currentIndex() == 0:
            self.home_page.refresh_devices()

    def _notify(self, title, body, tag, conv):
        if self.be.cfg.get("message_mute", False):
            return
        # V4.9.7：提醒去重——同一来源 5 秒内只提醒一次（进度洪泛/重复事件
        # 不再连环弹系统通知），窗口可见且会话对应页面正在显示时也不打扰
        # V4.9.8：key 加 conv——旧实现所有文件通知共用 tag "recv"，
        # 5 秒内不同同事/不同文件的通知被静默吞掉
        key = f"{tag or 'info'}:{conv or title}"
        now = time.monotonic()
        last = getattr(self, "_note_ts", {})
        if key and now - last.get(key, 0) < 5.0:
            return
        last[key] = now
        if system_notify:
            try:
                system_notify.notify_async(title, body, tag=tag or "info", conv=conv,
                                           on_fail=lambda: self.bridge.post(lambda: self.toast(title)))
                return
            except Exception:
                pass
        if self.tray:
            self.tray.showMessage(title, body, QSystemTrayIcon.Information, 4000)

    def open_external(self, conv):
        self.show_front()
        if not conv:
            return
        if conv.startswith("file:"):
            self.open_path(conv[5:])
        elif conv.startswith("dir:"):
            self.open_path(conv[4:])
        elif conv.startswith("gwtrust:"):   # V4.9.4：网关信任请求 → 传输首页常驻卡片
            self.switch("transfer")
            self.home_page.refresh_requests()
        else:
            # V4.9.6：对话弹窗删除——消息直达记录页
            self.goto_records()

    def open_path(self, path):
        self.transfer_page.open_path(path)

    def toast(self, text: str, on_click=None):
        self.toast_lbl.show_text(text, on_click=on_click)

    def open_mobile_dialog(self):
        """V4.8.3：手机互传二维码弹窗。"""
        from qt_mobile_dialog import MobileDialog
        if self._mobile_dlg is None:
            self._mobile_dlg = MobileDialog(self)
        self._mobile_dlg.set_theme(self.theme_name)
        self._mobile_dlg.refresh_all()
        self._mobile_dlg.show()
        self._mobile_dlg.raise_()
        self._mobile_dlg.activateWindow()

    def open_changelog(self):
        if self._changelog is None:
            self._changelog = ChangelogDialog(self.theme_name, self)
        else:
            self._changelog.set_theme(self.theme_name)
        self._changelog.show()
        self._changelog.raise_()
        self._changelog.activateWindow()

    # ------------------------------------------------------------------
    # 托盘
    # ------------------------------------------------------------------
    def _setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = None
            return
        self.tray = QSystemTrayIcon(self)
        self._tray_pm = {"normal": app_logo_pixmap(32, self.devicePixelRatioF())}
        for name in ("ask", "transfer", "unread"):
            try:
                pm = QPixmap(str(resource_path(f"tray_{name}.png")))
                if not pm.isNull():
                    self._tray_pm[name] = pm
            except Exception:
                pass
        self.tray.setIcon(QIcon(self._tray_pm["normal"]))
        self.tray.setToolTip(APP_NAME)
        # V4.9.5：持引用 + 指定父对象——setContextMenu 不取得所有权，
        # 旧实现局部 QMenu 可能被 Python 回收导致托盘右键失效
        menu = QMenu(self)
        self._tray_menu = menu
        menu.addAction("打开主界面", self.show_front)
        menu.addAction("手机互传（扫码）", self.open_mobile_dialog)
        menu.addAction("打开接收目录", lambda: self.open_path(self.be.cfg["share_dir"]))
        menu.addSeparator()
        menu.addAction("退出", self.quit_app)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.messageClicked.connect(self.show_front)   # V4.8.4：点通知直达窗口
        self.tray.show()

    def _tray_activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.show_front()

    def _update_tray(self):
        if not self.tray:
            return
        unread = self.be.messages.unread_total()
        pending = any(r.get("state") == "等待确认" for r in load_requests())
        active = any(t["status"] in ("发送中", "传输中") for t in self.be.tasks.all_tasks())
        if pending and "ask" in self._tray_pm:
            key = "ask"
        elif active and "transfer" in self._tray_pm:
            key = "transfer"
        elif unread and "unread" in self._tray_pm:
            key = "unread"
        else:
            key = "normal"
        self.tray.setIcon(QIcon(self._tray_pm[key]))
        self.tray.setToolTip(f"{APP_NAME} · 未读 {unread}")

    def show_front(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ------------------------------------------------------------------
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        files = [u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()]
        if files:
            self.switch("transfer")
            self.home_page.add_dropped(files)

    def closeEvent(self, e):
        if self.be.cfg.get("tray_on_close", True) and self.tray:
            e.ignore()
            self.hide()
            self.tray.showMessage(APP_NAME, "已最小化到托盘，双击图标可恢复",
                                  QSystemTrayIcon.Information, 2500)
        else:
            self.quit_app()

    def quit_app(self):
        self._save_geometry()
        self.bridge.stop()
        self._slow.stop()
        self.toast_lbl.dismiss()
        try:
            tb = getattr(self, "taskbar", None)
            if tb is not None:
                tb.clear()
        except Exception:
            pass
        self.be.shutdown()
        if self.tray:
            self.tray.hide()
        QApplication.instance().quit()


# ---------------------------------------------------------------------------
# 单实例 IPC（服务端线程 → bridge.post 投递主线程）
# ---------------------------------------------------------------------------
def start_ipc_server(win: MainWindow):
    if not single_instance:
        return

    def serve():
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            # V4.9.5：去掉 SO_REUSEADDR——Windows 上它允许抢占绑定，
            # 会造成双监听/陌生进程应答，第二次启动"假唤起"窗口永不出现
            srv.bind(("127.0.0.1", core._IPC_PORT))
            srv.listen(4)
            srv.settimeout(1.0)
        except Exception as exc:  # 端口被占 / 绑定失败：记日志而非静默退出线程
            try:
                print(f"[ipc] server bind failed: {exc!r}", file=sys.stderr)
            except Exception:
                pass
            return
        while True:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                data = conn.recv(4096).decode("utf-8", "ignore")
                payload = json.loads(data) if data else {}
                cmd = payload.get("cmd")
                conv = payload.get("conv")
                win.bridge.post(lambda c=conv, k=cmd: _ipc_handle(win, k, c))
                conn.sendall(json.dumps({"ok": True, "version": core.APP_VERSION}).encode())
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
    threading.Thread(target=serve, daemon=True).start()


def _ipc_wake(cmd: str, conv: str | None = None) -> bool:
    """向已运行的同版实例发送 IPC 指令（front / open）。成功返回 True。"""
    try:
        return core._ipc_send({"cmd": cmd, "conv": conv})
    except Exception:
        return False


def _ipc_handle(win: MainWindow, cmd, conv):
    # V4.9.5：ping（启动器健康检查）不再反复置顶窗口；
    # quit 供启动器/安装器请求旧实例真正退出（等待传输收尾由 shutdown 负责）
    if cmd == "ping":
        return
    if cmd == "quit":
        win.quit_app()
        return
    win.show_front()
    if cmd == "open" and conv:
        win.open_external(conv)


class _QuitMsgFilter(QAbstractNativeEventFilter):
    """V4.9.6：识别 single_instance 的 JDropForceQuit 自定义窗口消息。
    托盘模式下 WM_CLOSE 被 closeEvent 吞掉（hide 不退出），旧实例退出请求
    曾因此 5 秒超时后被强杀。收到本消息 = 真正退出。"""

    def __init__(self, win):
        super().__init__()
        self._win = win
        self._msg = single_instance._force_quit_msg()

    def nativeEventFilter(self, eventType, message):
        if eventType == "windows_generic_MSG" and self._msg:
            try:
                import ctypes.wintypes as wt
                m = wt.MSG.from_address(int(message))
                if m.message == self._msg:
                    self._win.bridge.post(self._win.quit_app)
                    return True, 0
            except Exception:
                pass
        return False, 0


def _install_qt_translator(app: QApplication) -> bool:
    """加载 Qt 官方简体中文翻译：使输入框右键标准菜单（撤销/重做/剪切/复制/粘贴/全选）、
    QFileDialog / QMessageBox 等内置文案显示中文。源码运行取 site-packages，
    打包版取 _MEIPASS/PySide6/translations（spec 仅保留 qtbase_zh_CN.qm）。"""
    import importlib.util
    cands = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        cands.append(os.path.join(meipass, "PySide6", "translations"))
        # macOS .app（PyInstaller 6 BUNDLE）：Qt 数据落在 Contents/Resources/PySide6/Qt/translations
        cands.append(os.path.join(meipass, "PySide6", "Qt", "translations"))
    if sys.platform == "darwin" and getattr(sys, "frozen", False):
        # 冗余：按可执行文件反推 .app/Resources
        exe_dir = os.path.dirname(sys.executable)
        for up in (exe_dir, os.path.dirname(exe_dir)):
            cands.append(os.path.join(up, "Resources", "PySide6", "Qt", "translations"))
            cands.append(os.path.join(up, "Resources", "PySide6", "translations"))
    try:
        spec = importlib.util.find_spec("PySide6")
        if spec and spec.submodule_search_locations:
            cands.append(os.path.join(list(spec.submodule_search_locations)[0], "translations"))
    except Exception:
        pass
    for d in cands:
        p = os.path.join(d, "qtbase_zh_CN.qm")
        if os.path.isfile(p):
            tr = QTranslator(app)
            if tr.load(p):
                app.installTranslator(tr)
                app._qt_translator = tr  # 持有引用，防止被回收
                return True
    return False


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
def main() -> int:
    # 高 DPI：Qt6 默认启用 PerMonitorV2；显式声明以防万一
    os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")
    os.environ.setdefault("QT_SCALE_FACTOR_ROUNDING_POLICY", "PassThrough")
    user_data.data_dir().mkdir(parents=True, exist_ok=True)
    network_tools.init_log(user_data.data_dir())
    core.install_exception_hooks()
    core.enable_dpi_awareness()
    core._set_aumid()
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName("")   # V4.8.3：避免 Qt 在原生标题后追加「- JDrop」
    # V4.9.9b：构建自检探针——在 MainWindow 构建前写入品牌渲染诊断
    # （崩溃发生在 _build_ui 内，探针必须先落盘才能定位）
    _st_out = ""
    for a in sys.argv:
        if a.startswith("--selftest-ui="):
            _st_out = a.split("=", 1)[1]
        if a == "--selftest-ui-only":
            # 仅品牌诊断模式（崩溃定位用）：写诊断后退出，不构建 MainWindow
            import io as _io
            diag = {"qt_logo_ok": False}
            try:
                import logo as _logo
                pm = _logo.logo_pixmap(64, 1.0)
                diag["qt_logo_ok"] = not pm.isNull()
            except Exception as e:
                diag["qt_logo_err"] = repr(e)[:300]
            try:
                from pathlib import Path as _P
                _P(_st_out or (os.environ.get("TEMP") + "\\selftest_diag.json")).write_text(
                    json.dumps(diag, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
            return 0
    app.setApplicationName(APP_NAME)
    app.setApplicationDisplayName("")   # V4.8.3：避免 Qt 在原生标题后追加「- JDrop」
    _install_qt_translator(app)
    # 打包级自检：--selftest-ctxmenu=<输出文件> 把输入框标准右键菜单项写入文件后退出（供验收脚本核对中文化）
    for a in sys.argv:
        if a.startswith("--selftest-ctxmenu"):
            from PySide6.QtWidgets import QTextEdit
            holder = QTextEdit()  # 须持引用：QMenu 归属 QTextEdit，宿主被回收则菜单随之销毁
            m = holder.createStandardContextMenu()
            out = a.split("=", 1)[1] if "=" in a else None
            line = "|".join(x.text() for x in m.actions() if x.text())
            if out:
                with open(out, "w", encoding="utf-8") as fh:
                    fh.write(line)
            return 0
    app.setQuitOnLastWindowClosed(False)
    qt_theme.init_fonts(app)   # V4.15：字族探测（MiSans 优先）+ 全局字号/渲染偏好
    # 单实例
    mutex_handle = None
    st_ui = any(a.startswith("--selftest-ui") for a in sys.argv)
    if single_instance:
        if not st_ui:
            olds = single_instance.find_old_instances()
            if olds:
                single_instance.close_old_instances(olds)
        mutex_handle = single_instance.acquire_mutex()
        if mutex_handle is None:
            if st_ui:
                pass   # V4.9.7.2：构建自检必须完整构建 UI，跳过单实例早退
            else:
                # 已有同版实例在运行：经 IPC 唤起其窗口后本进程退出
                # V4.9.5：唤起失败（端口被占/其他用户会话）不再静默退出，
                # 用户"点了没反应"时至少能看到原因
                if not _ipc_wake("front"):
                    from PySide6.QtWidgets import QMessageBox
                    QMessageBox.information(
                        None, APP_NAME,
                        "JDrop 已在运行（可能在其他用户会话或托盘内），"
                        "但未能唤起其窗口。\n请在任务栏/托盘找到已运行的 JDrop，"
                        "或退出后重试。")
                return 0
    # 数据迁移（多候选目录时弹 Qt 目录选择）
    try:
        core.migrate_legacy_if_needed(
            [user_data.legacy_dir()] if hasattr(user_data, "legacy_dir") else [],
            pick_dir=_pick_legacy_dir)
    except Exception:
        pass
    core._write_install_manifest()
    be = Backend()
    bridge = EventBridge(be)
    win = MainWindow(be, bridge)
    if system_notify:
        system_notify.set_activation_handler(
            lambda conv: bridge.post(lambda c=conv: win.open_external(c)))
        system_notify.set_main_dispatch(lambda fn: bridge.post(fn))
    start_ipc_server(win)
    # V4.9.9b：构建自检——写品牌诊断 + 实际遍历全部页面/更新日志弹窗并
    # 实渲染落图（用户要求：打包后必须实际运行 EXE 验证所有页面）
    for a in sys.argv:
        if a.startswith("--selftest-ui="):
            out_path = Path(a.split("=", 1)[1])
            import io as _io
            diag = {"qt_logo_ok": False, "pages_ok": False}
            try:
                import logo as _logo
                pm = _logo.logo_pixmap(64, 1.0)
                diag["qt_logo_ok"] = not pm.isNull()
                diag["qt_logo_size"] = f"{pm.width()}x{pm.height()}"
            except Exception as e:
                diag["qt_logo_err"] = repr(e)[:300]
            # 实际遍历全部页面 + 更新日志弹窗并实渲染落图
            page_err = ""
            try:
                from qt_dialogs import ChangelogDialog
                outdir = out_path.parent
                for k, fname in (("transfer", "p_transfer"), ("records", "p_records"),
                                 ("devices", "p_devices"), ("settings", "p_settings")):
                    win.switch(k)
                    app.processEvents()
                    win.grab().save(str(outdir / f"selftest_{fname}.png"))
                # V5.0.2：记录页已改为「文件/消息」一级 + 接收/发送二级胶囊，切消息走 primary
                try:
                    tp = win.transfer_page
                    win.switch("records")
                    tp.switch_primary("messages")
                    app.processEvents(); app.processEvents()
                    win.grab().save(str(outdir / "selftest_p_records_messages.png"))
                    tp.switch_primary("files")
                except Exception as e:
                    diag["records_msg_err"] = repr(e)[:200]
                # V4.11.0-beta1：真实 EXE 里抓取“扫码地址”下拉，用带长网卡名的
                # 数据验证 elide-to-fit 是否消除了溢出触发的蓝色 ▼（用户要求产物级实测）
                try:
                    hp = win.home_page
                    hp._fill_addresses([
                        ("172.31.224.1", "vEthernet (WSL)"),
                        ("192.168.121.183", "Wi-Fi"),
                        ("10.0.0.5", "以太网 2 (Realtek Gaming 2.5GbE Controller)"),
                    ])
                    app.processEvents(); app.processEvents()
                    hp.addr_combo.grab().save(str(outdir / "selftest_addr_combo.png"))
                    diag["addr_combo_count"] = hp.addr_combo.count()
                except Exception as e:
                    diag["addr_combo_err"] = repr(e)[:300]
                # 设备页 web 区客观计数（定位“两个暂无框”）
                try:
                    dp = win.devices_page
                    win.switch("devices")
                    app.processEvents(); app.processEvents()
                    diag["web_sessions"] = len(win.be.mobile.snapshot())
                    diag["web_online_items"] = dp.web_lay.count()
                    diag["web_hist_items"] = dp.web_hist_lay.count()
                    diag["web_hist_hdr_vis"] = dp.web_hist_hdr.isVisible()
                except Exception as e:
                    diag["dev_diag_err"] = repr(e)[:200]
                dlg = ChangelogDialog(win.theme_name, win)
                dlg.resize(680, 620)
                dlg.show()
                app.processEvents()
                dlg.grab().save(str(outdir / "selftest_changelog.png"))
                dlg.close()
                app.processEvents()
                win.switch("transfer")
            except Exception as e:
                page_err = repr(e)[:500]
            diag["pages_ok"] = not page_err
            if page_err:
                diag["pages_err"] = page_err
            # PIL 诊断（GUI 已不依赖 PIL；数据供发布报告）
            try:
                from PIL import Image as _PI
                diag["pil_ver"] = _PI.__version__
                try:
                    import base64 as _b64
                    from brand_png_b64 import PNG_B64 as _PB
                    raw = _b64.b64decode(_PB)
                    im = _PI.open(_io.BytesIO(raw))
                    diag["b64"] = f"len={len(raw)} head={raw[:8].hex()} size={im.size}"
                    im.load()
                    diag["b64_ok"] = True
                except Exception as e:
                    diag["b64_err"] = repr(e)[:200]
                try:
                    import brand as _brand
                    pp = _brand._brand_asset("JDrop_Logo_V2.png")
                    raw2 = pp.read_bytes()
                    diag["disk"] = f"len={len(raw2)} head={raw2[:8].hex()} path={pp}"
                    im2 = _PI.open(_io.BytesIO(raw2))
                    im2.load()
                    diag["disk_ok"] = True
                except Exception as e:
                    diag["disk_err"] = repr(e)[:200]
            except Exception as e:
                diag["pil_fatal"] = repr(e)[:200]
            try:
                (out_path.parent / "selftest_diag.json").write_text(
                    json.dumps(diag, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
            try:
                out_path.write_text(
                    "OK" if (diag["qt_logo_ok"] and diag["pages_ok"])
                    else json.dumps(diag, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
            win.quit_app()
            return 0
    # V4.9.6：优雅退出三件套——IPC quit 钩子 + 自定义退出消息原生过滤器
    if single_instance and sys.platform == "win32":
        single_instance.IPC_QUIT_HOOK = lambda: core._ipc_send({"cmd": "quit"})
        app.installNativeEventFilter(_QuitMsgFilter(win))
    # V4.9.6：macOS 程序坞点击无法打开页面——窗口隐藏到托盘后，点击程序坞
    # 图标只激活应用不显示窗口；监听激活状态，激活即恢复主窗口
    if sys.platform == "darwin":
        def _on_activated(state):
            if state == Qt.ApplicationActive and not win.isVisible():
                win.show_front()
        app.applicationStateChanged.connect(_on_activated)
    # V4.11.1：开机自启动同步（仅打包版落 OS，幂等）；--autostart 时最小化到托盘
    try:
        if getattr(sys, "frozen", False):
            import autostart
            autostart.set_enabled(bool(be.cfg.get("auto_start", True)))
    except Exception:
        pass
    if "--autostart" in sys.argv and win.tray is not None:
        win.tray.show()
    else:
        win.show()
    if be.http_error:
        win.toast(f"HTTP 服务启动失败：{be.http_error}")
    # V4.8.3：启动 4 秒后静默检查 GitHub 更新（可在设置关闭；失败不打扰）
    if be.cfg.get("auto_update_check", True):
        QTimer.singleShot(4000, lambda: be.updater.check_async(manual=False))
    code = app.exec()
    if single_instance and mutex_handle is not None:
        single_instance.release_mutex(mutex_handle)
    return code


def _pick_legacy_dir(candidates):
    from PySide6.QtWidgets import QInputDialog
    items = [str(c) for c in candidates]
    chosen, ok = QInputDialog.getItem(None, "选择旧版数据目录",
                                      "发现多个旧版数据目录，请选择要保留的：", items, 0, False)
    return chosen if ok else None


if __name__ == "__main__":
    sys.exit(main())
