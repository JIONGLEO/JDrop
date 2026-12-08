# -*- coding: utf-8 -*-
"""PySide6 UI 真实渲染截图（QWidget.grab，直接渲染控件，不抓前台窗口）。"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
import qt_ui

OUT = os.path.dirname(__file__)
app = QApplication(sys.argv)
be = qt_ui.Backend()
win = qt_ui.MainWindow(be)
win.resize(1180, 780)
win.show()

steps = []
def shot(name):
    QApplication.processEvents()
    pm = win.grab()
    pm.save(os.path.join(OUT, name))

def seq():
    win.switch("message"); shot("qt_01_通信.png")
    win.switch("transfer"); win.transfer_page.switch("active"); shot("qt_02_文件.png")
    win.switch("settings"); win.settings_page.switch(0); shot("qt_03_设置_资料.png")
    win.settings_page.switch(1); shot("qt_04_设置_接收.png")
    win.settings_page.switch(4); shot("qt_05_设置_诊断.png")
    win.settings_page.switch(7); shot("qt_06_关于.png")
    win.apply_theme("dark"); win.switch("message"); shot("qt_07_深色_通信.png")
    win.switch("settings"); win.settings_page.switch(1); shot("qt_08_深色_设置.png")
    be.shutdown(); app.quit()

QTimer.singleShot(1200, seq)
QTimer.singleShot(15000, app.quit)
app.exec()
print("SHOTS_DONE")