# -*- coding: utf-8 -*-
"""V5.3 全量专项回归：50 项升级点自检 + 24 场景取消/停止/撤回矩阵 + 缺陷检查。

运行：py -3.13 tests/regression_v530.py
数据全部落在隔离 JDROP_DATA_DIR；HTTP 用例起本地 127.0.0.1 临时服务。
"""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import queue
import re
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

os.environ["JDROP_DATA_DIR"] = tempfile.mkdtemp(prefix="j530reg_")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402
app = QApplication.instance() or QApplication([])

import lan_core as core  # noqa: E402
import qt_theme as th  # noqa: E402
import core.state_machine as sm  # noqa: E402
import net.cancel_registry as creg  # noqa: E402
from version_chain import chain_ok, vtuple  # noqa: E402

th.init_fonts(app)

PASS, FAIL = [], []
NOTES = []


def check(name, cond, detail=""):
    ok = bool(cond)
    (PASS if ok else FAIL).append(name)
    print(("PASS " if ok else "FAIL ") + name + (f"  <{detail}>" if detail and not ok else ""))


def rd(p: str) -> str:
    return (ROOT / p).read_text(encoding="utf-8-sig", errors="replace")


def _ui_smoke() -> bool:
    try:
        from qt_backend import Backend, EventBridge
        from qt_app import MainWindow
        be = Backend()
        win = MainWindow(be, EventBridge(be))
        ok = (win.statusbar.objectName() == "statusbar"
              and win.findChild(type(win.nav)) is not None
              and hasattr(win.home_page, "v3_queue")
              and hasattr(win.transfer_page, "v3_toolbar")
              and hasattr(win.devices_page, "v3_prop")
              and hasattr(win.settings_page, "v3_apply"))
        win.close()
        return ok
    except Exception as e:
        print("  _ui_smoke error:", e)
        return False


def post(port: int, path: str, body: dict | bytes, headers: dict | None = None):
    raw = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode("utf-8")
    hdr = {"Content-Type": "application/json", "Content-Length": str(len(raw))}
    if headers:
        hdr.update(headers)
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    conn.request("POST", path, body=raw, headers=hdr)
    resp = conn.getresponse()
    txt = resp.read().decode("utf-8", "replace")
    conn.close()
    try:
        return resp.status, json.loads(txt)
    except Exception:
        return resp.status, {"raw": txt}


def get(port: int, path: str):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    conn.request("GET", path)
    resp = conn.getresponse()
    txt = resp.read().decode("utf-8", "replace")
    conn.close()
    try:
        return resp.status, json.loads(txt)
    except Exception:
        return resp.status, {"raw": txt}


# ============================================================
# 0. 版本链路与全局守卫（A-04 / A-02）
# ============================================================
print("\n=== 0. 版本链路与全局守卫 ===")
_cok, _cdet = chain_ok("5.3.0.0")
check("A04 版本链整体 >= 5.3.0.0 且一致", _cok, _cdet)
check("A04 APP_VERSION >= V5.3.0", vtuple(core.APP_VERSION) >= vtuple("5.3.0"), core.APP_VERSION)
check("A04 CHANGELOG 含 V5.3.0 条目", "V5.3.0" in [e[0] for e in core.CHANGELOG], core.CHANGELOG[0][0])
check("A04 打包清单含 mobile_v3.html",
      'os.path.join(ROOT, "src", "mobile_v3.html")' in rd("build/JDrop_V4.10.spec"))
for mod in ("core.state_machine", "net.cancel_registry", "control_ui",
            "qt_theme_v3", "qt_shell_v530", "qt_pages_v530"):
    check(f"A04 hiddenimports 含 {mod}", mod in rd("build/JDrop_V4.10.spec"))

sd = rd("src/net/sender.py")
sv = rd("src/net/server.py")
hm = rd("src/qt_pages_home.py")
tp = rd("src/qt_pages_transfer.py")
dv = rd("src/qt_pages_devices.py")
sp = rd("src/qt_pages_settings.py")
qa = rd("src/qt_app.py")
mw = rd("src/mobile_web.py")
m3 = rd("src/mobile_v3.html")
tr = rd("src/transfer_router.py")
cr = rd("src/net/cancel_registry.py")

