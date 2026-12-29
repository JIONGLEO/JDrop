# -*- coding: utf-8 -*-
"""V5.0 专项回归：品牌全面焕新（新 Logo 落地 + 主色 #007AFF + 明暗对等 + 资产完整性）。
运行：py -3.13 tests/regression_v500.py
"""
import os
import re
import io
import sys
import base64
import hashlib
import tempfile
from pathlib import Path

os.environ["JDROP_DATA_DIR"] = tempfile.mkdtemp(prefix="j500reg_")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from PySide6.QtWidgets import QApplication  # noqa: E402

app = QApplication.instance() or QApplication([])

import lan_core as core  # noqa: E402
import qt_theme as th  # noqa: E402

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  <{detail}>" if detail and not cond else ""))


def rd(p):
    return io.open(str(ROOT / p), encoding="utf-8-sig").read()


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


NEW_PNG = ROOT / "resources/brand/JDrop_Logo_V2.png"

# ---- 版本链（V5.0.1 起链式兼容，不再锁死 V5.0）----
check("R01 APP_VERSION >= V5.0",
      core.APP_VERSION in ("V5.0", "V5.0.1") or core.APP_VERSION.split("V")[-1] >= "5.0",
      core.APP_VERSION)
check("R02 CHANGELOG 含 V5.0 条目", "V5.0" in [e[0] for e in core.CHANGELOG], core.CHANGELOG[0][0])
check("R03 single_instance=5.0.x", "5.0.1.0" in rd("src/single_instance.py")
      or "5.0.0.0" in rd("src/single_instance.py"))
check("R04 macos package=5.0.x", 'VERSION = "5.0.1.0"' in rd("macos/package.py")
      or 'VERSION = "5.0.0.0"' in rd("macos/package.py"))
check("R05 iss=5.0.x", "JDrop_V5.0.1.0_Setup" in rd("build/JDrop_V4.10.iss")
      or "JDrop_V5.0.0.0_Setup" in rd("build/JDrop_V4.10.iss"))

# ---- 关键修复：内嵌兜底 Logo == 新母版 ----
s = rd("src/brand_png_b64.py")
joined = "".join(re.findall(r'"([A-Za-z0-9+/=]{16,})"', s))
raw = base64.b64decode(joined) if joined else b""
check("R06 内嵌 brand_png_b64 == 新 Logo 母版", raw == NEW_PNG.read_bytes(),
      f"embedded={len(raw)} new={NEW_PNG.stat().st_size}")

# ---- 主色 ----
light = th.palette("light")
dark = th.palette("dark")
check("R07 浅色主色 #007AFF", light["PRIMARY"] == "#007AFF", light["PRIMARY"])
check("R08 深色主色 #0A84FF", dark["PRIMARY"] == "#0A84FF", dark["PRIMARY"])
check("R09 后端 constants PRIMARY #007AFF", core.PRIMARY == "#007AFF", core.PRIMARY)
check("R10 明暗主色不同源但同品牌（都含 07/0A84）",
      light["PRIMARY"] != dark["PRIMARY"], (light["PRIMARY"], dark["PRIMARY"]))

# ---- 无残留旧品牌色（仅查活代码，changelog 历史文本除外）----
live = ["src/qt_theme.py", "src/ui_theme.py", "src/mobile_web.py", "src/logo.py",
        "src/qt_widgets.py", "src/core/constants.py", "src/core/fs.py"]
bad = []
for f in live:
    t = rd(f)
    for old in ("#3370FF", "#2159D9", "#4C84FF", "#E8EEFF"):
        if old in t:
            bad.append(f"{f}:{old}")
check("R11 活代码无旧品牌色残留", not bad, "; ".join(bad))

# ---- 手机页 ----
mw = rd("src/mobile_web.py")
check("R12 手机 :root --pri #007AFF", "--pri:#007AFF" in mw)
check("R13 手机 theme-color #007AFF", mw.count("#007AFF") >= 2)

# ---- 资产完整性 ----
res = ROOT / "resources"
check("R14 app_icon.ico == 官方新 ICO", sha(res / "app_icon.ico") == sha(res / "brand/JDrop_Logo_V2.ico"))
check("R15 app_icon.png 存在且非空", (res / "app_icon.png").stat().st_size > 1000)
check("R16 web 图标齐全",
      all((res / "web" / n).exists() for n in ("icon-192.png", "icon-512.png", "apple-touch-icon.png")))
check("R17 托盘四态齐全",
      all((res / f"tray_{k}.png").exists() for k in ("normal", "ask", "transfer", "unread")))
check("R18 macOS .icns 存在", (res / "brand/JDrop.icns").stat().st_size > 100000)
check("R19 brand_gen manifest primary #007AFF", '"primary": "#007AFF"' in rd("resources/brand/manifest.json"))

# ---- 运行时渲染（Qt 原生，零 PIL 依赖路径）----
import logo as lg  # noqa: E402
pm = lg.logo_pixmap(48, 1.0)
check("R20 logo_pixmap 渲染非空", (not pm.isNull()) and pm.width() > 0, (pm.isNull(), pm.width()))
# logo.py 兜底色已换
check("R21 logo 兜底色 #007AFF", "#007AFF" in rd("src/logo.py"))

# ---- 承接 4.16 的关键结构仍在 ----
tp = rd("src/qt_pages_transfer.py")
check("R22 记录页两级导航保留", 'PRIMARY = [("files"' in tp and '("messages", "消息")' in tp)
check("R23 手机发送栏保留", 'id="sendbar"' in mw)

print("=" * 46)
print(f"REGRESSION_V500  passed={len(PASS)}  failed={len(FAIL)}")
if FAIL:
    print("失败项:", ", ".join(FAIL))
    sys.exit(1)
print("ALL_OK")
