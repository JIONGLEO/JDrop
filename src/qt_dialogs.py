# -*- coding: utf-8 -*-
"""qt_dialogs —— V4.8.0 统一对话框。

- ChangelogDialog：V4.9.9 重设计——真实 Widget 版本卡片（时间线圆点 + 卡片 +
  条目分类着色），非 QTextBrowser 富文本（不再有"蓝底复制文本"观感）；
  主题切换仅刷新配色、滚动位置保留；提供"复制全部"。
- confirm() / input_text()：统一确认 / 输入框。
署名：小囧同学
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QSize, QRectF, QTimer
from PySide6.QtGui import QIcon, QFont, QPainter, QColor, QBrush, QPen, QGuiApplication
from PySide6.QtWidgets import (QDialog, QVBoxLayout, QHBoxLayout, QLabel, QTextBrowser,
                               QLineEdit, QDialogButtonBox, QScrollArea, QWidget, QFrame,
                               QSizePolicy, QGridLayout)

import qt_theme
from qt_theme import palette
from qt_widgets import button, app_logo_pixmap, hline
import lan_core as core
from lan_core import APP_NAME, APP_VERSION


class ChangelogDialog(QDialog):
    """V4.14 更新日志 = 现代化版本档案。

    - 时间线保留（圆点 + 连线），每个版本一张独立卡片；
      当前版本高亮描边 + 「当前版本」徽标，不再是大面积蓝底。
    - 条目按 新增 / 优化 / 修复 / 调整 分类打标签，标题与描述字号字重分层，
      长文本自动换行，仅纵向滚动。
    - 长版本默认折叠（保留 2 条 + 展开全部），顶栏支持版本定位、内容搜索、
      全部收起；复制保留「复制全部」，另加单版本复制。
    - 全部配色走 qt_theme objectName 令牌，浅色 / 深色自动正确，无需逐控件刷样式。
    """

    _FOLD_KEEP = 2          # 折叠态保留条数

    def __init__(self, theme: str, parent=None):
        super().__init__(parent)
        self.setObjectName("changelog")
        self._theme = theme
        self.setWindowTitle(f"更新日志 · {APP_NAME}")
        self.resize(720, 660)
        self.setMinimumSize(520, 420)
        self.setWindowIcon(QIcon(app_logo_pixmap(64, self.devicePixelRatioF())))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(22, 16, 22, 14)
        lay.setSpacing(10)

        head = QHBoxLayout()
        head.setSpacing(10)
        t = QLabel("更新日志")
        t.setObjectName("h1")
        head.addWidget(t)
        head.addStretch(1)
        from qt_widgets import SearchBox, Combo
        self.cl_search = SearchBox("搜索版本内容")
        self.cl_search.setFixedWidth(180)
        self.cl_search.textChanged.connect(self._apply_filter)
        head.addWidget(self.cl_search)
        self.copy_btn = button("复制全部", "soft", icon="copy", fixed_width=104)
        self.copy_btn.clicked.connect(self._copy_all)
        head.addWidget(self.copy_btn)
        lay.addLayout(head)

        self.sub = QLabel(f"当前版本 {APP_VERSION} · 共 {len(core.CHANGELOG)} 个版本迭代")
        self.sub.setObjectName("muted")
        lay.addWidget(self.sub)

        # 工具行：版本快速定位 + 全部收起 / 展开
        bar = QHBoxLayout()
        bar.setSpacing(10)
        self.ver_combo = Combo()
        self.ver_combo.setMinimumWidth(150)
        for i, (ver, _date, _items) in enumerate(core.CHANGELOG):
            self.ver_combo.addItem(("★ " if ver == APP_VERSION else "") + ver)
        self.ver_combo.currentIndexChanged.connect(self._jump_to)
        bar.addWidget(self.ver_combo)
        self.fold_all_btn = button("全部收起", "ghost", fixed_width=96)
        self.fold_all_btn.clicked.connect(self._toggle_fold_all)
        bar.addWidget(self.fold_all_btn)
        self.match_lbl = QLabel("")
        self.match_lbl.setObjectName("cl_count")
        bar.addStretch(1)
        bar.addWidget(self.match_lbl)
        lay.addLayout(bar)

        self.area = QScrollArea()
        self.area.setWidgetResizable(True)
        self.area.setFrameShape(QFrame.NoFrame)
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(2, 4, 10, 0)
        self.body_lay.setSpacing(14)
        self.area.setWidget(self.body)
        lay.addWidget(self.area, 1)

        row = QHBoxLayout()
        row.addStretch(1)
        b = button("关闭", "default", fixed_width=96)
        b.clicked.connect(self.close)
        row.addWidget(b)
        lay.addLayout(row)

        self._cards: list = []       # {wrap, ver, date, rows:[(w, low, tag)], body_lay, expanded, fold_btn}
        self._all_collapsed = False
        self._build_cards()
        self._apply_filter()

    # ---------------- 构建 ----------------
    def _classify(self, line: str) -> tuple[str, str]:
        s = line.strip().lstrip("*【[ 　")
        if s.startswith("修复"):
            return "修复", "cl_tag_fix"
        if s.startswith(("新增", "支持")):
            return "新增", "cl_tag_add"
        if s.startswith(("优化", "统一", "重构", "提速", "调整", "改版", "重做")):
            return "优化", "cl_tag_opt"
        return "其他", "cl_tag_other"

    def _dot(self, first: bool) -> QLabel:
        d = QLabel()
        d.setFixedSize(12, 12)
        d.setObjectName("cl_dot_cur" if first else "cl_dot")
        return d

    def _line(self) -> QFrame:
        f = QFrame()
        f.setFixedWidth(2)
        f.setObjectName("cl_line")
        f.setMinimumHeight(1)
        return f

    def _build_cards(self):
        n = len(core.CHANGELOG)
        for idx, (ver, date, items) in enumerate(core.CHANGELOG):
            first = idx == 0
            wrap = QWidget()
            grid = QGridLayout(wrap)
            grid.setContentsMargins(0, 0, 0, 0)
            grid.setHorizontalSpacing(10)
            col0 = QVBoxLayout()
            col0.setSpacing(0)
            col0.addWidget(self._dot(first), 0, Qt.AlignHCenter)
            if idx != n - 1:
                col0.addWidget(self._line(), 1)
            grid.addLayout(col0, 0, 0)

            cardw = QFrame()
            cardw.setObjectName("cl_card")
            if first:
                cardw.setProperty("cur", "true")
            cl = QVBoxLayout(cardw)
            cl.setContentsMargins(16, 12, 16, 12)
            cl.setSpacing(6)

            headw = QHBoxLayout()
            headw.setSpacing(8)
            v = QLabel(ver)
            v.setObjectName("cl_ver")
            headw.addWidget(v)
            dt = QLabel(date)
            dt.setObjectName("cl_date")
            headw.addWidget(dt)
            if first:
                cb = QLabel("当前版本")
                cb.setObjectName("cl_cur")
                headw.addWidget(cb)
            headw.addStretch(1)
            counts = self._cat_counts(items)
            cc = QLabel(counts)
            cc.setObjectName("cl_count")
            headw.addWidget(cc)
            cp = button("复制", "ghost", icon="copy", fixed_width=76)
            cp.clicked.connect(lambda _=False, vv=ver, dd=date, ii=list(items):
                               self._copy_version(vv, dd, ii))
            headw.addWidget(cp)
            cl.addLayout(headw)

            blay = QVBoxLayout()
            blay.setContentsMargins(0, 0, 0, 0)
            blay.setSpacing(7)
            rows = []
            for line in items:
                rw = self._item_row(line)
                blay.addWidget(rw)
                rows.append((rw, line.lower()))
            cl.addLayout(blay)
            fold = None
            if len(items) > self._FOLD_KEEP + 1:
                fold = button("", "ghost")
                fold.setObjectName("cl_fold")
                fold.setCursor(Qt.PointingHandCursor)
                fold.clicked.connect(lambda _=False, i=idx: self._toggle_fold(i))
                cl.addWidget(fold)
            grid.addWidget(cardw, 0, 1)
            self.body_lay.addWidget(wrap)
            self._cards.append({"wrap": wrap, "rows": rows, "blay": blay,
                                "fold": fold, "expanded": not (fold is not None),
                                "total": len(items)})
        self.body_lay.addStretch(1)
        for i in range(len(self._cards)):
            self._sync_fold(i)

    def _cat_counts(self, items: list) -> str:
        c = {"新增": 0, "优化": 0, "修复": 0, "其他": 0, "调整": 0}
        for it in items:
            cat, _ = self._classify(it)
            c[cat] = c.get(cat, 0) + 1
        parts = [f"{k}{v}" for k, v in (("新增", c["新增"]), ("优化", c["优化"] + c["调整"]),
                                        ("修复", c["修复"]), ("其他", c["其他"])) if v]
        return " · ".join(parts)

    def _item_row(self, line: str) -> QWidget:
        w = QWidget()
        h = QHBoxLayout(w)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        cat, obj = self._classify(line)
        tag = QLabel(cat)
        tag.setObjectName(obj)
        tag.setFixedWidth(34)
        tag.setAlignment(Qt.AlignCenter)
        txt = QLabel(line)
        txt.setObjectName("cl_item")
        txt.setWordWrap(True)
        txt.setTextInteractionFlags(Qt.TextSelectableByMouse)
        h.addWidget(tag, 0, Qt.AlignTop)
        h.addWidget(txt, 1)
        return w

    # ---------------- 折叠 / 搜索 / 定位 / 复制 ----------------
    def _toggle_fold(self, i: int):
        c = self._cards[i]
        c["expanded"] = not c["expanded"]
        self._sync_fold(i)

    def _sync_fold(self, i: int):
        c = self._cards[i]
        exp = c["expanded"] or c["fold"] is None
        for j, (w, _low) in enumerate(c["rows"]):
            if exp:
                w.setVisible(not w.property("hidden_by_search"))
            else:
                w.setVisible(j < self._FOLD_KEEP and not w.property("hidden_by_search"))
        if c["fold"] is not None:
            rest = max(0, c["total"] - self._FOLD_KEEP)
            c["fold"].setText("收起 ▴" if exp else f"展开全部 {c['total']} 条（还有 {rest} 条）")

    def _toggle_fold_all(self):
        self._all_collapsed = not self._all_collapsed
        for i in range(len(self._cards)):
            self._cards[i]["expanded"] = not self._all_collapsed
            self._sync_fold(i)
        self.fold_all_btn.setText("全部展开" if self._all_collapsed else "全部收起")

    def _apply_filter(self):
        kw = self.cl_search.text().strip().lower()
        hits = 0
        for i, c in enumerate(self._cards):
            any_show = False
            for w, low in c["rows"]:
                show = (not kw) or kw in low
                w.setProperty("hidden_by_search", not show)
                any_show = any_show or show
            c["wrap"].setVisible(any_show)
            if any_show:
                hits += 1
                if kw:
                    c["expanded"] = True
            self._sync_fold(i)
        self.match_lbl.setText(f"匹配 {hits} 个版本" if kw else "")

    def _jump_to(self, i: int):
        if i < 0 or i >= len(self._cards):
            return
        c = self._cards[i]
        c["expanded"] = True
        self._sync_fold(i)
        QTimer.singleShot(0, lambda: self.area.verticalScrollBar().setValue(
            max(0, c["wrap"].y() - 8)))

    def _copy_all(self):
        lines = []
        for ver, date, items in core.CHANGELOG:
            lines.append(f"{ver} ({date})")
            lines.extend(f"  · {i}" for i in items)
        QGuiApplication.clipboard().setText("\n".join(lines))
        self.copy_btn.setText("已复制 ✓")

    def _copy_version(self, ver: str, date: str, items: list):
        lines = [f"{ver} ({date})"] + [f"  · {i}" for i in items]
        QGuiApplication.clipboard().setText("\n".join(lines))
        self.sub.setText(f"已复制 {ver} 的全部内容")

    # ---------------- 主题 / 按键 ----------------
    def set_theme(self, theme: str):
        """配色已全部收进 build_qss 的 objectName 令牌，主题切换由应用级
        样式表统一重刷，这里只需记录主题名（供重建/弹层文案用）。"""
        self._theme = theme

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            if self.cl_search.hasFocus():
                self.cl_search.clearFocus()
                return
            self.close()
            return
        super().keyPressEvent(e)


def confirm(parent, title: str, text: str, ok_text: str = "确定", cancel_text: str = "取消",
            danger: bool = False, theme: str = "light") -> bool:
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setModal(True)
    dlg.setFixedWidth(380)
    p = palette(theme)
    dlg.setStyleSheet(f"QDialog {{ background: {p['CARD']}; }}")
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(24, 22, 24, 18)
    lay.setSpacing(12)
    t = QLabel(title)
    t.setStyleSheet(f"font-size: {qt_theme.FONT_SECTION}px; font-weight: {qt_theme.W_SEMI}; color: {p['TEXT']};")
    lay.addWidget(t)
    b = QLabel(text)
    b.setWordWrap(True)
    b.setStyleSheet(f"color: {p['TEXT_2']}; font-size: {qt_theme.FONT_BODY}px;")
    lay.addWidget(b)
    row = QHBoxLayout()
    row.addStretch(1)
    cancel = button(cancel_text, "ghost", fixed_width=84)
    ok = button(ok_text, "danger" if danger else "primary", fixed_width=84)
    row.addWidget(cancel)
    row.addWidget(ok)
    lay.addLayout(row)
    cancel.clicked.connect(dlg.reject)
    ok.clicked.connect(dlg.accept)
    return dlg.exec() == QDialog.Accepted


def input_text(parent, title: str, label: str, text: str = "", theme: str = "light") -> tuple[str, bool]:
    dlg = QDialog(parent)
    dlg.setWindowTitle(title)
    dlg.setModal(True)
    dlg.setFixedWidth(400)
    p = palette(theme)
    dlg.setStyleSheet(f"QDialog {{ background: {p['CARD']}; }}")
    lay = QVBoxLayout(dlg)
    lay.setContentsMargins(24, 22, 24, 18)
    lay.setSpacing(12)
    t = QLabel(title)
    t.setStyleSheet(f"font-size: {qt_theme.FONT_SECTION}px; font-weight: {qt_theme.W_SEMI}; color: {p['TEXT']};")
    lay.addWidget(t)
    if label:
        lb = QLabel(label)
        lb.setStyleSheet(f"color: {p['TEXT_2']}; font-size: {qt_theme.FONT_BODY}px;")
        lay.addWidget(lb)
    edit = QLineEdit(text)
    edit.setFixedHeight(32)
    lay.addWidget(edit)
