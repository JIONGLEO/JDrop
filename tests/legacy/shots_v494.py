# -*- coding: utf-8 -*-
"""V4.9.4 截图目视：①正在传输行（进度条独占行 + 速度/ETA）②已发送/失败记录含失败/取消 pill
③对话文件气泡 7 种状态（发送中/暂停/已读/已送达/失败/取消/待领取）；浅色+深色。
offscreen + WA_DontShowOnScreen 进程内 grab，隔离 LOCALAPPDATA。"""
import os
import sys
import shutil
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
TMP = Path(__file__).parent / "tmp_shots494"
shutil.rmtree(TMP, ignore_errors=True)
TMP.mkdir(parents=True, exist_ok=True)
os.environ["LOCALAPPDATA"] = str(TMP)

from PySide6.QtWidgets import QApplication, QAbstractItemView
from PySide6.QtCore import QTimer, Qt, QEvent, QPoint

import lan_core as core
from qt_backend import Backend, EventBridge
from qt_app import MainWindow
import qt_dialogs
qt_dialogs.confirm = lambda *a, **k: True

OUT = Path(__file__).parent
app = QApplication(sys.argv)
# offscreen 平台不会自动枚举系统字体，显式加载雅黑，否则中文全是方块
from PySide6.QtGui import QFontDatabase
for _f in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf", "seguiemj.ttf"):
    _p = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / _f
    if _p.exists():
        QFontDatabase.addApplicationFont(str(_p))
be = Backend()
bridge = EventBridge(be)
win = MainWindow(be, bridge)
win.setAttribute(Qt.WA_DontShowOnScreen, True)
win.resize(1280, 800)
win.show()

GB = 1024 ** 3
# ---------- 用户场景：ZSJ，13.6GB 多文件传输中 ----------
be.tasks.tasks["t_act"] = {
    "task_id": "t_act", "status": "传输中", "direction": "send", "target_name": "ZSJ", "time": "2026-12-02 09:03",
    "files": [{"name": f"素材_{i:02d}.mp4", "size": int(1.2 * GB), "done_bytes": int(1.2 * GB) if i < 9 else int(0.3 * GB),
               "status": "已完成" if i < 9 else "传输中", "speed": 96 * 1024 * 1024 if i == 9 else 0} for i in range(12)],
}
be.tasks.tasks["t_act2"] = {
    "task_id": "t_act2", "status": "已暂停", "direction": "receive", "target_name": "梁会苗", "time": "2026-12-02 09:10",
    "files": [{"name": "家庭聚会录像.mov", "size": int(2.3 * GB), "done_bytes": int(0.9 * GB), "status": "已暂停"}],
}
be.tasks.tasks["t_act3"] = {
    "task_id": "t_act3", "status": "排队", "direction": "send", "target_name": "钟玉良", "time": "2026-12-02 09:12",
    "files": [{"name": "报价单.xlsx", "size": 2_400_000, "done_bytes": 0, "status": "排队"}],
}
be.tasks._persist()

sent = [
    {"id": "s1", "name": "季度报告.pdf", "status": "已送达", "target_name": "ZSJ", "time": "2026-12-02 09:03", "size": 2048 * 1024, "task_id": "t1"},
    {"id": "s2", "name": "产品照片_01.jpg", "status": "发送失败", "target_name": "ZSJ", "time": "2026-12-02 09:03", "size": 3_000_000,
     "task_id": "t2", "fail_reason": "目标设备离线或连接中断"},
    {"id": "s3", "name": "会议录音.mp3", "status": "已取消", "target_name": "钟玉良", "time": "2026-12-02 08:50", "size": 48_000_000, "task_id": "t3"},
]
core.save_json_atomic(core.SENT_RECORDS_PATH, sent)
# V4.9.4 角标：2 条未读接收记录 + 1 条未读消息 → 记录导航应显示 3，传输导航无角标
core.save_json_atomic(core.RECV_RECORDS_PATH, {
    "r1": {"from": "ZSJ", "name": "设计稿.fig", "path": "", "size": 1, "time": "2026-12-02 09:20", "unread": True},
    "r2": {"from": "ZSJ", "name": "合同扫描件.pdf", "path": "", "size": 1, "time": "2026-12-02 09:21", "unread": True},
    "r3": {"from": "LHM", "name": "已打开.xlsx", "path": "", "size": 1, "time": "2026-12-02 09:00", "unread": False},
})
_c = be.messages._conv("web:x", "LHM")
_c["messages"].append({"message_id": "mx", "direction": "in", "from_name": "LHM", "from_id": "x", "to_id": "y",
                       "text": "在吗", "ts": 1764633600, "status": "delivered"})
_c["unread"] = 1
be.messages._persist()
# V4.9.4 网关信任：注入待确认请求，传输首页应出现常驻卡片；提醒只发一次
be.federation.pending_offer["gwtest0001"] = {"secret": "s", "fp": "f", "name": "Leo-JC"}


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


def chat_widget():
    win.goto_chat("web:nonexist")
    cd = win._chat_dlg
    cd.setAttribute(Qt.WA_DontShowOnScreen, True)
    cd.resize(760, 720)
    cd.show()
    flush()
    from qt_pages_message import MessagePage
    for w in app.allWidgets():
        if isinstance(w, MessagePage):
            w.refresh_chat(force=True)
            return cd, w
    return cd, None


