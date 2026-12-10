# -*- coding: utf-8 -*-
"""V4.15 专项回归：字体系统、统一设备视图模型、弹窗一致性、诊断结构化。

全部断言基于真实代码路径与可复现输入，不使用虚假业务数据（注入对象仅在
JDROP_DATA_DIR 隔离环境内构造，运行后自动销毁）。
运行：py -3.13 tests/regression_v4150.py
"""
import os
import sys
import tempfile
import time
from pathlib import Path

os.environ["JDROP_DATA_DIR"] = tempfile.mkdtemp(prefix="j415reg_")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402
from PySide6.QtGui import QFontDatabase  # noqa: E402

app = QApplication.instance() or QApplication([])

import qt_theme as th  # noqa: E402
import lan_core as core  # noqa: E402
import qt_device_card as dcard  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  <{detail}>" if detail and not cond else ""))


# ============ A. 版本与令牌 ============
check("R01 版本未回退（>=V4.15.0）", core.APP_VERSION in ("V4.15.0","V4.15.1") or core.APP_VERSION.split("V")[-1] >= "4.15.1", core.APP_VERSION)
check("R02 CHANGELOG 保留 V4.15.0 段", "V4.15.0" in [e[0] for e in core.CHANGELOG], core.CHANGELOG[0][0])
check("R03 字号层级符合规范", (th.FONT_LG, th.FONT_MD, th.FONT_BASE, th.FONT_SM, th.FONT_XS)
      == (20, 16, 14, 13, 12), (th.FONT_LG, th.FONT_MD, th.FONT_BASE, th.FONT_SM, th.FONT_XS))
check("R04 语义别名同源", th.FONT_PAGE == th.FONT_LG and th.FONT_BODY == th.FONT_BASE
      and th.FONT_SECTION == th.FONT_MD)

# ============ B. 字体解析与回退 ============
ui, mono = th.resolve_families()
fams = {f.strip().lower() for f in QFontDatabase().families()}
check("R05 UI 字族在本机可解析", bool(ui) and (ui.lower() in fams or ui in
      ("sans-serif",)), ui)
check("R06 等宽字族可解析", bool(mono) and (mono.lower() in fams or mono in
      ("monospace",)), mono)
f = th.make_font(14, th.W_SEMI)
check("R07 make_font 像素字号与字重生效", f.pixelSize() == 14 and
      int(f.weight()) in (500, 600), (f.pixelSize(), int(f.weight())))
check("R08 make_font 继承家族非空", bool(f.family()), f.family())
# 回退链顺序：MiSans 必须排在平台默认之前（探测到才启用）
cand = th._candidate_families()[0]
check("R09 MiSans 位于优先链首位", cand[0] == "MiSans", cand[:3])
# 字体服务异常时不崩（模拟 resolve 内部异常）
_orig = th.QFontDatabase if hasattr(th, "QFontDatabase") else None
try:
    import PySide6.QtGui as _g
    _real = _g.QFontDatabase
    _g.QFontDatabase = lambda: (_ for _ in ()).throw(RuntimeError("no font svc"))
    ui2, mono2 = th.resolve_families()
    ok_fb = bool(ui2)
except Exception as e:                       # pragma: no cover
    ok_fb, ui2 = False, repr(e)
finally:
    _g.QFontDatabase = _real
check("R10 字体探测异常安全回退", ok_fb and ui2 != "", ui2)

# QSS 必须引用解析后的字族（跨平台一致）
qss = th.build_qss(th.palette("light"))
check("R11 QSS 字族与令牌同源", f'font-family: "{th.FONT_UI}"' in qss
      or th.FONT_UI in qss, th.FONT_UI)
bad = [ln for ln in qss.splitlines()
       if ("font-size: 9px" in ln or "font-size: 10px" in ln)
       and "_dot" not in ln.split("{")[0]]
check("R12 文字类无 9/10px 过小字（仅圆点字形可 10px）", not bad, bad[:2])
check("R13 次级文字对比度已提亮（浅色）",
      th.LIGHT["TEXT_2"] == "#4E5969" and th.LIGHT["TEXT_3"] == "#5A6673",
      (th.LIGHT["TEXT_2"], th.LIGHT["TEXT_3"]))
