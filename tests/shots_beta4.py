# -*- coding: utf-8 -*-
"""V4.10-beta4 全页面截图实测：分区标题条/在线历史卡片/接收设置互信开关/下拉/深色。"""
import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TMP = BASE / "tests" / "tmp_shots_beta4"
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


now = time.time()
# 设备页：注入在线+历史手机，验证分区标题条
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
step("在线分区标题存在", lambda: (
    win.devices_page.web_online_hdr._title.text() == "在线设备"
    or (_ for _ in ()).throw(AssertionError("在线标题错"))))
step("历史分区标题存在", lambda: (
    win.devices_page.web_hist_hdr._title.text() == "历史离线设备"
    or (_ for _ in ()).throw(AssertionError("历史标题错"))))
step("历史默认折叠", lambda: (
    not win.devices_page._hist_expanded
    or (_ for _ in ()).throw(AssertionError("默认未折叠"))))
shot(win.devices_page, "devices_collapsed")
win.devices_page._toggle_web_fold()
step("展开后历史可见", lambda: (
    win.devices_page._hist_expanded
    or (_ for _ in ()).throw(AssertionError("展开失败"))))
shot(win.devices_page, "devices_expanded")

# 接收设置页：局域网自动互信开关
win.switch("settings")
win.settings_page.switch(1)   # 接收与传输
step("自动互信开关默认开", lambda: (
    win.settings_page.auto_trust_sw.isChecked()
    or (_ for _ in ()).throw(AssertionError("默认未开"))))
shot(win.settings_page, "settings_receive")

# 首页 + 记录页
win.switch("transfer")
shot(win.home_page, "page_home")
win.switch("records")
win.transfer_page.seg.set_current("messages", emit=True)
win.transfer_page.refresh()
shot(win.transfer_page, "page_records_messages")

# 深色
win.apply_theme("dark", save=False)
win.switch("devices")
win.devices_page.refresh_all()
shot(win.devices_page, "devices_expanded_dark")
win.switch("settings")
win.settings_page.switch(1)
shot(win.settings_page, "settings_receive_dark")
win.apply_theme("light", save=False)

win.close()
be.shutdown()
print("SHOTS_OK" if not errors else f"SHOTS_FAIL {errors}", flush=True)
os._exit(0 if not errors else 1)