# ============================================================
# 1. T-01 ~ T-10 传输稳定性自检
# ============================================================
print("\n=== 1. T 传输稳定性 T-01 ~ T-10 ===")
check("T01 统一状态机模块存在且含迁移表/终态闸门",
      all(k in rd("src/core/state_machine.py")
          for k in ("LEGAL_TRANSITIONS", "TERMINAL_STATES", "def can_transition", "def transition")))
check("T01 TaskManager.update status 终态闸门",
      "is_terminal" in rd("src/core/tasks.py") and "can_transition" in rd("src/core/tasks.py"))
check("T02 ProgressWatchdog 看门狗接入 sender",
      "class ProgressWatchdog" in rd("src/core/state_machine.py")
      and "ProgressWatchdog" in sd and ".watch(" in sd and ".progress(" in sd)
check("T03 发送端连接超时与存活探测",
      "settimeout(" in sd and "conn.sock" in sd)
check("T04 接收端 hash 等待 15s + 中断快收口",
      "hash_done.wait(timeout=15)" in sv and "incoming_end" in sv
      and "cancel_tok.cancelled" in sv)
check("T05 内容寻址 .part 锁键与元数据格式统一",
      "def part_lock_key" in rd("src/net/files.py")
      and "def part_meta_dict" in rd("src/net/files.py")
      and "part_meta_dict(" in sv and "part_meta_dict(" in mw)
check("T06 网关 native-local 流式化（无整文件 copyfile）",
      "shutil.copyfile(" not in tr and "read(4 * 1024 * 1024)" in tr
      and "CANCELS.get" in tr)
check("T07 轮询渐进降频 2s→10s→30s",
      "POLL_BACKOFF = [2000, 10000, 30000]" in m3
      and "POLL_BACKOFF[POLL_STEP]" in m3)
check("T08 分片位图与心跳状态返回",
      '"bitmap": bitmap' in mw and '"last_heartbeat"' in mw
      and "up[\"touched\"]" in mw)
check("T09 速率自适应块大小（1/4/8MiB + 锁定）",
      "def adaptive_chunk_size" in sd and "chunk_size_lock" in sd)
check("T10 事件序号与任务代次",
      "class EventSequencer" in rd("src/core/state_machine.py")
      and '"seq": seq' in rd("src/core/tasks.py") and '"epoch":' in rd("src/core/tasks.py"))

# ============================================================
# 2. C-01 ~ C-12 撤回 / 停止 / 取消闭环自检
# ============================================================
print("\n=== 2. C 撤回/停止/取消 C-01 ~ C-12 ===")
check("C01 /api/transfer/cancel 路由与双向通知",
      'path == "/api/transfer/cancel"' in sv and "def cancel_remote" in cr
      and "def _handle_transfer_cancel" in sv)
check("C02 /api/m/upload/cancel 与 upload_cancel",
      '"/api/m/upload/cancel"' in mw and "def upload_cancel" in mw)
check("C03 CancelToken 贯穿发送/接收/网关/暂停等待",
      "def sleep(self, seconds" in rd("src/core/state_machine.py")
      and "def _await_pause_release(self, key: str, token=None)" in sv
      and "cancel_tok = creg.register_upload" in sv
      and "CANCELS.get" in sd and "CANCELS.get" in tr)
check("C04 跨网关取消传播与 outbox 清理",
      "cancel_remote(" in tr and "outbox_ids" in tr)
check("C05 撤回状态机 + TTL + 回调 + 撤销",
      "class RecallManager" in rd("src/core/state_machine.py")
      and 'path == "/api/recall/callback"' in sv
      and 'path == "/api/recall/cancel"' in sv
      and "recall_callback(" in sv)
check("C06 接收行改为停止接收按钮",
      "停止接收" in hm and "停止接收" in tp and "def stop_receive" in rd("src/control_ui.py"))
