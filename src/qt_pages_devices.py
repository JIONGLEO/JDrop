# -*- coding: utf-8 -*-
"""qt_pages_devices —— V4.14 设备管理中心（UI 专项重构）。

- 顶部统计胶囊条：电脑 / 手机在线 / 历史 / 隐藏 一目了然，可点击直达对应分区。
- 局域网电脑：卡片网格（Flow 自适应换行，窄窗口自动单列，绝不横向滚动），
  每卡展示头像、名称、系统、JDrop 版本、IP:端口、在线状态与操作入口。
- 手机网页设备：在线优先卡片化（含传输中 / 待收发角标），历史离线默认折叠。
- 手动连接：整合为单行紧凑连接面板；虚拟网卡开关同行收纳。
- 既有能力全部保留：搜索、恢复显示、刷新、断开 / 忘记 / 撤销授权、详情、
  本机信息复制、网络诊断、手机接入开关、二维码入口。
署名：小囧同学
"""
from __future__ import annotations

import time
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame,
                               QLineEdit, QSpinBox, QMessageBox, QGridLayout)

from qt_theme import palette
from qt_widgets import (button, Switch, SettingRow, Avatar, FlowLayout, chip, StatChip)
from qt_scaffold import PageScaffold
from qt_backend import save_config


def card(title: str = "", desc: str = "", parent=None):
    """统一组件库 Card，保留 (widget, layout) 返回形式。"""
    from qt_widgets import Card
    c = Card(title, desc, parent)
    return c, c.body()


