# -*- coding: utf-8 -*-
"""V4.9.1：浅色期创建的滚动区切深色后白块复现与修复手段实测。"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget, QVBoxLayout, QLabel
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette, QColor
import qt_theme
from qt_app import theme_palette

app = QApplication(sys.argv)

def center(root):
    for _ in range(6):
        app.processEvents()
    return root.grab().toImage().pixelColor(200, 250).name()

root = QWidget(); root.setObjectName("root")
rl = QVBoxLayout(root); rl.setContentsMargins(0, 0, 0, 0)
sa = QScrollArea(); sa.viewport().setAutoFillBackground(False)
host = QWidget(); hl = QVBoxLayout(host); hl.addWidget(QLabel("row")); hl.addStretch(1)
sa.setWidget(host); sa.setWidgetResizable(True)
rl.addWidget(sa); root.resize(400, 300)
root.setAttribute(Qt.WA_DontShowOnScreen, True); root.show()

# 浅色期
app.setStyleSheet(qt_theme.build_qss(qt_theme.LIGHT))
app.setPalette(theme_palette(qt_theme.LIGHT))
print("light期 center=", center(root))
# 切深色（模拟 apply_theme）
app.setStyleSheet(qt_theme.build_qss(qt_theme.DARK))
app.setPalette(theme_palette(qt_theme.DARK))
print("切深色后 center=", center(root))
vp = sa.viewport()
vp.setPalette(app.palette())
print("vp.setPalette后 center=", center(root))
vp.setAutoFillBackground(False)
print("vp autofillF后 center=", center(root))
sa.style().polish(vp)
print("polish后 center=", center(root))
vp.setStyleSheet("background: transparent;")
print("vp inline透明后 center=", center(root))
host.setStyleSheet("background: transparent;")
print("host inline透明后 center=", center(root))
print("PROBE2_DONE")