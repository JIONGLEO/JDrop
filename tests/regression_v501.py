# -*- coding: utf-8 -*-
"""V5.0.1 专项回归：记录页全新重设计（胶囊筛选 + 新列表行）+ 首页扫码卡防裁切 + 品牌延续。
运行：py -3.13 tests/regression_v501.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["JDROP_DATA_DIR"] = tempfile.mkdtemp(prefix="j501reg_")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

import qt_theme as th  # noqa: E402
th.init_fonts(app)
import lan_core as core  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  <{detail}>" if detail and not cond else ""))


def rd(p):
    return (ROOT / p).read_text(encoding="utf-8-sig")


# ---- 版本 ----
check("R01 APP_VERSION >= V5.0.1", core.APP_VERSION.split("V")[-1] >= "5.0.1", core.APP_VERSION)
check("R02 CHANGELOG 含 V5.0.1 条目", "V5.0.1" in [e[0] for e in core.CHANGELOG], core.CHANGELOG[0][0])
sys.path.insert(0, str(ROOT / "tests"))
from version_chain import chain_ok  # noqa: E402
_cok, _cdet = chain_ok("5.0.1.0")
check("R03 版本链 >= 5.0.1.0 且一致", _cok, _cdet)

# ---- 首页扫码卡防裁切 ----
home = rd("src/qt_pages_home.py")
check("R04 右侧栏套入滚动区", "_right_scroll = QScrollArea()" in home
      and "self._right_scroll.setWidget(self._build_right())" in home)
check("R05 滚动区关横向滚动条+固定宽", "setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)" in home
      and "_right_scroll.setFixedWidth" in home)
check("R06 卡片改最小宽（不再固定宽留缝）", "card.setMinimumWidth(238)" in home
      and "card.setFixedWidth(238)" not in home)

# ---- 记录页胶囊筛选 ----
tp = rd("src/qt_pages_transfer.py")
check("R07 二级分段控件已移除", "self.seg = Segmented(self.TABS" not in tp and "self.seg." not in tp)
check("R08 胶囊筛选条存在", "self.chips" in tp and 'b.setProperty("kind", "chip")' in tp
      and "_select_file_tab" in tp)
check("R09 一级导航仍为文件/消息", 'PRIMARY = [("files"' in tp and '("messages",' in tp)
qt = rd("src/qt_theme.py")
check("R10 chip 样式已入全局 QSS（含 hover/checked 选中态）",
      'QPushButton[kind="chip"] {' in qt and 'QPushButton[kind="chip"]:hover' in qt
      and 'QPushButton[kind="chip"]:checked' in qt)

# ---- 全新列表行 ----
qm = rd("src/qt_models.py")
check("R11 记录行为重设计版（扁平列表 + 共享几何 + 发丝分隔）", "class TaskDelegate" in qm and "def _btn_rects" in qm and "def _hit_button" in qm and "drawLine" in qm)
check("R12 行含状态色 + 进度条 + 操作按钮", "def _state_color" in qm and 'r.get("kind") == "active"' in qm and "def _btn_rects" in qm)
check("R13 命中测试与绘制共用几何", "def _hit_button" in qm and "for key, _label, br in self._btn_rects" in qm)
check("R14 drawPixmap 三参重载（无崩溃）", "ic, QRectF(0, 0, ic.width(), ic.height())" in qm)

# ---- 品牌延续（5.0） ----
light = th.palette("light")
check("R15 主色仍为 #007AFF", light["PRIMARY"] == "#007AFF", light["PRIMARY"])

# ---- 真实渲染：构造窗口 + 注入四态行 + grab 不崩、非空 ----
from qt_backend import Backend, EventBridge  # noqa: E402
from qt_app import MainWindow  # noqa: E402

be = Backend()
br = EventBridge(be)
win = MainWindow(be, br)
page = win.transfer_page

rows = {
    "received": [{"kind": "received", "rid": "r1", "title": "主视觉.png", "peer": "a",
                  "subtitle": "来自 小明", "status": "", "path": str(ROOT / "src/qt_models.py"),
                  "missing": False, "unread": True, "peer_name": "小明", "size_text": "3.2 MB",
                  "time_text": "06-12 14:20", "note_text": "今晚用", "_sel": False}],
    "sent": [{"kind": "sent", "rid": "s1", "raw": {}, "title": "源文件.zip", "peer": "b",
              "subtitle": "发给 小李", "status": "发送失败", "path": "", "peer_name": "小李",
              "size_text": "128 MB", "time_text": "06-11", "fail_reason": "对方离线", "_sel": False}],
    "active": [{"kind": "active", "task_id": "t1", "direction": "send", "peer": "c",
                "title": "年会.mp4", "subtitle": "传输中", "status": "传输中", "progress": 42,
                "speed": 12 * 1024 * 1024, "eta": 90, "raw": {}, "_sel": False}],
}
ok_render = True
for tab, rs in rows.items():
    page._mode = "files"
    page._file_tab = tab
    page.delegate.checkable = tab in ("received", "sent")
    page.view.model().set_rows(rs)
    page.view.setFixedSize(860, 160)
    app.processEvents()
    pm = page.view.grab()
    if pm.isNull() or pm.width() < 100:
        ok_render = False
check("R16 三类记录行真实渲染非空且不崩", ok_render)

# 一级切换 + 胶囊可见性
page.switch_primary("messages")
app.processEvents()
check("R17 消息模式：胶囊行隐藏、筛选条可见", page.chip_row.isHidden() and not page.filter_bar.isHidden())
page.switch_primary("files")
app.processEvents()
check("R18 文件模式：胶囊行可见、筛选条隐藏", not page.chip_row.isHidden() and page.filter_bar.isHidden())
page._select_file_tab("send")
app.processEvents()
check("R19 胶囊选中态切换正确", page._file_tab == "send" and page.chips["send"].isChecked()
      and not page.chips["recv"].isChecked())

win.close()

print("=" * 46)
print(f"REGRESSION_V501  passed={len(PASS)}  failed={len(FAIL)}")
if FAIL:
    print("失败项:", ", ".join(FAIL))
    sys.exit(1)
print("ALL_OK")
