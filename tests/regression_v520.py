# -*- coding: utf-8 -*-
"""V5.2.0 专项回归：脏字段（字符串 size/时间戳）导致记录加载失败的修复。
运行：py -3.13 tests/regression_v520.py
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["JDROP_DATA_DIR"] = tempfile.mkdtemp(prefix="j520reg_")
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
sys.path.insert(0, str(ROOT / "tests"))
from version_chain import chain_ok, vtuple  # noqa: E402
_cok, _cdet = chain_ok("5.2.0.0")
check("R01 APP_VERSION >= V5.2.0", vtuple(core.APP_VERSION) >= vtuple("5.2.0"), core.APP_VERSION)
check("R02 CHANGELOG 含 V5.2.0 条目", "V5.2.0" in [e[0] for e in core.CHANGELOG], core.CHANGELOG[0][0])
check("R03 版本链整体 >= 5.2.0.0 且一致", _cok, _cdet)

# ---- _as_num ----
from qt_pages_transfer import _as_num  # noqa: E402
check("R04 _as_num 数字直传", _as_num(12) == 12 and _as_num(3.5) == 3.5)
check("R05 _as_num 数字串解析", _as_num("1700000000") == 1700000000.0)
check("R06 _as_num 非法/空回退", _as_num("abc") == 0.0 and _as_num("") == 0.0 and _as_num(None) == 0.0)
check("R07 _as_num bool 不当数字", _as_num(True) == 0.0)

# ---- 源码接线 ----
tp_src = rd("src/qt_pages_transfer.py")
check("R08 _active_rows 用 _as_num 转换 size/done/speed",
      "sum(_as_num(f.get(\"size\"))" in tp_src and "sum(_as_num(f.get(\"done_bytes\"))" in tp_src
      and "[_as_num(f.get(\"speed\"))" in tp_src)
check("R09 _failed_rows 时间戳/大小安全 + localtime 受保护",
      "_ts = _as_num(t.get(\"updated\") or t.get(\"created\") or 0)" in tp_src
      and "time.localtime(_ts)" in tp_src and "if _ts > 0 else" in tp_src)
qm = rd("src/qt_models.py")
check("R10 消息气泡 ts/unread 绘制有异常兜底",
      "except (TypeError, ValueError):" in qm and "ts = \"\"" in qm and "unread = 0" in qm)

# ---- 功能级：脏任务不再触发错误态 ----
from qt_backend import Backend, EventBridge  # noqa: E402
from qt_app import MainWindow  # noqa: E402

be = Backend(); br = EventBridge(be); win = MainWindow(be, br)
page = win.transfer_page
dirty = [
    {"task_id": "t1", "status": "失败", "direction": "send", "target_id": "d1",
     "target_name": "小李", "message": "超时", "updated": "1700000000", "created": "1700000000",
     "files": [{"name": "a.bin", "size": "12345", "done_bytes": "6000", "speed": "100"}]},
    {"task_id": "t2", "status": "传输中", "direction": "send", "target_id": "d2",
     "target_name": "阿豪", "files": [{"name": "b.mp4", "size": "99999999", "done_bytes": "1", "speed": "2000"}]},
]
be.tasks.all_tasks = lambda: dirty
be.incoming_views = {}
page.switch_primary("files"); page._select_file_tab("send"); app.processEvents()
cw = page.stack.currentWidget()
widget = "view" if cw is page.view else "empty" if cw is page.empty else "other"
loaded_err = "加载失败" in str(getattr(page.empty, "_title", ""))
check("R11 脏任务下发送页正常显示文件列表（非错误态）",
      widget == "view" and not loaded_err, (widget, loaded_err, page.view.model().rowCount()))
check("R12 脏任务被计入（2 条）", page.view.model().rowCount() == 2, page.view.model().rowCount())

# 脏接收记录（字符串 size/ts_epoch）
import io, json  # noqa: E402
from qt_backend import RECV_RECORDS_PATH  # noqa: E402
from qt_models import build_received_rows  # noqa: E402
io.open(RECV_RECORDS_PATH, "w", encoding="utf-8").write(json.dumps({
    "r1": {"name": "x.txt", "from": "a", "size": "5000", "time": "2026-12-29 10:00:00",
           "ts_epoch": "1700000000000", "path": ""},
    "r2": {"name": "y.txt", "from": "b", "size": "notnum", "time": "t", "ts_epoch": "NaN", "path": ""},
}))
rows = build_received_rows()
check("R13 build_received_rows 对字符串 size/ts_epoch 免疫", len(rows) == 2, len(rows))

from PySide6.QtTest import QTest
page.state_filter.setCurrentIndex(2)
check("R24 failed",page.view.model().rowCount()==1)
page.state_filter.setCurrentIndex(1)
check("R25 active",page.view.model().rowCount()==1)
page.state_filter.setCurrentIndex(0)
win.resize(1120,740)
from PySide6.QtCore import Qt
win.setAttribute(Qt.WA_DontShowOnScreen)
win.show()
s=win.settings_page
h=win.home_page
d=win.devices_page
for key in ['transfer','records','devices','settings']:
    win.switch(key)
    if key=='settings': s.switch(3)
    if key=="devices":
        d._rebuild_flow(d.pc_lay,[d._pc_card(dict(identity=str(i),kind="native",name=f"工作站 {i}",platform="windows",online=True,ip=f"192.168.1.{i}",port=8765,version="V5.2")) for i in range(1,6)])
    QTest.qWait(100)
    if os.getenv("JDROP_PREVIEW"):
        win.grab().scaledToWidth(680).save("build/"+key+".png")
_qr_before = h._right_scroll.isHidden()
h.qr_toggle.click()
# V5.3 起 QR 默认折叠为抽屉；断言折叠开关可真实切换（链式兼容）
check("R14 QR 折叠开关可切换", h._right_scroll.isHidden() != _qr_before)
h.pending=[__file__,__file__]
h._undo_item()
check("R15 undo",h.pending==[__file__])
page.search.setText("abc")
page.switch_primary("messages")
check("R16 independent",not page.search.text())
page.switch_primary("files")
check("R17 restore",page.search.text()=="abc")
d.chip_hist.clicked.emit()
check("R18 history",d.dev_stack.currentIndex()==1 and d._hist_expanded)
s.find_setting.setText("上限")
check("R19 find",s.stack.currentIndex()==1)
s.switch(3)
be.cfg["share_dir"]=os.environ["JDROP_DATA_DIR"]
s.disk_check.click()
for _ in range(100):
    QTest.qWait(20)
    if s.disk_check.isEnabled(): break
s.reserve.setValue(0)
check("R20 disk",s.disk_apply.isEnabled(),s.disk_status.text())
s.limit.setValue(.1)
s.disk_apply.click()
check("R21 config",core.load_config()["single_file_max_gb"]==.1)
s._disk_done(be.cfg["share_dir"],.01,"")
check("R22 low disk",not s.disk_apply.isEnabled())
s._disk_done(be.cfg["share_dir"],0,"error")
check("R23 error",not s.disk_apply.isEnabled())
win.close()

print("=" * 46)
print(f"REGRESSION_V520  passed={len(PASS)}  failed={len(FAIL)}")
if FAIL:
    print("失败项:", ", ".join(FAIL))
    sys.exit(1)
print("ALL_OK")
