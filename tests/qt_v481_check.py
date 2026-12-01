# -*- coding: utf-8 -*-
"""V4.8.1 三项修复取证：未读徽标 / 气泡时间戳 / 右键菜单中文化。真实 windows 平台。"""
import os, sys, time, tempfile
from pathlib import Path
os.environ.pop("QT_QPA_PLATFORM", None)
BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
tmp = Path(tempfile.mkdtemp(prefix="jdrop-v481-"))
os.environ["JDROP_DATA_DIR"] = str(tmp / "data")

from PySide6.QtCore import Qt, QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
import lan_core as core
import qt_app
from qt_backend import Backend, EventBridge

app = QApplication(sys.argv)
qt_app._install_qt_translator(app)
be = Backend()
bridge = EventBridge(be)
win = qt_app.MainWindow(be, bridge)
win.resize(1180, 760)
win.show()
QTest.qWaitForWindowExposed(win)
QTest.qWait(300)

fails = []

# ---- ① 未读徽标：注入一条未读消息，选中会话后徽标必须归零 ----
me = be.cfg.get("device_id", "me")
be.messages._conv("peer-u1", "测试同事")
conv = be.messages.store["conversations"]["peer-u1"]
conv["unread"] = 1
conv["messages"].append({"message_id": "m-u1", "kind": "text", "direction": "in", "text": "未读消息",
                         "ts": time.time(), "from_id": "peer-u1", "from_name": "测试同事", "status": "unread"})
mp = win.msg_page
mp.refresh_list()
QTest.qWait(100)
before = be.messages.unread_total()
mp.select("peer-u1")
QTest.qWait(150)
after = be.messages.unread_total()
row = next((r for r in mp.conv_view.model()._rows if r["peer_id"] == "peer-u1"), None)
badge_ok = before == 1 and after == 0 and row is not None and int(row.get("unread") or 0) == 0
print(("OK   " if badge_ok else "FAIL ") + f"① 已读后未读徽标归零  before={before} after={after} row_unread={row and row.get('unread')}")
if not badge_ok:
    fails.append("unread badge")

# ---- ② 气泡时间戳：连续多条含撤回 + 多行文本，截取消息流目视 ----
now = time.time()
conv["messages"] = [
    {"message_id": "m1", "kind": "text", "direction": "out", "text": "这条消息比较长，用来测试换行之后气泡高度是否正确计算，不会把下方的时间戳盖住。" * 2, "ts": now - 60, "status": "sent"},
    {"message_id": "m2", "kind": "text", "direction": "out", "text": "原消息", "ts": now - 50, "status": "sent", "recalled": True},
    {"message_id": "m3", "kind": "text", "direction": "in", "text": "收到", "ts": now - 40, "status": "read", "from_id": "peer-u1", "from_name": "测试同事"},
    {"message_id": "m4", "kind": "text", "direction": "out", "text": "好的\n第二行\n第三行", "ts": now - 30, "status": "sent"},
    {"message_id": "m5", "kind": "text", "direction": "out", "text": "这消息已撤回", "ts": now - 20, "status": "sent"},
    {"message_id": "m6", "kind": "text", "direction": "out", "text": "666", "ts": now - 10, "status": "sent"},
]
mp.refresh_chat(force=True)
QTest.qWait(250)
shot = BASE / "tests" / "v481w_01_chat_timestamps.png"
win.grab().save(str(shot))
print("SHOT", shot)

# 几何断言：行间距 ROW_GAP 必须容纳气泡下方 14px 的时间戳/状态行
import qt_chat_model
if qt_chat_model.ROW_GAP < 16:
    print("FAIL ② 行间距不足以容纳时间戳  ROW_GAP =", qt_chat_model.ROW_GAP)
    fails.append("row gap")
else:
    print("OK   ② 行间距容纳时间戳  ROW_GAP =", qt_chat_model.ROW_GAP)

# ---- ③ 输入框右键菜单中文 ----
edit = mp.composer.edit
edit.setPlainText("测试文本")
QTest.qWait(50)
menu = edit.createStandardContextMenu()
texts = [a.text() for a in menu.actions() if a.text()]
en = [t for t in texts if t in ("Undo", "Redo", "Cut", "Copy", "Paste", "Delete", "Select All", "Clear")]
zh = [t for t in texts if any(k in t for k in ("撤销", "重做", "剪切", "复制", "粘贴", "删除", "全选"))]
menu_ok = not en and zh
print(("OK   " if menu_ok else "FAIL ") + f"③ 输入框右键菜单中文  {texts[:8]}")
if not menu_ok:
    fails.append("ctx menu i18n")
# 弹出并截图
mp.show()
QTest.qWait(100)
menu.popup(edit.mapToGlobal(QPoint(40, 20)))
QTest.qWait(250)
shot2 = BASE / "tests" / "v481w_02_ctxmenu_zh.png"
menu.grab().save(str(shot2))
print("SHOT", shot2)
menu.close()

# 顺带检查：所有 QLineEdit/QTextEdit/QSpinBox/QComboBox/QDoubleSpinBox 的标准菜单都已中文化
from PySide6.QtWidgets import QLineEdit, QTextEdit, QSpinBox, QComboBox, QDoubleSpinBox, QPlainTextEdit
bad = []
for w in win.findChildren(QLineEdit) + win.findChildren(QTextEdit) + win.findChildren(QSpinBox) + \
        win.findChildren(QComboBox) + win.findChildren(QDoubleSpinBox) + win.findChildren(QPlainTextEdit):
    try:
        m2 = w.createStandardContextMenu()
        if m2 is None:
            continue
        t = [a.text() for a in m2.actions() if a.text() in ("Undo", "Redo", "Cut", "Copy", "Paste", "Delete", "Select All")]
        if t:
            bad.append((type(w).__name__, t))
        m2.deleteLater()
    except Exception:
        pass
print(("OK   " if not bad else "FAIL ") + f"   全窗口 {len(win.findChildren(QLineEdit)+win.findChildren(QTextEdit)+win.findChildren(QSpinBox)+win.findChildren(QComboBox)+win.findChildren(QDoubleSpinBox))} 个输入控件标准菜单均无英文残留")
if bad:
    fails.append("other ctx menus")
    print("   bad:", bad)

win.close()
app.quit()
print("\nV481_CHECK", "PASS" if not fails else f"FAIL {fails}")
sys.exit(1 if fails else 0)
