# -*- coding: utf-8 -*-
"""autostart —— 开机自启动（跨平台，用户级，无需管理员）。

Windows：HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run 值 "JDrop"，
         指向安装目录的 JDropLauncher.exe（无则当前 exe）并带 --autostart。
macOS  ：~/Library/LaunchAgents/com.jdrop.autostart.plist，RunAtLoad 打开 .app。
Linux  ：~/.config/autostart/JDrop.desktop。

set_enabled 幂等：仅在目标状态与当前不一致时才写盘，避免每次启动都改注册表。
署名：小囧同学
"""
from __future__ import annotations

import os
import sys
import plistlib
import tempfile
from pathlib import Path

APP_NAME = "JDrop"
WIN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
WIN_VALUE = "JDrop"
MAC_LABEL = "com.jdrop.autostart"


def _launch_command() -> str:
    """返回开机启动命令字符串（含 --autostart）。"""
    if sys.platform == "win32":
        import subprocess
        base = Path(sys.executable)
        launcher = base.parent / "JDropLauncher.exe"
        exe = launcher if launcher.is_file() else base
        return subprocess.list2cmdline([str(exe), "--autostart"])
    if sys.platform == "darwin":
        app = _mac_app_bundle()
        return f"/usr/bin/open -g {str(app)!r} --args --autostart"
    # Linux
    return f"{sys.executable} --autostart"


def _mac_app_bundle() -> Path:
    p = Path(sys.executable).resolve()
    for i, seg in enumerate(p.parts):
        if seg.endswith(".app"):
            return Path(*p.parts[:i + 1])
    return p.parent


def _win_get() -> str | None:
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_KEY) as k:
            v, _ = winreg.QueryValueEx(k, WIN_VALUE)
            return str(v)
    except OSError:
        return None


def _win_set(enabled: bool):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, WIN_KEY, 0,
                        winreg.KEY_SET_VALUE) as k:
        if enabled:
            winreg.SetValueEx(k, WIN_VALUE, 0, winreg.REG_SZ, _launch_command())
        else:
            try:
                winreg.DeleteValue(k, WIN_VALUE)
            except FileNotFoundError:
                pass


def _mac_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / (MAC_LABEL + ".plist")


def _mac_set(enabled: bool):
    path = _mac_plist_path()
    if not enabled:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return
    app = _mac_app_bundle()
    if "AppTranslocation" in app.as_posix():
        raise OSError("请先将 JDrop 拖入“应用程序”后再开启开机自启动")
    contents = plistlib.dumps({
        "Label": MAC_LABEL, "RunAtLoad": True,
        "ProgramArguments": ["/usr/bin/open", "-g", str(app), "--args", "--autostart"],
    })
    if path.exists() and path.read_bytes() == contents:
        return
    d = path.parent
    d.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(d))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(contents)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _linux_desktop() -> Path:
    d = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "autostart"
    return d / (APP_NAME + ".desktop")


def _linux_set(enabled: bool):
    path = _linux_desktop()
    if not enabled:
        try:
            path.unlink()
        except FileNotFoundError:
            pass
        return
    content = ("[Desktop Entry]\nType=Application\nName=JDrop\n"
               f"Exec={_launch_command()}\nX-GNOME-Autostart-enabled=true\n")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def is_enabled() -> bool:
    try:
        if sys.platform == "win32":
            return _win_get() is not None
        if sys.platform == "darwin":
            return _mac_plist_path().exists()
        return _linux_desktop().exists()
    except OSError:
        return False


def set_enabled(enabled: bool):
    """幂等设置开机自启动。"""
    if sys.platform == "win32":
        cur = _win_get()
        want = _launch_command() if enabled else None
        if enabled and cur == want:
            return
        if (not enabled) and cur is None:
            return
        _win_set(enabled)
    elif sys.platform == "darwin":
        _mac_set(enabled)
    else:
        _linux_set(enabled)