check("R14 深色次级文字提亮", th.DARK["TEXT_2"] == "#B8BFC9", th.DARK["TEXT_2"])


# ============ C. 统一设备视图模型 ============
class _FakeMobile:
    def __init__(self, sessions, registry):
        self._s = sessions
        self.registry = registry

    def snapshot(self):
        return [dict(x) for x in self._s]


class _FakeRegistry(dict):
    def get(self, k, default=None):
        return dict.get(self, k, default or {})


class _FakeDisc:
    def __init__(self, peers):
        self._p = peers

    def snapshot(self):
        return [dict(x) for x in self._p]


class _FakeBe:
    def __init__(self, peers, sessions, registry):
        self.cfg = {"device_id": "self-1", "notes": {}}
        self.discovery = _FakeDisc(peers)
        self.mobile = _FakeMobile(sessions, _FakeRegistry(registry))
        self.federation = type("F", (), {"remote_devices": lambda s: []})()

    def peer_display(self, p):
        notes = self.cfg.get("notes", {})
        return notes.get(p.get("ip")) or notes.get(p.get("id")) or p.get("name") or "同事"


NOW = time.time()
be = _FakeBe(
    peers=[
        {"id": "pc-live", "name": "在线工作站", "ip": "192.168.1.10", "port": 8765,
         "platform": "Windows 11", "version": "V4.14.0", "last": NOW - 2},
        {"id": "manual:192.168.1.99", "name": "旧NAS", "ip": "192.168.1.99", "port": 8766,
         "platform": "Linux", "version": "V4.9", "last": NOW - 900},
        {"id": "self-1", "name": "本机", "ip": "127.0.0.1", "port": 8765, "last": NOW},
    ],
    sessions=[
        {"id": "sA", "device_id": "phone-x", "name": "iPhone", "ip": "10.0.0.5",
         "platform": "iOS", "created": NOW - 400, "last_seen": NOW - 10,
         "online": True, "transferring": True, "outbox": [{"a": 1}, {"b": 2}]},
        {"id": "sB", "device_id": "phone-x", "name": "iPhone", "ip": "10.0.0.5",
         "platform": "iOS", "created": NOW - 200, "last_seen": NOW - 5,
         "online": True, "transferring": False, "outbox": [{"c": 3}]},
        {"id": "sC", "device_id": "phone-y", "name": "Pixel", "ip": "10.0.0.6",
         "platform": "Android", "created": NOW - 80000, "last_seen": NOW - 60000,
         "online": False, "transferring": False, "outbox": []},
        {"id": "sD", "device_id": "", "name": "无身份访客", "ip": "10.0.0.7",
         "platform": "Web", "created": NOW - 100, "last_seen": NOW - 20,
         "online": True, "transferring": False, "outbox": []},
    ],
    registry={"phone-y": {"id": "phone-y", "revoked": True}},
)

native, web_all = dcard.devices_of(be, include_offline_web=True)
check("R15 本机自身被排除", all(d["identity"] != "self-1" for d in native))
check("R16 在线电脑判定真实", next(d for d in native if d["identity"] == "pc-live")["online"] is True)
check("R17 离线 manual 不再算在线",
      next(d for d in native if d["identity"].startswith("manual:"))["online"] is False)
push = dcard.pushable_devices(be)
check("R18 可接收目标全部在线且未撤销",
      all(d["online"] and not d.get("revoked") for d in push) and len(push) == 3,
      [(d["identity"], d["online"], d.get("revoked")) for d in push])

