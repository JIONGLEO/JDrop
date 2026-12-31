# -*- coding: utf-8 -*-
"""qt_pages_transfer —— V4.9 记录页（原文件页）。

顶栏：标题 + 搜索 + 打开接收目录；分段控件（正在传输 / 已接收 / 已发送 / 失败任务）+ 计数；
主体：QListView + TaskDelegate（行内按钮由 Delegate 处理，经 action Signal 回传）。
署名：小囧同学
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QPoint, QRectF
from PySide6.QtGui import (QGuiApplication, QCursor, QTextDocument, QColor,
                           QPainter, QFont, QPen)
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QMenu,
                               QStackedWidget, QSizePolicy, QListWidget, QListWidgetItem,
                               QStyledItemDelegate, QComboBox, QLineEdit, QAbstractItemView,
                               QPushButton)

import qt_theme
from qt_theme import (palette, PAGE_PAD_H, PAGE_PAD_V, SP_2, SP_3, FONT_BODY,
                       FONT_AUX, FONT_CAPTION)
from qt_widgets import (button, icon_button, set_tool_icon, Segmented, EmptyState, hline,
                        status_pill, SearchBox, Combo)
from qt_models import (task_view, TaskModel, build_received_rows, build_sent_rows)
from qt_backend import (human_size, load_json, save_json_atomic, RECV_RECORDS_PATH,
                        SENT_RECORDS_PATH)
from lan_core import APP_NAME, APP_VERSION, ACTIVE_STATES


class _MsgDelegate(QStyledItemDelegate):
    """V4.14 消息时间线：收到靠左、发出靠右的轻量气泡。

    - 日期分隔胶囊行（今天 / 昨天 / 周X / 具体日期），按天分组。
    - 同设备同方向连续消息自动合并（后续条不重复头像与名称，行距收紧）。
    - 未读蓝点、发送状态（发送中/已送达/已读/失败）独立呈现；
      撤回消息居中灰色提示，不渲染原文。
    - 长文本自动换行（最多 6 行，超出省略号，双击查看全文）。
    - 气泡最宽不超过视口 62%，充分利用横向空间又不至于过宽。
    """

    ROW = Qt.UserRole          # 行数据 dict（kind: day/msg）
    AV = 34                    # 头像直径
    SIDE = 16                  # 左右边距
    BPAD_X, BPAD_Y = 11, 8     # 气泡内边距
    META_H = 18                # 名称/时间行高
    STATUS_H = 15              # 状态行高
    MAX_LINES = 6

    _STATUS_TXT = {"sending": "发送中", "sent": "已发送", "delivered": "已送达",
                   "read": "已读", "failed": "发送失败"}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._view_w = 640
        self._doc_cache = {}

    # ---------- 基础 ----------
    def _theme(self):
        return getattr(self, "_theme_name", "light")

    def _bubble_max_w(self):
        return max(240, min(int(self._view_w * 0.62), 620))

    def _doc(self, key, text, font, width, color):
        ck = (key, int(width), self._theme(), color, text, font.pixelSize())
        doc = self._doc_cache.get(ck)
        if doc is None:
            doc = QTextDocument()
            doc.setDefaultFont(font)
            doc.setDocumentMargin(0)
            import html as _html
            doc.setHtml(f'<span style="color:{color};">'
                        f'{_html.escape(text).replace(chr(10), "<br>")}</span>')
            doc.setTextWidth(max(60, int(width)))
            if len(self._doc_cache) > 256:
                self._doc_cache.clear()
            self._doc_cache[ck] = doc
        return doc

    def _f(self, option, px, bold=False):
        # V4.15：统一走字体工厂（MiSans 优先 + 整像素 hinting）
        from qt_theme import make_font, W_SEMI, W_NORMAL
        return make_font(px, W_SEMI if bold else W_NORMAL)

    def _body_h(self, r, option, bubble_text_w):
        m = str(r.get("text", ""))
        f = self._f(option, FONT_BODY)
        doc = self._doc(r.get("key", ""), m, f, bubble_text_w, "#000000")
        line_h = option.fontMetrics.height()
        lines = max(1, int(round(doc.size().height() / max(1, line_h))))
        return min(lines, self.MAX_LINES) * line_h, lines > self.MAX_LINES, doc

    def _bubble_w(self, r, option, bw):
        """气泡宽：按内容自然宽收缩（doc 设了固定 textWidth 后 size().width()
        返回的是设定值而非自然宽，必须用 setTextWidth(-1)+idealWidth），最长 bw。"""
        f = self._f(option, FONT_BODY)
        text = str(r.get("text", ""))
        ck = ("nat", r.get("key", ""), self._theme(), text, f.pixelSize())
        nat = self._doc_cache.get(ck)
        if nat is None:
            doc = QTextDocument()
            doc.setDefaultFont(f)
            doc.setDocumentMargin(0)
            import html as _html
            doc.setHtml(_html.escape(text).replace(chr(10), "<br>"))
            doc.setTextWidth(-1)
            nat = float(doc.idealWidth())
            if len(self._doc_cache) > 512:
                self._doc_cache.clear()
            self._doc_cache[ck] = nat
        return max(72, min(bw, int(nat) + self.BPAD_X * 2))

    # ---------- 行高 ----------
    def sizeHint(self, option, index):
        from PySide6.QtCore import QSize
        r = index.data(self.ROW) or {}
        if not r or r.get("kind") == "day" or r.get("recalled"):
            return QSize(self._view_w, 34)
        bw = self._bubble_max_w()
        bub_w = self._bubble_w(r, option, bw)
        body_h, _trunc, _doc = self._body_h(r, option, bub_w - self.BPAD_X * 2)
        top = 3 if r.get("merged") else 12
        meta = 0 if r.get("merged") else self.META_H
        status = self.STATUS_H if (r.get("out") and r.get("status")) else 0
        bottom = 10 if r.get("group_last", True) else 3
        return QSize(self._view_w, top + meta + body_h + self.BPAD_Y * 2
                     + status + bottom)

    # ---------- 绘制 ----------
    def _paint_day(self, painter, rect, r, p, option):
        txt = str(r.get("label", ""))
        f = self._f(option, FONT_AUX)
        painter.setFont(f)
        fm = painter.fontMetrics()
        w = fm.horizontalAdvance(txt) + 26
        h = 22
        bx = rect.center().x() - w / 2
        by = rect.center().y() - h / 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p["HOVER"]))
        painter.drawRoundedRect(QRectF(bx, by, w, h), 11, 11)
        painter.setPen(QColor(p["TEXT_3"]))
        painter.drawText(QRectF(bx, by, w, h), Qt.AlignCenter, txt)

    def _paint_recalled(self, painter, rect, r, p, option):
        who = "你" if r.get("out") else str(r.get("name", "对方"))
        txt = f"{who}撤回了一条消息"
        f = self._f(option, FONT_AUX)
        painter.setFont(f)
        fm = painter.fontMetrics()
        w = fm.horizontalAdvance(txt) + 26
        h = 22
        bx = rect.center().x() - w / 2
        by = rect.center().y() - h / 2
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(p["HOVER"]))
        painter.drawRoundedRect(QRectF(bx, by, w, h), 11, 11)
        painter.setPen(QColor(p["TEXT_3"]))
        painter.drawText(QRectF(bx, by, w, h), Qt.AlignCenter, txt)

    def paint(self, painter, option, index):
        from PySide6.QtWidgets import QStyle
        r = index.data(self.ROW) or {}
        if not r:
            return
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, True)
        p = palette(self._theme())
        rect = option.rect
        if option.state & QStyle.State_Selected:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p["HOVER"]))
            painter.drawRoundedRect(QRectF(rect.adjusted(2, 0, -2, -1)), 8, 8)
        if r.get("kind") == "day":
            self._paint_day(painter, rect, r, p, option)
            painter.restore()
            return
        if r.get("recalled"):
            self._paint_recalled(painter, rect, r, p, option)
            painter.restore()
            return

        out = bool(r.get("out"))
        bw = self._bubble_max_w()
        bub_w = self._bubble_w(r, option, bw)
        body_h, trunc, _doc = self._body_h(r, option, bub_w - self.BPAD_X * 2)
        top = 3 if r.get("merged") else 12
        y = rect.top() + top
        col_l = rect.left() + self.SIDE + self.AV + 10          # 非合并缩进一致
        col_r = rect.right() - self.SIDE - self.AV - 10

        # 名称 · 时间（发出靠右只显时间；合并省略）
        if not r.get("merged"):
            f_meta = self._f(option, FONT_CAPTION)
            painter.setFont(f_meta)
            name = str(r.get("name", ""))
            tstr = str(r.get("time", ""))
            if out:
                txt_line = tstr
                box = QRectF(col_r - bw, y - 1, bw, self.META_H)
                painter.setPen(QColor(p["TEXT_3"]))
                painter.drawText(box, Qt.AlignRight | Qt.AlignVCenter, txt_line)
            else:
                box = QRectF(col_l, y - 1, bw, self.META_H)
                painter.setPen(QColor(p["TEXT_2"]))
                painter.drawText(box, Qt.AlignLeft | Qt.AlignVCenter,
                                 f"{name}  ·  {tstr}")
            y += self.META_H
        else:
            y += 1

        bub_h = body_h + self.BPAD_Y * 2
        if out:
            bx = col_r - bub_w
        else:
            bx = col_l
        brect = QRectF(bx, y, bub_w, bub_h)
        if out:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p["BUBBLE_OUT"]))
        else:
            painter.setPen(QPen(QColor(p["BORDER"]), 1))
            painter.setBrush(QColor(p["BUBBLE_IN"]))
        painter.drawRoundedRect(brect, 12, 12)

        # 气泡正文（换行 + 截断省略）
        f_txt = self._f(option, FONT_BODY)
        doc = self._doc(r.get("key", ""), str(r.get("text", "")), f_txt,
                        bub_w - self.BPAD_X * 2,
                        p["BUBBLE_OUT_TEXT"] if out else p["TEXT"])
        painter.setFont(f_txt)
        painter.setPen(QColor(p["BUBBLE_OUT_TEXT"] if out else p["TEXT"]))
        painter.save()
        clip = QRectF(bx + self.BPAD_X, y + self.BPAD_Y,
                      bub_w - self.BPAD_X * 2, body_h)
        painter.setClipRect(clip)
        painter.translate(clip.topLeft())
        doc.drawContents(painter, QRectF(0, 0, clip.width(), clip.height()))
        painter.restore()
        if trunc:
            line_h = option.fontMetrics.height()
            painter.setPen(QColor(p["TEXT_3"]))
            painter.drawText(QRectF(bx + self.BPAD_X, y + self.BPAD_Y + body_h - line_h,
                                    bub_w - self.BPAD_X * 2 - 4, line_h),
                             Qt.AlignRight | Qt.AlignBottom, "…")

        # 头像 + 未读点
        if not r.get("merged"):
            from qt_widgets import avatar_pixmap
            dev = painter.device()
            dpr = dev.devicePixelRatioF() if dev is not None else 1.0
            peer = {"id": r.get("pid", ""), "name": str(r.get("name", ""))}
            pm = avatar_pixmap(peer, self.AV, self._theme(), dpr)
            ax = col_r if out else col_l - self.AV - 10
            if out:
                ax = rect.right() - self.SIDE - self.AV
            else:
                ax = rect.left() + self.SIDE
            ay = rect.top() + top
            painter.drawPixmap(QRectF(ax, ay, self.AV, self.AV), pm,
                               QRectF(0, 0, pm.width(), pm.height()))
            if r.get("unread"):
                painter.setPen(QPen(QColor(p["CARD"]), 2))
                painter.setBrush(QColor(p["PRIMARY"]))
                painter.drawEllipse(QRectF(ax + self.AV - 10, ay - 4, 11, 11))

        # 发送状态（仅发出方）
        st = str(r.get("status", ""))
        if out and st:
            y2 = y + bub_h + 1
            color = {"failed": p["DANGER"], "sending": p["PRIMARY"]}.get(st, p["TEXT_3"])
            painter.setFont(self._f(option, FONT_CAPTION))
            painter.setPen(QColor(color))
            painter.drawText(QRectF(col_r - bw, y2, bw, self.STATUS_H),
                             Qt.AlignRight | Qt.AlignVCenter,
                             self._STATUS_TXT.get(st, st))
        painter.restore()

    def set_view_width(self, w: int):
        """宽度变化时清 doc 缓存并触发行高重算。"""
        w = max(320, int(w))
        if abs(w - self._view_w) > 8:
            self._view_w = w
            self._doc_cache.clear()
            return True
        return False

def _as_num(v, default=0.0):
    """安全转数字：兼容台账/任务里把 size/时间戳存成字符串（甚至 ISO 串）的情况。
    无法解析则回退 default，避免 time.localtime(str) 之类抛
    "'str' object cannot be interpreted as an integer" 拖垮记录页。"""
    if isinstance(v, bool):
        return default
    if isinstance(v, (int, float)):
        return v
    try:
        s = str(v).strip()
        if not s:
            return default
        return float(s)
    except (TypeError, ValueError):
        return default


class TransferPage(QWidget):
    # V5.0.2：文件记录只保留「接收 / 发送」两类——进行中的传输与失败任务按方向
    # 并入对应类别（接收=收到的历史+正在接收+接收失败；发送=发出的历史+正在发送+发送失败），
    # 不再用四个状态页签把同一批文件拆得七零八落。
    TABS = [("recv", "接收"), ("send", "发送")]
    PRIMARY = [("files", "文件传输"), ("messages", "文字消息")]

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.be = win.be
        self._theme = "light"
        # V5.3.1 / 布局修复：页头（标题 + 打开目录 + 批量操作）与筛选条彻底分离，
        # 不再出现「列头压在标题上方 / 三行筛选堆叠 / 按钮互相挤压」的重叠问题。
        lay = QVBoxLayout(self)
        lay.setContentsMargins(PAGE_PAD_H, PAGE_PAD_V, PAGE_PAD_H, PAGE_PAD_V)
        lay.setSpacing(SP_2)
        head = QHBoxLayout()
        head.setSpacing(6)
        t = QLabel("传输记录")
        t.setObjectName("h1")
        head.addWidget(t)
        self.peer_chip = button("", "ghost", fixed_width=160)
        self.peer_chip.hide()
        self.peer_chip.clicked.connect(lambda: self.set_peer_filter(None))
        head.addWidget(self.peer_chip)
        head.addStretch(1)
        self.open_dir_btn = button("打开接收目录", "soft", icon="folder-open", fixed_width=124)
        self.open_dir_btn.clicked.connect(lambda: self.open_path(self.be.cfg["share_dir"]))
        head.addWidget(self.open_dir_btn)
        for attr, text, fn in (("sel_all_btn", "全选", self.select_all),
                               ("batch_stop_btn", "批量停止", self.batch_cancel),
                               ("batch_del_btn", "批量删除", self.batch_delete),
                               ("export_btn", "导出", self.export_csv)):
            b = button(text, "ghost", fixed_width=86 if len(text) > 2 else 54)
            b.clicked.connect(fn)
            head.addWidget(b)
            setattr(self, attr, b)
        lay.addLayout(head)
        self._queries = {}
        self._peer_name = None
        self._peer_id = None
        self.search = SearchBox("搜索文件")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(lambda _: self.refresh())
        self.search.setMinimumWidth(140)
        self.search.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)

        # 单行统一筛选条：一级导航 + 搜索 + 二级筛选 + 状态 + 计数（消息模式复用本行）
        self._mode = "files"
        self.primary = Segmented(self.PRIMARY, "files")
        self.primary.changed.connect(self.switch_primary)
        self.msg_dir_combo = Combo()
        self.msg_dir_combo.addItems(["全部方向", "收到的", "发出的"])
        self.msg_dir_combo.currentIndexChanged.connect(lambda _: self.refresh())
        self.msg_date_edit = QLineEdit()
        self.msg_date_edit.setPlaceholderText("日期 YYYY-MM-DD")
        self.msg_date_edit.textChanged.connect(lambda _: self.refresh())
        self.msg_dir_combo.hide()
        self.msg_date_edit.hide()
        self.filter_bar = QWidget()
        fl = QHBoxLayout(self.filter_bar)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(6)
        self.filter_lbl = QLabel("筛选")
        self.filter_lbl.setObjectName("muted")
        fl.addWidget(self.filter_lbl)
        self.msg_chips: dict = {}
        for _i, _lbl in enumerate(["全部", "收到", "发出"]):
            _b = QPushButton(_lbl)
            _b.setProperty("kind", "chip")
            _b.setCheckable(True)
            _b.setCursor(Qt.PointingHandCursor)
            _b.clicked.connect(lambda _=False, k=_i: self._set_msg_dir(k))
            fl.addWidget(_b)
            self.msg_chips[_i] = _b
        self.msg_chips[0].setChecked(True)
        self.clear_filter_btn = button("清除筛选", "ghost", fixed_width=80)
        self.clear_filter_btn.clicked.connect(self._clear_msg_filters)
        self.clear_filter_btn.hide()
        fl.addWidget(self.clear_filter_btn)
        fl.addStretch(1)
        self.msg_count_lbl = QLabel("")
        self.msg_count_lbl.setObjectName("muted")
        fl.addWidget(self.msg_count_lbl)
        self.filter_bar.hide()

        self._file_tab = "recv"
        self.chips: dict = {}
        self.chip_row = QWidget()
        cr = QHBoxLayout(self.chip_row)
        cr.setContentsMargins(0, 0, 0, 0)
        cr.setSpacing(6)
        for key, label in self.TABS:
            b = QPushButton(label)
            b.setProperty("kind", "chip")
            b.setCheckable(True)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, k=key: self._select_file_tab(k))
            cr.addWidget(b)
            self.chips[key] = b
        self.chips["recv"].setChecked(True)
        self.state_filter = Combo()
        self.state_filter.addItems(["全部状态", "进行中", "失败", "已完成", "已取消"])
        self.state_filter.setMinimumWidth(104)
        self.state_filter.currentIndexChanged.connect(lambda _: self.refresh())
        self.matches = QLabel()
        self.matches.setObjectName("muted")
        self.matches.setMinimumWidth(64)

        # V5.3.1：统一 32px 控件高度，筛选条收敛为单行（总高 <= 44px）
        self.search.setFixedHeight(32)
        self.state_filter.setFixedHeight(32)
        self.chip_row.setFixedHeight(32)
        self.filter_bar.setFixedHeight(32)
        panel = QFrame()
        panel.setObjectName("v3toolbar")
        toolbar = QHBoxLayout(panel)
        toolbar.setContentsMargins(10, 4, 10, 4)
        toolbar.setSpacing(8)
        toolbar.addWidget(self.primary, 0)
        toolbar.addWidget(self.search, 1)
        toolbar.addWidget(self.chip_row, 0)
        toolbar.addWidget(self.state_filter, 0)
        toolbar.addWidget(self.matches, 0)
        toolbar.addWidget(self.filter_bar, 1)
        lay.addWidget(panel)
        # 与 QListView 行几何一致的轻量列头（左侧文件详情 / 右侧操作区）
        hdr = QHBoxLayout()
        hdr.setContentsMargins(14, 2, 14, 2)
        hl = QLabel("文件与详情")
        hl.setObjectName("v3colhead")
        hr = QLabel("操作")
        hr.setObjectName("v3colhead")
        hr.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        hdr.addWidget(hl, 1)
        hdr.addWidget(hr, 0)
        lay.addLayout(hdr)
        # 主体
        self.stack = QStackedWidget()
        self.empty = EmptyState("folder", "暂无进行中的传输", "从传输首页选择文件即可开始")
        self.view = task_view(self)
        self.delegate = self.view.itemDelegate()
        self.delegate.action.connect(self._on_action)
        self.delegate.toggle.connect(self._toggle_sel)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu_at)
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.view)
        # V4.9.6：消息页签（文字消息平铺列表；对话弹窗已删除）
        # V4.9.7：升级为气泡式会话流 Delegate（wordWrap 全文/未读蓝点/左右对齐）
        self.msg_delegate = _MsgDelegate()
        self.msg_list = QListWidget()
        self.msg_list.setItemDelegate(self.msg_delegate)
        self.msg_list.setFrameShape(QFrame.NoFrame)
        self.msg_list.setSpacing(2)
        self.msg_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.msg_list.customContextMenuRequested.connect(self._msg_menu)
        self.stack.addWidget(self.msg_list)
        # V4.9.9：消息空态为独立覆盖层（旧占位 Item 会被气泡 Delegate 画成空白）
        self.empty_msg = QLabel("暂无文字消息。传输首页「发文字 / 链接」或文件备注会出现在这里。")
        self.empty_msg.setAlignment(Qt.AlignCenter)
        self.empty_msg.setObjectName("muted")
        self.stack.addWidget(self.empty_msg)
        self.msg_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        # V4.10-beta3：消息支持 Ctrl/Shift 多选 → 右键批量删除
        self.msg_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        # V4.14：双击查看全文（长消息在时间线内截断）
        self.msg_list.itemDoubleClicked.connect(self._view_msg_full)
        lay.addWidget(self.stack, 1)
        # V4.9.3 批量操作条（历史类 tab 显示）
        self._sel: set = set()
        self.sel_bar = QFrame()
        sl = QHBoxLayout(self.sel_bar)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(8)
        self.sel_count = QLabel("已选 0 项")
        self.sel_count.setObjectName("muted")
        sl.addWidget(self.sel_count)
        sl.addStretch(1)
        self.select_all_btn = button("全选", "ghost", fixed_width=64)
        self.select_all_btn.clicked.connect(self.select_all)
        sl.addWidget(self.select_all_btn)
        self.batch_del_btn = button("删除所选", "danger_soft", fixed_width=96)
        self.batch_del_btn.clicked.connect(self.batch_delete)
        sl.addWidget(self.batch_del_btn)
        self.clear_all_btn = button("清空全部记录", "ghost", fixed_width=120)
        self.clear_all_btn.clicked.connect(self.clear_all)
        sl.addWidget(self.clear_all_btn)
        self.sel_bar.hide()
        lay.addWidget(self.sel_bar)
        self.set_theme(self._theme)

    # ------------------------------------------------------------------
    def set_theme(self, theme: str):
        self._theme = theme
        self.view._theme_name = theme
        self.msg_delegate._theme_name = theme   # V4.9.7：气泡随主题
        self.primary.set_theme(theme)   # V4.16：一级导航随主题（二级已改胶囊，走全局 QSS）
        self.search.set_theme(theme)
        self.empty.set_theme(theme)
        p = palette(theme)
        from PySide6.QtGui import QIcon
        import qt_icons
        self.open_dir_btn.setIcon(QIcon(qt_icons.icon_pixmap("folder-open", p["PRIMARY"], 16,
                                                              self.devicePixelRatioF())))
        # V4.10-beta3：下拉/日期框统一走全局主题精致样式（不再局部覆盖）；
        # 仅给日期输入框补一个与下拉协调的圆角
        self.msg_date_edit.setObjectName("msg_date")  # 样式在 build_qss
        self.view.viewport().update()
        self.refresh()

    def _select_file_tab(self, key: str):
        """V5.0.1：胶囊筛选条切换文件子视图（正在传输/已接收/已发送/失败任务）。"""
        self._file_tab = key
        self._sel.clear()
        for k, b in self.chips.items():
            b.setChecked(k == key)
        self.refresh()
        try:
            self.win._refresh_badges()
        except Exception:
            pass

    def switch(self, key: str):
        self._select_file_tab(key)   # 兼容旧入口名

    def switch_primary(self, mode: str):
        """V4.16：一级导航切换「文件 / 消息」——彻底分离数据文件与文字消息。"""
        self._queries[self._mode] = self.search.text()
        self.search.blockSignals(True)
        self.search.setText(self._queries.get(mode, ""))
        self.search.blockSignals(False)
        self.search.setPlaceholderText("搜索文件" if mode == "files" else "搜索文字消息")
        self.open_dir_btn.setVisible(mode == "files")
        self.state_filter.setVisible(mode == "files")
        for _nm in ("sel_all_btn", "batch_stop_btn", "batch_del_btn", "export_btn"):
            if hasattr(self, _nm):
                getattr(self, _nm).setVisible(mode == "files")
        self.primary.set_current(mode)
        self._mode = mode
        self._sel.clear()
        is_files = mode == "files"
        self.chip_row.setVisible(is_files)
        self.filter_bar.setVisible(not is_files)
        self.refresh()
        try:
            self.win._refresh_badges()
        except Exception:
            pass

    def resizeEvent(self, e):
        super().resizeEvent(e)
        # V4.9.8：气泡行宽随窗口缩放同步（行高与绘制宽度一致）
        try:
            if self.msg_delegate.set_view_width(self.msg_list.viewport().width()):
                self.msg_list.viewport().update()
        except Exception:
            pass

    def showEvent(self, e):
        super().showEvent(e)
        # V4.9.9：滚动条出现导致 viewport 变窄时同样触发行宽同步
        try:
            if self.msg_delegate.set_view_width(self.msg_list.viewport().width()):
                self.msg_list.doItemsLayout()
        except Exception:
            pass

    # ------------------------------------------------------------------
    # V4.9.3 批量选择 / 删除
    # ------------------------------------------------------------------
    @staticmethod
    def _row_key(r) -> str:
        if r.get("kind") == "received":
            return "r:" + str(r.get("rid"))
        if r.get("kind") == "sent":
            return "s:" + str(r.get("rid"))
        return "t:" + str(r.get("task_id"))

    def _update_sel_count(self):
        self.sel_count.setText(f"已选 {len(self._sel)} 项")
        self.batch_del_btn.setEnabled(bool(self._sel))

    def _toggle_sel(self, r):
        k = self._row_key(r)
        if k in self._sel:
            self._sel.discard(k)
        else:
            self._sel.add(k)
        self._apply_sel_flags()

    def _apply_sel_flags(self):
        """把 _sel 写回模型行并重绘（勾选状态由行内 _sel 标志驱动）。"""
        model: TaskModel = self.view.model()
        for r in model._rows:
            r["_sel"] = self._row_key(r) in self._sel
        self._update_sel_count()
        self.view.viewport().update()

    def _current_rows(self):
        return list(self.view.model()._rows)

    def select_all(self):
        if self._sel == {self._row_key(r) for r in self._current_rows()}:
            self._sel.clear()
        else:
            self._sel = {self._row_key(r) for r in self._current_rows()}
        self._apply_sel_flags()

    def _delete_rows(self, rows) -> int:
        """按行类型分派真实删除，返回条数。"""
        n = 0
        recv_ids = {r["rid"] for r in rows if r.get("kind") == "received" and r.get("rid")}
        sent_rows = [r for r in rows if r.get("kind") == "sent"]
        task_ids = [r["task_id"] for r in rows if r.get("kind") in ("failed", "active") and r.get("task_id")]
        if recv_ids:
            recs = load_json(RECV_RECORDS_PATH, {})
            for rid in recv_ids:
                if recs.pop(rid, None) is not None:
                    n += 1
            save_json_atomic(RECV_RECORDS_PATH, recs)
        if sent_rows:
            lst = load_json(SENT_RECORDS_PATH, [])
            want_ids = {r["rid"] for r in sent_rows if r.get("rid") and not str(r["rid"]).startswith("idx:")}
            want_raw = {json.dumps(r.get("raw"), sort_keys=True, ensure_ascii=False) for r in sent_rows if r.get("raw")}
            keep = []
            for item in lst:
                if item.get("id") in want_ids or json.dumps(item, sort_keys=True, ensure_ascii=False) in want_raw:
                    n += 1
                    continue
                keep.append(item)
            save_json_atomic(SENT_RECORDS_PATH, keep)
        if task_ids:
            n += self.be.tasks.remove_tasks(task_ids)
        return n

    def _delete_record(self, r):
        from qt_dialogs import confirm
        if not confirm(self, "删除记录", "仅删除这条传输记录，不会删除已接收/已发送的文件本身。确定删除？",
                       ok_text="删除", danger=True, theme=self._theme):
            return
        n = self._delete_rows([r])
        self._sel.discard(self._row_key(r))
        # V4.9.5：无 id 的旧台账以列表索引作键，删除后索引前移，
        # 残留勾选会指向别的记录（批量删除删错行）——一并清除
        self._sel = {k for k in self._sel if ":idx:" not in k}
        self.win.toast(f"已删除 {n} 条记录（文件保留）" if n else "删除失败：该记录可能正在进行中")

    def batch_delete(self):
        from qt_dialogs import confirm
        rows = [r for r in self._current_rows() if self._row_key(r) in self._sel]
        if not rows:
            return
        if not confirm(self, "删除所选", f"删除所选 {len(rows)} 条记录？不会删除文件本身。进行中的任务会被跳过。",
                       ok_text="删除", danger=True, theme=self._theme):
            return
        n = self._delete_rows(rows)
        self._sel.clear()
        self.win.toast(f"已删除 {n} 条记录（文件保留）")
        self.refresh()

    def batch_cancel(self):
        """V5.3.1：统一停止所选在途任务（发送端取消 / 接收端停止）。"""
        import control_ui
        rows = [r for r in self._current_rows() if self._row_key(r) in self._sel]
        n = 0
        for r in rows:
            st = str(r.get("status") or "")
            if st in ("已完成", "已取消", "已拒绝", "已停止接收", "失败"):
                continue
            if r.get("direction") == "recv" or r.get("kind") == "recv":
                if control_ui.stop_receive(self.win, r.get("raw") or {}):
                    n += 1
            elif r.get("task_id"):
                if control_ui.stop_send(self.win, r["task_id"]):
                    n += 1
        self.refresh()
        self.win.toast(f"已停止 {n} 个在途任务" if n else "所选记录中没有可停止的在途任务")

    def export_csv(self):
        """V5.3.1：导出当前记录为 CSV。"""
        import csv
        from PySide6.QtWidgets import QFileDialog
        rows = self._current_rows()
        p, _ = QFileDialog.getSaveFileName(self, "导出传输记录", "transfer_records.csv",
                                           "CSV 文件 (*.csv)")
        if not p:
            return
        try:
            with open(p, "w", encoding="utf-8-sig", newline="") as f:
                w = csv.writer(f)
                w.writerow(["类型", "名称", "方向", "状态", "大小", "时间"])
                for r in rows:
                    w.writerow([r.get("kind", ""), r.get("title", ""), r.get("direction", ""),
                                r.get("status", ""), r.get("size_text", ""), r.get("time_text", "")])
            self.win.toast(f"已导出 {len(rows)} 条记录")
        except Exception as e:
            self.win.toast(f"导出失败：{e}")

    def clear_all(self):
        from qt_dialogs import confirm
        if not confirm(self, "清空全部记录",
                       "清空已接收、已发送、失败任务的全部记录？不会删除任何文件；进行中的任务保留。此操作不可撤销。",
                       ok_text="全部清空", danger=True, theme=self._theme):
            return
        save_json_atomic(RECV_RECORDS_PATH, {})
        save_json_atomic(SENT_RECORDS_PATH, [])
        n = self.be.tasks.clear_terminal()
        self._sel.clear()
        # V4.9.5：clear_terminal 返回的是"已删除数"，旧文案误报为"进行中保留数"
        self.win.toast(f"已清空全部记录（删除 {n} 条任务，进行中保留）" if n else "已清空全部记录")
        self.refresh()

    def _set_msg_dir(self, i: int):
        """V5.0.2：消息方向胶囊筛选——驱动隐藏的 combo（过滤逻辑不变）并同步选中态。"""
        self.msg_dir_combo.setCurrentIndex(i)   # 触发 refresh
        for k, b in self.msg_chips.items():
            b.setChecked(k == i)

    def _clear_msg_filters(self):
        """V4.14：一键清除消息筛选（设备/方向/日期/关键词）。"""
        self.msg_dir_combo.setCurrentIndex(0)
        for k, b in self.msg_chips.items():
            b.setChecked(k == 0)
        self.msg_date_edit.blockSignals(True)
        self.msg_date_edit.clear()
        self.msg_date_edit.blockSignals(False)
        self.search.blockSignals(True)
        self.search.clear()
        self.search.blockSignals(False)
        self._peer_id = self._peer_name = None
        self.peer_chip.hide()
        self.refresh()

    def set_peer_filter(self, peer_id: str = "", peer_name: str = ""):
        """V4.9.7：peer 过滤改 id 基准（改名/重名设备不再串扰）；
        历史无 id 记录回退按名称匹配。"""
        self._peer_id = peer_id or None
        self._peer_name = (peer_name or "").strip() or self._peer_id
        if self._peer_id or self._peer_name:
            self.peer_chip.setText(f"仅看与 {self._peer_name} 的往来 ✕")
            self.peer_chip.show()
        else:
            self.peer_chip.hide()
        self.refresh()

    def _tab_label(self, key: str, n: int) -> str:
        base = dict(self.TABS).get(key, key)
        return f"{base} {n}" if n else base

    # ------------------------------------------------------------------
    def _active_rows(self):
        # V4.9.5：复用后端 ACTIVE_STATES——旧实现漏了"等待接收"/"等待重连"，
        # 等待审批的任务在记录页四个页签全部隐身
        tasks = [t for t in self.be.tasks.all_tasks()
                 if t.get("status", "") in ACTIVE_STATES]
        tasks += list(self.be.incoming_views.values())
        rows = []
        for t in tasks:
            files = t.get("files", [])
            total = sum(_as_num(f.get("size")) for f in files) or 1
            done = sum(_as_num(f.get("done_bytes")) for f in files)
            direction = "发送给" if t.get("direction") == "send" else "接收自"
            names = "、".join(f.get("name", "") for f in files[:2]) + (f" 等 {len(files)} 个" if len(files) > 2 else "")
            speeds = [_as_num(f.get("speed")) for f in files]
            speed = max(speeds) if speeds else 0
            remain = total - done
            eta = (remain / speed) if speed > 0 else None
            rows.append({
                "kind": "active", "task_id": t.get("task_id", ""), "direction": t.get("direction", "send"),
                "peer": t.get("target_id", ""),   # V4.9.7：peer 过滤按 id
                "title": names, "subtitle": f"{direction} {t.get('target_name', '')} · "
                                            f"{human_size(done)} / {human_size(total)}",
                "status": t.get("status", ""), "progress": int(done * 100 / total),
                "speed": speed if t.get("status") in ("发送中", "传输中") else 0,
                "eta": eta if t.get("status") in ("发送中", "传输中") else None,
                "raw": t,
            })
        return rows

    def _failed_rows(self):
        rows = []
        for t in self.be.tasks.all_tasks():
            st = t.get("status", "")
            if st in ("失败", "已拒绝", "已取消"):
                files = t.get("files", [])
                _ts = _as_num(t.get("updated") or t.get("created") or 0)
                rows.append({
                    "kind": "failed", "task_id": t.get("task_id", ""), "direction": t.get("direction", "send"),
                    "peer": t.get("target_id", ""),   # V4.9.7：peer 过滤按 id
                    "title": "、".join(f.get("name", "") for f in files[:2]) + (f" 等 {len(files)} 个" if len(files) > 2 else ""),
                    "subtitle": f"发送给 {t.get('target_name', '')} · {len(files)} 个文件",
                    # V4.15：结构化字段 + 失败原因（终态可读）
                    "peer_name": t.get("target_name", ""),
                    "size_text": human_size(sum(_as_num(f.get("size")) for f in files)),
                    "time_text": time.strftime(
                        "%m-%d %H:%M",
                        time.localtime(_ts)
                    ) if _ts > 0 else "",
                    "fail_reason": t.get("message", "") or "",
                    "status": st, "raw": t,
                })
        return rows

    def _message_rows(self, unread_pids: set | None = None) -> list:
        """V4.9.6：全部文字消息平铺（新→旧）；对话弹窗删除后的统一入口。
        V4.9.8：out 用 direction 字段判定（不再子串匹配）；unread 标到行级。"""
        rows = []
        store = self.be.messages.store.get("conversations", {})
        names = {}
        try:
            names = {d["id"]: d["name"] for d in self.be.device_directory()}
        except Exception:
            pass
        for pid, conv in store.items():
            peer = conv.get("peer_name") or names.get(pid) or str(pid)
            is_unread = bool(unread_pids and pid in unread_pids)
            for m in conv.get("messages", []):
                if m.get("kind") == "file":
                    continue
                ts = m.get("ts", 0)
                import time as _t
                tstr = _t.strftime("%m-%d %H:%M", _t.localtime(ts)) if ts else ""
                out = m.get("direction") == "out"
                recalled = bool(m.get("recalled"))
                rows.append({
                    "kind": "message", "pid": pid, "message_id": m.get("message_id", ""),
                    "title": "" if recalled else str(m.get("text", "")),
                    "subtitle": f"{peer} · {tstr}",   # V4.10：方向由行首箭头承担
                    "out": out, "unread": is_unread and not out,
                    "recalled": recalled,
                    "status": "", "time": ts, "raw": m,
                })
        rows.sort(key=lambda x: x.get("time", 0), reverse=True)
        return rows[:500]

    def _recv_rows(self, tasks=None):
        """接收类：正在接收 + 接收失败 + 已接收历史（进行中/失败置顶，历史在后）。"""
        rows = [r for r in (tasks[0] if tasks is not None else self._active_rows()) if r.get("direction") != "send"]
        rows += [r for r in (tasks[1] if tasks is not None else self._failed_rows()) if r.get("direction") != "send"]
        rows += build_received_rows()
        return rows

    def _send_rows(self, tasks=None):
        """发送类：正在发送 + 发送失败 + 已发送历史。"""
        rows = [r for r in (tasks[0] if tasks is not None else self._active_rows()) if r.get("direction") == "send"]
        rows += [r for r in (tasks[1] if tasks is not None else self._failed_rows()) if r.get("direction") == "send"]
        rows += build_sent_rows()
        return rows

    def refresh(self):
        # V5.0.3 关键修复：先按当前模式同步可见性与「安全索引」，再构建数据。
        # 旧实现里 switch_primary 已把文件胶囊设为可见，但若随后 refresh 在构建
        # 文件行时抛异常（真实数据缺字段/记录损坏），就会停在上一屏的消息列表——
        # 表现为「点了接收/发送却显示聊天记录」。现在：文件模式先落到空态(0)，
        # 构建失败也只会显示空态/错误态，绝不会残留消息时间线(2)。
        is_files = self._mode == "files"
        self.chip_row.setVisible(is_files)
        self.filter_bar.setVisible(not is_files)
        if not is_files:
            self._refresh_messages()
            self.sel_bar.hide()
            self._update_primary_counts()
            return
        self.stack.setCurrentIndex(0)      # 安全默认：文件模式先显示空态
        self.sel_bar.hide()
        try:
            key = self._file_tab
            tasks = self._active_rows(), self._failed_rows()
            groups = {"recv": self._recv_rows(tasks), "send": self._send_rows(tasks)}
            counts = {k: len(v) for k, v in groups.items()}
            for k, b in self.chips.items():
                b.setText(self._tab_label(k, counts.get(k, 0)))
            self._update_primary_counts(counts)
            rows = groups[key]
            def state(r):
                if r.get("status") in ("已取消", "取消"):
                    return 4
                if r.get("kind") == "failed" or r.get("status") in ("失败", "发送失败"):
                    return 2
                return 1 if r.get("kind") == "active" else 3
            selected = self.state_filter.currentIndex()
            if selected:
                rows = [r for r in rows if state(r) == selected]
            kw = self.search.text().strip().lower()
            if kw:
                rows = [r for r in rows
                        if kw in str(r.get("title", "")).lower()
                        or kw in str(r.get("subtitle", "")).lower()]
            if self._peer_id or self._peer_name:
                pid = (self._peer_id or "").lower()
                pn = (self._peer_name or "").lower()
                def _peer_match(r):
                    rid = str(r.get("peer") or r.get("pid") or "").lower()
                    if pid and rid:
                        return rid == pid          # 有 id 的行按 id 精确匹配
                    return pn in str(r.get("subtitle", "")).lower()   # 旧记录回退名称
                rows = [r for r in rows if _peer_match(r)]
            self.matches.setText(f"显示 {len(rows)} 项")
            self.delegate.checkable = True   # 勾选框由行内 kind 自限（进行中行不画勾选框）
            if key == "recv":
                # 进入接收页即视为已读——未读角标只提示"有新文件"，看过列表即清除
                recs = load_json(RECV_RECORDS_PATH, {})
                changed = False
                for r in recs.values():
                    if isinstance(r, dict) and r.get("unread"):
                        r["unread"] = False
                        changed = True
                if changed:
                    save_json_atomic(RECV_RECORDS_PATH, recs)
            for r in rows:
                r["_sel"] = self._row_key(r) in self._sel
            model: TaskModel = self.view.model()
            model.set_rows(rows)
            self.stack.setCurrentIndex(1 if rows else 0)
            self.sel_bar.setVisible(bool(self._sel))
            self._update_sel_count()
            if not rows:
                self.empty._icon = "download" if key == "recv" else "upload"
                self.empty._title = "暂无接收记录" if key == "recv" else "暂无发送记录"
                self.empty._sub = ("同事发来的文件、正在接收与接收失败都会汇总在这里"
                                   if key == "recv" else "你发出的文件、正在发送与发送失败都会汇总在这里")
                self.empty.update()
        except Exception as e:
            # 兜底：任何构建异常都落到空态并显示原因，绝不把界面留在消息列表
            self.empty._icon = "warning"
            self.empty._title = "记录加载失败"
            self.empty._sub = (str(e)[:80] or e.__class__.__name__)
            self.empty.update()
            self.stack.setCurrentIndex(0)

    def _refresh_messages(self):
        """V4.16：消息模式渲染。切入即全部已读（mark_read 顺带回送已读回执），
        但先抓未读集合渲染蓝点，再清零；空态由 _render_messages 决定，不再被覆盖。"""
        store = self.be.messages.store.get("conversations", {})
        unread_pids = {pid for pid, conv in store.items() if conv.get("unread")}
        for pid in unread_pids:
            try:
                self.be.messages.mark_read(pid)
            except Exception:
                pass
        self._render_messages(unread_pids)

    def _update_primary_counts(self, counts: dict | None = None):
        """V4.16：一级页签计数——文件=四类记录总数，消息=文字消息总数，
        让「数据文件」与「消息」两侧都一眼可见各自体量。"""
        if counts is None:
            tasks = self._active_rows(), self._failed_rows()
            groups = {"recv": self._recv_rows(tasks), "send": self._send_rows(tasks)}
            counts = {k: len(v) for k, v in groups.items()}
        file_total = sum(counts.values())
        try:
            msg_total = sum(len(c.get("messages", []))
                            for c in self.be.messages.store.get("conversations", {}).values())
        except Exception:
            msg_total = 0
        self.primary._btns["files"].setText(f"文件传输 {file_total}" if file_total else "文件传输")
        self.primary._btns["messages"].setText(f"文字消息 {msg_total}" if msg_total else "文字消息")

    def _render_messages(self, unread_pids: set | None = None):
        rows = self._message_rows(unread_pids)
        kw = self.search.text().strip().lower()
        if kw:
            rows = [r for r in rows if kw in r["title"].lower() or kw in r["subtitle"].lower()]
        if self._peer_id or self._peer_name:
            pid = (self._peer_id or "").lower()
            pn = (self._peer_name or "").lower()
            rows = [r for r in rows if (pid and str(r.get("pid", "")).lower() == pid)
                    or (not pid and pn and pn in r["subtitle"].lower())]
        # V4.10：方向 / 日期筛选
        # V5.0.2：方向筛选由胶囊驱动隐藏的 combo，这里不再以可见性为开关
        if True:
            want_out = {1: False, 2: True}.get(self.msg_dir_combo.currentIndex())
            if want_out is not None:
                rows = [r for r in rows if bool(r.get("out")) == want_out]
            date = self.msg_date_edit.text().strip()
            if date:
                import time as _t2
                rows = [r for r in rows
                        if _t2.strftime("%Y-%m-%d", _t2.localtime(r.get("time", 0))) == date]
        # V4.9.9：内容签名不变则跳过重建（不打断阅读位置）；仅列表内容
        # 变化（新消息/撤回/过滤条件）才重建
        tl = self._timeline_rows(rows)
        sig = tuple((x.get("key", ""), x.get("merged", False), x.get("unread", False),
                     x.get("recalled", False), x.get("group_last", True))
                    for x in tl) + (kw, self._peer_id,
                                    self.msg_dir_combo.currentIndex(),
                                    self.msg_date_edit.text().strip())
        if sig == getattr(self, "_msg_sig", None):
            return
        self._msg_sig = sig
        self.msg_list.clear()
        for x in tl:
            it = QListWidgetItem()
            if x["kind"] == "day":
                it.setFlags(Qt.NoItemFlags)     # 日期分隔不可选中/批量
            it.setData(_MsgDelegate.ROW, x)
            self.msg_list.addItem(it)
        # V4.9.9：空态不再塞占位 Item（旧实现 Delegate 收到空正文画出空白气泡）
        self.stack.setCurrentIndex(2 if tl else 3)
        self.empty_msg.setVisible(not tl)
        n_msg = sum(1 for x in tl if x["kind"] == "msg")
        self.msg_count_lbl.setText(f"共 {n_msg} 条")
        filtering = bool(kw or self._peer_id or self._peer_name
                         or self.msg_dir_combo.currentIndex() != 0
                         or self.msg_date_edit.text().strip())
        self.clear_filter_btn.setVisible(filtering)
        if tl:
            self.msg_list.scrollToBottom()      # 时间线旧→新，底部即最新

    # ---------------- V4.14 消息时间线 ----------------
    def _timeline_rows(self, rows: list) -> list:
        """平铺消息行 → 时间线：整体旧→新；按天分组加日期胶囊；
        同设备同方向 5 分钟内的连续消息合并（后续条省略头像与名称）。"""
        import time as _t
        import datetime as _dt
        days: dict = {}
        for r in rows:
            dk = _t.strftime("%Y-%m-%d", _t.localtime(r.get("time", 0) or 0))
            days.setdefault(dk, []).append(r)
        today = _dt.date.today()
        out: list = []
        for dk in sorted(days.keys()):
            d = _dt.date.fromisoformat(dk)
            delta = (today - d).days
            if delta == 0:
                label = "今天"
            elif delta == 1:
                label = "昨天"
            elif 0 < delta < 7:
                label = "周" + "一二三四五六日"[d.weekday()]
            elif d.year == today.year:
                label = f"{d.month}月{d.day}日"
            else:
                label = f"{d.year}年{d.month}月{d.day}日"
            out.append({"kind": "day", "label": label, "key": "day:" + dk})
            msgs = sorted(days[dk], key=lambda x: x.get("time", 0))
            n = len(msgs)
            for i, m in enumerate(msgs):
                prev = msgs[i - 1] if i else None
                nxt = msgs[i + 1] if i + 1 < n else None

                def _same(a, b):
                    return (a is not None and b is not None
                            and str(a.get("pid")) == str(b.get("pid"))
                            and bool(a.get("out")) == bool(b.get("out"))
                            and not a.get("recalled") and not b.get("recalled")
                            and abs((a.get("time") or 0) - (b.get("time") or 0)) < 300)
                merged = bool(_same(prev, m))
                group_last = not _same(m, nxt)
                raw = m.get("raw") or {}
                t = m.get("time", 0)
                peer_name = str(m.get("subtitle", "")).split(" · ")[0]
                out.append({
                    "kind": "msg", "pid": str(m.get("pid", "")),
                    "name": str(raw.get("from_name") or peer_name),
                    "time": _t.strftime("%H:%M", _t.localtime(t)) if t else "",
                    "text": m.get("title", ""), "out": bool(m.get("out")),
                    "recalled": bool(m.get("recalled")), "unread": bool(m.get("unread")),
                    "status": str(raw.get("status", "")),
                    "message_id": m.get("message_id", ""),
                    "key": m.get("message_id", ""), "merged": merged,
                    "group_last": group_last,
                })
        return out

    def _view_msg_full(self, idx):
        """V4.14：双击查看消息全文（长消息时间线内截断时）。"""
        row = idx.data(_MsgDelegate.ROW) or {}
        if row.get("kind") != "msg" or row.get("recalled") or not row.get("text"):
            return
        from PySide6.QtWidgets import QDialog, QTextEdit
        dlg = QDialog(self)
        dlg.setWindowTitle("消息全文")
        dlg.resize(520, 430)
        v = QVBoxLayout(dlg)
        v.setContentsMargins(18, 14, 18, 14)
        v.setSpacing(10)
        meta = QLabel(("我发出 · " if row.get("out") else "")
                      + f"{row.get('name', '')} · {row.get('time', '')}")
        meta.setObjectName("muted")
        v.addWidget(meta)
        edit = QTextEdit()
        edit.setReadOnly(True)
        edit.setPlainText(str(row.get("text", "")))
        v.addWidget(edit, 1)
        rowb = QHBoxLayout()
        rowb.addStretch(1)
        bc = button("复制全文", "soft", fixed_width=104)
        bc.clicked.connect(lambda: (QGuiApplication.clipboard().setText(
            str(row.get("text", ""))), self.win.toast("已复制"), bc.setText("已复制")))
        rowb.addWidget(bc)
        bk = button("关闭", "default", fixed_width=84)
        bk.clicked.connect(dlg.close)
        rowb.addWidget(bk)
        v.addLayout(rowb)
        dlg.exec()

    def _msg_menu(self, pos):
        """V4.14：消息右键——复制 / 查看全文 / 删除这条 / 批量删除 / 全部清除。"""
        idx = self.msg_list.indexAt(pos)
        if not idx.isValid():
            return
        row = idx.data(_MsgDelegate.ROW) or {}
        if row.get("kind") != "msg":
            return
        recalled = bool(row.get("recalled"))
        text = str(row.get("text", ""))
        mid = str(row.get("message_id", ""))
        mm = QMenu(self)
        if not recalled and text:
            mm.addAction("复制消息内容", lambda: (QGuiApplication.clipboard().setText(text),
                                                  self.win.toast("已复制")))
            mm.addAction("查看完整消息", lambda: self._view_msg_full(idx))
        mm.addAction("删除这条消息", lambda: self._delete_messages([mid]))
        mm.addSeparator()
        sel = self.msg_list.selectedItems()
        if len(sel) > 1:
            mids = [(it.data(_MsgDelegate.ROW) or {}).get("message_id", "") for it in sel]
            mids = [m for m in mids if m]
            mm.addAction(f"批量删除所选（{len(mids)} 条）", lambda: self._delete_messages(mids))
        else:
            mm.addAction("批量删除（按住 Ctrl/Shift 多选）",
                         lambda: self.win.toast("按住 Ctrl 或 Shift 点选多条消息后，再右键选择批量删除"))
        mm.addSeparator()
        mm.addAction("全部清除消息记录", self._clear_all_messages)
        mm.exec(self.msg_list.viewport().mapToGlobal(pos))

    def _delete_messages(self, mids):
        """V4.10-beta3：删除消息（含批量）。二次确认；文件与传输记录不受影响。"""
        from qt_dialogs import confirm
        mids = [m for m in mids if m]
        if not mids:
            self.win.toast("该条目无法定位消息 ID")
            return
        if not confirm(self, "删除消息",
                       f"删除所选 {len(mids)} 条消息记录？不影响已传输的文件。此操作不可撤销。",
                       ok_text="删除", danger=True, theme=self._theme):
            return
        store = self.be.messages.store
        convs = store.get("conversations", {})
        n = 0
        for conv in convs.values():
            msgs = conv.get("messages", [])
            keep = [m for m in msgs if m.get("message_id") not in set(mids)]
            n += len(msgs) - len(keep)
            conv["messages"] = keep
        try:
            self.be.messages._persist()
        except Exception:
            pass
        self._msg_sig = None
        self.refresh()
        self.win.toast(f"已删除 {n} 条消息")

    def _clear_all_messages(self):
        from qt_dialogs import confirm
        total = sum(len(c.get("messages", []))
                    for c in self.be.messages.store.get("conversations", {}).values())
        if not total:
            self.win.toast("消息记录已是空的")
            return
        if not confirm(self, "全部清除消息记录",
                       f"清空全部 {total} 条消息记录？不影响已传输的文件与传输记录。此操作不可撤销。",
                       ok_text="全部清空", danger=True, theme=self._theme):
            return
        for c in self.be.messages.store.get("conversations", {}).values():
            c["messages"] = []
            c["unread"] = 0
        try:
            self.be.messages._persist()
        except Exception:
            pass
        self._msg_sig = None
        self.refresh()
        self.win.toast(f"已清空 {total} 条消息记录")

    # ------------------------------------------------------------------
    def _on_action(self, r, action: str):
        raw = r.get("raw") or {}
        tid = r.get("task_id", "")
        if action == "pause":
            paused = r.get("status") == "已暂停"
            self.be.engine.toggle_pause(tid, not paused)
        elif action == "cancel":
            import control_ui
            control_ui.stop_send(self.win, tid,
                                 sum(_as_num(f.get("done_bytes")) for f in r.get("raw", {}).get("files", [])),
                                 sum(_as_num(f.get("size")) for f in r.get("raw", {}).get("files", [])))
        elif action == "stop_recv":
            import control_ui
            control_ui.stop_receive(self.win, r.get("raw") or {},
                                    sum(_as_num(f.get("done_bytes")) for f in r.get("raw", {}).get("files", [])),
                                    sum(_as_num(f.get("size")) for f in r.get("raw", {}).get("files", [])))
        elif action == "retry":
            self.be.tasks.retry_task(tid)
        elif action == "open":
            if r.get("path"):
                self.open_path(r["path"])
            if r.get("unread") and r.get("rid"):  # V4.9.2 打开即已读，取代标为已读按钮
                recs = load_json(RECV_RECORDS_PATH, {})
                if r["rid"] in recs:
                    recs[r["rid"]]["unread"] = False
                    save_json_atomic(RECV_RECORDS_PATH, recs)
        elif action == "dir":
            if r.get("path"):
                self.open_path(str(Path(r["path"]).parent))
        elif action == "delrec":
            self._delete_record(r)
        elif action == "menu":
            pass
        self.refresh()

    def _menu_at(self, pos: QPoint):
        idx = self.view.indexAt(pos)
        mm = QMenu(self)
        if not idx.isValid():
            # 空白处右键：批量操作
            if self._current_rows():
                mm.addAction("全选 / 取消全选", self.select_all)
                if self._sel:
                    mm.addAction(f"删除所选（{len(self._sel)}）", self.batch_delete)
                mm.addAction("清空全部记录", self.clear_all)
                mm.exec(self.view.viewport().mapToGlobal(pos))
            return
        r = idx.data(Qt.UserRole)
        if r.get("kind") in ("received", "sent", "failed"):
            if self._row_key(r) in self._sel:
                mm.addAction("取消选择此条", lambda: self._toggle_sel(r))
            else:
                mm.addAction("选择此条", lambda: self._toggle_sel(r))
            mm.addSeparator()
        if r.get("kind") in ("received", "sent"):
            if r.get("path") and not r.get("missing"):
                mm.addAction("打开文件", lambda: self._on_action(r, "open"))
            if r.get("path"):
                mm.addAction("打开文件夹", lambda: self._on_action(r, "dir"))
            if r.get("kind") == "sent":
                # V4.9.7：撤回入口文案明示"待对方确认"
                mm.addAction("撤回文件（待对方确认）", lambda: self._recall(r))
                # V5.3 / C-09：待确认状态下可撤销撤回请求
                try:
                    import lan_core as _lc
                    _pnd = _lc.load_json(_lc.RECALL_PENDING_PATH, {})
                    _rid = str((r.get("raw") or {}).get("id", ""))
                    if _rid in _pnd and _pnd[_rid].get("sender_id") == self.be.cfg["device_id"]:
                        mm.addAction("撤销撤回请求", lambda: (
                            __import__("control_ui").recall_pending(self.win, r.get("raw") or {}),
                            self.refresh()))
                except Exception:
                    pass
            mm.addAction("删除记录", lambda: self._on_action(r, "delrec"))
        elif r.get("kind") == "failed":
            if r.get("direction") == "send":
                mm.addAction("重试", lambda: (self.be.tasks.retry_task(r.get("task_id", "")), self.refresh()))
            mm.addAction("删除记录", lambda: self._on_action(r, "delrec"))
        elif r.get("kind") == "active":
            # V5.3 / C-07：统一操作列（暂停/继续 · 停止/取消 · 查看详情）
            if r.get("direction") == "send":
                paused = r.get("status") == "已暂停"
                mm.addAction("继续" if paused else "暂停", lambda: self._on_action(r, "pause"))
                mm.addAction("停止发送", lambda: self._on_action(r, "cancel"))
                if r.get("status") == "等待接收":
                    mm.addAction("撤回申请", lambda: self._on_action(r, "cancel"))
            else:
                mm.addAction("停止接收", lambda: self._on_action(r, "stop_recv"))
            mm.addAction("查看详情", lambda: self.win.toast(
                f"{r.get('title', '')} · {r.get('status', '')} · {r.get('subtitle', '')}"))
        mm.addSeparator()
        mm.addAction("全选 / 取消全选", self.select_all)
        if self._sel:
            mm.addAction(f"删除所选（{len(self._sel)}）", self.batch_delete)
        mm.addAction("清空全部记录", self.clear_all)
        mm.exec(self.view.viewport().mapToGlobal(pos))

    def _recall(self, r):
        """V4.9.6：记录页撤回已发送文件（复用 lan_core.recall_file）。"""
        import lan_core as core
        raw = dict(r.get("raw") or {})
        if not raw.get("target_ip") or not raw.get("target_port"):
            self.win.toast("该记录缺少目标地址，无法撤回")
            return
        if raw.get("status") not in ("已送达", "已完成", ""):
            self.win.toast("仅已送达的文件可撤回")
            return

        def _done(ok, msg):
            # V5.3 / C-05 + C-09：202 只是「待确认」，真正结果由 /api/recall/callback 回传
            if ok:
                text = "撤回请求已送达，等待对方确认（5 分钟内有效）"
            elif "timed out" in str(msg).lower() or "timeout" in str(msg).lower() or "超时" in str(msg):
                text = "对方不在线或未响应，未能撤回；可稍后在记录中重试"
            else:
                text = f"撤回失败：{msg}"
            self.win.bridge.post(lambda: self.win.toast(text))
        core.recall_file(raw, self.be.cfg["device_id"], _done,
                         sender_port=int(getattr(self.be, "http_port", 0) or 8765))
        self.win.toast("撤回请求已发送，待对方 JDrop 确认后移除…")

    def open_path(self, path):
        try:
            if sys.platform == "darwin":
                import subprocess
                subprocess.Popen(["open", path])
            elif os.name == "nt":
                os.startfile(path)
            else:
                import subprocess
                subprocess.Popen(["xdg-open", path])
        except Exception as e:
            self.win.toast(f"无法打开：{e}")
