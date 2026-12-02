# -*- coding: utf-8 -*-
"""V4.9.2：primary 按钮 hover/disabled 态与浅色组合框弹窗底色实测。"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from PySide6.QtWidgets import QApplication, QPushButton, QWidget, QVBoxLayout, QComboBox
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
import qt_theme
from qt_app import theme_palette

app = QApplication(sys.argv)
app.setStyleSheet(qt_theme.build_qss(qt_theme.LIGHT))
app.setPalette(theme_palette(qt_theme.LIGHT))

def btn_shot(tag, under=False, enabled=True):
    root = QWidget(); root.setObjectName("root")
    l = QVBoxLayout(root)
    b = QPushButton("检查更新"); b.setProperty("kind", "primary"); b.setFixedHeight(32)
    b.setEnabled(enabled)
    if under:
        b.setAttribute(Qt.WA_UnderMouse, True)
    l.addWidget(b)
    root.resize(200, 60)
    root.setAttribute(Qt.WA_DontShowOnScreen, True); root.show()
    for _ in range(4):
        app.processEvents()
    img = root.grab().toImage()
    print(tag, "bg=", img.pixelColor(100, 30).name(), "text=", img.pixelColor(60, 30).name())
    root.hide(); root.deleteLater(); app.processEvents()

btn_shot("normal")
btn_shot("hover", under=True)
btn_shot("disabled", enabled=False)

cb = QComboBox(); cb.addItems(["浅色", "深色", "跟随系统"])
cb.resize(120, 30)
cb.setAttribute(Qt.WA_DontShowOnScreen, True); cb.show()
for _ in range(4):
    app.processEvents()
cb.showPopup()
for _ in range(6):
    app.processEvents()
view = cb.view()
img = view.grab().toImage()
print("popup bg=", img.pixelColor(60, 60).name(), "view bg role=",
      view.palette().color(QPalette.Base).name(), "window=",
      view.palette().color(QPalette.Window).name())
print("PROBE4_DONE")