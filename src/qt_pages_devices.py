# -*- coding: utf-8 -*-
"""qt_pages_devices —— V4.9.8 设备页（自设置页「局域网设备」分组整体移植）。

左侧导航新增【设备】：局域网设备发现/手动连接/隐藏恢复/手机网页接入管理，
从设置中独立出来，成为与传输、记录并列的一级页面。
署名：小囧同学
"""
from __future__ import annotations

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame,
                               QLineEdit, QSpinBox)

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
    """与设置页同款行控件（标签 + 右侧控件）。"""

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
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 20, 28, 16)
        lay.setSpacing(12)
        head = QHBoxLayout()
        t = QLabel("设备")
        t.setObjectName("h1")
        head.addWidget(t)
        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("muted")
        head.addWidget(self.count_lbl)
        head.addStretch(1)
        lay.addLayout(head)

        c, cl = card("已发现的设备", "同一局域网内运行 JDrop 的电脑；手机扫码接入的网页设备同样在此管理")
        lay.addWidget(c)
        self.member_view = member_view(self)
        self.member_view.setMinimumHeight(300)
        cl.addWidget(self.member_view)
        row = QHBoxLayout()
        row.addStretch(1)
        rb = button("刷新", "default", icon="refresh", fixed_width=84)
        rb.clicked.connect(lambda: (self.be.discovery.refresh_now(),
                                    QTimer.singleShot(1500, self.refresh_devices)))
        row.addWidget(rb)
        cl.addLayout(row)
        r = SettingRow("首页隐藏的设备", "首页右键删除的设备仍在这里检测；恢复后重新出现在首页")
        self.unhide_btn = button("恢复显示", "default", fixed_width=110)
        self.unhide_btn.clicked.connect(self._unhide_all)
        r.add(self.unhide_btn)
        cl.addWidget(r)

        c2, cl2 = card("手动连接", "对方未出现在列表时，按 IP 直接连接")
        lay.addWidget(c2)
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
        cl2.addWidget(r)
        r = SettingRow("纳入虚拟网卡", "虚拟机 / VPN 网段通常不需要")
        self.virtual_sw = Switch(bool(self.be.cfg.get("include_virtual_interfaces", False)))
        self.virtual_sw.toggled.connect(self._toggle_virtual)
        r.add(self.virtual_sw)
        cl2.addWidget(r)

        c3, cl3 = card("手机网页接入", "手机扫码零安装互传；仅限局域网")
        lay.addWidget(c3)
        r = SettingRow("允许手机扫码接入", "关闭后所有 /m 网页接口立即拒绝访问")
        self.mobile_sw = Switch(bool(self.be.cfg.get("mobile_web_enabled", True)))
        self.mobile_sw.toggled.connect(self._toggle_mobile)
        r.add(self.mobile_sw)
        cl3.addWidget(r)
        r = SettingRow("二维码与设备管理", "扫码接入 · 推送文件 · 断开设备")
        qb = button("手机互传", "primary", icon="qr", fixed_width=110)
        qb.clicked.connect(self.win.open_mobile_dialog)
        r.add(qb)
        cl3.addWidget(r)
        self.web_dev_label = QLabel("暂无网页设备接入")
        self.web_dev_label.setObjectName("muted")
        self.web_dev_label.setWordWrap(True)
        cl3.addWidget(self.web_dev_label)
        lay.addStretch(1)
        self.set_theme(self._theme)

    def set_theme(self, theme: str):
        self._theme = theme
        self.member_view._theme_name = theme
        self.member_view.viewport().update()

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh_devices()
        self.refresh_web_devices()

    # ---------------- 逻辑（自 SettingsPage 移植） ----------------
    def refresh_devices(self):
        peers = self.be.discovery.snapshot()
        rows = [dict(peer_id=p["id"], name=self.be.peer_display(p), peer=p,
                     ip=p["ip"], port=p["port"],
                     manual=p["id"].startswith("manual:")) for p in peers]
        self.member_view.model().set_rows(rows)
        web = len(self.be.mobile.snapshot())
        self.count_lbl.setText(f"局域网 {len(rows)} 台 · 网页 {web} 台")
        n = len(self.be.cfg.get("hidden_devices", []))
        self.unhide_btn.setText(f"恢复显示（{n}）" if n else "恢复显示")

    def refresh_web_devices(self):
        sessions = self.be.mobile.snapshot()
        if not sessions:
            self.web_dev_label.setText("暂无网页设备接入")
            return
        parts = [f"{s['name']}（{s['ip']} · {'在线' if s['online'] else '离线'}）"
                 for s in sessions]
        self.web_dev_label.setText("已接入：" + "、".join(parts))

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
        QTimer.singleShot(1500, self.refresh_devices)

    def _toggle_mobile(self, on: bool):
        self.be.cfg["mobile_web_enabled"] = on
        save_config(self.be.cfg)
        self.win.toast("手机接入已开启" if on else "手机接入已关闭，现有会话立即失效")
