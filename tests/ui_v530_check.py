# -*- coding: utf-8 -*-
"""V5.3 / U-11：桌面 UI + 手机页视觉回归截图与断言。
运行：QT_QPA_PLATFORM=offscreen py -3.13 tests/ui_v530_check.py [shots_dir]
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["JDROP_DATA_DIR"] = tempfile.mkdtemp(prefix="j530ui_")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402

app = QApplication.instance() or QApplication([])
import qt_theme as th  # noqa: E402
th.init_fonts(app)
import lan_core as core  # noqa: E402
import mobile_web  # noqa: E402
from qt_backend import Backend, EventBridge  # noqa: E402
from qt_app import MainWindow  # noqa: E402
import qt_shell_v530 as shell  # noqa: E402

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else (ROOT / "tests" / "shots" / "v530")
OUT.mkdir(parents=True, exist_ok=True)
errors = []


def ck(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + (f"  <{detail}>" if detail and not cond else ""))
    if not cond:
        errors.append(name)


# U-01 主色归一
ck("U01 浅色主色 #007AFF", th.palette("light")["PRIMARY"] == "#007AFF")
ck("U01 深色主色 #0A84FF", th.palette("dark")["PRIMARY"] == "#0A84FF")
ck("U01 常量主色一致", core.PRIMARY == th.palette("light")["PRIMARY"])
ck("U01 手机端主色一致", "--pri:#007AFF" in mobile_web.build_mobile_html(type("C", (), {"host_name": "PC", "cfg": {}})()).decode("utf-8"))

# U-02 密度令牌
ck("U02 页面边距收敛", th.PAGE_PAD_H <= 16 and th.PAGE_PAD_V <= 12)
ck("U02 圆角收敛", th.R_LG <= 8)
ck("U02 控件高度收敛", th.H_BTN <= 30 and th.H_ROW <= 36)

be = Backend()
br = EventBridge(be)
w = MainWindow(be, br)
app.processEvents()

# U-03 六层框架
ck("U03 命令栏存在", hasattr(w, "cmdbar") or bool(w.findChild(type(w.cmd_title))))
ck("U03 左侧可折叠导航", hasattr(w, "nav") and w.nav.objectName() == "navpane")
ck("U03 底部状态栏", hasattr(w, "statusbar") and w.statusbar.objectName() == "statusbar")
ck("U03 窗口几何记忆", hasattr(w, "_save_geometry"))
ck("U03 命令面板 15 条命令", len(shell.CommandPalette(w).cmds) == 15)

# U-04~U-07 页面增强挂接
ck("U04 发送队列表格 7 列", hasattr(w.home_page, "v3_queue") and
   w.home_page.v3_queue.tbl.columnCount() == 7)
ck("U05 传输管理器单行工具栏", hasattr(w.transfer_page, "v3_toolbar"))
ck("U06 设备属性面板", hasattr(w.devices_page, "v3_prop"))
ck("U07 设置应用撤销条", hasattr(w.settings_page, "v3_apply"))

# 手机页内容校验
html = mobile_web.build_mobile_html(be).decode("utf-8")
ck("M01 手机四页导航", all(x in html for x in ("data-tab=\"transfer\"", "data-tab=\"send\"",
                                              "data-tab=\"recv\"", "data-tab=\"me\"")))
ck("M06 手机取消端点", "/api/m/upload/cancel" in html)

# U-08 U-40 更新日志不回退
w.open_changelog()
dlg = w._changelog
app.processEvents()
ck("U08 更新日志无横向滚动条", dlg.area.horizontalScrollBarPolicy() == Qt.ScrollBarAlwaysOff)
ck("U08 更新日志逐条分行", len(core.CHANGELOG[0][2]) >= 5 and
   all("\n" not in str(x) for x in core.CHANGELOG[0][2]))
dlg.close()

# 截图：四页 + 对话框，light/dark
for mode in ("light", "dark"):
    w.apply_theme(mode, save=False)
    app.processEvents()
    for key in ("transfer", "records", "devices", "settings"):
        w.switch(key)
        app.processEvents()
        w.grab().save(str(OUT / f"after_{key}_{mode}.png"))
    w.open_changelog()
    d = w._changelog
    app.processEvents()
    d.grab().save(str(OUT / f"after_changelog_{mode}.png"))
    d.close()

w.apply_theme("light", save=False)
br.stop()
be.shutdown()
print("ERRORS=", len(errors))
for e in errors:
    print("  -", e)
w.close()
app.processEvents()
sys.stdout.flush()
sys.stderr.flush()
raise SystemExit(1 if errors else 0)
