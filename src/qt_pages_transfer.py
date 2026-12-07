# -*- coding: utf-8 -*-
"""qt_pages_transfer —— V4.9 记录页（原文件页）。

顶栏：标题 + 搜索 + 打开接收目录；分段控件（正在传输 / 已接收 / 已发送 / 失败任务）+ 计数；
主体：QListView + TaskDelegate（行内按钮由 Delegate 处理，经 action Signal 回传）。
署名：小囧同学
"""
from __future__ import annotations

import os
import sys
import json
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QPoint, QRectF
from PySide6.QtGui import (QGuiApplication, QCursor, QTextDocument, QColor,
                           QPainter, QFont)
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QMenu,
                               QStackedWidget, QSizePolicy, QListWidget, QListWidgetItem,
                               QStyledItemDelegate, QComboBox, QLineEdit, QAbstractItemView)

import qt_theme
from qt_theme import palette
from qt_widgets import (button, icon_button, set_tool_icon, Segmented, EmptyState, hline,
                        status_pill, SearchBox, Combo)
from qt_models import (task_view, TaskModel, build_received_rows, build_sent_rows)
from qt_backend import (human_size, load_json, save_json_atomic, RECV_RECORDS_PATH,
                        SENT_RECORDS_PATH)
from lan_core import APP_NAME, APP_VERSION, ACTIVE_STATES


