# -*- coding: utf-8 -*-
"""V5.0.3 专项回归：记录页「点接收/发送显示聊天记录」重大 bug 修复 + 台账加固 + 发送稳定性。
运行：py -3.13 tests/regression_v503.py
"""
import os
import io
import sys
import json
import time
import tempfile
from pathlib import Path

os.environ["JDROP_DATA_DIR"] = tempfile.mkdtemp(prefix="j503reg_")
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
check("R01 APP_VERSION >= V5.0.3", core.APP_VERSION.split("V")[-1] >= "5.0.3", core.APP_VERSION)
check("R02 CHANGELOG 含 V5.0.3", "V5.0.3" in [e[0] for e in core.CHANGELOG], core.CHANGELOG[0][0])
sys.path.insert(0, str(ROOT / "tests"))
from version_chain import chain_ok  # noqa: E402
_cok, _cdet = chain_ok("5.0.3.0")
check("R03 版本链 >= 5.0.3.0 且一致", _cok, _cdet)

# ---- refresh 防滞留（安全索引 + try/except）----
tp_src = rd("src/qt_pages_transfer.py")
check("R04 refresh 先按模式同步可见性+安全索引",
      "self.chip_row.setVisible(is_files)" in tp_src and "self.stack.setCurrentIndex(0)      # 安全默认" in tp_src)
check("R05 refresh 文件分支有兜底 except（异常不残留消息列表）",
      "except Exception as e:" in tp_src and "记录加载失败" in tp_src)

# ---- 台账加固 ----
qm = rd("src/qt_models.py")
check("R06 build_received_rows 跳过非字典 + 校验 dict",
      "if not isinstance(data, dict):" in qm and "if not isinstance(r, dict):" in qm)
check("R07 build_sent_rows 跳过非字典 + 校验 list",
      "if not isinstance(data, list):" in qm)
check("R08 _safe_size 兜底非法 size", "def _safe_size(v)" in qm)

# ---- 发送稳定性 ----
sd = rd("src/net/sender.py")
check("R09 瞬态重试提升到 4 次", "for attempt in range(4):" in sd and "if not transient or attempt == 3:" in sd)
check("R10 退避封顶 4 秒", "delay = min(4.0, 1.0 * (2 ** attempt))" in sd)

# ---- 功能级：真实复现「损坏数据 + 模式切换」不再显示聊天记录 ----
from qt_backend import Backend, EventBridge, RECV_RECORDS_PATH, SENT_RECORDS_PATH  # noqa: E402
from qt_app import MainWindow  # noqa: E402

be = Backend(); br = EventBridge(be); win = MainWindow(be, br)
page = win.transfer_page

# 注入损坏台账（非字典条目 + 非法 size），并准备消息
io.open(RECV_RECORDS_PATH, "w", encoding="utf-8").write(json.dumps({
    "good1": {"name": "a.txt", "from": "小明", "sender_id": "d1", "size": 100,
              "time": "2026-12-29 10:00:00", "ts_epoch": 1700000000000, "path": "", "unread": True},
    "bad_str": "NOT_A_DICT",
    "bad_size": {"name": "b.txt", "size": "abc", "from": "x", "time": "t", "ts_epoch": "NaN"},
}))
io.open(SENT_RECORDS_PATH, "w", encoding="utf-8").write(json.dumps([
    {"id": "s1", "name": "c.zip", "target_name": "小李", "target_id": "d2", "size": 200,
     "time": "2026-12-29 09:00:00", "ts_epoch": 1700000000000, "status": "已送达"},
    "NOT_A_DICT",
]))
be.messages.store["conversations"] = {"d1": {"peer_name": "钟玉良", "unread": 1, "messages": [
    {"message_id": "m1", "kind": "text", "direction": "in", "text": "你好", "ts": time.time()}]}}
app.processEvents()


def widget():
    cw = page.stack.currentWidget()
    return ("empty" if cw is page.empty else "view" if cw is page.view
            else "msg_list" if cw is page.msg_list else "empty_msg" if cw is page.empty_msg else "?")

# 关键 bug 路径：先进消息，再切回文件
page.switch_primary("messages"); app.processEvents()
check("R11 消息模式显示 msg_list", widget() == "msg_list", widget())
page.switch_primary("files"); app.processEvents()
check("R12 【核心】损坏数据下切回文件不再显示聊天记录", widget() == "view", widget())
check("R13 接收页只计入合法记录（跳过坏记录）", page.view.model().rowCount() == 2,
      page.view.model().rowCount())
page._select_file_tab("send"); app.processEvents()
check("R14 发送页显示发送记录（非消息）", widget() == "view" and page.view.model().rowCount() == 1,
      (widget(), page.view.model().rowCount()))

# 空 tab 也绝不显示消息
io.open(RECV_RECORDS_PATH, "w", encoding="utf-8").write("{}")
io.open(SENT_RECORDS_PATH, "w", encoding="utf-8").write("[]")
page._select_file_tab("recv"); app.processEvents()
check("R15 无记录时显示空态（非消息列表）", widget() == "empty", widget())

win.close()

print("=" * 46)
print(f"REGRESSION_V503  passed={len(PASS)}  failed={len(FAIL)}")
if FAIL:
    print("失败项:", ", ".join(FAIL))
    sys.exit(1)
print("ALL_OK")
