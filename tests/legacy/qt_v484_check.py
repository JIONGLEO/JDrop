# -*- coding: utf-8 -*-
"""V4.8.4 UI 验收（offscreen）：通信栏手机入口 / 接入自动跳会话 / 版本命名。"""
import os, sys, traceback
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from PySide6.QtWidgets import QApplication

OUT = os.path.join(ROOT, "tests")
FAILS, CHECKS = [], 0


def check(name, cond, detail=""):
    global CHECKS
    CHECKS += 1
    print(("OK   " if cond else "FAIL ") + name + (f"   {detail}" if detail else ""), flush=True)
    if not cond:
        FAILS.append(name)


def main():
    app = QApplication(sys.argv)
    import lan_core as core
    import qt_app
    from qt_backend import Backend, EventBridge

    be = Backend()
    bridge = EventBridge(be)
    win = qt_app.MainWindow(be, bridge)
    win.resize(1120, 760)
    win.show()
    app.processEvents()

    check("版本 V4.8.4", core.APP_VERSION == "V4.8.4")
    check("命名", core.APP_NAME == "JDrop" and core.APP_SUBTITLE == "局域网传输助手")
    check("窗口标题", win.windowTitle() == "JDrop · 局域网传输助手", win.windowTitle())

    # 1 通信栏手机入口
    win.switch("message")
    app.processEvents()
    check("消息页手机按钮", hasattr(win.msg_page, "mobile_btn") and win.msg_page.mobile_btn.isVisible())
    win.msg_page.grab().save(os.path.join(OUT, "v484w_01_message_mobile_btn.png"))
    win.msg_page.mobile_btn.click()
    app.processEvents()
    check("点击开二维码弹窗", win._mobile_dlg is not None and win._mobile_dlg.isVisible())
    win._mobile_dlg.close()

    # 2 手机接入 → 自动切消息页并选中会话
    win.switch("settings")
    app.processEvents()
    code = be.mobile.pair_code
    ok, c, data = be.mobile.exchange(code, "测试iPhone", "127.0.0.1", "test-ua")
    check("模拟接入", ok)
    bridge.pump()
    app.processEvents()
    check("自动切到消息页", win.stack.currentIndex() == 0, f"index={win.stack.currentIndex()}")
    check("自动选中手机会话", win.msg_page.selected == "web:" + data["session_id"], str(win.msg_page.selected))
    check("会话标题显示网页设备", "网页设备" in win.msg_page.title_sub.text(), win.msg_page.title_sub.text())
    win.msg_page.grab().save(os.path.join(OUT, "v484w_02_auto_select.png"))

    # 3 深色下按钮图标
    win.apply_theme("dark")
    app.processEvents()
    win.msg_page.grab().save(os.path.join(OUT, "v484w_03_dark_mobile_btn.png"))
    win.apply_theme("light")

    be.mobile.revoke(data["session_id"])
    be.shutdown()
    print(f"\n==== {CHECKS - len(FAILS)}/{CHECKS} 通过 ====")
    if FAILS:
        print("失败项：", FAILS)
        return 1
    print("QT_V484_OK")
    return 0


try:
    rc = main()
except Exception:
    traceback.print_exc()
    rc = 1
sys.exit(rc)
