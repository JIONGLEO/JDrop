# -*- coding: utf-8 -*-
"""qt_pages_message —— V4.8.0 通信页。

布局（微信 PC 式）：
┌────────────┬──────────────────────────────────────────┐
│ 消息    多选 │ 头像 名称 · 在线/IP            备注 ···  │
│ [搜索]     ├──────────────────────────────────────────┤
│ 会话行      │ 审批横幅（有等待确认的发送申请时）           │
│ 会话行      ├──────────────────────────────────────────┤
│ …          │ 消息流（QListView + ChatDelegate）          │
│            ├──────────────────────────────────────────┤
│            │ 工具条  [附件][文件夹][表情]               │
│            │ 输入框                          [发送]     │
└────────────┴──────────────────────────────────────────┘
署名：小囧同学
"""
from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QPoint, QSize, Signal
from PySide6.QtGui import QFont, QColor, QCursor, QGuiApplication
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QLineEdit,
                               QSizePolicy, QMenu, QScrollArea, QGridLayout, QToolButton,
                               QFileDialog, QTextEdit, QInputDialog, QStackedWidget,
                               QAbstractItemView, QDialog, QDialogButtonBox,
                               QTreeWidget, QTreeWidgetItem, QComboBox, QHeaderView)

import qt_icons
import qt_theme
from qt_theme import palette
from qt_widgets import (Avatar, button, icon_button, set_tool_icon, SearchBox, badge_label,
                        Toast, EmptyState, hline, SettingRow, clear_layout, elide, fmt_time)
from qt_models import conversation_view, ConversationModel
from qt_chat_model import chat_view, ChatModel
from qt_backend import (load_requests, save_requests, create_grant, http_post_json, save_config,
                        clamp_display_name, MSG_MAX_BYTES, MSG_RECALL_WINDOW,
                        POLICY_LABELS, human_size)
from lan_core import APP_NAME, APP_VERSION
import lan_core as core


EMOJIS = ["😀", "😄", "😂", "🤣", "😊", "😍", "😘", "😎", "🤔", "😴",
          "😭", "😡", "👍", "👎", "👏", "🙏", "💪", "🎉", "❤️", "🔥",
          "✅", "❌", "⭐", "🌹", "🍀", "☕", "🎁", "📌", "💡", "🚀"]


class AttachChip(QFrame):
    """附件托盘里的单个文件条：图标 + 名称 + 大小 + 移除。"""
    remove_requested = Signal(str)

    def __init__(self, path: str, theme: str, parent=None):
        super().__init__(parent)
        self.setObjectName("attach_chip")
        self._path = path
        self._theme = theme
        self._size = 0
        p = Path(path)
        try:
            if p.is_dir():
                self._size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
                self._label, self._is_dir = p.name, True
            else:
                self._size = p.stat().st_size
                self._label, self._is_dir = p.name, False
        except OSError:
            self._label, self._is_dir = p.name, False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 3, 4, 3)
        lay.setSpacing(6)
        self.icon = QLabel()
        self.icon.setFixedSize(16, 16)
        lay.addWidget(self.icon)
        self.name = QLabel(elide(self._label, 180, QFont("Microsoft YaHei UI", 9)))
        lay.addWidget(self.name)
        size_text = f"文件夹 · {human_size(self._size)}" if self._is_dir else human_size(self._size)
        self.size = QLabel(size_text)
        self.size.setObjectName("muted")
        lay.addWidget(self.size)
        self.btn = QToolButton()
        self.btn.setObjectName("attach_remove")
        self.btn.setCursor(Qt.PointingHandCursor)
        self.btn.setFixedSize(18, 18)
        self.btn.setToolTip("移除")
        self.btn.clicked.connect(lambda: self.remove_requested.emit(self._path))
        lay.addWidget(self.btn)
        self.setFixedHeight(26)
        self.set_theme(theme)

    def set_theme(self, theme: str):
        self._theme = theme
        pal = palette(theme)
        ic = "folder" if self._is_dir else qt_icons.file_icon_name(self._label)
        self.icon.setPixmap(qt_icons.icon_pixmap(ic, pal["WARNING"] if self._is_dir else pal["PRIMARY"], 16,
                                                  self.devicePixelRatioF()))
        self.btn.setText("×")
        self.btn.setStyleSheet(f"color:{pal['TEXT_3']}; font-size:14px; border:none; background:transparent;")


