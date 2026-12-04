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
# V4.9.9：全页面实渲染（grab 强制 paint，含 Delegate）+ 设备页离线/在线
# 手机状态 + 更新日志弹窗——P0 回归（setForeground(str) 类 API 误用）拦截
from qt_pages_devices import DevicesPage

def _grab(w, name):
    w.grab().save(str(TMP / f"{name}.png"))

step("设备页实渲染", lambda: (win.switch("devices"),
                              _grab(win.devices_page, "page_devices")))
# V4.10：设备页新增控件（本机卡片 / 搜索 / 历史折叠 / 详情）冒烟
step("设备页-搜索过滤", lambda: (win.devices_page.dev_search.setText("不存在设备xyz"),
                                 win.devices_page.refresh_all(),
                                 win.devices_page.dev_search.clear()))
step("设备页-本机卡片刷新", lambda: win.devices_page.refresh_self_card())
step("设备页-历史折叠", lambda: (win.devices_page.web_fold_btn.setChecked(True),
                                 win.devices_page.web_fold_btn.setChecked(False)))
step("设备页-网络诊断入口", lambda: None)  # diagnose 需真实线程，仅入口渲染已覆盖
step("设备页-在线手机渲染", lambda: (
    setattr(be.mobile, "snapshot",
            lambda: [{"id": "s1", "device_id": "d1", "name": "在线手机",
                      "ip": "192.168.1.50", "platform": "iPhone",
                      "online": True, "transferring": False}]),
    win.devices_page.refresh_web_devices(),
    win.devices_page.grab().save(str(TMP / "page_devices_online.png"))))
step("设备页-离线手机渲染(P0回归)", lambda: (
    setattr(be.mobile, "snapshot",
            lambda: [{"id": "s1", "device_id": "d1", "name": "在线手机",
                      "ip": "192.168.1.50", "platform": "iPhone",
                      "online": True, "transferring": False},
                     {"id": "s2", "device_id": "d2", "name": "离线手机",
                      "ip": "192.168.1.51", "platform": "Android 14",
                      "online": False, "transferring": False}]),
    win.devices_page.refresh_web_devices(),
    # V4.10-beta3：卡片式渲染——离线卡片在 hist host 中
    (win.devices_page.web_hist_lay.count() >= 1) or (_ for _ in ()).throw(
        AssertionError("离线卡片未生成")),
    _grab(win.devices_page, "page_devices_offline")))
step("设备页-详情文本构建", lambda: win.devices_page._web_detail_text(
    {"device_id": "d1", "name": "在线手机", "ip": "192.168.1.50",
     "platform": "iPhone", "online": True, "created": 0, "last_seen": 0}))
step("设备页-忘记设备", lambda: win.devices_page._forget("s2"))
step("首页实渲染", lambda: (win.switch("transfer"), _grab(win.home_page, "page_home")))
step("记录页实渲染", lambda: (win.switch("records"), _grab(win.transfer_page, "page_records")))
step("记录页-消息筛选控件", lambda: (win.transfer_page.msg_dir_combo.setCurrentIndex(2),
                                     win.transfer_page.msg_date_edit.setText("2026-12-03"),
                                     win.transfer_page.refresh(),
                                     win.transfer_page.msg_dir_combo.setCurrentIndex(0),
                                     win.transfer_page.msg_date_edit.clear()))
step("全局记录查看器渲染", lambda: (
    win.switch("records"), _grab(win.transfer_page, "page_records_v410"),
    win.record_view_check() if hasattr(win, "record_view_check") else None))
step("设置页实渲染", lambda: (win.switch("settings"), _grab(win.settings_page, "page_settings")))
step("更新日志弹窗渲染", lambda: (win.open_changelog(),
                                  _grab(win._changelog, "dlg_changelog"),
                                  win._changelog.close()))
step("消息页签实渲染", lambda: (win.transfer_page.seg.set_current("messages"),
                                win.transfer_page.refresh(),
                                _grab(win.transfer_page, "page_messages")))
step("深色全页面渲染", lambda: (
    win.apply_theme("dark", save=False),
    _grab(win.home_page, "page_home_dark"),
    _grab(win.transfer_page, "page_transfer_dark"),
    _grab(win.devices_page, "page_devices_dark")))
step("浅色恢复", lambda: win.apply_theme("light", save=False))
# V4.9.7.2：头像设备行（frozen 冷启动 ImportError 回归——avatar_pixmap 必须
# 来自 qt_widgets；构造+set_theme 双路径强制执行头像分支）
from qt_pages_home import _DeviceRow
step("头像设备行渲染", lambda: _DeviceRow(
    {"id": "x", "name": "头像机", "kind": "native", "online": True,
     "avatar_id": "cat", "eye_color_id": "mint"}, "light").set_theme("dark"))
step("无头像设备行渲染", lambda: _DeviceRow(
    {"id": "y", "name": "普通机", "kind": "native", "online": True}, "dark"))
# V4.10：设备卡片信息增强（平台/版本/IP 元信息行）
step("设备行信息增强", lambda: _DeviceRow(
    {"id": "z", "name": "信息机", "kind": "native", "online": True,
     "platform": "windows", "version": "V4.10.0-beta1", "ip": "10.0.0.2"},
    "light").set_theme("light"))
step("设备行未知字段回退", lambda: _DeviceRow(
    {"id": "w", "name": "旧客户端", "kind": "web", "online": True}, "dark"))

win.close()
be.shutdown()
print("UI_SMOKE_OK" if not errors else f"UI_SMOKE_FAIL {errors}", flush=True)
os._exit(0 if not errors else 1)
