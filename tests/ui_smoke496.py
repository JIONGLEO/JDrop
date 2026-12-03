# -*- coding: utf-8 -*-
"""V4.9.6 UI 冒烟：offscreen 构建主窗口，传输为主的新交互（对话弹窗已删、
消息入记录页、文件备注输入、撤回入口）刷新路径与主题切换不抛异常。"""
import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TMP = BASE / "tests" / "tmp_uismoke496"
os.environ["LOCALAPPDATA"] = str(TMP)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["PYTHONIOENCODING"] = "utf-8"
sys.path.insert(0, str(BASE / "src"))

from PySide6.QtWidgets import QApplication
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
step("无对话弹窗（V4.9.6 删除）",
     lambda: (_ for _ in ()).throw(AssertionError("残留"))
     if getattr(win, "_chat_dlg", None) is not None or hasattr(win, "goto_chat")
     else None)
step("消息页签存在", lambda: win.transfer_page.seg.set_current("messages"))
step("消息页签渲染", lambda: (win.transfer_page.seg.set_current("messages"),
                              win.transfer_page.refresh()))
step("文件备注输入框存在", lambda: win.home_page.note_input.setText("测试备注"))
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


step("事件泵+失败接收+请求卡片", inject)
step("首页卡片签名增量", lambda: (win.home_page.refresh_active(),
                                 win.home_page.refresh_active()))
step("记录页五页签", lambda: [win.transfer_page.seg.set_current(k) or
                              win.transfer_page.refresh()
                              for k in ("active", "received", "sent", "failed",
                                        "messages")])
step("双击设备直达记录页", lambda: (win.goto_records(peer_name="X"),
                                   win.transfer_page.set_peer_filter(None)))
# V4.9.7.2：头像设备行（frozen 冷启动 ImportError 回归——avatar_pixmap 必须
# 来自 qt_widgets；构造+set_theme 双路径强制执行头像分支）
from qt_pages_home import _DeviceRow
step("头像设备行渲染", lambda: _DeviceRow(
    {"id": "x", "name": "头像机", "kind": "native", "online": True,
     "avatar_id": "cat", "eye_color_id": "mint"}, "light").set_theme("dark"))
step("无头像设备行渲染", lambda: _DeviceRow(
    {"id": "y", "name": "普通机", "kind": "native", "online": True}, "dark"))

win.close()
be.shutdown()
print("UI_SMOKE_OK" if not errors else f"UI_SMOKE_FAIL {errors}", flush=True)
os._exit(0 if not errors else 1)