check("C07 统一操作列（暂停/停止/详情/撤回申请）",
      "stop_send" in tp and "stop_recv" in tp and "撤销撤回请求" in tp)
check("C08 二次确认策略 >50% 或 >100MiB",
      "CONFIRM_PERCENT = 50" in rd("src/control_ui.py")
      and "CONFIRM_SIZE = 100 * 1024 * 1024" in rd("src/control_ui.py"))
check("C09 撤回真实状态与剩余时间",
      "等待对方确认（5 分钟内有效）" in tp and "recall_pending" in rd("src/control_ui.py"))
check("C10 后端同步取消与撤回结果事件",
      all(k in rd("src/qt_backend.py") for k in
          ("transfer_cancelled", "recall_result", "recall_request_in", "incoming_end")))
check("C11/C12 回归矩阵与故障注入脚本存在",
      Path(ROOT / "tests/regression_v530.py").is_file()
      and Path(ROOT / "tests/regression_v530_mobile.js").is_file())

# ============================================================
# 3. M-01 ~ M-12 手机端重做自检
# ============================================================
print("\n=== 3. M 手机端 M-01 ~ M-12 ===")
check("M01 底部四 Tab 原生 App 结构",
      all(f'id="pg-{k}"' in m3 for k in ("transfer", "send", "recv", "me"))
      and 'class="tabbar"' in m3)
check("M02 品牌蓝 #007AFF / 暗色 #0A84FF + safe-area",
      "--pri:#007AFF" in m3 and "--pri:#0A84FF" in m3
      and "safe-area-inset-bottom" in m3 and "viewport-fit=cover" in m3)
check("M03 任务详情抽屉 + 可读错误",
      'id="drawer"' in m3 and "readableError" in m3)
check("M04 桌面手机互传弹窗含在途任务面板",
      "open_mobile_dialog" in qa and "def refresh_tasks" in rd("src/qt_mobile_dialog.py")
      and "手机在途任务" in rd("src/qt_mobile_dialog.py"))
check("M05 无障碍标签与无 emoji",
      "aria-label" in m3 and "aria-live" in m3
      and not re.search(r"[\U0001F300-\U0001FAFF]", m3))
check("M06 单任务代次锁 + AbortController",
      "run.gen !== gen" in m3 and "new AbortController()" in m3
      and "signal:ac.signal" in m3)
check("M07 有限退避重试（无无限递归）",
      "MAX_RETRY = 5" in m3 and "MAX_BACKOFF = 16" in m3
      and "retry();return;" not in m3 and "const retry=async" not in m3)
check("M08 双循环互斥 + 队列批量操作",
      "if(run.ac) return" in m3 and "clearStage" in m3)
check("M09 内容指纹绑定续传",
      "file.slice(0, 65536)" in m3 and "fingerprintOf" in m3
      and "loadSaved()" in m3)
check("M10 下载 AbortController 与 mark_fetched 语义",
      "function cancelDownload" in m3 and "mark_fetched" in mw)
check("M11 手机上传服务端加固（30min 孤儿清理 + 位图 + 即时取消）",
      "UPLOAD_STALE = 30 * 60" in mw and '"bitmap": bitmap' in mw
      and "def upload_cancel" in mw)
check("M12 手机端 Node 行为回归脚本",
      Path(ROOT / "tests/regression_v530_mobile.js").is_file()
      and "MOBILE_V530" in rd("tests/regression_v530_mobile.js"))

# ============================================================
# 4. U-01 ~ U-12 桌面 UI 重构自检
# ============================================================
print("\n=== 4. U 桌面 UI U-01 ~ U-12 ===")
check("U01 主色归一 #007AFF / #0A84FF",
      th.palette("light")["PRIMARY"] == "#007AFF"
      and th.palette("dark")["PRIMARY"] == "#0A84FF"
      and "#006D66" not in rd("src/qt_theme.py"))
check("U02 设计系统 v3 密度令牌",
      Path(ROOT / "src/qt_theme_v3.py").is_file()
      and "H_BTN" in rd("src/qt_theme.py") and "PAGE_PAD_H" in rd("src/qt_theme.py"))
