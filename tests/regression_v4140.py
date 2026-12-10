# -*- coding: utf-8 -*-
"""V4.14 UI 专项回归（设备/消息时间线/更新日志的纯逻辑层）。

不依赖真实设备与网络；FlowLayout 用固定尺寸占位件验证换行数学；
_time_line_rows / _classify 以未绑定方式调用（无实例状态依赖）。
运行：py -3.13 tests/regression_v4140.py
"""
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication, QFrame  # noqa: E402
from PySide6.QtCore import QRect, QSize  # noqa: E402

app = QApplication.instance() or QApplication([])

import lan_core as core  # noqa: E402
from qt_widgets import FlowLayout  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  <{detail}>" if detail and not cond else ""))


# ---------- U-01 版本链路 ----------
check("U4140-01 版本链未回退（>=V4.14.0）", core.APP_VERSION != "V4.14.0" and "V4.14.0" in [e[0] for e in core.CHANGELOG], core.APP_VERSION)
check("U4140-02 CHANGELOG 保留 V4.14.0 段", "V4.14.0" in [e[0] for e in core.CHANGELOG], core.CHANGELOG[0][0])

# ---------- FlowLayout 换行数学 ----------


def flow_h(n_items, avail_w, min_w=300, item_w=300, item_h=60, hs=10, vs=10):
    host = QFrame()
    lay = FlowLayout(host, hspace=hs, vspace=vs, min_item_w=min_w)
    for _ in range(n_items):
        w = QFrame()
        w.setFixedSize(item_w, item_h)
        lay.addWidget(w)
    h = lay._do(QRect(0, 0, avail_w, 0), True)
    host.deleteLater()
    return h


# 1000 宽：cols=(1000+10)//310=3 → 5 件 2 行 → 60+10+60 + 底部 0 余 = 130
check("U4140-03 Flow 宽窗 3 列两行", flow_h(5, 1000) == 130, flow_h(5, 1000))
# 640 宽：cols=2 → 3 行 → 3*60+2*10=200
check("U4140-04 Flow 中窗自动换行", flow_h(5, 640) == 200, flow_h(5, 640))
# 240 窄于最小卡宽 → 单列 5 行 → 5*60+4*10=340（绝不横向溢出）
check("U4140-05 Flow 窄窗单列不溢出", flow_h(5, 240) == 340, flow_h(5, 240))
check("U4140-06 Flow 空列表高度 0", flow_h(0, 800) == 0, flow_h(0, 800))

# ---------- 消息时间线分组 / 合并 ----------
from qt_pages_transfer import TransferPage  # noqa: E402
from types import SimpleNamespace  # noqa: E402

_tp = SimpleNamespace()
NOW = time.time()
flat = [
    {"kind": "message", "pid": "p1", "title": "a", "subtitle": "Peer1 · 10:00",
     "out": False, "unread": False, "recalled": False, "time": NOW - 30,
     "message_id": "m-a", "raw": {"status": "delivered", "from_name": "Peer1"}},
    {"kind": "message", "pid": "p1", "title": "b", "subtitle": "Peer1 · 10:00",
     "out": False, "unread": False, "recalled": False, "time": NOW - 20,
     "message_id": "m-b", "raw": {"status": "delivered", "from_name": "Peer1"}},
    {"kind": "message", "pid": "p2", "title": "c", "subtitle": "Peer2 · 09:00",
     "out": True, "unread": False, "recalled": False, "time": NOW - 10,
     "message_id": "m-c", "raw": {"status": "failed", "from_name": "Peer2"}},
    {"kind": "message", "pid": "p3", "title": "d", "subtitle": "Peer3 · 昨天",
     "out": False, "unread": False, "recalled": False, "time": NOW - 90000,
     "message_id": "m-d", "raw": {"status": "delivered", "from_name": "Peer3"}},
]
tl = TransferPage._timeline_rows(_tp, flat)
days = [x for x in tl if x["kind"] == "day"]
msgs = [x for x in tl if x["kind"] == "msg"]
check("U4140-07 时间线含日期分组", len(days) >= 2 and days[0]["label"] != "",
      [d["label"] for d in days])
check("U4140-08 日期整体旧→新（今天块在最后）",
      tl is not None and msgs[-1]["text"] == "c", [m["text"] for m in msgs])
# p1 两条 5 秒内同向连发 → 第二条 merged
byid = {m["message_id"]: m for m in msgs}
check("U4140-09 连续同向消息合并", byid["m-b"]["merged"] is True
      and byid["m-a"]["merged"] is False)
check("U4140-10 组末条 group_last", byid["m-b"]["group_last"] is True
      and byid["m-a"]["group_last"] is False)
check("U4140-11 跨设备不合并", byid["m-c"]["merged"] is False)
check("U4140-12 状态字段透传", byid["m-c"]["status"] == "failed")

# ---------- 更新日志分类 ----------
from qt_dialogs import ChangelogDialog  # noqa: E402

_cl = SimpleNamespace()
cases = [("修复手机发送慢：xxx", "修复"), ("新增：接入码 4 位", "新增"),
         ("支持群聊回执", "新增"), ("统一设计令牌", "优化"),
         ("优化头像缓存", "优化"), ("若干说明", "其他")]
for line, want in cases:
    got = ChangelogDialog._classify(_cl, line)[0]
    check(f"U4140-13 分类 {want} ← {line[:8]}", got == want, got)

# ---------- 卡片折叠阈值 ----------
check("U4140-14 折叠保留条数常量", ChangelogDialog._FOLD_KEEP == 2)

print(f"\n==== V4.14 回归：{len(PASS)} PASS / {len(FAIL)} FAIL ====")
if FAIL:
    print("失败项：", "、".join(FAIL))
    sys.exit(1)
print("REGRESSION_V4140_OK")
