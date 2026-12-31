# -*- coding: utf-8 -*-
"""JDrop Setup —— V4.8.3 安装器（纯标准库 + ctypes Win32 轻 GUI）。

- 内嵌 JDrop.exe（主程序）与 JDropLauncher.exe（启动器/更新器），PyInstaller datas 打入。
- 默认安装到 E:\\JDropanzhuang（界面可改路径；命令行 --dir 覆盖；--silent 静默）。
- 释放文件 → 写 install.json → 创建桌面 / 开始菜单快捷方式（指向启动器，
  保证后续覆盖更新时主程序 exe 不被快捷方式占用）→ 可一键启动。
- 不写注册表卸载项之外的系统位置、不关防火墙、不需要管理员权限。
- 覆盖安装：保留用户数据（数据在 user_data 目录，与安装目录无关）。
署名：小囧同学
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path

# V4.15.1 F7：本模块为历史内置安装器，已被 build/JDrop_V4.10.spec 排除、不参与正式交付；
# 这里把版本标签与默认目录对齐现实（原先 VERSION_LABEL="V4.9"、默认目录写死 E:\JDropanzhuang 均已过时），
# 仅保留给便携版自安装/测试使用。
VERSION = "5.3.1.0"
VERSION_LABEL = "V5.3.1"
DEFAULT_DIR = os.path.join(
    os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "Programs", "JDrop")
PRODUCT = "JDrop"
SUBTITLE = "局域网传输助手"

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_SETFONT = 0x0030
WM_APP = 0x8000
WM_PROGRESS = WM_APP + 1
WM_DONE = WM_APP + 2
WS_OVERLAPPED = 0x00000000
WS_CAPTION = 0x00C00000
WS_SYSMENU = 0x00080000
WS_MINIMIZEBOX = 0x00020000
WS_VISIBLE = 0x10000000
WS_CHILD = 0x40000000
WS_TABSTOP = 0x00010000
ES_AUTOHSCROLL = 0x0080
BS_PUSHBUTTON = 0x00000000
PBS_SMOOTH = 0x01
PBM_SETRANGE32 = 0x0400 + 6
PBM_SETPOS = 0x0400 + 2
IDC_INSTALL = 1001
IDC_LAUNCH = 1002

_state = {"progress": 0, "status": "准备安装", "done": False, "ok": False,
          "dir": DEFAULT_DIR, "hwnd": None, "lock": threading.Lock()}


def _set_status(text: str, progress: int | None = None):
    with _state["lock"]:
        _state["status"] = text
        if progress is not None:
            _state["progress"] = progress
    if _state["hwnd"]:
        user32.PostMessageW(_state["hwnd"], WM_PROGRESS, 0, 0)


def _payload(name: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).parent))
    p = base / name
    if not p.is_file():
        # 源码调试形态：build 输出目录
        alt = Path(__file__).parent.parent / "dist" / name
        if alt.is_file():
            return alt
    return p


def _copy_with_progress(src: Path, dst: Path, lo: int, hi: int):
    total = src.stat().st_size
    done = 0
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        while True:
            chunk = fi.read(1024 * 1024)
            if not chunk:
                break
            fo.write(chunk)
            done += len(chunk)
            pct = lo + int((hi - lo) * done / max(1, total))
            _set_status(f"正在释放 {src.name} … {done * 100 // max(1, total)}%", pct)


def _make_shortcut(lnk: Path, target: Path, workdir: Path, icon: Path):
    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        f"$s = $ws.CreateShortcut('{lnk}'); "
        f"$s.TargetPath = '{target}'; "
        f"$s.WorkingDirectory = '{workdir}'; "
        f"$s.IconLocation = '{icon},0'; "
        f"$s.Description = '{PRODUCT} · {SUBTITLE}'; "
        "$s.Save()"
    )
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                   capture_output=True, timeout=30,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def do_install(target_dir: str) -> tuple:
    """执行安装。返回 (ok, msg)。"""
    d = Path(target_dir)
    try:
        d.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        return False, f"无法创建安装目录：{e}"
    app_src, launcher_src = _payload("JDrop.exe"), _payload("JDropLauncher.exe")
    for p in (app_src, launcher_src):
        if not p.is_file():
            return False, f"安装器缺少内嵌文件：{p.name}"
    app_dst, launcher_dst = d / "JDrop.exe", d / "JDropLauncher.exe"
    # 主程序运行中不可覆盖
    for dst in (app_dst, launcher_dst):
        if dst.exists():
            try:
                with open(dst, "r+b"):
                    pass
            except PermissionError:
                return False, "JDrop 正在运行，请先退出后再安装（托盘右键 → 退出）"
            except OSError:
                pass
    try:
        _set_status("正在释放主程序…", 2)
        _copy_with_progress(app_src, app_dst, 2, 70)
        _set_status("正在释放启动器…", 70)
        _copy_with_progress(launcher_src, launcher_dst, 70, 82)
        _set_status("正在写入安装信息…", 84)
        (d / "install.json").write_text(json.dumps({
            "product": PRODUCT, "subtitle": SUBTITLE, "version": VERSION,
            "dir": str(d), "installed_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "installer": f"JDrop_{VERSION_LABEL}_Setup",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        _set_status("正在创建快捷方式…", 88)
        if os.environ.get("JDROP_NO_SHORTCUT") != "1":   # 测试钩子：验收安装不污染真实桌面
            desktop = Path(os.environ.get("USERPROFILE", str(Path.home()))) / "Desktop"
            programs = Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs"
            for base in (desktop, programs):
                try:
                    if base.is_dir():
                        _make_shortcut(base / "JDrop.lnk", launcher_dst, d, app_dst)
                except Exception:
                    pass
        _set_status("安装完成", 100)
        return True, str(d)
    except Exception as e:
        return False, f"安装失败：{e}"


def _launch_installed(d: Path):
    launcher = d / "JDropLauncher.exe"
    try:
        subprocess.Popen([str(launcher)], cwd=str(d), close_fds=True,
                         creationflags=getattr(subprocess, "DETACHED_PROCESS", 0))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 静默模式
# ---------------------------------------------------------------------------

def silent_install(target_dir: str) -> int:
    _state["hwnd"] = None
    ok, msg = do_install(target_dir)
    print(("OK " if ok else "FAIL ") + msg)
    return 0 if ok else 1


# ---------------------------------------------------------------------------
# Win32 轻 GUI
# ---------------------------------------------------------------------------

def gui_install(initial_dir: str) -> int:
    _state["dir"] = initial_dir
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass

    WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_long, wintypes.HWND, wintypes.UINT,
                                 wintypes.WPARAM, wintypes.LPARAM)
    hinst = kernel32.GetModuleHandleW(None)
    cls_name = "JDropSetupWnd"

    controls = {}

    def wndproc(hwnd, msg, wparam, lparam):
        if msg == WM_COMMAND:
            cid = wparam & 0xFFFF
            if cid == IDC_INSTALL and not _state["done"]:
                buf = ctypes.create_unicode_buffer(1024)
                user32.GetWindowTextW(controls["edit"], buf, 1024)
                _state["dir"] = buf.value.strip() or DEFAULT_DIR
                user32.EnableWindow(controls["install"], False)
                user32.EnableWindow(controls["edit"], False)

                def work():
                    ok, msg = do_install(_state["dir"])
                    with _state["lock"]:
                        _state["done"] = True
                        _state["ok"] = ok
                        _state["status"] = ("安装完成，可立即启动" if ok else msg)
                        _state["progress"] = 100 if ok else _state["progress"]
                    user32.PostMessageW(hwnd, WM_DONE, int(ok), 0)
                threading.Thread(target=work, daemon=True).start()
            elif cid == IDC_LAUNCH and _state["done"] and _state["ok"]:
                _launch_installed(Path(_state["dir"]))
                user32.DestroyWindow(hwnd)
            return 0
        if msg == WM_PROGRESS:
            with _state["lock"]:
                pct, text = _state["progress"], _state["status"]
            user32.SendMessageW(controls["bar"], PBM_SETPOS, pct, 0)
            user32.SetWindowTextW(controls["status"], text)
            return 0
        if msg == WM_DONE:
            ok = bool(wparam)
            with _state["lock"]:
                text = _state["status"]
            user32.SetWindowTextW(controls["status"], text)
            user32.SendMessageW(controls["bar"], PBM_SETPOS,
                                _state["progress"], 0)
            if ok:
                user32.EnableWindow(controls["launch"], True)
                user32.SetWindowTextW(controls["install"], "已完成")
            else:
                user32.EnableWindow(controls["install"], True)
                user32.EnableWindow(controls["edit"], True)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    cb = WNDPROC(wndproc)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                  ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                  ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                  ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                  ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

    wc = WNDCLASSW()
    wc.style = 3
    wc.lpfnWndProc = cb
    wc.hInstance = hinst
    wc.hCursor = user32.LoadCursorW(None, ctypes.c_wchar_p(32512))
    wc.hbrBackground = ctypes.cast(kernel32.GetStockObject(5), wintypes.HBRUSH)  # WHITE_BRUSH+1? 5=LTGRAY? use COLOR_WINDOW
    wc.hbrBackground = ctypes.cast(user32.GetSysColorBrush(5), wintypes.HBRUSH)  # COLOR_WINDOW=5
    wc.lpszClassName = cls_name
    user32.RegisterClassW(ctypes.byref(wc))

    GW = 520
    GH = 330
    sx = (user32.GetSystemMetrics(0) - GW) // 2
    sy = (user32.GetSystemMetrics(1) - GH) // 2
    hwnd = user32.CreateWindowExW(0, cls_name, f"{PRODUCT} {VERSION_LABEL} 安装程序 · {SUBTITLE}",
                                  WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU | WS_MINIMIZEBOX | WS_VISIBLE,
                                  sx, sy, GW, GH, None, None, hinst, None)
    _state["hwnd"] = hwnd
    font = ctypes.cast(kernel32.GetStockObject(17), wintypes.HANDLE)  # DEFAULT_GUI_FONT

    def ctl(cls, text, x, y, w, h, style=WS_CHILD | WS_VISIBLE, cid=0):
        hc = user32.CreateWindowExW(0, cls, text, style, x, y, w, h,
                                    hwnd, ctypes.c_void_p(cid), hinst, None)
        user32.SendMessageW(hc, WM_SETFONT, ctypes.cast(font, wintypes.WPARAM), 1)
        return hc

    ctl("STATIC", f"安装 {PRODUCT} {VERSION_LABEL}（{SUBTITLE}）", 24, 20, 460, 22)
    ctl("STATIC", "安装目录：", 24, 58, 460, 20)
    controls["edit"] = ctl("EDIT", initial_dir, 24, 82, 456, 28,
                           WS_CHILD | WS_VISIBLE | WS_TABSTOP | ES_AUTOHSCROLL)
    controls["bar"] = ctl("msctls_progress32", "", 24, 130, 456, 18,
                          WS_CHILD | WS_VISIBLE | PBS_SMOOTH)
    user32.SendMessageW(controls["bar"], PBM_SETRANGE32, 0, 100)
    controls["status"] = ctl("STATIC", "准备安装", 24, 160, 456, 40)
    controls["install"] = ctl("BUTTON", "开始安装", 24, 214, 140, 36,
                              WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON, IDC_INSTALL)
    controls["launch"] = ctl("BUTTON", "启动 JDrop", 180, 214, 140, 36,
                             WS_CHILD | WS_VISIBLE | WS_TABSTOP | BS_PUSHBUTTON, IDC_LAUNCH)
    user32.EnableWindow(controls["launch"], False)
    ctl("STATIC", "覆盖安装不影响聊天记录与接收文件；卸载直接删除安装目录即可。",
        24, 262, 460, 20)

    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        if not user32.IsDialogMessageW(hwnd, ctypes.byref(msg)):
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
    return 0 if _state["ok"] else 1


def main() -> int:
    args = sys.argv[1:]
    target = DEFAULT_DIR
    if "--dir" in args:
        i = args.index("--dir")
        if i + 1 < len(args):
            target = args[i + 1]
    if "--silent" in args:
        return silent_install(target)
    return gui_install(target)


if __name__ == "__main__":
    sys.exit(main())
