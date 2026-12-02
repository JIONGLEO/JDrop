# -*- coding: utf-8 -*-
"""V4.9 F 状态截图（进程内真实 Qt 渲染，隔离数据目录；与 exe 同源码）。

覆盖：选中设备+待发送、正在传输（真实原生发送）、深色首页、记录页、
设置关于（V4.9）、更新弹窗（校验完成态）、手机互传弹窗。
"""
import json
import os
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TMP = Path(__file__).parent / "tmp_shots49"
TMP.mkdir(parents=True, exist_ok=True)
import shutil
shutil.rmtree(TMP / "data", ignore_errors=True)
os.environ["LOCALAPPDATA"] = str(TMP / "data")
sys.path.insert(0, str(BASE / "src"))
sys.path.insert(0, str(BASE / "tests"))

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer, Qt

from qt_backend import Backend, EventBridge
from qt_app import MainWindow
from routing_v49 import GW
import qt_dialogs
qt_dialogs.confirm = lambda *a, **k: True  # 无人值守：信任已在 step1 程序化建立

OUT = Path(__file__).parent
app = QApplication(sys.argv)
be = Backend()
bridge = EventBridge(be)
win = MainWindow(be, bridge)
win.setAttribute(Qt.WA_DontShowOnScreen, True)
win.resize(1280, 800)
win.show()
gw = GW(TMP, "shotpeer")


def grab(name):
    from PySide6.QtCore import QEvent
    for _ in range(6):
        app.processEvents()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
        app.sendPostedEvents(None, QEvent.PolishRequest)
        app.sendPostedEvents(None, QEvent.LayoutRequest)
    win.layout().activate()
    win.home_page.layout().activate()
    win.settings_page.layout().activate()
    app.processEvents()
    win.grab().save(str(OUT / name))
    print("SHOT", name, flush=True)


def pair_web(name):
    code = be.mobile.new_pair_code()["code"]
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", be.http_port, timeout=10)
    c.request("POST", "/api/m/pair", json.dumps({"code": code, "device_name": name}).encode(),
              {"Content-Type": "application/json"})
    d = json.loads(c.getresponse().read())
    c.close()
    return d["data"]


def step1():
    be.discovery.add_manual("127.0.0.1", gw.port)
    our_id = be.cfg.get("device_id", "")
    for _ in range(60):
        ok_a = be.federation.confirm_trust(gw.did)
        ok_b = gw.cmd("confirm_trust", gw_id=our_id)["data"]["confirmed"]
        if ok_a and ok_b:
            break
        time.sleep(0.2)
    x = pair_web("iPhone 15（验收）")
    time.sleep(1.0)
    win.home_page.refresh_devices()
    dirs = be.device_directory()
    for d in dirs:
        if d["kind"] == "web":
            win.home_page._toggle_dev(d["id"])
    src = TMP / "素材.mov"
    src.write_bytes(os.urandom(2 * 1024 * 1024))
    win.home_page.add_dropped([str(src)])
    app.processEvents()
    grab("v49f_02_home_selected.png")
    # 真实原生发送 → 正在传输
    big = TMP / "大文件.bin"
    big.write_bytes(os.urandom(1500 * 1024 * 1024))
    be.build_and_start_async([str(big)], {gw.did: {"name": gw.name}})
    print("S1_END", flush=True)
    QTimer.singleShot(900, step2)
    QTimer.singleShot(2500, lambda: print("ALIVE modal=", QApplication.activeModalWidget(), flush=True))


def step2():
    from qt_pages_home import ACTIVE_STATES
    step2.n = getattr(step2, "n", 0) + 1
    if step2.n == 1:
        print("S2_START", flush=True)
    ts = [t for t in be.tasks.all_tasks() if t["status"] in ACTIVE_STATES]
    hit = False
    for t in ts:
        files = t.get("files", [])
        total = sum(f.get("size", 0) for f in files) or 1
        done = sum(f.get("done_bytes", 0) for f in files)
        if t["status"] in ("发送中", "传输中") and done * 100 // total >= 5:
            be.engine.toggle_pause(t["task_id"], True)
            hit = True
    if hit or step2.n > 400:
        print("TASKS", [(t.get("status"), t.get("fail_reason", "")) for t in be.tasks.all_tasks()], flush=True)
        QTimer.singleShot(2600, step2b)
        return
    QTimer.singleShot(30, step2)


