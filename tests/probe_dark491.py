# -*- coding: utf-8 -*-
"""V4.9.1 深色白块根因实测：组合开关下取滚动区中心像素。"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from PySide6.QtWidgets import QApplication, QScrollArea, QWidget, QVBoxLayout, QLabel
from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette, QColor
import qt_theme

app = QApplication(sys.argv)

def probe(tag, qss_child_rule, autofill_false, app_pal, vp_pal):
    p = qt_theme.DARK
    qss = qt_theme.build_qss(p)
    if not qss_child_rule:
        qss = qss.replace("QScrollArea > QWidget { background: transparent; }", "")
    app.setStyleSheet(qss)
    if app_pal:
        pal = QPalette()
        pal.setColor(QPalette.Window, QColor(p["BG"]))
        pal.setColor(QPalette.Base, QColor(p["INPUT"]))
        app.setPalette(pal)
    else:
        app.setPalette(QPalette())
    sa = QScrollArea()
    if autofill_false:
        sa.viewport().setAutoFillBackground(False)
    if vp_pal:
        pal2 = sa.viewport().palette()
        pal2.setColor(QPalette.Window, QColor(p["BG"]))
        sa.viewport().setPalette(pal2)
    host = QWidget()
    lay = QVBoxLayout(host)
    lay.addWidget(QLabel("row"))
    lay.addStretch(1)
    sa.setWidget(host)
    sa.setWidgetResizable(True)
    root = QWidget()
    root.setObjectName("root")
    rl = QVBoxLayout(root)
    rl.setContentsMargins(0, 0, 0, 0)
    rl.addWidget(sa)
    root.resize(400, 300)
    root.setAttribute(Qt.WA_DontShowOnScreen, True)
    root.show()
    for _ in range(5):
        app.processEvents()
    img = root.grab().toImage()
    c = img.pixelColor(200, 250)
    print(tag, "center=", c.name(), "vp_autofill=", sa.viewport().autoFillBackground(),
          "vp_window=", sa.viewport().palette().color(QPalette.Window).name())
    root.hide()
    root.deleteLater()
    app.processEvents()

probe("A 现状(子规则+autofillF)", True, True, False, False)
probe("B 去子规则+autofillF", False, True, False, False)
probe("C 子规则+autofillT", True, False, False, False)
probe("D 应用palette暗", True, True, True, False)
probe("E viewport palette暗", True, False, False, True)
print("PROBE_DONE")