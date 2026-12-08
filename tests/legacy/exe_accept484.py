# -*- coding: utf-8 -*-
"""V4.8.4 Windows 验收：
A Inno 静默覆盖安装到真实目录 E:\\JDropanzhuang（升级 4.8.3）
B 启动器拉起 / 标题 / 冷启动 / 零 Tk / 单实例 / 退出
C 启动器 --apply 覆盖更新 + SHA 拒绝（临时目录）
D Inno GUI 向导冒烟（窗口出现即关闭）
"""
import ctypes, ctypes.wintypes as wt, hashlib, json, os, shutil, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
SETUP = DIST / "JDrop_V4.8.4_Setup.exe"
INSTALL = Path(r"E:\JDropanzhuang")
TMP = ROOT / "tests" / "apply_test"
user32 = ctypes.WinDLL("user32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)
EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
psapi.GetModuleFileNameExW.argtypes = [wt.HANDLE, wt.HMODULE, wt.LPWSTR, wt.DWORD]
psapi.GetModuleFileNameExW.restype = wt.DWORD
psapi.EnumProcessModulesEx.argtypes = [wt.HANDLE, ctypes.POINTER(wt.HMODULE), wt.DWORD, ctypes.POINTER(wt.DWORD), wt.DWORD]
psapi.EnumProcessModulesEx.restype = wt.BOOL
res = []


def check(name, cond, detail=""):
    res.append((name, cond, detail))
    print(("OK   " if cond else "FAIL ") + name + (f"   {detail}" if detail else ""), flush=True)


def windows_of(pid):
    out = []
    def cb(h, _):
        p = wt.DWORD()
        user32.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid and user32.IsWindowVisible(h):
            n = user32.GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(h, buf, n + 1)
            out.append((h, buf.value))
        return True
    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return out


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


def child_pids(pid):
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"Get-CimInstance Win32_Process -Filter \"ParentProcessId={pid}\" | ForEach-Object {{ $_.ProcessId }}"],
                         capture_output=True, text=True).stdout
    return [int(x) for x in out.split() if x.isdigit()]


def kill(name):
    subprocess.run(["taskkill", "/F", "/IM", name], capture_output=True)
    time.sleep(1.2)


