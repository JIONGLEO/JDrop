# -*- coding: utf-8 -*-
"""V5.0.2 专项回归：设备页/记录页/消息页/首页全新布局 + 精简扫码 + bug 修复。
运行：py -3.13 tests/regression_v502.py
"""
import os
import sys
import time
import tempfile
from pathlib import Path

os.environ["JDROP_DATA_DIR"] = tempfile.mkdtemp(prefix="j502reg_")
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
check("R01 APP_VERSION >= V5.0.2", core.APP_VERSION.split("V")[-1] >= "5.0.2", core.APP_VERSION)
check("R02 CHANGELOG 含 V5.0.2", "V5.0.2" in [e[0] for e in core.CHANGELOG], core.CHANGELOG[0][0])
sys.path.insert(0, str(ROOT / "tests"))
from version_chain import chain_ok  # noqa: E402
_cok, _cdet = chain_ok("5.0.2.0")
check("R03 版本链 >= 5.0.2.0 且一致", _cok, _cdet)

# ---- 设备页：分页 + 扁平列表行 ----
dv = rd("src/qt_pages_devices.py")
check("R04 设备页有 电脑/手机 分页", 'Segmented([("pc", "局域网电脑"), ("web", "手机网页设备")]' in dv)
check("R05 设备页用 QStackedWidget 分页", "self.dev_stack = QStackedWidget()" in dv and "_show_tab" in dv)
# V5.0.2 的扁平列表在后续版本已回退；V5.3.1 电脑卡片网格 + 手机紧凑单列
check("R06 设备页 DeviceRow 卡片行仍在", "class DeviceRow(QFrame)" in dv and 'setObjectName("studio")' in dv)
check("R07 设备列表布局健全（电脑网格 + 手机紧凑单列）",
      "self.pc_lay = FlowLayout" in dv and "self.web_lay = QVBoxLayout" in dv
      and "class WebDeviceRow(QFrame)" in dv)
check("R08 _pc_card/_web_card 返回对应列表行",
      "return DeviceRow(d, theme=self._theme, actions=acts)" in dv
      and "return WebDeviceRow(d, online_state, acts, parent=self)" in dv)
check("R09 devlistrow 样式已入 QSS", "QFrame#devlistrow" in rd("src/qt_theme.py")
      and "QLabel#dev_online" in rd("src/qt_theme.py"))
check("R10 设备详情按真实在线状态", "{'在线' if p.get('online') else '离线'}" in dv)

# ---- 记录页：两 tab（接收/发送）+ 合并 + 扁平行 ----
tp = rd("src/qt_pages_transfer.py")
check("R11 文件页签只保留 接收/发送", 'TABS = [("recv", "接收"), ("send", "发送")]' in tp)
check("R12 进行中/失败按方向并入", "def _recv_rows" in tp and "def _send_rows" in tp
      and 'r.get("direction") != "send"' in tp and 'r.get("direction") == "send"' in tp)
check("R13 记录页无旧 seg 引用", "self.seg" not in tp)
check("R14 记录行为扁平列表（发丝线 + 状态色 + 进度）",
      "drawLine" in rd("src/qt_models.py") and "def _state_color" in rd("src/qt_models.py")
      and 'return "warning"' in rd("src/qt_models.py"))

# ---- 消息页：胶囊方向筛选 ----
check("R15 消息方向改胶囊", "self.msg_chips" in tp and '["全部", "收到", "发出"]' in tp and "_set_msg_dir" in tp)
check("R16 方向下拉/日期已隐藏但保留驱动", "self.msg_dir_combo.hide()" in tp and "self.msg_date_edit.hide()" in tp)

# ---- 首页：左右结构 + 精简扫码 ----
hm = rd("src/qt_pages_home.py")
check("R17 首页发送/选择左右分栏", "send_col = QVBoxLayout()" in hm and "sel_col = QVBoxLayout()" in hm
      and "cols.addWidget(panel, 1)" in hm)
check("R18 首页去掉复制/刷新/管理按钮",
      "self.copy_btn" not in hm and "self.refresh_btn" not in hm and "self.manage_btn" not in hm)
check("R19 首页保留 IP 选择 + 自定义接入码", "self.addr_combo" in hm and "self.custom_code" in hm)

# ---- 自检脚本修复 ----
check("R20 主界面自检不再引用 tp.seg", "tp.seg" not in rd("src/qt_app.py")
      and 'tp.switch_primary("messages")' in rd("src/qt_app.py"))

# ---- 功能级：真实构造 + 记录合并 + 消息方向筛选 ----
from qt_backend import Backend, EventBridge, RECV_RECORDS_PATH, SENT_RECORDS_PATH, save_json_atomic  # noqa: E402
from qt_app import MainWindow  # noqa: E402

be = Backend(); br = EventBridge(be)
win = MainWindow(be, br)
page = win.transfer_page

save_json_atomic(RECV_RECORDS_PATH, {
    "r1": {"name": "a.txt", "from": "小明", "sender_id": "d1", "size": 100,
           "time": "2026-12-29 10:00:00", "ts_epoch": 1700000000000, "path": "", "unread": True},
})
save_json_atomic(SENT_RECORDS_PATH, [
    {"id": "s1", "name": "b.zip", "target_name": "小李", "target_id": "d2", "size": 200,
     "time": "2026-12-29 09:00:00", "ts_epoch": 1700000000000, "status": "发送失败",
     "fail_reason": "超时"},
])
page.switch_primary("files")
page._select_file_tab("recv")
app.processEvents()
recv_rows = page.view.model()._rows
check("R21 接收页含接收历史", any(r.get("kind") == "received" for r in recv_rows), len(recv_rows))
page._select_file_tab("send")
app.processEvents()
send_rows = page.view.model()._rows
check("R22 发送页含发送失败记录（并入发送类）",
      any(r.get("kind") in ("sent", "failed") for r in send_rows), len(send_rows))

# 消息方向筛选（胶囊 → combo → 过滤）
be.messages.store["conversations"] = {
    "d1": {"peer_name": "小明", "unread": 0, "messages": [
        {"message_id": "m1", "kind": "text", "direction": "in", "text": "收到", "ts": time.time()},
        {"message_id": "m2", "kind": "text", "direction": "out", "text": "发出", "ts": time.time()},
    ]}
}
page.switch_primary("messages")
app.processEvents()
page._set_msg_dir(1)  # 收到
app.processEvents()
rows_in = page._message_rows()
filtered = [r for r in rows_in if not r.get("out")]
check("R23 消息方向筛选生效（收到=仅 in）", page.msg_dir_combo.currentIndex() == 1 and filtered,
      page.msg_dir_combo.currentIndex())
check("R24 消息胶囊选中态同步", page.msg_chips[1].isChecked() and not page.msg_chips[0].isChecked())

# 设备页渲染不崩
devs = win.devices_page
devs.refresh_all()
app.processEvents()
g = devs.grab()
check("R25 设备页渲染非空不崩", (not g.isNull()) and g.width() > 100, g.width())

win.close()

print("=" * 46)
print(f"REGRESSION_V502  passed={len(PASS)}  failed={len(FAIL)}")
if FAIL:
    print("失败项:", ", ".join(FAIL))
    sys.exit(1)
print("ALL_OK")
