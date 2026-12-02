# -*- coding: utf-8 -*-
"""V4.9.2：祖先/兄弟内联 stylesheet 是否导致 primary 背景丢失。"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from PySide6.QtWidgets import (QApplication, QPushButton, QWidget, QVBoxLayout,
                               QLabel, QFrame)
from PySide6.QtCore import Qt
import qt_theme

app = QApplication(sys.argv)
app.setStyleSheet(qt_theme.build_qss(qt_theme.LIGHT))

def mk(tag, sibling_sheet=False, card=False, rowsheet=False):
    root = QWidget(); root.setObjectName("root")
    l = QVBoxLayout(root)
    holder = root
    if card:
        f = QFrame(); f.setObjectName("card")
        fl = QVBoxLayout(f); l.addWidget(f); holder = f
        t = QLabel("软件更新"); t.setStyleSheet("font-weight: 600; font-size: 14px;")
        fl.addWidget(t)
        lay = fl
    else:
        lay = l
    if sibling_sheet:
        t2 = QLabel("当前状态"); t2.setStyleSheet("font-weight: 600;")
        lay.addWidget(t2)
    if rowsheet:
        rw = QWidget(); rw.setStyleSheet("background: transparent;")
        rl = QVBoxLayout(rw); lay.addWidget(rw); lay = rl
    b = QPushButton("检查更新"); b.setProperty("kind", "primary"); b.setFixedHeight(32)
    lay.addWidget(b)
    root.resize(240, 140)
    root.setAttribute(Qt.WA_DontShowOnScreen, True); root.show()
    for _ in range(5):
        app.processEvents()
    img = root.grab().toImage()
    # 按钮中心：找蓝色或白色
    print(tag, img.pixelColor(120, img.height() - 26).name())
    root.hide(); root.deleteLater(); app.processEvents()

mk("a 裸")
mk("b 兄弟label内联", sibling_sheet=True)
mk("c card+标题内联", card=True)
mk("d card+兄弟+row透明", card=True, sibling_sheet=True, rowsheet=True)
print("PROBE6_DONE")