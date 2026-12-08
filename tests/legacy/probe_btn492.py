# -*- coding: utf-8 -*-
"""V4.9.2：浅色 primary 按钮背景丢失根因实测（palette 角色对照）。"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from PySide6.QtWidgets import QApplication, QPushButton, QWidget, QVBoxLayout
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette, QColor
import qt_theme
from qt_app import theme_palette

app = QApplication(sys.argv)
app.setStyleSheet(qt_theme.build_qss(qt_theme.LIGHT))

def mk():
    root = QWidget(); root.setObjectName("root")
    l = QVBoxLayout(root)
    b = QPushButton("检查更新"); b.setProperty("kind", "primary"); b.setFixedHeight(32)
    l.addWidget(b)
    root.resize(200, 60)
    root.setAttribute(Qt.WA_DontShowOnScreen, True); root.show()
    for _ in range(4):
        app.processEvents()
    img = root.grab().toImage()
    c = img.pixelColor(100, 30).name()
    root.hide(); root.deleteLater(); app.processEvents()
    return c

print("a 无palette:", mk())
app.setPalette(theme_palette(qt_theme.LIGHT))
print("b 全palette:", mk())
p = theme_palette(qt_theme.LIGHT)
for role in (QPalette.Light, QPalette.Midlight, QPalette.Mid, QPalette.Dark, QPalette.Shadow):
    p.setColor(role, QColor(0, 0, 0, 0))
app.setPalette(p)
print("c 去Light/Mid/Dark/Shadow:", mk())
p = theme_palette(qt_theme.LIGHT)
p.setColor(QPalette.Button, QColor(qt_theme.LIGHT["PRIMARY"]))
app.setPalette(p)
print("d Button=PRIMARY:", mk())
p = theme_palette(qt_theme.LIGHT)
p.setColor(QPalette.Highlight, QColor(qt_theme.LIGHT["PRIMARY"]))
p.setColor(QPalette.HighlightedText, QColor("#FFFFFF"))
app.setPalette(p)
print("e 仅Highlight系:", mk())
print("PROBE3_DONE")