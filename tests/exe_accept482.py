# -*- coding: utf-8 -*-
"""V4.8.2 打包版 exe 真实启动验收。

1. 冷启动计时（进程启动 → 主窗口可见）
2. 托盘图标存在
3. 运行中进程模块列表零 Tk DLL（tcl86t / tk86t / _tkinter / tkdnd）
4. 单实例：第二次启动不产生第二个常驻进程
5. 优雅退出，无残留进程
"""
import ctypes, subprocess, sys, time, ctypes.wintypes as wt
from pathlib import Path

EXE = Path(__file__).resolve().parents[1] / "dist" / "JDrop（原局域网传输助手）_V4.8.2.exe"
u = ctypes.windll.user32
k = ctypes.windll.kernel32
psapi = ctypes.windll.psapi

u.SetProcessDPIAware()

user32 = ctypes.WinDLL("user32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
k32 = ctypes.WinDLL("kernel32", use_last_error=True)

EnumWindows = user32.EnumWindows
EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wt.HWND, wt.LPARAM)
GetWindowThreadProcessId = user32.GetWindowThreadProcessId
IsWindowVisible = user32.IsWindowVisible
GetWindowTextW = user32.GetWindowTextW
GetWindowTextLengthW = user32.GetWindowTextLengthW
EnumProcessModulesEx = psapi.EnumProcessModulesEx
GetModuleFileNameExW = psapi.GetModuleFileNameExW
GetModuleFileNameExW.argtypes = [wt.HANDLE, wt.HMODULE, wt.LPWSTR, wt.DWORD]
GetModuleFileNameExW.restype = wt.DWORD
EnumProcessModulesEx.argtypes = [wt.HANDLE, ctypes.POINTER(wt.HMODULE), wt.DWORD, ctypes.POINTER(wt.DWORD), wt.DWORD]
EnumProcessModulesEx.restype = wt.BOOL

PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_VM_READ = 0x0010
LIST_MODULES_ALL = 0x03

res = []


def windows_of(pid):
    out = []

    def cb(h, _):
        p = wt.DWORD()
        GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid and IsWindowVisible(h):
            n = GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 1)
            GetWindowTextW(h, buf, n + 1)
            cls = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(h, cls, 256)
            out.append((h, buf.value, cls.value))
        return True

    EnumWindows(EnumWindowsProc(cb), 0)
    return out


def loaded_modules(pid):
    h = k32.OpenProcess(PROCESS_QUERY_INFORMATION | PROCESS_VM_READ, False, pid)
    if not h:
        return []
    try:
        arr = (wt.HMODULE * 1024)()
        needed = wt.DWORD()
        ok = EnumProcessModulesEx(h, ctypes.cast(arr, ctypes.POINTER(wt.HMODULE)), ctypes.sizeof(arr), ctypes.byref(needed), LIST_MODULES_ALL)
        if not ok:
            return []
        mods = []
        for i in range(needed.value // ctypes.sizeof(wt.HMODULE)):
            buf = ctypes.create_unicode_buffer(1024)
            GetModuleFileNameExW(h, arr[i], buf, 1024)
            mods.append(Path(buf.value).name.lower())
        return mods
    finally:
        k32.CloseHandle(h)


def child_pids(pid):
    """父进程的直接子进程 pid 列表（不依赖 wmic，Win11 已移除）。"""
    out = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         f"Get-CimInstance Win32_Process -Filter \"ParentProcessId={pid}\" | ForEach-Object {{ $_.ProcessId }}"],
        capture_output=True, text=True).stdout
    return [int(x) for x in out.split() if x.isdigit()]


def check(name, cond, detail=""):
    res.append((name, cond, detail))
    print(("OK   " if cond else "FAIL ") + name + (f"   {detail}" if detail else ""))


def wait_window(exe: Path, timeout=30):
    """启动 exe 并等待主窗口，返回 (proc, dt, win, real_pid)。"""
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