class _MsgDelegate(QStyledItemDelegate):
    """V4.10：全局消息记录紧凑行 Delegate（不再是聊天气泡）。

    每行两段：元信息行（方向 · 设备 · 时间，小字灰）+ 内容行（wordWrap
    自动换行，最多 3 行）；未读蓝点行首；撤回消息显示灰字提示不渲染原文。
    文字颜色随主题显式指定。"""

    TEXT = Qt.UserRole + 1
    META = Qt.UserRole + 2     # "方向 · 设备名 · 时间"
    OUT = Qt.UserRole + 3      # True=我发出
    UNREAD = Qt.UserRole + 4
    KEY = Qt.UserRole + 5      # message_id（doc 缓存键）
    RECALLED = Qt.UserRole + 6   # V4.9.9：已撤回（不渲染原文/禁复制）

    META_H = 20   # 元信息行高
    PAD = 12      # 行内边距
    MAX_LINES = 3

    def __init__(self, parent=None):
        super().__init__(parent)
        self._view_w = 640
        self._doc_cache = {}

    def _doc(self, key, text, font, width, color, font_key=""):
        ck = (key, int(width), self._theme(), color, font_key, text)
        doc = self._doc_cache.get(ck)
        if doc is None:
            doc = QTextDocument()
            doc.setDefaultFont(font)
            doc.setDocumentMargin(0)
            import html as _html
            doc.setHtml(f'<span style="color:{color};">'
                        f'{_html.escape(text).replace(chr(10), "<br>")}</span>')
            doc.setTextWidth(max(60, int(width)))
            if len(self._doc_cache) > 96:
                self._doc_cache.clear()
            self._doc_cache[ck] = doc
        return doc

    def paint(self, painter, option, index):
        painter.save()
        m = index.data(self.TEXT) or ""
        meta = index.data(self.META) or ""
        out = bool(index.data(self.OUT))
        unread = bool(index.data(self.UNREAD))
        recalled = bool(index.data(self.RECALLED))
        key = index.data(self.KEY) or index.row()
        p = palette(self._theme())
        line_h = option.fontMetrics.height()
        content_w = option.rect.width() - self.PAD * 2 - (16 if unread else 0)
        if recalled:
            body_h = line_h
        else:
            doc = self._doc(key, m, option.font, content_w, p["TEXT"])
            lines = int(doc.size().height() / max(1, line_h))
            body_h = line_h * self.MAX_LINES if lines > self.MAX_LINES \
                else max(line_h, int(doc.size().height()))
        rect = option.rect.adjusted(0, 0, -1, -1)
        # 交替底色（紧凑记录查看器视觉）
        if index.row() % 2 == 1:
            painter.fillRect(rect, QColor(p["CARD_ALT"] if "CARD_ALT" in p else p["CARD"]))
        x = rect.left() + (16 if unread else 0) + self.PAD
        painter.setFont(option.font)
        # V4.10-beta2：方向改彩色徽标（收到=绿 / 发出=蓝），替代难辨认的小箭头
        badge_bg = QColor("#16A34A") if not out else QColor(p["PRIMARY"])
        f_meta = QFont(option.font)
        f_meta.setPointSize(max(8, f_meta.pointSize() - 1))
        painter.setFont(f_meta)
        fm_meta = painter.fontMetrics()
        badge_txt = "收到" if not out else "发出"
        bw_pad, badge_w = 8, fm_meta.horizontalAdvance(badge_txt) + 12
        badge_rect = QRectF(x, rect.top() + 4, badge_w, self.META_H - 4)
        painter.setPen(Qt.NoPen)
        painter.setBrush(badge_bg)
        painter.drawRoundedRect(badge_rect, 7, 7)
        painter.setPen(QColor("#FFFFFF"))
        painter.drawText(badge_rect, Qt.AlignCenter, badge_txt)
        painter.setPen(QColor(p["TEXT_2"]))
        mx = x + badge_w + 8
        painter.drawText(QRectF(mx, rect.top() + 4, rect.width() - mx - self.PAD,
                                self.META_H),
                         Qt.AlignLeft | Qt.AlignVCenter, meta)
        painter.setPen(QColor(p["TEXT_2"]) if recalled else QColor(p["TEXT"]))
        if recalled:
            painter.drawText(QRectF(x, rect.top() + 4 + self.META_H, content_w, body_h),
                             Qt.AlignLeft | Qt.AlignVCenter, "该消息已撤回")
        else:
            doc = self._doc(key, m, option.font, content_w, p["TEXT"])
            painter.save()
            painter.translate(x, rect.top() + 4 + self.META_H)
            clip = QRectF(0, 0, content_w, body_h)
            painter.setClipRect(clip)
            doc.drawContents(painter, clip)
            painter.restore()
            if int(doc.size().height() / max(1, line_h)) > self.MAX_LINES:
                # 超出 3 行补省略号
                painter.setPen(QColor(p["TEXT_2"]))
                painter.drawText(
                    QRectF(x, rect.top() + 4 + self.META_H + body_h - line_h, content_w, line_h),
                    Qt.AlignRight | Qt.AlignBottom, "…")
        if unread:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(p["PRIMARY"]))
            painter.drawEllipse(QRectF(rect.left() + 4, rect.top() + 6, 8, 8))
        painter.restore()

    def sizeHint(self, option, index):
        from PySide6.QtCore import QSize
        m = index.data(self.TEXT) or ""
        content_w = option.rect.width() - self.PAD * 2 - 16
        line_h = option.fontMetrics.height()
        recalled = bool(index.data(self.RECALLED))
        if recalled:
            body_h = line_h
        else:
            doc = self._doc(index.data(self.KEY) or index.row(), m,
                            option.font, content_w, "#000000")
            lines = int(doc.size().height() / max(1, line_h))
            body_h = line_h * min(lines, self.MAX_LINES) if lines else line_h
        return QSize(self._view_w, self.META_H + body_h + 12)

    def set_view_width(self, w: int):
        """宽度变化时清 doc 缓存并触发行高重算。"""
        w = max(320, int(w))
        if abs(w - self._view_w) > 8:
            self._view_w = w
            self._doc_cache.clear()
            return True
        return False

    def _theme(self):
        return getattr(self, "_theme_name", "light")


