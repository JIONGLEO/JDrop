# -*- coding: utf-8 -*-
"""V4.8.3 打包版真实验收：
A 静默安装（测试目录，不建快捷方式）→ 文件齐全
B 安装版主程序冷启动 / 标题 / 零 Tk / 单实例 / 退出
C 启动器拉起主程序
D 启动器 --apply 覆盖更新（含 SHA 校验拒绝）
"""
import ctypes, ctypes.wintypes as wt, hashlib, json, os, shutil, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
SETUP = DIST / "JDrop_V4.8.3_Setup.exe"
TESTDIR = ROOT / "tests" / "install_test"
u = ctypes.windll.user32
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
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(h, cls, 256)
            out.append((h, buf.value, cls.value))
        return True
    user32.EnumWindows(EnumWindowsProc(cb), 0)
    return out


def child_pids(pid):
    out = subprocess.run(["powershell", "-NoProfile", "-Command",
                          f"Get-CimInstance Win32_Process -Filter \"ParentProcessId={pid}\" | ForEach-Object {{ $_.ProcessId }}"],
                         capture_output=True, text=True).stdout
    return [int(x) for x in out.split() if x.isdigit()]


def wait_window(exe, timeout=30):
    t0 = time.perf_counter()
    p = subprocess.Popen([str(exe)], cwd=str(exe.parent))
    win, real_pid = None, p.pid
    while time.perf_counter() - t0 < timeout:
        ws = windows_of(p.pid)
        if not ws:
            for cpid in child_pids(p.pid):
                ws = windows_of(cpid)
                if ws:
                    real_pid = cpid
                    break
        if ws:
            win = ws[0]
            break
        time.sleep(0.05)
    return p, time.perf_counter() - t0, win, real_pid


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


def kill(name):
    subprocess.run(["taskkill", "/F", "/IM", name], capture_output=True)
    time.sleep(1.2)


def main():
    assert SETUP.exists(), SETUP
    # A 静默安装
    if TESTDIR.exists():
        shutil.rmtree(TESTDIR, ignore_errors=True)
    env = dict(os.environ, JDROP_NO_SHORTCUT="1")
    r = subprocess.run([str(SETUP), "--silent", "--dir", str(TESTDIR)], env=env,
                       capture_output=True, text=True, timeout=120)
    check("A1 静默安装 rc=0", r.returncode == 0, r.stdout.strip()[:80])
    check("A2 主程序落盘", (TESTDIR / "JDrop.exe").exists())
    check("A3 启动器落盘", (TESTDIR / "JDropLauncher.exe").exists())
    meta = json.loads((TESTDIR / "install.json").read_text(encoding="utf-8"))
    check("A4 install.json", meta["version"] == "4.8.3.0" and meta["product"] == "JDrop")

    exe = TESTDIR / "JDrop.exe"
    launcher = TESTDIR / "JDropLauncher.exe"
    kill("JDrop.exe")

    # B 主程序
    p, dt, win, real_pid = wait_window(exe)
    check("B1 主窗口可见", win is not None, f"{dt:.2f}s")
    check("B2 冷启动 < 5s", dt < 5.0, f"{dt:.2f}s")
    if win:
        check("B3 标题=JDrop · 局域网传输助手", win[1] == "JDrop · 局域网传输助手", win[1])
        check("B4 Qt 窗口类", win[2].startswith("Qt"), win[2])
    time.sleep(1.0)
    if real_pid:
        mods = loaded_modules(real_pid)
        tk = [m for m in mods if m in ("tcl86t.dll", "tk86t.dll", "_tkinter.pyd") or "tkdnd" in m]
        check("B5 运行时零 Tk", not tk, str(tk))
        check("B6 Qt6Widgets 已加载", any("qt6widgets" in m for m in mods))
    # 单实例
    p2 = subprocess.Popen([str(exe)], cwd=str(exe.parent))
    time.sleep(3.0)
    check("B7 第二实例自动退出", p2.poll() is not None, f"rc={p2.poll()}")
    kill("JDrop.exe")
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq JDrop.exe", "/FO", "CSV"],
                         capture_output=True, text=True, encoding="utf-8", errors="ignore").stdout
    check("B8 退出无残留", "JDrop.exe" not in out)

    # C 启动器拉起（onefile 下主程序是孙进程且 launcher 即退，按进程名找窗口）
    t0 = time.perf_counter()
    subprocess.Popen([str(launcher)], cwd=str(TESTDIR))
    win, dt = None, 0.0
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
                        break
            if ws:
                win, dt = ws[0], time.perf_counter() - t0
                break
        if win:
            break
        time.sleep(0.3)
    check("C1 启动器拉起主窗口", win is not None, f"{dt:.2f}s")
    if win:
        check("C2 标题正确", win[1] == "JDrop · 局域网传输助手", win[1])
    kill("JDrop.exe")
    kill("JDropLauncher.exe")

    # D 启动器覆盖更新（走真实链路：pending.json 提供 SHA；dummy 文件避免再启 Qt）
    env = dict(os.environ, JDROP_NO_MSG="1")
    target = TESTDIR / "JDrop.exe"
    staged = TESTDIR / "staged_new.exe"
    staged.write_bytes(b"NEW-VERSION-PAYLOAD-" + os.urandom(64))
    sha = hashlib.sha256(staged.read_bytes()).hexdigest()
    (TESTDIR / "pending.json").write_text(json.dumps(
        {"src": str(staged), "dst": str(target), "sha256": sha, "version": "v4.8.4"}), encoding="utf-8")
    r = subprocess.run([str(launcher), "--apply", str(staged), str(target)],
                       capture_output=True, timeout=120, env=env)
    check("D1 覆盖更新 rc=0", r.returncode == 0)
    check("D2 内容已替换", hashlib.sha256(target.read_bytes()).hexdigest() == sha)
    check("D3 staged 已清理", not staged.exists())
    check("D4 无 .old 残留", not (TESTDIR / "JDrop.exe.old").exists())
    check("D4b pending 已清理", not (TESTDIR / "pending.json").exists())
    # SHA 不符拒绝
    staged2 = TESTDIR / "staged_bad.exe"
    staged2.write_bytes(b"BAD")
    (TESTDIR / "pending.json").write_text(json.dumps(
        {"src": str(staged2), "dst": str(target), "sha256": "0" * 64, "version": "v4.8.4"}), encoding="utf-8")
    before = hashlib.sha256(target.read_bytes()).hexdigest()
    r = subprocess.run([str(launcher), "--apply", str(staged2), str(target)],
                       capture_output=True, timeout=60, env=env)
    after = hashlib.sha256(target.read_bytes()).hexdigest()
    check("D5 SHA 不符拒绝替换", r.returncode != 0 and before == after)

    fails = [x for x in res if not x[1]]
    print(f"\n===== exe 验收 {len(res) - len(fails)}/{len(res)} 通过 =====")
    if fails:
        print("失败：", [f[0] for f in fails])
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