check("U03 六层桌面框架 + 几何记忆",
      all(k in qa for k in ("cmdbar", "DesktopNav", "ShellStatusBar", "_restore_geometry")))
check("U04 7 列发送队列表格 + QR 默认折叠",
      'COLS = ["文件", "大小", "目标", "状态", "进度", "速度 / 剩余", "操作"]'
      in rd("src/qt_pages_v530.py")
      and "hp._toggle_qr()" in rd("src/qt_pages_v530.py"))
check("U05 传输管理器单行工具栏 + 批量操作",
      "def batch_cancel" in rd("src/qt_pages_transfer.py")
      and "批量停止" in rd("src/qt_pages_transfer.py")
      and "批量删除" in rd("src/qt_pages_transfer.py"))
check("U06 设备属性面板 + 列表/网格切换",
      "class DevicePropertyPanel" in rd("src/qt_pages_v530.py")
      and "def toggle_mode" in rd("src/qt_pages_v530.py"))
check("U07 设置应用/撤销条（真实回滚快照）",
      "class SettingsApplyBar" in rd("src/qt_pages_v530.py")
      and "cfgmod.save_config(snap)" in rd("src/qt_pages_v530.py"))
check("U08 更新日志分行只上下滑（U-40 不回退）",
      "ScrollBarAlwaysOff" in rd("src/qt_dialogs.py")
      and "setWordWrap(True)" in rd("src/qt_dialogs.py"))
check("U09 键盘快捷键与系统集成",
      "def install_shortcuts" in rd("src/qt_shell_v530.py")
      and "Ctrl+K" in rd("src/qt_shell_v530.py")
      and Path(ROOT / "src/system_integration.py").is_file())
check("U10 进度事件原位更新（增量签名比对）",
      "incoming_progress" in rd("src/qt_backend.py")
      and "_sig" in rd("src/qt_pages_v530.py"))
check("U11 light/dark 视觉回归截图目录",
      (ROOT / "tests/shots/v530").is_dir()
      and len(list((ROOT / "tests/shots/v530").glob("*.png"))) >= 10)
check("U12 UI 走查脚本与截图门禁",
      Path(ROOT / "tests/ui_v530_check.py").is_file()
      and Path(ROOT / "tests/run_all.py").is_file())

# ============================================================
# 5. 24 场景取消 / 停止 / 撤回矩阵（C-11 运行时）
# ============================================================
print("\n=== 5. C-11 24 场景取消/停止/撤回矩阵 ===")
REG = sm.StateRegistry()
SEQ = sm.EventSequencer()
CAN = sm.CancelRegistry()
CALLBACKS = []
REC = sm.RecallManager(ttl=0.08, on_callback=CALLBACKS.append)

# 建本地 HTTP 服务，覆盖 C-01 / C-02 / C-05 真实端点
tmp = tempfile.TemporaryDirectory()
troot = Path(tmp.name)
share = troot / "share"
share.mkdir()
for name in ("CONFIG_PATH", "SENT_RECORDS_PATH", "TASKS_PATH", "MESSAGES_PATH",
             "GRANTS_PATH", "REQUESTS_PATH", "QUOTA_PATH", "RECV_RECORDS_PATH",
             "RECALL_PENDING_PATH"):
    setattr(core, name, troot / (name.lower() + ".json"))
core.RECALL_PENDING_PATH.write_text("{}", encoding="utf-8")
core.RECV_RECORDS_PATH.write_text("{}", encoding="utf-8")

evq = queue.Queue()
cfg = {"device_id": "dev-self", "share_dir": str(share), "receive_mode": "open",
       "quota_threshold_mb": 10, "single_file_max_gb": 20, "archive_by_category": False}
ctx = SimpleNamespace(cfg=cfg, device_id="dev-self", host_name="回归机", event_queue=evq,
                      discovery=SimpleNamespace(interfaces=(), resolve_target=lambda pid: None),
                      quota=core.QuotaManager(cfg, path=troot / "quota.json"))
