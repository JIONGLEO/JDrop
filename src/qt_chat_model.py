# -*- coding: utf-8 -*-
"""qt_chat_model —— V4.8.0 聊天消息流：QAbstractListModel + 自绘 Delegate。

- 每条消息一个 row dict（直接引用 MessageManager store 里的 dict，只读）；
- Delegate 自绘：文字气泡（可变高、自动换行）/ 文件卡片（图标 + 名称 + 大小 + 进度 + 状态）/
  时间分隔 / 撤回提示；
- 气泡按 QTextDocument 预排版计算高度（sizeHint），paint 复用排版结果；
- 左键点文件卡片 → Signal open_file(row)；右键 → Signal menu(row, pos)。
署名：小囧同学
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import (Qt, QAbstractListModel, QModelIndex, QSize, QRectF, QPointF,
                            Signal, QEvent, QRect)
from PySide6.QtGui import (QPainter, QColor, QPen, QBrush, QFont, QFontMetrics, QTextDocument,
                           QTextOption, QAbstractTextDocumentLayout, QPixmap, QPolygonF, QPainterPath)
from PySide6.QtWidgets import (QStyledItemDelegate, QStyleOptionViewItem, QListView,
                               QAbstractItemView, QStyle)

import qt_icons
import qt_theme
from qt_widgets import avatar_pixmap, elide
from qt_backend import human_size

MAX_BUBBLE_W = 460
AVATAR = 32
PAD_X = 20
ROW_GAP = 24  # 行间距：须容纳气泡下方 14px 时间戳/状态行，否则下一行气泡会盖住上一行时间
TIME_GAP = 300  # 秒；超过则插入时间分隔
FONT_FAMILY = "Microsoft YaHei UI"


def _msg_font(m: dict, size: int = 10) -> QFont:
    """sizeHint 与 paint 必须使用同一字体对象（撤回消息为斜体，否则高度不一致）。"""
    f = QFont(FONT_FAMILY, size)
    if m.get("recalled"):
        f.setItalic(True)
    return f


def _bubble_text(m: dict) -> str:
    return "该消息已撤回" if m.get("recalled") else m.get("text", "")


# V4.9.4：任务表/路由表写入的中文状态 → 气泡渲染英文状态（此前两边不一致，状态永远显示不出）
_STATUS_MAP = {
    "待发送": "sending", "等待同意": "sending", "等待接收": "sending", "排队": "sending",
    "发送中": "sending", "传输中": "sending", "校验中": "sending", "重连中": "sending",
    "已暂停": "paused", "已完成": "done", "完成": "done", "已领取": "done",
    "失败": "failed", "已拒绝": "rejected", "拒绝": "rejected", "已取消": "cancelled",
    "取消": "cancelled", "待领取": "pending", "过期": "failed",
    "sending": "sending", "receiving": "sending", "done": "done", "failed": "failed",
    "paused": "paused", "cancelled": "cancelled", "rejected": "rejected", "pending": "pending",
    "sent": "done", "delivered": "done", "read": "done",
}


def _norm_status(s) -> str:
    return _STATUS_MAP.get(str(s or "").strip(), "")


class ChatModel(QAbstractListModel):
    open_file = Signal(object)
    menu = Signal(object, object)
    avatar_clicked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._msgs: list = []
        self._peer: dict = {}
        self._me: dict = {}
        self._peer_name = ""

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._msgs)

    def data(self, index, role=Qt.UserRole):
        if not index.isValid():
            return None
        return self._msgs[index.row()] if role == Qt.UserRole else None

    def context(self) -> tuple:
        return self._me, self._peer

    def set_context(self, me: dict, peer: dict, peer_name: str = ""):
        self._me, self._peer, self._peer_name = me, peer or {}, peer_name

    def set_messages(self, msgs: list):
        """增量：按 message_id 前缀对齐。"""
        old_ids = [m.get("message_id") for m in self._msgs]
        new_ids = [m.get("message_id") for m in msgs]
        if old_ids == new_ids:
            self._msgs = msgs
            if msgs:
                self.dataChanged.emit(self.index(0, 0), self.index(len(msgs) - 1, 0))
            return
        # 追加场景：旧列表是新列表前缀
        if len(new_ids) > len(old_ids) and new_ids[:len(old_ids)] == old_ids and old_ids:
            self.beginInsertRows(QModelIndex(), len(old_ids), len(new_ids) - 1)
            self._msgs = msgs
            self.endInsertRows()
            # 旧消息状态可能变（发送中→已送达），刷新旧区间
            if old_ids:
                self.dataChanged.emit(self.index(0, 0), self.index(len(old_ids) - 1, 0))
            return
        self.beginResetModel()
        self._msgs = msgs
        self.endResetModel()

    def messages(self):
        return list(self._msgs)


class _DocCache:
    """QTextDocument 排版缓存：key=(text, width, font_key, theme)。"""
    def __init__(self):
        self._d: dict = {}

    def get(self, text: str, width: int, font: QFont, theme: str) -> QTextDocument:
        key = (text, width, font.key(), theme)
        doc = self._d.get(key)
        if doc is None:
            doc = QTextDocument()
            doc.setDefaultFont(font)
            opt = QTextOption()
            opt.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
            doc.setDefaultTextOption(opt)
            doc.setDocumentMargin(0)
            doc.setPlainText(text)
            doc.setTextWidth(max(60, width))
            if len(self._d) > 400:
                self._d.clear()
            self._d[key] = doc
        return doc


_DOC = _DocCache()


def _theme(opt) -> dict:
    w = opt.widget
    return qt_theme.palette(getattr(w, "_theme_name", "light") if w else "light")


def _dpr(opt) -> float:
    w = opt.widget
    return w.devicePixelRatioF() if w and w.screen() else 1.0


class ChatDelegate(QStyledItemDelegate):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._model: Optional[ChatModel] = None

    def set_model(self, m: ChatModel):
        self._model = m

    # ---- 几何 ----
    def _layout(self, m: dict, view_w: int, opt):
        """返回 (高度, 气泡宽, 类型, 是否发出)。sizeHint 与 paint 共用，保证几何一致。"""
        p = _theme(opt)
        is_out = m.get("direction") == "out"
        avail = view_w - PAD_X * 2 - AVATAR - 10  # 头像占位
        bubble_w_max = min(MAX_BUBBLE_W, int(avail * 0.70))   # V4.10：70% 上限
        kind = "file" if m.get("kind") == "file" else "text"
        if kind == "file":
            files = m.get("files", [])[:3]
            h = 12 + 22 * len(files) + (16 if len(m.get("files", [])) > 3 else 0) + 14 + 8
            if _norm_status(m.get("status")) in ("sending", "paused"):
                # V4.9.4：进度条独占一行，不与状态文字重叠；>3 文件时还要避开"等 N 个文件"行
                h += 12 + (12 if len(m.get("files", [])) > 3 else 0)
            w = bubble_w_max
        else:
            f = _msg_font(m)
            text = _bubble_text(m)
            # 排版宽度与 _paint_text 完全一致：先按最大宽排版得到换行，
            # 单行时再按实际文字宽收窄气泡，并以此宽度重排版取最终高度。
            doc = _DOC.get(text, bubble_w_max - 28, f, p["NAME"])
            th = int(doc.size().height())
            fm = QFontMetrics(f)
            # 未触发自动换行（排版行数 == 手动换行数）→ 按 "最长一行实际宽度 + 内边距" 收窄气泡
            longest = max((fm.horizontalAdvance(ln) for ln in text.split("\n")), default=0)
            auto_wrapped = doc.lineCount() > text.count("\n") + 1
            # 斜体/字距在 QTextDocument 与 QFontMetrics 间存在亚像素差，收窄时留 10px 余量防边界折行
            need = bubble_w_max if auto_wrapped else longest + 28 + 10
            w = min(bubble_w_max, max(60, need))
            if int(w - 28) != bubble_w_max - 28:
                doc = _DOC.get(text, int(w - 28), f, p["NAME"])
                th = int(doc.size().height())
            h = max(36, th + 22)
        h += ROW_GAP
        return h, w, kind, is_out

    def sizeHint(self, opt, idx):
        m = idx.data(Qt.UserRole)
        if not m:
            return QSize(200, 40)
        view_w = opt.rect.width() if opt.rect.width() > 50 else 800
        h, _, _, _ = self._layout(m, view_w, opt)
        return QSize(view_w, h)

    # ---- 交互 ----
    def editorEvent(self, event, model, opt, idx):
        m = idx.data(Qt.UserRole)
        if not m or self._model is None:
            return False
        if event.type() == QEvent.MouseButtonPress:
            if event.button() == Qt.LeftButton:
                pos = event.position()
                # 头像点击
                me, peer = self._model.context()
                is_out = m.get("direction") == "out"
                ax = opt.rect.right() - PAD_X - AVATAR if is_out else opt.rect.left() + PAD_X
                if QRectF(ax, opt.rect.top() + ROW_GAP / 2, AVATAR, AVATAR).contains(pos):
                    self._model.avatar_clicked.emit("me" if is_out else "peer")
                    return True
                if m.get("kind") == "file":
                    h, w, _, _ = self._layout(m, opt.rect.width(), opt)
                    bx = opt.rect.right() - PAD_X - AVATAR - 10 - w if is_out else opt.rect.left() + PAD_X + AVATAR + 10
                    if QRectF(bx, opt.rect.top() + ROW_GAP / 2, w, h - ROW_GAP).contains(pos):
                        self._model.open_file.emit(m)
                        return True
            elif event.button() == Qt.RightButton:
                self._model.menu.emit(m, event.globalPosition().toPoint())
                return True
        return False

    # ---- 绘制 ----
    def paint(self, q: QPainter, opt, idx):
        m = idx.data(Qt.UserRole)
        if not m:
            return
        p = _theme(opt)
        dpr = _dpr(opt)
        q.save()
        q.setRenderHint(QPainter.Antialiasing, True)
        rect = opt.rect
        h, w, kind, is_out = self._layout(m, rect.width(), opt)
        top = rect.top() + ROW_GAP / 2
        me, peer = (self._model.context() if self._model else ({}, {}))
        # 时间（同一天显示 HH:MM）
        f_t = QFont("Microsoft YaHei UI", 8)
        q.setFont(f_t)
        q.setPen(QPen(QColor(p["TEXT_3"])))
        ts = time.strftime("%H:%M", time.localtime(float(m.get("ts") or 0))) if m.get("ts") else ""
        if is_out:
            bx = rect.right() - PAD_X - AVATAR - 10 - w
            av_x = rect.right() - PAD_X - AVATAR
            av = avatar_pixmap(me, AVATAR, p["NAME"], dpr)
        else:
            bx = rect.left() + PAD_X + AVATAR + 10
            av_x = rect.left() + PAD_X
            av = avatar_pixmap(peer, AVATAR, p["NAME"], dpr)
        bubble = QRectF(bx, top, w, h - ROW_GAP)
        if kind == "file":
            self._paint_file(q, bubble, m, p, dpr, is_out)
        else:
            self._paint_text(q, bubble, m, p, is_out)
        q.drawPixmap(int(av_x), int(top), av)
        # 发送状态 / 已读 / 时间（气泡下方，右对齐；ROW_GAP 已为此预留 24px）
        # V4.9.4：兼容任务表中文状态；文件消息显示 已读/已送达 回执
        f_s = QFont(FONT_FAMILY, 7)
        q.setFont(f_s)
        status = _norm_status(m.get("status", ""))
        if is_out:
            receipt = m.get("receipt", "")
            tail = ts
            if status == "failed":
                tail = f"发送失败 · {ts}" if ts else "发送失败"
                q.setPen(QPen(QColor(p["DANGER"])))
            elif status == "cancelled":
                tail = f"已取消 · {ts}" if ts else "已取消"
                q.setPen(QPen(QColor(p["TEXT_3"])))
            elif status == "sending":
                tail = f"发送中… {ts}" if ts else "发送中…"
                q.setPen(QPen(QColor(p["TEXT_3"])))
            else:
                if receipt == "read":
                    tail = f"已读 {ts}" if ts else "已读"
                elif receipt == "delivered":
                    tail = f"已送达 {ts}" if ts else "已送达"
                elif ts:
                    tail = ts
                q.setPen(QPen(QColor(p["SUCCESS"] if receipt == "read" else p["TEXT_3"])))
            q.drawText(QRectF(bx, bubble.bottom() + 1, w, 14), Qt.AlignRight | Qt.AlignVCenter, tail)
        q.restore()

    def _paint_text(self, q, bubble: QRectF, m, p, is_out):
        text = _bubble_text(m)
        f = _msg_font(m)
        bg = p["BUBBLE_OUT"] if is_out else p["BUBBLE_IN"]
        fg = p["TEXT_3"] if m.get("recalled") else p["BUBBLE_OUT_TEXT" if is_out else "TEXT"]
        q.setBrush(QBrush(QColor(bg)))
        q.setPen(Qt.NoPen if is_out else QPen(QColor(p["BORDER"]), 1))
        # 微信式：带小尾巴的圆角（这里用简化圆角矩形 + 一侧小三角）
        r = 8
        path = QPainterPath()
        path.addRoundedRect(bubble, r, r)
        if is_out:
            tri = QPolygonF([QPointF(bubble.right(), bubble.top() + 12),
                             QPointF(bubble.right() + 5, bubble.top() + 16),
                             QPointF(bubble.right(), bubble.top() + 20)])
        else:
            tri = QPolygonF([QPointF(bubble.left(), bubble.top() + 12),
                             QPointF(bubble.left() - 5, bubble.top() + 16),
                             QPointF(bubble.left(), bubble.top() + 20)])
        path.addPolygon(tri)
        q.drawPath(path)
        f = _msg_font(m)  # 与 _layout 同源，避免 italic 宽度差导致边界处折行
        doc = _DOC.get(text, int(bubble.width() - 28), f, p["NAME"])
        q.setPen(QPen(QColor(fg)))
        q.translate(bubble.left() + 14, bubble.top() + 10)
        doc.documentLayout().draw(q, QAbstractTextDocumentLayout.PaintContext())
        q.translate(-(bubble.left() + 14), -(bubble.top() + 10))

    def _paint_file(self, q, bubble: QRectF, m, p, dpr, is_out):
        bg = p["CARD"]
        q.setBrush(QBrush(QColor(bg)))
        q.setPen(QPen(QColor(p["BORDER"]), 1))
        q.drawRoundedRect(bubble, 10, 10)
        x = bubble.left() + 14
        y = bubble.top() + 10
        files = m.get("files", [])
        f_n = QFont("Microsoft YaHei UI", 9)
        f_n.setWeight(QFont.DemiBold)
        for i, fl in enumerate(files[:3]):
            ic = qt_icons.icon_pixmap(qt_icons.file_icon_name(fl.get("name", "")), p["TEXT_2"], 16, dpr)
            q.drawPixmap(int(x), int(y + i * 22 + 2), ic)
            q.setFont(f_n)
            q.setPen(QPen(QColor(p["TEXT"])))
            name_w = int(bubble.width() - 36 - 80)
            q.drawText(QRectF(x + 22, y + i * 22, name_w, 20), Qt.AlignLeft | Qt.AlignVCenter,
                       elide(fl.get("name", ""), name_w, f_n))
            f_s = QFont("Microsoft YaHei UI", 8)
            q.setFont(f_s)
            q.setPen(QPen(QColor(p["TEXT_3"])))
            q.drawText(QRectF(bubble.right() - 80, y + i * 22, 68, 20), Qt.AlignRight | Qt.AlignVCenter,
                       human_size(fl.get("size", 0)))
        if len(files) > 3:
            f_s = QFont("Microsoft YaHei UI", 8)
            q.setFont(f_s)
            q.setPen(QPen(QColor(p["TEXT_3"])))
            q.drawText(QRectF(x, y + 66, bubble.width() - 28, 16), Qt.AlignLeft | Qt.AlignVCenter,
                       f"等 {len(files)} 个文件")
        # 进度 / 状态 —— V4.9.4：中文状态兼容 + 失败原因 + 暂停/取消态
        status = _norm_status(m.get("status", ""))
        total = m.get("total", 0) or sum(f.get("size", 0) for f in files) or 1
        done = m.get("done", 0)
        if status == "sending":
            bar_y = bubble.bottom() - 30
            q.setBrush(QBrush(QColor(p["HOVER"])))
            q.setPen(Qt.NoPen)
            q.drawRoundedRect(QRectF(x, bar_y, bubble.width() - 28, 5), 2.5, 2.5)
            pct = max(0, min(100, int(done * 100 / total)))
            if pct > 0:
                q.setBrush(QBrush(QColor(p["PRIMARY"])))
                q.drawRoundedRect(QRectF(x, bar_y, (bubble.width() - 28) * pct / 100, 5), 2.5, 2.5)
            label = f"发送中 {pct}% · {human_size(done)} / {human_size(total)}"
            color = p["PRIMARY"]
        elif status == "paused":
            pct = max(0, min(100, int(done * 100 / total)))
            label = f"已暂停 {pct}% · {human_size(done)} / {human_size(total)}"
            color = p["WARNING"]
        elif status == "done":
            label = f"已发送 · {human_size(total)}"
            color = p["SUCCESS"]
        elif status == "failed":
            reason = m.get("fail_reason", "")
            label = f"发送失败 · {reason}" if reason else f"发送失败 · {human_size(total)}"
            color = p["DANGER"]
        elif status == "cancelled":
            label = f"已取消 · {human_size(total)}"
            color = p["TEXT_3"]
        elif status == "rejected":
            label = "对方已拒绝"
            color = p["DANGER"]
        elif status == "pending":
            label = f"待对方领取 · {human_size(total)}"
            color = p["WARNING"]
        else:
            label = human_size(total)
            color = p["TEXT_3"]
        f_s = QFont("Microsoft YaHei UI", 8)
        q.setFont(f_s)
        q.setPen(QPen(QColor(color)))
        q.drawText(QRectF(x, bubble.bottom() - 18, bubble.width() - 28, 16), Qt.AlignLeft | Qt.AlignVCenter,
                   elide(label, int(bubble.width() - 28), f_s))


def chat_view(parent=None) -> QListView:
    v = QListView(parent)
    v.setModel(ChatModel(parent))
    d = ChatDelegate(parent)
    d.set_model(v.model())
    v.setItemDelegate(d)
    v.setSelectionMode(QAbstractItemView.NoSelection)
    v.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    v.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    v.setFrameShape(QListView.NoFrame)
    v.setSpacing(0)
    v.setLayoutMode(QListView.Batched)
    v.setUniformItemSizes(False)
    v.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    v._theme_name = "light"
    # 上下留白，避免首尾气泡贴边被裁
    v.setViewportMargins(0, 12, 0, 12)
    # 内容高度变化时，若原本就在底部则跟随到底（微信式）
    bar = v.verticalScrollBar()

    def _follow_bottom(_min, _max):
        if getattr(v, "_stick_bottom", True):
            bar.setValue(bar.maximum())
    bar.rangeChanged.connect(_follow_bottom)

    def _track(val):
        v._stick_bottom = val >= bar.maximum() - 24
    bar.valueChanged.connect(_track)
    v._stick_bottom = True
    # 宽度变化时 sizeHint 依赖宽度，需整列重排
    orig_resize = v.resizeEvent

    def _resize(e):
        orig_resize(e)
        m = v.model()
        if m and m.rowCount():
            m.dataChanged.emit(m.index(0, 0), m.index(m.rowCount() - 1, 0))
    v.resizeEvent = _resize
    return v
