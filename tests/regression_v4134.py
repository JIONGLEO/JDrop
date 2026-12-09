# -*- coding: utf-8 -*-
"""V4.13.4 回归：更新资产选择(pick_asset)、Setup 静默安装应用、autostart、mac 依赖闭包。"""
import sys, os
from pathlib import Path
BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE / "src"))
import update_checker as u

PASS = 0
FAIL = 0
def check(name, cond, detail=""):
    global PASS, FAIL
    if cond:
        PASS += 1; print(f"PASS {name}")
    else:
        FAIL += 1; print(f"FAIL {name} | {detail}")

ASSETS = {
    "JDrop_V4.13.4.0_Setup.exe": "u1",
    "JDrop_V4.13.4.0_macOS_arm64.zip": "u2",
    "SHA256SUMS.txt": "u4",
}
_real_platform = sys.platform

# ---- pick_asset：Windows 选 Setup（正式版无便携 exe 也成功）----
sys.platform = "win32"
check("U4134-1 Windows 选 Setup.exe",
      u.pick_asset(ASSETS) == "JDrop_V4.13.4.0_Setup.exe", u.pick_asset(ASSETS))
only_setup = {"JDrop_V4.13.4.0_Setup.exe": "u1", "SHA256SUMS.txt": "u4"}
check("U4134-2 Windows 无便携 exe 仍选 Setup",
      u.pick_asset(only_setup) == "JDrop_V4.13.4.0_Setup.exe", u.pick_asset(only_setup))

# ---- pick_asset：mac 按架构严格匹配，Intel 不再跨架构兜底 ----
import platform as _pf
sys.platform = "darwin"
_orig_machine = _pf.machine
_pf.machine = lambda: "arm64"
check("U4134-3 mac arm64 选 arm64.zip",
      u.pick_asset(ASSETS) == "JDrop_V4.13.4.0_macOS_arm64.zip", u.pick_asset(ASSETS))
arm_only = {"JDrop_V4.13.4.0_macOS_arm64.zip": "a", "SHA256SUMS.txt": "s"}
_pf.machine = lambda: "x86_64"
check("U4134-4 Intel 无 x86 包返回空(不误下 arm64)",
      u.pick_asset(arm_only) == "", u.pick_asset(arm_only))
_pf.machine = _orig_machine
check("U4134-5 空资产返回空串", u.pick_asset({}) == "")
sys.platform = _real_platform

# ---- Windows Setup 静默安装应用分支 ----
sys.platform = "win32"
tmp = Path(os.environ.get("TEMP", "/tmp")) / "jdrop_u4134"
tmp.mkdir(exist_ok=True)
setup = tmp / "JDrop_V4.13.4.0_Setup.exe"
setup.write_bytes(b"fake-setup")
inst = tmp / "install"
inst.mkdir(exist_ok=True)
captured = {}
def fake_popen(args, **kw):
    captured["args"] = list(args)
    return object()
uc = u.UpdateChecker.__new__(u.UpdateChecker)
uc.state = "ready"
uc.downloaded_path = str(setup)
uc.latest = {"version": "v4.13.4"}
_orig_install_dir = u.install_dir
_orig_popen = u.subprocess.Popen
u.install_dir = lambda: inst
u.subprocess.Popen = fake_popen
try:
    ok, msg = uc.apply_and_restart()
    check("U4134-6 Windows Setup 应用返回 ok", ok is True, msg)
    a = captured.get("args", [])
    check("U4134-7 以 /VERYSILENT 静默运行 Setup",
          a and a[0] == str(setup) and "/VERYSILENT" in a and "/NORESTART" in a, str(a))
finally:
    u.install_dir = _orig_install_dir
    u.subprocess.Popen = _orig_popen
sys.platform = _real_platform

# ---- autostart 安全（只读/幂等，不写注册表）----
import autostart
check("U4134-8 autostart 命令含 --autostart", "--autostart" in autostart._launch_command())
try:
    autostart.set_enabled(False)
    check("U4134-9 set_enabled(False) 幂等不报错", autostart.is_enabled() is False)
except Exception as e:
    check("U4134-9 set_enabled(False) 幂等不报错", False, repr(e))

# ---- mac 打包依赖闭包（QtGui→QtDBus 必须保留；无用框架必须剔除）----
_wheels_dir = BASE / "build" / "mac" / "deps" / "wheels"
if _wheels_dir.is_dir() and list(_wheels_dir.glob("pyside6*.whl")):
    try:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location("macpkg", str(BASE / "macos" / "package.py"))
        _m = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_m)
        _closure = _m._compute_keep_frameworks(sorted(_wheels_dir.glob("*.whl")))
        check("U4134-10 闭包含 QtGui", "QtGui" in _closure, str(_closure))
        check("U4134-11 闭包自动补入 QtDBus", "QtDBus" in _closure, str(_closure))
        check("U4134-12 闭包不含 QtQuick", "QtQuick" not in _closure, str(_closure))
        check("U4134-13 闭包不含 QtOpenGL", "QtOpenGL" not in _closure, str(_closure))
    except Exception as e:
        check("U4134 mac 闭包计算", False, repr(e))
else:
    print("SKIP U4134-10..13 mac 闭包（无 wheels 依赖缓存）")

print(f"==== V4.13.4 回归：{PASS} PASS / {FAIL} FAIL ====")
sys.exit(1 if FAIL else 0)
