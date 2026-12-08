# -*- coding: utf-8 -*-
"""V4.9.2：隐藏页切主题后残色——定位着色控件。"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from PySide6.QtWidgets import (QApplication, QWidget, QVBoxLayout, QFrame,
                               QScrollArea, QStackedWidget, QLabel)
from PySide6.QtCore import Qt, QEvent
from PySide6.QtGui import QPalette
import qt_theme
from qt_app import theme_palette

app = QApplication(sys.argv)

root = QWidget(); root.setObjectName("root")
rl = QVBoxLayout(root); rl.setContentsMargins(0, 0, 0, 0)
stack = QStackedWidget(); rl.addWidget(stack)
sa = QScrollArea(); sa.setFrameShape(QFrame.NoFrame); sa.setWidgetResizable(True)
vp = sa.viewport(); vp.setAutoFillBackground(False)
host = QWidget(); hl = QVBoxLayout(host)
f = QFrame(); f.setObjectName("card"); f.setMinimumHeight(60)
hl.addWidget(f); hl.addStretch(1)
sa.setWidget(host)
page2 = QWidget(); p2l = QVBoxLayout(page2); p2l.addWidget(QLabel("other"))
stack.addWidget(sa); stack.addWidget(page2)
root.resize(300, 300)
root.setAttribute(Qt.WA_DontShowOnScreen, True); root.show()

def apply(mode):
    app.setStyleSheet(qt_theme.build_qss(qt_theme.palette(mode)))
    app.setPalette(theme_palette(qt_theme.palette(mode)))
    for w in app.allWidgets():
        if isinstance(w, QScrollArea):
            v = w.viewport()
            v.setAutoFillBackground(False)
            v.style().unpolish(v); v.style().polish(v)
            v.setPalette(app.palette()); v.update()

def flush():
    for _ in range(6):
        app.processEvents()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        app.sendPostedEvents(None, QEvent.PolishRequest)

def pix(w, tag):
    flush()
    im = w.grab().toImage()
    print(tag, im.pixelColor(150, 250).name())

apply("light"); stack.setCurrentIndex(0); flush()
stack.setCurrentIndex(1)
apply("dark")
stack.setCurrentIndex(0); flush()
pix(root, "root空区(应1b1d21)")
pix(sa, "sa")
pix(vp, "vp")
pix(host, "host")
print("vp autofill", vp.autoFillBackground(), "host autofill", host.autoFillBackground(),
      "vpWin", vp.palette().color(QPalette.Window).name(),
      "hostWin", host.palette().color(QPalette.Window).name(),
      "appWin", app.palette().color(QPalette.Window).name())
host.setAutoFillBackground(False)
vp.setAutoFillBackground(False)
pix(root, "再autofillF")
host.setStyleSheet("QWidget#pagebg { background: transparent; }")
pix(root, "host限定内联")
print("PROBE8_DONE")