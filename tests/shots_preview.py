# -*- coding: utf-8 -*-
"""V4.13.1 GitHub 界面预览截图：以【原生平台】(真实字体) 构建主窗口，注入代表性
数据（在线桌面设备/手机设备/消息/更新对话框/头像网格/更新日志），抓取整窗与关键
弹窗，输出到 docs/preview/，供 README 界面预览使用。"""
import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
OUT = BASE / "docs" / "preview"
OUT.mkdir(parents=True, exist_ok=True)
ISO = BASE / "tests" / "tmp_preview_home"
ISO.mkdir(exist_ok=True)
os.environ["LOCALAPPDATA"] = str(ISO)
# 关键：不设置 offscreen，使用原生 windows 平台以获得真实中文字体渲染
os.environ.pop("QT_QPA_PLATFORM", None)
os.environ["PYTHONIOENCODING"] = "utf-8"
sys.path.insert(0, str(BASE / "src"))

from PySide6.QtWidgets import QApplication
import lan_core as core
from qt_backend import Backend, EventBridge
from qt_app import MainWindow

app = QApplication(sys.argv)
app.setFont(__import__("PySide6.QtGui", fromlist=["QFont"]).QFont("Microsoft YaHei UI", 9))
be = Backend()
bridge = EventBridge(be)
win = MainWindow(be, bridge)
win.resize(1040, 700)
win.show()

now = time.time()
errors = []


def shot(w, name):
    try:
        app.processEvents(); app.processEvents()
        pm = w.grab()
        pm.save(str(OUT / f"{name}.png"))
        print("SHOT", name, pm.width(), "x", pm.height(), flush=True)
    except Exception as e:
        errors.append(name); print("FAIL", name, repr(e), flush=True)


# ---- 注入在线桌面设备（含不同官方头像/平台/版本）----
FAKE_PEERS = [
    {"id": "p1", "name": "Leo苹果Mac", "ip": "192.168.121.190", "port": 8765,
     "version": "V4.13.1", "platform": "macOS", "avatar_id": "cat",
     "eye_color_id": "", "avatar_bg": ""},
    {"id": "p2", "name": "张桂艳", "ip": "192.168.121.181", "port": 8765,
     "version": "V4.13.1", "platform": "Windows", "avatar_id": "panda",
     "eye_color_id": "", "avatar_bg": ""},
    {"id": "p3", "name": "钟玉良", "ip": "192.168.121.195", "port": 8765,
     "version": "V4.12.0", "platform": "Windows", "avatar_id": "lion",
     "eye_color_id": "", "avatar_bg": ""},
    {"id": "p4", "name": "leo苹果mac", "ip": "192.168.121.201", "port": 8765,
     "version": "V4.13.1", "platform": "macOS", "avatar_id": "koala",
     "eye_color_id": "", "avatar_bg": ""},
]
be.discovery.snapshot = lambda: list(FAKE_PEERS)

# ---- 注入手机网页设备（在线+离线）----
be.mobile.snapshot = lambda: [
    {"id": "s1", "device_id": "w1", "name": "Leo的iPhone", "ip": "192.168.121.66",
     "platform": "iPhone", "online": True, "transferring": False,
     "created": now - 86400, "last_seen": now},
    {"id": "s2", "device_id": "w2", "name": "红米 K70", "ip": "192.168.121.77",
     "platform": "Android 14", "online": True, "transferring": False,
     "created": now - 3600, "last_seen": now},
    {"id": "s3", "device_id": "w3", "name": "华为 Mate60", "ip": "192.168.121.88",
     "platform": "HarmonyOS", "online": False, "transferring": False,
     "created": now - 172800, "last_seen": now - 3600},
]

# ---- 注入消息会话 ----
store = be.messages.store
conv = store.setdefault("conversations", {})
conv["p1"] = {"peer_name": "Leo苹果Mac", "unread": 2, "messages": [
    {"message_id": "m1", "text": "这份季度报表发你了，麻烦看下", "ts": now - 3600, "direction": "in"},
    {"message_id": "m2", "text": "收到，我这就过一遍 👍", "ts": now - 3500, "direction": "out"},
    {"message_id": "m3", "text": "第 3 页数据有个笔误，已重发", "ts": now - 600, "direction": "in"},
]}
conv["p2"] = {"peer_name": "张桂艳", "unread": 0, "messages": [
    {"message_id": "m4", "text": "设计稿源文件已传，注意查收", "ts": now - 7200, "direction": "out"},
]}

# ---- 1) 传输首页（扫码接入 + 在线设备）----
win.switch("transfer")
win.home_page.refresh()
shot(win, "01_home")

# ---- 2) 消息记录（气泡/方向）----
win.switch("records")
win.transfer_page.seg.set_current("messages", emit=True)
win.transfer_page.refresh()
shot(win, "02_messages")

# ---- 3) 设备管理（桌面 + 手机卡片）----
win.switch("devices")
win.devices_page.refresh_devices()
win.devices_page.refresh_web_devices()
shot(win, "03_devices")

# ---- 4) 应用内更新对话框 ----
try:
    from qt_update_dialog import UpdateDialog
    be.updater.latest = {"version": "V4.13.1",
                         "notes": "自动更新彻底修复（Windows 静默安装、Mac 按架构匹配）；\n"
                                  "macOS 仅 Apple Silicon，体积深度压缩至约 58MB；\n"
                                  "新增开机自动启动。",
                         "assets": {}, "html_url": "https://github.com/JIONGLEO/JDrop/releases"}
    be.updater.state = "available"
    dlg = UpdateDialog(win)
    dlg.set_theme(win.theme_name)
    dlg.refresh_state()
    dlg.resize(560, 420)
    dlg.show()
    shot(dlg, "04_update")
    dlg.close()
except Exception as e:
    print("UPDATE_DIALOG_FAIL", repr(e), flush=True); errors.append("04_update")

# ---- 5) 设置·个人资料（头像网格）----
win.switch("settings")
win.settings_page.switch(0)
shot(win, "05_settings_profile")

# ---- 6) 更新日志弹窗 ----
try:
    win.open_changelog()
    win._changelog.resize(720, 560)
    win._changelog.show()
    shot(win._changelog, "06_changelog")
    win._changelog.close()
except Exception as e:
    print("CHANGELOG_FAIL", repr(e), flush=True); errors.append("06_changelog")

win.close()
be.shutdown()
print("PREVIEW_OK" if not errors else f"PREVIEW_FAIL {errors}", flush=True)
os._exit(0 if not errors else 1)
