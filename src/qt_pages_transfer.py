# -*- coding: utf-8 -*-
"""qt_pages_transfer —— V4.9 记录页（原文件页）。

顶栏：标题 + 搜索 + 打开接收目录；分段控件（正在传输 / 已接收 / 已发送 / 失败任务）+ 计数；
主体：QListView + TaskDelegate（行内按钮由 Delegate 处理，经 action Signal 回传）。
署名：小囧同学
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import Qt, Signal, QPoint
from PySide6.QtGui import QGuiApplication, QCursor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QMenu,
                               QStackedWidget, QSizePolicy)

import qt_theme
from qt_theme import palette
from qt_widgets import (button, icon_button, set_tool_icon, Segmented, EmptyState, hline,
                        status_pill, SearchBox)
from qt_models import (task_view, TaskModel, build_received_rows, build_sent_rows)
from qt_backend import (human_size, load_json, save_json_atomic, RECV_RECORDS_PATH,
                        SENT_RECORDS_PATH)
from lan_core import APP_NAME, APP_VERSION


class TransferPage(QWidget):
    TABS = [("active", "正在传输"), ("received", "已接收"), ("sent", "已发送"), ("failed", "失败任务")]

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
        self.search.setFixedWidth(220)
        head.addWidget(self.search)
        self.open_dir_btn = button("打开接收目录", "soft", icon="folder-open", fixed_width=134)
        self.open_dir_btn.clicked.connect(lambda: self.open_path(self.be.cfg["share_dir"]))
        head.addWidget(self.open_dir_btn)
        lay.addLayout(head)
        # 分段
        self.seg = Segmented(self.TABS, "active")
        self.seg.changed.connect(self.switch)
        lay.addWidget(self.seg, 0, Qt.AlignLeft)
        lay.addWidget(hline())
        # 主体
        self.stack = QStackedWidget()
        self.empty = EmptyState("folder", "暂无进行中的传输", "从传输首页选择文件即可开始")
        self.view = task_view(self)
        self.delegate = self.view.itemDelegate()
        self.delegate.action.connect(self._on_action)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu_at)
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.view)
        lay.addWidget(self.stack, 1)
        self.set_theme(self._theme)

    # ------------------------------------------------------------------
    def set_theme(self, theme: str):
        self._theme = theme
        self.view._theme_name = theme
        self.seg.set_theme(theme)
        self.search.set_theme(theme)
        self.empty.set_theme(theme)
        p = palette(theme)
        from PySide6.QtGui import QIcon
        import qt_icons
        self.open_dir_btn.setIcon(QIcon(qt_icons.icon_pixmap("folder-open", p["PRIMARY"], 16,
                                                              self.devicePixelRatioF())))
        self.view.viewport().update()
        self.refresh()

    def switch(self, key: str):
        self.refresh()

    def _tab_label(self, key: str, n: int) -> str:
        base = dict(self.TABS).get(key, key)
        return f"{base} {n}" if n else base

    # ------------------------------------------------------------------
    def _active_rows(self):
        tasks = [t for t in self.be.tasks.all_tasks()
                 if t["status"] in ("排队", "等待同意", "发送中", "传输中", "已暂停", "校验中", "待发送")]
        tasks += list(self.be.incoming_views.values())
        rows = []
        for t in tasks:
            files = t.get("files", [])
            total = sum(f.get("size", 0) for f in files) or 1
            done = sum(f.get("done_bytes", 0) for f in files)
            direction = "发送给" if t.get("direction") == "send" else "接收自"
            names = "、".join(f.get("name", "") for f in files[:2]) + (f" 等 {len(files)} 个" if len(files) > 2 else "")
            rows.append({
                "kind": "active", "task_id": t.get("task_id", ""), "direction": t.get("direction", "send"),
                "title": names, "subtitle": f"{direction} {t.get('target_name', '')} · "
                                            f"{human_size(done)} / {human_size(total)}",
                "status": t.get("status", ""), "progress": int(done * 100 / total),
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
                    "title": "、".join(f.get("name", "") for f in files[:2]) + (f" 等 {len(files)} 个" if len(files) > 2 else ""),
                    "subtitle": f"发送给 {t.get('target_name', '')} · {len(files)} 个文件",
                    "status": t["status"], "raw": t,
                })
        return rows

    def refresh(self):
        key = self.seg.current()
        counts = {"active": len(self._active_rows()), "received": len(build_received_rows()),
                  "sent": len(build_sent_rows()), "failed": len(self._failed_rows())}
        # 分段计数
        for k, b in self.seg._btns.items():
            b.setText(self._tab_label(k, counts.get(k, 0)))
        rows = {"active": self._active_rows, "received": build_received_rows,
                "sent": build_sent_rows, "failed": self._failed_rows}[key]()
        kw = self.search.text().strip().lower()
        if kw:
            rows = [r for r in rows
                    if kw in str(r.get("title", "")).lower()
                    or kw in str(r.get("subtitle", "")).lower()]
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
        elif action == "dir":
            if r.get("path"):
                self.open_path(str(Path(r["path"]).parent))
        elif action == "copy":
            QGuiApplication.clipboard().setText(r.get("path", ""))
            self.win.toast("路径已复制")
        elif action == "read":
            recs = load_json(RECV_RECORDS_PATH, {})
            if r.get("rid") in recs:
                recs[r["rid"]]["unread"] = False
                save_json_atomic(RECV_RECORDS_PATH, recs)
            self.refresh()
        elif action == "menu":
            pass
        self.refresh()

    def _menu_at(self, pos: QPoint):
        idx = self.view.indexAt(pos)
        if not idx.isValid():
            return
        r = idx.data(Qt.UserRole)
        mm = QMenu(self)
        if r.get("kind") in ("received", "sent"):
            if r.get("path") and not r.get("missing"):
                mm.addAction("打开", lambda: self.open_path(r["path"]))
                mm.addAction("打开所在目录", lambda: self.open_path(str(Path(r["path"]).parent)))
            if r.get("path"):
                mm.addAction("复制路径", lambda: (QGuiApplication.clipboard().setText(r["path"]),
                                             self.win.toast("路径已复制")))
        elif r.get("kind") == "failed" and r.get("direction") == "send":
            mm.addAction("重试", lambda: (self.be.tasks.retry_task(r.get("task_id", "")), self.refresh()))
            mm.addAction("移除记录", lambda: (self.be.tasks.remove_task(r.get("task_id", "")), self.refresh()))
        if mm.actions():
            mm.exec(self.view.viewport().mapToGlobal(pos))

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
