# -*- coding: utf-8 -*-
"""V4.10 正式版全页面截图实测：重点下拉框（主题/方向/地址）+ 设备页分区 + 深色。"""
import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TMP = BASE / "tests" / "tmp_shots_v410"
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


# 设置-外观（主题下拉"跟随系统"）
win.switch("settings")
win.settings_page.switch(5)   # 外观与常规
shot(win.settings_page, "settings_appearance_theme_combo")

# 记录页消息筛选（"全部方向"下拉）
win.switch("records")
win.transfer_page.seg.set_current("messages", emit=True)
win.transfer_page.refresh()
shot(win.transfer_page, "records_messages_filter_combo")

# 设备页分区标题条
now = time.time()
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
win.devices_page._toggle_web_fold()
shot(win.devices_page, "devices_section_headers")

# 首页地址下拉（多网卡可选）
shot(win.home_page, "page_home")

# 深色下拉
win.apply_theme("dark", save=False)
win.switch("settings")
win.settings_page.switch(5)
shot(win.settings_page, "settings_appearance_dark")
win.switch("records")
win.transfer_page.refresh()
shot(win.transfer_page, "records_messages_dark")
win.apply_theme("light", save=False)

# 像素级下拉遮挡检测（真实主题 combo）
def _combo_overlap_check():
    from PySide6.QtWidgets import QComboBox
    target = None
    for c in win.settings_page.findChildren(QComboBox):
        if c.count() >= 1 and "跟随" in (c.itemText(0) or ""):
            target = c
            break
    if target is None:
        print("NOTE 未找到主题下拉，跳过像素检测", flush=True)
        return
    target.resize(max(target.width(), 150), 38)
    img = target.grab().toImage()
    w = img.width()
    tr = -1
    for x in range(0, w - 28):
        if sum(1 for y in range(6, img.height()-6)
               if (img.pixel(x, y) >> 16 & 255) < 170) >= 3:
            tr = x
    zone = w - 40
    print("THEME_COMBO width", w, "text_right", tr, "zone", zone,
          "OVERLAP" if tr >= zone else "CLEAR", flush=True)
    if tr >= zone:
        errors.append("theme_combo_overlap")

step("主题下拉无遮挡", _combo_overlap_check)

win.close()
be.shutdown()
print("SHOTS_OK" if not errors else f"SHOTS_FAIL {errors}", flush=True)
os._exit(0 if not errors else 1)
