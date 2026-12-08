# -*- coding: utf-8 -*-
"""V4.9.3 UI 冒烟：记录删除真删 / 批量 / 全选 / 清空、对话文件芯片左击右击逻辑、头像库重设计。
offscreen 构建主窗口，隔离 LOCALAPPDATA，不碰真实用户数据。"""
import os
import sys
import json
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
_TMP = Path(__file__).parent / "tmp_ui493"
import shutil
shutil.rmtree(_TMP, ignore_errors=True)   # 每次干净起步，避免上次残留任务污染
_TMP.mkdir(parents=True, exist_ok=True)
os.environ["LOCALAPPDATA"] = str(_TMP)

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer, Qt, QPoint, QEvent
from PySide6.QtGui import QMouseEvent

import lan_core as core
import avatar_library as al
from qt_backend import Backend, EventBridge
from qt_app import MainWindow
import qt_dialogs

PASS, FAIL = [], []


def check(name, ok, extra=""):
    (PASS if ok else FAIL).append(name)
    print(("PASS " if ok else "FAIL ") + name + (f" | {extra}" if extra and not ok else ""))


def main():
    app = QApplication(sys.argv)
    be = Backend()
    bridge = EventBridge(be)
    win = MainWindow(be, bridge)
    win.resize(1280, 720)
    win.show()

    # ---- 准备隔离数据 ----
    recv = {"r1": {"from": "A", "name": "a.txt", "path": str(_TMP / "a.txt"), "size": 1, "time": "t", "unread": False},
            "r2": {"from": "A", "name": "b.txt", "path": str(_TMP / "b.txt"), "size": 1, "time": "t", "unread": False},
            "r3": {"from": "B", "name": "c.txt", "path": str(_TMP / "c.txt"), "size": 1, "time": "t", "unread": False}}
    sent = [{"id": "s1", "name": "x.txt", "status": "done", "time": "t", "size": 1},
            {"id": "s2", "name": "y.txt", "status": "done", "time": "t", "size": 1}]
    core.save_json_atomic(core.RECV_RECORDS_PATH, recv)
    core.save_json_atomic(core.SENT_RECORDS_PATH, sent)
    (_TMP / "a.txt").write_text("a")
    (_TMP / "b.txt").write_text("b")

    def stage():
        tp = win.transfer_page

        def tab(key):
            tp.seg.set_current(key, emit=True)
            app.processEvents()

        # ================= 头像库 =================
        check("头像库恰 12 形象", len(al.AVATAR_IDS) == 12, str(al.AVATAR_IDS))
        check("形象清单与需求一致", set(al.AVATAR_IDS) == {"cat", "dog", "pig", "cow", "sheep", "panda", "lion",
                                                            "bee", "frog", "eagle", "rabbit", "shark"}, str(al.AVATAR_IDS))
        check("每个形象 3 种换肤", len(al.PALETTE_IDS) == 3, str(al.PALETTE_IDS))
        check("旧 fox 映射", al.normalize_avatar("fox") == "cat")
        check("旧 penguin 映射 eagle", al.normalize_avatar("penguin") == "eagle")
        check("旧 koala 映射 sheep", al.normalize_avatar("koala") == "sheep")
        check("未知 ID 回落 cat", al.normalize_avatar("zzz") == "cat")
        check("旧配色 taro→sakura", al.normalize_eye_color("taro") == "sakura")
        check("旧配色 lemon→natural", al.normalize_eye_color("lemon") == "natural")
        check("is_valid 不再接受 fox", not al.is_valid_avatar("fox"))
        check("is_valid_eye_color 不再接受 cream", not al.is_valid_eye_color("cream"))
        for aid in al.AVATAR_IDS:
            for pid in al.PALETTE_IDS:
                im = al.render(aid, 32, pid, "dark")
                assert im.size == (32, 32)
        check("12×3 全部可渲染", True)

        # ================= 记录页删除 =================
        win.switch("records")
        tp = win.transfer_page
        qt_dialogs.confirm = lambda *a, **k: True
        tab("received")
        app.processEvents()
        rows = tp._current_rows()
        check("已接收 3 行", len(rows) == 3, str(len(rows)))
        r0 = next(r for r in rows if r.get("rid") == "r1")
        tp._on_action(r0, "delrec")
        app.processEvents()
        recs = core.load_json(core.RECV_RECORDS_PATH, {})
        check("删除记录真删 received json", "r1" not in recs and len(recs) == 2, json.dumps(list(recs)))
        check("删除后行数-1", len(tp._current_rows()) == 2)
        check("文件本身保留", (_TMP / "a.txt").exists())

        # 已发送
        tab("sent")
        app.processEvents()
        srows = tp._current_rows()
        check("已发送 2 行带 rid", len(srows) == 2 and all(r.get("rid") for r in srows), str(srows))
        tp._on_action(srows[0], "delrec")
        app.processEvents()
        sl = core.load_json(core.SENT_RECORDS_PATH, [])
        check("删除记录真删 sent json", len(sl) == 1, json.dumps(sl))

        # ================= 批量 / 全选 / 清空 =================
        tab("received")
        app.processEvents()
        check("历史页显示批量条", tp.sel_bar.isVisible())
        check("初始未选时删除所选禁用", not tp.batch_del_btn.isEnabled())
        tp.select_all()
        check("全选后计数=行数", len(tp._sel) == 2 and "已选 2" in tp.sel_count.text(), tp.sel_count.text())
        check("全选后模型行 _sel 标志全部为真", all(r.get("_sel") for r in tp._current_rows()),
              str([r.get("_sel") for r in tp._current_rows()]))
        check("全选后删除所选可用", tp.batch_del_btn.isEnabled())
        tp.select_all()
        check("再点全选=取消全选", len(tp._sel) == 0)
        check("取消全选后模型行标志为假", not any(r.get("_sel") for r in tp._current_rows()))
        rows = tp._current_rows()
        tp._toggle_sel(rows[0])
        tp._toggle_sel(rows[1])
        tp._toggle_sel(rows[1])
        check("单条勾选切换", len(tp._sel) == 1)
        check("单条勾选后模型行仅 1 个为真", sum(1 for r in tp._current_rows() if r.get("_sel")) == 1)
        # 真实鼠标点击勾选框 → delegate.editorEvent → toggle
        from PySide6.QtCore import QEvent, QPointF
        from PySide6.QtGui import QMouseEvent
        idx = tp.view.model().index(1, 0)
        rect = tp.view.visualRect(idx)
        ev = QMouseEvent(QEvent.MouseButtonPress, QPointF(rect.left() + 14, rect.center().y()),
                         QPointF(rect.left() + 14, rect.center().y()), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        from PySide6.QtWidgets import QStyleOptionViewItem
        opt = QStyleOptionViewItem()
        opt.rect = rect
        tp.delegate.editorEvent(ev, tp.view.model(), opt, idx)
        app.processEvents()
        check("鼠标点击勾选框后选中数=2", len(tp._sel) == 2, str(tp._sel))
        tp.batch_delete()
        app.processEvents()
        recs = core.load_json(core.RECV_RECORDS_PATH, {})
        check("删除所选删掉勾选的 2 条", len(recs) == 0, json.dumps(list(recs)))
        check("删除所选后清空选择", len(tp._sel) == 0)

        # 失败任务走 remove_tasks
        be.tasks.tasks["t_fail"] = {"task_id": "t_fail", "status": "失败", "name": "f.bin",
                                             "direction": "send", "time": "t"}
        be.tasks._persist()
        tab("failed")
        app.processEvents()
        frows = tp._current_rows()
        check("失败任务 1 行", len(frows) == 1, str(frows))
        tp._on_action(frows[0], "delrec")
        app.processEvents()
        check("失败任务删除真删", "t_fail" not in be.tasks.tasks)
        # 进行中拒删
        be.tasks.tasks["t_run"] = {"task_id": "t_run", "status": "传输中", "name": "r.bin",
                                            "direction": "send", "time": "t"}
        be.tasks._persist()
        check("remove_task 进行中拒删", be.tasks.remove_task("t_run") is False)

        # 清空全部
        tab("received")
        tp.clear_all()
        app.processEvents()
        check("清空后 received 空", core.load_json(core.RECV_RECORDS_PATH, {}) == {})
        check("清空后 sent 空", core.load_json(core.SENT_RECORDS_PATH, []) == [])
        check("清空后进行中保留", be.tasks.tasks.get("t_run") is not None)
        check("清空后批量条隐藏", not tp.sel_bar.isVisible())
        del be.tasks.tasks["t_run"]

        # 切 tab 清选择
        tab("sent")
        tp._sel.add("s:x")
        tab("received")
        check("切 tab 清空选择", len(tp._sel) == 0)

        # ================= 对话文件芯片 =================
        mp = win._chat_dlg_msg_page if hasattr(win, "_chat_dlg_msg_page") else None
        from qt_pages_message import MessagePage
        mpage = None
        for w in app.allWidgets():
            if isinstance(w, MessagePage):
                mpage = w
                break
        if mpage is None:
            win.goto_chat("web:nonexist")
            for w in app.allWidgets():
                if isinstance(w, MessagePage):
                    mpage = w
                    break
            win._chat_dlg.hide()
        check("找到消息页实例", mpage is not None)
        if mpage is not None:
            opened = []
            mpage.win.open_path = lambda p: opened.append(p)
            # 单文件左击→打开文件
            opened.clear()
            mpage.open_file_msg({"kind": "file", "files": [{"name": "a", "path": str(_TMP / "a.txt")}]})
            check("单文件左击打开文件", opened == [str(_TMP / "a.txt")], str(opened))
            # 多文件左击→打开文件夹
            opened.clear()
            mpage.open_file_msg({"kind": "file", "files": [{"name": "a", "path": str(_TMP / "a.txt")},
                                                           {"name": "b", "path": str(_TMP / "b.txt")}]})
            check("多文件左击打开文件夹", opened == [str(_TMP)], str(opened))
            # 右键菜单项：用记录型 QMenu 子类替换模块内 QMenu 名，拦截 exec
            import qt_pages_message as qpm
            from PySide6.QtWidgets import QMenu as RealQMenu
            captured = []

            class RecMenu(RealQMenu):
                def exec(self, *a, **k):
                    captured.extend(a_.text() for a_ in self.actions() if a_.text() and not a_.isSeparator())

            def menu_labels(m):
                captured.clear()
                qpm.QMenu = RecMenu
                try:
                    mpage._bubble_menu(m, QPoint(0, 0))
                finally:
                    qpm.QMenu = RealQMenu
                return list(captured)
            single = menu_labels({"kind": "file", "files": [{"name": "a", "path": str(_TMP / "a.txt")}]})
            check("单文件右键三项顺序", single == ["删除记录", "打开文件夹", "打开文件"], str(single))
            multi = menu_labels({"kind": "file", "files": [{"name": "a", "path": "x"}, {"name": "b", "path": "y"}]})
            check("多文件右键两项顺序", multi == ["打开文件夹", "删除记录"], str(multi))
            # 删除记录：真实写 MessageStore
            conv = be.messages._conv("web:nonexist", "T")
            conv["messages"].append({"message_id": "m_del", "kind": "file", "direction": "in",
                                     "files": [{"name": "a", "path": "x"}], "ts": 1})
            be.messages._persist()
            check("删除前消息存在", be.messages.find_message("m_del")[1] is not None)
            mpage.delete_file_msg({"message_id": "m_del", "kind": "file", "files": []})
            check("对话删除记录真删消息", be.messages.find_message("m_del")[1] is None)
            saved = json.loads(Path(be.messages.path).read_text(encoding="utf-8"))
            check("对话删除已落盘", all(m.get("message_id") != "m_del"
                                      for c in saved["conversations"].values() for m in c.get("messages", [])))
            n = be.messages.delete_messages(["nope"])
            check("批量删不存在返回 0", n == 0)

        # 设置页头像网格 12 个按钮
        win.switch("settings")
        sp = win.settings_page
        check("头像网格 12 按钮", len(sp.avatar_btns) == 12, str(len(sp.avatar_btns)))
        check("配色 3 按钮", len(sp.pal_btns) == 3)
        win.close()
        be.shutdown()
        bridge.stop()
        app.quit()

    QTimer.singleShot(2500, stage)
    QTimer.singleShot(12000, app.quit)
    app.exec()
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    sys.exit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
