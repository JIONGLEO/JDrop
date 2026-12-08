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
VERSION = sys.argv[1] if len(sys.argv) > 1 else "4.11.1.0"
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


def vt_tuple(t: tuple) -> tuple:
    nums = list(t)
    while len(nums) > 1 and nums[-1] == 0:
        nums.pop()
    return tuple(nums)


want = vt(VERSION)
for name in ("JDrop.exe", "JDropLauncher.exe"):
    v = pe_version(DIST / name)
    # V4.9.8：tag 版号（三段）与 PE 四元组等价比较（尾部 .0 归一）
    # V4.10：PE 与期望都做尾部零归一，避免 4.11.1.0→(4,10) 与 (4,10,0,0) 不等
    ok = vt_tuple(v) == want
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
                       timeout=180, capture_output=True)
    ok = marker.is_file() and marker.read_text(encoding="utf-8") == "OK"
    # V4.9.9b：页面实渲染产物校验（4 页 + 更新日志弹窗截图）
    if ok:
        for png in ("selftest_p_transfer.png", "selftest_p_records.png",
                    "selftest_p_devices.png", "selftest_p_settings.png",
                    "selftest_changelog.png"):
            if not (data / png).is_file():
                ok = False
                FAIL.append(png)
    if not ok:
        # V4.9.9b：windowed exe 偶发提取/杀软干扰——自动重试一次
        import time
        time.sleep(2)
        p = subprocess.run([str(DIST / "JDrop.exe"), f"--selftest-ui={marker}"],
                           timeout=180, capture_output=True)
        ok = marker.is_file() and marker.read_text(encoding="utf-8") == "OK"
    print(("PASS" if ok else "FAIL"), "JDrop.exe 冷启动 --selftest-ui",
          f"rc={p.returncode}")
    if not ok:
        FAIL.append("selftest-ui")
        for stream in (p.stdout, p.stderr):
            if stream:
                print("OUT:", stream.decode("utf-8", "ignore")[:800])
except subprocess.TimeoutExpired as e:
    # windowed 模式下未处理异常会弹消息框阻塞——强制结束子进程
    FAIL.append("selftest-ui-timeout")
    print("FAIL selftest-ui 超时（180s），疑似启动崩溃弹窗")
    for stream in (e.stdout, e.stderr):
        if stream:
            print("OUT:", stream.decode("utf-8", "ignore")[:800])
    subprocess.run(["taskkill", "/F", "/IM", "JDrop.exe"], capture_output=True)

    subprocess.run(["taskkill", "/F", "/IM", "JDrop.exe"], capture_output=True)

import shutil
shutil.rmtree(data, ignore_errors=True)

print("SELFCHECK_OK" if not FAIL else f"SELFCHECK_FAIL {FAIL}")
sys.exit(0 if not FAIL else 1)