from mobile_web import MobileWebManager  # noqa: E402
mgr = MobileWebManager(ctx)
ctx.mobile = mgr
srv = core.StrictHTTPServer(("127.0.0.1", 0), core.make_handler(ctx))
srv.daemon_threads = True
threading.Thread(target=srv.serve_forever, daemon=True).start()
PORT = srv.server_address[1]

# 1 等待审批取消
CAN.get("s01").cancel("user_cancel")
check("S01 等待审批取消可中断", CAN.get("s01", False).cancelled)
# 2 暂停中取消
REG.transition("s02", sm.ST_PAUSED)
check("S02 暂停中取消 → 已取消", REG.transition("s02", sm.ST_CANCELLED))
# 3 传输中取消
REG.transition("s03", sm.ST_TRANSFERRING)
check("S03 传输中取消 → 已取消", REG.transition("s03", sm.ST_CANCELLED))
# 4 接收端停止 + 终态闸门
REG.transition("s04", sm.ST_TRANSFERRING)
check("S04 接收端停止 → 已停止接收", REG.transition("s04", sm.ST_STOPPED_RECV))
check("S04b 停止后禁止回写传输中", not REG.transition("s04", sm.ST_TRANSFERRING))
# 5 双网关取消（通知本地服务端 /api/transfer/cancel）
st, res = post(PORT, "/api/transfer/cancel", {"task_id": "gw-1", "reason": "user_cancel"})
check("S05 双网关取消端点 200 且幂等",
      st == 200 and res.get("ok") and post(PORT, "/api/transfer/cancel",
                                          {"task_id": "gw-1", "reason": "user_cancel"})[0] == 200)
# 6 手机取消（真实会话 + /api/m/upload/cancel）
import io  # noqa: E402
pair = mgr.new_pair_code()
oke, code, pdata = mgr.exchange(pair["code"], "回归手机", "127.0.0.1", "test-ua")
sess = mgr.sessions[pdata["session_id"]]
token = pdata["token"]
blob = b"x" * 8192
okc, code, dinit = mgr.upload_init(sess, "phone.bin", len(blob), ["dev-target"])
okc, code, dchunk = mgr.upload_chunk(sess, dinit["upload_id"], 0, io.BytesIO(blob[:4096]), 4096)
st, res = post(PORT, "/api/m/upload/cancel", {"upload_id": dinit["upload_id"]},
               {"X-M-Token": token})
check("S06 手机上传取消即时释放", st == 200 and res.get("ok") is True,
      f"st={st} res={res}")
# 7 撤回同意 + 回调
CALLBACKS.clear()
ok_new, st_rec = REC.start("f07", "sender-7", "a.bin")
check("S07 撤回同意 → 已同意并回调",
      ok_new and REC.confirm("f07", "sender-7", True) == sm.RECALL_AGREED
      and len(CALLBACKS) == 1 and CALLBACKS[-1]["state"] == sm.RECALL_AGREED)
# 8 撤回拒绝 + 回调
CALLBACKS.clear()
REC.start("f08", "sender-8", "b.bin")
check("S08 撤回拒绝 → 已拒绝并回调",
      REC.confirm("f08", "sender-8", False) == sm.RECALL_REFUSED
      and len(CALLBACKS) == 1 and CALLBACKS[-1]["state"] == sm.RECALL_REFUSED)
# 9 撤回过期 + 回调
CALLBACKS.clear()
REC.start("f09", "sender-9", "c.bin")
time.sleep(0.11)
expired = REC.sweep()
check("S09 撤回过期 → 已过期并回调",
      len(expired) == 1 and CALLBACKS and CALLBACKS[-1]["state"] == sm.RECALL_EXPIRED)
# 10 撤回离线挂起（TTL 内仍待确认）
REC2 = sm.RecallManager(ttl=300.0)
REC2.start("f10", "sender-10", "d.bin")
info = REC2.pending_info("f10", "sender-10")
check("S10 撤回离线挂起显示剩余时间",
      info is not None and info["state"] == sm.RECALL_PENDING and info["remaining"] > 290)
