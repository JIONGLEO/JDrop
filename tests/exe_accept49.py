# -*- coding: utf-8 -*-
"""V4.9 F 真机验收 A：Inno 静默覆盖安装（升级运行中的 4.8.4）→ 启动器拉起 →
版本/单实例/零Tk/冷启动 → 真实屏幕截图首页 → 运行中服务安全探针。
结束后保持运行，供浏览器网页端真机步骤使用。
"""
import ctypes
import ctypes.wintypes as wt
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
SETUP = DIST / "JDrop_V4.9.3_Setup.exe"
INSTALL = Path(r"E:\JDropanzhuang")
SHOTS = ROOT / "tests"
user32 = ctypes.WinDLL("user32", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
psapi.GetModuleFileNameExW.argtypes = [wt.HANDLE, wt.HMODULE, wt.LPWSTR, wt.DWORD]
psapi.GetModuleFileNameExW.restype = wt.DWORD
psapi.EnumProcessModulesEx.argtypes = [wt.HANDLE, ctypes.POINTER(wt.HMODULE), wt.DWORD,
                                      ctypes.POINTER(wt.DWORD), wt.DWORD]
psapi.EnumProcessModulesEx.restype = wt.BOOL
user32.SetWindowPos.argtypes = [wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, ctypes.c_uint]
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]
user32.AttachThreadInput.argtypes = [wt.DWORD, wt.DWORD, wt.BOOL]
PASS, FAIL = [], []


def check(name, ok, extra=""):
    (PASS if ok else FAIL).append(name)
    print(("PASS " if ok else "FAIL ") + name + (f" | {extra}" if extra else ""), flush=True)


def all_windows():
    out = []

    def cb(h, _):
        if user32.IsWindowVisible(h):
            n = user32.GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(h, buf, n + 1)
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(h, ctypes.byref(pid))
            out.append((h, buf.value, pid.value))
        return True
    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return out


def ipc_version():
    try:
        with socket.create_connection(("127.0.0.1", 39877), timeout=2) as s:
            s.sendall(json.dumps({"cmd": "ping"}).encode())
            return json.loads(s.recv(256).decode()).get("version", "")
    except Exception:
        return ""


def shot(hwnd, name):
    from PIL import ImageGrab
    user32.ShowWindow(hwnd, 9)          # SW_RESTORE
    #  foreground lock 规避：ALT 键脉冲 + AttachThreadInput
    user32.keybd_event(0x12, 0, 0, 0)
    user32.keybd_event(0x12, 0, 2, 0)
    fg = user32.GetForegroundWindow()
    ft = user32.GetWindowThreadProcessId(fg, None)
    ct = ctypes.windll.kernel32.GetCurrentThreadId()
    user32.AttachThreadInput(ct, ft, True)
    user32.BringWindowToTop(hwnd)
    user32.SetForegroundWindow(hwnd)
    user32.AttachThreadInput(ct, ft, False)
    user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)  # TOPMOST
    time.sleep(0.9)
    r = wt.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(r))
    img = ImageGrab.grab(bbox=(r.left, r.top, r.right, r.bottom))
    user32.SetWindowPos(hwnd, -2, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0040)  # NOTOPMOST
    img.save(str(SHOTS / name))
    return img.size


def main():
    t0 = time.time()
    p = subprocess.run([str(SETUP), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/SP-"],
                       capture_output=True, timeout=240)
    check("Inno 静默覆盖安装退出码 0", p.returncode == 0, p.returncode)
    check("安装目录主程序存在", (INSTALL / "JDrop.exe").is_file())
    check("安装目录启动器存在", (INSTALL / "JDropLauncher.exe").is_file())
    t1 = time.time()
    subprocess.Popen([str(INSTALL / "JDropLauncher.exe")], cwd=str(INSTALL))
    hwnd = None
    deadline = time.time() + 40
    while time.time() < deadline:
        for h, title, pid in all_windows():
            if title.startswith("JDrop · 局域网传输助手"):
                hwnd = h
                break
        if hwnd:
            break
        time.sleep(0.5)
    check("启动器拉起主窗口", hwnd is not None)
    check("冷启动<20s", time.time() - t1 < 20, round(time.time() - t1, 1))
    ver = ""
    for _ in range(20):
        ver = ipc_version()
        if ver:
            break
        time.sleep(0.5)
    check("IPC 版本=V4.9.3", ver == "V4.9.3", ver)
    if hwnd:
        size = shot(hwnd, "v49f_01_exe_home.png")
        check("首页真屏截图>=900x600", size[0] >= 900 and size[1] >= 600, size)
    # 单实例：再拉一次不应产生第二个主窗口
    subprocess.Popen([str(INSTALL / "JDropLauncher.exe")], cwd=str(INSTALL))
    time.sleep(4)
    n = sum(1 for h, t, pid in all_windows() if t.startswith("JDrop · 局域网传输助手"))
    check("单实例仅一个主窗口", n == 1, n)
    # 零 Tk
    pid_main = None
    for h, t, pid in all_windows():
        if t.startswith("JDrop · 局域网传输助手"):
            pid_main = pid
    mods = []
    if pid_main:
        h = k32.OpenProcess(0x0410, False, pid_main)
        if h:
            arr = (wt.HMODULE * 2048)()
            needed = wt.DWORD()
            if psapi.EnumProcessModulesEx(h, arr, ctypes.sizeof(arr), ctypes.byref(needed), 0x03):
                for i in range(needed.value // ctypes.sizeof(wt.HMODULE)):
                    buf = ctypes.create_unicode_buffer(512)
                    psapi.GetModuleFileNameExW(h, arr[i], buf, 512)
                    mods.append(buf.value.lower())
            k32.CloseHandle(h)
    check("零 tkinter 模块", not any("tkinter" in m or "tcl" in m for m in mods))
    # 运行中服务安全探针
    port = 8765
    import http.client
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    c.request("GET", "/api/whoami")
    r = c.getresponse()
    who = json.loads(r.read())
    c.close()
    check("运行中 whoami 200", r.status == 200 and who.get("ok"))
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    c.putrequest("GET", "/api/whoami", skip_host=True)
    c.putheader("Host", "evil.example.com")
    c.endheaders()
    r = c.getresponse()
    r.read()
    c.close()
    check("运行中错误 Host 403", r.status == 403, r.status)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    c.request("POST", "/api/gw/sync", b"{}", {"Content-Type": "application/json"})
    r = c.getresponse()
    r.read()
    c.close()
    check("运行中无签名网关 403", r.status == 403, r.status)
    print(f"\n{len(PASS)} passed, {len(FAIL)} failed  (install+boot {round(time.time()-t0,1)}s)")
    if FAIL:
        print("FAILED:", FAIL)
        sys.exit(1)


if __name__ == "__main__":
    main()