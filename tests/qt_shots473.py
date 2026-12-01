# -*- coding: utf-8 -*-
"""V4.7.3 验收截图：文件气泡 / 历史页签滚动 / 头像选择器 / 深色。"""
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


def shot(name):
    QApplication.processEvents()
    win.grab().save(os.path.join(OUT, name))


def seq():
    # 选一个含文件消息的会话
    target = None
    for cid, conv in be.messages.store["conversations"].items():
        if any(m.get("kind") == "file" for m in conv.get("messages", [])):
            target = cid
            break
    win.switch("message")
    if target:
        win.msg_page.select(target)
    shot("v473_01_通信_文件气泡.png")
    win.switch("transfer")
    win.transfer_page.switch("sent")
    QApplication.processEvents()
    c = win.transfer_page.host_lay.itemAt(0).widget()
    print("sent card height:", c.size().height() if c else None,
          "host height:", win.transfer_page.host.size().height())
    shot("v473_02_文件_已发送.png")
    win.transfer_page.switch("received")
    shot("v473_03_文件_已接收.png")
    win.switch("settings")
    win.settings_page.switch(0)
    shot("v473_04_设置_头像.png")
    win.settings_page.switch(3)
    shot("v473_05_设置_本机信息.png")
    win.apply_theme("dark")
    win.switch("message")
    shot("v473_06_深色_通信.png")
    be.shutdown()
    app.quit()


QTimer.singleShot(1200, seq)
QTimer.singleShot(20000, app.quit)
app.exec()
print("SHOTS473_DONE")