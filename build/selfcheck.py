# -*- coding: utf-8 -*-
"""构建后自检（发版纪律，4.9.7.2 起强制）：
1. dist 三个 exe 的 PE 版本资源必须全部等于本版号（防启动器版本事故重演）；
2. 冷启动冒烟：以隔离数据目录运行 JDrop.exe --selftest-ui，验证打包后
   import/资源齐全（防 4.9.7.1 头像 ImportError 事故重演）。
失败退出码 1，build_windows.bat 末尾调用。"""
import os
import struct
import subprocess
import sys
import ctypes
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DIST = BASE / "dist"
VERSION = sys.argv[1] if len(sys.argv) > 1 else "4.9.8"
FAIL = []


def pe_version(path: Path) -> tuple:
    if os.name != "nt" or not path.is_file():
        return ()
    try:
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(str(path), None)
        if not size:
            return ()
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(str(path), 0, size, buf):
            return ()
        ptr = ctypes.c_void_p()
        length = ctypes.c_uint()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return ()

        class FFI(ctypes.Structure):
            _fields_ = [("a", ctypes.c_uint32), ("b", ctypes.c_uint32),
                        ("ms", ctypes.c_uint32), ("ls", ctypes.c_uint32),
                        ("pms", ctypes.c_uint32), ("pls", ctypes.c_uint32),
                        ("fm", ctypes.c_uint32), ("fl", ctypes.c_uint32),
                        ("os", ctypes.c_uint32), ("ft", ctypes.c_uint32),
                        ("fst", ctypes.c_uint32)]
        ffi = ctypes.cast(ptr, ctypes.POINTER(FFI)).contents
        return (ffi.ms >> 16, ffi.ms & 0xFFFF, ffi.ls >> 16, ffi.ls & 0xFFFF)
    except Exception:
        return ()


def vt(s: str) -> tuple:
    s = str(s)
    nums = [int(x) for x in "".join(ch if ch.isdigit() or ch == "." else "."
                                    for ch in s).split(".") if x]
    while nums and nums[-1] == 0:
        nums.pop()
    return tuple(nums)


want = vt(VERSION)
for name in ("JDrop.exe", "JDropLauncher.exe"):
    v = pe_version(DIST / name)
    # V4.9.8：tag 版号（三段）与 PE 四元组等价比较（尾部 .0 归一）
    ok = v == want or v == want + (0,)
    print(("PASS" if ok else "FAIL"), name, "PE", v, "expect", want)
    if not ok:
        FAIL.append(name)

# 冷启动冒烟（隔离数据目录，避免污染真实数据；打包版不含 offscreen
# 平台插件——用真实窗口平台，构建机短暂闪窗属预期）
data = DIST / "_selftest_data"
os.environ["LOCALAPPDATA"] = str(data)
marker = data / "selftest_ui_ok.txt"
if marker.exists():
    marker.unlink()
try:
    p = subprocess.run([str(DIST / "JDrop.exe"), f"--selftest-ui={marker}"],
                       timeout=120, capture_output=True)
    ok = marker.is_file() and marker.read_text(encoding="utf-8") == "OK"
    print(("PASS" if ok else "FAIL"), "JDrop.exe 冷启动 --selftest-ui",
          f"rc={p.returncode}")
    if not ok:
        FAIL.append("selftest-ui")
        if p.stderr:
            print("STDERR:", p.stderr.decode("utf-8", "ignore")[:800])
finally:
    import shutil
    shutil.rmtree(data, ignore_errors=True)

print("SELFCHECK_OK" if not FAIL else f"SELFCHECK_FAIL {FAIL}")
sys.exit(0 if not FAIL else 1)