by = {d["identity"]: d for d in web_all}
check("R19 同身份多会话归并为一条", "phone-x" in by and len(web_all) == 3, len(web_all))
check("R20 归并后 sids 完整", sorted(by["phone-x"]["sids"]) == ["sA", "sB"], by["phone-x"]["sids"])
check("R21 待领取为真实队列长度", by["phone-x"]["pending"] == 3, by["phone-x"]["pending"])
check("R22 代表会话取最近活跃", by["phone-x"]["sid"] == "sB")
check("R23 merged_sessions 计数正确", by["phone-x"]["merged_sessions"] == 1)
check("R24 无身份会话独立成条不误并", any(d["identity"].startswith("sid:sD") for d in web_all))
check("R25 已撤销授权被识别", by["phone-y"]["revoked"] is True)
check("R26 撤销授权设备不进可选", "phone-y" not in {d["identity"] for d in push})
# 同名不同身份不得合并（用户明确要求）
be2 = _FakeBe([], [
    {"id": "n1", "device_id": "dev-1", "name": "iPhone", "ip": "10.0.0.1", "platform": "iOS",
     "created": NOW, "last_seen": NOW - 1, "online": True, "transferring": False, "outbox": []},
    {"id": "n2", "device_id": "dev-2", "name": "iPhone", "ip": "10.0.0.1", "platform": "iOS",
     "created": NOW, "last_seen": NOW - 1, "online": True, "transferring": False, "outbox": []},
], {})
check("R27 同名同 IP 不同身份绝不合并", len(dcard.devices_of(be2)[1]) == 2)

from qt_device_card import DeviceCard  # noqa: E402
from PySide6.QtWidgets import QPushButton  # noqa: E402
card = DeviceCard(next(iter(web_all)), theme="light", variant="full",
                  actions=[("推送文件", "soft", lambda: None, True),
                           ("断开", "ghost", lambda: None, False)])
labels = [b.text() for b in card.findChildren(QPushButton)]
disabled = [b.text() for b in card.findChildren(QPushButton) if not b.isEnabled()]
check("R28 禁用动作保留占位且置灰", "推送文件" in labels and disabled == ["断开"],
      (labels, disabled))
card.deleteLater()

# ============ D. 弹窗一致性 ============
from qt_mobile_dialog import MobileDialog, QR_PX, qr_pixmap  # noqa: E402
from qt_backend import Backend, EventBridge  # noqa: E402
from qt_app import MainWindow  # noqa: E402

th.init_fonts(app)
b2 = Backend()
br2 = EventBridge(b2)
win2 = MainWindow(b2, br2)
b2.mobile.snapshot = lambda: [dict(s) for s in [
    {"id": "sA", "device_id": "phone-x", "name": "iPhone", "ip": "10.0.0.5",
     "platform": "iOS", "created": NOW, "last_seen": time.time() - 5,
     "online": True, "transferring": False, "outbox": [{"a": 1}]}]]
if not getattr(b2.mobile, "pair_code", ""):
    b2.mobile.new_pair_code()
dlg = MobileDialog(win2)
dlg.set_theme("light")
dlg.refresh_all()
app.processEvents()
snap = dict(dlg._snapshot)
check("R29 接入码显示与快照同源", dlg.code_lbl.value.text() == snap["code"])
check("R30 URL 与码同源", snap["url"].endswith("#c=" + snap["code"]))
b2.mobile.new_pair_code()
dlg._tick()
app.processEvents()
check("R31 码轮换后界面同步（不再显示废码）",
      dlg.code_lbl.value.text() == b2.mobile.pair_code)
b2.mobile.pair_expires = time.time() - 3
dlg._tick()
app.processEvents()
check("R32 过期自动重生成", dlg.code_lbl.value.text() == b2.mobile.pair_code
      and b2.mobile.pair_expires > time.time())
b2.cfg["qr_bind_ip"] = "10.9.9.9"
dlg.refresh_all()
app.processEvents()
check("R33 地址与首页同源绑定网卡", "10.9.9.9" in dlg.addr_lbl.value.text(),
      dlg.addr_lbl.value.text())
b2.cfg.pop("qr_bind_ip", None)
check("R34 弹窗二维码尺寸足够", QR_PX >= 220 and dlg.qr_label.width() >= QR_PX,
      (QR_PX, dlg.qr_label.width()))
check("R35 QR 生成可用（segno）", not qr_pixmap("http://x/m/#c=1234", 220).isNull())
dlg.close()
win2.close()

