# -*- coding: utf-8 -*-
"""qt_models —— V4.8.0 列表层：QAbstractListModel + QStyledItemDelegate。

规范要求：消息列表 / 成员列表 / 文件任务列表优先使用 Model/View + Delegate，
避免大量 QWidget 堆叠。本模块提供：
- ConversationModel / ConversationDelegate：会话列表（头像 / 名称 / 预览 / 时间 / 未读 / 在线点 / 多选态）
- MemberModel    / MemberDelegate：成员列表（设置页）
- TaskModel      / TaskDelegate：文件任务（正在传输 / 历史 / 失败）
- HeaderModel：胶囊页签的计数由页面层维护

Delegate 全部 QPainter 自绘，按 theme 调色板取色，支持 devicePixelRatio。
署名：小囧同学
"""
from __future__ import annotations

import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import (Qt, QAbstractListModel, QModelIndex, QSize, QRectF, QPointF,
                            Signal, QEvent)
from PySide6.QtGui import (QPainter, QColor, QPen, QBrush, QFont, QFontMetrics, QPixmap,
                           QIcon, QPainterPath)
from PySide6.QtWidgets import (QStyledItemDelegate, QStyleOptionViewItem, QListView,
                               QAbstractItemView, QStyle, QWidget, QSizePolicy)

import qt_icons
import qt_theme
from qt_widgets import avatar_pixmap, fmt_time, elide
from qt_theme import (make_font as ft_font, FONT_BODY, FONT_AUX, FONT_CAPTION,
                  FONT_SECTION, W_SEMI, W_MEDIUM)
from qt_backend import human_size, RECV_RECORDS_PATH, SENT_RECORDS_PATH, load_json


def _dpr(opt: QStyleOptionViewItem) -> float:
    w = opt.widget
    return w.devicePixelRatioF() if w and w.screen() else 1.0


def _theme(opt: QStyleOptionViewItem) -> dict:
    w = opt.widget
    name = getattr(w, "_theme_name", "light") if w else "light"
    return qt_theme.palette(name)


