# -*- coding: utf-8 -*-
"""V4.8.3 UI 验收（offscreen）：二维码弹窗 / 网页设备管理 / 版本平台标题 / 更新面板。"""
import os, sys, time, traceback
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

    # 1 命名
    check("命名 窗口标题", win.windowTitle() == "JDrop · 局域网传输助手", win.windowTitle())
    check("命名 常量", core.APP_NAME == "JDrop" and core.APP_SUBTITLE == "局域网传输助手")

    # 2 二维码弹窗
    win.open_mobile_dialog()
    app.processEvents()
    dlg = win._mobile_dlg
    check("二维码生成", dlg.qr_label.pixmap() is not None and not dlg.qr_label.pixmap().isNull())
    check("接入码展示", "接入码" in dlg.code_label.text() and be.mobile.pair_code in dlg.code_label.text())
    check("明文提示", "HTTP 明文" in dlg.notice.text())
    dlg.grab().save(os.path.join(OUT, "v483w_01_mobile_qr.png"))

    # 3 模拟手机接入 → 设备行 / 推送 / 断开
    code = be.mobile.pair_code
    ok, c, data = be.mobile.exchange(code, "测试iPhone", "127.0.0.1", "test-ua")
    check("模拟接入", ok)
    be.process_events()
    app.processEvents()
    dlg.refresh_sessions()
    check("会话列表刷新", len(be.mobile.snapshot()) == 1)
    import tempfile, pathlib
    f = pathlib.Path(tempfile.mkdtemp()) / "推送样例.txt"
    f.write_text("hello mobile", encoding="utf-8")
    ok, msg, n = be.mobile.push_files(data["session_id"], [str(f)])
    check("推送文件", ok and n == 1)
    dlg.refresh_sessions()
    dlg.grab().save(os.path.join(OUT, "v483w_02_mobile_session.png"))
    # 会话出现在聊天列表
    win.msg_page.refresh_list()
    convs = win.msg_page.conversations()
    check("网页会话入列表", any(c["peer_id"] == "web:" + data["session_id"] for c in convs))
    win.msg_page.select("web:" + data["session_id"])
    app.processEvents()
    check("网页会话标题", "网页设备" in win.msg_page.title_sub.text(), win.msg_page.title_sub.text())
    win.msg_page.grab().save(os.path.join(OUT, "v483w_03_web_chat.png"))
    be.mobile.revoke(data["session_id"])
    be.process_events()
    app.processEvents()

    # 4 版本/平台标题（注入假想在线对端）
    be.discovery.peers[("fake-peer", "192.168.1.50", 8765)] = {
        "id": "fake-peer", "name": "Mac同事", "ip": "192.168.1.50", "port": 8765,
        "version": "V4.8.3", "platform": "macos", "avatar_id": "cat", "eye_color_id": "blue",
        "profile_revision": 0, "mode": "open", "group_chat": True, "last": time.time(),
        "key": ("fake-peer", "192.168.1.50", 8765), "manual": False, "fp": "", "tofu": "new"}
    win.msg_page.select("fake-peer")
    app.processEvents()
    sub = win.msg_page.title_sub.text()
    check("对端平台版本显示", "macOS" in sub and "V4.8.3" in sub, sub)
    win.msg_page.grab().save(os.path.join(OUT, "v483w_04_peer_platform.png"))
    # 旧版对端（无 platform）
    be.discovery.peers[("fake-peer", "192.168.1.50", 8765)]["platform"] = ""
    be.discovery.peers[("fake-peer", "192.168.1.50", 8765)]["version"] = "V4.8.2"
    win.msg_page.update_title()
    sub = win.msg_page.title_sub.text()
    check("旧版未知平台", "未知平台" in sub and "V4.8.2" in sub, sub)

    # 5 设置页：手机接入卡片 / 更新面板
    win.switch("settings")
    win.settings_page.switch(2)
    app.processEvents()
    check("手机接入开关", hasattr(win.settings_page, "mobile_sw"))
    win.settings_page.refresh_web_devices()
    win.settings_page.grab().save(os.path.join(OUT, "v483w_05_settings_devices.png"))
    win.settings_page.switch(7)
    app.processEvents()
    check("更新面板", hasattr(win.settings_page, "upd_sw") and hasattr(win.settings_page, "upd_state"))
    win.settings_page.update_update_state()
    check("更新状态文案", "V4.8.3" in win.settings_page.upd_state.text())
    win.settings_page.grab().save(os.path.join(OUT, "v483w_06_settings_about.png"))

    # 6 更新弹窗（模拟 available）
    be.updater.latest = {"version": "v4.8.4", "notes": "测试说明\n第二行", "assets": {}, "html_url": ""}
    be.updater.state = "available"
    win._on_update_event()
    app.processEvents()
    check("更新弹窗", win._update_dlg is not None and "v4.8.4" in win._update_dlg.title.text())
    win._update_dlg.grab().save(os.path.join(OUT, "v483w_07_update_dialog.png"))
    win._update_dlg.close()
    be.updater.state = "idle"

    # 7 深色主题下二维码弹窗
    win.apply_theme("dark")
    win.open_mobile_dialog()
    app.processEvents()
    win._mobile_dlg.grab().save(os.path.join(OUT, "v483w_08_mobile_dark.png"))
    win._mobile_dlg.close()
    win.apply_theme("light")

    be.shutdown()
    print(f"\n==== {CHECKS - len(FAILS)}/{CHECKS} 通过 ====")
    if FAILS:
        print("失败项：", FAILS)
        return 1
    print("QT_V483_OK")
    return 0


try:
    rc = main()
except Exception:
    traceback.print_exc()
    rc = 1
sys.exit(rc)
