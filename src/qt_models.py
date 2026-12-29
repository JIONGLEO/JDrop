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
        try:
            ts = fmt_time(float(r.get("ts") or 0))
        except (TypeError, ValueError):
            ts = ""
        q.drawText(QRectF(right_x, rect.top() + 14, right_w - 4, 16), Qt.AlignRight | Qt.AlignVCenter, ts)
        try:
            unread = int(r.get("unread") or 0)
        except (TypeError, ValueError):
            unread = 0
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
    """V5.0.2 记录行全新设计——扁平列表风格（区别于 5.0.1 的浮起卡片）：
    无描边卡片，行底一条发丝分隔线，悬停整行淡底；左侧 34px 类型图标磁贴 + 状态角标圆点，
    标题 + 单行元信息（来自/发给 · 大小 · 时间 · 备注/失败原因），右上状态文字、右下轻量按钮；
    传输中行底部一条细进度条带百分比/速度/剩余。绘制几何与命中测试共用同一套 rect。"""

    ROW_H = 64
    ROW_H_ACTIVE = 88
    action = Signal(object, str)
    toggle = Signal(object)

    PAD = 14
    TILE = 34
    CHK = 22
    GAP = 12
    BTN_W, BTN_H, BTN_GAP = 66, 26, 6

    checkable = True

    # ---------- 状态色 ----------
    def _state_color(self, r, p):
        k = r.get("kind")
        if k == "failed":
            return p["DANGER"]
        if k == "active":
            return p["PRIMARY"]
        if k == "received":
            return p["SUCCESS"]
        return p["PRIMARY"]  # sent

    def _icon_name(self, r):
        if r.get("kind") == "active":
            return "upload" if r.get("direction") == "send" else "download"
        if r.get("kind") == "failed":
            return "warning"
        return qt_icons.file_icon_name(r.get("title", "")) or (
            "download" if r.get("kind") == "received" else "upload")

    # ---------- 按钮集合 ----------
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
            btns = []
            if r.get("path") and not r.get("missing"):
                btns.append(("open", "打开文件"))
                btns.append(("dir", "打开文件夹"))
            btns.append(("delrec", "删除记录"))
            return btns
        if kind == "failed":
            return [("retry", "重试")] if r.get("direction") == "send" and r.get("status") == "失败" else []
        return []

    # ---------- 共用几何 ----------
    def _check_rect(self, rect):
        return QRectF(rect.left() + self.PAD - 2, rect.center().y() - 11, 22, 22)

    def _tile_rect(self, r, rect):
        x = rect.left() + self.PAD + (self.CHK if self.checkable else 0)
        y = rect.center().y() - self.TILE // 2
        return QRectF(x, y, self.TILE, self.TILE)

    def _btn_rects(self, r, rect):
        btns = self._buttons_for(r)
        if not btns:
            return []
        n = len(btns)
        total = n * self.BTN_W + (n - 1) * self.BTN_GAP
        x0 = rect.right() - self.PAD - total
        cy = rect.center().y() - self.BTN_H // 2
        return [(k, lbl, QRectF(x0 + i * (self.BTN_W + self.BTN_GAP), cy, self.BTN_W, self.BTN_H))
                for i, (k, lbl) in enumerate(btns)]

    def _text_x(self, r, rect):
        return self._tile_rect(r, rect).right() + self.GAP

    def _text_w(self, r, rect):
        btns = self._btn_rects(r, rect)
        right = (btns[0][2].left() - 12) if btns else (rect.right() - self.PAD)
        return max(120, int(right - self._text_x(r, rect)))

    # ---------- 命中测试 ----------
    def _hit_button(self, r, pos, rect):
        for key, _label, br in self._btn_rects(r, rect):
            if br.contains(pos):
                return key
        return None

    def _hit_check(self, r, pos, rect):
        if not (self.checkable and r.get("kind") in ("received", "sent", "failed")):
            return False
        return self._check_rect(rect).contains(pos)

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
            if r.get("kind") in ("received", "sent") and r.get("path") and not r.get("missing"):
                self.action.emit(r, "open")
                return True
        elif event.type() == QEvent.MouseButtonDblClick and event.button() == Qt.LeftButton:
            if r.get("kind") in ("received", "sent") and r.get("path") and not r.get("missing"):
                self.action.emit(r, "open")
                return True
        elif event.type() == QEvent.MouseButtonPress and event.button() == Qt.RightButton:
            if self._hit_button(r, event.position(), opt.rect) is None:
                self.action.emit(r, "menu")
                return True
        return False

    def sizeHint(self, opt, idx):
        r = idx.data(Qt.UserRole) if idx.isValid() else None
        return QSize(600, self.ROW_H_ACTIVE if (r and r.get("kind") == "active") else self.ROW_H)

    def paint(self, q, opt, idx):
        r = idx.data(Qt.UserRole)
        if not r:
            return
        p = _theme(opt)
        dpr = _dpr(opt)
        q.save()
        q.setRenderHint(QPainter.Antialiasing, True)
        rect = opt.rect.adjusted(2, 1, -2, -1)
        hover = bool(opt.state & QStyle.State_MouseOver)
        sel_on = bool(r.get("_sel"))
        # 悬停淡底（非卡片、无描边）
        if hover or sel_on:
            q.setBrush(QBrush(QColor(p["PRIMARY_SOFT"] if sel_on else p["HOVER"])))
            q.setPen(Qt.NoPen)
            q.drawRoundedRect(QRectF(rect), 8, 8)
        # 底部发丝分隔线
        q.setPen(QPen(QColor(p["DIVIDER"]), 1))
        q.drawLine(QPointF(rect.left() + self.PAD, rect.bottom()),
                   QPointF(rect.right() - self.PAD, rect.bottom()))

        # 勾选框
        if self.checkable and r.get("kind") in ("received", "sent", "failed"):
            cr = self._check_rect(rect)
            ccx, ccy = cr.center().x(), cr.center().y()
            if sel_on:
                q.setBrush(QBrush(QColor(p["PRIMARY"])))
                q.setPen(Qt.NoPen)
                q.drawEllipse(QPointF(ccx, ccy), 9, 9)
                q.setPen(QPen(QColor(p["TEXT_ON_PRIMARY"]), 2))
                q.drawLine(QPointF(ccx - 4, ccy), QPointF(ccx - 1, ccy + 3))
                q.drawLine(QPointF(ccx - 1, ccy + 3), QPointF(ccx + 4, ccy - 3))
            else:
                q.setBrush(QBrush(QColor(p["CARD"])))
                q.setPen(QPen(QColor(p["BORDER_STRONG"]), 1.6))
                q.drawEllipse(QPointF(ccx, ccy), 9, 9)

        # 图标磁贴 + 状态角标
        tr = self._tile_rect(r, rect)
        sc = self._state_color(r, p)
        q.setBrush(QBrush(QColor(p["PRIMARY_SOFT"] if r.get("kind") in ("active", "sent")
                                 else (p["SUCCESS_SOFT"] if r.get("kind") == "received"
                                       else p["DANGER_SOFT"]))))
        q.setPen(Qt.NoPen)
        q.drawRoundedRect(tr, 9, 9)
        ic = qt_icons.icon_pixmap(self._icon_name(r), sc, 18, dpr)
        q.drawPixmap(QRectF(tr.center().x() - 9, tr.center().y() - 9, 18, 18),
                     ic, QRectF(0, 0, ic.width(), ic.height()))
        # 状态角标圆点（磁贴右下）
        q.setBrush(QBrush(QColor(sc)))
        q.setPen(QPen(QColor(p["CARD"]), 1.5))
        q.drawEllipse(QPointF(tr.right() - 2, tr.bottom() - 2), 4, 4)
        # 未读点（磁贴右上）
        if r.get("unread"):
            q.setBrush(QBrush(QColor(p["BADGE"])))
            q.setPen(QPen(QColor(p["CARD"]), 1.5))
            q.drawEllipse(QPointF(tr.right() - 2, tr.top() + 2), 4, 4)

        tx = self._text_x(r, rect)
        text_w = self._text_w(r, rect)
        is_active = r.get("kind") == "active"
        ty = rect.top() + 10 if is_active else rect.center().y() - 15

        # 标题
        f_t = ft_font(FONT_BODY, W_SEMI)
        q.setFont(f_t)
        q.setPen(QPen(QColor(p["TEXT"] if not r.get("missing") else p["TEXT_3"])))
        title = r.get("title", "") + ("（文件已缺失）" if r.get("missing") else "")
        q.drawText(QRectF(tx, ty, text_w, 20), Qt.AlignLeft | Qt.AlignVCenter,
                   elide(title, text_w, f_t))
        # 元信息（含备注/失败原因，单行）
        f_s = ft_font(FONT_AUX)
        q.setFont(f_s)
        lead = r.get("peer_name", "")
        if lead and r.get("kind") == "received":
            lead = "来自 " + lead
        elif lead and r.get("kind") == "sent":
            lead = "发给 " + lead
        parts = [x for x in (lead, r.get("size_text"), r.get("time_text")) if x]
        sub = "  ·  ".join(parts) if parts else r.get("subtitle", "")
        if r.get("kind") == "failed" and r.get("fail_reason"):
            sub += "  ·  失败：" + str(r["fail_reason"])
        elif r.get("note_text"):
            sub += "  ·  备注：" + str(r["note_text"])
        q.setPen(QPen(QColor(p["DANGER"] if r.get("kind") == "failed" else p["TEXT_2"])))
        q.drawText(QRectF(tx, ty + 21, text_w, 16), Qt.AlignLeft | Qt.AlignVCenter,
                   elide(sub, text_w, f_s))

        # 状态文字（右上，非实心胶囊，改轻量着色文字）
        st = r.get("status", "")
        if st and not is_active and not self._buttons_for(r):
            f_st = ft_font(FONT_CAPTION, W_MEDIUM)
            q.setFont(f_st)
            q.setPen(QPen(QColor(sc)))
            fm = QFontMetrics(f_st)
            w = fm.horizontalAdvance(st) + 4
            q.drawText(QRectF(rect.right() - self.PAD - w, rect.top() + 8, w, 16),
                       Qt.AlignRight | Qt.AlignVCenter, st)

        # 进度条（active，底部一条）
        if is_active:
            pct = max(0, min(100, int(r.get("progress") or 0)))
            bar_y = rect.bottom() - 16
            bar_w = max(120, int(rect.right() - self.PAD - tx - 150))
            br = QRectF(tx, bar_y, bar_w, 5)
            q.setBrush(QBrush(QColor(p["HOVER"])))
            q.setPen(Qt.NoPen)
            q.drawRoundedRect(br, 2.5, 2.5)
            if pct > 0:
                q.setBrush(QBrush(QColor(p["PRIMARY"])))
                q.drawRoundedRect(QRectF(br.x(), br.y(), br.width() * pct / 100, 5), 2.5, 2.5)
            f_p = ft_font(FONT_CAPTION)
            q.setFont(f_p)
            q.setPen(QPen(QColor(p["TEXT_2"])))
            lbl = f"{pct}%"
            speed = r.get("speed")
            eta = r.get("eta")
            if speed:
                lbl += f" · {human_size(speed)}/s"
            if eta and isinstance(eta, (int, float)) and eta > 0:
                lbl += f" · 剩余 {int(eta // 60)}:{int(eta % 60):02d}"
            q.drawText(QRectF(br.right() + 10, bar_y - 8, 150, 18),
                       Qt.AlignLeft | Qt.AlignVCenter, lbl)

        # 操作按钮（轻量 ghost）
        for key, label, br in self._btn_rects(r, rect):
            primary = key in ("open", "retry")
            q.setBrush(QBrush(QColor(p["PRIMARY_SOFT"] if primary else
                                     (p["HOVER"] if hover else p["CARD"]))))
            q.setPen(QPen(QColor(p["PRIMARY"] if primary else p["BORDER_STRONG"]), 1))
            q.drawRoundedRect(br, 7, 7)
            q.setFont(ft_font(FONT_CAPTION, W_MEDIUM))
            q.setPen(QPen(QColor(p["PRIMARY"] if primary else p["TEXT_2"])))
            q.drawText(br, Qt.AlignCenter, label)
        q.restore()


