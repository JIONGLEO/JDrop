# -*- coding: utf-8 -*-
"""V4.8.0 冒烟：offscreen 创建主窗口，遍历三页 × 两主题，验证 Model/View 渲染、截图。"""
import os, sys, time, traceback
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer

OUT = os.path.join(ROOT, "tests")
ok = True


def shot(win, name):
    pm = win.grab()
    p = os.path.join(OUT, f"v480_{name}.png")
    pm.save(p)
    print("  shot", p)


def main():
    global ok
    app = QApplication(sys.argv)
    import lan_core as core
    import qt_app
    from qt_backend import Backend, EventBridge

    t0 = time.perf_counter()
    be = Backend()
    bridge = EventBridge(be)
    win = qt_app.MainWindow(be, bridge)
    t1 = time.perf_counter()
    print(f"startup: {(t1 - t0) * 1000:.0f} ms")
    win.resize(1120, 760)
    win.show()
    app.processEvents()

    # 页面遍历 + 截图
    for key in ("message", "transfer", "settings"):
        win.switch(key)
        app.processEvents()
        shot(win, f"01_{key}")
    # 选中一个会话（若有）
    convs = win.msg_page.conversations()
    if convs:
        win.msg_page.select(convs[0]["peer_id"])
        app.processEvents()
        shot(win, "02_message_conv")
    # 设置各分组
    for i in range(8):
        win.settings_page.switch(i)
        app.processEvents()
        shot(win, f"03_settings_{i}")
    # 深色
    win.apply_theme("dark")
    win.switch("message")
    app.processEvents()
    shot(win, "04_dark_message")
    win.switch("transfer")
    app.processEvents()
    shot(win, "05_dark_transfer")
    win.switch("settings")
    win.settings_page.switch(0)
    app.processEvents()
    shot(win, "06_dark_settings")
    # 更新日志
    win.open_changelog()
    app.processEvents()
    shot(win._changelog, "07_changelog")
    win._changelog.close()
    # 回到浅色并保存
    win.apply_theme("light", save=True)

    # 数据完整性
    print("conversations:", len(win.msg_page.conversations()))
    print("tasks:", len(be.tasks.all_tasks()))
    print("SMOKE_OK")


try:
    main()
except Exception:
    ok = False
    traceback.print_exc()
sys.exit(0 if ok else 1)
