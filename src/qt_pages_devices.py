# -*- coding: utf-8 -*-
"""qt_pages_devices —— V4.9.9 设备页（重设计）。

- 局域网电脑与网页设备分区展示，历史（离线）网页设备不再混入首页可选目录，
  统一在本页管理：断开 / 忘记 / 恢复显示 / 手动连接。
- 整页滚动，小窗口不裁切；刷新同时更新电脑与网页设备。
署名：小囧同学
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame,
                               QLineEdit, QSpinBox, QScrollArea, QListWidget,
                               QListWidgetItem)

from PySide6.QtGui import QColor
from qt_theme import palette
from qt_widgets import button, Switch
from qt_models import member_view
from qt_backend import save_config


def card(title: str = "", desc: str = "", parent=None):
    c = QFrame(parent)
    c.setObjectName("card")
    cl = QVBoxLayout(c)
    cl.setContentsMargins(20, 16, 20, 16)
    cl.setSpacing(4)
    if title:
        t = QLabel(title)
        t.setStyleSheet("font-weight: 600; font-size: 14px;")
        cl.addWidget(t)
    if desc:
        d = QLabel(desc)
        d.setObjectName("muted")
        d.setWordWrap(True)
        cl.addWidget(d)
    return c, cl


class SettingRow(QFrame):
    def __init__(self, label: str, desc: str = "", parent=None):
        super().__init__(parent)
        l = QHBoxLayout(self)
        l.setContentsMargins(0, 0, 0, 0)
        l.setSpacing(12)
        left = QVBoxLayout()
        left.setSpacing(2)
        t = QLabel(label)
        t.setStyleSheet("font-size: 13px;")
        left.addWidget(t)
        if desc:
            d = QLabel(desc)
            d.setObjectName("muted")
            d.setWordWrap(True)
            left.addWidget(d)
        l.addLayout(left, 1)

    def add(self, w):
        self.layout().addWidget(w)


class DevicesPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.be = win.be
        self._theme = "light"
        outer = QVBoxLayout(self)
        outer.setContentsMargins(28, 20, 28, 16)
        outer.setSpacing(12)
        head = QHBoxLayout()
        t = QLabel("设备")
        t.setObjectName("h1")
        head.addWidget(t)
        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("muted")
        head.addWidget(self.count_lbl)
        head.addStretch(1)
        outer.addLayout(head)

        # 整页滚动
        sa = QScrollArea()
        sa.setWidgetResizable(True)
        sa.setFrameShape(QFrame.NoFrame)
        host = QWidget()
        host.setObjectName("pagebg")
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 8, 0)
        lay.setSpacing(12)
        sa.setWidget(host)
        outer.addWidget(sa, 1)

        c, cl = card("局域网电脑", "同一局域网内运行 JDrop 的电脑，自动发现")
        lay.addWidget(c)
        self.member_view = member_view(self)
        self.member_view.setMinimumHeight(220)
        cl.addWidget(self.member_view)
        row = QHBoxLayout()
        row.addStretch(1)
        rb = button("刷新", "default", icon="refresh", fixed_width=84)
        rb.clicked.connect(self.refresh_all)
        row.addWidget(rb)
        cl.addLayout(row)
        r = SettingRow("首页隐藏的设备", "首页右键删除的设备仍在这里检测；恢复后重新出现在首页")
        self.unhide_btn = button("恢复显示", "default", fixed_width=110)
        self.unhide_btn.clicked.connect(self._unhide_all)
        r.add(self.unhide_btn)
        cl.addWidget(r)

        c2, cl2 = card("手机网页设备", "扫码接入的手机浏览器；离线设备保留在此，可断开或忘记")
        lay.addWidget(c2)
        self.web_list = QListWidget()
        self.web_list.setFrameShape(QFrame.NoFrame)
        self.web_list.setSpacing(4)
        self.web_list.setMinimumHeight(160)
        cl2.addWidget(self.web_list)
        self.web_list.itemClicked.connect(self._web_row_click)
        hint = QLabel("点击条目弹出操作（断开 = 结束会话；忘记 = 删除历史记录）")
        hint.setObjectName("muted")
        cl2.addWidget(hint)

        c3, cl3 = card("手动连接", "对方未出现在列表时，按 IP 直接连接")
        lay.addWidget(c3)
        r = SettingRow("地址", "")
        self.manual_ip = QLineEdit()
        self.manual_ip.setPlaceholderText("192.168.x.x")
        self.manual_ip.setFixedHeight(32)
        self.manual_ip.setMinimumWidth(200)
        r.add(self.manual_ip)
        self.manual_port = QSpinBox()
        self.manual_port.setRange(1, 65535)
        self.manual_port.setValue(8765)
        self.manual_port.setFixedHeight(32)
        r.add(self.manual_port)
        cb = button("连接", "primary", fixed_width=72)
        cb.clicked.connect(self.manual_connect)
        r.add(cb)
        cl3.addWidget(r)
        r = SettingRow("纳入虚拟网卡", "虚拟机 / VPN 网段通常不需要")
        self.virtual_sw = Switch(bool(self.be.cfg.get("include_virtual_interfaces", False)))
        self.virtual_sw.toggled.connect(self._toggle_virtual)
        r.add(self.virtual_sw)
        cl3.addWidget(r)

        c4, cl4 = card("手机网页接入", "手机扫码零安装互传；仅限局域网")
        lay.addWidget(c4)
        r = SettingRow("允许手机扫码接入", "关闭后所有 /m 网页接口立即拒绝访问")
        self.mobile_sw = Switch(bool(self.be.cfg.get("mobile_web_enabled", True)))
        self.mobile_sw.toggled.connect(self._toggle_mobile)
        r.add(self.mobile_sw)
        cl4.addWidget(r)
        r = SettingRow("二维码与设备管理", "扫码接入 · 推送文件 · 断开设备")
        qb = button("手机互传", "primary", icon="qr", fixed_width=110)
        qb.clicked.connect(self.win.open_mobile_dialog)
        r.add(qb)
        cl4.addWidget(r)
        lay.addStretch(1)
        self.set_theme(self._theme)

    # ---------------- 渲染 ----------------
    def set_theme(self, theme: str):
        self._theme = theme
        self.member_view._theme_name = theme
        self.member_view.viewport().update()
        self.refresh_web_devices()

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh_all()

    def refresh_all(self):
        """V4.9.9：刷新同时更新电脑与网页设备（旧实现固定 1500ms 只刷电脑）。"""
        self.refresh_devices()
        self.refresh_web_devices()

    def refresh_devices(self):
        peers = self.be.discovery.snapshot()
        rows = [dict(peer_id=p["id"], name=self.be.peer_display(p), peer=p,
                     ip=p["ip"], port=p["port"],
                     manual=p["id"].startswith("manual:")) for p in peers]
        self.member_view.model().set_rows(rows)
        sess = self.be.mobile.snapshot()
        online = sum(1 for s in sess if s["online"])
        self.count_lbl.setText(f"局域网 {len(rows)} 台 · 手机在线 {online} 台 · "
                               f"历史 {len(sess) - online} 台")
        n = len(self.be.cfg.get("hidden_devices", []))
        self.unhide_btn.setText(f"恢复显示（{n}）" if n else "恢复显示")

    def refresh_web_devices(self):
        self.web_list.clear()
        sessions = self.be.mobile.snapshot()
        p = palette(self._theme)
        for s in sessions:
            it = QListWidgetItem(
                f"{s['name']}　{s['ip']}　{'在线' if s['online'] else '离线'}")
            it.setData(Qt.UserRole, s)
            if not s["online"]:
                # V4.9.9：QListWidgetItem.setForeground 只接受 QColor/QBrush——
                # 4.9.9 首发误传十六进制字符串导致设备页启动崩溃（P0）
                it.setForeground(QColor(p["TEXT_2"]))
            self.web_list.addItem(it)
        if not sessions:
            self.web_list.addItem("暂无手机接入。手机扫首页二维码即可接入。")

    def _web_row_click(self, item):
        s = item.data(Qt.UserRole)
        if not s:
            return
        from PySide6.QtWidgets import QMenu
        mm = QMenu(self)
        mm.addAction("断开会话", lambda: self._disconnect(s["id"]))
        mm.addAction("忘记此设备（删除历史）", lambda: self._forget(s["id"]))
        mm.exec(self.web_list.viewport().mapToGlobal(
            self.web_list.visualItemRect(item).bottomLeft()))

    def _disconnect(self, sid: str):
        self.be.mobile.revoke(sid)
        self.win.toast("已断开该网页设备会话")
        self.refresh_all()

    def _forget(self, sid: str):
        self.be.mobile.forget_session(sid)
        self.win.toast("已忘记该设备（历史已删除）")
        self.refresh_all()

    def _unhide_all(self):
        self.be.cfg["hidden_devices"] = []
        save_config(self.be.cfg)
        self.win.home_page._dev_sig = ""
        self.win.home_page.refresh_devices()
        self.refresh_devices()
        self.win.toast("已恢复首页显示")

    def manual_connect(self):
        ip = self.manual_ip.text().strip()
        if not ip:
            return
        self.be.probe_manual_async(ip, self.manual_port.value())

    def _toggle_virtual(self, on: bool):
        self.be.cfg["include_virtual_interfaces"] = on
        save_config(self.be.cfg)
        self.be.discovery.include_virtual = on
        self.be.discovery.refresh_now()
        QTimer.singleShot(1500, self.refresh_all)

    def _toggle_mobile(self, on: bool):
        self.be.cfg["mobile_web_enabled"] = on
        save_config(self.be.cfg)
        self.win.toast("手机接入已开启" if on else "手机接入已关闭，现有会话立即失效")
