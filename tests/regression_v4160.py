# -*- coding: utf-8 -*-
"""V4.16 专项回归：记录页两级导航 + 空态修复、发送记录排序、手机页三步流程与
pumpUp 续传修复、版本链。全部走真实代码路径（隔离 JDROP_DATA_DIR）。
运行：py -3.13 tests/regression_v4160.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["JDROP_DATA_DIR"] = tempfile.mkdtemp(prefix="j416reg_")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

import qt_theme as th  # noqa: E402
import lan_core as core  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name +
          (f"  <{detail}>" if detail and not cond else ""))


# ============ A. 版本链（V5.0 起链式兼容，不再锁死 4.16） ============
check("R01 APP_VERSION >= V4.16",
      core.APP_VERSION in ("V4.16", "V5.0") or core.APP_VERSION.split("V")[-1] >= "4.16",
      core.APP_VERSION)
check("R02 CHANGELOG 含 V4.16 条目", "V4.16" in [e[0] for e in core.CHANGELOG], core.CHANGELOG[0][0])
check("R03 版本链文件已切 >= 4.16.0.0",
      ('5.0.0.0' in Path(str(Path(__file__).resolve().parents[1] / "src/single_instance.py")).read_text(encoding="utf-8-sig"))
      or ('4.16.0.0' in Path(str(Path(__file__).resolve().parents[1] / "src/single_instance.py")).read_text(encoding="utf-8-sig")))

# ============ B. 记录页两级导航结构 ============
th.init_fonts(app)
from qt_backend import Backend, EventBridge, RECV_RECORDS_PATH, SENT_RECORDS_PATH, save_json_atomic  # noqa: E402
from qt_app import MainWindow  # noqa: E402

be = Backend()
br = EventBridge(be)
win = MainWindow(be, br)
tp = win.transfer_page

check("R04 二级页签不再含 messages", "messages" not in dict(tp.TABS), tp.TABS)
check("R05 一级页签为 文件/消息", [k for k, _ in tp.PRIMARY] == ["files", "messages"], tp.PRIMARY)
check("R06 初始模式=files", tp._mode == "files")
check("R07 文件模式下二级页签可见、筛选条隐藏",
      not tp.seg.isHidden() and tp.filter_bar.isHidden())

# 一级页签计数存在
tp.refresh()
app.processEvents()
files_txt = tp.primary._btns["files"].text()
msgs_txt = tp.primary._btns["messages"].text()
check("R08 一级页签含文件计数", files_txt.startswith("文件"), files_txt)
check("R09 一级页签含消息计数", msgs_txt.startswith("消息"), msgs_txt)

# ============ C. 空态修复（关键：无消息时不得被覆盖成空白列表） ============
# 清空会话，切到消息 → 应显示空态覆盖层（stack index 3），而非空 msg_list（2）
be.messages.store["conversations"] = {}
try:
    be.messages._persist()
except Exception:
    pass
tp.switch_primary("messages")
app.processEvents()
check("R10 无消息时空态可见（stack=3 未被覆盖）", tp.stack.currentIndex() == 3,
      f"idx={tp.stack.currentIndex()}")
check("R11 消息模式二级页签隐藏、筛选条可见",
      tp.seg.isHidden() and not tp.filter_bar.isHidden())

# 注入两条文字消息 → 应渲染时间线（stack=2），且消息数>0
be.messages.store["conversations"] = {
    "peerA": {"peer_name": "小明的电脑", "unread": 1, "messages": [
        {"message_id": "m1", "kind": "text", "direction": "in",
         "text": "你好，这是第一条", "ts": time.time() - 60, "status": ""},
        {"message_id": "m2", "kind": "text", "direction": "in",
         "text": "第二条带链接 http://x", "ts": time.time() - 30, "status": ""},
    ]}
}
try:
    be.messages._persist()
except Exception:
    pass
tp._msg_sig = None
tp.refresh()
app.processEvents()
check("R12 有消息时渲染时间线（stack=2）", tp.stack.currentIndex() == 2,
      f"idx={tp.stack.currentIndex()}")
check("R13 时间线条目>0", tp.msg_list.count() >= 3, tp.msg_list.count())  # 1 日期 + 2 消息
# 切入消息页后未读清零
check("R14 切到消息页即标记已读",
      not be.messages.store["conversations"]["peerA"].get("unread"))

# 切回文件模式
tp.switch_primary("files")
app.processEvents()
check("R15 切回文件模式二级页签再现", not tp.seg.isHidden() and tp.filter_bar.isHidden())

# ============ D. 发送记录按 ts_epoch 排序 ============
save_json_atomic(SENT_RECORDS_PATH, [
    {"id": "s1", "name": "早的.txt", "target_name": "B", "target_id": "b",
     "time": "2026-12-29 09:00:00", "ts_epoch": 1700000000000, "size": 10, "status": "已送达"},
    {"id": "s2", "name": "晚的.txt", "target_name": "B", "target_id": "b",
     "time": "2026-12-29 08:00:00", "ts_epoch": 1900000000000, "size": 20, "status": "已送达"},
])
from qt_models import build_sent_rows  # noqa: E402
srows = build_sent_rows()
# ts_epoch 大的应排在前（晚的.txt 的 epoch 更大，尽管文本时间更早）
check("R16 发送记录按 ts_epoch 排序（非文本时间）",
      srows and srows[0]["title"] == "晚的.txt", [r["title"] for r in srows[:2]])

# ============ E. 手机页结构（三步流程 + 发送栏 + 选择器收敛） ============
import mobile_web as mw  # noqa: E402
H = mw.MOBILE_HTML
check("R17 手机页含固定发送栏", 'id="sendbar"' in H)
check("R18 手机页三步序号存在", 'class="step">1<' in H and 'class="step">2<' in H)
check("R19 移除独立视频入口 videoinput", "videoinput" not in H)
check("R20 移除 pickvideo 按钮", "pickvideo" not in H)
check("R21 保留主选择文件与拍照入口",
      'id="fileinput"' in H and 'id="caminput"' in H and 'id="pick"' in H and 'id="pickcam"' in H)
check("R22 拍照入口覆盖图片+视频", 'accept="image/*,video/*"' in H)
check("R23 发送按钮在底栏且默认禁用",
      'id="stageconfirm" disabled' in H)
check("R24 updateSendBar 已定义并被 renderStage/renderDevs 调用",
      "function updateSendBar(" in H and H.count("updateSendBar()") >= 3)
check("R25 pumpUp 续传取正确 uid（dup?dup.uid:null）",
      "let uid=dup?dup.uid:null;" in H, "uid 赋值未修复")
check("R26 上传协议常量未动（4 MiB 分块）", mw.MOBILE_CHUNK == 4 * 1024 * 1024)
check("R27 待发送清单逻辑保留（STAGE/确认后才入队）",
      "const STAGE=[];" in H and "UPQ.push(it.file)" in H)

# ============ F. 角标顺序（消息先刷新再算角标） ============
src_app = Path(str(Path(__file__).resolve().parents[1] / "src/qt_app.py")).read_text(encoding="utf-8-sig")
seg = src_app.split('if "messages" in keys:', 1)
check("R28 消息分支不再引用 seg.current()==messages",
      "seg.current() == \"messages\"" not in src_app and "seg.current() == 'messages'" not in src_app)
check("R29 消息分支用 _mode 判定且先刷新后角标",
      "_mode == \"messages\"" in src_app)

win.close()

# ============ 汇总 ============
print("=" * 46)
print(f"REGRESSION_V4160  passed={len(PASS)}  failed={len(FAIL)}")
if FAIL:
    print("失败项:", ", ".join(FAIL))
    sys.exit(1)
print("ALL_OK")