def step2b():
    app.processEvents()
    grab("v49f_03_home_transferring.png")
    QTimer.singleShot(1500, step3)


def step3():
    # V4.9.2：设备双击简要对话弹窗
    snaps = be.mobile.snapshot()
    if snaps:
        win.goto_chat("web:" + snaps[0]["id"])
        cd = win._chat_dlg
        cd.setAttribute(Qt.WA_DontShowOnScreen, True)
        cd.show()
        for _ in range(4):
            app.processEvents()
        cd.grab().save(str(OUT / "v49f_02b_chat_dialog.png"))
        print("SHOT v49f_02b_chat_dialog.png", flush=True)
        cd.hide()
    win.apply_theme("dark", save=False)
    win.home_page.refresh()
    grab("v49f_04_home_dark.png")
    win.apply_theme("light", save=False)
    win.switch("records")
    grab("v49f_05_records.png")
    # V4.9.2：已接收页三选项按钮目视
    from qt_backend import RECV_RECORDS_PATH, save_json_atomic
    demo = TMP / "demo_received.txt"
    demo.write_text("demo", encoding="utf-8")
    save_json_atomic(RECV_RECORDS_PATH, {"demo1": {
        "name": "demo_received.txt", "path": str(demo), "from": "iPhone 15（验收）",
        "time": "2026-12-02 10:00", "size": 4, "unread": True}})
    win.transfer_page.seg._btns["received"].click()
    grab("v49f_05b_records_received.png")
    win.transfer_page.seg._btns["active"].click()
    win.switch("settings")
    win.settings_page.switch(7)
    grab("v49f_06_settings_about.png")
    # V4.9.2：外观页+组合框弹窗（浅色按钮/弹窗底色目视）
    win.settings_page.switch(6)
    app.processEvents()
    cb = win.settings_page.theme_combo
    cb.showPopup()
    for _ in range(4):
        app.processEvents()
    grab("v49f_06e_appearance_popup.png")
    cb.hidePopup()
    win.settings_page.switch(7)
    # V4.9.1：深色逐页目视验收（记录/设置）
    win.apply_theme("dark", save=False)
    win.switch("records")
    grab("v49f_05d_records_dark.png")
    win.switch("settings")
    win.settings_page.switch(7)
    grab("v49f_06d_settings_dark.png")
    win.apply_theme("light", save=False)
    # 更新弹窗：校验完成态
    u = be.updater
    pkg = TMP / "JDrop_9.9.9.exe"
    pkg.write_bytes(b"demo")
    u.latest = {"version": "v4.9.9", "notes": "演示更新说明", "html_url": "",
                "assets": {"JDrop.exe": "x", "SHA256SUMS.txt": "y"}}
    u.downloaded_path = str(pkg)
    u.state = "ready"
    from qt_update_dialog import UpdateDialog
    dlg = UpdateDialog(win)
    dlg.setAttribute(Qt.WA_DontShowOnScreen, True)
    dlg.set_theme(win.theme_name)
    dlg.refresh_state()
    dlg.show()
    app.processEvents()
    dlg.grab().save(str(OUT / "v49f_07_update_ready.png"))
    print("SHOT v49f_07_update_ready.png", flush=True)
    dlg.close()
    win.open_mobile_dialog()
    md = win._mobile_dlg
    md.hide()
    md.setAttribute(Qt.WA_DontShowOnScreen, True)
    md.show()
    app.processEvents()
    md.grab().save(str(OUT / "v49f_08_mobile_dialog.png"))
    print("SHOT v49f_08_mobile_dialog.png", flush=True)
    md.set_theme("dark")
    win.apply_theme("dark", save=False)
    from PySide6.QtCore import QEvent
    for _ in range(3):
        app.processEvents()
        app.sendPostedEvents(None, QEvent.DeferredDelete)
    md.grab().save(str(OUT / "v49f_08d_mobile_dark.png"))
    print("SHOT v49f_08d_mobile_dark.png", flush=True)
    win.apply_theme("light", save=False)
    md.set_theme("light")
    md.close()
    finish()


def finish():
    gw.stop()
    win.close()
    be.shutdown()
    bridge.stop()
    app.quit()


QTimer.singleShot(1800, step1)
QTimer.singleShot(60000, finish)
app.exec()
print("SHOTS_DONE")