# ============ E. 诊断结构化 ============
from qt_backend import classify_diag_lines  # noqa: E402
lines = [
    "网卡：3 个 · 枚举完成",
    "  192.168.1.20/24 → 192.168.1.255 · Private · 网关 192.168.1.1",
    "UDP 监听 39876：正常",
    "UDP 广播：已发送 · 已接收 12 次",
    "TCP 服务：监听 0.0.0.0:8766",
    "端口占用：UDP/TCP 39876（设备发现） ← PID 999（otherapp）（第三方——如非本人软件请核对）",
    "残留进程检查：无其他 JDrop 进程",
    "到 192.168.1.10:8765 的 TCP：可达。请对端验证本机入站。",
    "数据目录读写：正常",
    "防火墙配置：Domain=True",
    "到 10.0.0.9:8765 的 TCP：不可达（timed out）",
]
items = classify_diag_lines(lines)
check("R36 诊断行数对齐", len(items) == len([x for x in lines if x.strip()]))
errs = [x for x in items if x["level"] == "err"]
warns = [x for x in items if x["level"] == "warn"]
check("R37 不可达被判为异常", any("不可达" in x["raw"] for x in errs), len(errs))
check("R38 第三方占用被判为注意",
      any(x["level"] == "warn" and "第三方" in x["raw"] for x in warns))
check("R39 正常项不误报", all(x["level"] == "ok" for x in items
      if x["raw"].startswith(("UDP 监听", "数据目录读写", "TCP 服务"))))
check("R40 分组可归类（含网卡/端口/跨设备）",
      {"网卡枚举", "设备发现（UDP）", "端口占用", "跨设备连通"} <=
      {x["group"] for x in items}, {x["group"] for x in items})

# ============ F. 统一状态与设备目录 ============
from qt_widgets import ErrorState  # noqa: E402
es = ErrorState("接入服务不可用", "端口未监听", lambda: None)
check("R41 ErrorState 组件可用", es.t.text() == "接入服务不可用" and es.retry is not None)
es.set_error("标题2", "描述2")
check("R42 ErrorState 可更新文案", es.t.text() == "标题2" and es.d.text() == "描述2")
es.deleteLater()

dd = b2_orig = None
import qt_backend as qb  # noqa: E402
b3 = Backend()
b3.discovery.snapshot = lambda: [
    {"id": "pc-live", "name": "A", "ip": "1.1.1.1", "port": 8765, "last": time.time(),
     "platform": "Windows", "version": "V4.14.0"},
    {"id": "manual:9.9.9.9", "name": "B", "ip": "9.9.9.9", "port": 8765,
     "last": time.time() - 4000},
]
b3.mobile.snapshot = lambda: [
    {"id": "w1", "device_id": "wd1", "name": "P", "ip": "1.1.1.5", "platform": "iOS",
     "created": time.time(), "last_seen": time.time() - 2, "online": True,
     "transferring": False, "outbox": [{"x": 1}]},
    {"id": "w2", "device_id": "wd2", "name": "Q", "ip": "1.1.1.6", "platform": "Android",
     "created": time.time(), "last_seen": time.time() - 9000, "online": False,
     "transferring": False, "outbox": []},
]
b3.mobile.registry = type("R", (), {"get": lambda s, k: {}})()
d3 = b3.device_directory()
# device_directory 保留全量目录（历史记录需要离线设备名解析），
# 但在线口径必须真实：陈旧 manual 条目 online=False，供首页/发送目标过滤
check("R43 目录内在线标记真实（离线 manual 为 False）",
      next(x for x in d3 if x["id"] == "manual:9.9.9.9")["online"] is False)
check("R44 可选目标过滤后不含离线手机", "wd2" not in {x["id"] for x in d3
                                             if x["kind"] == "web" and x["online"]})
check("R45 手机带真实待领取计数",
      next(x for x in d3 if x["id"] == "wd1")["pending"] == 1)
d4 = b3.device_directory(include_offline_web=True)
check("R46 显式请求可含离线（设备页管理用）", any(x["id"] == "wd2" for x in d4))

print(f"\n==== V4.15 回归：{len(PASS)} PASS / {len(FAIL)} FAIL ====")
if FAIL:
    print("失败项：", "、".join(FAIL))
    sys.exit(1)
print("REGRESSION_V4150_OK")