class TransferPage(QWidget):
    # V4.9.6：消息统一进记录页（对话弹窗删除，一切以传输为主）
    TABS = [("active", "正在传输"), ("received", "已接收"), ("sent", "已发送"),
            ("failed", "失败任务"), ("messages", "消息")]

    def __init__(self, win):
        super().__init__()
        self.win = win
        self.be = win.be
        self._theme = "light"
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 20, 28, 16)
        lay.setSpacing(12)
        # 顶栏
        head = QHBoxLayout()
        head.setSpacing(12)
        t = QLabel("记录")
        t.setObjectName("h1")
        head.addWidget(t)
        head.addStretch(1)
        self.search = SearchBox("搜索记录")
        self.search.textChanged.connect(lambda _: self.refresh())
        # V4.10-beta2：改弹性最小宽（fixed 220 在窄窗口挤压方向/日期控件）
        self.search.setMinimumWidth(180)
        self.search.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        head.addWidget(self.search, 1)
        # V4.9.2：设备右键"查看往来传输文件"进入的过滤芯片
        self._peer_name = None
        self._peer_id = None   # V4.9.7：peer 过滤 id 基准
        self.peer_chip = button("", "ghost", fixed_width=200)
        self.peer_chip.hide()
        self.peer_chip.clicked.connect(lambda: self.set_peer_filter(None))
        head.addWidget(self.peer_chip)
        self.open_dir_btn = button("打开接收目录", "soft", icon="folder-open", fixed_width=134)
        self.open_dir_btn.clicked.connect(lambda: self.open_path(self.be.cfg["share_dir"]))
        head.addWidget(self.open_dir_btn)
        lay.addLayout(head)
        # V4.10-beta3：筛选控件重做——主题化下拉（圆角/边框/箭头随明暗主题），
        # 修复 beta2 子控件被单独 hide 导致"筛选"标签点击无效的 bug。
        # 筛选条独立成行（与分段条同行），顶栏不再拥挤截断。
        self.msg_dir_combo = Combo()
        self.msg_dir_combo.addItems(["全部方向", "收到的", "发出的"])
        self.msg_dir_combo.setMinimumWidth(120)
        self.msg_dir_combo.currentIndexChanged.connect(lambda _: self.refresh())
        self.msg_date_edit = QLineEdit()
        self.msg_date_edit.setPlaceholderText("日期 YYYY-MM-DD")
        self.msg_date_edit.setMinimumWidth(150)
        self.msg_date_edit.textChanged.connect(lambda _: self.refresh())
        self.filter_bar = QWidget()
        fl = QHBoxLayout(self.filter_bar)
        fl.setContentsMargins(0, 0, 0, 0)
        fl.setSpacing(10)
        self.filter_lbl = QLabel("筛选")
        self.filter_lbl.setObjectName("muted")
        fl.addWidget(self.filter_lbl)
        fl.addWidget(self.msg_dir_combo)
        fl.addWidget(self.msg_date_edit)
        fl.addStretch(1)
        self.filter_bar.hide()
        # V4.10-beta2：第二行筛选（设备搜索 / 方向 / 日期 / 打开目录过挤时，
        # 消息页签的筛选条独立成行，避免顶栏截断）——首行保留搜索与操作
        # 分段
        self.seg = Segmented(self.TABS, "active")
        self.seg.changed.connect(self.switch)
        seg_row = QHBoxLayout()
        seg_row.setSpacing(12)
        seg_row.addWidget(self.seg, 0, Qt.AlignLeft)
        seg_row.addWidget(self.filter_bar, 1)
        lay.addLayout(seg_row)
        lay.addWidget(hline())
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
        self.seg.set_theme(theme)
        self.search.set_theme(theme)
        self.empty.set_theme(theme)
        p = palette(theme)
        from PySide6.QtGui import QIcon
        import qt_icons
        self.open_dir_btn.setIcon(QIcon(qt_icons.icon_pixmap("folder-open", p["PRIMARY"], 16,
                                                              self.devicePixelRatioF())))
        # V4.10-beta3：下拉/日期框统一走全局主题精致样式（不再局部覆盖）；
        # 仅给日期输入框补一个与下拉协调的圆角
        self.msg_date_edit.setStyleSheet(
            f"QLineEdit {{ background: {p['INPUT']}; color: {p['TEXT']}; "
            f"border: 1px solid {p['BORDER_STRONG']}; border-radius: 9px; "
            f"padding: 6px 12px; min-height: 20px; }}"
            f"QLineEdit:hover {{ border-color: {p['PRIMARY']}; }}"
            f"QLineEdit:focus {{ border: 1.5px solid {p['PRIMARY']}; }}")
        self.view.viewport().update()
        self.refresh()

    def switch(self, key: str):
        self._sel.clear()
        # V4.10：方向/日期筛选仅消息页签显示（筛选条独立成行）
        is_msg = key == "messages"
        self.filter_bar.setVisible(is_msg)
        self.refresh()
        # V4.9.8：切页签立即同步角标（旧实现等下一个事件，最长滞后数秒）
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
                 if t["status"] in ACTIVE_STATES]
        tasks += list(self.be.incoming_views.values())
        rows = []
        for t in tasks:
            files = t.get("files", [])
            total = sum(f.get("size", 0) for f in files) or 1
            done = sum(f.get("done_bytes", 0) for f in files)
            direction = "发送给" if t.get("direction") == "send" else "接收自"
            names = "、".join(f.get("name", "") for f in files[:2]) + (f" 等 {len(files)} 个" if len(files) > 2 else "")
            speeds = [f.get("speed") or 0 for f in files]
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
            if t["status"] in ("失败", "已拒绝", "已取消"):
                files = t.get("files", [])
                rows.append({
                    "kind": "failed", "task_id": t.get("task_id", ""), "direction": t.get("direction", "send"),
                    "peer": t.get("target_id", ""),   # V4.9.7：peer 过滤按 id
                    "title": "、".join(f.get("name", "") for f in files[:2]) + (f" 等 {len(files)} 个" if len(files) > 2 else ""),
                    "subtitle": f"发送给 {t.get('target_name', '')} · {len(files)} 个文件",
                    "status": t["status"], "raw": t,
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

    def refresh(self):
        key = self.seg.current()
        if key == "messages":
            # V4.9.7：切入消息页签即全部已读（对话弹窗删除后的唯一入口，
            # mark_read 顺带向对方回送已读回执），角标同步清零
            # V4.9.8：先抓未读集合渲染蓝点，再清零
            store = self.be.messages.store.get("conversations", {})
            unread_pids = {pid for pid, conv in store.items() if conv.get("unread")}
            for pid in unread_pids:
                try:
                    self.be.messages.mark_read(pid)
                except Exception:
                    pass
            self._render_messages(unread_pids)
            self.stack.setCurrentIndex(2)
            self.sel_bar.hide()
            return
        counts = {"active": len(self._active_rows()), "received": len(build_received_rows()),
                  "sent": len(build_sent_rows()), "failed": len(self._failed_rows())}
        # V4.9.7a：消息页签不再显示历史总数（39 会被误当清不掉的角标）
        for k, b in self.seg._btns.items():
            b.setText(self._tab_label(k, counts.get(k, 0)) if k != "messages" else "消息")
        rows = {"active": self._active_rows, "received": build_received_rows,
                "sent": build_sent_rows, "failed": self._failed_rows}[key]()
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
        hist = key in ("received", "sent", "failed")
        self.delegate.checkable = hist
        if key == "received":
            # V4.9.7a：进入已接收页签即视为已读——未读角标只提示"有新文件"，
            # 看过列表即清除（旧实现只有点开文件才清，角标永远挂着）
            recs = load_json(RECV_RECORDS_PATH, {})
            changed = False
            for r in recs.values():
                if r.get("unread"):
                    r["unread"] = False
                    changed = True
            if changed:
                save_json_atomic(RECV_RECORDS_PATH, recs)
        for r in rows:
            r["_sel"] = self._row_key(r) in self._sel
        self.sel_bar.setVisible(hist and bool(rows))
        self._update_sel_count()
        model: TaskModel = self.view.model()
        model.set_rows(rows)
        self.stack.setCurrentIndex(1 if rows else 0)
        if not rows:
            self.empty._icon = "folder"
            self.empty._title = {"active": "暂无进行中的传输", "received": "暂无接收文件",
                                 "sent": "暂无发送记录", "failed": "没有失败任务"}[key]
            self.empty._sub = {"active": "从传输首页选择文件即可开始", "received": "同事发送文件后会出现在这里",
                               "sent": "你发送的文件会记录在这里", "failed": "一切顺利"}[key]
            self.empty.update()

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
        if self.msg_dir_combo.isVisible():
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
        sig = tuple((r.get("message_id") or "", r.get("unread", False),
                     r.get("recalled", False)) for r in rows) + (kw, self._peer_id)
        if sig == getattr(self, "_msg_sig", None):
            return
        self._msg_sig = sig
        self.msg_list.clear()
        for r in rows:
            it = QListWidgetItem()
            it.setData(_MsgDelegate.TEXT, r["title"])
            it.setData(_MsgDelegate.META, r["subtitle"])
            it.setData(_MsgDelegate.OUT, bool(r.get("out")))
            it.setData(_MsgDelegate.UNREAD, bool(r.get("unread")))
            it.setData(_MsgDelegate.RECALLED, bool(r.get("recalled")))
            it.setData(_MsgDelegate.KEY, r.get("message_id") or id(r))
            self.msg_list.addItem(it)
        # V4.9.9：空态不再塞占位 Item（旧实现 Delegate 收到空正文画出空白气泡）
        self.stack.setCurrentIndex(2 if rows else 3)
        self.empty_msg.setVisible(not rows)
        if "messages" in self.seg._btns:
            self.seg._btns["messages"].setText("消息")

    def _msg_menu(self, pos):
        """V4.10-beta3：消息右键——复制 / 删除这条 / 批量删除（多选）/ 全部清除。"""
        idx = self.msg_list.indexAt(pos)
        if not idx.isValid():
            return
        recalled = bool(idx.data(_MsgDelegate.RECALLED))
        text = idx.data(_MsgDelegate.TEXT) or ""
        mid = idx.data(_MsgDelegate.KEY) or ""
        mm = QMenu(self)
        if not recalled and text:
            mm.addAction("复制消息内容", lambda: (QGuiApplication.clipboard().setText(text),
                                                  self.win.toast("已复制")))
        mm.addAction("删除这条消息", lambda: self._delete_messages([mid]))
        mm.addSeparator()
        sel = self.msg_list.selectedItems()
        if len(sel) > 1:
            mids = [it.data(_MsgDelegate.KEY) for it in sel if it.data(_MsgDelegate.KEY)]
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
            self.be.engine.request_cancel(tid)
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
            if self.seg.current() in ("received", "sent", "failed") and self._current_rows():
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
            mm.addAction("删除记录", lambda: self._on_action(r, "delrec"))
        elif r.get("kind") == "failed":
            if r.get("direction") == "send":
                mm.addAction("重试", lambda: (self.be.tasks.retry_task(r.get("task_id", "")), self.refresh()))
            mm.addAction("删除记录", lambda: self._on_action(r, "delrec"))
        elif r.get("kind") == "active":
            if r.get("direction") == "send":
                paused = r.get("status") == "已暂停"
                mm.addAction("继续" if paused else "暂停", lambda: self._on_action(r, "pause"))
                mm.addAction("取消", lambda: self._on_action(r, "cancel"))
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
            if ok:
                text = "文件已撤回（对方已移入回收站）"
            elif "timed out" in str(msg).lower() or "timeout" in str(msg).lower() or "超时" in str(msg):
                # V4.9.7：离线/未响应给可操作文案
                text = "对方不在线或未响应，未能撤回；可稍后在记录中重试"
            else:
                text = f"撤回失败：{msg}"
            self.win.bridge.post(lambda: self.win.toast(text))
        core.recall_file(raw, self.be.cfg["device_id"], _done)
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
