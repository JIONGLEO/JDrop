# -*- coding: utf-8 -*-
"""V4.8.2 附件托盘 + 撤回 UI 验证（真实平台截图）。"""
import os, sys, time, tempfile
from pathlib import Path
os.environ.pop("QT_QPA_PLATFORM", None)
BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE / "src"))
tmp = Path(tempfile.mkdtemp(prefix="jdrop-v482-"))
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
mp = win.msg_page

# 准备会话 + 消息
me = be.cfg["device_id"]
be.messages._conv("peer-u1", "测试同事")
conv = be.messages.store["conversations"]["peer-u1"]
now = time.time()
conv["messages"] = [
    {"message_id": "m1", "kind": "text", "direction": "out", "text": "这条可以撤回", "ts": now, "status": "sent",
     "from_id": me, "to_id": "peer-u1", "recalled": False},
    {"message_id": "m2", "kind": "text", "direction": "out", "text": "这条超过 2 分钟", "ts": now - 300, "status": "sent",
     "from_id": me, "to_id": "peer-u1", "recalled": False},
    {"message_id": "m3", "kind": "text", "direction": "in", "text": "对方的消息", "ts": now - 5, "status": "read",
     "from_id": "peer-u1", "from_name": "测试同事", "recalled": False},
]
mp.select("peer-u1")
QTest.qWait(200)

# ---- T1 撤回：成功路径（对方不在线 → OK_OFFLINE） ----
mp.recall("m1")
QTest.qWait(150)
m1 = be.messages.find_message("m1")[1]
print(("OK   " if m1.get("recalled") else "FAIL ") + f"T1 撤回成功  recalled={m1.get('recalled')}")
if not m1.get("recalled"):
    fails.append("T1")

# ---- T2 撤回：超时路径，不得标记 ----
mp.recall("m2")
QTest.qWait(150)
m2 = be.messages.find_message("m2")[1]
print(("OK   " if not m2.get("recalled") else "FAIL ") + f"T2 超时撤回被拒且未标记  recalled={m2.get('recalled')}")
if m2.get("recalled"):
    fails.append("T2")

# ---- T3 附件托盘 ----
tdir = tmp / "attach"
tdir.mkdir()
(tdir / "季度汇报.pdf").write_bytes(os.urandom(2_400_000))
(tdir / "产品截图.png").write_bytes(os.urandom(300_000))
(tdir / "素材").mkdir()
(tdir / "素材" / "a.txt").write_bytes(b"x" * 5000)
mp.composer.add_files([str(tdir / "季度汇报.pdf"), str(tdir / "产品截图.png"), str(tdir / "素材")])
QTest.qWait(150)
n = len(mp.composer.files())
print(("OK   " if n == 3 else "FAIL ") + f"T3 托盘显示 3 项  n={n} visible={mp.composer.tray.isVisible()}")
if n != 3 or not mp.composer.tray.isVisible():
    fails.append("T3")
shot1 = BASE / "tests" / "v482w_01_attach_tray.png"
win.grab().save(str(shot1))
print("SHOT", shot1)

# 折叠 +N
extra = [str(tdir / f"e{i}.bin") for i in range(4)]
for p in extra:
    Path(p).write_bytes(b"0" * 1000)
mp.composer.add_files(extra)
QTest.qWait(150)
labels = [l.text() for l in mp.composer.tray.findChildren(type(mp.composer.pending_lbl)) if l.text().startswith("+")]
print(("OK   " if labels and labels[0] == "+4 项" else "FAIL ") + f"T4 超过 3 项折叠显示  labels={labels}")
if not labels:
    fails.append("T4")
shot2 = BASE / "tests" / "v482w_02_attach_tray_more.png"
win.grab().save(str(shot2))
print("SHOT", shot2)

# 移除一个
mp.composer.remove_file(str(tdir / "产品截图.png"))
QTest.qWait(100)
print(("OK   " if len(mp.composer.files()) == 6 else "FAIL ") + f"T5 移除单项  n={len(mp.composer.files())}")
if len(mp.composer.files()) != 6:
    fails.append("T5")

# 深色
win.apply_theme("dark")
QTest.qWait(200)
shot3 = BASE / "tests" / "v482w_03_attach_tray_dark.png"
win.grab().save(str(shot3))
print("SHOT", shot3)

win.close()
app.quit()
print("\nV482_UI", "PASS" if not fails else f"FAIL {fails}")
sys.exit(1 if fails else 0)
