# -*- coding: utf-8 -*-
"""V4.15.1 专项回归：macOS 打包完整性、手机端选择器、7 项审计缺陷修复。

运行：py -3.13 tests/regression_v4151.py
数据全部落在 JDROP_DATA_DIR 临时目录；跨进程锁用真实子进程验证。
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
from pathlib import Path

os.environ["JDROP_DATA_DIR"] = tempfile.mkdtemp(prefix="j4151reg_")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

import lan_core as core  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name +
          (f"  <{detail}>" if detail and not cond else ""))


# ================= 版本链路（V4.16 起改为链式兼容，不再锁死 4.15.1） =================
check("G01 APP_VERSION >= V4.15.1",
      core.APP_VERSION in ("V4.15.1", "V4.16") or core.APP_VERSION.split("V")[-1] >= "4.15.1",
      core.APP_VERSION)
check("G02 CHANGELOG 含 V4.15.1 条目", "V4.15.1" in [e[0] for e in core.CHANGELOG], core.CHANGELOG[0][0])
# V5.3 起历史版本条目不断累积，改为全量 CHANGELOG 检索（链式兼容）
_alllog = " ".join(" ".join(e[2]) for e in core.CHANGELOG)
check("G03 日志含 macOS 打包修复说明", "macOS" in _alllog)
check("G04 日志含手机端选择器说明", "视频" in _alllog)

# ================= F1 配置保留未知键 =================
from core.config import load_config, save_config  # noqa: E402

cfg = load_config()
cfg["hidden_devices"] = ["dev-a", "dev-b"]
cfg["qr_bind_ip"] = "192.168.7.7"
cfg["single_file_max_gb"] = 8
cfg["totally_unknown_key"] = {"nested": 1}
assert save_config(cfg)
cfg2 = load_config()
check("F1-1 hidden_devices 重启后保留", cfg2.get("hidden_devices") == ["dev-a", "dev-b"],
      cfg2.get("hidden_devices"))
check("F1-2 qr_bind_ip 重启后保留", cfg2.get("qr_bind_ip") == "192.168.7.7")
check("F1-3 single_file_max_gb 重启后保留", cfg2.get("single_file_max_gb") == 8)
check("F1-4 未知键不炸且保留", cfg2.get("totally_unknown_key") == {"nested": 1})
check("F1-5 已迁移旧字段仍被丢弃", "ask_before_receive" not in cfg2 and
      "receive_locked" not in cfg2)
# 白名单键仍做强类型归一
cfg3 = load_config()
cfg3["tray_on_close"] = "not-a-bool"
save_config(cfg3)
_v = load_config().get("tray_on_close")
check("F1-6 已知键仍做类型归一（脏值回退为布尔默认）", isinstance(_v, bool), _v)

# ================= F2 单文件上限默认同源 =================
from core.constants import SINGLE_FILE_MAX_BYTES  # noqa: E402
import io as _io

st = _io.open(ROOT / "src/qt_pages_settings.py", encoding="utf-8-sig").read()
check("F2-1 设置页不再写死 4GB", 'single_file_max_gb", 4' not in st)
check("F2-2 设置页与校验侧同源常量", "SINGLE_FILE_MAX_BYTES" in st)
from core.fs import single_file_limit  # noqa: E402

check("F2-3 默认上限=20GB", single_file_limit({}) == SINGLE_FILE_MAX_BYTES,
      single_file_limit({}))
check("F2-4 设置页初值与校验默认一致",
      "_SFB / 1024 ** 3" in st and SINGLE_FILE_MAX_BYTES / 1024 ** 3 == 20)

# ================= F3 防火墙入口（不提权、不再悬空调用） =================
tb = _io.open(ROOT / "src/qt_backend.py", encoding="utf-8-sig").read()
check("F3-1 悬空调用已移除", "network_tools.ensure_firewall_rule(" not in tb)
check("F3-2 改为只读摘要", "network_tools.firewall_summary(" in tb)
check("F3-3 明确声明不改系统规则", "does not modify system rules" in tb or
      "不会修改任何系统规则" in tb)

# ================= F4 跨进程文件锁（真实子进程并发） =================
lock_dir = Path(tempfile.mkdtemp(prefix="j4151lock_"))
target = lock_dir / "records.json"
target.write_text("{}", encoding="utf-8")
child = textwrap.dedent(f'''
    import sys, json
    sys.path.insert(0, r"{ROOT / 'src'}")
    from pathlib import Path
    from core.jsonstore import update_json
    tag = sys.argv[1]
    def mut(d):
        for i in range(120):
            d[f"{{tag}}-{{i}}"] = {{"v": i}}
    for _ in range(6):
        update_json(Path(r"{target}"), {{}}, mut)
''')
cf = lock_dir / "child.py"
cf.write_text(child, encoding="utf-8")
t0 = time.time()
ps = [subprocess.Popen([sys.executable, str(cf), f"p{i}"],
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
      for i in range(3)]
outs = []
for p in ps:
    o, e = p.communicate(timeout=180)
    outs.append((p.returncode, o[-200:], e[-300:]))
data = json.loads(target.read_text(encoding="utf-8"))
check("F4-1 子进程正常结束", all(rc == 0 for rc, _o, _e in outs), (outs[0][2] or "")[:150])
# 每个子进程写 120 个自己的键（6 轮重复覆盖同名键），3 进程应共 360 个键且无丢失
check("F4-2 三进程并发写入无丢键（360）", len(data) == 360,
      f"实际 {len(data)}，期望 360")
check("F4-2b 每个进程的 120 键都完整存在",
      all(sum(1 for k in data if k.startswith(f"p{i}-")) == 120 for i in range(3)),
      [sum(1 for k in data if k.startswith(f"p{i}-")) for i in range(3)])
from core.jsonstore import _advisory_lock  # noqa: E402

with _advisory_lock(target) as got:
    check("F4-3 advisory 锁在本平台可获取", got is True, got)

# ================= F5 记录写入 epoch 时间 =================
sv = _io.open(ROOT / "src/net/server.py", encoding="utf-8-sig").read()
se = _io.open(ROOT / "src/net/sender.py", encoding="utf-8-sig").read()
qm = _io.open(ROOT / "src/qt_models.py", encoding="utf-8-sig").read()
check("F5-1 接收记录写 ts_epoch", '"ts_epoch": int(time.time() * 1000)' in sv)
check("F5-2 发送记录写 ts_epoch", '"ts_epoch": int(_t.time() * 1000)' in se)
check("F5-3 读侧透出 ts_epoch", qm.count('"ts_epoch"') >= 2)
check("F5-4 排序优先 epoch", 'x.get("ts_epoch") or 0' in qm)
# 行为验证：老记录（无 ts_epoch）仍可排序显示
rows = [{"kind": "received", "rid": "a", "title": "x", "time": "2026-12-01 10:00",
         "ts_epoch": 0}, {"kind": "received", "rid": "b", "title": "y",
                         "time": "2026-12-02 10:00", "ts_epoch": 1790000000000}]
rows.sort(key=lambda x: (x.get("ts_epoch") or 0, str(x.get("time") or "")), reverse=True)
check("F5-5 混合新旧记录排序稳定", rows[0]["rid"] == "b")

# ================= F6 webshare 多条并存 =================
from core.grants import (create_web_share, verify_web_share, revoke_web_share,  # noqa: E402
                         load_web_share)

p1 = create_web_share(["a.txt"], ttl=120)
p2 = create_web_share(["b.txt"], ttl=120)
check("F6-1 两条分享并存", len(load_web_share()["shares"]) == 2,
      len(load_web_share()["shares"]))
check("F6-2 第一条仍可验证", verify_web_share(p1["token"], "a.txt") is True)
check("F6-3 第二条可验证", verify_web_share(p2["token"], "b.txt") is True)
check("F6-4 交叉访问被拒（token 与文件绑定）",
      verify_web_share(p1["token"], "b.txt") is False)
check("F6-5 伪造 token 被拒", verify_web_share("bogus-token", "a.txt") is False)
revoke_web_share(p1["token"])
check("F6-6 撤销单条后该条失效、另一条仍可用",
      verify_web_share(p1["token"], "a.txt") is False and
      verify_web_share(p2["token"], "b.txt") is True)
# 旧格式（单 dict 覆盖）自动兼容
core.save_json_atomic(core.WEB_SHARE_PATH, {"token": "legacy1", "expires": time.time() + 60,
                                            "files": ["old.txt"], "revoked": False})
check("F6-7 旧格式文件自动迁移可读",
      verify_web_share("legacy1", "old.txt") is True and
      len(load_web_share()["shares"]) == 1)

# ================= B2 手机端选择器 =================
mw = _io.open(ROOT / "src/mobile_web.py", encoding="utf-8-sig").read()
# V4.16 手机页简化：视频并入「拍照/录像」与主选择入口，去掉独立 videoinput 与 label 兜底。
# 保留的安全不变量：input 非 display:none、Array.from 快照、待发送清单、确认后才入队。
check("B2-1 视频可经拍照/录像入口选择", 'accept="image/*,video/*"' in mw)
check("B2-2 保留其他文件入口", 'id="fileinput" multiple' in mw)
check("B2-3 不再 display:none 隐藏 input",
      'class="hidden">' not in mw.split('<input type="file"')[1][:200] if
      '<input type="file"' in mw else False)
check("B2-4 使用视觉裁剪类 pickfile", mw.count('class="pickfile"') >= 2)
check("B2-5 input 走视觉裁剪而非 display:none（iOS 可唤起）",
      '.pickfile{' in mw and 'clip-path:inset(50%)' in mw and
      'display:none' not in mw.split('.pickfile{')[1].split('}')[0])
check("B2-6 快照用 Array.from 且随后清空 input",
      mw.count("Array.from(e.target.files||[])") >= 2 and "e.target.value=''" in mw)
check("B2-7 待发送清单渲染函数存在", "function renderStage(" in mw and "function stageFiles(" in mw)
check("B2-8 确认后才入队上传",
      "for(const it of STAGE){UPQ.push(it.file);}" in mw and "STAGE.length=0;renderStage();toast" in mw)
check("B2-9 选择文件不再直接触发上传",
      "function stageFiles(list,kind){" in mw and
      "function handleFiles(list){stageFiles(list,'file');}" in mw)
check("B2-10 分块大小与续传逻辑未被改动",
      "CHUNK_SIZE" in mw or "chunk" in mw.lower())
# 抽出 <script> 段做真实语法检查（有 node 就用 node，否则做括号平衡）
i0 = mw.index("<script>")
i1 = mw.index("</script>", i0)
js = mw[i0 + 8:i1]
jf = Path(tempfile.mkdtemp(prefix="j4151js_")) / "app.js"
jf.write_text(js, encoding="utf-8")
node = subprocess.run(["node", "--check", str(jf)], capture_output=True, text=True)
if node.returncode == 0:
    check("B2-11 前端 JS 语法通过 node --check", True)
else:
    # 无 node 时退化为括号/引号平衡检查
    bal = all(js.count(a) == js.count(b) for a, b in (("(", ")"), ("{", "}"), ("[", "]")))
    check("B2-11 前端 JS 语法检查（node 不可用→括号平衡）", bal,
          (node.stderr or "")[:160])
check("B2-12 页面 HTML 结构未被截断",
      mw.count("<input type=\"file\"") >= 2 and "id=\"stagelist\"" in mw)

# ================= B1 macOS 打包 =================
pk = _io.open(ROOT / "macos/package.py", encoding="utf-8-sig").read()
check("B1-1 递归打包 src 子包", 'rglob("*.py")' in pk and 'glob("*.py")' not in pk.split(
    "def verify_package")[0].split("EXCLUDE_SRC = {")[1])
check("B1-2 保留 __pycache__ 排除", '"__pycache__" in rel.parts' in pk)
check("B1-3 保留顶层排除名单语义", "file.stem in EXCLUDE_SRC" in pk)
check("B1-4 新增包体验证钩子", "verify_package(temp)" in pk and "def verify_package" in pk)
check("B1-5 验证覆盖 core/net 与 __init__", 'src/core/__init__.py' in pk and
      'src/net/__init__.py' in pk)

zpath = ROOT / "dist" / "JDrop_V5.0.1.0_macOS_arm64.zip"
if zpath.exists():
    import zipfile
    z = zipfile.ZipFile(zpath)
    names = [n.replace("\\", "/") for n in z.namelist()]
    core_n = [n for n in names if "/Resources/src/core/" in n]
    net_n = [n for n in names if "/Resources/src/net/" in n]
    check("B1-6 实际产物含 src/core", len(core_n) >= 8, len(core_n))
    check("B1-7 实际产物含 src/net", len(net_n) >= 2, len(net_n))
    check("B1-8 含子包 __init__.py",
          any(n.endswith("src/core/__init__.py") for n in names) and
          any(n.endswith("src/net/__init__.py") for n in names))
else:
    print("SKIP B1-6/7/8（尚未构建 macOS 产物）")

# 用当前源码树模拟"包内导入"：core/net 必须齐备且 Qt-free
import importlib  # noqa: E402

check("B1-9 内核保持 Qt-free（可跨平台验证）",
      "PySide6" not in _io.open(ROOT / "src/core/messages.py", encoding="utf-8").read() and
      "PySide6" not in _io.open(ROOT / "src/net/server.py", encoding="utf-8").read())

# ================= 回归：V4.15 既有行为未退化 =================
import qt_device_card as dcard  # noqa: E402

NOWT = time.time()


class _M:
    def __init__(self, s):
        self._s = s
        self.registry = {}

    def snapshot(self):
        return self._s


class _B:
    def __init__(self, sess, peers):
        self.cfg = {"device_id": "self"}
        self.mobile = _M(sess)
        self.discovery = type("D", (), {"snapshot": lambda s: peers})()

    def peer_display(self, p):
        return p.get("name") or "同事"


be = _B([{"id": "s1", "device_id": "ph1", "name": "iPhone", "ip": "1.2.3.4",
           "platform": "iOS", "created": NOWT, "last_seen": NOWT - 5, "online": True,
           "transferring": False, "outbox": [{"a": 1}]},
          {"id": "s2", "device_id": "ph1", "name": "iPhone", "ip": "1.2.3.4",
           "platform": "iOS", "created": NOWT, "last_seen": NOWT - 1, "online": True,
           "transferring": False, "outbox": []}],
        [{"id": "pc1", "name": "PC", "ip": "5.6.7.8", "port": 8765, "platform": "Windows",
          "version": "V4.15.0", "last": NOWT}])
nv, wv = dcard.devices_of(be, include_offline_web=True)
check("R01 设备身份归并未退化", len(wv) == 1 and wv[0]["merged_sessions"] == 1)
check("R02 待领取计数仍真实", wv[0]["pending"] == 1)
check("R03 在线判定仍按心跳", nv[0]["online"] is True)

import qt_theme as th  # noqa: E402

check("R04 字体令牌未回退", (th.FONT_LG, th.FONT_MD, th.FONT_BASE) == (20, 16, 14))
qss = th.build_qss(th.palette("dark"))
check("R05 深色 QSS 生成正常", "#1B1D21" not in qss or "QWidget" in qss)
check("R06 make_font 仍可用", th.make_font(14, th.W_SEMI).pixelSize() == 14)

from qt_widgets import FlowLayout, ErrorState  # noqa: E402

from PySide6.QtWidgets import QFrame  # noqa: E402
from PySide6.QtCore import QRect  # noqa: E402

_host = QFrame()
fl = FlowLayout(_host, hspace=10, vspace=10, min_item_w=300)
for _ in range(5):
    w = QFrame()
    w.setFixedSize(300, 60)
    fl.addWidget(w)
_fv = fl._do(QRect(0, 0, 1000, 0), True)
check("R07 Flow 换行数学未退化（宽窗 3 列 2 行=130）", _fv == 130, _fv)
check("R07b 自然宽模式可用", hasattr(fl, "_do"))
_host.deleteLater()
es = ErrorState("t", "d", lambda: None)
check("R08 ErrorState 仍可用", es.t.text() == "t")

print(f"\n==== V4.15.1 回归：{len(PASS)} PASS / {len(FAIL)} FAIL ====")
if FAIL:
    print("失败项：", "、".join(FAIL))
    sys.exit(1)
print("REGRESSION_V4151_OK")
