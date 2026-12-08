# -*- coding: utf-8 -*-
"""V4.9.2：限定选择器 viewport 内联样式下主题回切残色根因。"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from PySide6.QtWidgets import (QApplication, QPushButton, QWidget, QVBoxLayout,
                               QLabel, QFrame, QScrollArea)
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
import qt_theme
from qt_app import theme_palette

app = QApplication(sys.argv)

root = QWidget(); root.setObjectName("root")
rl = QVBoxLayout(root); rl.setContentsMargins(0, 0, 0, 0)
sa = QScrollArea(); sa.setFrameShape(QFrame.NoFrame); sa.setWidgetResizable(True)
vp = sa.viewport()
vp.setAutoFillBackground(False)
vp.setObjectName("svport")
vp.setStyleSheet("QWidget#svport { background: transparent; }")
host = QWidget(); hl = QVBoxLayout(host)
f = QFrame(); f.setObjectName("card"); fl = QVBoxLayout(f)
b = QPushButton("检查更新"); b.setProperty("kind", "primary"); b.setFixedHeight(32)
fl.addWidget(b); hl.addWidget(f); hl.addStretch(1)
sa.setWidget(host); rl.addWidget(sa)
root.resize(300, 300)
root.setAttribute(Qt.WA_DontShowOnScreen, True); root.show()

def apply(mode):
    app.setStyleSheet(qt_theme.build_qss(qt_theme.palette(mode)))
    app.setPalette(theme_palette(qt_theme.palette(mode)))

def snap(tag):
    for _ in range(6):
        app.processEvents()
    img = root.grab().toImage()
    print(tag, "empty=", img.pixelColor(150, 250).name(),
          "btn=", img.pixelColor(150, 30).name(),
          "autofill=", vp.autoFillBackground(),
          "vpWin=", vp.palette().color(QPalette.Window).name())

apply("light"); snap("light1")
apply("dark"); snap("dark")
apply("light"); snap("light2")
vp.setAutoFillBackground(False)
snap("light2+autofillF")
vp.setStyleSheet("")
snap("light2+去内联")
print("PROBE7_DONE")