# ---------------------------------------------------------------------------
# 会话列表
# ---------------------------------------------------------------------------
class ConversationModel(QAbstractListModel):
    """row dict: peer_id, name, preview, ts, unread, online, peer(dict), selected, multi, checked"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.DisplayRole):
        if not index.isValid():
            return None
        r = self._rows[index.row()]
        if role == Qt.UserRole:
            return r
        return None

    def rows(self):
        return list(self._rows)

    def set_rows(self, rows: list):
        """增量：按 peer_id 对齐，尽量用 dataChanged 而非 reset，避免滚动跳回。"""
        old = {r["peer_id"]: i for i, r in enumerate(self._rows)}
        new_ids = [r["peer_id"] for r in rows]
        if list(old.keys()) == new_ids:
            self._rows = rows
            if rows:
                self.dataChanged.emit(self.index(0, 0), self.index(len(rows) - 1, 0))
            return
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def update_states(self, selected: str, multi: bool, checked: set):
        changed = False
        for i, r in enumerate(self._rows):
            sel = (r["peer_id"] == selected) and not multi
            chk = r["peer_id"] in checked
            if r.get("selected") != sel or r.get("multi") != multi or r.get("checked") != chk:
                r["selected"], r["multi"], r["checked"] = sel, multi, chk
                changed = True
        if changed and self._rows:
            self.dataChanged.emit(self.index(0, 0), self.index(len(self._rows) - 1, 0))


class ConversationDelegate(QStyledItemDelegate):
    ROW_H = 64
    PAD = 12
    AVATAR = 40

    def sizeHint(self, opt, idx):
        return QSize(260, self.ROW_H)

    def paint(self, q: QPainter, opt: QStyleOptionViewItem, idx: QModelIndex):
        r = idx.data(Qt.UserRole)
        if not r:
            return
        p = _theme(opt)
        dpr = _dpr(opt)
        q.save()
        q.setRenderHint(QPainter.Antialiasing, True)
        rect = opt.rect.adjusted(6, 3, -6, -3)
        # 背景
        on = r.get("checked") if r.get("multi") else r.get("selected")
        if on:
            q.setBrush(QBrush(QColor(p["PRIMARY_SOFT"])))
        elif opt.state & QStyle.State_MouseOver:
            q.setBrush(QBrush(QColor(p["SIDEBAR_ACTIVE"])))
        else:
            q.setBrush(Qt.NoBrush)
        q.setPen(Qt.NoPen)
        q.drawRoundedRect(QRectF(rect), 10, 10)

        x = rect.left() + self.PAD
        cy = rect.center().y()
        # 多选圆圈
        if r.get("multi"):
            rr = 9
            cx = x + rr
            q.setBrush(QBrush(QColor(p["PRIMARY"] if r.get("checked") else p["CARD"])))
            q.setPen(Qt.NoPen if r.get("checked") else QPen(QColor(p["BORDER_STRONG"]), 1.5))
            q.drawEllipse(QPointF(cx, cy), rr, rr)
            if r.get("checked"):
                pm = qt_icons.icon_pixmap("check", "#FFFFFF", 12, dpr)
                q.drawPixmap(int(cx - 6), int(cy - 6), pm)
            x += rr * 2 + 10
        # 头像
        av = avatar_pixmap(r.get("peer") or {}, self.AVATAR, p["NAME"], dpr)
        q.drawPixmap(x, int(cy - self.AVATAR / 2), av)
        # 在线点
        q.setBrush(QBrush(QColor(p["CARD"])))
        q.setPen(Qt.NoPen)
        q.drawEllipse(QPointF(x + self.AVATAR - 2, cy + self.AVATAR / 2 - 2), 6, 6)
        q.setBrush(QBrush(QColor(p["SUCCESS"] if r.get("online") else p["TEXT_3"])))
        q.drawEllipse(QPointF(x + self.AVATAR - 2, cy + self.AVATAR / 2 - 2), 4.5, 4.5)
        x += self.AVATAR + 12
        # 右列：时间 / 未读
        right_w = 44
        right_x = rect.right() - right_w
        f_t = ft_font(FONT_CAPTION)
        q.setFont(f_t)
        q.setPen(QPen(QColor(p["TEXT_3"])))
        ts = fmt_time(float(r.get("ts") or 0))
        q.drawText(QRectF(right_x, rect.top() + 14, right_w - 4, 16), Qt.AlignRight | Qt.AlignVCenter, ts)
        unread = int(r.get("unread") or 0)
        if unread > 0:
            txt = str(unread) if unread < 100 else "99+"
            f_b = ft_font(FONT_CAPTION)
            f_b.setWeight(QFont.DemiBold)
            q.setFont(f_b)
            fm = QFontMetrics(f_b)
            w = max(18, fm.horizontalAdvance(txt) + 10)
            bx = rect.right() - w
            q.setBrush(QBrush(QColor(p["BADGE"])))
            q.setPen(Qt.NoPen)
            q.drawRoundedRect(QRectF(bx, cy - 2, w, 18), 9, 9)
            q.setPen(QPen(QColor("#FFFFFF")))
            q.drawText(QRectF(bx, cy - 2, w, 18), Qt.AlignCenter, txt)
        # 名称 / 预览（按剩余宽度省略）
        text_w = int(right_x - x - 8)
        f_n = ft_font(FONT_BODY, W_SEMI)
        f_n.setWeight(QFont.DemiBold)
        q.setFont(f_n)
        q.setPen(QPen(QColor(p["TEXT"])))
        q.drawText(QRectF(x, cy - 21, text_w, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   elide(r.get("name", ""), text_w, f_n))
        f_p = ft_font(FONT_AUX)
        q.setFont(f_p)
        q.setPen(QPen(QColor(p["TEXT_3"])))
        preview = r.get("preview", "")
        if r.get("multi"):
            preview = "勾选以加入群发"
        q.drawText(QRectF(x, cy + 1, text_w, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   elide(preview, text_w, f_p))
        q.restore()


def conversation_view(parent=None) -> QListView:
    v = QListView(parent)
    v.setModel(ConversationModel(parent))
    v.setItemDelegate(ConversationDelegate(parent))
    v.setUniformItemSizes(True)
    v.setMouseTracking(True)
    v.setSelectionMode(QAbstractItemView.NoSelection)
    v.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    v.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    v.setFrameShape(QListView.NoFrame)
    v.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
    v._theme_name = "light"
    return v


# ---------------------------------------------------------------------------
# 成员列表（设置页）
# ---------------------------------------------------------------------------
class MemberModel(QAbstractListModel):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.UserRole):
        if not index.isValid():
            return None
        return self._rows[index.row()] if role == Qt.UserRole else None

    def set_rows(self, rows):
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()


class MemberDelegate(QStyledItemDelegate):
    ROW_H = 60

    def sizeHint(self, opt, idx):
        return QSize(200, self.ROW_H)

    def paint(self, q, opt, idx):
        r = idx.data(Qt.UserRole)
        if not r:
            return
        p = _theme(opt)
        dpr = _dpr(opt)
        q.save()
        q.setRenderHint(QPainter.Antialiasing, True)
        rect = opt.rect.adjusted(0, 3, 0, -3)
        q.setBrush(QBrush(QColor(p["CARD"])))
        q.setPen(QPen(QColor(p["BORDER"]), 1))
        q.drawRoundedRect(QRectF(rect), 10, 10)
        cy = rect.center().y()
        av = avatar_pixmap(r.get("peer") or {}, 32, p["NAME"], dpr)
        q.drawPixmap(rect.left() + 14, int(cy - 16), av)
        x = rect.left() + 14 + 32 + 12
        f_n = ft_font(FONT_BODY, W_SEMI)
        f_n.setWeight(QFont.DemiBold)
        q.setFont(f_n)
        q.setPen(QPen(QColor(p["TEXT"])))
        q.drawText(QRectF(x, cy - 18, 200, 18), Qt.AlignLeft | Qt.AlignVCenter, r.get("name", ""))
        f_s = ft_font(FONT_AUX)
        q.setFont(f_s)
        # V4.15：副行改 TEXT_2（TEXT_3 只留给角标/说明），深色下不再糊成一片
        q.setPen(QPen(QColor(p["TEXT_2"])))
        sub = f"{r.get('ip', '')}:{r.get('port', '')}" + ("  ·  手动" if r.get("manual") else "")
        q.drawText(QRectF(x, cy + 1, 260, 16), Qt.AlignLeft | Qt.AlignVCenter, sub)
        # 右侧状态 + 操作区由页面的按钮覆盖（通过 index 定位），此处只画状态点
        q.restore()


# ---------------------------------------------------------------------------
# 文件任务列表
# ---------------------------------------------------------------------------
class TaskModel(QAbstractListModel):
    """row dict 统一形态：
    kind: 'active'|'received'|'sent'|'failed'
    title, subtitle, status, progress(0-100), path, size_text, time_text, unread, rid, task_id, direction
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rows: list = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self._rows)

    def data(self, index, role=Qt.UserRole):
        if not index.isValid():
            return None
        return self._rows[index.row()] if role == Qt.UserRole else None

    def set_rows(self, rows):
        # 按 key 对齐增量更新
        def key(r):
            return r.get("task_id") or r.get("path") or r.get("title")
        old_keys = [key(r) for r in self._rows]
        new_keys = [key(r) for r in rows]
        if old_keys == new_keys:
            self._rows = rows
            if rows:
                self.dataChanged.emit(self.index(0, 0), self.index(len(rows) - 1, 0))
            return
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()


