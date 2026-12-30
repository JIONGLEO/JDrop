# -*- coding: utf-8 -*-
"""qt_pages_home —— V4.9 传输首页（规范 §3 / §10.2）。

文件优先工作台：拖入/选择文件 → 选在线设备 → 发送；常驻真实二维码（无需点击），
接收请求首页审批，正在传输轻量进度条；文字/链接为次级入口。
设备列表按 device_id 增量更新，保留选中状态，不闪烁不跳选。
线程规则：网络/接口查询在后台线程，经 win.bridge.post 回主线程。
署名：小囧同学
"""
from __future__ import annotations

import os
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame,
                               QScrollArea, QStackedWidget, QProgressBar, QComboBox,
                               QFileDialog, QInputDialog, QSizePolicy, QMenu, QLineEdit,
                               QStyledItemDelegate)

import lan_core as core
import network_tools
from qt_theme import palette, PAGE_PAD_H, PAGE_PAD_V, SP_2, SP_3, SP_4
from qt_widgets import (button, icon_button, status_pill, status_led, hline, avatar_pixmap, Combo)
from qt_mobile_dialog import qr_pixmap
from qt_backend import human_size, save_config
from lan_core import (create_grant, http_post_json, load_requests, save_requests)

ACTIVE_STATES = ("排队", "等待同意", "等待接收", "发送中", "传输中", "已暂停", "校验中", "待发送")


class _AddrPopupDelegate(QStyledItemDelegate):
    """下拉列表里显示完整 'IP  网卡名'，而控件收起态只显示 IP。
    完整文本存于 Qt.UserRole+5；控件 itemText 为纯 IP，杜绝长别名/分隔符
    在窄控件里产生的 ClearType 彩色伪影与原生溢出箭头(▼)。"""
    def initStyleOption(self, option, index):
        super().initStyleOption(option, index)
        full = index.data(Qt.UserRole + 5)
        if full:
            option.text = full


class _DeviceRow(QFrame):
    """整行可点选的设备行；离线行点击只提示不选中。"""
    clicked = Signal(str)
    double = Signal(str)

    def __init__(self, dev: dict, theme: str):
        super().__init__()
        self.dev = dev
        self.setObjectName("devrow")
        self.setCursor(Qt.PointingHandCursor)
        self.setContextMenuPolicy(Qt.CustomContextMenu)  # V4.9.2 右键菜单
        lay = QHBoxLayout(self)
        lay.setContentsMargins(SP_3, SP_2, SP_3, SP_2)
        lay.setSpacing(SP_3)
        self.mark = QLabel("○")
        self.mark.setObjectName("dev_mark")
        self.mark.setFixedWidth(16)
        lay.addWidget(self.mark)
        icon = "pc" if dev["kind"] == "native" else "phone"
        self.ic = QLabel()
        self.ic.setFixedSize(18, 18)
        lay.addWidget(self.ic)
        self._icon_name = icon
        self._avatar = bool(dev.get("avatar_id"))   # V4.9.7：头像同步显示
        info = QVBoxLayout()
        info.setSpacing(3)
        # V4.15：与设备管理页 / 互传弹窗同口径——类型徽标 + 平台·版本 + 等宽 IP
        top_row = QHBoxLayout()
        top_row.setSpacing(6)
        self.nm = QLabel(dev["name"])
        self.nm.setObjectName("device_name")
        top_row.addWidget(self.nm)
        self.kind_chip = QLabel("电脑" if dev["kind"] == "native" else "手机网页")
        self.kind_chip.setObjectName("chip_info" if dev["kind"] == "native" else "chip_muted")
        top_row.addWidget(self.kind_chip)
        self.pend_chip = QLabel("")
        self.pend_chip.setObjectName("chip_warn")
        if dev.get("pending"):
            self.pend_chip.setText(f"待领取 {dev['pending']}")
            top_row.addWidget(self.pend_chip)
        top_row.addStretch(1)
        plat = dev.get("platform") or ("电脑" if dev["kind"] == "native" else "网页设备")
        ver = dev.get("version") or ""
        ip = dev.get("ip") or ""
        self.meta = QLabel(f"{plat} · {('JDrop ' + ver) if ver else '版本未知'}")
        self.meta.setObjectName("muted")
        self.ip_lbl = QLabel(ip)
        self.ip_lbl.setObjectName("dev_ip")
        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)
        meta_row.addWidget(self.meta)
        meta_row.addWidget(self.ip_lbl)
        meta_row.addStretch(1)
        info.addLayout(top_row)
        info.addLayout(meta_row)
        lay.addLayout(info, 1)
        self.pill = status_led(dev["online"])   # V4.10-beta2：红绿灯
        lay.addWidget(self.pill)
        self.set_theme(theme)

    def set_theme(self, theme: str):
        import qt_icons
        from PySide6.QtGui import QIcon
        p = palette(theme)
        if getattr(self, "_avatar", False):
            # V4.9.7：对方设置了头像则同步显示（与首页/消息一致），否则平台图标
            # V4.9.7.2：avatar_pixmap 在 qt_widgets（4.9.7.1 误从 avatar_library
            # 导入且为懒加载分支，真机有头像即 ImportError 崩溃）
            self.ic.setPixmap(avatar_pixmap(
                {"avatar_id": self.dev.get("avatar_id", ""),
                 "eye_color_id": self.dev.get("eye_color_id", ""),
                 "avatar_bg": self.dev.get("avatar_bg", "")},
                18, theme, self.devicePixelRatioF()))
        else:
            self.ic.setPixmap(qt_icons.icon_pixmap(self._icon_name, p["TEXT_2"], 18,
                                                   self.devicePixelRatioF()))
        self._apply_style(theme, self.dev.get("_selected", False))

    def _apply_style(self, theme: str, selected: bool):
        # V4.13.3：选中/离线状态改用 Qt 动态属性，样式全部由 build_qss 定义
        self.setProperty("selected", "true" if selected else "false")
        self.mark.setProperty("selected", "true" if selected else "false")
        self.nm.setProperty("offline", "false" if self.dev["online"] else "true")
        self.mark.setText("●" if selected else "○")
        for w in (self, self.mark, self.nm):
            w.style().unpolish(w)
            w.style().polish(w)

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.clicked.emit(self.dev["id"])

    def mouseDoubleClickEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.double.emit(self.dev["id"])


