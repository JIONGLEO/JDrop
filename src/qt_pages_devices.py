# -*- coding: utf-8 -*-
"""qt_pages_devices —— V4.9.9 设备页（重设计）。

- 局域网电脑与网页设备分区展示，历史（离线）网页设备不再混入首页可选目录，
  统一在本页管理：断开 / 忘记 / 恢复显示 / 手动连接。
- 整页滚动，小窗口不裁切；刷新同时更新电脑与网页设备。
署名：小囧同学
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
import time
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame,
                               QLineEdit, QSpinBox, QScrollArea, QListWidget,
                               QListWidgetItem, QToolButton, QMenu, QMessageBox,
                               QGridLayout)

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
        self._hist_expanded = False   # V4.10-beta4：历史离线默认折叠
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
        # V4.10：设备搜索（同时过滤局域网电脑与网页设备）
        from qt_widgets import SearchBox
        self.dev_search = SearchBox("搜索设备（名称 / IP）")
        self.dev_search.textChanged.connect(lambda _: self.refresh_all())
        self.dev_search.setFixedWidth(220)
        head.addWidget(self.dev_search)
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

        # V4.10：本机信息卡片（头像/昵称/系统/版本/ID/网络/端口/服务状态 + 复制）
        c0, cl0 = card("本机信息", "")
        cl0.addWidget(self._build_self_card())
        row0 = QHBoxLayout()
        row0.addStretch(1)
        cb0 = button("复制本机信息", "default", icon="copy", fixed_width=130)
        cb0.clicked.connect(self._copy_self_info)
        row0.addWidget(cb0)
        db = button("网络诊断", "default", icon="refresh", fixed_width=110)
        db.clicked.connect(self._run_diag)
        row0.addWidget(db)
        cl0.addLayout(row0)
        lay.addWidget(c0)

        c, cl = card("局域网电脑", "同一局域网内运行 JDrop 的电脑，自动发现")
        lay.addWidget(c)
        self.member_view = member_view(self)
        # V4.10-beta3：列表高度随内容自适应、禁内层滚动条——消除
        # "方块上下滑动 + 整页滑动"双滚动嵌套（beta2 固定 220 高产生内滚）
        self.member_view.setMinimumHeight(56)
        self.member_view.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.member_view.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        cl.addWidget(self.member_view)
        # V4.10-beta3：底部操作条重做——刷新与恢复显示同行、间距规整，
        # 不再上下两行挤在一起（beta2 观感差）
        ops = QHBoxLayout()
        ops.setSpacing(10)
        self.hidden_hint = QLabel("")
        self.hidden_hint.setObjectName("muted")
        ops.addWidget(self.hidden_hint, 1)
        self.unhide_btn = button("恢复显示", "ghost", fixed_width=110)
        self.unhide_btn.clicked.connect(self._unhide_all)
        ops.addWidget(self.unhide_btn)
        rb = button("刷新", "default", icon="refresh", fixed_width=90)
        rb.clicked.connect(self.refresh_all)
        ops.addWidget(rb)
        cl.addLayout(ops)

        c2, cl2 = card("手机网页设备", "扫码接入的手机浏览器；历史离线设备默认折叠，可查看详情或撤销授权")
        lay.addWidget(c2)
        # V4.10-beta4：分区标题条重做——在线/历史各带箭头与数量徽标，
        # 整行可点展开收起，替代 beta3 光秃秃的 ghost 按钮
        self.web_online_hdr = self._make_section_header("在线设备", 0, expandable=False)
        cl2.addWidget(self.web_online_hdr)
        self.web_host = QWidget()
        self.web_lay = QVBoxLayout(self.web_host)
        self.web_lay.setContentsMargins(0, 2, 0, 4)
        self.web_lay.setSpacing(8)
        cl2.addWidget(self.web_host)
        self.web_hist_hdr = self._make_section_header("历史离线设备", 0, expandable=True)
        self.web_hist_hdr.clicked.connect(self._toggle_web_fold)
        cl2.addWidget(self.web_hist_hdr)
        self.web_hist_host = QWidget()
        self.web_hist_lay = QVBoxLayout(self.web_hist_host)
        self.web_hist_lay.setContentsMargins(0, 2, 0, 0)
        self.web_hist_lay.setSpacing(8)
        self.web_hist_host.hide()
        cl2.addWidget(self.web_hist_host)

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
    def _build_self_card(self) -> QWidget:
        """V4.10：本机紧凑信息网格（只读，实时刷新）。"""
        host = QWidget()
        g = QGridLayout(host)
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(18)
        g.setVerticalSpacing(4)
        self.self_lbls: dict = {}

        def put(r, c, name, value):
            nm = QLabel(name)
            nm.setObjectName("muted")
            val = QLabel(value)
            g.addWidget(nm, r, c * 2)
            g.addWidget(val, r, c * 2 + 1)
            self.self_lbls[name] = val

        import lan_core as _core
        be = self.be
        put(0, 0, "昵称", be.host_name)
        put(0, 1, "版本", _core.APP_VERSION)
        put(1, 0, "系统", {"windows": "Windows", "macos": "macOS"}.get(
            _core.APP_PLATFORM, _core.APP_PLATFORM))
        put(1, 1, "设备 ID", be.cfg.get("device_id", ""))
        put(2, 0, "发现服务", "UDP 正常" if getattr(be.discovery, "listen_ready", False)
            else (getattr(be.discovery, "listen_error", "") or "未启动"))
        put(2, 1, "Web 传输", f"TCP {be.http_port}" if be.http_port else "未启动")
        put(3, 0, "本机 IP", "")
        self._self_grid = g
        return host

    def refresh_self_card(self):
        """V4.10：刷新本机卡片动态值（端口 / 服务 / 网卡）。"""
        if not hasattr(self, "self_lbls"):
            return
        be = self.be
        self.self_lbls["昵称"].setText(be.host_name)
        self.self_lbls["发现服务"].setText(
            "UDP 正常" if getattr(be.discovery, "listen_ready", False)
            else (getattr(be.discovery, "listen_error", "") or "未启动"))
        self.self_lbls["Web 传输"].setText(f"TCP {be.http_port}" if be.http_port else "未启动")
        cards = getattr(be.discovery, "interfaces", []) or []
        ips = "、".join(str(c.get("IP", "")) for c in cards[:3]) if cards else "未知"
        if len(cards) > 3:
            ips += f" 等 {len(cards)} 个网卡"
        self.self_lbls.setdefault("本机 IP", QLabel(""))
        self.self_lbls["本机 IP"].setText(ips)

    def _copy_self_info(self):
        """V4.10：复制本机信息（不含授权令牌/密钥）。"""
        import lan_core as _core
        be = self.be
        lines = [f"{_core.APP_NAME} {_core.APP_VERSION}",
                 f"昵称：{be.host_name}",
                 f"系统：{_core.APP_PLATFORM}",
                 f"设备 ID：{be.cfg.get('device_id', '')}",
                 f"发现服务：{'UDP 正常' if getattr(be.discovery, 'listen_ready', False) else '异常'}",
                 f"Web 传输：TCP {be.http_port if be.http_port else '未启动'}",
                 "IP：" + "、".join(str(c.get('IP', '')) for c in (getattr(be.discovery, 'interfaces', []) or []))]
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText("\n".join(lines))
        self.win.toast("本机信息已复制（不含授权令牌）")

    def _run_diag(self):
        """V4.10：设备页一键网络诊断（只读）。"""
        self.be.diagnose(repair=False)
        self.win.switch("settings")
        self.win.settings_page.switch(3)   # 「网络诊断与修复」页签
        self.win.toast("正在后台检测，结果将显示在设置-网络诊断")

    def set_theme(self, theme: str):
        self._theme = theme
        self.member_view._theme_name = theme
        self.member_view.viewport().update()
        # V4.10-beta4：分区标题条随主题重涂
        for hdr in (getattr(self, "web_online_hdr", None),
                    getattr(self, "web_hist_hdr", None)):
            if hdr is not None:
                self._style_section_header(hdr)
        self.refresh_web_devices()

    def showEvent(self, e):
        super().showEvent(e)
        self.refresh_all()

    def refresh_all(self):
        """V4.9.9：刷新同时更新电脑与网页设备（旧实现固定 1500ms 只刷电脑）。"""
        self.refresh_self_card()
        self.refresh_devices()
        self.refresh_web_devices()

    def refresh_devices(self):
        peers = self.be.discovery.snapshot()
        kw = self.dev_search.text().strip().lower() if hasattr(self, "dev_search") else ""
        if kw:
            peers = [p for p in peers if kw in self.be.peer_display(p).lower()
                     or kw in str(p.get("ip", "")).lower()]
        rows = [dict(peer_id=p["id"], name=self.be.peer_display(p), peer=p,
                     ip=p["ip"], port=p["port"],
                     manual=p["id"].startswith("manual:")) for p in peers]
        self.member_view.model().set_rows(rows)
        # V4.10-beta3：高度 = 行数 × 行高（56）+ 边距，无内滚动
        self.member_view.setFixedHeight(max(1, len(rows)) * 56 + 4)
        sess = self.be.mobile.snapshot()
        online = sum(1 for s in sess if s["online"])
        self.count_lbl.setText(f"局域网 {len(rows)} 台 · 手机在线 {online} 台 · "
                               f"历史 {len(sess) - online} 台")
        n = len(self.be.cfg.get("hidden_devices", []))
        self.unhide_btn.setText(f"恢复显示（{n}）" if n else "恢复显示")

    def refresh_web_devices(self):
        """V4.10-beta3：卡片式渲染；在线与历史离线分组；搜索过滤。"""
        sessions = self.be.mobile.snapshot()
        kw = self.dev_search.text().strip().lower() if hasattr(self, "dev_search") else ""
        p = palette(self._theme)
        online = [s for s in sessions if s["online"]]
        hist = [s for s in sessions if not s["online"]]
        if kw:
            _match = lambda s: (kw in s["name"].lower() or kw in str(s.get("ip", "")).lower()
                                or kw in str(s.get("platform", "")).lower())
            online = [s for s in online if _match(s)]
            hist = [s for s in hist if _match(s)]

        for lay_, host_ in ((self.web_lay, self.web_host),
                            (self.web_hist_lay, self.web_hist_host)):
            while lay_.count():
                it = lay_.takeAt(0)
                w = it.widget()
                if w:
                    w.deleteLater()
        if not online and not hist:
            # 两者皆空：只显示一个合并空态，避免并列两个"暂无"占位符
            self.web_lay.addWidget(self._empty_hint(
                "暂无手机设备\n用手机浏览器扫首页二维码即可接入" if not kw else "无匹配结果", p))
        else:
            if not online:
                self.web_lay.addWidget(self._empty_hint(
                    "暂无在线手机\n手机扫首页二维码即可接入" if not kw else "无匹配结果", p))
            for s in online:
                self.web_lay.addWidget(self._web_card(s, p, online_state=True))
            if not hist:
                self.web_hist_lay.addWidget(self._empty_hint(
                    "暂无历史离线设备" if not kw else "无匹配结果", p))
        for s in hist:
            self.web_hist_lay.addWidget(self._web_card(s, p, online_state=False))
        # V4.10-beta4：分区标题条数量与箭头随状态更新
        self._set_section_count(self.web_online_hdr, len(online))
        self._set_section_count(self.web_hist_hdr, len(hist))
        # V4.11.0-beta1：无历史设备时隐藏“历史离线设备”标题，避免与空态提示叠加成“两个框”
        self.web_hist_hdr.setVisible(len(hist) > 0)
        self.web_hist_host.setVisible(self._hist_expanded and len(hist) > 0)
        self._set_section_chevron(self.web_hist_hdr, self._hist_expanded)

    def _empty_hint(self, text: str, p: dict) -> QFrame:
        """V4.11.0-beta1：空状态占位卡片——居中虚线框，明确层级而非裸文本。"""
        f = QFrame()
        f.setStyleSheet(
            f"QFrame {{ background: transparent;"
            f"border: 1px dashed {p['BORDER_STRONG']}; border-radius: 12px; }}")
        vl = QVBoxLayout(f)
        vl.setContentsMargins(16, 18, 16, 18)
        lb = QLabel(text)
        lb.setAlignment(Qt.AlignCenter)
        lb.setWordWrap(True)
        lb.setStyleSheet(f"color: {p['TEXT_2']}; font-size: 12px; background: transparent; border: none;")
        vl.addWidget(lb)
        return f

    def _make_section_header(self, title: str, count: int, expandable: bool):
        """V4.10-beta4：可点击分区标题条（箭头 + 标题 + 数量徽标）。"""
        from qt_widgets import ClickableFrame
        hdr = ClickableFrame()
        hdr.setObjectName("sechdr")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(4, 6, 4, 6)
        hl.setSpacing(8)
        chevron = QLabel("▾" if expandable else "")
        chevron.setObjectName("sec_chevron")
        chevron.setFixedWidth(14)
        chevron.setAlignment(Qt.AlignCenter)
        title_lbl = QLabel(title)
        title_lbl.setObjectName("sec_title")
        badge = QLabel(str(count))
        badge.setObjectName("sec_badge")
        badge.setAlignment(Qt.AlignCenter)
        hl.addWidget(chevron)
        hl.addWidget(title_lbl)
        hl.addWidget(badge)
        hl.addStretch(1)
        hdr._chevron = chevron
        hdr._title = title_lbl
        hdr._badge = badge
        hdr._expandable = expandable
        if not expandable:
            hdr.setCursor(Qt.ArrowCursor)
        self._style_section_header(hdr)
        return hdr

    def _style_section_header(self, hdr):
        p = palette(self._theme)
        hdr.setStyleSheet(
            f"QFrame#sechdr {{ background: transparent;"
            f"border-bottom: 1px solid {p['BORDER']}; }}"
            f"QLabel#sec_title {{ color: {p['TEXT']}; font-size: 13px; font-weight: 600;"
            f"background: transparent; border: none; }}"
            f"QLabel#sec_chevron {{ color: {p['TEXT_2']}; font-size: 13px;"
            f"background: transparent; border: none; }}"
            f"QLabel#sec_badge {{ color: {p['PRIMARY']}; background: {p['PRIMARY_SOFT']};"
            f"font-size: 11px; font-weight: 600; border-radius: 9px; padding: 1px 8px;"
            f"border: none; }}")

    def _set_section_count(self, hdr, n: int):
        hdr._badge.setText(str(n))
        hdr._badge.setVisible(True)

    def _set_section_chevron(self, hdr, expanded: bool):
        # 展开=▾（向下），收起=▸（向右）
        hdr._chevron.setText("▾" if expanded else "▸")

    def _web_card(self, s: dict, p: dict, online_state: bool) -> QFrame:
        """V4.10-beta3：网页设备卡片——红绿灯 + 名称/平台/IP + 操作按钮直出。"""
        c = QFrame()
        c.setObjectName("webcard")
        c.setStyleSheet(
            f"QFrame#webcard {{ background: {p['CARD']}; "
            f"border: 1px solid {p['BORDER']}; border-radius: 12px; }}")
        hl = QHBoxLayout(c)
        hl.setContentsMargins(14, 10, 14, 10)
        hl.setSpacing(12)
        dot = QLabel("●")
        dot.setStyleSheet(f"color: {'#16A34A' if online_state else '#D64545'};"
                          "font-size: 14px;")
        hl.addWidget(dot)
        info = QVBoxLayout()
        info.setSpacing(1)
        nm = QLabel(s["name"])
        nm.setStyleSheet(f"color: {p['TEXT']}; font-size: 13px; font-weight: 600;")
        meta_txt = f"{s.get('platform') or '未知平台'} · {s.get('ip') or 'IP 未知'} · " \
                   f"{'在线' if online_state else '离线'}"
        meta = QLabel(meta_txt)
        meta.setStyleSheet(f"color: {p['TEXT_2']}; font-size: 11px;")
        info.addWidget(nm)
        info.addWidget(meta)
        hl.addLayout(info, 1)
        b1 = button("详情", "ghost", fixed_width=64)
        b1.clicked.connect(lambda _=False, d=dict(s): self._web_detail(d))
        hl.addWidget(b1)
        if online_state:
            b2 = button("断开", "ghost", fixed_width=64)
            b2.clicked.connect(lambda _=False, sid=s["id"]: self._disconnect(sid))
            hl.addWidget(b2)
        b3 = button("忘记", "ghost", fixed_width=64)
        b3.clicked.connect(lambda _=False, sid=s["id"]: self._forget(sid))
        hl.addWidget(b3)
        b4 = button("撤销授权", "danger_soft", fixed_width=88)
        b4.clicked.connect(lambda _=False, d=dict(s): self._revoke(d))
        hl.addWidget(b4)
        return c

    def _toggle_web_fold(self):
        """V4.10-beta4：整行标题条点击切换历史离线展开/收起。"""
        self._hist_expanded = not self._hist_expanded
        self.web_hist_host.setVisible(self._hist_expanded)
        self._set_section_chevron(self.web_hist_hdr, self._hist_expanded)

    def _web_detail_text(self, s: dict) -> str:
        """V4.10：设备详情文本（只读展示，不含授权令牌/凭证）。"""
        dev = self.be.mobile.registry.get(s.get("device_id", "")) or {}
        return "\n".join([
            f"名称：{s.get('name', '')}",
            f"设备 ID：{s.get('device_id', '') or '未知'}",
            f"平台：{s.get('platform') or '未知'}",
            f"IP：{s.get('ip') or '未知'}",
            f"状态：{'在线' if s.get('online') else '离线'}",
            f"授权：{'已吊销' if dev.get('revoked') else '有效'}",
            f"首次接入：{time.strftime('%Y-%m-%d %H:%M', time.localtime(s.get('created', 0))) if s.get('created') else '未知'}",
            f"最近活跃：{time.strftime('%Y-%m-%d %H:%M', time.localtime(s.get('last_seen', 0))) if s.get('last_seen') else '未知'}",
        ])

    def _web_detail(self, s: dict):
        """V4.10：设备详情——只读展示会话信息（不含凭证）。"""
        box = QMessageBox(self)
        box.setWindowTitle("设备详情")
        box.setText(self._web_detail_text(s))
        box.setStandardButtons(QMessageBox.Close)
        box.exec()

    def _disconnect(self, sid: str):
        self.be.mobile.revoke(sid)
        self.win.toast("已断开该网页设备会话（授权已撤销）")
        self.refresh_all()

    def _revoke(self, s: dict):
        """V4.10：撤销网页授权——吊销长期凭证，设备需重新扫码。"""
        did = s.get("device_id", "")
        if not did:
            self.win.toast("该会话无长期身份，直接断开即可")
            return
        dev = self.be.mobile.registry.get(did) or {}
        if dev.get("revoked"):
            self.win.toast("该设备授权此前已撤销")
            return
        ret = QMessageBox.question(
            self, "撤销授权",
            f"撤销「{s['name']}」的授权后，其保存的登录凭证立即失效，"
            f"需要重新扫码接入。文件与消息历史仍保留。\n\n确认撤销？",
            QMessageBox.Yes | QMessageBox.No)
        if ret == QMessageBox.Yes:
            self.be.mobile.registry.revoke(did)
            self.be.mobile.forget_session(s["id"])
            self.win.toast("授权已撤销；设备需重新扫码接入")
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
