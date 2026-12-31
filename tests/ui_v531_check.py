# -*- coding: utf-8 -*-
"""V5.3.1 / UI 重叠与排版回归：几何断言 + 真实字体页面截图。

运行：py -3.13 tests/ui_v531_check.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["JDROP_DATA_DIR"] = tempfile.mkdtemp(prefix="j531ui_")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtCore import QRect, QPoint
from PySide6.QtWidgets import QApplication, QVBoxLayout, QHBoxLayout  # noqa: E402

app = QApplication.instance() or QApplication([])
import qt_theme as th  # noqa: E402
th.init_fonts(app)
from qt_backend import Backend, EventBridge  # noqa: E402
from qt_app import MainWindow  # noqa: E402

OUT = ROOT / "tests" / "shots" / "v531"
OUT.mkdir(parents=True, exist_ok=True)
errors = []


def ck(name, cond, detail=""):
    ok = bool(cond)
    print(("PASS " if ok else "FAIL ") + name + (f"  <{detail}>" if detail and not ok else ""))
    if not ok:
        errors.append(name)


def _children_rects(layout, host):
    out = []
    for i in range(layout.count()):
        it = layout.itemAt(i)
        c = it.widget()
        if c is not None and not c.isHidden():
            top = c.mapTo(host, QPoint(0, 0))
            out.append((c.objectName() or c.text()[:12] or type(c).__name__,
                        QRect(top, c.size())))
    return out


def _overlap(a: QRect, b: QRect) -> bool:
    return a.intersects(b) and (a & b).width() > 2 and (a & b).height() > 2


def _rect_in(c, host) -> QRect:
    return QRect(c.mapTo(host, QPoint(0, 0)), c.size())


be = Backend()
br = EventBridge(be)
w = MainWindow(be, br)
w.resize(1080, 720)
w.show()
app.processEvents()
cmdbar = w.centralWidget().layout().itemAt(0).widget()

# 1) 全局命令栏：高度收敛、只保留全局命令、多宽度无重叠/溢出
ck("U01 命令栏固定高度 44", cmdbar.height() == 44, cmdbar.height())
ck("U01 顶栏无重复业务按钮",
   all(t not in [b.text() for b in cmdbar.findChildren(type(w.cmd_theme))]
       for t in ("添加文件", "手机互传", "刷新", "自检与优化")))
for width in (880, 1080, 1280):
    w.resize(width, 720)
    app.processEvents()
    rects = _children_rects(cmdbar.layout(), cmdbar)
    bad = []
    for i, (n1, r1) in enumerate(rects):
        if r1.right() > cmdbar.width() + 2 or r1.left() < -2:
            bad.append(f"overflow:{n1}")
        for n2, r2 in rects[i + 1:]:
            if _overlap(r1, r2):
                bad.append(f"overlap:{n1}/{n2}")
    ck(f"U01 顶栏 {width}px 无重叠/溢出", not bad, ",".join(bad))
w.resize(1080, 720)
app.processEvents()

# 2) 记录页：页头 → 单行筛选 → 轻量列头，不再有列头压标题
tp = w.transfer_page
w.switch("records")
app.processEvents()
first = tp.layout().itemAt(0)
first_w = first.widget()
head_txt = " ".join(c.text() for c in tp.findChildren(type(tp.open_dir_btn))
                    if hasattr(c, "text"))
ck("U02 记录页标题位于首行", first_w is None or "传输记录" in head_txt)
ck("U02 废弃列头插件已移除", getattr(tp, "v3_toolbar", None) is None)
for attr, label in (("sel_all_btn", "全选"), ("batch_stop_btn", "批量停止"),
                    ("batch_del_btn", "批量删除"), ("export_btn", "导出")):
    b = getattr(tp, attr, None)
    need = b.fontMetrics().horizontalAdvance(label) + 14 if b else 999
    ck(f"U02 按钮「{label}」文字不裁切", b is not None and b.width() >= need,
       f"{b.width() if b else 0} < {need}")
panel = next((tp.layout().itemAt(i).widget() for i in range(tp.layout().count())
              if tp.layout().itemAt(i).widget() is not None
              and tp.layout().itemAt(i).widget().objectName() == "v3toolbar"), None)
ck("U02 筛选条收敛为单行 <=44px", panel is not None and panel.height() <= 44,
   panel.height() if panel else -1)
head_rects = _children_rects(tp.layout().itemAt(0).layout(), tp)
overlaps = [f"{n1}/{n2}" for i, (n1, r1) in enumerate(head_rects)
            for n2, r2 in head_rects[i + 1:] if _overlap(r1, r2)]
ck("U02 记录页页头按钮无重叠", not overlaps, ",".join(overlaps))

# 3) 设备页手机分区：紧凑单列、无大虚线空态、按钮随页签显隐
dp = w.devices_page
w.switch("devices")
app.processEvents()
ck("U03 手机分区使用紧凑单列布局", isinstance(dp.web_lay, QVBoxLayout))
ck("U03 电脑页隐藏手机接入按钮", dp._mobile_btn.isHidden())
dp.dev_tab.set_current("web", emit=True)
app.processEvents()
ck("U03 手机页隐藏手动连接按钮", dp._for_card.isHidden() and not dp._mobile_btn.isHidden())
ck("U03 手机页隐藏布局切换按钮", dp.v3_prop.mode_btn.isHidden())
ck("U03 手机空态为轻量单行条", dp.web_lay.count() == 1
   and dp.web_lay.itemAt(0).widget().height() <= 48)
ck("U03 设备属性条高度 <=44", dp.v3_prop.height() <= 44, dp.v3_prop.height())

# 4) 设置页诊断板块：两列表单 + 按钮与状态无重叠
sp = w.settings_page
w.switch("settings")
sp.switch(3)
app.processEvents()
ck("U04 接收空间两列表单", sp.reserve is not None and sp.limit is not None
   and sp.reserve.geometry().left() < sp.limit.geometry().left())
ck("U04 应用撤销条文案无孤立引号",
   "''" not in sp.v3_apply.l_msg.text() and "「应用」" in sp.v3_apply.l_msg.text())
ck("U04 诊断按钮与状态标签无重叠",
   not _overlap(_rect_in(sp.detect_btn, sp), _rect_in(sp.repair_btn, sp))
   and not _overlap(_rect_in(sp.diag_copy_btn, sp), _rect_in(sp.diag_summary, sp)))

# 5) 截图（真实字体；offscreen 环境仍可用于几何与布局回归）
for mode in ("light", "dark"):
    w.apply_theme(mode, save=False)
    app.processEvents()
    for key in ("transfer", "records", "devices", "settings"):
        w.switch(key)
        app.processEvents()
        w.grab().save(str(OUT / f"v531_{key}_{mode}.png"))
    w.switch("devices")
    dp.dev_tab.set_current("web", emit=True)
    app.processEvents()
    w.grab().save(str(OUT / f"v531_devices_web_{mode}.png"))
    w.switch("settings")
    sp.switch(3)
    app.processEvents()
    w.grab().save(str(OUT / f"v531_settings_diag_{mode}.png"))

w.apply_theme("light", save=False)
br.stop()
be.shutdown()
w.close()
app.processEvents()
print("ERRORS=", len(errors))
for e in errors:
    print("  -", e)
raise SystemExit(1 if errors else 0)
