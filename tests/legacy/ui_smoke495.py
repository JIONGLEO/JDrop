# -*- coding: utf-8 -*-
"""V4.9.5 UI 冒烟：offscreen 构建主窗口/四页/对话弹窗，刷新路径与主题切换不抛异常。"""
import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TMP = BASE / "tests" / "tmp_uismoke495"
os.environ["LOCALAPPDATA"] = str(TMP)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["PYTHONIOENCODING"] = "utf-8"
sys.path.insert(0, str(BASE / "src"))

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer
import lan_core as core
from qt_backend import Backend, EventBridge
from qt_app import MainWindow

app = QApplication(sys.argv)
be = Backend()
bridge = EventBridge(be)
win = MainWindow(be, bridge)
win.show()

errors = []


def step(name, fn):
    try:
        fn()
        print("PASS", name, flush=True)
    except Exception as e:
        errors.append(name)
        print("FAIL", name, repr(e), flush=True)


step("首页刷新", lambda: win.home_page.refresh())
step("记录页刷新", lambda: win.transfer_page.refresh())
step("设置页刷新", lambda: win.settings_page.refresh_devices())
step("消息列表刷新", lambda: win.msg_page.refresh_list())
step("对话弹窗打开", lambda: win.goto_chat("peerX"))
step("对话刷新", lambda: win.msg_page.refresh_chat())
step("深色主题", lambda: win.apply_theme("dark", save=False))
step("浅色主题", lambda: win.apply_theme("light", save=False))


def inject():
    be.event_queue.put({"type": "incoming_start", "key": "k1", "task_id": "t1",
                        "peer_id": "peerX", "peer": "X", "name": "a.bin",
                        "file_id": "f1", "size": 100, "offset": 0})
    be.event_queue.put({"type": "incoming_progress", "key": "k1", "speed": 10,
                        "file_id": "f1", "done_bytes": 50, "total_bytes": 100,
                        "t": time.time()})
    be.event_queue.put({"type": "incoming_end", "key": "k1", "ok": False})
    be.event_queue.put({"type": "request_in", "from_id": "peerX", "from_name": "X",
                        "task_id": "t9", "files": [{"name": "b.bin", "size": 10}],
                        "message": ""})
    for _ in range(10):
        be.process_events()
    win.home_page.refresh_active()
    win.home_page.refresh_requests()
    win.transfer_page.refresh()
    win.msg_page.refresh_chat()


step("事件泵+失败接收+请求卡片", inject)
step("首页卡片签名增量", lambda: (win.home_page.refresh_active(),
                                 win.home_page.refresh_active()))
step("记录页四页签", lambda: [win.transfer_page.seg.set_current(k) or
                             win.transfer_page.refresh()
                             for k in ("active", "received", "sent", "failed")])

win.close()
be.shutdown()
print("UI_SMOKE_OK" if not errors else f"UI_SMOKE_FAIL {errors}", flush=True)
os._exit(0 if not errors else 1)