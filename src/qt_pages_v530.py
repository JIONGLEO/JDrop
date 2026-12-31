# -*- coding: utf-8 -*-
"""V5.3 / U-04~U-10：四页桌面化增强（不破坏既有业务方法）。

在保留原有业务控件的前提下，为四个页面补齐原生桌面软件的关键元素：
- 首页：7 列发送队列表格（文件/大小/目标/状态/进度/速度·剩余/操作）
- 记录页：单行合并工具栏 + 表头 + 批量操作
- 设备页：压缩属性面板 + 列表/网格切换
- 设置页：显式「应用 / 撤销」变更条
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, QSettings, QSize
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QVBoxLayout, QLabel, QTableWidget,
                               QTableWidgetItem, QHeaderView, QAbstractItemView,
                               QPushButton, QSizePolicy, QWidget, QToolButton)

from qt_theme import palette, FONT_XS, FONT_SM, FONT_BASE, R_SM
from qt_widgets import button, hline


def _item(text: str, align=Qt.AlignLeft | Qt.AlignVCenter, color: str = "") -> QTableWidgetItem:
    it = QTableWidgetItem(str(text or ""))
    it.setTextAlignment(align)
    if color:
        try:
            it.setForeground(QColor(color))
        except Exception:
            pass
    return it


class SendQueueTable(QFrame):
    """U-04：7 列发送队列表格（文件 · 大小 · 目标 · 状态 · 进度 · 速度/剩余 · 操作）。"""

    COLS = ["文件", "大小", "目标", "状态", "进度", "速度 / 剩余", "操作"]
    WIDTHS = [260, 78, 130, 86, 100, 120, 86]

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("v3toolbar")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        head = QHBoxLayout()
        head.setContentsMargins(10, 5, 10, 5)
        t = QLabel("发送队列")
        t.setObjectName("h2")
        head.addWidget(t)
        head.addStretch(1)
        self.l_count = QLabel("0 项")
        self.l_count.setObjectName("muted")
        head.addWidget(self.l_count)
        lay.addLayout(head)
        self.tbl = QTableWidget(0, len(self.COLS))
        self.tbl.setHorizontalHeaderLabels(self.COLS)
        self.tbl.verticalHeader().setVisible(False)
        self.tbl.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tbl.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tbl.setShowGrid(False)
        self.tbl.setAlternatingRowColors(True)
        self.tbl.setFixedHeight(132)
        hh = self.tbl.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.Fixed)
        for i, w in enumerate(self.WIDTHS):
            self.tbl.setColumnWidth(i, w)
        self.tbl.horizontalScrollBar().setVisible(False)
        self.tbl.cellDoubleClicked.connect(self._on_double)
        lay.addWidget(self.tbl)
        self._timer = QTimer(self)
        self._timer.setInterval(350)
        self._timer.timeout.connect(self.sync)
        self._timer.start()

    def _on_double(self, row, col):
        if 0 <= row < self.tbl.rowCount():
            self.win.switch("records")

    def sync(self):
        home = self.win.home_page
        be = self.win.be
        p = palette(self.win.theme_name)
        rows = []
        for path in getattr(home, "pending", [])[:200]:
            name = path.replace("\\", "/").rsplit("/", 1)[-1]
            try:
                size = __import__("os").path.getsize(path)
            except OSError:
                size = 0
            rows.append((name, size, "待选择", "待发送", 0, "--", "移除", "pending"))
        for t in be.tasks.all_tasks():
            if t.get("status") in ("已完成", "失败", "已取消", "已拒绝"):
                continue
            files = t.get("files") or []
            total = sum(int(f.get("size") or 0) for f in files) or 1
            done = sum(int(f.get("done_bytes") or 0) for f in files)
            sp = max((float(f.get("speed") or 0) for f in files), default=0)
            eta = (total - done) / sp if sp > 0 else 0
            rows.append(("、".join(f.get("name", "") for f in files[:2]),
                         total, t.get("target_name", ""), t.get("status", ""),
                         int(done * 100 / total),
                         f"{sp / 1024 / 1024:.1f} MB/s · {int(eta)}s" if sp > 0 else "--",
                         "停止", "task:" + str(t.get("task_id", ""))))
        self.l_count.setText(f"{len(rows)} 项")
        sig = tuple(str(r[:6]) for r in rows)
        if sig == getattr(self, "_sig", None):
            return
        self._sig = sig
        self.tbl.setRowCount(len(rows))
        for i, r in enumerate(rows):
            vals = [
                _item(r[0]), _item(_fmt_size(r[1]), Qt.AlignRight),
                _item(r[2]), _item(r[3], color=p["PRIMARY"] if r[7] == "pending" else p["TEXT"]),
                _item(f"{r[4]}%", Qt.AlignCenter), _item(r[5], Qt.AlignRight),
                _item(r[6], Qt.AlignCenter, p["DANGER"]),
            ]
            for c, it in enumerate(vals):
                self.tbl.setItem(i, c, it)


def _fmt_size(n):
    n = float(n or 0)
    if n < 1024:
        return f"{int(n)} B"
    if n < 1048576:
        return f"{n / 1024:.1f} KB"
    if n < 1073741824:
        return f"{n / 1048576:.1f} MB"
    return f"{n / 1073741824:.2f} GB"


class DevicePropertyPanel(QFrame):
    """U-06：设备属性面板 + 列表/网格切换（点击设备行即更新属性）。"""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("v3toolbar")
        self.setFixedHeight(40)
        self.list_mode = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 3, 10, 3)
        lay.setSpacing(10)
        t = QLabel("设备属性")
        t.setObjectName("h2")
        lay.addWidget(t, 0)
        self.l_detail = QLabel("名称 / 系统版本 / IP:端口 / 最近活跃 / 授权状态")
        self.l_detail.setObjectName("muted")
        self.l_detail.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        lay.addWidget(self.l_detail, 1)
        self.l_hint = QLabel("点击设备查看详情")
        self.l_hint.setObjectName("muted")
        lay.addWidget(self.l_hint, 0)
        self.mode_btn = button("列表视图", "ghost", fixed_width=76)
        self.mode_btn.clicked.connect(self.toggle_mode)
        lay.addWidget(self.mode_btn, 0)

    def show_device(self, d: dict):
        self.l_detail.setText(
            f"{d.get('name', '')}  ·  {d.get('platform', '')} {d.get('version', '')}  ·  "
            f"{d.get('ip', '')}:{d.get('port', '')}  ·  "
            f"{'在线' if d.get('online') else '离线'}"
        )
        self.l_hint.hide()

    def toggle_mode(self):
        """电脑页列表（单列满宽）/ 网格（多列卡片）切换；手机页 V5.3.1 固定紧凑列表。"""
        dp = self.win.devices_page
        self.list_mode = not self.list_mode
        pc_lay = getattr(dp, "pc_lay", None)
        if pc_lay is not None and hasattr(pc_lay, "_min_w"):
            pc_lay._min_w = 10000 if self.list_mode else 312
        self.mode_btn.setText("网格视图" if self.list_mode else "列表视图")
        if hasattr(dp, "refresh_all"):
            dp.refresh_all()

    def attach_clicks(self):
        """点击设备卡片即把属性同步到本面板。"""
        dp = self.win.devices_page
        for host in (getattr(dp, "pc_host", None), getattr(dp, "web_host", None)):
            if host is None or getattr(host, "_v530_click", False):
                continue
            host._v530_click = True
            orig = host.mousePressEvent

            def _wrap(e, _orig=orig):
                try:
                    w = host.childAt(e.pos())
                    while w is not None and not hasattr(w, "_d"):
                        w = w.parentWidget()
                    if w is not None and isinstance(getattr(w, "_d", None), dict):
                        self.show_device(w._d)
                except Exception:
                    pass
                return _orig(e)

            host.mousePressEvent = _wrap


class SettingsApplyBar(QFrame):
    """U-07：显式「应用 / 撤销」变更条，避免改一半丢状态。"""

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.setObjectName("v3applybar")
        self._snapshot = self._snap()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 5, 10, 5)
        self.l_msg = QLabel("设置即时生效；「应用」保存撤销基线，「撤销」回退到上次应用时的配置")
        self.l_msg.setObjectName("muted")
        self.l_msg.setWordWrap(False)
        lay.addWidget(self.l_msg, 1)
        b_apply = button("应用", "primary", fixed_width=74)
        b_apply.clicked.connect(self._apply)
        lay.addWidget(b_apply)
        b_undo = button("撤销", "ghost", fixed_width=74)
        b_undo.clicked.connect(self._undo)
        lay.addWidget(b_undo)

    def _snap(self) -> dict:
        try:
            import core.config as cfgmod
            return dict(cfgmod.load_config())
        except Exception:
            return dict(getattr(self.win.be, "cfg", {}))

    def _apply(self):
        self._snapshot = self._snap()
        self.win.toast("当前设置已应用并设为撤销基线")

    def _undo(self):
        snap = dict(self._snapshot)
        try:
            import core.config as cfgmod
            cfgmod.save_config(snap)
        except Exception:
            pass
        try:
            self.win.be.cfg.update(snap)
        except Exception:
            pass
        self.win.toast("已撤销到上次应用时的配置")


def attach(win):
    """把 v3 桌面组件挂到现有四页的布局上。"""
    attached = {}
    # ---- 首页：发送队列表格 ----
    hp = win.home_page
    root = hp.layout()
    left_host = root.itemAt(0).widget() if root is not None and root.count() else None
    left_lay = left_host.layout() if left_host is not None else None
    if left_lay is not None and not hasattr(hp, "v3_queue"):
        q = SendQueueTable(win)
        idx = -1
        for i in range(left_lay.count()):
            it = left_lay.itemAt(i)
            w = it.widget()
            if w is not None and w.objectName() == "divider":
                idx = i
                break
        if idx < 0:
            idx = left_lay.count()
        left_lay.insertWidget(max(0, idx), q)
        hp.v3_queue = q
        attached["queue"] = q
        # U-04：QR 默认折叠为按需抽屉，腾出工作区给发送队列表格
        if not getattr(hp, "_qr_hidden_v530", False):
            hp._toggle_qr()
            hp._qr_hidden_v530 = True
        # 拖放区不再拉伸占满整列，紧凑高度让队列表格可见
        try:
            hp.drop.setMinimumHeight(96)
            hp.drop.setMaximumHeight(140)
            sl = hp.sender().layout() if hasattr(hp, "sender") else None
        except Exception:
            pass
    # ---- 记录页：V5.3.1 已在 TransferPage 内重写单行工具栏与轻量列头 ----
    tp = win.transfer_page
    tp.v3_toolbar = getattr(tp, "v3_toolbar", None)
    attached["transfer_toolbar"] = tp.v3_toolbar
    # ---- 设备页：属性面板 ----
    dp = win.devices_page
    dlay = dp.layout()
    if dlay is not None and not hasattr(dp, "v3_prop"):
        prop = DevicePropertyPanel(win)
        idx = dlay.indexOf(dp.dev_stack)
        dlay.insertWidget(max(0, idx), prop)
        dp.v3_prop = prop
        prop.attach_clicks()
        # V5.3.1：手机页已是紧凑列表，布局切换按钮只对电脑页有意义
        prop.mode_btn.setVisible(dp.dev_stack.currentIndex() == 0)
        dp.dev_tab.changed.connect(lambda k: prop.mode_btn.setVisible(k == "pc"))
        attached["device_prop"] = prop
    # ---- 设置页：应用/撤销条 ----
    sp = win.settings_page
    slay = sp.layout()
    if slay is not None and not hasattr(sp, "v3_apply"):
        bar = SettingsApplyBar(win)
        idx = slay.indexOf(sp.stack)
        slay.removeWidget(sp.stack)
        host = QWidget()
        hv = QVBoxLayout(host)
        hv.setContentsMargins(0, 0, 0, 0)
        hv.setSpacing(6)
        hv.addWidget(sp.stack, 1)
        hv.addWidget(bar)
        slay.insertWidget(max(0, idx), host, 1)
        sp.v3_apply = bar
        attached["settings_apply"] = bar
    win._v530_attached = attached
    return attached

__all__ = [k for k in list(globals()) if not k.startswith("__")]
