# -*- coding: utf-8 -*-
"""V4.10-beta3 全页面截图实测：筛选行/消息卡片/设备页卡片/操作条/深色。"""
import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TMP = BASE / "tests" / "tmp_shots_beta3"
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


# 消息数据
store = be.messages.store
now = time.time()
conv = store.setdefault("conversations", {}).setdefault(
    "devA", {"peer_name": "Leo苹果Mac", "unread": 1, "messages": []})
conv["messages"] = [
    {"message_id": "m1", "text": "收到消息示例：验证彩色徽标与删除菜单",
     "ts": now - 3600, "direction": "in"},
    {"message_id": "m2", "text": "发出消息示例：验证方向识别清晰度",
     "ts": now - 1800, "direction": "out"},
]

# 记录页消息 tab（筛选行可见性验证）
win.switch("records")
win.transfer_page.seg.set_current("messages", emit=True)   # 模拟用户点击（触发 switch）
win.transfer_page.refresh()
step("筛选行随消息页签可见", lambda: (
    True if win.transfer_page.filter_bar.isVisibleTo(win.transfer_page)
    else (_ for _ in ()).throw(AssertionError("filter_bar 未显示"))))
shot(win.transfer_page, "records_messages_filterbar")

# 设备页卡片
win.switch("devices")
setattr(be.mobile, "snapshot", lambda: [
    {"id": "s1", "device_id": "d1", "name": "Leo的iPhone", "ip": "192.168.121.66",
     "platform": "iPhone", "online": True, "transferring": False,
     "created": now - 86400, "last_seen": now},
    {"id": "s2", "device_id": "d2", "name": "红米手机", "ip": "192.168.121.199",
     "platform": "Android 14", "online": False, "transferring": False,
     "created": now - 172800, "last_seen": now - 3600}])
be.mobile.registry.devices = {}
win.devices_page.refresh_all()
step("在线卡片生成", lambda: (
    True if win.devices_page.web_lay.count() >= 1 else (_ for _ in ()).throw(
        AssertionError("在线卡片未生成"))))
step("离线卡片生成", lambda: (
    True if win.devices_page.web_hist_lay.count() >= 1 else (_ for _ in ()).throw(
        AssertionError("离线卡片未生成"))))
shot(win.devices_page, "devices_cards_collapsed")
win.devices_page.web_fold_btn.setChecked(True)
shot(win.devices_page, "devices_cards_expanded")

# member_view 高度自适应
step("member_view 无内滚动", lambda: (
    True if not win.devices_page.member_view.verticalScrollBar().isVisible()
    else (_ for _ in ()).throw(AssertionError("内滚动条仍在"))))

# 删除消息 API（不弹窗路径：直接函数级验证）
step("消息删除函数存在", lambda: (
    hasattr(win.transfer_page, "_delete_messages")
    and hasattr(win.transfer_page, "_clear_all_messages")
    or (_ for _ in ()).throw(AssertionError("删除 API 缺失"))))

# 深色
win.apply_theme("dark", save=False)
win.switch("records")
win.transfer_page.refresh()
shot(win.transfer_page, "records_messages_dark")
win.switch("devices")
win.devices_page.refresh_all()
shot(win.devices_page, "devices_cards_dark")
win.apply_theme("light", save=False)

win.close()
be.shutdown()
print("SHOTS_OK" if not errors else f"SHOTS_FAIL {errors}", flush=True)
os._exit(0 if not errors else 1)
