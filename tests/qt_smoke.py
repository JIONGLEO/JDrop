# -*- coding: utf-8 -*-
"""PySide6 UI 离屏冒烟测试：构建全部页面 + 跑事件泵 2 秒，捕获构建期异常。"""
import os, sys, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication
import qt_ui

app = QApplication(sys.argv)
be = qt_ui.Backend()
win = qt_ui.MainWindow(be)
win.show()

errors = []
def check():
    try:
        # 遍历三页 + 设置全部分组
        win.switch("message")
        win.msg_page.refresh_list()
        win.msg_page.refresh_chat()
        win.switch("transfer")
        for k in ("active", "received", "sent", "failed"):
            win.transfer_page.switch(k)
        win.switch("settings")
        for i in range(len(win.settings_page.GROUPS)):
            win.settings_page.switch(i)
        # 主题切换
        win.apply_theme("dark")
        win.apply_theme("light")
        win.pump()
    except Exception as e:
        import traceback
        errors.append(traceback.format_exc())
    QTimer.singleShot(300, finish)

def finish():
    be.shutdown()
    app.quit()

QTimer.singleShot(500, check)
QTimer.singleShot(6000, app.quit)
app.exec()
if errors:
    print("SMOKE_FAIL")
    print("\n".join(errors))
    sys.exit(1)
print("SMOKE_OK")