class Composer(QFrame):
    """输入区：附件托盘（内嵌）+ 工具条 + 多行输入 + 发送。"""
    send_requested = Signal()
    files_requested = Signal()
    folder_requested = Signal()
    emoji_requested = Signal(QPoint)
    changed = Signal(int)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("composer")
        self._theme = "light"
        self._files: list = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 8, 16, 12)
        lay.setSpacing(6)
        # 附件托盘（V4.8.2：内嵌于输入框上方，有附件时才显示）
        self.tray = QFrame()
        self.tray.setObjectName("attach_tray")
        self.tray_lay = QGridLayout(self.tray)
        self.tray_lay.setContentsMargins(8, 5, 8, 5)
        self.tray_lay.setSpacing(6)
        self.tray.setVisible(False)
        lay.addWidget(self.tray)
        tools = QHBoxLayout()
        tools.setSpacing(4)
        self.btn_file = icon_button("paperclip", "发送文件")
        self.btn_folder = icon_button("folder", "发送文件夹")
        self.btn_emoji = icon_button("emoji", "表情")
        self.btn_file.clicked.connect(self.files_requested)
        self.btn_folder.clicked.connect(self.folder_requested)
        self.btn_emoji.clicked.connect(self._emoji)
        for b in (self.btn_file, self.btn_folder, self.btn_emoji):
            tools.addWidget(b)
        tools.addStretch(1)
        self.pending_lbl = QLabel("")
        self.pending_lbl.setObjectName("primary")
        tools.addWidget(self.pending_lbl)
        lay.addLayout(tools)
        row = QHBoxLayout()
        row.setSpacing(10)
        self.edit = QTextEdit()
        self.edit.setObjectName("composer_edit")
        self.edit.setFixedHeight(72)
        self.edit.setPlaceholderText("输入消息，Enter 发送，Shift+Enter 换行")
        self.edit.installEventFilter(self)
        row.addWidget(self.edit, 1)
        self.send_btn = button("发送", "primary", fixed_width=84)
        self.send_btn.setFixedHeight(36)
        self.send_btn.clicked.connect(self.send_requested)
        row.addWidget(self.send_btn, 0, Qt.AlignBottom)
        lay.addLayout(row)

    def set_theme(self, theme: str):
        self._theme = theme
        p = palette(theme)
        for b, ic in ((self.btn_file, "paperclip"), (self.btn_folder, "folder"), (self.btn_emoji, "emoji")):
            set_tool_icon(b, ic, p["TEXT_2"], 18)
        self.pending_lbl.setStyleSheet(f"color: {p['PRIMARY']}; font-size: 12px;")
        self.tray.setStyleSheet(
            f"QFrame#attach_tray{{background:{p['BG']};border:1px solid {p['BORDER']};border-radius:8px;}}"
            f"QFrame#attach_chip{{background:{p['CARD']};border:1px solid {p['BORDER']};border-radius:6px;}}")
        for chip in self._chips():
            chip.set_theme(theme)

    # ---- 附件管理（V4.8.2：真源在 Composer） ----
    def _chips(self) -> list:
        return self.tray.findChildren(AttachChip)

    def files(self) -> list:
        return list(self._files)

    def set_files(self, files: list):
        self._files = list(files)
        self._rebuild_tray()

    def add_files(self, files: list):
        for f in files:
            if f not in self._files:
                self._files.append(f)
        self._rebuild_tray()

    def remove_file(self, path: str):
        self._files = [f for f in self._files if f != path]
        self._rebuild_tray()

    def take_files(self) -> list:
        out = list(self._files)
        self._files = []
        self._rebuild_tray()
        return out

    def _rebuild_tray(self):
        # V4.9.5：清空全部子控件（含 "+N" QLabel）——旧实现只删 chip，
        # 附件从 >3 减到 ≤3 后旧 "+N" 残留，多次重建还会叠加
        while self.tray_lay.count():
            item = self.tray_lay.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()
        n = len(self._files)
        self.tray.setVisible(n > 0)
        self.pending_lbl.setText(f"待发送 {n} 项" if n else "")
        # 最多展示 3 个 + 「+N」折叠
        shown = self._files[:3]
        for i, path in enumerate(shown):
            chip = AttachChip(path, self._theme, self.tray)
            chip.remove_requested.connect(self.remove_file)
            self.tray_lay.addWidget(chip, i // 3, i % 3)
        if n > 3:
            more = QLabel(f"+{n - 3} 项")
            more.setObjectName("muted")
            more.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
            self.tray_lay.addWidget(more, 1, 0, 1, 3)
        self.changed.emit(n)

    def text(self) -> str:
        return self.edit.toPlainText()

    def clear(self):
        self.edit.clear()

    def set_pending(self, n: int):
        """兼容旧接口：n==0 清空，否则按当前 _files 刷新。"""
        if n == 0:
            self._files = []
        self._rebuild_tray()

    def _emoji(self):
        self.emoji_requested.emit(self.btn_emoji.mapToGlobal(QPoint(0, self.btn_emoji.height())))

    def eventFilter(self, obj, e):
        if obj is self.edit and e.type() == e.Type.KeyPress:
            if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not (e.modifiers() & Qt.ShiftModifier):
                self.send_requested.emit()
                return True
        return super().eventFilter(obj, e)


class EmojiPopup(QMenu):
    picked = Signal(str)

    def __init__(self, theme: str, parent=None):
        super().__init__(parent)
        self._theme = theme
        self.setFixedWidth(6 * 38 + 16)
        host = QWidget()
        grid = QGridLayout(host)
        grid.setContentsMargins(8, 8, 8, 8)
        grid.setSpacing(2)
        for i, e in enumerate(EMOJIS):
            b = QToolButton()
            b.setObjectName("icon_btn")
            b.setText(e)
            b.setFixedSize(36, 36)
            b.setStyleSheet("font-size: 20px;")
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _, ee=e: (self.picked.emit(ee), self.close()))
            grid.addWidget(b, i // 6, i % 6)
        from PySide6.QtWidgets import QWidgetAction
        act = QWidgetAction(self)
        act.setDefaultWidget(host)
        self.addAction(act)


class GlobalRecordView(QFrame):
    """V4.10：全局消息记录查看器（紧凑行，非聊天气泡）。

    未选择具体会话时作为记录页默认视图：全设备消息时间倒序，
    支持设备 / 方向 / 日期 / 关键词筛选；右键复制，双击进入单设备会话。
    不把不同设备混排成气泡。"""

    open_conversation = Signal(str)

    def __init__(self, page: "MessagePage"):
        super().__init__()
        self.page = page
        self._theme = "light"
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        # 筛选行
        bar = QFrame()
        bar.setObjectName("titlebar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(20, 8, 16, 8)
        bl.setSpacing(8)
        bl.addWidget(QLabel("设备"))
        self.dev_combo = QComboBox()
        self.dev_combo.setMinimumWidth(150)
        self.dev_combo.currentIndexChanged.connect(lambda _: self.refresh_rows())
        bl.addWidget(self.dev_combo)
        bl.addWidget(QLabel("方向"))
        self.dir_combo = QComboBox()
        self.dir_combo.addItems(["全部", "收到的", "发出的"])
        self.dir_combo.currentIndexChanged.connect(lambda _: self.refresh_rows())
        bl.addWidget(self.dir_combo)
        bl.addWidget(QLabel("日期"))
        self.date_edit = QLineEdit()
        self.date_edit.setPlaceholderText("YYYY-MM-DD（可空）")
        self.date_edit.setFixedWidth(150)
        self.date_edit.textChanged.connect(lambda _: self.refresh_rows())
        bl.addWidget(self.date_edit)
        self.kw_edit = SearchBox("关键词搜索")
        self.kw_edit.textChanged.connect(lambda _: self.refresh_rows())
        bl.addWidget(self.kw_edit, 1)
        lay.addWidget(bar)
        # 记录表
        self.tree = QTreeWidget()
        self.tree.setObjectName("recordtree")
        self.tree.setHeaderLabels(["时间", "方向", "设备", "内容"])
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.itemDoubleClicked.connect(
            lambda item, _col: self.open_conversation.emit(item.data(0, Qt.UserRole)))
        hdr = self.tree.header()
        hdr.setSectionResizeMode(3, QHeaderView.Stretch)
        for col, w in ((0, 150), (1, 64), (2, 170)):
            hdr.setSectionResizeMode(col, QHeaderView.Fixed)
            self.tree.setColumnWidth(col, w)
        self.tree.setSelectionMode(QAbstractItemView.ExtendedSelection)
        lay.addWidget(self.tree, 1)

    # ------------------------------------------------------------------
    def _all_rows(self) -> list:
        """[(ts, direction, peer_id, peer_name, text, mid)] 全设备消息池。"""
        out = []
        store = self.page.be.messages.store
        for pid, conv in store.get("conversations", {}).items():
            pname = conv.get("peer_name") or pid
            for m in conv.get("messages", []):
                if m.get("recalled"):
                    text = "（已撤回）"
                elif m.get("kind") == "file":
                    names = "、".join(f.get("name", "") for f in m.get("files", []))
                    text = f"[文件] {names}"
                else:
                    text = str(m.get("text", ""))
                out.append((float(m.get("ts", 0) or 0), str(m.get("direction", "in")),
                            pid, pname, text, m.get("message_id", "")))
        out.sort(key=lambda r: -r[0])
        return out

    def refresh_rows(self):
        rows = self._all_rows()
        dev = self.dev_combo.currentData()
        direction = {0: None, 1: "in", 2: "out"}.get(self.dir_combo.currentIndex())
        date = self.date_edit.text().strip()
        kw = self.kw_edit.text().strip().lower()
        self.tree.setUpdatesEnabled(False)
        self.tree.clear()
        for ts, d, pid, pname, text, mid in rows:
            if dev and pid != dev:
                continue
            if direction and d != direction:
                continue
            if date and time.strftime("%Y-%m-%d", time.localtime(ts)) != date:
                continue
            if kw and kw not in text.lower() and kw not in pname.lower():
                continue
            item = QTreeWidgetItem([
                time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts)),
                "收到" if d == "in" else "发出", pname,
                text.replace("\n", " ")[:400]])
            item.setData(0, Qt.UserRole, pid)
            item.setToolTip(3, text)
            self.tree.addTopLevelItem(item)
        self.tree.setUpdatesEnabled(True)

    def refresh_devices(self):
        """筛选下拉的设备清单（来自会话，保持稳定排序）。"""
        convs = self.page.be.messages.store.get("conversations", {})
        items = sorted(((pid, (c.get("peer_name") or pid))
                        for pid, c in convs.items()), key=lambda x: x[1])
        keep = self.dev_combo.currentData()
        self.dev_combo.blockSignals(True)
        self.dev_combo.clear()
        self.dev_combo.addItem("全部设备", None)
        for pid, name in items:
            self.dev_combo.addItem(name, pid)
        if keep:
            i = self.dev_combo.findData(keep)
            if i >= 0:
                self.dev_combo.setCurrentIndex(i)
        self.dev_combo.blockSignals(False)
        self.refresh_rows()

    def _menu(self, pos):
        mm = QMenu(self)
        texts = [it.text(3) for it in self.tree.selectedItems() if it.text(3)]
        mm.addAction("复制内容", lambda: QGuiApplication.clipboard().setText("\n".join(texts)))
        sel = self.tree.currentItem()
        if sel:
            mm.addAction("进入该设备会话",
                         lambda: self.open_conversation.emit(sel.data(0, Qt.UserRole)))
        mm.exec(self.tree.viewport().mapToGlobal(pos))

    def set_theme(self, theme: str):
        self._theme = theme