def task_view(parent=None) -> QListView:
    v = QListView(parent)
    v.setModel(TaskModel(parent))
    v.setItemDelegate(TaskDelegate(parent))
    v.setUniformItemSizes(False)
    v.setSelectionMode(QAbstractItemView.NoSelection)
    v.setMouseTracking(True)
    v.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
    v.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
    v.setFrameShape(QListView.NoFrame)
    v.setSpacing(0)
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
def _safe_size(v) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def build_received_rows() -> list:
    rows = []
    data = load_json(RECV_RECORDS_PATH, {})
    if not isinstance(data, dict):
        data = {}
    for rid, r in data.items():
        if not isinstance(r, dict):
            continue
        path = r.get("path", "")
        missing = (not path) or (not Path(path).exists())
        size = _safe_size(r.get("size", 0))
        sub = f"来自 {r.get('from', '')} · {r.get('time', '')} · {human_size(size)}"
        note = str(r.get("note", "") or "").strip()
        if note:
            sub += f" · 备注：{note}"   # V4.9.6：随文件携带的文字备注
        rows.append({
            "kind": "received", "rid": rid, "title": r.get("name", ""),
            "peer": r.get("sender_id", ""),   # V4.9.7：peer 过滤按 id
            "subtitle": sub,
            "status": "", "path": path, "missing": missing,
            "unread": bool(r.get("unread")), "time": r.get("time", ""),
            "ts_epoch": _safe_size(r.get("ts_epoch")),
            "peer_name": r.get("from", ""), "size_text": human_size(size),
            "time_text": r.get("time", ""), "note_text": note,
        })
    rows.sort(key=lambda x: (x.get("ts_epoch") or 0, str(x.get("time") or "")),
              reverse=True)
    return rows[:500]


def build_sent_rows() -> list:
    rows = []
    data = load_json(SENT_RECORDS_PATH, [])
    if not isinstance(data, list):
        data = []
    for i, r in enumerate(data):
        if not isinstance(r, dict):
            continue
        # V4.9.3：sent 记录为 list 无稳定 id，用索引定位（单次渲染内一致，删除按内容匹配）
        st = r.get("status", "")
        # V4.9.4：失败/取消的发送也在台账里可见（带原因），不再只有"已送达"
        pill = {"发送失败": "失败", "已取消": "已取消"}.get(st, "")
        reason = r.get("fail_reason", "")
        size = _safe_size(r.get("size", 0))
        sub = f"发给 {r.get('target_name', '')} · {r.get('time', '')} · {human_size(size)}"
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
            "ts_epoch": _safe_size(r.get("ts_epoch")),
            "peer_name": r.get("target_name", ""), "size_text": human_size(size),
            "time_text": r.get("time", ""), "note_text": note,
            "fail_reason": reason,
        })
    rows.sort(key=lambda x: (x.get("ts_epoch") or 0, str(x.get("time") or "")),
              reverse=True)
    return rows[:500]
