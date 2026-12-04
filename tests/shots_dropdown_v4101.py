import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TMP = BASE / "tests" / "tmp_shots_v4101"
TMP.mkdir(exist_ok=True)
os.environ["LOCALAPPDATA"] = str(TMP)
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["PYTHONIOENCODING"] = "utf-8"
sys.path.insert(0, str(BASE / "src"))

from PySide6.QtWidgets import QApplication, QComboBox
import lan_core as core
from qt_backend import Backend, EventBridge
from qt_app import MainWindow

app = QApplication(sys.argv)
be = Backend()
bridge = EventBridge(be)
win = MainWindow(be, bridge)
win.show()

fails = []


def overlap_check(combo, label):
    """像素级：文字最右深色像素 x 是否进入右侧下拉区（width-drop_width）。"""
    combo.resize(max(combo.width(), 160), 38)
    app.processEvents()
    img = combo.grab().toImage()
    w = img.width()
    tr = -1
    for x in range(0, w - 30):
        if sum(1 for y in range(6, img.height() - 6)
               if (img.pixel(x, y) >> 16 & 255) < 150 and
                  (img.pixel(x, y) >> 8 & 255) < 150) >= 3:
            tr = x
    zone = w - 30  # 下拉区左界
    ok = tr < zone - 2
    print("COMBO", label, "width", w, "text_right", tr, "zone", zone,
          "OVERLAP" if not ok else "CLEAR", flush=True)
    combo.grab().save(str(TMP / ("combo_" + label + ".png")))
    if not ok:
        fails.append(label)


# 真实主题下拉
win.switch("settings")
win.settings_page.switch(5)
from PySide6.QtWidgets import QWidget
for c in win.settings_page.findChildren(QComboBox):
    if c.count() >= 1 and "跟随" in (c.itemText(0) or ""):
        overlap_check(c, "theme")
        break
# 记录方向下拉
win.switch("records")
win.transfer_page.seg.set_current("messages", emit=True)
win.transfer_page.refresh()
overlap_check(win.transfer_page.msg_dir_combo, "direction")
# 首页地址下拉
win.switch("transfer")
if hasattr(win.home_page, "addr_combo"):
    overlap_check(win.home_page.addr_combo, "addr")

win.close()
be.shutdown()
print("DROPDOWN_OK" if not fails else f"DROPDOWN_FAIL {fails}", flush=True)
os._exit(0 if not fails else 1)
