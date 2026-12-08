# -*- coding: utf-8 -*-
"""qt_scaffold —— V4.13.3 页面骨架层。

以前各页面自己写根布局，结果出现三种外边距、四种间距、两种滚动容器写法：
    HomePage    (24,18,20,14) spacing 18  裸 QScrollArea
    DevicesPage (28,20,28,16) spacing 12  裸 QScrollArea
    TransferPage(28,20,28,16) spacing 12  无滚动
    SettingsPage(0,0,0,0) + 左侧 rail    scroll_area() 帮手

这里把骨架收成两个类，页面只负责往 body() 里塞内容，不再写 px。

    PageScaffold   单列页：标题区(HEADER_H) + 可滚动内容区
    RailScaffold   左导轨页：固定宽导轨 + 右侧内容（设置页基准）

视觉基准：SettingsPage（导轨 + 卡片分组），其余页面向它靠拢。
署名：小囧同学
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget, QFrame, QLabel, QVBoxLayout, QHBoxLayout,
                               QSizePolicy, QScrollArea)

from qt_theme import (SP_2, SP_3, SP_4, PAGE_PAD_H, PAGE_PAD_V, PAGE_GAP,
                      HEADER_H, R_MD)
from qt_widgets import scroll_area, PageHeader, Card


class PageScaffold(QWidget):
    """单列页面骨架。

    usage::

        s = PageScaffold("设备", "局域网内可发现的设备")
        s.body().addWidget(Card("设备列表"))
        self.setLayout(QVBoxLayout(self)); self.layout().addWidget(s)
    """

    def __init__(self, title: str, subtitle: str = "", actions=None, parent=None):
        super().__init__(parent)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.header = PageHeader(title, subtitle, actions)
        self.header.setFixedHeight(HEADER_H)
        root.addWidget(self.header)

        self._host = QWidget()
        self._host.setObjectName("pagebg")
        self._body = QVBoxLayout(self._host)
        self._body.setContentsMargins(PAGE_PAD_H, PAGE_PAD_V, PAGE_PAD_H, PAGE_PAD_V)
        self._body.setSpacing(PAGE_GAP)
        # 不在这里加 stretch：页面自己决定末尾留白（多数页面已有 addStretch(1)），
        # 这样页面可以照旧用 body().addWidget(...)，迁移成本最小。

        self._scroll = scroll_area(self._host)
        root.addWidget(self._scroll, 1)

    def body(self) -> QVBoxLayout:
        """把组件加到这里。"""
        return self._body

    def add(self, w, stretch: int = 0):
        self._body.addWidget(w, stretch)
        return w

    def add_card(self, title: str = "", subtitle: str = "") -> Card:
        c = Card(title, subtitle)
        self.add(c)
        return c


class RailScaffold(QWidget):
    """左导轨 + 右内容（设置页基准骨架）。

    rail 宽度固定，content 由调用方自己塞一个 PageScaffold 或任意 QWidget。
    """

    RAIL_W = 180

    def __init__(self, parent=None):
        super().__init__(parent)
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.rail = QFrame()
        self.rail.setObjectName("sidebar")
        self.rail.setFixedWidth(self.RAIL_W)
        self.rail_lay = QVBoxLayout(self.rail)
        self.rail_lay.setContentsMargins(SP_3, SP_4, SP_3, SP_3)
        self.rail_lay.setSpacing(SP_1)
        root.addWidget(self.rail)

        self.content_host = QWidget()
        self.content_lay = QVBoxLayout(self.content_host)
        self.content_lay.setContentsMargins(0, 0, 0, 0)
        self.content_lay.setSpacing(0)
        root.addWidget(self.content_host, 1)

    def add_rail_widget(self, w, stretch: int = 0):
        self.rail_lay.addWidget(w, stretch)
        return w

    def set_content(self, w: QWidget):
        while self.content_lay.count():
            it = self.content_lay.takeAt(0)
            if it.widget():
                it.widget().setParent(None)
        self.content_lay.addWidget(w, 1)
        self._content = w
        return w

    def content(self) -> QWidget | None:
        return getattr(self, "_content", None)
