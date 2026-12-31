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
                               QLineEdit, QSpinBox, QMessageBox, QGridLayout, QStackedWidget,
                               QSizePolicy)

from qt_theme import palette
from qt_widgets import (button, Switch, SettingRow, Avatar, FlowLayout, chip, StatChip,
                        Segmented)
import qt_device_card as dcard
from qt_device_card import DeviceCard
from qt_scaffold import PageScaffold
from qt_backend import save_config


class DeviceRow(QFrame):
    """等宽设备卡片，名称、地址与操作分行。"""
    def __init__(self, d: dict, theme: str, actions: list, parent=None):
        super().__init__(parent)
        from PySide6.QtWidgets import QSizePolicy
        self.setObjectName("studio")
        self._d = dict(d)
        self.setFixedHeight(152)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 12)
        layout.setSpacing(8)
        head = QHBoxLayout()
        self.avatar = Avatar(40, show_status=False)
        self.set_theme(theme)
        head.addWidget(self.avatar)
        ident = QVBoxLayout()
        ident.setSpacing(2)
        def line(text, style):
            label = QLabel(str(text))
            label.setTextFormat(Qt.PlainText)
            label.setToolTip(str(text))
            label.setObjectName(style)
            label.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            return label
        ident.addWidget(line(d.get("name") or "未命名设备", "dev_title"))
        system = str(d.get("platform") or ("电脑" if d.get("kind")=="native" else "手机网页"))
        system = {"windows":"Windows","macos":"macOS","ios":"iOS","android":"Android"}.get(system.lower(), system)
        ident.addWidget(line("  ·  ".join(filter(None,[system, str(d.get("version") or "")])), "muted"))
        head.addLayout(ident, 1)
        online = bool(d.get("online"))
        status = QLabel("● 在线" if online else "离线")
        status.setObjectName("dev_online" if online else "dev_offline")
        head.addWidget(status)
        layout.addLayout(head)
        addr = str(d.get("ip") or "地址不可用")
        if d.get("port") and d.get("ip"):
            addr += ":" + str(d["port"])
        layout.addWidget(line(addr, "dev_ip"))
        row = QHBoxLayout()
        row.setSpacing(4)
        for i, (label, kind, cb, *enabled) in enumerate(actions):
            if i == 1:
                row.addStretch(1)
            b = button(label, kind, fixed_width=92 if len(label)>2 else 64)
            b.setEnabled(not enabled or bool(enabled[0]))
            b.clicked.connect(cb)
            row.addWidget(b)
        layout.addLayout(row)

    def set_theme(self, theme: str):
        self.avatar.set_peer({**self._d, "id": self._d.get("identity") or self._d.get("id", ""),
                              "name": self._d.get("name", "")}, theme,
                             online=bool(self._d.get("online")))


class WebDeviceRow(QFrame):
    """V5.3.1：手机网页设备紧凑列表行（单行 56px，头像/状态/地址/操作同排）。"""

    def __init__(self, d: dict, online: bool, actions: list, parent=None):
        super().__init__(parent)
        self.setObjectName("v3devrow")
        self._d = dict(d)
        self.setProperty("online", "true" if online else "false")
        self.setFixedHeight(56)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 6, 12, 6)
        row.setSpacing(10)
        self.avatar = Avatar(30, show_status=False)
        self.avatar.set_peer({**self._d, "id": self._d.get("identity") or self._d.get("sid", ""),
                              "name": self._d.get("name", "")},
                             getattr(parent, "_theme", "light") if parent else "light",
                             online=online)
        row.addWidget(self.avatar)
        info = QVBoxLayout()
        info.setSpacing(1)
        nm = QLabel(str(d.get("name") or "未命名手机"))
        nm.setObjectName("dev_title")
        nm.setTextFormat(Qt.PlainText)
        info.addWidget(nm)
        addr = str(d.get("ip") or "地址不可用")
        if d.get("port") and d.get("ip"):
            addr += ":" + str(d["port"])
        sub = QLabel(f"{'● 在线' if online else '离线'}  ·  {addr}")
        sub.setObjectName("dev_online" if online else "dev_offline")
        sub.setTextFormat(Qt.PlainText)
        sub.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        info.addWidget(sub)
        row.addLayout(info, 1)
        for label, kind, cb, *enabled in actions:
            b = button(label, kind, fixed_width=76 if len(label) > 2 else 56)
            b.setEnabled(not enabled or bool(enabled[0]))
            b.clicked.connect(cb)
            row.addWidget(b)


