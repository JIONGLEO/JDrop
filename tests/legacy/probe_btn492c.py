# -*- coding: utf-8 -*-
"""V4.9.2：主题切换后 primary 按钮/组合框弹窗样式缓存复现与重 polish 修复验证。"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from PySide6.QtWidgets import QApplication, QPushButton, QWidget, QVBoxLayout, QComboBox
from PySide6.QtCore import Qt
import qt_theme
from qt_app import theme_palette

app = QApplication(sys.argv)

def apply(mode):
    app.setStyleSheet(qt_theme.build_qss(qt_theme.palette(mode)))
    app.setPalette(theme_palette(qt_theme.palette(mode)))

root = QWidget(); root.setObjectName("root")
l = QVBoxLayout(root)
b = QPushButton("检查更新"); b.setProperty("kind", "primary"); b.setFixedHeight(32)
cb = QComboBox(); cb.addItems(["浅色", "深色", "跟随系统"])
l.addWidget(b); l.addWidget(cb)
root.resize(220, 90)
root.setAttribute(Qt.WA_DontShowOnScreen, True); root.show()

def snap(tag):
    for _ in range(5):
        app.processEvents()
    img = root.grab().toImage()
    print(tag, "btn_bg=", img.pixelColor(110, 16).name())

apply("light"); snap("light首遍")
apply("dark"); snap("dark")
apply("light"); snap("light回切(复现?)")
for w in app.allWidgets():
    w.style().unpolish(w); w.style().polish(w); w.update()
snap("重polish后")
cb.showPopup()
for _ in range(6):
    app.processEvents()
v = cb.view()
print("popup_bg=", v.grab().toImage().pixelColor(60, 40).name())
for w in app.allWidgets():
    w.style().unpolish(w); w.style().polish(w); w.update()
for _ in range(4):
    app.processEvents()
print("popup重polish后=", v.grab().toImage().pixelColor(60, 40).name())
print("PROBE5_DONE")