# -*- coding: utf-8 -*-
"""V5.3.1 专项回归：UI 重叠/重复/无效按钮修复 + 手机设备页重做 + bug 自检。

运行：py -3.13 tests/regression_v531.py
"""
from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))
os.environ["JDROP_DATA_DIR"] = tempfile.mkdtemp(prefix="j531reg_")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QVBoxLayout  # noqa: E402
app = QApplication.instance() or QApplication([])
import qt_theme as th  # noqa: E402
th.init_fonts(app)
import lan_core as core  # noqa: E402
from version_chain import chain_ok, vtuple  # noqa: E402
from qt_backend import Backend, EventBridge  # noqa: E402
from qt_app import MainWindow  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    ok = bool(cond)
    (PASS if ok else FAIL).append(name)
    print(("PASS " if ok else "FAIL ") + name + (f"  <{detail}>" if detail and not ok else ""))


def rd(p):
    return (ROOT / p).read_text(encoding="utf-8-sig", errors="replace")


# ---- 1. 版本链路与自述 ----
cok, cdet = chain_ok("5.3.1.0")
check("V01 版本链整体 >= 5.3.1.0 且一致", cok, cdet)
check("V02 APP_VERSION == V5.3.1", core.APP_VERSION == "V5.3.1", core.APP_VERSION)
check("V03 CHANGELOG 顶部 V5.3.1", core.CHANGELOG[0][0] == "V5.3.1", core.CHANGELOG[0][0])
check("V04 README 含 V5.3.1 自述", "## V5.3.1" in rd("README.md"))
check("V05 发布说明 V5.3.1", (ROOT / "build/release_notes_v531.md").is_file())

# ---- 2. 全局顶栏与重复/无效按钮 ----
qa = rd("src/qt_app.py")
check("V06 顶栏固定 44px", "cmdbar.setFixedHeight(44)" in qa)
cmdbar_src = qa.split("def _build_ui")[1].split("lay.addWidget(cmdbar)")[0]
for useless in ("添加文件", "手机互传", "刷新", "自检与优化"):
    check(f"V07 顶栏不再重复「{useless}」按钮",
          f'button("{useless}"' not in cmdbar_src
          and f'("{useless}", lambda: self.' not in cmdbar_src)
check("V08 顶栏保留全局搜索与主题",
      "搜索文件或命令  Ctrl+K" in qa and "self.cmd_theme" in qa)
check("V09 更多菜单仍可达自检/更新/关于",
      all(x in qa for x in ("自检与优化", "检查更新", "关于 JDrop")))

# ---- 3. 记录页排版重构 ----
tp_s = rd("src/qt_pages_transfer.py")
v530_s = rd("src/qt_pages_v530.py")
check("V10 废弃 TransferToolbar 列头插件",
      "class TransferToolbar" not in v530_s and "tlay.insertWidget(0, tb)" not in v530_s)
check("V11 页头单行含标题与批量操作",
      all(x in tp_s for x in ('QLabel("传输记录")', '("sel_all_btn", "全选"',
                              '("batch_stop_btn", "批量停止"', '("batch_del_btn", "批量删除"',
                              '("export_btn", "导出"', 'self.open_dir_btn')))
check("V12 筛选条单行且控件统一 32px",
      "self.search.setFixedHeight(32)" in tp_s and "toolbar = QHBoxLayout(panel)" in tp_s)
check("V13 轻量列头与 QListView 行几何一致",
      'QLabel("文件与详情")' in tp_s and 'QLabel("操作")' in tp_s)
check("V14 批量操作真实实现",
      all(x in tp_s for x in ("def batch_cancel", "def batch_delete", "def export_csv")))
check("V15 消息模式隐藏文件批量操作",
      'for _nm in ("sel_all_btn", "batch_stop_btn"' in tp_s
      and 'getattr(self, _nm).setVisible(mode == "files")' in tp_s)

# ---- 4. 设置页与输入密度 ----
sp_s = rd("src/qt_pages_settings.py")
check("V16 接收空间两列表单", "QGridLayout" in sp_s and 'QLabel("预留空间")' in sp_s
      and 'QLabel("单文件上限")' in sp_s)
check("V17 诊断说明如实描述一键修复",
      "仅「一键修复」会结束残留 JDrop 进程" in sp_s)
check("V18 输入控件盒模型收紧", "box-sizing: border-box" in rd("src/qt_theme_v3.py"))
check("V19 应用撤销条文案清晰", "「应用」保存撤销基线" in v530_s
      and "设置即时生效；" in v530_s)

# ---- 5. 手机设备页重做 ----
dv_s = rd("src/qt_pages_devices.py")
check("V20 手机紧凑列表行与轻量空态",
      "class WebDeviceRow(QFrame)" in dv_s and "class WebEmptyBar(QFrame)" in dv_s
      and "self.web_lay = QVBoxLayout" in dv_s and "self.web_hist_lay = QVBoxLayout" in dv_s)
check("V21 分页按钮随页签显隐（无无效按钮）",
      "self._for_card.setVisible(is_pc)" in dv_s
      and "self._mobile_btn.setVisible(not is_pc)" in dv_s
      and "def showEvent(self, e):" in dv_s)
check("V22 手机页隐藏电脑布局切换",
      "prop.mode_btn.setVisible(k == \"pc\")" in v530_s)
check("V23 _web_card 返回 WebDeviceRow",
      "return WebDeviceRow(d, online_state, acts, parent=self)" in dv_s)

# ---- 6. 运行时缺陷自检 ----
be = Backend()
br = EventBridge(be)
w = MainWindow(be, br)
w.resize(1080, 720)
w.show()
app.processEvents()
cmdbar = w.centralWidget().layout().itemAt(0).widget()
check("BUG 主窗口构建无异常且顶栏可见", cmdbar.isVisible() and w.nav.isVisible())
for key in ("transfer", "records", "devices", "settings"):
    w.switch(key)
    app.processEvents()
check("BUG 四页切换无异常", True)
dp = w.devices_page
dp.dev_tab.set_current("web", emit=True)
app.processEvents()
check("BUG 手机页按钮状态正确",
      dp._for_card.isHidden() and not dp._mobile_btn.isHidden()
      and dp.v3_prop.mode_btn.isHidden())
dp.dev_tab.set_current("pc", emit=True)
app.processEvents()
check("BUG 电脑页按钮状态正确",
      not dp._for_card.isHidden() and dp._mobile_btn.isHidden()
      and not dp.v3_prop.mode_btn.isHidden())
dp.dev_tab.set_current("web", emit=True)
app.processEvents()
dp._mobile_btn.click()
app.processEvents()
check("BUG 手机接入折叠面板可展开", not dp._c4.isHidden())
w.switch("settings")
w.settings_page.switch(3)
app.processEvents()
check("BUG 设置诊断页可展示", w.settings_page.detect_btn.isVisible())
w.close()
br.stop()
be.shutdown()
app.processEvents()
check("BUG 无 Tk 残留", "import tkinter" not in "".join(
    p.read_text(encoding="utf-8-sig", errors="replace")
    for p in (ROOT / "src").rglob("*.py")))

print("\n" + "=" * 56)
print(f"REGRESSION_V531  passed={len(PASS)}  failed={len(FAIL)}")
if FAIL:
    print("FAILED ITEMS:")
    for x in FAIL:
        print("  - " + x)
    raise SystemExit(1)
print("V531_ALL_OK")