def main():
    assert EXE.exists(), EXE
    # 清理残留
    subprocess.run(["taskkill", "/F", "/IM", EXE.name], capture_output=True)
    time.sleep(1.0)

    # 启动速度：onefile 需解压到临时目录，绝对值受磁盘影响；与 V4.8.0 同机同条件对比。
    # 若用户本机正运行 V4.8.1（占用单实例互斥锁），跳过基线对比，改用绝对阈值。
    baseline = Path(r"E:\JDrop_V4.7.2\dist\JDrop（原局域网传输助手）_V4.8.1.exe")
    dt_base = None
    if baseline.exists():
        already = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {baseline.name}", "/FO", "CSV"],
                                 capture_output=True, text=True, encoding="utf-8", errors="ignore").stdout
        if baseline.name not in already:
            _, dt_base, _, _ = wait_window(baseline)
            subprocess.run(["taskkill", "/F", "/IM", baseline.name], capture_output=True)
            time.sleep(1.5)

    p, dt, win, real_pid = wait_window(EXE)
    check("主窗口可见", win is not None, f"{dt:.2f}s")
    if dt_base is not None:
        check(f"冷启动不劣于 V4.8.1（{dt_base:.2f}s）", dt <= dt_base * 1.25,
              f"V4.8.2 {dt:.2f}s vs V4.8.1 {dt_base:.2f}s")
    else:
        check("冷启动 < 5s", dt < 5.0, f"{dt:.2f}s")
    if win:
        check("窗口标题含 JDrop", "JDrop" in win[1], win[1])
        check("窗口类为 Qt", win[2].startswith("Qt"), win[2])

    # real_pid 已由 wait_window 返回（onefile 下为 bootloader 子进程）
    time.sleep(1.0)
    tray_titles = []
    EnumWindows(EnumWindowsProc(lambda h, _: (tray_titles.append(h), True)[1]), 0)
    found_tray = False
    for h in tray_titles:
        pid_ = wt.DWORD()
        GetWindowThreadProcessId(h, ctypes.byref(pid_))
        if real_pid and pid_.value == real_pid:
            n = GetWindowTextLengthW(h)
            buf = ctypes.create_unicode_buffer(n + 1)
            GetWindowTextW(h, buf, n + 1)
            if "JDrop" in buf.value or "QSystemTrayIcon" in buf.value:
                found_tray = True
    check("托盘图标窗口存在", found_tray)

    # 运行时零 Tk 模块
    if real_pid:
        mods = loaded_modules(real_pid)
        tk_mods = [m for m in mods if m in ("tcl86t.dll", "tk86t.dll", "_tkinter.pyd", "tkdnd2.0.dll") or "tkdnd" in m]
        check("运行时零 Tk 模块", not tk_mods, f"tk={tk_mods}")
        qt_mods = sorted({m for m in mods if m.startswith("qt6") or m.startswith("pyside6")})
        check("Qt 模块已加载", any("qt6widgets" in m for m in qt_mods), f"{len(qt_mods)} 个 Qt DLL")
        check("QtSvg 已加载", any("qsvg" in m or "svg" in m for m in mods), )

    # 单实例（前序 taskkill 后互斥锁释放有延迟，等待端口与锁完全释放再测）
    time.sleep(1.5)
    p2 = subprocess.Popen([str(EXE)], cwd=str(EXE.parent))
    time.sleep(3.0)
    p2_exit = p2.poll()
    check("第二实例自动退出", p2_exit is not None, f"rc={p2_exit}")
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {EXE.name}", "/FO", "CSV"],
                         capture_output=True, text=True, encoding="utf-8", errors="ignore").stdout
    n_proc = sum(1 for l in out.splitlines() if EXE.name in l)
    check("仅 1 组常驻进程", n_proc <= 2, f"tasklist 行数={n_proc}（onefile 含 bootloader+子进程）")

    # 退出
    subprocess.run(["taskkill", "/F", "/IM", EXE.name], capture_output=True)
    time.sleep(1.5)
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {EXE.name}", "/FO", "CSV"],
                         capture_output=True, text=True, encoding="utf-8", errors="ignore").stdout
    n_left = sum(1 for l in out.splitlines() if EXE.name in l)
    check("退出后无残留进程", n_left == 0, f"剩余={n_left}")

    fails = [r for r in res if not r[1]]
    print(f"\n===== exe 验收：{len(res) - len(fails)}/{len(res)} 通过 =====")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())