class TaskDelegate(QStyledItemDelegate):
    """行内操作按钮（打开 / 目录 / 暂停 / 取消 / 重试）由 Delegate 自绘并处理点击，
    点击通过 Signal 回传 row 与 action。"""
    ROW_H = 84
    ROW_H_ACTIVE = 116  # V4.9.4：传输中行加高，进度条独占一行，不再压副标题
    action = Signal(object, str)
    toggle = Signal(object)  # V4.9.3 勾选切换

    # 按钮区域定义：每个按钮宽 76，高 28，右侧内边距 16，间距 6
    BTN_W, BTN_H, BTN_GAP = 76, 28, 6
    CHECK_X = 14  # 勾选框圆心 x（相对行左）
    checkable = True  # 由页面按 tab 切换

    def sizeHint(self, opt, idx):
        r = idx.data(Qt.UserRole) if idx.isValid() else None
        if r and r.get("kind") == "active":
            return QSize(600, self.ROW_H_ACTIVE)
        return QSize(600, self.ROW_H)

    def _buttons_for(self, r) -> list:
        kind = r.get("kind")
        if kind == "active":
            btns = []
            if r.get("direction") == "send":
                paused = r.get("status") == "已暂停"
                btns.append(("pause", "继续" if paused else "暂停"))
                btns.append(("cancel", "取消"))
            return btns
        if kind in ("received", "sent"):
            # V4.9.2：三选项——打开文件 / 打开文件夹 / 删除记录（移除复制路径/标为已读）
            btns = []
            if r.get("path") and not r.get("missing"):
                btns.append(("open", "打开文件"))
                btns.append(("dir", "打开文件夹"))
            btns.append(("delrec", "删除记录"))
            return btns
        if kind == "failed":
            return [("retry", "重试")] if r.get("direction") == "send" and r.get("status") == "失败" else []
        return []

    def _hit_button(self, r, pos, rect):
        btns = self._buttons_for(r)
        if not btns:
            return None
        x = rect.right() - 16
        for key, _ in reversed(btns):
            x -= self.BTN_W
            # V4.9.5：热区与绘制几何统一（旧实现绘制 +10px 而热区不偏移，
            # 点按钮下半部无反应、点上方空白却误触删除/重试）
            if QRectF(x, rect.center().y() - self.BTN_H / 2 + 10,
                      self.BTN_W, self.BTN_H).contains(pos):
                return key
            x -= self.BTN_GAP
        return None

    def _hit_check(self, r, pos, rect):
        if not (self.checkable and r.get("kind") in ("received", "sent", "failed")):
            return False
        return QRectF(rect.left() + 2, rect.center().y() - 11, 24, 22).contains(pos)

    def editorEvent(self, event, model, opt, idx):
        r = idx.data(Qt.UserRole)
        if not r:
            return False
        if event.type() == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            if self._hit_check(r, event.position(), opt.rect):
                self.toggle.emit(r)
                return True
            key = self._hit_button(r, event.position(), opt.rect)
            if key:
                self.action.emit(r, key)
                return True
            # 整行左键：打开（仅历史类）
            if r.get("kind") in ("received", "sent") and r.get("path") and not r.get("missing"):
                self.action.emit(r, "open")
                return True
        elif event.type() == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
            if r.get("kind") in ("received", "sent") and r.get("path") and not r.get("missing"):
                self.action.emit(r, "open")
                return True
        elif event.type() == QEvent.MouseButtonPress and event.button() == Qt.RightButton:
            key = self._hit_button(r, event.position(), opt.rect)
            if key is None:
                self.action.emit(r, "menu")
                return True
        return False

    def paint(self, q, opt, idx):
        r = idx.data(Qt.UserRole)
        if not r:
            return
        p = _theme(opt)
        dpr = _dpr(opt)
        q.save()
        q.setRenderHint(QPainter.Antialiasing, True)
        rect = opt.rect.adjusted(0, 4, 0, -4)
        q.setBrush(QBrush(QColor(p["CARD"])))
        q.setPen(QPen(QColor(p["BORDER"]), 1))
        q.drawRoundedRect(QRectF(rect), 10, 10)
        # V4.9.3 勾选框（仅历史类：received/sent/failed）
        sel_on = bool(r.get("_sel"))
        if self.checkable and r.get("kind") in ("received", "sent", "failed"):
            cx, cy = rect.left() + 14, rect.center().y()
            if sel_on:
                q.setBrush(QBrush(QColor(p["PRIMARY"])))
                q.setPen(Qt.NoPen)
                q.drawEllipse(QPointF(cx, cy), 7, 7)
                q.setPen(QPen(QColor(p["TEXT_ON_PRIMARY"]), 2))
                q.drawLine(QPointF(cx - 3.5, cy), QPointF(cx - 1, cy + 2.5))
                q.drawLine(QPointF(cx - 1, cy + 2.5), QPointF(cx + 3.5, cy - 2.5))
            else:
                q.setBrush(Qt.NoBrush)
                q.setPen(QPen(QColor(p["BORDER_STRONG"]), 1.5))
                q.drawEllipse(QPointF(cx, cy), 7, 7)
            rect = rect.adjusted(22, 0, 0, 0)  # 内容右移让出勾选框
        # 图标
        ic_name = qt_icons.file_icon_name(r.get("title", "")) if r.get("kind") != "active" else (
            "upload" if r.get("direction") == "send" else "download")
        ic = qt_icons.icon_pixmap(ic_name, p["PRIMARY"] if r.get("kind") == "active" else p["TEXT_2"], 20, dpr)
        ix, iy = rect.left() + 16, rect.top() + 16
        q.drawPixmap(ix, iy, ic)
        # 标题
        tx = ix + 20 + 10
        f_t = ft_font(FONT_BODY, W_SEMI)
        q.setFont(f_t)
        q.setPen(QPen(QColor(p["TEXT"] if not r.get("missing") else p["TEXT_3"])))
        title = r.get("title", "") + ("（文件已缺失）" if r.get("missing") else "")
        # V4.15：标题/副标题宽度随窗口自适应（此前固定 420/520，宽窗口右侧大片空白）
        btns = self._buttons_for(r)
        reserve = 16 + (len(btns) * self.BTN_W + max(0, len(btns) - 1) * self.BTN_GAP) if btns else 150
        text_w = max(160, int(rect.right() - tx - reserve))
        q.drawText(QRectF(tx, rect.top() + 14, text_w, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   elide(title, text_w, f_t))
        # 未读点
        if r.get("unread"):
            q.setBrush(QBrush(QColor(p["BADGE"])))
            q.setPen(Qt.NoPen)
            q.drawEllipse(QPointF(tx - 6, rect.top() + 24), 3, 3)
        # 副标题（结构化：优先用字段拼装，缺字段回退 subtitle 原文）
        f_s = ft_font(FONT_AUX)
        q.setFont(f_s)
        q.setPen(QPen(QColor(p["TEXT_3"])))
        sub = r.get("subtitle", "")
        lead = ("来自 " + r["peer_name"]) if r.get("peer_name") and r.get("kind") == "received" \
            else (("发给 " + r["peer_name"]) if r.get("peer_name") and r.get("kind") == "sent" else r.get("peer_name", ""))
        parts = [x for x in (lead, r.get("size_text"), r.get("time_text")) if x]
        if parts:
            sub = "  ·  ".join(parts) + ("  ·  " + r.get("note_text", "") if r.get("note_text") else "")
        full_w = max(160, int(rect.right() - tx - 18))
        q.drawText(QRectF(tx, rect.top() + 36, full_w, 18), Qt.AlignLeft | Qt.AlignVCenter,
                   elide(sub, full_w, f_s))
        # 失败原因独立成行（V4.15：终态与原因一眼可读）
        reason = str(r.get("fail_reason") or "")
        if reason and r.get("kind") == "failed":
            f_r = ft_font(FONT_CAPTION)
            q.setFont(f_r)
            q.setPen(QPen(QColor(p["DANGER"])))
            q.drawText(QRectF(tx, rect.top() + 55, full_w, 16),
                       Qt.AlignLeft | Qt.AlignVCenter,
                       elide("失败原因：" + reason, full_w, f_r))
        # 进度条（active）——V4.9.4：独占第三行，右侧显示百分比与速度
        if r.get("kind") == "active":
            is_active_row = True
            pct = max(0, min(100, int(r.get("progress") or 0)))
            bar_w = min(360, max(160, int(rect.width() * 0.45)))
            bar_rect = QRectF(tx, rect.top() + 62, bar_w, 6)
            q.setBrush(QBrush(QColor(p["HOVER"])))
            q.setPen(Qt.NoPen)
            q.drawRoundedRect(bar_rect, 3, 3)
            if pct > 0:
                q.setBrush(QBrush(QColor(p["PRIMARY"])))
                q.drawRoundedRect(QRectF(bar_rect.x(), bar_rect.y(), bar_rect.width() * pct / 100, 6), 3, 3)
            f_p = ft_font(FONT_AUX)
            q.setFont(f_p)
            q.setPen(QPen(QColor(p["TEXT_2"])))
            speed = r.get("speed")
            eta = r.get("eta")
            lbl = f"{pct}%"
            if speed:
                lbl += f" · {human_size(speed)}/s"
            if eta and isinstance(eta, (int, float)) and eta > 0:
                lbl += f" · 剩余 {int(eta // 60)}:{int(eta % 60):02d}"
            q.drawText(QRectF(bar_rect.right() + 10, rect.top() + 54, 220, 22),
                       Qt.AlignLeft | Qt.AlignVCenter, lbl)
        # 状态 pill
        st = r.get("status", "")
        if st:
            pill = qt_theme.status_pill(st, p)
            color = {"pill_ok": p["SUCCESS"], "pill_err": p["DANGER"], "pill_warn": p["WARNING"],
                     "pill_info": p["PRIMARY"]}.get(pill, p["TEXT_2"])
            bg = {"pill_ok": p["SUCCESS_SOFT"], "pill_err": p["DANGER_SOFT"],
                  "pill_warn": p["WARNING_SOFT"], "pill_info": p["PRIMARY_SOFT"]}.get(pill, p["HOVER"])
            f_st = ft_font(FONT_CAPTION)
            q.setFont(f_st)
            fm = QFontMetrics(f_st)
            w = fm.horizontalAdvance(st) + 14
            # V4.9.4：有操作按钮时 pill 让到按钮左侧，不再被按钮压住
            btns_left = rect.right() - 16 - (len(btns) * self.BTN_W + (len(btns) - 1) * self.BTN_GAP) \
                if btns else rect.right() - 16
            px = min(rect.right() - 16 - w, btns_left - 10 - w)
            q.setBrush(QBrush(QColor(bg)))
            q.setPen(Qt.NoPen)
            q.drawRoundedRect(QRectF(px, rect.top() + 14, w, 20), 4, 4)
            q.setPen(QPen(QColor(color)))
            q.drawText(QRectF(px, rect.top() + 14, w, 20), Qt.AlignCenter, st)
        # 操作按钮
        if btns:
            x = rect.right() - 16
            f_b = ft_font(FONT_CAPTION)
            q.setFont(f_b)
            for key, label in reversed(btns):
                x -= self.BTN_W
                br = QRectF(x, rect.center().y() - self.BTN_H / 2 + 10, self.BTN_W, self.BTN_H)
                primary = key in ("open", "retry")
                hover = getattr(self, "_hover_key", None) == (idx.row(), key)
                q.setBrush(QBrush(QColor(
                    (p["PRIMARY_HOVER"] if hover else p["PRIMARY"]) if primary else
                    (p["HOVER"] if hover else p["CARD"]))))
                q.setPen(Qt.NoPen if primary else QPen(QColor(p["BORDER_STRONG"]), 1))
                q.drawRoundedRect(br, 6, 6)
                q.setPen(QPen(QColor(p["TEXT_ON_PRIMARY"] if primary else p["TEXT"])))
                q.drawText(br, Qt.AlignCenter, label)
                x -= self.BTN_GAP
        q.restore()


def task_view(parent=None) -> QListView:
    v = QListView(parent)
    v.setModel(TaskModel(parent))
    v.setItemDelegate(TaskDelegate(parent))
    v.setUniformItemSizes(False)  # V4.9.4：传输中行高于历史行
    v.setSelectionMode(QAbstractItemView.NoSelection)
    v.setMouseTracking(True)
    v.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    v.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    v.setFrameShape(QListView.NoFrame)
    v.setSpacing(2)
    v._theme_name = "light"
    return v


def member_view(parent=None) -> QListView:
    v = QListView(parent)
    v.setModel(MemberModel(parent))
    v.setItemDelegate(MemberDelegate(parent))
    v.setUniformItemSizes(True)
    v.setSelectionMode(QAbstractItemView.NoSelection)
    v.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    v.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    v.setFrameShape(QListView.NoFrame)
    v._theme_name = "light"
    return v


# ---------------------------------------------------------------------------
# 行数据构造辅助
# ---------------------------------------------------------------------------
def build_received_rows() -> list:
    rows = []
    for rid, r in load_json(RECV_RECORDS_PATH, {}).items():
        path = r.get("path", "")
        missing = (not path) or (not Path(path).exists())
        sub = f"来自 {r.get('from', '')} · {r.get('time', '')} · {human_size(r.get('size', 0))}"
        note = str(r.get("note", "") or "").strip()
        if note:
            sub += f" · 备注：{note}"   # V4.9.6：随文件携带的文字备注
        rows.append({
            "kind": "received", "rid": rid, "title": r.get("name", ""),
            "peer": r.get("sender_id", ""),   # V4.9.7：peer 过滤按 id
            "subtitle": sub,
            "status": "", "path": path, "missing": missing,
            "unread": bool(r.get("unread")), "time": r.get("time", ""),
            "ts_epoch": int(r.get("ts_epoch") or 0),
            "peer_name": r.get("from", ""), "size_text": human_size(r.get("size", 0)),
            "time_text": r.get("time", ""), "note_text": note,
        })
    rows.sort(key=lambda x: (x.get("ts_epoch") or 0, str(x.get("time") or "")),
              reverse=True)
    return rows[:500]


def build_sent_rows() -> list:
    rows = []
    for i, r in enumerate(load_json(SENT_RECORDS_PATH, [])):
        # V4.9.3：sent 记录为 list 无稳定 id，用索引定位（单次渲染内一致，删除按内容匹配）
        st = r.get("status", "")
        # V4.9.4：失败/取消的发送也在台账里可见（带原因），不再只有"已送达"
        pill = {"发送失败": "失败", "已取消": "已取消"}.get(st, "")
        reason = r.get("fail_reason", "")
        sub = f"发给 {r.get('target_name', '')} · {r.get('time', '')} · {human_size(r.get('size', 0))}"
        note = str(r.get("note", "") or "").strip()
        if note:
            sub += f" · 备注：{note}"   # V4.9.6：随文件携带的文字备注
        if reason and pill:
            sub += f" · {reason}"
        rows.append({
            "kind": "sent", "rid": r.get("id") or f"idx:{i}", "ridx": i,
            "raw": r, "title": r.get("name", ""), "subtitle": sub,
            "peer": r.get("target_id", ""),   # V4.9.7：peer 过滤按 id
            "status": pill, "path": "", "time": r.get("time", ""),
            "ts_epoch": int(r.get("ts_epoch") or 0),
            "peer_name": r.get("target_name", ""), "size_text": human_size(r.get("size", 0)),
            "time_text": r.get("time", ""), "note_text": note,
            "fail_reason": reason,
        })
    rows.sort(key=lambda x: (x.get("ts_epoch") or 0, str(x.get("time") or "")),
              reverse=True)
    return rows[:500]