class MessagePage(QWidget):
    unread_changed = Signal(int)  # 未读总数变化（已读标记后立即通知主窗口刷新导航徽标）

    def __init__(self, win, compact: bool = False):
        super().__init__()
        self.win = win
        self.be = win.be
        self._compact = compact
        self.selected: str | None = None
        self.multi_mode = False
        self.checked: set = set()
        self._theme = "light"
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        # ---------------- 左：会话列表 ----------------
        left = QFrame()
        left.setObjectName("sidebar")
        left.setFixedWidth(272)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(12, 14, 12, 10)
        ll.setSpacing(10)
        head = QHBoxLayout()
        t = QLabel("消息")
        t.setObjectName("h2")
        head.addWidget(t)
        head.addStretch(1)
        # V4.9：通信页降为次级入口，提供返回传输首页
        self.home_btn = icon_button("send", "返回传输首页")
        self.home_btn.setToolTip("返回传输首页（文件优先）")
        self.home_btn.clicked.connect(lambda: self.win.switch("transfer"))
        head.addWidget(self.home_btn)
        # V4.8.4：手机互传入口进通信栏，扫码弹窗随手可开
        self.mobile_btn = icon_button("qr", "手机互传")
        self.mobile_btn.setToolTip("手机互传：扫码接入，零安装")
        self.mobile_btn.clicked.connect(self.win.open_mobile_dialog)
        head.addWidget(self.mobile_btn)
        self.multi_btn = button("多选", "ghost", fixed_width=56)
        self.multi_btn.clicked.connect(self.toggle_multi)
        head.addWidget(self.multi_btn)
        ll.addLayout(head)
        self.search = SearchBox("搜索")
        self.search.textChanged.connect(lambda _: self.refresh_list())
        ll.addWidget(self.search)
        self.conv_view = conversation_view(self)
        self.conv_view.clicked.connect(self._on_conv_clicked)
        self.conv_view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.conv_view.customContextMenuRequested.connect(self._conv_menu)
        ll.addWidget(self.conv_view, 1)
        lay.addWidget(left)
        if compact:  # V4.9.2：会话列表移除，对话仅由设备双击弹窗承载
            left.hide()
        # ---------------- 右：聊天区 ----------------
        right = QFrame()
        right.setObjectName("chatbg")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        # 标题栏
        tb = QFrame()
        tb.setObjectName("titlebar")
        tb.setFixedHeight(56)
        tbl = QHBoxLayout(tb)
        tbl.setContentsMargins(20, 0, 16, 0)
        tbl.setSpacing(12)
        self.title_avatar = Avatar(34, show_status=True)
        tbl.addWidget(self.title_avatar)
        tcol = QVBoxLayout()
        tcol.setSpacing(1)
        self.title_name = QLabel("选择一位同事开始聊天")
        self.title_name.setObjectName("h2")
        self.title_sub = QLabel("")
        self.title_sub.setObjectName("tiny")
        tcol.addWidget(self.title_name)
        tcol.addWidget(self.title_sub)
        tbl.addLayout(tcol)
        tbl.addStretch(1)
        self.note_btn = button("备注", "ghost", fixed_width=56)
        self.note_btn.clicked.connect(self.edit_note)
        tbl.addWidget(self.note_btn)
        self.more_btn = icon_button("more", "更多")
        self.more_btn.clicked.connect(self.show_more_menu)
        tbl.addWidget(self.more_btn)
        rl.addWidget(tb)
        # 审批横幅
        self.request_bar = QFrame()
        self.request_bar.setObjectName("card")
        self.request_bar.setFixedHeight(52)
        self.request_bar.hide()
        rbl = QHBoxLayout(self.request_bar)
        rbl.setContentsMargins(16, 0, 12, 0)
        rbl.setSpacing(10)
        self.req_label = QLabel("")
        rbl.addWidget(self.req_label, 1)
        self.req_allow = button("允许本次", "primary", fixed_width=88)
        self.req_allow.clicked.connect(self._allow_request)
        self.req_deny = button("拒绝", "ghost", fixed_width=56)
        self.req_deny.clicked.connect(self._deny_request)
        rbl.addWidget(self.req_allow)
        rbl.addWidget(self.req_deny)
        self._pending_req = None
        rl.addWidget(self.request_bar)
        # 消息流
        self.chat_stack = QStackedWidget()
        self.chat_empty = EmptyState("chat", "选择左侧同事，开始传输文件与消息",
                                     "拖入文件或文件夹即可发送")
        self.chat_view = chat_view(self)
        self.chat_model: ChatModel = self.chat_view.model()
        self.chat_model.open_file.connect(self.open_file_msg)
        self.chat_model.menu.connect(self._bubble_menu)
        self.chat_stack.addWidget(self.chat_empty)
        self.chat_stack.addWidget(self.chat_view)
        # V4.10：全局记录查看器（未选择会话时的默认视图，紧凑记录+筛选）
        self.record_view = GlobalRecordView(self)
        self.record_view.open_conversation.connect(self._open_from_records)
        self.chat_stack.addWidget(self.record_view)
        rl.addWidget(self.chat_stack, 1)
        # 输入区
        self.composer = Composer()
        self.composer.send_requested.connect(self.send)
        self.composer.files_requested.connect(self.pick_files)
        self.composer.folder_requested.connect(self.pick_folder)
        self.composer.emoji_requested.connect(self.show_emoji)
        rl.addWidget(self.composer)
        lay.addWidget(right, 1)
        self.set_theme(self._theme)

    # ------------------------------------------------------------------
    def set_theme(self, theme: str):
        self._theme = theme
        self.conv_view._theme_name = theme
        self.chat_view._theme_name = theme
        self.chat_empty.set_theme(theme)
        self.conv_view.viewport().update()
        self.chat_view.viewport().update()
        self.composer.set_theme(theme)
        p = palette(theme)
        set_tool_icon(self.more_btn, "more", p["TEXT_2"], 18)
        set_tool_icon(self.mobile_btn, "qr", p["TEXT_2"], 18)
        self.title_avatar._theme = theme
        self.refresh_list()
        self.refresh_chat()

    # ------------------------------------------------------------------
    # 会话列表
    # ------------------------------------------------------------------
    def conversations(self):
        store = self.be.messages.store
        peers = {p["id"]: p for p in self.be.discovery.snapshot()}
        # V4.9.5：网页设备在线状态查统一目录（旧实现只查原生 discovery，
        # 手机会话在列表/标题栏永远显示"离线"）
        webmap = {d["id"]: d for d in self.be.device_directory()
                  if d.get("kind") == "web"}
        result = {}
        for cid, conv in store["conversations"].items():
            if cid.startswith("group:") or cid.startswith("multi:"):
                continue
            peer = peers.get(cid)
            online = peer is not None or bool(webmap.get(cid, {}).get("online"))
            result[cid] = dict(peer_id=cid, name=(peer or conv).get("name") or conv.get("peer_name", "同事"),
                               peer=peer or conv, messages=conv.get("messages", []),
                               unread=conv.get("unread", 0), online=online)
        for pid, peer in peers.items():
            if pid not in result and not pid.startswith(("group:", "multi:")):
                result[pid] = dict(peer_id=pid, name=self.be.peer_display(peer), peer=peer,
                                   messages=[], unread=0, online=True)
        items = list(result.values())
        items.sort(key=lambda c: max([m.get("ts", 0) for m in c["messages"]] or [0]), reverse=True)
        return items

    def refresh_list(self):
        kw = self.search.text().strip().lower()
        rows = []
        for c in self.conversations():
            if kw and kw not in c["name"].lower() and not any(
                    kw in m.get("text", "").lower() for m in c["messages"]):
                continue
            msgs = c["messages"]
            preview, ts = "在线", 0
            if msgs:
                last = msgs[-1]
                ts = last.get("ts", 0)
                if last.get("recalled"):
                    preview = "该消息已撤回"
                elif last.get("kind") == "file":
                    names = "、".join(f["name"] for f in last.get("files", [])[:2])
                    preview = f"[文件] {names}"
                    if last.get("status") == "sending":
                        preview += " · 传输中"
                else:
                    preview = last.get("text", "").replace("\n", " ")
            name = self.be.peer_display(c["peer"]) if c["peer"] else c["name"]
            rows.append(dict(peer_id=c["peer_id"], name=name, preview=preview, ts=ts,
                             unread=c["unread"], online=c["online"], peer=c["peer"],
                             selected=False, multi=False, checked=False))
        model: ConversationModel = self.conv_view.model()
        model.set_rows(rows)
        model.update_states(self.selected, self.multi_mode, self.checked)

    def _on_conv_clicked(self, idx):
        r = idx.data(Qt.UserRole)
        if r:
            self.select(r["peer_id"])

    def _open_from_records(self, peer_id: str):
        """V4.10：全局记录双击 / 右键 → 定位原始单设备会话。"""
        if peer_id:
            self.select(peer_id)

    def select(self, pid):
        if self.multi_mode:
            if pid in self.checked:
                self.checked.discard(pid)
            else:
                self.checked.add(pid)
            self.conv_view.model().update_states(self.selected, self.multi_mode, self.checked)
            self.update_title()
            return
        self.selected = pid
        self.be.messages.mark_read(pid)
        self.conv_view.model().update_states(self.selected, self.multi_mode, self.checked)
        # mark_read 是 UI 主动调用、不产生后端事件，须立即刷新列表快照，否则未读徽标残留
        self.refresh_list()
        self.refresh_chat()
        self.update_title()
        self.unread_changed.emit(self.be.messages.unread_total())

    def toggle_multi(self):
        self.multi_mode = not self.multi_mode
        self.checked.clear()
        self.multi_btn.setText("退出多选" if self.multi_mode else "多选")
        self.composer.send_btn.setText("群发" if self.multi_mode else "发送")
        self.conv_view.model().update_states(self.selected, self.multi_mode, self.checked)
        self.update_title()

    def targets(self):
        if self.multi_mode:
            return list(self.checked)
        if self.selected and not self.selected.startswith(("group:", "multi:")):
            return [self.selected]
        return []

    def update_title(self):
        if self.multi_mode:
            self.title_name.setText(f"多选发送 · {len(self.checked)} 位成员")
            self.title_sub.setText("勾选左侧成员后发送消息或文件")
            self.title_avatar.set_peer({}, self._theme, False)
            return
        if not self.selected:
            self.title_name.setText("选择一位同事开始聊天")
            self.title_sub.setText("")
            self.title_avatar.set_peer({}, self._theme, False)
            return
        peer = self.be.discovery.get_peer(self.selected)
        if peer:
            name = self.be.peer_display(peer)
            # V4.8.3：显示对方设备平台与版本（旧版无 platform 字段 → 未知平台）
            plat = core.PLATFORM_LABELS.get(peer.get("platform", ""), "未知平台")
            ver = peer.get("version") or "未知版本"
            sub = f"在线 · {plat} · {ver} · {peer['ip']}"
            self.title_avatar.set_peer(peer, self._theme, True)
        else:
            conv = self.be.messages.store["conversations"].get(self.selected) or {}
            name = conv.get("peer_name") or self.selected
            if self.selected.startswith("web:"):
                # V4.8.3：手机网页会话
                sess = next((s for s in self.be.mobile.snapshot()
                             if s["id"] == self.selected[4:]), None)
                if sess:
                    sub = f"网页设备 · {'在线' if sess['online'] else '离线'} · {sess['ip']}"
                    if name == self.selected:
                        name = sess["name"]  # V4.9.2 新会话无历史时显示设备名而非内部key
                else:
                    sub = "网页设备 · 已断开"
            else:
                # V4.9.5：会话键已是长期 device_id，先查网页设备目录
                webdev = next((d for d in self.be.device_directory()
                               if d["id"] == self.selected and d.get("kind") == "web"), None)
                if webdev is not None:
                    sub = f"网页设备 · {'在线' if webdev['online'] else '离线'}"
                    if name == self.selected:
                        name = webdev["name"]
                else:
                    plat = core.PLATFORM_LABELS.get(conv.get("peer_platform", ""), "")
                    ver = conv.get("peer_version") or ""
                    extra = " · ".join(x for x in (plat, ver) if x)
                    sub = "离线" + (f" · {extra}" if extra else "")
            self.title_avatar.set_peer(conv, self._theme, False)
        self.title_name.setText(name)
        self.title_sub.setText(sub)

    def _conv_menu(self, pos):
        idx = self.conv_view.indexAt(pos)
        if not idx.isValid():
            return
        r = idx.data(Qt.UserRole)
        pid = r["peer_id"]
        mm = QMenu(self)
        a_open = mm.addAction("打开会话")
        a_note = mm.addAction("编辑设备备注")
        a_clear = mm.addAction("清空会话记录")
        a_clear.triggered.connect(lambda: self._clear_conv(pid))
        a_note.triggered.connect(lambda: (self.select(pid), self.edit_note()))
        a_open.triggered.connect(lambda: self.select(pid))
        mm.exec(self.conv_view.viewport().mapToGlobal(pos))

    # ------------------------------------------------------------------
    # 消息流
    # ------------------------------------------------------------------
    def refresh_chat(self, force=False):
        if not self.selected:
            # V4.10：默认显示全局记录查看器（设备/方向/日期/关键词筛选）
            self.chat_stack.setCurrentIndex(2)
            self.record_view.set_theme(self._theme)
            self.record_view.refresh_devices()
            self.record_view.refresh_rows()
            self.refresh_requests()
            return
        self.chat_stack.setCurrentIndex(1)
        conv = self.be.messages.store["conversations"].get(self.selected)
        msgs = conv["messages"][-300:] if conv else []
        peer = self.be.discovery.get_peer(self.selected) or {}
        me = {"avatar_id": self.be.cfg.get("avatar_id", ""),
              "eye_color_id": self.be.cfg.get("eye_color_id", ""), "name": self.be.host_name}
        self.chat_model.set_context(me, peer)
        # V4.9.6：满 300 条后 len(msgs)==len(model) 恒等，旧条件永不触发滚动；
        # 改为比较最后一条消息 id + 会话切换
        last_id = msgs[-1].get("message_id") if msgs else None
        if self.selected != getattr(self, "_last_conv", None) or last_id != getattr(
                self, "_last_msg_id", None) or force:
            self._last_conv = self.selected
            self._last_msg_id = last_id
            QTimer.singleShot(30, self._scroll_bottom)
        self.chat_model.set_messages(msgs)
        self.refresh_requests()

    def _scroll_bottom(self):
        try:
            self.chat_view._stick_bottom = True
            bar = self.chat_view.verticalScrollBar()
            bar.setValue(bar.maximum())
        except RuntimeError:
            pass

    def _bubble_menu(self, m, global_pos):
        mm = QMenu(self)
        if m.get("kind") == "file":
            single = len(m.get("files", [])) <= 1
            if single:
                mm.addAction("删除记录", lambda: self.delete_file_msg(m))
                mm.addAction("打开文件夹", lambda: self.open_file_dir(m))
                mm.addAction("打开文件", lambda: self.open_file_msg(m))
            else:
                mm.addAction("打开文件夹", lambda: self.open_file_dir(m))
                mm.addAction("删除记录", lambda: self.delete_file_msg(m))
        else:
            mm.addAction("复制", lambda: (QGuiApplication.clipboard().setText(m.get("text", "")),
                                         self.win.toast("已复制")))
            if m.get("direction") == "out" and not m.get("recalled") and \
                    time.time() - float(m.get("ts", 0)) <= MSG_RECALL_WINDOW:
                mm.addAction("撤回", lambda: self.recall(m["message_id"]))
            if m.get("direction") == "out" and m.get("status") == "failed" and m.get("batch_id"):
                mm.addAction("重试", lambda: self.retry_batch(m["batch_id"]))
        mm.exec(global_pos)

    def delete_file_msg(self, m):
        from qt_dialogs import confirm
        if not confirm(self, "删除记录", "仅从对话中删除这条文件消息，不会删除文件本身，也不会影响对方。确定删除？",
                       ok_text="删除", danger=True, theme=self._theme):
            return
        if self.be.messages.delete_message(m.get("message_id", "")):
            self.win.toast("记录已删除（文件保留）")
        else:
            self.win.toast("删除失败：消息不存在")
        self.refresh_chat(force=True)

    def open_file_dir(self, m):
        for f in m.get("files", []):
            path = f.get("path", "")
            if path:
                self.win.open_path(str(Path(path).parent))
                return
        self.win.open_path(self.be.cfg["share_dir"])

    def open_file_msg(self, m):
        """V4.9.3 左击：单文件打开文件，多文件打开文件夹。"""
        if len(m.get("files", [])) > 1:
            return self.open_file_dir(m)
        for f in m.get("files", []):
            path = f.get("path", "")
            if path and Path(path).exists():
                self.win.open_path(path)
                return
        self.win.toast("文件已不存在")
        self.win.open_path(self.be.cfg["share_dir"])

    def retry_batch(self, batch_id):
        try:
            self.be.messages.retry_batch(batch_id)
            self.win.toast("已重新发送")
            self.refresh_chat(force=True)
        except Exception as e:
            self.win.toast(f"重试失败：{e}")

    def recall(self, mid):
        found = self.be.messages.find_message(mid)
        if not found:
            return
        m = found[1] if isinstance(found, tuple) else found
        if m.get("direction") != "out":
            return
        # V4.8.2：按后端返回值提示，失败不再误报「已撤回」
        ok, code, msg = self.be.messages.recall(mid, self.be.cfg["device_id"])
        if not ok:
            hint = {"HASH_RECALL_WINDOW": "超过 2 分钟，无法撤回",
                    "UNTRUSTED": "只能撤回本人发送的消息"}.get(code, msg or "撤回失败")
            self.win.toast(hint)
            return
        self.win.toast(msg or "已撤回")
        self.refresh_chat()

    # ------------------------------------------------------------------
    # 审批横幅
    # ------------------------------------------------------------------
    def refresh_requests(self):
        # V4.8.3：手机网页申请（web: 前缀）不依赖会话选中，始终展示
        reqs = [r for r in load_requests()
                if r.get("state") == "等待确认"
                and (r.get("from_id") == self.selected
                     or str(r.get("from_id", "")).startswith("web:"))]
        if not reqs:
            self.request_bar.hide()
            self._pending_req = None
            return
        r = reqs[0]
        self._pending_req = r
        names = "、".join(f["name"] for f in r.get("files", []))
        self.req_label.setText(f"{r.get('from_name', '')} 请求发送：{names}"
                               + (f"（共 {len(reqs)} 个申请）" if len(reqs) > 1 else ""))
        self.request_bar.show()

    def _allow_request(self):
        req = self._pending_req
        if not req:
            return
        grant = create_grant(req["task_id"], req["from_id"], self.be.cfg["device_id"],
                             req.get("files", []), message=str(req.get("message", "")))
        # V4.8.3：手机网页申请——无回调服务器，标记状态供手机端轮询；授权本地保留
        if str(req.get("from_id", "")).startswith("web:"):
            reqs = load_requests()
            for r in reqs:
                if r.get("task_id") == req["task_id"]:
                    r["state"] = "已允许"
            save_requests(reqs)
            self.win.toast("已允许手机上传，等待对方开始传输")
            self.refresh_requests()
            return
        peer = self.be.discovery.get_peer(req["from_id"])
        if not peer:
            self.win.toast("发送方当前离线，授权已本地保留")
            return
        try:
            http_post_json(peer["ip"], peer["port"], "/api/request/callback", {
                "task_id": req["task_id"], "to_id": self.be.cfg["device_id"],
                "decision": "allow", "grant_id": grant["grant_id"]})
        except Exception as e:
            self.win.toast(f"回调失败：{e}")
            return
        save_requests([r for r in load_requests() if r["task_id"] != req["task_id"]])
        self.refresh_requests()

    def _deny_request(self):
        req = self._pending_req
        if not req:
            return
        # V4.8.3：手机网页申请——标记已拒绝供手机端轮询
        if str(req.get("from_id", "")).startswith("web:"):
            reqs = load_requests()
            for r in reqs:
                if r.get("task_id") == req["task_id"]:
                    r["state"] = "已拒绝"
            save_requests(reqs)
            self.win.toast("已拒绝手机上传")
            self.refresh_requests()
            return
        peer = self.be.discovery.get_peer(req["from_id"])
        if peer:
            try:
                http_post_json(peer["ip"], peer["port"], "/api/request/callback", {
                    "task_id": req["task_id"], "to_id": self.be.cfg["device_id"], "decision": "deny"})
            except Exception:
                pass
        save_requests([r for r in load_requests() if r["task_id"] != req["task_id"]])
        self.refresh_requests()

    # ------------------------------------------------------------------
    # 标题栏操作
    # ------------------------------------------------------------------
    def show_more_menu(self):
        if not self.selected:
            return
        mm = QMenu(self)
        mm.addAction("编辑设备备注", self.edit_note)
        mm.addSeparator()
        mm.addAction("清空当前会话", lambda: self._clear_conv(self.selected))
        mm.exec(self.more_btn.mapToGlobal(QPoint(0, self.more_btn.height() + 4)))

    def edit_note(self):
        if not self.selected:
            return
        peer = self.be.discovery.get_peer(self.selected)
        if not peer:
            self.win.toast("该设备当前离线")
            return
        notes = self.be.cfg.setdefault("notes", {})
        old = notes.get(peer["ip"]) or notes.get(peer["id"]) or ""
        text, ok = QInputDialog.getText(self, "编辑设备备注", f"为 {peer['name']} 设置备注：", text=old)
        if ok:
            notes[peer["ip"]] = text.strip()
            save_config(self.be.cfg)
            self.refresh_list()
            self.update_title()
            self.win.toast("备注已保存")

    def _clear_conv(self, pid):
        self.be.messages.clear_conversation(pid)
        self.refresh_chat(force=True)
        self.refresh_list()

    # ------------------------------------------------------------------
    # 发送
    # ------------------------------------------------------------------
    def show_emoji(self, global_pos: QPoint):
        pop = EmojiPopup(self._theme, self)
        pop.picked.connect(lambda e: (self.composer.edit.insertPlainText(e),
                                      self.composer.edit.setFocus()))
        pop.exec(global_pos)

    def pick_files(self):
        files, _ = QFileDialog.getOpenFileNames(self, "选择文件")
        if files:
            self.composer.add_files(files)

    def pick_folder(self):
        d = QFileDialog.getExistingDirectory(self, "选择文件夹")
        if d:
            self.composer.add_files([d])

    def add_dropped(self, files):
        self.composer.add_files(files)

    def send(self):
        text = self.composer.text()
        pending_files = self.composer.files()
        targets = self.targets()
        if not targets:
            self.win.toast("请先选择一位同事")
            return
        if not text.strip() and not pending_files:
            return
        if len(text.encode("utf-8")) > MSG_MAX_BYTES:
            self.win.toast("消息过长，请缩短后发送")
            return
        if text.strip():
            self.be.messages.compose_out(targets, text)
        if pending_files:
            files = self.composer.take_files()
            conv = f"multi:{','.join(sorted(targets))}" if len(targets) > 1 else targets[0]
            # V4.9.5：统一路由——网页设备不再被静默丢弃（旧实现只查原生
            # discovery，纯网页目标报"均不在线"，混合目标悄悄少发）
            resolved = {}
            dirmap = {d["id"]: d for d in self.be.device_directory()}
            for pid in targets:
                pr = self.be.discovery.resolve_target(pid)
                if pr:
                    resolved[pid] = pr
                elif pid in dirmap and self.be.resolve_route(pid):
                    resolved[pid] = {"name": dirmap[pid]["name"]}
            if not resolved:
                self.win.toast("所选成员均不在线，无法发送文件")
                # 回填托盘，用户不至于丢失已选文件
                self.composer.add_files(files)
            else:
                self.be.build_and_start_async(files, resolved, "", conv)
        self.composer.clear()
        self.refresh_chat()
        self.refresh_list()