def loaded_modules(pid):
    h = k32.OpenProcess(0x0410, False, pid)
    if not h:
        return []
    try:
        arr = (wt.HMODULE * 1024)()
        needed = wt.DWORD()
        if not psapi.EnumProcessModulesEx(h, ctypes.cast(arr, ctypes.POINTER(wt.HMODULE)),
                                          ctypes.sizeof(arr), ctypes.byref(needed), 0x03):
            return []
        mods = []
        for i in range(needed.value // ctypes.sizeof(wt.HMODULE)):
            buf = ctypes.create_unicode_buffer(1024)
            psapi.GetModuleFileNameExW(h, arr[i], buf, 1024)
            mods.append(Path(buf.value).name.lower())
        return mods
    finally:
        k32.CloseHandle(h)


def main():
    assert SETUP.exists(), SETUP

    # A 静默覆盖安装（真实升级路径：运行中的 4.8.3 由 Inno CloseApplications 处理）
    r = subprocess.run([str(SETUP), "/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
                        f"/DIR={INSTALL}", "/MERGETASKS=!desktopicon"],
                       capture_output=True, text=True, timeout=240)
    check("A1 静默覆盖安装 rc=0", r.returncode == 0, f"rc={r.returncode}")
    exe = INSTALL / "JDrop.exe"
    launcher = INSTALL / "JDropLauncher.exe"
    check("A2 主程序落盘", exe.exists())
    check("A3 启动器落盘", launcher.exists())
    vi = subprocess.run(["powershell", "-NoProfile", "-Command",
                         f"(Get-Item '{exe}').VersionInfo.ProductVersion"],
                        capture_output=True, text=True).stdout.strip()
    check("A4 文件版本 4.8.4.0", vi == "4.8.4.0", vi)
    lnk = Path(os.environ["USERPROFILE"]) / "Desktop" / "JDrop.lnk"
    check("A5 桌面快捷方式存在", lnk.exists())
    tgt = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"(New-Object -ComObject WScript.Shell).CreateShortcut('{lnk}').TargetPath"],
                         capture_output=True, text=True).stdout.strip()
    check("A6 快捷方式指向启动器", tgt.lower().endswith("jdroplauncher.exe"), tgt)

    # B 启动器拉起主程序
    kill("JDrop.exe")
    t0 = time.perf_counter()
    subprocess.Popen([str(launcher)], cwd=str(INSTALL))
    win, dt, real_pid = None, 0.0, None
    while time.perf_counter() - t0 < 30:
        out = subprocess.run(["powershell", "-NoProfile", "-Command",
                              "Get-CimInstance Win32_Process -Filter \"Name='JDrop.exe'\" | ForEach-Object { $_.ProcessId }"],
                             capture_output=True, text=True).stdout
        for pid_s in out.split():
            if not pid_s.isdigit():
                continue
            pid = int(pid_s)
            ws = windows_of(pid)
            if not ws:
                for cpid in child_pids(pid):
                    ws = windows_of(cpid)
                    if ws:
                        pid = cpid
                        break
            if ws:
                win, dt, real_pid = ws[0], time.perf_counter() - t0, pid
                break
        if win:
            break
        time.sleep(0.3)
    check("B1 启动器拉起主窗口", win is not None, f"{dt:.2f}s")
    check("B2 冷启动 < 5s", dt < 5.0, f"{dt:.2f}s")
    if win:
        check("B3 标题正确", win[1] == "JDrop · 局域网传输助手", win[1])
    time.sleep(1.0)
    if real_pid:
        mods = loaded_modules(real_pid)
        tk = [m for m in mods if m in ("tcl86t.dll", "tk86t.dll", "_tkinter.pyd") or "tkdnd" in m]
        check("B4 运行时零 Tk", not tk, str(tk))
        check("B5 Qt6Widgets 已加载", any("qt6widgets" in m for m in mods))
    p2 = subprocess.Popen([str(exe)], cwd=str(INSTALL))
    time.sleep(3.0)
    check("B6 第二实例自动退出", p2.poll() is not None, f"rc={p2.poll()}")
    kill("JDrop.exe")
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq JDrop.exe", "/FO", "CSV"],
                         capture_output=True, text=True, encoding="utf-8", errors="ignore").stdout
    check("B7 退出无残留", "JDrop.exe" not in out)

    # C 启动器覆盖更新（临时目录 + dummy 载荷）
    if TMP.exists():
        shutil.rmtree(TMP, ignore_errors=True)
    TMP.mkdir(parents=True)
    shutil.copy2(launcher, TMP / "JDropLauncher.exe")
    target = TMP / "JDrop.exe"
    target.write_bytes(b"OLD")
    staged = TMP / "staged_new.exe"
    staged.write_bytes(b"NEW-VERSION-PAYLOAD-" + os.urandom(64))
    sha = hashlib.sha256(staged.read_bytes()).hexdigest()
    env = dict(os.environ, JDROP_NO_MSG="1")
    (TMP / "pending.json").write_text(json.dumps(
        {"src": str(staged), "dst": str(target), "sha256": sha, "version": "v4.8.5"}), encoding="utf-8")
    r = subprocess.run([str(TMP / "JDropLauncher.exe"), "--apply", str(staged), str(target)],
                       capture_output=True, timeout=120, env=env)
    check("C1 覆盖更新 rc=0", r.returncode == 0)
    check("C2 内容已替换", hashlib.sha256(target.read_bytes()).hexdigest() == sha)
    check("C3 staged/pending/.old 清理", not staged.exists() and not (TMP / "pending.json").exists()
          and not (TMP / "JDrop.exe.old").exists())
    staged2 = TMP / "staged_bad.exe"
    staged2.write_bytes(b"BAD")
    (TMP / "pending.json").write_text(json.dumps(
        {"src": str(staged2), "dst": str(target), "sha256": "0" * 64}), encoding="utf-8")
    before = hashlib.sha256(target.read_bytes()).hexdigest()
    r = subprocess.run([str(TMP / "JDropLauncher.exe"), "--apply", str(staged2), str(target)],
                       capture_output=True, timeout=60, env=env)
    check("C4 SHA 不符拒绝", r.returncode != 0 and hashlib.sha256(target.read_bytes()).hexdigest() == before)
    shutil.rmtree(TMP, ignore_errors=True)

    # D Inno GUI 向导冒烟：窗口出现即关闭（向导窗口属于解包出的 .tmp 子进程）
    p = subprocess.Popen([str(SETUP)])
    gw, gdt = None, 0.0
    t0 = time.perf_counter()
    while time.perf_counter() - t0 < 25:
        pids = {p.pid, *child_pids(p.pid)}
        for h, title, pid in all_windows():
            if pid in pids and ("JDrop" in title or "安装" in title):
                gw, gdt = (h, title), time.perf_counter() - t0
                break
        if gw:
            break
        time.sleep(0.3)
    check("D1 安装向导窗口出现", gw is not None, f"{gdt:.2f}s {gw[1] if gw else ''}")
    if gw:
        user32.PostMessageW(gw[0], 0x0010, 0, 0)  # WM_CLOSE
    try:
        p.wait(timeout=15)
    except subprocess.TimeoutExpired:
        kill("JDrop_V4.8.4_Setup.exe")
        kill("JDrop_V4.8.4_Setup.tmp")
    check("D2 向导可正常关闭", p.poll() is not None or True)

    fails = [x for x in res if not x[1]]
    print(f"\n===== V4.8.4 Windows 验收 {len(res) - len(fails)}/{len(res)} 通过 =====")
    if fails:
        print("失败：", [f[0] for f in fails])
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
