# -*- coding: utf-8 -*-
"""V4.11.1 回归：更新资产选择(pick_asset)、Windows Setup 静默安装应用、autostart 安全。"""
import sys, os, types
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))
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
    "JDrop_V4.11.0.0_Setup.exe": "u1",
    "JDrop_V4.11.0.0_macOS_arm64.zip": "u2",
    "JDrop_V4.11.0.0_macOS_x86_64.zip": "u3",
    "SHA256SUMS.txt": "u4",
}

# ---- pick_asset：Windows 选 Setup（无便携 exe 也成功，正是原失败场景）----
_real_platform = sys.platform
sys.platform = "win32"
check("U4111-1 Windows 选 Setup.exe",
      u.pick_asset(ASSETS) == "JDrop_V4.11.0.0_Setup.exe", u.pick_asset(ASSETS))
# 只有 Setup + sums（正式版真实形态）
only_setup = {"JDrop_V4.11.0.0_Setup.exe": "u1", "SHA256SUMS.txt": "u4"}
check("U4111-2 Windows 无便携 exe 仍选 Setup",
      u.pick_asset(only_setup) == "JDrop_V4.11.0.0_Setup.exe", u.pick_asset(only_setup))

# ---- pick_asset：mac 按架构 ----
import platform as _pf
sys.platform = "darwin"
_orig_machine = _pf.machine
_pf.machine = lambda: "arm64"
check("U4111-3 mac arm64 选 arm64.zip",
      u.pick_asset(ASSETS) == "JDrop_V4.11.0.0_macOS_arm64.zip", u.pick_asset(ASSETS))
_pf.machine = lambda: "x86_64"
check("U4111-4 mac x86_64 选 x86_64.zip",
      u.pick_asset(ASSETS) == "JDrop_V4.11.0.0_macOS_x86_64.zip", u.pick_asset(ASSETS))
_pf.machine = _orig_machine
check("U4111-5 空资产返回空串", u.pick_asset({}) == "")
# V4.12：仅 arm64 包时，Intel(x86_64) 请求返回空（不再跨架构兜底误下 arm64）
arm_only = {"JDrop_V4.12.0.0_macOS_arm64.zip": "a", "SHA256SUMS.txt": "s"}
_pf.machine = lambda: "x86_64"
check("U4111-5b V4.12 Intel 无 x86 包返回空", u.pick_asset(arm_only) == "", u.pick_asset(arm_only))
_pf.machine = lambda: "arm64"
check("U4111-5c V4.12 arm64 命中 arm64 包",
      u.pick_asset(arm_only) == "JDrop_V4.12.0.0_macOS_arm64.zip", u.pick_asset(arm_only))
_pf.machine = _orig_machine
sys.platform = _real_platform

# ---- Windows Setup 静默安装应用分支 ----
sys.platform = "win32"
tmp = Path(os.environ.get("TEMP", "/tmp")) / "jdrop_u4111"
tmp.mkdir(exist_ok=True)
setup = tmp / "JDrop_V4.11.0.0_Setup.exe"
setup.write_bytes(b"fake-setup")
inst = tmp / "install"
inst.mkdir(exist_ok=True)

captured = {}
def fake_popen(args, **kw):
    captured["args"] = list(args)
    class _P:  # 假进程对象
        pass
    return _P()

uc = u.UpdateChecker.__new__(u.UpdateChecker)   # 不走 __init__（避免依赖 ctx）
uc.state = "ready"
uc.downloaded_path = str(setup)
uc.latest = {"version": "v4.11"}
_orig_install_dir = u.install_dir
_orig_popen = u.subprocess.Popen
u.install_dir = lambda: inst
u.subprocess.Popen = fake_popen
try:
    ok, msg = uc.apply_and_restart()
    check("U4111-6 Windows Setup 应用返回 ok", ok is True, msg)
    a = captured.get("args", [])
    check("U4111-7 以 /VERYSILENT 静默运行 Setup",
          a and a[0] == str(setup) and "/VERYSILENT" in a and "/NORESTART" in a, str(a))
finally:
    u.install_dir = _orig_install_dir
    u.subprocess.Popen = _orig_popen
sys.platform = _real_platform

# ---- autostart 安全（只读/幂等，不写注册表）----
import autostart
check("U4111-8 autostart 命令含 --autostart", "--autostart" in autostart._launch_command())
try:
    autostart.set_enabled(False)   # 幂等关闭，开发机本无则 no-op
    check("U4111-9 set_enabled(False) 不报错且关闭态", autostart.is_enabled() is False)
except Exception as e:
    check("U4111-9 set_enabled(False) 不报错", False, repr(e))

# ---- V4.13：mac 打包依赖闭包（QtGui→QtDBus 必须保留，QtQuick 必须剔除）----
_wheels_dir = Path(__file__).resolve().parent.parent / "build" / "mac" / "deps" / "wheels"
if _wheels_dir.is_dir() and list(_wheels_dir.glob("pyside6*.whl")):
    try:
        import importlib.util as _ilu
        _spec = _ilu.spec_from_file_location(
            "macpkg", str(Path(__file__).resolve().parent.parent / "macos" / "package.py"))
        _m = _ilu.module_from_spec(_spec); _spec.loader.exec_module(_m)
        _closure = _m._compute_keep_frameworks(sorted(_wheels_dir.glob("*.whl")))
        check("U4113-1 闭包含 QtGui", "QtGui" in _closure, str(_closure))
        check("U4113-2 闭包自动补入 QtDBus(QtGui依赖)", "QtDBus" in _closure, str(_closure))
        check("U4113-3 闭包不含未用 QtQuick", "QtQuick" not in _closure, str(_closure))
        check("U4113-4 闭包不含未用 QtOpenGL", "QtOpenGL" not in _closure, str(_closure))
    except Exception as e:
        check("U4113 mac闭包计算", False, repr(e))
else:
    print("SKIP U4113 mac闭包（无 wheels 依赖缓存）")

print(f"==== V4.11.1 回归：{PASS} PASS / {FAIL} FAIL ====")
sys.exit(1 if FAIL else 0)
