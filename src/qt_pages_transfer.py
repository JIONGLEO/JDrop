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

from PySide6.QtCore import Qt, Signal, QPoint
from PySide6.QtGui import QGuiApplication, QCursor
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QFrame, QMenu,
                               QStackedWidget, QSizePolicy, QListWidget, QListWidgetItem)

import qt_theme
from qt_theme import palette
from qt_widgets import (button, icon_button, set_tool_icon, Segmented, EmptyState, hline,
                        status_pill, SearchBox)
from qt_models import (task_view, TaskModel, build_received_rows, build_sent_rows)
from qt_backend import (human_size, load_json, save_json_atomic, RECV_RECORDS_PATH,
                        SENT_RECORDS_PATH)
from lan_core import APP_NAME, APP_VERSION, ACTIVE_STATES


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
        self.search.setFixedWidth(220)
        head.addWidget(self.search)
        # V4.9.2：设备右键"查看往来传输文件"进入的过滤芯片
        self._peer_name = None
        self.peer_chip = button("", "ghost", fixed_width=200)
        self.peer_chip.hide()
        self.peer_chip.clicked.connect(lambda: self.set_peer_filter(None))
        head.addWidget(self.peer_chip)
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
        self.delegate.toggle.connect(self._toggle_sel)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu_at)
        self.stack.addWidget(self.empty)
        self.stack.addWidget(self.view)
        # V4.9.6：消息页签（文字消息平铺列表；对话弹窗已删除）
        self.msg_list = QListWidget()
        self.msg_list.setFrameShape(QFrame.NoFrame)
        self.msg_list.setSpacing(2)
        self.stack.addWidget(self.msg_list)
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
        self._sel.clear()
        self.refresh()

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

    def set_peer_filter(self, name):
        self._peer_name = name or None
        if name:
            self.peer_chip.setText(f"仅看与 {name} 的往来 ✕")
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
                    "title": "、".join(f.get("name", "") for f in files[:2]) + (f" 等 {len(files)} 个" if len(files) > 2 else ""),
                    "subtitle": f"发送给 {t.get('target_name', '')} · {len(files)} 个文件",
                    "status": t["status"], "raw": t,
                })
        return rows

    def _message_rows(self) -> list:
        """V4.9.6：全部文字消息平铺（新→旧）；对话弹窗删除后的统一入口。"""
        rows = []
        store = self.be.messages.store.get("conversations", {})
        names = {}
        try:
            names = {d["id"]: d["name"] for d in self.be.device_directory()}
        except Exception:
            pass
        for pid, conv in store.items():
            peer = conv.get("peer_name") or names.get(pid) or str(pid)
            for m in conv.get("messages", []):
                if m.get("kind") == "file":
                    continue
                ts = m.get("ts", 0)
                import time as _t
                tstr = _t.strftime("%m-%d %H:%M", _t.localtime(ts)) if ts else ""
                rows.append({
                    "kind": "message", "pid": pid, "message_id": m.get("message_id", ""),
                    "title": str(m.get("text", "")),
                    "subtitle": f"{peer} · {tstr}" + ("（我发出）" if m.get("direction") == "out" else ""),
                    "status": "", "time": ts, "raw": m,
                })
        rows.sort(key=lambda x: x.get("time", 0), reverse=True)
        return rows[:500]

    def refresh(self):
        key = self.seg.current()
        if key == "messages":
            self._render_messages()
            self.stack.setCurrentIndex(2)
            self.sel_bar.hide()
            return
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
        if self._peer_name:
            pn = self._peer_name.lower()
            rows = [r for r in rows if pn in str(r.get("subtitle", "")).lower()]
        hist = key in ("received", "sent", "failed")
        self.delegate.checkable = hist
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

    def _render_messages(self):
        rows = self._message_rows()
        kw = self.search.text().strip().lower()
        if kw:
            rows = [r for r in rows if kw in r["title"].lower() or kw in r["subtitle"].lower()]
        if self._peer_name:
            pn = self._peer_name.lower()
            rows = [r for r in rows if pn in r["subtitle"].lower()]
        self.msg_list.clear()
        for r in rows:
            it = QListWidgetItem(f"{r['title']}\n{r['subtitle']}")
            self.msg_list.addItem(it)
        if not rows:
            self.msg_list.addItem("暂无文字消息。传输首页「发文字 / 链接」或对话文件备注会出现在这里。")
        if "messages" in self.seg._btns:
            self.seg._btns["messages"].setText(self._tab_label("messages", len(rows)))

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
                # V4.9.6：文件撤回入口（对话弹窗删除后统一在记录页操作）
                mm.addAction("撤回文件", lambda: self._recall(r))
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
            self.win.bridge.post(lambda: self.win.toast(
                "文件已撤回（对方已移入回收站）" if ok else f"撤回失败：{msg}"))
        core.recall_file(raw, self.be.cfg["device_id"], _done)
        self.win.toast("撤回请求已发送…")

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