# 11 取消后立即重试续传（代次重置）
REG.transition("s11", sm.ST_TRANSFERRING)
REG.mark_terminal("s11", sm.ST_CANCELLED)
SEQ.accept("s11", 1, terminal=True)
REG.clear("s11"); CAN.clear("s11"); SEQ.reset("s11")
REG.bump("s11")
check("S11 取消后重试续传可重新进入传输中", REG.transition("s11", sm.ST_TRANSFERRING))
# 12 取消与回调竞态（终态闸门不回写）
REG.mark_terminal("s12", sm.ST_CANCELLED)
r12 = []
def _race12():
    for _ in range(30):
        r12.append(REG.transition("s12", sm.ST_TRANSFERRING))
threads = [threading.Thread(target=_race12) for _ in range(4)]
[t.start() for t in threads]; [t.join() for t in threads]
check("S12 取消与回调竞态不回写终态", not any(r12))
# 13 取消与 task_terminal 竞态
SEQ.next("s13", 1)
SEQ.accept("s13", 1, 1, terminal=True)
check("S13 终态事件落定后忽略迟到进度",
      not SEQ.accept("s13", 2, 1) and not SEQ.accept("s13", 1, 1))
# 14 重复取消幂等
tok14 = CAN.get("s14", False) or CAN.get("s14")
check("S14 重复取消幂等", tok14.cancel("user_cancel") is True
      and tok14.cancel("user_cancel") is False)
# 15 跨进程重启后终态保持（TaskManager 落盘 + 重新加载）
import core.tasks as taskmod  # noqa: E402
taskmod.TASKS_PATH = troot / "tasks.json"
tm1 = taskmod.TaskManager(evq)
t15 = tm1.create_task("send", "dev-a", "A", "127.0.0.1", 8765,
                      [{"name": "重启保持.bin", "size": 1024, "done_bytes": 0}])
tid15 = t15["task_id"]
tm1.update(tid15, status="已取消", message="已取消")
tm2 = taskmod.TaskManager(evq)
check("S15 重启后终态保持",
      tm2.get(tid15).get("status") == "已取消"
      and not tm2.update(tid15, status="传输中"))
# 16 CancelToken.sleep 可中断 <0.5s
tok16 = CAN.get("s16")
t0 = time.monotonic()
threading.Thread(target=lambda: (time.sleep(0.05), tok16.cancel("user_cancel"))).start()
interrupted = tok16.sleep(5.0)
check("S16 CancelToken.sleep 0.5s 内响应",
      interrupted is False and (time.monotonic() - t0) < 0.5)