F = [{"name": f"素材_{i:02d}.mp4", "size": int(1.2 * GB)} for i in range(10)]


def s1():
    win.switch("transfer")
    win._ask_gw_trust()
    flush()
    win.switch("transfer")
    flush()
    grab(win, "v494_00_home_gwtrust_light.png")
    n1 = len(win._gwtrust_seen)
    win._ask_gw_trust(); win._ask_gw_trust()
    print("GWTRUST seen after 3 rounds =", len(win._gwtrust_seen), "(expect 1) ->", "OK" if len(win._gwtrust_seen) == 1 else "MISMATCH", flush=True)
    win.switch("records")
    win._refresh_badges()
    flush()
    rec_b, tr_b = win.nav_btns["records"]._badge, win.nav_btns["transfer"]._badge
    print(f"BADGE records={rec_b} transfer={tr_b} expect records=3 transfer=0 ->", "OK" if (rec_b, tr_b) == (3, 0) else "MISMATCH", flush=True)
    tab("active")
    grab(win, "v494_01_active_light.png")
    tp = win.transfer_page
    tp.seg.set_current("sent", emit=True)
    grab(win, "v494_02_sent_status_light.png")
    s1b()


def s1b():
    cd, mp = chat_widget()
    conv = be.messages._conv("web:nonexist", "ZSJ")
    now = 1764633600
    conv["messages"].extend([
        {"message_id": "m0", "kind": "text", "direction": "in", "ts": now, "text": "把素材发我一下"},
        {"message_id": "m1", "kind": "file", "direction": "out", "ts": now + 60, "files": F[:3],
         "status": "failed", "total": sum(f["size"] for f in F[:3]), "done": int(2.4 * GB),
         "fail_reason": "目标设备离线或连接中断", "receipt": ""},
        {"message_id": "m2", "kind": "file", "direction": "out", "ts": now + 120, "files": F, "status": "sending",
         "total": sum(f["size"] for f in F), "done": int(7.3 * GB)},
        {"message_id": "m3", "kind": "file", "direction": "out", "ts": now + 180, "files": F[:2], "status": "paused",
         "total": sum(f["size"] for f in F[:2]), "done": int(0.6 * GB)},
        {"message_id": "m4", "kind": "file", "direction": "out", "ts": now + 240, "files": F[:1], "status": "done",
         "total": F[0]["size"], "done": F[0]["size"], "receipt": "read"},
        {"message_id": "m5", "kind": "file", "direction": "out", "ts": now + 300, "files": F[:1], "status": "done",
         "total": F[0]["size"], "done": F[0]["size"], "receipt": "delivered"},
        {"message_id": "m6", "kind": "file", "direction": "out", "ts": now + 360, "files": F[:1], "status": "cancelled",
         "total": F[0]["size"], "done": 0},
        {"message_id": "m7", "kind": "file", "direction": "out", "ts": now + 420, "files": F[:1], "status": "rejected",
         "total": F[0]["size"], "done": 0},
        {"message_id": "m8", "kind": "file", "direction": "out", "ts": now + 480, "files": F[:1], "status": "pending",
         "total": F[0]["size"], "done": 0},
        {"message_id": "m9", "kind": "text", "direction": "out", "ts": now + 540, "text": "好了，发完了", "receipt": "read"},
    ])
    be.messages._persist()
    mp.refresh_chat(force=True)
    flush()
    # 滚到底
    for w in app.allWidgets():
        if isinstance(w, QAbstractItemView) and w.model() and w.model().rowCount() > 5:
            w.scrollToBottom()
    flush()
    grab(cd, "v494_03_chat_states_light.png")
    for w in app.allWidgets():
        if isinstance(w, QAbstractItemView) and w.model() and w.model().rowCount() > 5:
            w.scrollToTop()
    grab(cd, "v494_03b_chat_sending_failed_light.png")
    s2(cd)


def s2(cd):
    cd.hide()
    win.apply_theme("dark", save=False)
    win.switch("records")
    tab("active")
    grab(win, "v494_04_active_dark.png")
    tab("sent")
    grab(win, "v494_05_sent_status_dark.png")
    cd2, mp2 = chat_widget()
    for w in app.allWidgets():
        if isinstance(w, QAbstractItemView) and w.model() and w.model().rowCount() > 5:
            w.scrollToBottom()
    grab(cd2, "v494_06_chat_states_dark.png")
    for w in app.allWidgets():
        if isinstance(w, QAbstractItemView) and w.model() and w.model().rowCount() > 5:
            w.scrollToTop()
    grab(cd2, "v494_06b_chat_sending_failed_dark.png")
    cd2.hide()
    win.close()
    # V4.9.4 教训：be.shutdown() 会 join 不结束后台线程而永久挂起，进程残留占住 UDP 39876，
    # 导致正式版绑不上发现端口、看不到局域网设备。截图脚本一律直接强退，不走 shutdown。
    print("ALL_SHOTS_DONE", flush=True)
    os._exit(0)


QTimer.singleShot(100, s1)
try:
    app.exec()
finally:
    sys.stdout.flush()
    os._exit(0)