class DevicesPage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.be = win.be
        self._theme = "light"
        self._hist_expanded = False   # 历史离线默认折叠
        from qt_widgets import SearchBox
        self.dev_search = SearchBox("搜索设备（名称 / IP）")
        self.dev_search.textChanged.connect(lambda _: self.refresh_all())
        self.dev_search.setFixedWidth(220)
        # 兼容旧引用（qt_app selftest 读 count_lbl 文本）
        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("muted")
        self.count_lbl.hide()

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        sc = PageScaffold("设备", "局域网电脑与扫码接入的手机，统一在这里管理",
                          actions=[self.dev_search])
        root.addWidget(sc)
        lay = sc.body()

        # ---------------- 统计胶囊条 ----------------
        stat = QHBoxLayout()
        stat.setSpacing(10)
        self.chip_pc = StatChip("电脑在线", 0, "info")
        self.chip_web = StatChip("手机在线", 0, "ok")
        self.chip_hist = StatChip("历史设备", 0, "muted")
        self.chip_hist.clicked.connect(self._toggle_web_fold)
        self.chip_hidden = StatChip("已隐藏", 0, "warn")
        self.chip_hidden.clicked.connect(self._unhide_all)
        for c_ in (self.chip_pc, self.chip_web, self.chip_hist, self.chip_hidden):
            stat.addWidget(c_)
        stat.addStretch(1)
        lay.addLayout(stat)

        # ---------------- 本机信息 ----------------
        c0, cl0 = card("本机信息", "")
        cl0.addWidget(self._build_self_card())
        lay.addWidget(c0)

        # ---------------- 局域网电脑 ----------------
        c, cl = card("局域网电脑", "同一局域网内运行 JDrop 的电脑，自动发现")
        lay.addWidget(c)
        self.pc_host = QWidget()
        self.pc_flow = FlowLayout(self.pc_host, hspace=10, vspace=10, min_item_w=300)
        cl.addWidget(self.pc_host)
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

        # ---------------- 手机网页设备 ----------------
        c2, cl2 = card("手机网页设备", "扫码接入的手机浏览器；历史离线设备默认折叠")
        lay.addWidget(c2)
        self.web_online_hdr = self._make_section_header("在线设备", 0, expandable=False)
        cl2.addWidget(self.web_online_hdr)
        self.web_host = QWidget()
        self.web_lay = FlowLayout(self.web_host, hspace=10, vspace=10, min_item_w=320)
        cl2.addWidget(self.web_host)
        self.web_hist_hdr = self._make_section_header("历史离线设备", 0, expandable=True)
        self.web_hist_hdr.clicked.connect(self._toggle_web_fold)
        cl2.addWidget(self.web_hist_hdr)
        self.web_hist_host = QWidget()
        self.web_hist_lay = FlowLayout(self.web_hist_host, hspace=10, vspace=10,
                                       min_item_w=320)
        self.web_hist_host.hide()
        cl2.addWidget(self.web_hist_host)

        # ---------------- 手动连接（紧凑面板） ----------------
        c3, cl3 = card("手动连接", "对方未出现在列表时，按 IP 直接连接")
        lay.addWidget(c3)
        crow = QHBoxLayout()
        crow.setSpacing(8)
        self.manual_ip = QLineEdit()
        self.manual_ip.setPlaceholderText("192.168.x.x")
        self.manual_ip.setFixedHeight(32)
        self.manual_ip.setMinimumWidth(180)
        crow.addWidget(self.manual_ip, 1)
        self.manual_port = QSpinBox()
        self.manual_port.setRange(1, 65535)
        self.manual_port.setValue(8765)
        self.manual_port.setFixedHeight(32)
        self.manual_port.setFixedWidth(84)
        crow.addWidget(self.manual_port)
        cb = button("连接", "primary", fixed_width=72)
        cb.clicked.connect(self.manual_connect)
        crow.addWidget(cb)
        crow.addSpacing(16)   # 与连接动作留出防误触间距
        vlbl = QLabel("纳入虚拟网卡")
        vlbl.setObjectName("muted")
        vlbl.setToolTip("虚拟机 / VPN 网段通常不需要")
        crow.addWidget(vlbl)
        self.virtual_sw = Switch(bool(self.be.cfg.get("include_virtual_interfaces", False)))
        self.virtual_sw.toggled.connect(self._toggle_virtual)
        crow.addWidget(self.virtual_sw)
        cl3.addLayout(crow)

        # ---------------- 手机网页接入 ----------------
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

    # ---------------- 本机信息 ----------------
    def _build_self_card(self) -> QWidget:
        """V4.14：本机卡——头像 + 名称/系统/版本徽标 + 网络网格 + 操作。"""
        import lan_core as _core
        be = self.be
        host = QWidget()
        v = QVBoxLayout(host)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(10)
        top = QHBoxLayout()
        top.setSpacing(12)
        self.self_avatar = Avatar(44, show_status=True)
        self.self_avatar.set_peer({"id": be.cfg.get("device_id", ""),
                                   "name": be.host_name}, self._theme, online=True)
        top.addWidget(self.self_avatar)
        tbox = QVBoxLayout()
        tbox.setSpacing(3)
        self.self_name = QLabel(be.host_name)
        self.self_name.setObjectName("dev_title")
        badge_row = QHBoxLayout()
        badge_row.setSpacing(6)
        plat = {"windows": "Windows", "macos": "macOS"}.get(
            _core.APP_PLATFORM, _core.APP_PLATFORM)
        badge_row.addWidget(chip(_core.APP_VERSION, "info"))
        badge_row.addWidget(chip(plat, "muted"))
        badge_row.addStretch(1)
        tbox.addWidget(self.self_name)
        tbox.addLayout(badge_row)
        top.addLayout(tbox, 1)
        top.addStretch(1)
        cb0 = button("复制本机信息", "default", icon="copy", fixed_width=130)
        cb0.clicked.connect(self._copy_self_info)
        top.addWidget(cb0)
        db = button("网络诊断", "default", icon="refresh", fixed_width=110)
        db.clicked.connect(self._run_diag)
        top.addWidget(db)
        v.addLayout(top)

        g = QGridLayout()
        g.setContentsMargins(0, 0, 0, 0)
        g.setHorizontalSpacing(18)
        g.setVerticalSpacing(4)
        self.self_lbls: dict = {}

        def put(r, c, name, value):
            nm = QLabel(name)
            nm.setObjectName("muted")
            val = QLabel(value)
            val.setObjectName("dev_ip")
            g.addWidget(nm, r, c * 2)
            g.addWidget(val, r, c * 2 + 1)
            self.self_lbls[name] = val

        put(0, 0, "发现服务", "检测中…")
        put(0, 1, "Web 传输", "")
        put(1, 0, "本机 IP", "")
        put(1, 1, "设备 ID", be.cfg.get("device_id", ""))
        self._self_grid = g
        v.addLayout(g)
        return host

    def _discovery_text(self) -> str:
        """发现服务状态友好化：不把 WinError 之类底层错误码直接怼到界面上。"""
        d = self.be.discovery
        if getattr(d, "listen_ready", False):
            return "UDP 正常"
        err = str(getattr(d, "listen_error", "") or "")
        if "10048" in err or "address" in err.lower():
            return "端口被占用（可能已有 JDrop 在运行）"
        if err:
            return "启动异常（详见网络诊断）"
        return "未启动"

    def refresh_self_card(self):
        if not hasattr(self, "self_lbls"):
            return
        be = self.be
        self.self_name.setText(be.host_name)
        self.self_avatar.set_peer({"id": be.cfg.get("device_id", ""),
                                   "name": be.host_name}, self._theme, online=True)
        self._set_val("发现服务", self._discovery_text(),
                      tip=str(getattr(self.be.discovery, "listen_error", "") or ""))
        self._set_val("Web 传输", f"TCP {be.http_port}" if be.http_port else "未启动")
        cards = getattr(be.discovery, "interfaces", []) or []
        ips = "、".join(str(c.get("IP", "")) for c in cards[:3]) if cards else "未知"
        if len(cards) > 3:
            ips += f" 等 {len(cards)} 个网卡"
        self._set_val("本机 IP", ips)

    def _set_val(self, key: str, text: str, tip: str = ""):
        """本机卡值：超长省略 + 完整内容进 tooltip（原始错误码只进 tooltip）。"""
        from qt_widgets import elide
        lb = self.self_lbls[key]
        full = tip or text
        lb.setToolTip(full if (len(text) > 26 or tip) else "")
        lb.setText(elide(text, 280, lb.font()))

    def _copy_self_info(self):
        """复制本机信息（不含授权令牌/密钥）。"""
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
        """一键网络诊断（只读）。"""
        self.be.diagnose(repair=False)
        self.win.switch("settings")
        self.win.settings_page.switch(3)   # 「网络诊断与修复」页签
        self.win.toast("正在后台检测，结果将显示在设置-网络诊断")

    # ---------------- 刷新 ----------------
    def showEvent(self, e):
        super().showEvent(e)
        self.refresh_all()

    def refresh_all(self):
        self.refresh_self_card()
        self.refresh_devices()
        self.refresh_web_devices()

    def refresh_devices(self):
        peers = self.be.discovery.snapshot()
        kw = self.dev_search.text().strip().lower() if hasattr(self, "dev_search") else ""
        if kw:
            peers = [p for p in peers if kw in self.be.peer_display(p).lower()
                     or kw in str(p.get("ip", "")).lower()]
        # 在线（有回包心跳）优先，其余按名称
        def _seen(p):
            return p.get("last_seen", 0)
        peers = sorted(peers, key=_seen, reverse=True)
        self._rebuild_flow(self.pc_flow, [self._pc_card(p) for p in peers],
                           empty_text="未发现局域网电脑\n另一台电脑打开 JDrop 即会自动出现"
                           if not kw else "无匹配结果")
        sess = self.be.mobile.snapshot()
        online = sum(1 for s in sess if s["online"])
        self.count_lbl.setText(f"局域网 {len(peers)} 台 · 手机在线 {online} 台 · "
                               f"历史 {len(sess) - online} 台")
        self.chip_pc.set_count(len(peers))
        self.chip_web.set_count(online)
        n = len(self.be.cfg.get("hidden_devices", []))
        self.chip_hidden.set_count(n)
        self.hidden_hint.setText(f"{n} 台设备已隐藏（点统计胶囊「已隐藏」可全部恢复）" if n else "")
        self.unhide_btn.setText(f"恢复显示（{n}）" if n else "恢复显示")
        self.unhide_btn.setEnabled(n > 0)

    def refresh_web_devices(self):
        """网页设备卡片化：在线优先，历史离线折叠；搜索过滤。"""
        sessions = self.be.mobile.snapshot()
        kw = self.dev_search.text().strip().lower() if hasattr(self, "dev_search") else ""
        online = [s for s in sessions if s["online"]]
        hist = [s for s in sessions if not s["online"]]
        if kw:
            _match = lambda s: (kw in s["name"].lower() or kw in str(s.get("ip", "")).lower()
                                or kw in str(s.get("platform", "")).lower())
            online = [s for s in online if _match(s)]
            hist = [s for s in hist if _match(s)]
        self.chip_hist.set_count(len(hist))
        if not online and not hist:
            self._rebuild_flow(self.web_lay, [], empty_text=(
                "暂无手机设备\n用手机浏览器扫首页二维码即可接入" if not kw else "无匹配结果"))
            self._rebuild_flow(self.web_hist_lay, [])
        else:
            self._rebuild_flow(self.web_lay,
                               [self._web_card(s, True) for s in online]
                               or [self._empty_card(
                                   "暂无在线手机\n手机扫首页二维码即可接入" if not kw else "无匹配结果")])
            self._rebuild_flow(self.web_hist_lay,
                               [self._web_card(s, False) for s in hist]
                               or [self._empty_card("暂无历史离线设备" if not kw else "无匹配结果")])
        self._set_section_count(self.web_online_hdr, len(online))
        self._set_section_count(self.web_hist_hdr, len(hist))
        self.web_hist_hdr.setVisible(len(hist) > 0)
        self.web_hist_host.setVisible(self._hist_expanded and len(hist) > 0)
        self._set_section_chevron(self.web_hist_hdr, self._hist_expanded)

    # ---------------- 卡片构建 ----------------
    def _rebuild_flow(self, flow: FlowLayout, widgets: list, empty_text: str = ""):
        from qt_widgets import clear_layout
        while flow.count():
            it = flow.takeAt(0)
            w = it.widget() if it else None
            if w:
                w.deleteLater()
        if not widgets:
            if empty_text:
                flow.addWidget(self._empty_card(empty_text))
        else:
            for w in widgets:
                flow.addWidget(w)
        host = flow.parent()
        if host is not None:
            host.updateGeometry()

    def _empty_card(self, text: str) -> QFrame:
        return self._empty_hint(text, palette(self._theme))

    def _pc_card(self, p: dict) -> QFrame:
        """局域网电脑卡片：头像 + 名称 + 系统/版本徽标 + IP:端口 + 操作。"""
        be = self.be
        name = be.peer_display(p)
        c = QFrame()
        c.setObjectName("devcard")
        c.setMinimumWidth(300)
        v = QVBoxLayout(c)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(10)
        av = Avatar(38)
        av.set_peer(dict(p), self._theme, online=True)
        top.addWidget(av)
        box = QVBoxLayout()
        box.setSpacing(4)
        nm = QLabel(name)
        nm.setObjectName("dev_title")
        nm.setTextInteractionFlags(Qt.TextSelectableByMouse)
        row = QHBoxLayout()
        row.setSpacing(6)
        ver = p.get("version") or ""
        plat = p.get("platform") or ""
        if plat:
            row.addWidget(chip(plat, "muted"))
        if ver:
            row.addWidget(chip(ver, "info"))
        if str(p.get("id", "")).startswith("manual:"):
            row.addWidget(chip("手动", "warn"))
        row.addStretch(1)
        box.addWidget(nm)
        box.addLayout(row)
        top.addLayout(box, 1)
        top.addStretch(1)
        v.addLayout(top)
        ip = QLabel(f"{p.get('ip', '?')}:{p.get('port', '?')}")
        ip.setObjectName("dev_ip")
        ip.setTextInteractionFlags(Qt.TextSelectableByMouse)
        v.addWidget(ip)
        act = QHBoxLayout()
        act.setSpacing(6)
        b1 = button("发消息", "soft", fixed_width=84)
        b1.clicked.connect(lambda _=False, pid=p.get("id", ""), dn=name:
                           self.win.goto_records(peer_id=pid, peer_name=dn))
        b2 = button("详情", "ghost", fixed_width=64)
        b2.clicked.connect(lambda _=False, pp=dict(p), dn=name: self._pc_detail(pp, dn))
        b3 = button("隐藏", "ghost", fixed_width=64)
        b3.clicked.connect(lambda _=False, pp=dict(p): self._hide_pc(pp))
        act.addWidget(b1)
        act.addWidget(b2)
        act.addWidget(b3)
        act.addStretch(1)
        dot = QLabel("●")
        dot.setObjectName("statchip_dot_ok")
        act.addWidget(dot)
        v.addLayout(act)
        return c

    def _pc_detail(self, p: dict, name: str):
        lines = [f"名称：{name}",
                 f"设备 ID：{p.get('id', '')}",
                 f"系统：{p.get('platform') or '未知'}",
                 f"JDrop 版本:{p.get('version') or '未知'}",
                 f"地址：{p.get('ip', '?')}:{p.get('port', '?')}",
                 f"状态：在线"]
        box = QMessageBox(self)
        box.setWindowTitle("设备详情")
        box.setText("\n".join(lines))
        box.setStandardButtons(QMessageBox.Close)
        box.exec()

    def _hide_pc(self, p: dict):
        """隐藏电脑设备（与首页右键同一逻辑，可在「已隐藏」恢复）。"""
        self.win.home_page._hide_dev({"id": p.get("id", "")})
        self.refresh_devices()

    def _web_card(self, s: dict, online_state: bool) -> QFrame:
        """网页设备卡片：在线含传输/待收发角标；操作直出，离线卡片置灰虚线。"""
        p = palette(self._theme)
        c = QFrame()
        c.setObjectName("devcard" if online_state else "devcard_off")
        c.setMinimumWidth(320)
        v = QVBoxLayout(c)
        v.setContentsMargins(14, 12, 14, 12)
        v.setSpacing(8)
        top = QHBoxLayout()
        top.setSpacing(10)
        av = Avatar(38, show_status=True)
        av.set_peer({"id": s.get("device_id") or s["id"], "name": s["name"]},
                    self._theme, online=online_state)
        top.addWidget(av)
        box = QVBoxLayout()
        box.setSpacing(4)
        nm = QLabel(s["name"])
        nm.setObjectName("dev_title")
        nm.setProperty("offline", "true" if not online_state else "false")
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(chip(s.get("platform") or "未知平台", "muted"))
        if online_state and s.get("transferring"):
            row.addWidget(chip("传输中", "info"))
        if s.get("outbox_count"):
            row.addWidget(chip(f"待收发 {s['outbox_count']}", "warn"))
        if not online_state and s.get("last_seen"):
            row.addWidget(chip("最近 " + time.strftime("%m-%d",
                            time.localtime(s["last_seen"])), "muted"))
        row.addStretch(1)
        box.addWidget(nm)
        box.addLayout(row)
        top.addLayout(box, 1)
        top.addStretch(1)
        v.addLayout(top)
        ip = QLabel(f"{s.get('ip') or 'IP 未知'} · {'在线' if online_state else '离线'}")
        ip.setObjectName("dev_ip")
        v.addWidget(ip)
        act = QHBoxLayout()
        act.setSpacing(6)
        b1 = button("详情", "ghost", fixed_width=64)
        b1.clicked.connect(lambda _=False, d=dict(s): self._web_detail(d))
        act.addWidget(b1)
        if online_state:
            b2 = button("断开", "ghost", fixed_width=64)
            b2.clicked.connect(lambda _=False, sid=s["id"]: self._disconnect(sid))
            act.addWidget(b2)
        b3 = button("忘记", "ghost", fixed_width=64)
        b3.clicked.connect(lambda _=False, sid=s["id"]: self._forget(sid))
        act.addWidget(b3)
        b4 = button("撤销授权", "danger_soft", fixed_width=88)
        b4.clicked.connect(lambda _=False, d=dict(s): self._revoke(d))
        act.addWidget(b4)
        act.addStretch(1)
        v.addLayout(act)
        return c

    # ---------------- 分区标题（沿用 V4.10-beta4 交互） ----------------
    def _empty_hint(self, text: str, p: dict) -> QFrame:
        """空状态占位卡片——居中虚线框。"""
        f = QFrame()
        f.setObjectName("emptyhint")
        vl = QVBoxLayout(f)
        vl.setContentsMargins(16, 18, 16, 18)
        lb = QLabel(text)
        lb.setObjectName("emptyhint_text")
        lb.setAlignment(Qt.AlignCenter)
        lb.setWordWrap(True)
        vl.addWidget(lb)
        return f

    def _make_section_header(self, title: str, count: int, expandable: bool):
        """可点击分区标题条（箭头 + 标题 + 数量徽标）。"""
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
        return hdr

    def _set_section_count(self, hdr, n: int):
        hdr._badge.setText(str(n))
        hdr._badge.setVisible(True)

    def _set_section_chevron(self, hdr, expanded: bool):
        # 展开=▾（向下），收起=▸（向右）
        hdr._chevron.setText("▾" if expanded else "▸")

    def _toggle_web_fold(self):
        """整行标题条 / 统计胶囊点击切换历史离线展开收起。"""
        self._hist_expanded = not self._hist_expanded
        self.web_hist_host.setVisible(self._hist_expanded and self.web_hist_lay.count() > 0)
        self._set_section_chevron(self.web_hist_hdr, self._hist_expanded)

    # ---------------- 既有功能（保持不变） ----------------
    def _web_detail_text(self, s: dict) -> str:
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
        """撤销网页授权——吊销长期凭证，设备需重新扫码。"""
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

    # ---------------- 主题 ----------------
    def set_theme(self, theme: str):
        self._theme = theme
        if hasattr(self, "self_avatar"):
            self.self_avatar.set_peer({"id": self.be.cfg.get("device_id", ""),
                                       "name": self.be.host_name}, theme, online=True)
        self.refresh_web_devices()
        self.refresh_devices()
