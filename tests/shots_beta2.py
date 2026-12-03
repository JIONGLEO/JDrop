# -*- coding: utf-8 -*-
"""V4.10-beta2 全页面截图实测：offscreen 构建主窗口，遍历全部页面/弹窗/
关键控件状态并落 PNG，供人工与视觉复核（用户要求：测试必须全面截图实测）。"""
import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TMP = BASE / "tests" / "tmp_shots_beta2"
TMP.mkdir(exist_ok=True)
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


def shot(w, name):
    try:
        pm = w.grab()
        pm.save(str(TMP / f"{name}.png"))
        print("SHOT", name, pm.width(), "x", pm.height(), flush=True)
    except Exception as e:
        errors.append(name)
        print("FAIL", name, repr(e), flush=True)


def step(name, fn):
    try:
        fn()
        print("PASS", name, flush=True)
    except Exception as e:
        errors.append(name)
        print("FAIL", name, repr(e), flush=True)


# ---- 注入模拟数据：在线/离线设备（含头像）、消息 ----
def inject():
    # 直接写入消息存储（event 类型 message_in 不存在——Beta1 截图脚本教训）
    store = be.messages.store
    now = time.time()
    conv = store.setdefault("conversations", {}).setdefault(
        "devA", {"peer_name": "Leo苹果Mac", "unread": 1, "messages": []})
    conv["messages"] = [
        {"message_id": "m1", "text": "收到消息示例 ABC，验证方向徽标显示",
         "ts": now - 3600, "direction": "in"},
        {"message_id": "m2", "text": "发出消息示例 123，验证彩色标签可读性",
         "ts": now - 1800, "direction": "out"},
        {"message_id": "m3", "text": "收到：第二条收到消息样例",
         "ts": now - 600, "direction": "in"},
    ]
    conv2 = store.setdefault("conversations", {}).setdefault(
        "devB", {"peer_name": "张桂艳", "unread": 0, "messages": []})
    conv2["messages"] = [
        {"message_id": "m4", "text": "发出：跨设备消息验证", "ts": now - 7200,
         "direction": "out"},
    ]
    for _ in range(6):
        be.process_events()


step("注入消息", inject)

# ---- 设备行（头像缩放修复验证：行高 56 内 32px 头像） ----
from qt_pages_home import _DeviceRow
row = _DeviceRow({"id": "d1", "name": "Leo苹果Mac", "kind": "native", "online": True,
                  "avatar_id": "cat", "platform": "macos", "version": "V4.9.6",
                  "ip": "192.168.121.190"}, "light")
row.resize(560, 56)
shot(row, "devrow_avatar_light")
row2 = _DeviceRow({"id": "d2", "name": "张桂艳", "kind": "native", "online": False,
                   "avatar_id": "bear", "platform": "windows", "ip": "192.168.121.181"},
                  "light")
row2.resize(560, 56)
row2.move(0, 60)
shot(row2, "devrow_offline_light")

# ---- 页面截图 ----
win.switch("transfer")
shot(win.home_page, "page_home")
win.switch("records")
win.transfer_page.refresh()
shot(win.transfer_page, "page_records_active")
win.transfer_page.seg.set_current("messages")
win.transfer_page.refresh()
win.transfer_page.msg_dir_combo.setCurrentIndex(1)   # 收到的
win.transfer_page.refresh()
shot(win.transfer_page, "page_records_messages_dirin")
win.transfer_page.msg_dir_combo.setCurrentIndex(0)
win.transfer_page.refresh()
shot(win.transfer_page, "page_records_messages")

# 全局记录查看器（未选会话默认页）
from qt_pages_message import MessagePage
shot(win.transfer_page, "page_records_full")

win.switch("devices")
win.devices_page.refresh_all()
# 注入在线/离线手机
setattr(be.mobile, "snapshot", lambda: [
    {"id": "s1", "device_id": "d1", "name": "Leo的iPhone", "ip": "192.168.121.66",
     "platform": "iPhone", "online": True, "transferring": False, "created": time.time() - 86400,
     "last_seen": time.time()},
    {"id": "s2", "device_id": "d2", "name": "安卓手机", "ip": "192.168.121.77",
     "platform": "Android 14", "online": False, "transferring": False,
     "created": time.time() - 172800, "last_seen": time.time() - 3600}])
win.devices_page.refresh_web_devices()
shot(win.devices_page, "page_devices_web")
win.devices_page.web_fold_btn.setChecked(True)
shot(win.devices_page, "page_devices_fold_open")

# 设备详情文本
txt = win.devices_page._web_detail_text(
    {"device_id": "d1", "name": "Leo的iPhone", "ip": "192.168.121.66",
     "platform": "iPhone", "online": True, "created": time.time() - 86400,
     "last_seen": time.time()})
print("DETAIL_TEXT_OK" if "Leo的iPhone" in txt and "令牌" not in txt else "DETAIL_TEXT_FAIL",
      flush=True)

# 硬件信息网格（设置-本机信息）
be.hardware = ({"os_name": "Windows 10 Pro", "os_version": "26H2", "arch": "AMD64",
                "cpu_model": "Intel(R) Core(TM) i7-10700F", "memory_total": 16384,
                "uptime_seconds": 550000}, "1679.1 GB", "192.168.121.183")
win.settings_page.update_hardware()
win.switch("settings")
win.settings_page.switch(2)
shot(win.settings_page, "page_settings_hardware")

# 个人资料页（头像网格 + 右侧大预览）
win.settings_page.switch(0)
shot(win.settings_page, "page_settings_profile")

# 深色主题全页面
win.apply_theme("dark", save=False)
win.switch("transfer")
shot(win.home_page, "page_home_dark")
win.switch("records")
win.transfer_page.seg.set_current("messages")
win.transfer_page.refresh()
shot(win.transfer_page, "page_records_messages_dark")
win.switch("devices")
win.devices_page.refresh_all()
shot(win.devices_page, "page_devices_dark")
win.switch("settings")
shot(win.settings_page, "page_settings_hardware_dark")
win.apply_theme("light", save=False)

# 更新日志弹窗（beta2 条目渲染）
win.open_changelog()
shot(win._changelog, "dlg_changelog")
win._changelog.close()

win.close()
be.shutdown()
print("SHOTS_OK" if not errors else f"SHOTS_FAIL {errors}", flush=True)
os._exit(0 if not errors else 1)