class HomePage(QWidget):
    def __init__(self, win):
        super().__init__()
        self.win = win
        self.be = win.be
        self._theme = "light"
        self.pending: list[str] = []
        self.selected: set[str] = set()
        self._dev_sig = ""
        self._rows: dict[str, _DeviceRow] = {}
        self._qr_url = ""
        self._expires = 0.0
        self._addr_loading = False

        root = QHBoxLayout(self)
        root.setContentsMargins(PAGE_PAD_H, PAGE_PAD_V, PAGE_PAD_H, PAGE_PAD_V)
        root.setSpacing(SP_4)
        root.addWidget(self._build_left(), 1)
        # V5.0.1：右侧「手机扫码连接」卡片整体套入滚动区——此前窗口偏矮时，卡片底部
        # 的地址 / 接入码 / 按钮被裁成半行（用户反馈"二维码显示不全"）。滚动后任何高度都完整可见。
        self._right_scroll = QScrollArea()
        self._right_scroll.setObjectName("qrScroll")
        self._right_scroll.setWidgetResizable(True)
        self._right_scroll.setFrameShape(QFrame.NoFrame)
        self._right_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._right_scroll.viewport().setAutoFillBackground(False)
        self._right_scroll.setFixedWidth(252)
        self._right_scroll.setWidget(self._build_right())
        root.addWidget(self._right_scroll)

        self._timer = QTimer(self)
        self._timer.setInterval(1000)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self.refresh_devices()
        self.refresh_active()
        self.refresh_requests()
        self._refresh_qr()
        self._load_addresses()

    # ------------------------------------------------------------------
    def _toggle_qr(self):
        show = self._right_scroll.isHidden()
        self._right_scroll.setVisible(show)
        self.qr_toggle.setText("收起扫码" if show else "手机扫码")

    def _undo_item(self):
        if self.pending:
            self.pending.pop()
            self._render_pending()

    def _build_left(self) -> QWidget:
        host = QWidget()
        lay = QVBoxLayout(host)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        # V4.9.8：顶部身份条——自己的头像、设备名、连接的网络与本机设备 ID
        self.me_bar = QFrame()
        self.me_bar.setObjectName("mebar")
        mb = QHBoxLayout(self.me_bar)
        mb.setContentsMargins(12, 8, 12, 8)
        mb.setSpacing(10)
        self.me_top_avatar = QLabel()
        self.me_top_avatar.setFixedSize(40, 40)
        self.me_top_avatar.setScaledContents(True)
        mb.addWidget(self.me_top_avatar)
        me_info = QVBoxLayout()
        me_info.setSpacing(1)
        self.me_top_name = QLabel(self.be.host_name)
        self.me_top_name.setObjectName("device_name")
        me_info.addWidget(self.me_top_name)
        self.me_top_net = QLabel("")
        self.me_top_net.setObjectName("muted")
        me_info.addWidget(self.me_top_net)
        mb.addLayout(me_info, 1)
        self.qr_toggle = button("收起扫码", "soft", fixed_width=100)
        self.qr_toggle.clicked.connect(self._toggle_qr)
        mb.addWidget(self.qr_toggle)
        lay.addWidget(self.me_bar)
        # V5.0.2：首页改为左右结构——左「发送」右「选择接收设备」，不再上下堆叠
        cols = QHBoxLayout()
        cols.setSpacing(16)
        send_col = QVBoxLayout()
        send_col.setSpacing(8)
        head = QHBoxLayout()
        t = QLabel("01   添加内容")
        t.setObjectName("h1")
        head.addWidget(t)
        head.addStretch(1)
        self.me_pill = status_pill("在线")
        head.addWidget(self.me_pill)
        self.me_name = QLabel(self.be.host_name)
        self.me_name.setObjectName("muted")
        self.me_name.hide()
        self.undo_item = button("移除末项", "ghost", fixed_width=92)
        self.undo_item.clicked.connect(self._undo_item)
        self.undo_item.hide()
        head.addWidget(self.undo_item)
        send_col.addLayout(head)

        # 拖放区
        self.drop = QFrame()
        self.drop.setObjectName("dropzone")
        self.drop.setAcceptDrops(True)
        self.drop.setCursor(Qt.PointingHandCursor)
        self.drop.setMinimumHeight(86)
        dl = QVBoxLayout(self.drop)
        dl.setContentsMargins(16, 12, 16, 12)
        dl.setSpacing(6)
        self.drop_title = QLabel("拖放文件或文件夹")
        self.drop_title.setAlignment(Qt.AlignCenter)
        self.drop_title.setObjectName("h2")
        from qt_icons import icon_pixmap
        emblem = QLabel()
        emblem.setPixmap(icon_pixmap("parcel", "#169C91", 44, self.devicePixelRatioF()))
        dl.addStretch(1)
        dl.addWidget(emblem, 0, Qt.AlignCenter)
        dl.addWidget(self.drop_title)
        row = QHBoxLayout()
        row.addStretch(1)
        self.pick_btn = button("选择文件", "soft", icon="file", fixed_width=104)
        self.pick_btn.clicked.connect(self._pick_files)
        row.addWidget(self.pick_btn)
        self.pick_dir_btn = button("选择文件夹", "soft", icon="folder", fixed_width=116)
        self.pick_dir_btn.clicked.connect(self._pick_folder)
        row.addWidget(self.pick_dir_btn)
        row.addStretch(1)
        dl.addLayout(row)
        dl.addStretch(1)
        self.drop.mousePressEvent = lambda e: self._pick_files() if e.button() == Qt.LeftButton else None
        self.drop.dragEnterEvent = lambda e: e.acceptProposedAction() if e.mimeData().hasUrls() else None
        self.drop.dropEvent = lambda e: self.add_dropped(
            [u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()])
        send_col.addWidget(self.drop, 0)   # V5.3 / U-04：紧凑拖放区，不再拉伸占满整列
        self.pending_lbl = QLabel("")
        self.pending_lbl.setObjectName("muted")
        self.pending_lbl.setWordWrap(True)
        self.pending_lbl.setCursor(Qt.PointingHandCursor)
        self.pending_lbl.mousePressEvent = lambda e: self._clear_pending()
        send_col.addWidget(self.pending_lbl)
        # V4.9.6：文件可携带文字备注（随传输送达，双方记录页显示）
        self.note_input = QLineEdit()
        self.note_input.setPlaceholderText("备注（随文件发送，可选，最多 200 字）")
        self.note_input.setMaxLength(200)
        self.note_input.setEnabled(False)   # V4.9.7：有待发文件才可用
        send_col.addWidget(self.note_input)

        
        sel_col = QVBoxLayout()
        sel_col.setSpacing(8)
        # 设备选择（右列）
        h = QLabel("02   选择接收设备")
        h.setObjectName("h2")
        sel_col.addWidget(h)
        self.dev_area = QScrollArea()
        self.dev_area.viewport().setAutoFillBackground(False)  # V4.9.1 深色防白块
        self.dev_area.setWidgetResizable(True)
        self.dev_area.setFrameShape(QFrame.NoFrame)
        self.dev_area.setMinimumHeight(120)
        self.dev_host = QWidget()
        self.dev_lay = QVBoxLayout(self.dev_host)
        self.dev_lay.setContentsMargins(0, 0, 4, 0)
        self.dev_lay.setSpacing(6)
        self.dev_lay.addStretch(1)
        self.dev_area.setWidget(self.dev_host)
        self.dev_host.setAutoFillBackground(False)  # V4.9.2 深色防白块
        sel_col.addWidget(self.dev_area, 1)

        from qt_widgets import FlowLayout as _Flow
        act = _Flow(hspace=8, vspace=6, min_item_w=80, uniform=False)
        self.sel_lbl = QLabel("已选 0 台")
        self.sel_lbl.setObjectName("muted")
        act.addWidget(self.sel_lbl)
        # V4.9.7：全选逻辑优化——一键全选在线设备，再点取消全选
        self.sel_all_btn = button("全选在线", "ghost", fixed_width=88)
        self.sel_all_btn.clicked.connect(self._toggle_all_online)
        act.addWidget(self.sel_all_btn)
        # （不用 addStretch：FlowLayout 左起排布，窄窗口自动换行，绝不与按钮重叠）
        self.text_btn = button("发文字", "ghost", icon="chat", fixed_width=92)
        self.text_btn.clicked.connect(self._send_text)
        act.addWidget(self.text_btn)
        self.send_btn = button("发送文件", "primary", icon="send", fixed_width=116)
        self.send_btn.clicked.connect(self._send)
        act.addWidget(self.send_btn)
        sel_col.addLayout(act)
        for section in (send_col, sel_col):
            panel = QFrame()
            panel.setObjectName("studio")
            section.setContentsMargins(14, 14, 14, 14)
            panel.setLayout(section)
            cols.addWidget(panel, 1)
        lay.addLayout(cols, 1)
        lay.addWidget(hline())

        # 接收请求（首页审批）
        self.req_host = QWidget()
        self.req_lay = QVBoxLayout(self.req_host)
        self.req_lay.setContentsMargins(0, 0, 0, 0)
        self.req_lay.setSpacing(6)
        lay.addWidget(self.req_host)

        # 正在传输（轻量条）
        ah = QHBoxLayout()
        at = QLabel("正在传输")
        at.setObjectName("h2")
        ah.addWidget(at)
        ah.addStretch(1)
        self.all_btn = button("全部记录", "ghost", fixed_width=88)
        self.all_btn.clicked.connect(lambda: self.win.switch("records"))
        ah.addWidget(self.all_btn)
        lay.addLayout(ah)
        self.act_host = QWidget()
        self.act_lay = QVBoxLayout(self.act_host)
        self.act_lay.setContentsMargins(0, 0, 0, 0)
        self.act_lay.setSpacing(6)
        lay.addWidget(self.act_host)
        return host

    def _build_right(self) -> QWidget:
        card = QFrame()
        card.setObjectName("qrcard")
        card.setMinimumWidth(238)   # V5.0.1：改固定宽为最小宽，随滚动视口自适应填满，右侧不再留缝
        lay = QVBoxLayout(card)
        lay.setContentsMargins(16, 14, 16, 12)
        lay.setSpacing(8)
        t = QLabel("手机扫码连接")
        t.setObjectName("h2")
        lay.addWidget(t)
        self.qr_stack = QStackedWidget()
        # 页0：二维码
        qr_page = QWidget()
        ql = QVBoxLayout(qr_page)
        ql.setContentsMargins(0, 0, 0, 0)
        ql.setSpacing(6)
        self.qr_label = QLabel()
        self.qr_label.setAlignment(Qt.AlignCenter)
        self.qr_label.setFixedSize(214, 214)
        self.qr_label.setScaledContents(True)
        self.qr_label.setObjectName("qr_surface")   # 扫码需纯白底，故意不随主题（qt_theme 白名单）
        ql.addWidget(self.qr_label, 0, Qt.AlignHCenter)
        self.url_label = QLabel()
        self.url_label.setObjectName("muted")
        # V4.15：地址单行显示（换行会被卡片高度截断成半行字），超出省略 + tooltip 全文
        self.url_label.setWordWrap(False)
        self.url_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        ql.addWidget(self.url_label)
        self.ttl_label = QLabel()
        self.ttl_label.setObjectName("muted")
        ql.addWidget(self.ttl_label)
        # V4.9.6：UDP 发现端口被占的可见警告（不占 err 页——手机配对仍可用）
        self.lan_warn = QLabel()
        self.lan_warn.setObjectName("alert")   # V4.15：统一告警条
        self.lan_warn.setWordWrap(True)
        self.lan_warn.hide()
        ql.addWidget(self.lan_warn)
        # V5.0.2：精简——去掉「复制地址 / 刷新」按钮，扫码即可；接入码自动轮换、过期自动重生成
        # V4.13.4：自定义 4 位数字接入码（保留）
        r1b = QHBoxLayout()
        self.custom_code = QLineEdit()
        self.custom_code.setPlaceholderText("自定义接入码")
        self.custom_code.setMaxLength(4)
        self.custom_code.setFixedWidth(96)
        self.custom_code.setFixedHeight(30)
        r1b.addWidget(self.custom_code, 1)
        self.code_set_btn = button("使用", "soft", fixed_width=72)
        self.code_set_btn.clicked.connect(self._set_pair_code)
        r1b.addWidget(self.code_set_btn)
        ql.addLayout(r1b)
        self.qr_stack.addWidget(qr_page)
        # 页1：服务未启用
        off_page = QWidget()
        ol = QVBoxLayout(off_page)
        ol.setContentsMargins(0, 8, 0, 8)
        ol.setSpacing(8)
        ol.addWidget(QLabel("手机接入服务已关闭"))
        self.enable_btn = button("开启手机接入", "primary", fixed_width=140)
        self.enable_btn.clicked.connect(self._enable_mobile)
        ol.addWidget(self.enable_btn, 0, Qt.AlignHCenter)
        ol.addStretch(1)
        self.qr_stack.addWidget(off_page)
        # 页2：网络/服务异常
        err_page = QWidget()
        el = QVBoxLayout(err_page)
        el.setContentsMargins(0, 8, 0, 8)
        el.setSpacing(8)
        # V4.15：异常态统一组件（图标 + 原因 + 重试），保留 err_label/retry_btn 引用
        from qt_widgets import ErrorState
        self.err_state = ErrorState("服务未能启动", "", self._retry_http, retry_text="重试")
        self.err_label = self.err_state.t
        self.err_desc = self.err_state.d
        self.retry_btn = self.err_state.retry
        el.addWidget(self.err_state)
        self.qr_stack.addWidget(err_page)
        lay.addWidget(self.qr_stack)
        lay.addWidget(hline())
        al = QLabel("扫码地址（多网卡可选）")
        al.setObjectName("muted")
        lay.addWidget(al)
        self.addr_combo = Combo()
        # V4.11.0：卡片固定宽 238、左右 margin 各 16 → 内宽仅 206；下拉最小宽度
        # 不得超过内宽，否则撑破卡片右边界。设小值(120)由布局拉伸填满卡片宽度。
        self.addr_combo.setMinimumWidth(120)
        self.addr_combo.setSizeAdjustPolicy(QComboBox.AdjustToContents)
        self.addr_combo.currentIndexChanged.connect(self._addr_changed)
        lay.addWidget(self.addr_combo)
        # V5.0.2：去掉「管理已接入设备」按钮——设备管理在「设备」页，首页只保留扫码
        notice = QLabel("⚠️ HTTP 明文传输：接入码是授权不是加密，仅可信局域网使用。")
        notice.setObjectName("muted")
        notice.setWordWrap(True)
        lay.addWidget(notice)
        lay.addStretch(1)
        return card

    # ------------------------------------------------------------------
    def set_theme(self, theme: str):
        self._theme = theme
        # V4.13.3：容器样式已收进 qt_theme.build_qss，主题切换由应用层 stylesheet 重刷
        for row in self._rows.values():
            row.set_theme(theme)
        self._style_mebar(theme)
        self._render_top_me(theme)   # V4.9.8：身份条随主题
        self.refresh_active()
        self.refresh_requests()

    def _style_mebar(self, theme: str):
        # V4.13.3：mebar 样式已在全局 QSS，不再内联着色
        return

    def _render_top_me(self, theme: str):
        """V4.9.8：身份条数据（头像/设备名/网络/设备 ID）。"""
        self.me_top_avatar.setPixmap(avatar_pixmap(
            {"avatar_id": self.be.cfg.get("avatar_id", ""),
             "eye_color_id": self.be.cfg.get("eye_color_id", ""),
             "avatar_bg": self.be.cfg.get("avatar_bg", "")},
            40, theme, self.devicePixelRatioF()))
        self.me_top_name.setText(self.be.host_name)
        ip = self._bind_ip() or core.get_default_ip() or "未连接"
        did = str(self.be.cfg.get("device_id", ""))
        self.me_top_net.setText(f"{ip} · 设备 ID {did[:8]}")

    # ------------------------------------------------------------------
    # 文件与发送
    # ------------------------------------------------------------------
    def add_dropped(self, files: list):
        files = [f for f in files if f and Path(f).exists()]
        if not files:
            return
        self.pending.extend(files)
        self._render_pending()

    def _pick_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "选择要发送的文件")
        if files:
            self.add_dropped(files)

    def _pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "选择要发送的文件夹")
        if d:
            self.add_dropped([d])

    def _render_pending(self):
        # V4.9.7：备注框仅在有待发文件时可用（避免误以为能单独发备注）
        self.undo_item.setVisible(bool(self.pending))
        self.note_input.setEnabled(bool(self.pending))
        if not self.pending:
            self.pending_lbl.setText("")
            self.drop_title.setText("拖放文件或文件夹")
            return
        total = 0
        for f in self.pending:
            p = Path(f)
            try:
                total += sum(x.stat().st_size for x in p.rglob("*") if x.is_file()) if p.is_dir() else p.stat().st_size
            except OSError:
                pass
        names = "、".join(Path(f).name for f in self.pending[:3])
        more = f" 等 {len(self.pending)} 项" if len(self.pending) > 3 else ""
        self.pending_lbl.setText(f"待发送：{names}{more} · 共 {human_size(total)}　（点击此处清空）")
        self.drop_title.setText(f"已选 {len(self.pending)} 项 · {human_size(total)}")

    def _clear_pending(self):
        if self.pending:
            from qt_dialogs import confirm
            # V4.9.7：清空待发清单二次确认（与"点击选择"语义区分防误触）
            if not confirm(self, "清空待发送", "清空当前待发送的文件清单？不影响已发送任务。",
                           ok_text="清空", danger=True, theme=self._theme):
                return
        self.pending = []
        self.note_input.clear()
        self._render_pending()

    def _send(self):
        if not self.pending:
            self.win.toast("请先拖入或选择文件")
            return
        targets = self._online_selected()
        if not targets:
            self.win.toast("请先选择至少一台在线设备")
            return
        names = {d["id"]: d["name"] for d in self.be.device_directory()}
        note = self.note_input.text().strip()
        self.be.build_and_start_async(list(self.pending),
                                      {t: {"name": names.get(t, t)} for t in targets},
                                      message=note)
        self.win.toast(f"已提交发送给 {len(targets)} 台设备")
        # V4.9.8：发送成功直接清空清单（清空确认框只用于手动点击场景，
        # 旧实现每次发送后都被误问一次）
        self.pending = []
        self.note_input.clear()
        self._render_pending()

    def _send_text(self):
        targets = self._online_selected()
        if not targets:
            self.win.toast("请先选择至少一台在线设备")
            return
        text, ok = QInputDialog.getMultiLineText(self, "发文字 / 链接",
                                                 "发送给已选在线设备（短文本或链接）：")
        if not ok or not text.strip():
            return
        ok2, msg = self.be.send_text_to(self.be.cfg["device_id"], self.be.host_name,
                                        targets, text.strip())
        self.win.toast(msg)

    def _online_selected(self) -> list:
        out = []
        for d in self.be.device_directory():
            if d["id"] in self.selected and d["online"]:
                out.append(d["id"])
        return out

    # ------------------------------------------------------------------
    # 设备列表（增量）
    # ------------------------------------------------------------------
    def refresh_devices(self):
        dirs = self.be.device_directory()
        # V4.9.2：首页删除=本地隐藏，不影响设置页检测；备注优先显示
        hidden = set(self.be.cfg.get("hidden_devices", []))
        dirs = [d for d in dirs if d["id"] not in hidden]
        # V4.15：接收目标只列「真正在线且可接收」的设备——
        # 电脑在线口径已改为按心跳判定（旧版恒为在线，离线/手工条目会混入），
        # 手机额外排除已撤销授权。离线设备请到【设备】页管理。
        dirs = [d for d in dirs if d.get("online") and not d.get("revoked")]
        notes = self.be.cfg.get("notes", {})
        for d in dirs:
            d["name"] = notes.get(d.get("ip")) or notes.get(d["id"]) or d["name"]
        dirs.sort(key=lambda d: (not d["online"], d["name"]))
        # V4.9.9：离线设备立即移出已选集合（不再计入"已选 N 台"，
        # 恢复在线也不会无感重新加入发送目标）
        online_ids = {d["id"] for d in dirs if d["online"]}
        if self.selected - online_ids:
            self.selected &= online_ids
        # V4.9.8：签名纳入头像字段——对端换头像后设备行立即刷新
        sig = "|".join(f"{d['id']}:{int(d['online'])}:{d['name']}:"
                       f"{d.get('avatar_id', '')}:{d.get('eye_color_id', '')}:"
                       f"{d.get('avatar_bg', '')}"
                       for d in dirs)
        self.me_name.setText(self.be.host_name)
        if sig != self._dev_sig:
            self._dev_sig = sig
            scroll = self.dev_area.verticalScrollBar().value()
            while self.dev_lay.count():
                item = self.dev_lay.takeAt(0)
                w = item.widget()
                if w:
                    w.deleteLater()
            self._rows = {}
            if not dirs:
                lb = QLabel("暂无其他设备。同一局域网的电脑会自动出现；手机扫右侧二维码接入。")
                lb.setObjectName("muted")
                lb.setWordWrap(True)
                self.dev_lay.addWidget(lb)
            for d in dirs:
                d["_selected"] = d["id"] in self.selected
                row = _DeviceRow(d, self._theme)
                row.clicked.connect(self._toggle_dev)
                row.double.connect(self._open_chat)
                row.customContextMenuRequested.connect(
                    lambda pos, r=row: self._dev_menu(r, pos))
                self.dev_lay.addWidget(row)
                self._rows[d["id"]] = row
            self.dev_lay.addStretch(1)
            self.dev_area.verticalScrollBar().setValue(scroll)
        else:
            for d in dirs:
                row = self._rows.get(d["id"])
                if row:
                    row.dev = dict(d, _selected=d["id"] in self.selected)
        # 选中集合清理：已消失设备移除
        alive = {d["id"] for d in dirs}
        self.selected &= alive
        self.sel_lbl.setText(f"已选 {len(self.selected)} 台")
        self.send_btn.setEnabled(bool(self._online_selected()))

    def _toggle_all_online(self):
        """V4.9.7：全选/取消全选在线设备（多选逻辑优化）。"""
        online = [d["id"] for d in self.be.device_directory()
                  if d.get("online") and d["id"] not in set(self.be.cfg.get("hidden_devices", []))]
        if online and not set(online) - self.selected:
            self.selected.clear()   # 已全选 → 取消全选
        else:
            self.selected = set(online)
        self._dev_sig = ""
        self.refresh_devices()

    def _toggle_dev(self, did: str):
        dev = next((d for d in self.be.device_directory() if d["id"] == did), None)
        if dev is None:
            return
        if not dev["online"]:
            self.win.toast(f"{dev['name']} 当前离线，不能发送；上线后再选")
            return
        if did in self.selected:
            self.selected.discard(did)
        else:
            self.selected.add(did)
        row = self._rows.get(did)
        if row:
            row.dev["_selected"] = did in self.selected
            row._apply_style(self._theme, did in self.selected)
        self.sel_lbl.setText(f"已选 {len(self.selected)} 台")
        self.send_btn.setEnabled(bool(self._online_selected()))

    def _dev_menu(self, row, pos):
        dev = row.dev
        mm = QMenu(self)
        mm.addAction("查看往来记录", lambda: self._open_chat(dev["id"]))
        mm.addAction("备注", lambda: self._edit_note(dev))
        mm.addAction("从首页删除", lambda: self._hide_dev(dev))
        mm.exec(row.mapToGlobal(pos))

    def _peer_records(self, dev):
        self.win.goto_records(peer_id=dev.get("id", ""), peer_name=dev.get("name", ""))

    def _edit_note(self, dev):
        notes = self.be.cfg.setdefault("notes", {})
        old = notes.get(dev.get("ip")) or notes.get(dev["id"]) or ""
        text, ok = QInputDialog.getText(self, "编辑设备备注",
                                        f"为 {dev['name']} 设置备注（留空清除）：", text=old)
        if not ok:
            return
        val = text.strip()
        notes[dev["id"]] = val
        if dev.get("ip"):
            notes[dev["ip"]] = val
        save_config(self.be.cfg)
        self._dev_sig = ""
        self.refresh_devices()
        self.win.toast("备注已保存" if val else "备注已清除")

    def _hide_dev(self, dev):
        lst = self.be.cfg.setdefault("hidden_devices", [])
        if dev["id"] not in lst:
            lst.append(dev["id"])
        save_config(self.be.cfg)
        self.selected.discard(dev["id"])
        self._dev_sig = ""
        self.refresh_devices()
        self.win.toast("已从首页删除；设置 → 局域网设备中仍可检测并恢复显示")

    def _open_chat(self, did: str):
        """V4.9.7：双击设备直达记录页（按 device_id 过滤往来记录）。"""
        dev = next((d for d in self.be.device_directory() if d["id"] == did), None)
        if dev is None:
            return
        self.win.goto_records(peer_id=did, peer_name=dev.get("name", ""))

    # ------------------------------------------------------------------
    # 接收请求 / 正在传输
    # ------------------------------------------------------------------
    def refresh_requests(self):
        reqs = [r for r in load_requests() if r.get("state") == "等待确认"]
        try:
            gw_items = list(getattr(self.be.federation, "pending_offer", {}).items())
        except Exception:
            gw_items = []
        ignored = getattr(self.win, "_gwtrust_ignored", set())
        gw_show = [(g, t) for g, t in gw_items[:2] if g not in ignored]
        # V4.9.7a：文件撤回确认卡片（4.9.6 删除对话弹窗时把入口带走了）
        # V4.9.8：不再截断前 2 条——漏显的撤回请求会无限等待
        recalls = self.be.recall_pending()
        # V4.9.5：内容签名不变则不重建——旧实现每个进度事件（120ms）都
        # deleteLater 重建卡片，按钮在 press/release 之间被销毁，点击丢失
        sig = (tuple((r.get("task_id", ""), r.get("sent_at", 0)) for r in reqs[:3]),
               tuple(g for g, _ in gw_show),
               tuple((r.get("file_id", ""), r.get("status", "")) for r in recalls))
        if sig == getattr(self, "_req_sig", None):
            return
        self._req_sig = sig
        while self.req_lay.count():
            item = self.req_lay.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        p = palette(self._theme)
        for rc in recalls:
            card = QFrame()
            card.setObjectName("reqcard")
            card.setProperty("accent", "warn")
            card.style().unpolish(card); card.style().polish(card)

            rl = QHBoxLayout(card)
            rl.setContentsMargins(12, 8, 12, 8)
            lb = QLabel(f"撤回请求：{rc.get('sender_name', '对方')} 想撤回已发送的 "
                        f"「{rc.get('name', '')}」（允许后文件移入回收站）")
            lb.setWordWrap(True)
            rl.addWidget(lb, 1)
            okb = button("允许撤回", "primary", fixed_width=88)
            okb.clicked.connect(lambda _, f=rc.get("file_id", ""): self._recall_allow(f))
            rl.addWidget(okb)
            nob = button("拒绝", "ghost", fixed_width=64)
            nob.clicked.connect(lambda _, f=rc.get("file_id", ""): self._recall_deny(f))
            rl.addWidget(nob)
            self.req_lay.addWidget(card)
        for req in reqs[:3]:
            card = QFrame()
            card.setObjectName("reqcard")
            card.setProperty("accent", "primary")
            rl = QHBoxLayout(card)
            rl.setContentsMargins(12, 8, 12, 8)
            files = req.get("files", [])
            total = sum(int(f.get("size", 0)) for f in files)
            lb = QLabel(f"接收请求：{req.get('from_name', '对方')} 想发送 "
                        f"{len(files)} 个文件（{human_size(total)}）")
            lb.setWordWrap(True)
            rl.addWidget(lb, 1)
            okb = button("接受", "primary", fixed_width=64)
            okb.clicked.connect(lambda _, r=req: self._allow(r))
            rl.addWidget(okb)
            nob = button("拒绝", "ghost", fixed_width=64)
            nob.clicked.connect(lambda _, r=req: self._deny(r))
            rl.addWidget(nob)
            self.req_lay.addWidget(card)
        # V4.9.4：跨网关信任请求常驻卡片（之前只有一闪而过的 Toast/模态框，用户"找不到"）
        for gw_id, t in gw_show:
            name = (t or {}).get("name") or gw_id[:8]
            card = QFrame()
            card.setObjectName("reqcard")
            card.setProperty("accent", "warn")
            card.style().unpolish(card); card.style().polish(card)

            rl = QHBoxLayout(card)
            rl.setContentsMargins(12, 8, 12, 8)
            lb = QLabel(f"信任请求：电脑「{name}」想与本机建立网关信任（用于跨网关设备互传）")
            lb.setWordWrap(True)
            rl.addWidget(lb, 1)
            okb = button("信任", "primary", fixed_width=64)
            okb.clicked.connect(lambda _, g=gw_id, n=name: self._gw_trust(g, n))
            rl.addWidget(okb)
            nob = button("忽略", "ghost", fixed_width=64)
            nob.clicked.connect(lambda _, g=gw_id: self._gw_ignore(g))
            rl.addWidget(nob)
            self.req_lay.addWidget(card)
        self.req_host.setVisible(self.req_lay.count() > 0)

    def _recall_allow(self, fid: str):
        # V4.9.8：确认走后台线程，结果经 recall_done 事件回 UI（不再冻结窗口）
        self.be.respond_recall(fid, True)
        self.win.toast("撤回确认已提交…")

    def _recall_deny(self, fid: str):
        self.be.respond_recall(fid, False)
        self.win.toast("撤回确认已提交…")

    def _gw_trust(self, gw_id: str, name: str):
        if self.be.federation.confirm_trust(gw_id):
            self.win.toast(f"已信任网关 {name}")
        self.win._gwtrust_ignored.discard(gw_id)
        self.refresh_requests()

    def _gw_ignore(self, gw_id: str):
        self.win._gwtrust_ignored.add(gw_id)
        self.refresh_requests()

    def _allow(self, req: dict):
        grant = create_grant(req["task_id"], req["from_id"], self.be.cfg["device_id"],
                             req.get("files", []), message=str(req.get("message", "")))
        if str(req.get("from_id", "")).startswith("web:"):
            reqs = load_requests()
            for r in reqs:
                if r.get("task_id") == req["task_id"]:
                    r["state"] = "已允许"
            save_requests(reqs)
            self.win.toast("已允许手机上传，等待对方开始传输")
        else:
            peer = self.be.discovery.get_peer(req["from_id"])
            # V4.9.5：对端离线/回调失败时保留请求并提示（旧实现静默删卡，
            # 用户以为已接受，发送方苦等 300 秒后失败）
            if peer is None:
                self.win.toast("对方当前离线，请求已保留；对方上线后再处理")
                return
            try:
                http_post_json(peer["ip"], peer["port"], "/api/request/callback", {
                    "task_id": req["task_id"], "to_id": self.be.cfg["device_id"],
                    "decision": "allow", "grant_id": grant["grant_id"]})
            except Exception as e:
                self.win.toast(f"回调失败：{e}，请求已保留")
                return
            save_requests([r for r in load_requests() if r["task_id"] != req["task_id"]])
        self.refresh_requests()

    def _deny(self, req: dict):
        if str(req.get("from_id", "")).startswith("web:"):
            reqs = load_requests()
            for r in reqs:
                if r.get("task_id") == req["task_id"]:
                    r["state"] = "已拒绝"
            save_requests(reqs)
        else:
            peer = self.be.discovery.get_peer(req["from_id"])
            if peer is None:
                self.win.toast("对方当前离线，请求已保留；对方上线后再处理")
                return
            try:
                http_post_json(peer["ip"], peer["port"], "/api/request/callback", {
                    "task_id": req["task_id"], "to_id": self.be.cfg["device_id"],
                    "decision": "deny"})
            except Exception as e:
                self.win.toast(f"回调失败：{e}，请求已保留")
                return
            save_requests([r for r in load_requests() if r["task_id"] != req["task_id"]])
        self.win.toast("已拒绝")
        self.refresh_requests()

    def refresh_active(self):
        tasks = [t for t in self.be.tasks.all_tasks() if t["status"] in ACTIVE_STATES]
        tasks += list(self.be.incoming_views.values())
        show = tasks[:3]
        # V4.9.5：任务集合/状态不变时只原位更新进度条，不重建行——
        # 旧实现每 120ms 全量重建，"取消"按钮点击丢失
        # V4.9.6：签名纳入文件数与目标名——目录传输中途追加文件、
        # incoming_views 目标改名时行标签不再陈旧
        sig = tuple((t.get("task_id", ""), t.get("status", ""),
                     t.get("direction", ""), len(t.get("files", [])),
                     t.get("target_name", "")) for t in show)
        if sig != getattr(self, "_act_sig", None):
            self._act_sig = sig
            self._act_rows = {}
            while self.act_lay.count():
                item = self.act_lay.takeAt(0)
                w = item.widget()
                if w:
                    w.deleteLater()
            if not show:
                lb = QLabel("暂无进行中的传输")
                lb.setObjectName("muted")
                self.act_lay.addWidget(lb)
            for t in show:
                files = t.get("files", [])
                row = QWidget()
                rl = QHBoxLayout(row)
                rl.setContentsMargins(0, 0, 0, 0)
                rl.setSpacing(8)
                names = "、".join(f.get("name", "") for f in files[:2])
                lb = QLabel(f"{names} · {t.get('target_name', '')}")
                lb.setFixedWidth(220)
                rl.addWidget(lb)
                bar = QProgressBar()
                bar.setFixedHeight(8)
                bar.setTextVisible(False)
                bar.setRange(0, 100)
                rl.addWidget(bar, 1)
                pct = QLabel("0%")
                pct.setObjectName("muted")
                pct.setFixedWidth(38)
                rl.addWidget(pct)
                if t.get("direction") == "receive":
                    # V5.3 / C-06：接收中任务可停止（走 /api/transfer/cancel）
                    import control_ui
                    cb = button("停止接收", "ghost", fixed_width=76)
                    cb.clicked.connect(lambda _, task=t: control_ui.stop_receive(
                        self.win, task,
                        sum(float(f.get("done_bytes") or 0) for f in t.get("files", [])),
                        sum(float(f.get("size") or 0) for f in t.get("files", []))))
                    rl.addWidget(cb)
                else:
                    import control_ui
                    cb = button("取消", "ghost", fixed_width=56)
                    cb.clicked.connect(lambda _, task=t: control_ui.stop_send(
                        self.win, task.get("task_id", ""),
                        sum(float(f.get("done_bytes") or 0) for f in task.get("files", [])),
                        sum(float(f.get("size") or 0) for f in task.get("files", []))))
                    rl.addWidget(cb)
                self.act_lay.addWidget(row)
                self._act_rows[t.get("task_id", "")] = (bar, pct)
            if len(tasks) > 3:
                more = QLabel(f"另有 {len(tasks) - 3} 项进行中，见全部记录")
                more.setObjectName("muted")
                self.act_lay.addWidget(more)
        for t in show:
            refs = getattr(self, "_act_rows", {}).get(t.get("task_id", ""))
            if not refs:
                continue
            files = t.get("files", [])
            from qt_pages_transfer import _as_num
            files = [f for f in (files or []) if isinstance(f, dict)]
            total = sum(max(0, _as_num(f.get("size"))) for f in files) or 1
            done = sum(max(0, _as_num(f.get("done_bytes"))) for f in files)
            v = int(min(1, done / total) * 100)
            refs[0].setValue(v)
            refs[1].setText(f"{v}%")

    # ------------------------------------------------------------------
    # 二维码
    # ------------------------------------------------------------------
    def _bind_ip(self) -> str:
        ip = self.be.cfg.get("qr_bind_ip", "") or core.get_default_ip() or ""
        return ip

    def _url(self) -> str:
        ip = self._bind_ip()
        port = self.be.http_port or core.HTTP_BASE_PORT
        return f"http://{ip}:{port}/m/#c={self.be.mobile.pair_code}"

    def _refresh_qr(self):
        enabled = bool(self.be.cfg.get("mobile_web_enabled", True))
        if not enabled:
            self.qr_stack.setCurrentIndex(1)
            return
        if not self.be.http_port:
            self.err_state.set_error("接入服务不可用",
                                   f"{self.be.http_error or '端口未监听'}\n检查防火墙 / 端口占用后重试。")
            self.qr_stack.setCurrentIndex(2)
            return
        if not self._bind_ip():
            self.err_state.set_error("未找到可用局域网地址", "请确认网线 / Wi-Fi 已连接，然后重试。")
            self.qr_stack.setCurrentIndex(2)
            return
        # V4.9.6：UDP 发现端口被占（监听失败）在首页可见——旧实现只写诊断文本，
        # 用户"搜不到局域网设备"却毫无提示。不占 err 页，手机配对二维码保持可用
        lis = getattr(self.be.discovery, "listen_error", "")
        ready = getattr(self.be.discovery, "listen_ready", False)
        if lis or not ready:
            self.lan_warn.setText("⚠ 局域网发现不可用：" + (lis or "发现端口未就绪") +
                                  "。通常是 UDP 39876 被其他程序占用，排查后重启 JDrop。")
            self.lan_warn.show()
        else:
            self.lan_warn.hide()
        st = self.be.mobile.pair_status()
        if not st["active"]:
            # 过期/兑换后自动轮换，无需手动刷新
            info = self.be.mobile.new_pair_code()
            self._expires = info["expires"]
        else:
            self._expires = st["expires"]
        self.qr_stack.setCurrentIndex(0)
        url = self._url()
        if url != self._qr_url:
            self._qr_url = url
            pm = qr_pixmap(url, 214)
            if pm.isNull():
                self.qr_label.setText("二维码生成失败\n请手动输入下方地址")
            else:
                self.qr_label.setPixmap(pm)
            _u = url.split("#")[0]
            self.url_label.setToolTip(_u)
            from qt_widgets import elide as _el
            self.url_label.setText(_el(_u, max(150, self.url_label.width() or 210),
                                       self.url_label.font()))
            self._url_full = _u
        self._tick_ttl()

    def _tick_ttl(self):
        # 窗口宽度变化时重新省略地址（文本仍是同一 URL，只是可视宽度变了）
        full = getattr(self, "_url_full", "")
        if full:
            from qt_widgets import elide as _el2
            want = _el2(full, max(150, self.url_label.width() or 210), self.url_label.font())
            if want != self.url_label.text():
                self.url_label.setText(want)
        left = int(self._expires - time.time())
        if left > 0:
            self.ttl_label.setText(f"有效期 {left // 60}:{left % 60:02d} · 单次兑换 · 自动轮换")
        else:
            self.ttl_label.setText("接入码轮换中…")

    def _new_code(self):
        info = self.be.mobile.new_pair_code()
        self._expires = info["expires"]
        self._qr_url = ""
        self._refresh_qr()
        self.win.toast("接入码已刷新，旧码立即失效")

    def _set_pair_code(self):
        """V4.13.4：使用自定义 4 位数字接入码（重置有效期、二维码随码刷新）。"""
        code = self.custom_code.text().strip()
        if len(code) != 4 or not code.isdigit():
            self.win.toast("接入码必须是 4 位数字")
            return
        ok, msg, info = self.be.mobile.set_pair_code(code)
        if not ok:
            self.win.toast(msg or "设置失败")
            return
        self._expires = info["expires"]
        self._qr_url = ""
        self._refresh_qr()
        self.custom_code.clear()
        self.win.toast(f"接入码已设为 {code}")

    def _copy_url(self):
        QGuiApplication.clipboard().setText(self._url().split("#")[0])
        self.win.toast("地址已复制（不含接入码）")

    def _enable_mobile(self):
        self.be.cfg["mobile_web_enabled"] = True
        save_config(self.be.cfg)
        self._refresh_qr()
        self.win.toast("手机接入已开启")

    def _retry_http(self):
        ok, msg = self.be.retry_http()
        if ok:
            self._load_addresses()
        else:
            self.win.toast(f"重试失败：{msg}")
        self._refresh_qr()

    def _load_addresses(self):
        if self._addr_loading:
            return
        # V5.3：离屏自检不下发 PowerShell 子进程探测（解释器析构时
        # subprocess._readerthread 可能与 Qt 退出竞态产生 access violation）
        if os.environ.get("QT_QPA_PLATFORM") == "offscreen":
            self._fill_addresses([(self._bind_ip(), "")])
            return
        self._addr_loading = True

        def work():
            try:
                rows = network_tools.query_interfaces(
                    bool(self.be.cfg.get("include_virtual_interfaces", False)))
                ips = [(r["IP"], r.get("Alias", "")) for r in rows]
            except Exception:
                ips = []
            self.win.bridge.post(lambda: self._fill_addresses(ips))
        threading.Thread(target=work, daemon=True).start()

    def _fill_addresses(self, ips: list):
        self._addr_loading = False
        cur = self._bind_ip()
        combo = self.addr_combo
        combo.blockSignals(True)
        combo.clear()
        # V4.11.0-beta1：控件收起态只显示纯 IP（短，永不溢出、无分隔符），
        # 完整“IP  网卡名”交给下拉列表 delegate(UserRole+5) 与 tooltip 显示。
        # 从根上消除长别名/分隔符在窄控件里产生的蓝色 ClearType 伪影与原生溢出箭头(▼)。
        try:
            combo.view().setItemDelegate(_AddrPopupDelegate(combo.view()))
        except Exception:
            pass
        seen = set()
        self._addr_full = []
        for ip, alias in ips:
            if ip in seen:
                continue
            seen.add(ip)
            full = f"{ip}  {(alias or '').strip()}".strip()
            self._addr_full.append(full)
            combo.addItem(ip, ip)                         # 按钮文本 = 纯 IP
            i = combo.count() - 1
            combo.setItemData(i, full, Qt.UserRole + 5)   # popup 全名
            combo.setItemData(i, full, Qt.ToolTipRole)     # 悬停全名
        if cur and cur not in seen:
            self._addr_full.append(cur)
            combo.addItem(cur, cur)
        idx = combo.findData(cur)
        combo.setCurrentIndex(max(0, idx))
        combo.blockSignals(False)
        self._qr_url = ""
        self._refresh_qr()

    def _elide_addr_items(self):
        # 收起态现为纯 IP，必然容纳，无需裁剪；保留空实现兼容旧调用点。
        return

    def resizeEvent(self, event):
        super().resizeEvent(event)

    def _addr_changed(self, _idx: int):
        ip = self.addr_combo.currentData()
        if ip:
            self.be.cfg["qr_bind_ip"] = ip
            save_config(self.be.cfg)
            self._qr_url = ""
            self._refresh_qr()

    # ------------------------------------------------------------------
    def _tick(self):
        self._tick_ttl()
        st = self.be.mobile.pair_status()
        if self.qr_stack.currentIndex() == 0 and not st["active"]:
            self._refresh_qr()          # 过期自动轮换（仅码变化时重绘）
        self.refresh_active()

    def refresh(self):
        self.refresh_devices()
        self.refresh_requests()
        self.refresh_active()
        self._refresh_qr()

    # 主窗口拖放转发兼容
    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    def dropEvent(self, e):
        self.add_dropped([u.toLocalFile() for u in e.mimeData().urls() if u.toLocalFile()])