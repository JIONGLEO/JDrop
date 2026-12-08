import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TMP = BASE / "tests" / "tmp_shots_v4102"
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


def analyze(combo, label):
    """渲染 combo，找最右文字像素与最左箭头像素，断言有间隙。"""
    app.processEvents()
    img = combo.grab().toImage()
    w, h = img.width(), img.height()
    # 背景/边框/留白列：整列接近同一浅色 → 视为空列
    def col_is_content(x):
        cnt = 0
        for y in range(4, h - 4):
            c = img.pixel(x, y)
            r, g, b = c >> 16 & 255, c >> 8 & 255, c & 255
            # 深色文字 或 蓝色箭头 都算内容
            if (r < 120 and g < 120 and b < 120) or (b > 150 and r < 120 and g < 140):
                cnt += 1
        return cnt >= 2
    # 从右往左扫描：先遇到的是箭头区，再往左是间隙，再往左是文字
    content_cols = [x for x in range(0, w) if col_is_content(x)]
    if not content_cols:
        print("COMBO", label, "EMPTY", flush=True)
        return False
    # 箭头簇：最右侧连续内容块
    arrow_start = content_cols[-1]
    i = len(content_cols) - 1
    while i > 0 and content_cols[i] - content_cols[i - 1] <= 2:
        i -= 1
    arrow_left = content_cols[i]
    # 文字簇：箭头左侧、隔一段空白后的连续内容块
    j = i - 1
    text_right = None
    while j >= 0:
        # 找到与箭头之间有 >=4px 空白的最右文字列
        if arrow_left - content_cols[j] >= 4:
            text_right = content_cols[j]
            break
        j -= 1
    combo.grab().save(str(TMP / ("combo_" + label + ".png")))
    ok = text_right is not None and (arrow_left - text_right) >= 4
    print("COMBO %s width=%d text_right=%s arrow_left=%s gap=%s %s" %
          (label, w, text_right, arrow_left,
           (arrow_left - text_right) if text_right is not None else "NONE",
           "CLEAR" if ok else "OVERLAP"), flush=True)
    return ok


# 三个真实下拉框
win.switch("settings")
win.settings_page.switch(5)
theme_combo = None
for c in win.settings_page.findChildren(QComboBox):
    if c.count() >= 1 and "跟随" in (c.itemText(0) or ""):
        theme_combo = c
        break
r1 = analyze(theme_combo, "theme") if theme_combo else False

win.switch("records")
win.transfer_page.seg.set_current("messages", emit=True)
win.transfer_page.refresh()
r2 = analyze(win.transfer_page.msg_dir_combo, "direction")

win.switch("transfer")
r3 = analyze(win.home_page.addr_combo, "addr") if hasattr(win.home_page, "addr_combo") else False

win.close()
be.shutdown()
allok = r1 and r2 and r3
print("DROPDOWN_V4102_" + ("OK" if allok else "FAIL"), flush=True)
os._exit(0 if allok else 1)