# 17 暂停等待可中断（等价 _await_pause_release 语义）
tok17 = CAN.get("s17")
threading.Thread(target=lambda: (time.sleep(0.05), tok17.cancel("receiver_stop"))).start()
check("S17 暂停等待响应 receiver_stop", tok17.wait(0.5) and tok17.reason == "receiver_stop")
# 18 网关 outbox 取消清理（静态 + 服务端事件核对）
check("S18 outbox 取消清理链路存在", "outbox_ids" in tr and "cancel_remote" in tr)
# 19 旧对端降级（404 → legacy_peer）
from http.server import BaseHTTPRequestHandler, HTTPServer  # noqa: E402
class _Legacy(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.send_response(404); self.end_headers()
    def log_message(self, *args):
        pass
legacy = HTTPServer(("127.0.0.1", 0), _Legacy)
threading.Thread(target=legacy.serve_forever, daemon=True).start()
d19 = creg.cancel_remote("127.0.0.1", legacy.server_address[1], {"task_id": "legacy"})
legacy.shutdown()
check("S19 旧对端 404 安全降级", d19.get("reason") == "legacy_peer", str(d19))
# 20 取消释放配额与 .part
parts_before = list(share.glob("*.part"))
pair2 = mgr.new_pair_code()
oke2, code, pdata2 = mgr.exchange(pair2["code"], "回归手机2", "127.0.0.1", "test-ua")
sess2 = mgr.sessions[pdata2["session_id"]]
okc, code, d20 = mgr.upload_init(sess2, "cancel-quota.bin", 65536, ["dev-target"])
mgr.upload_chunk(sess2, d20["upload_id"], 0, io.BytesIO(b"z" * 16384), 16384)
post(PORT, "/api/m/upload/cancel", {"upload_id": d20["upload_id"]},
     {"X-M-Token": pdata2["token"]})
with mgr.lock:
    gone = d20["upload_id"] not in mgr.uploads
check("S20 取消后上传登记与 .part 即时释放",
      gone and len(list(share.glob("*.part"))) == len(parts_before))
# 21 乱序事件丢弃
SEQ.reset("s21")
SEQ.next("s21", 1); SEQ.accept("s21", 2, 1)
check("S21 乱序进度事件丢弃", not SEQ.accept("s21", 1, 1))
# 22 代次 epoch 过期迁移拒绝
REG.transition("s22", sm.ST_TRANSFERRING, epoch=REG.bump("s22"))
ep = REG.epoch("s22")
REG.bump("s22")
check("S22 过期代次迁移拒绝", not REG.transition("s22", sm.ST_CANCELLED, epoch=ep))
# 23 /api/recall/callback 事件入队
st, res = post(PORT, "/api/recall/callback",
               {"file_id": "f23", "sender_id": "s23", "state": sm.RECALL_AGREED})
evs = []
while not evq.empty():
    evs.append(evq.get_nowait())
check("S23 撤回回调推进 UI 事件",
      st == 200 and any(e.get("type") == "recall_result" and e.get("file_id") == "f23"
                        for e in evs))
# 24 8 并发取消注入压力（无异常、无令牌泄漏）
errs = []
toks = [CAN.get(f"stress-{i}") for i in range(8)]
def _stress(i):
    try:
        toks[i].cancel("user_cancel")
        assert not toks[i].sleep(0.01)
        REG.transition(f"stress-{i}", sm.ST_TRANSFERRING)
        REG.mark_terminal(f"stress-{i}", sm.ST_CANCELLED)
        assert not REG.transition(f"stress-{i}", sm.ST_TRANSFERRING)
        CAN.clear(f"stress-{i}")
    except Exception as e:
        errs.append(str(e))
ts = [threading.Thread(target=_stress, args=(i,)) for i in range(8)]
[t.start() for t in ts]; [t.join() for t in ts]
leak = [k for k in CAN._tokens if k.startswith("stress-")]
check("S24 8 并发取消注入无异常/无槽泄漏", not errs and not leak, f"{errs} {leak}")

srv.shutdown()
tmp.cleanup()

# ============================================================
# 6. A-01 ~ A-04 架构与发布 + 缺陷自检
# ============================================================
print("\n=== 6. A 架构/回归 A-01 ~ A-04 与缺陷自检 ===")
check("A01 统一控制面三件套齐全",
      Path(ROOT / "src/core/state_machine.py").is_file()
      and Path(ROOT / "src/net/cancel_registry.py").is_file()
      and Path(ROOT / "src/control_ui.py").is_file())
check("A02 全量回归入口 run_all.py", Path(ROOT / "tests/run_all.py").is_file())
check("A03 基准说明存在（release_notes_v53x）",
      any((ROOT / "build").glob("release_notes_v53*.md")))
check("A04 发布说明与 SHA256SUMS 生成",
      any((ROOT / "build").glob("release_notes_v53*.md"))
      and Path(ROOT / "dist/SHA256SUMS.txt").is_file())
check("BUG 无 Tk 残留", "import tkinter" not in "".join(
      p.read_text(encoding="utf-8-sig", errors="replace")
      for p in (ROOT / "src").rglob("*.py")))
check("BUG 主窗口可实例化且无异常", _ui_smoke())

print("\n" + "=" * 60)
print(f"REGRESSION_V530  passed={len(PASS)}  failed={len(FAIL)}")
if FAIL:
    print("FAILED ITEMS:")
    for x in FAIL:
        print("  - " + x)
    sys.exit(1)
print("V530_ALL_OK")
