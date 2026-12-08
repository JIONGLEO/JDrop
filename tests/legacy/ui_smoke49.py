# -*- coding: utf-8 -*-
"""V4.9 C 阶段 UI 冒烟：offscreen 构建主窗口，校验首页结构与常驻二维码。"""
import os
import sys
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
_TMP = Path(__file__).parent / "tmp_ui49"
_TMP.mkdir(parents=True, exist_ok=True)
os.environ["LOCALAPPDATA"] = str(_TMP)   # 隔离数据目录，不碰真实用户数据

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QTimer

import lan_core as core
from qt_backend import Backend, EventBridge
from qt_app import MainWindow

PASS, FAIL = [], []


def check(name, ok, extra=""):
    (PASS if ok else FAIL).append(name)
    print(("PASS " if ok else "FAIL ") + name + (f" | {extra}" if extra and not ok else ""))


def main():
    app = QApplication(sys.argv)
    be = Backend()
    bridge = EventBridge(be)
    win = MainWindow(be, bridge)
    win.resize(1280, 720)
    win.show()

    def stage():
        check("导航仅 传输/记录/设置", [k for k, _, _ in win.NAV] == ["transfer", "records", "settings"])
        check("默认进入传输首页", win.stack.currentIndex() == 0)
        home = win.home_page
        check("首页二维码无需点击可见", home.qr_stack.currentIndex() == 0
              and not home.qr_label.pixmap().isNull())
        check("二维码尺寸>=160逻辑像素", home.qr_label.width() >= 160)
        check("地址/复制/刷新/管理可见", home.copy_btn.isVisible() and home.refresh_btn.isVisible()
              and home.manage_btn.isVisible() and home.addr_combo.isVisible())
        check("发送/发文字入口在首页", home.send_btn.isVisible() and home.text_btn.isVisible())
        check("拖放区存在", home.drop.isVisible())
        home.add_dropped([str(Path(__file__))])
        check("拖入文件计数显示", "1 项" in home.drop_title.text())
        home._clear_pending()
        win.switch("records")
        check("记录页标题与搜索", win.transfer_page.search.isVisible())
        from qt_models import TaskDelegate
        _d = TaskDelegate()
        _keys = [k for k, _ in _d._buttons_for({"kind": "received", "path": "x", "rid": "r"})]
        check("记录三选项取代旧两按钮", _keys == ["open", "dir", "delrec"], str(_keys))
        win.be.cfg.setdefault("hidden_devices", []).append("smoke-hide")
        home._dev_sig = ""
        home.refresh_devices()
        check("首页删除=隐藏生效", "smoke-hide" not in home._rows)
        win.settings_page._unhide_all()
        check("设置可恢复首页显示", not win.be.cfg.get("hidden_devices"))
        win.switch("settings")
        win.goto_chat("web:nonexist")
        check("对话以弹窗承载且不再占导航页", win._chat_dlg is not None
              and win.stack.currentIndex() == 2)
        win._chat_dlg.hide()
        win.switch("transfer")
        home.refresh()
        win.grab().save(str(Path(__file__).parent / "v49c_home_light.png"))
        win.apply_theme("dark", save=False)
        home.refresh()
        win.grab().save(str(Path(__file__).parent / "v49c_home_dark.png"))
        win.apply_theme("light", save=False)
        for w, h in ((1024, 768), (1280, 720), (1920, 1080)):
            win.resize(w, h)
            app.processEvents()
            check(f"分辨率 {w}x{h} 二维码仍可见", home.qr_label.isVisible()
                  and home.qr_label.width() >= 160)
            check(f"分辨率 {w}x{h} 发送按钮在屏内",
                  home.send_btn.mapTo(win, home.send_btn.rect().bottomRight()).x() <= w)
        win.close()
        be.shutdown()
        bridge.stop()
        app.quit()

    QTimer.singleShot(2500, stage)
    QTimer.singleShot(9000, app.quit)
    app.exec()
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILED:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    main()