class WebEmptyBar(QFrame):
    """V5.3.1：轻量一行空态提示，替代大块虚线占位框。"""

    def __init__(self, text: str, parent=None, action=None):
        super().__init__(parent)
        self.setObjectName("v3applybar")
        self.setFixedHeight(40)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 4, 12, 4)
        row.setSpacing(8)
        lb = QLabel(text)
        lb.setObjectName("muted")
        row.addWidget(lb, 1)
        if action is not None:
            b = button("打开手机互传", "soft", fixed_width=110)
            b.clicked.connect(action)
            row.addWidget(b)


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
        self.dev_search.setFixedWidth(260)
        self.dev_search.setClearButtonEnabled(True)
        # 兼容旧引用（qt_app selftest 读 count_lbl 文本）
        self.count_lbl = QLabel("")
        self.count_lbl.setObjectName("muted")
        self.count_lbl.hide()

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 12, 24, 0)
        sc = PageScaffold("设备中心", "局域网与手机接入",
                          actions=[self.dev_search])
        sc.body().setContentsMargins(0, 12, 8, 18)
        root.addWidget(sc)
        lay = sc.body()

        # ---------------- 统计胶囊条 ----------------
        stat = QHBoxLayout()
        stat.setSpacing(10)
        self.chip_pc = StatChip("电脑在线", 0, "info")
        self.chip_web = StatChip("手机在线", 0, "ok")
        self.chip_hist = StatChip("历史设备", 0, "muted")
        self.chip_pc.clicked.connect(lambda: self.dev_tab.set_current("pc", emit=True))
        self.chip_web.clicked.connect(lambda: self.dev_tab.set_current("web", emit=True))
        self.chip_hist.clicked.connect(self._open_history)
        self.chip_hidden = StatChip("已隐藏", 0, "warn")
        self.chip_hidden.clicked.connect(self._unhide_all)
        for c_ in (self.chip_pc, self.chip_web, self.chip_hist, self.chip_hidden):
            stat.addWidget(c_)
        stat.addStretch(1)
        lay.addLayout(stat)

        # ---------------- 本机信息 ----------------
        c0, cl0 = card("本机信息", "")
        self.local_info = self._build_self_card()
        cl0.addWidget(self.local_info)
        fold = button("本机详情", "soft", fixed_width=100)
        fold.setCheckable(True)
        fold.toggled.connect(c0.setVisible)
        c0.hide()
        stat.addWidget(fold)
        lay.addWidget(c0)

        # ---------------- 设备切换（电脑 / 手机）+ 扁平列表（V5.0.2 全新布局） ----------------
        self.dev_tab = Segmented([("pc", "局域网电脑"), ("web", "手机网页设备")], "pc")
        self.dev_tab.changed.connect(self._show_tab)
        tabrow = QHBoxLayout()
        tabrow.setSpacing(10)
        tabrow.addWidget(self.dev_tab, 0, Qt.AlignLeft)
        tabrow.addStretch(1)
        self.hidden_hint = QLabel("")
        self.hidden_hint.setObjectName("muted")
        tabrow.addWidget(self.hidden_hint)
        self.unhide_btn = button("恢复显示", "ghost", fixed_width=110)
        self.unhide_btn.clicked.connect(self._unhide_all)
        tabrow.addWidget(self.unhide_btn)
        rb = button("刷新", "default", icon="refresh", fixed_width=90)
        rb.clicked.connect(self.refresh_all)
        tabrow.addWidget(rb)
        # V5.3.1：分页相关按钮同行右对齐，仅在本分页显示（避免无效按钮与竖向堆叠）
        self._for_card = button("手动连接", "soft", fixed_width=96)
        self._for_card.setCheckable(True)
        self._for_card.toggled.connect(lambda on: c3.setVisible(on))
        self._mobile_btn = button("手机接入", "soft", fixed_width=96)
        self._mobile_btn.setCheckable(True)
        self._mobile_btn.toggled.connect(lambda on: c4.setVisible(on))
        tabrow.insertWidget(tabrow.indexOf(rb), self._mobile_btn)
        tabrow.insertWidget(tabrow.indexOf(rb), self._for_card)
        lay.addLayout(tabrow)

        self.dev_stack = QStackedWidget()
        # 电脑页
        pc_page = QWidget()
        pcl = QVBoxLayout(pc_page)
        pcl.setContentsMargins(0, 4, 0, 0)
        pcl.setSpacing(6)
        self.pc_host = QWidget()
        self.pc_lay = FlowLayout(self.pc_host, hspace=14, vspace=14, min_item_w=312)
        self.pc_lay.setContentsMargins(0, 0, 0, 0)
        pcl.addWidget(self.pc_host)
        pcl.addStretch(1)
        # 手机页
        web_page = QWidget()
        wcl = QVBoxLayout(web_page)
        wcl.setContentsMargins(0, 4, 0, 0)
        wcl.setSpacing(6)
        self.web_online_hdr = self._make_section_header("在线设备", 0, expandable=False)
        wcl.addWidget(self.web_online_hdr)
        self.web_host = QWidget()
        self.web_lay = QVBoxLayout(self.web_host)
        self.web_lay.setContentsMargins(0, 0, 0, 0)
        self.web_lay.setSpacing(6)
        wcl.addWidget(self.web_host)
        self.web_hist_hdr = self._make_section_header("历史离线设备", 0, expandable=True)
        self.web_hist_hdr.clicked.connect(self._toggle_web_fold)
        wcl.addWidget(self.web_hist_hdr)
        self.web_hist_host = QWidget()
        self.web_hist_lay = QVBoxLayout(self.web_hist_host)
        self.web_hist_lay.setContentsMargins(0, 0, 0, 0)
        self.web_hist_lay.setSpacing(6)
        self.web_hist_host.hide()
        wcl.addWidget(self.web_hist_host)
        wcl.addStretch(1)
        self.dev_stack.addWidget(pc_page)
        self.dev_stack.addWidget(web_page)
        lay.addWidget(self.dev_stack, 1)

        # ---------------- 手动连接（仅电脑页可见的紧凑面板） ----------------
        c3, cl3 = card("手动连接", "对方未出现在列表时，按 IP 直接连接")
        c3.hide()
        lay.insertWidget(lay.indexOf(self.dev_stack), c3)
        self._c3 = c3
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

        # ---------------- 手机网页接入（仅手机页可见） ----------------
        c4, cl4 = card("手机网页接入", "手机扫码零安装互传；仅限局域网")
        c4.hide()
        lay.insertWidget(lay.indexOf(self.dev_stack), c4)
        self._c4 = c4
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
        """统一视图模型（身份去重 + 真实在线口径），三处页面共用同一数据源。"""
        kw = self.dev_search.text().strip().lower() if hasattr(self, "dev_search") else ""
        native, web_all = dcard.devices_of(self.be, include_offline_web=True)
        self._dev_cache = {"native": native, "web": web_all}
        if kw:
            native = [d for d in native
                      if kw in d["name"].lower() or kw in str(d.get("ip", "")).lower()]
        cards = [self._pc_card(d) for d in native]
        self._rebuild_flow(self.pc_lay, cards,
                           empty_text="未发现局域网电脑\n另一台电脑打开 JDrop 即会自动出现"
                           if not kw else "无匹配结果")
        online_pc = sum(1 for d in native if d["online"])
        online_web = sum(1 for d in web_all if d["online"])
        self.count_lbl.setText(f"局域网 {online_pc} 台 · 手机在线 {online_web} 台 · "
                               f"历史 {len(web_all) - online_web} 台")
        self.chip_pc.set_count(online_pc)
        self.chip_web.set_count(online_web)
        n = len(self.be.cfg.get("hidden_devices", []))
        self.chip_hidden.set_count(n)
        self.hidden_hint.setText(f"已隐藏 {n} 台" if n else "")
        self.unhide_btn.setText(f"恢复显示（{n}）" if n else "恢复显示")
        self._hidden_count = n
        self.unhide_btn.setVisible(n > 0 and self.dev_stack.currentIndex() == 0)

    def refresh_web_devices(self):
        """手机网页设备：统一 DeviceCard，在线优先，历史离线折叠；搜索过滤。"""
        cache = getattr(self, "_dev_cache", None)
        if cache is None:
            self.refresh_devices()
            cache = self._dev_cache
        sessions = list(cache["web"])
        kw = self.dev_search.text().strip().lower() if hasattr(self, "dev_search") else ""
        online = [s for s in sessions if s["online"]]
        hist = [s for s in sessions if not s["online"]]
        if kw:
            _match = lambda s: (kw in s["name"].lower() or kw in str(s.get("ip", "")).lower()
                                or kw in str(s.get("platform", "")).lower())
            online = [s for s in online if _match(s)]
            hist = [s for s in hist if _match(s)]
        self.chip_hist.set_count(len(hist))
        self._rebuild_list(self.web_lay,
                           [self._web_card(s, True) for s in online]
                           or [WebEmptyBar("暂无在线手机 · 扫二维码即可接入" if not kw else "无匹配结果",
                                           action=self.win.open_mobile_dialog)])
        self._rebuild_list(self.web_hist_lay,
                           [self._web_card(s, False) for s in hist])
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

    def _rebuild_list(self, lay, widgets: list):
        """V5.3.1：手机设备紧凑单列列表重建。"""
        from qt_widgets import clear_layout
        while lay.count():
            it = lay.takeAt(0)
            w = it.widget() if it else None
            if w:
                w.deleteLater()
        for w in widgets:
            lay.addWidget(w)

    def _empty_card(self, text: str) -> QFrame:
        return self._empty_hint(text, palette(self._theme))

    def _pc_card(self, d: dict) -> DeviceCard:
        """局域网电脑卡片（统一 DeviceCard）。在线可发消息，离线仅详情/隐藏。"""
        acts = [("发消息", "soft",
                 lambda _=False, dd=dict(d): self._open_messages(dd), d["online"])]
        acts.append(("详情", "ghost", lambda _=False, dd=dict(d): self._pc_detail(dd, dd["name"])))
        acts.append(("隐藏", "ghost", lambda _=False, dd=dict(d): self._hide_pc(dd)))
        return DeviceRow(d, theme=self._theme, actions=acts)

    def _open_messages(self, d):
        self.win.goto_records(peer_id=d["identity"], peer_name=d["name"])
        self.win.transfer_page.switch_primary("messages")

    def _pc_detail(self, p: dict, name: str):
        lines = [f"名称：{name}",
                 f"设备 ID：{p.get('id', '')}",
                 f"系统：{p.get('platform') or '未知'}",
                 f"JDrop 版本:{p.get('version') or '未知'}",
                  f"地址：{p.get('ip', '?')}:{p.get('port', '?')}",
                  f"状态：{'在线' if p.get('online') else '离线'}"]
        box = QMessageBox(self)
        box.setWindowTitle("设备详情")
        box.setText("\n".join(lines))
        box.setStandardButtons(QMessageBox.Close)
        box.exec()

    def _hide_pc(self, p: dict):
        """隐藏电脑设备（与首页右键同一逻辑，可在「已隐藏」恢复）。"""
        self.win.home_page._hide_dev({"id": p.get("id", "")})
        self.refresh_devices()

    def _web_card(self, d: dict, online_state: bool) -> DeviceCard:
        """手机网页设备卡片（统一 DeviceCard）。

        在线：推送文件 / 详情 / 断开；离线：详情 / 忘记 / 撤销授权。
        """
        acts = []
        if online_state:
            acts.append(("推送文件", "soft",
                         lambda _=False, dd=dict(d): self._push_to_web(dd)))
            acts.append(("断开", "ghost",
                         lambda _=False, dd=dict(d): self._disconnect_session(dd)))
        else:
            acts.append(("忘记", "ghost",
                         lambda _=False, dd=dict(d): self._forget(dd["sid"])))
            acts.append(("撤销授权", "danger_soft",
                         lambda _=False, dd=dict(d): self._revoke(dd)))
        acts.append(("详情", "ghost", lambda _=False, dd=dict(d): self._web_detail(dd)))
        return WebDeviceRow(d, online_state, acts, parent=self)

    def _push_to_web(self, d: dict):
        """向已接入手机推送文件（走真实 outbox 队列，非新建协议）。"""
        sid = d.get("sid") or ""
        if not sid or not d.get("online"):
            self.win.toast("该手机当前不在线，无法推送")
            return
        from PySide6.QtWidgets import QFileDialog
        files, _ = QFileDialog.getOpenFileNames(self, f"推送到「{d['name']}」")
        if not files:
            return
        try:
            self.be.mobile.push_files(sid, files)
            self.win.toast(f"已加入「{d['name']}」待领取队列（{len(files)} 个）")
        except Exception as e:
            self.win.toast("推送失败：" + str(e)[:60])
        self.refresh_all()

    def _disconnect_session(self, d: dict):
        """断开=结束当前会话；保留长期身份（下次打开网页可自动恢复）。"""
        sid = d.get("sid") or ""
        if not sid:
            self.win.toast("该设备当前没有活动会话")
            return
        self.be.mobile.revoke(sid)
        self.win.toast("已断开该手机的当前会话")
        self.refresh_all()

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

    def showEvent(self, e):
        super().showEvent(e)
        # V5.3.1：首次显示时同步分页按钮/展开面板显隐，防止出现无效按钮
        try:
            self._show_tab("web" if self.dev_stack.currentIndex() == 1 else "pc")
        except Exception:
            pass

    def _show_tab(self, key: str):
        """V5.0.2：电脑 / 手机 分页切换（V5.3.1：相关操作按钮随分页显隐，无无效按钮）。"""
        self.dev_stack.setCurrentIndex(0 if key == "pc" else 1)
        self.unhide_btn.setVisible(key == "pc" and getattr(self, "_hidden_count", 0) > 0)
        self.hidden_hint.setVisible(key == "pc")
        is_pc = key == "pc"
        if hasattr(self, "_for_card"):
            self._for_card.setVisible(is_pc)
            self._c3.setVisible(is_pc and self._for_card.isChecked())
        if hasattr(self, "_mobile_btn"):
            self._mobile_btn.setVisible(not is_pc)
            self._c4.setVisible((not is_pc) and self._mobile_btn.isChecked())

    def _open_history(self):
        self.dev_tab.set_current("web", emit=True)
        if not self._hist_expanded:
            self._toggle_web_fold()

    def _toggle_web_fold(self):
        """整行标题条 / 统计胶囊点击切换历史离线展开收起。"""
        self._hist_expanded = not self._hist_expanded
        self.web_hist_host.setVisible(self._hist_expanded and self.web_hist_lay.count() > 0)
        self._set_section_chevron(self.web_hist_hdr, self._hist_expanded)

    # ---------------- 既有功能（保持不变） ----------------
    @staticmethod
    def _ids(d: dict) -> tuple[str, str]:
        """统一设备字典 → (长期身份 device_id, 当前会话 sid)。

        兼容旧的 mobile.snapshot 形态（device_id / id）。
        """
        did = d.get("identity") or d.get("device_id") or ""
        sid = d.get("sid") or d.get("id") or ""
        return did, sid

    def _web_detail_text(self, s: dict) -> str:
        did, sid = self._ids(s)
        dev = self.be.mobile.registry.get(did) or {}
        online = s.get("online")
        if not online and s.get("last_seen"):
            online = (time.time() - float(s["last_seen"])) < 120
        lines = [f"名称：{s.get('name', '')}",
                 f"设备身份：{did or '未知'}",
                 f"当前会话：{sid or '无活动会话'}",
                 f"平台：{s.get('platform') or '未知'}",
                 f"IP：{s.get('ip') or '未知'}",
                 f"状态：{'在线' if online else '离线'}",
                 f"授权：{'已撤销' if dev.get('revoked') else ('有效' if dev else '未登记')}",
                 f"待领取文件：{int(s.get('pending', 0) or 0)} 个",
                 f"首次接入：{time.strftime('%Y-%m-%d %H:%M', time.localtime(s.get('created', 0))) if s.get('created') else '未知'}",
                 f"最近活跃：{time.strftime('%Y-%m-%d %H:%M', time.localtime(s.get('last_seen', 0))) if s.get('last_seen') else '未知'}"]
        if s.get("merged_sessions"):
            lines.append(f"合并会话：{s['merged_sessions'] + 1} 条（同一设备身份）")
        return "\n".join(lines)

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
        did, sid = self._ids(s)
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
            if sid:
                self.be.mobile.forget_session(sid)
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
        self.dev_tab.set_theme(theme)
        if hasattr(self, "self_avatar"):
            self.self_avatar.set_peer({"id": self.be.cfg.get("device_id", ""),
                                       "name": self.be.host_name}, theme, online=True)
        self.refresh_web_devices()
        self.refresh_devices()
