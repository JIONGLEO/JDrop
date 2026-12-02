# -*- coding: utf-8 -*-
"""V4.9.3 截图目视：记录页勾选/批量条/右键菜单、对话文件芯片右键菜单、设置页新头像网格；浅色+深色。
offscreen + WA_DontShowOnScreen 进程内 grab，隔离 LOCALAPPDATA。"""
import os
import sys
import json
import shutil
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
TMP = Path(__file__).parent / "tmp_shots493"
shutil.rmtree(TMP, ignore_errors=True)
TMP.mkdir(parents=True, exist_ok=True)
os.environ["LOCALAPPDATA"] = str(TMP)

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer, Qt, QEvent, QPoint

import lan_core as core
from qt_backend import Backend, EventBridge
from qt_app import MainWindow
import qt_dialogs
qt_dialogs.confirm = lambda *a, **k: True

OUT = Path(__file__).parent
app = QApplication(sys.argv)
be = Backend()
bridge = EventBridge(be)
win = MainWindow(be, bridge)
win.setAttribute(Qt.WA_DontShowOnScreen, True)
win.resize(1280, 800)
win.show()

# ---------- 隔离数据 ----------
for i in range(1, 7):
    (TMP / f"file{i}.txt").write_text("x" * i, encoding="utf-8")
recv = {f"r{i}": {"from": "张桂艳" if i % 2 else "梁会苗", "name": f"季度报告_v{i}.docx",
                  "path": str(TMP / f"file{i}.txt"), "size": 1024 * (i * 37), "time": "2026-12-02 10:00",
                  "unread": i % 2 == 0} for i in range(1, 7)}
recv["r7"] = {"from": "钟玉良", "name": "已缺失文件.so", "path": str(TMP / "missing.so"), "size": 1,
              "time": "2026-12-01 18:20", "unread": False}
sent = [{"id": f"s{i}", "name": f"out_{i}.pdf", "status": "done", "target_name": "iPhone 15（验收）",
         "time": "2026-12-02 09:30", "size": 2048 * i} for i in range(1, 5)]
core.save_json_atomic(core.RECV_RECORDS_PATH, recv)
core.save_json_atomic(core.SENT_RECORDS_PATH, sent)
be.tasks.tasks["t_fail"] = {"task_id": "t_fail", "status": "失败", "name": "大文件.iso", "direction": "send",
                            "target_name": "钟玉良", "time": "2026-12-02 08:00", "fail_reason": "对方拒绝"}
be.tasks.tasks["t_fail2"] = {"task_id": "t_fail2", "status": "失败", "name": "视频素材.mp4", "direction": "send",
                             "target_name": "张桂艳", "time": "2026-12-02 08:05", "fail_reason": "连接中断"}
be.tasks._persist()


def flush():
    for _ in range(6):
        app.processEvents()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        app.sendPostedEvents(None, QEvent.PolishRequest)
        app.sendPostedEvents(None, QEvent.LayoutRequest)
    app.processEvents()


def grab(widget, name):
    flush()
    widget.grab().save(str(OUT / name))
    print("SHOT", name, flush=True)


def tab(key):
    tp = win.transfer_page
    tp.seg.set_current(key, emit=True)
    flush()


def pop_menu(open_fn, widget, name, done):
    """open_fn() 内部 mm.exec 进入嵌套循环；定时截屏后关闭活动弹窗。"""
    def snap():
        flush()
        pop = app.activePopupWidget()
        base = widget.grab()
        if pop is not None:
            from PySide6.QtGui import QPainter
            mp = pop.grab()
            top = pop.mapToGlobal(QPoint(0, 0))
            painter = QPainter(base)
            painter.drawPixmap(top.x() - widget.mapToGlobal(QPoint(0, 0)).x(),
                               top.y() - widget.mapToGlobal(QPoint(0, 0)).y(), mp)
            painter.end()
        base.save(str(OUT / name))
        print("SHOT", name, flush=True)
        print("  activePopup:", [a.text() for a in pop.actions() if a.text()] if pop else None, flush=True)
        if pop:
            pop.close()

    def start():
        QTimer.singleShot(400, snap)
        open_fn()
        QTimer.singleShot(200, done)
    QTimer.singleShot(100, start)


