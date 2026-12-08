# -*- coding: utf-8 -*-
"""V4.8.0 真实平台截图验收（Windows，非 offscreen，中文字体正常）。"""
import os, sys, time
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
OUT = os.path.join(ROOT, "tests")

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer

app = QApplication(sys.argv)
import qt_app
from qt_backend import Backend, EventBridge

be = Backend()
bridge = EventBridge(be)
win = qt_app.MainWindow(be, bridge)
win.resize(1120, 760)
win.show()


def step(fn, delay=350):
    QTimer.singleShot(delay, fn)


state = {"i": 0}
steps = []


def snap(name):
    def _():
        win.grab().save(os.path.join(OUT, f"v480w_{name}.png"))
        print("shot", name)
        nxt()
    return _


def switch_page(key):
    def _():
        win.switch(key)
        nxt()
    return _


def select_first():
    def _():
        convs = win.msg_page.conversations()
        if convs:
            win.msg_page.select(convs[0]["peer_id"])
        nxt()
    return _


def set_group(i):
    def _():
        win.switch("settings")
        win.settings_page.switch(i)
        nxt()
    return _


def theme(mode):
    def _():
        win.apply_theme(mode)
        nxt()
    return _


def multi():
    def _():
        win.switch("message")
        win.msg_page.toggle_multi()
        c = win.msg_page.conversations()
        for x in c[:2]:
            win.msg_page.checked.add(x["peer_id"])
        win.msg_page.conv_view.model().update_states(None, True, win.msg_page.checked)
        win.msg_page.update_title()
        nxt()
    return _


def changelog():
    def _():
        win.open_changelog()
        win._changelog.grab().save(os.path.join(OUT, "v480w_07_changelog.png"))
        win._changelog.close()
        nxt()
    return _


steps = [
    switch_page("message"), snap("01_message"),
    select_first(), snap("02_message_conv"),
    multi(), snap("03_multi"),
    lambda: (win.msg_page.toggle_multi(), nxt()),
    switch_page("transfer"), snap("04_transfer"),
    set_group(0), snap("05_settings_profile"),
    set_group(1), snap("06_settings_transfer"),
    set_group(2), snap("07_settings_devices"),
    set_group(3), snap("08_settings_hardware"),
    set_group(4), snap("09_settings_diag"),
    set_group(7), snap("10_settings_about"),
    theme("dark"), switch_page("message"), snap("11_dark_message"),
    switch_page("transfer"), snap("12_dark_transfer"),
    changelog(),
    theme("light"),
]


def nxt():
    if state["i"] >= len(steps):
        win.quit_app()
        app.quit()
        print("SHOTS_OK")
        return
    fn = steps[state["i"]]
    state["i"] += 1
    QTimer.singleShot(250, fn)


QTimer.singleShot(600, nxt)
app.exec()