def chat_widget():
    win.goto_chat("web:nonexist")
    cd = win._chat_dlg
    cd.setAttribute(Qt.WA_DontShowOnScreen, True)
    cd.show()
    flush()
    from qt_pages_message import MessagePage
    for w in app.allWidgets():
        if isinstance(w, MessagePage):
            w.refresh_chat(force=True)
            return cd, w
    return cd, None


def s1():
    win.switch("records")
    tp = win.transfer_page
    tab("received")
    for r in tp._current_rows()[:3]:
        tp._toggle_sel(r)
    grab(win, "v493_01_records_received_sel_light.png")
    pop_menu(lambda: tp._menu_at(tp.view.visualRect(tp.view.model().index(0, 0)).center()),
             win, "v493_02_records_menu_light.png", s1b)


def s1b():
    tp = win.transfer_page
    tp.select_all()
    grab(win, "v493_03_records_received_all_light.png")
    tp.select_all()
    tab("sent")
    grab(win, "v493_04_records_sent_light.png")
    tab("failed")
    grab(win, "v493_05_records_failed_light.png")
    pop_menu(lambda: tp._menu_at(tp.view.visualRect(tp.view.model().index(0, 0)).center()),
             win, "v493_06_records_failed_menu_light.png", s1c)


def s1c():
    win.switch("settings")
    win.settings_page.switch(0)
    grab(win, "v493_07_settings_avatar_light.png")
    cd, mp = chat_widget()
    conv = be.messages._conv("web:nonexist", "iPhone 15（验收）")
    conv["messages"].extend([
        {"message_id": "m1", "kind": "file", "direction": "in", "ts": 1764633600,
         "files": [{"name": "file1.txt", "path": str(TMP / "file1.txt"), "size": 1}]},
        {"message_id": "m2", "kind": "file", "direction": "out", "ts": 1764633700,
         "files": [{"name": f"file{i}.txt", "path": str(TMP / f"file{i}.txt"), "size": i} for i in (2, 3, 4)]},
        {"message_id": "m3", "kind": "text", "direction": "in", "ts": 1764633800, "text": "收到，谢谢"},
    ])
    be.messages._persist()
    mp.refresh_chat(force=True)
    grab(cd, "v493_08_chat_dialog_light.png")
    gp = cd.mapToGlobal(QPoint(600, 300))
    pop_menu(lambda: mp._bubble_menu(conv["messages"][0], gp), cd, "v493_09_chat_menu_single_light.png",
             lambda: pop_menu(lambda: mp._bubble_menu(conv["messages"][1], gp), cd,
                              "v493_09_chat_menu_multi_light.png", s2))


def s2():
    win._chat_dlg.hide()
    win.apply_theme("dark", save=False)
    win.switch("records")
    tab("received")
    tp = win.transfer_page
    for r in tp._current_rows()[:3]:
        tp._toggle_sel(r)
    grab(win, "v493_10_records_received_sel_dark.png")
    pop_menu(lambda: tp._menu_at(tp.view.visualRect(tp.view.model().index(0, 0)).center()),
             win, "v493_11_records_menu_dark.png", s2b)


def s2b():
    tp = win.transfer_page
    tp.select_all()
    grab(win, "v493_12_records_received_all_dark.png")
    win.switch("settings")
    win.settings_page.switch(0)
    grab(win, "v493_13_settings_avatar_dark.png")
    cd, _ = chat_widget()
    grab(cd, "v493_14_chat_dialog_dark.png")
    cd.hide()
    win.close()
    print("ALL_SHOTS_DONE", flush=True)
    os._exit(0)   # be.shutdown() 会挂起；进程残留会占用 UDP 39876（V4.9.4 教训），截图完直接强退


QTimer.singleShot(2500, s1)
QTimer.singleShot(30000, app.quit)
app.exec()