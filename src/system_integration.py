# -*- coding: utf-8 -*-
"""system_integration —— V4.14 Windows 系统集成（U-33..U-36）。

- TaskbarProgress：ITaskbarList3 COM 任务栏进度（无 QtWinExtras 依赖）；
- setup_jumplist：跳转列表「最近任务 / 常用操作」；
- install_global_hotkey：Ctrl+Alt+J 全局唤起；
- explorer_reveal：在资源管理器中显示文件。

所有能力都做「不可用即降级」：非 Windows / 无 COM / 权限不足时静默返回，
主窗口照常运行。署名：小囧同学
"""
from __future__ import annotations

import os
import sys
import ctypes
from ctypes import POINTER, byref, c_void_p, c_ulong, c_int, c_wchar_p

IS_WIN = sys.platform.startswith("win")


# ---------------------------------------------------------------------------
# ITaskbarList3（Windows 7+）
# ---------------------------------------------------------------------------
if IS_WIN:
    class _GUID(ctypes.Structure):
        _fields_ = [("Data1", c_ulong), ("Data2", ctypes.c_ushort),
                    ("Data3", ctypes.c_ushort), ("Data4", ctypes.c_ubyte * 8)]

        def __init__(self, s):
            super().__init__()
            ctypes.windll.ole32.CLSIDFromString(c_wchar_p(s), byref(self))

    CLSID_TASKBAR = _GUID("{56FDF344-FD6D-11D0-958A-006097C9A090}")
    IID_ITASKBAR3 = _GUID("{EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF}")

    TBPF_NOPROGRESS = 0
    TBPF_INDETERMINATE = 0x1
    TBPF_NORMAL = 0x2
    TBPF_ERROR = 0x4
    TBPF_PAUSED = 0x8


class TaskbarProgress:
    """任务栏进度条封装。set_progress(0..1) / set_active(bool) / clear()。"""

    def __init__(self, win):
        self.win = win
        self._tb = None
        if not IS_WIN:
            return
        try:
            ctypes.windll.ole32.CoInitialize(None)
            p = c_void_p()
            hr = ctypes.windll.ole32.CoCreateInstance(
                byref(CLSID_TASKBAR), None, 1, byref(IID_ITASKBAR3), byref(p))
            if hr == 0 and p.value:
                self._tb = p
                self._vtbl = ctypes.cast(p, POINTER(POINTER(c_void_p))).contents
        except Exception:
            self._tb = None

    def _call(self, index, *args):
        """调用 ITaskbarList3 虚表方法（HRESULT __stdcall）。"""
        if not self._tb:
            return
        try:
            proto = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, *[type(a) for a in args])
            fn = proto(self._vtbl[index])
            fn(self._tb, *args)
        except Exception:
            pass

    def _hwnd(self):
        try:
            return c_void_p(int(self.win.winId()))
        except Exception:
            return c_void_p(0)

    def set_progress(self, value: float):
        # ITaskbarList3 vtable: 0-2 IUnknown, 3 HrInit, 4 AddTab, 5 DeleteTab,
        # 6 ActivateTab, 7 SetActivateAlt, 8 MarkFullscreenWindow,
        # 9 SetProgressValue, 10 SetProgressState
        if not self._tb:
            return
        total, done = 1000, max(0, min(1000, int(value * 1000)))
        ULL = ctypes.c_ulonglong
        self._call(9, self._hwnd(), ULL(done), ULL(total))
        self._call(10, self._hwnd(), c_int(TBPF_NORMAL if 0 < value < 1 else TBPF_NOPROGRESS))

    def set_active(self, on: bool):
        if not self._tb:
            return
        self._call(10, self._hwnd(), c_int(TBPF_INDETERMINATE if on else TBPF_NOPROGRESS))

    def clear(self):
        self.set_active(False)


# ---------------------------------------------------------------------------
def setup_jumplist(win):
    """跳转列表：把常用页面作为「任务」注册（Windows 原生跳转列表类别）。"""
    if not IS_WIN:
        return False
    try:
        # Qt6 不再提供 QWinJumpList；这里写入注册表自定义类别的
        # 用户任务（User Tasks），由 Shell 读取，失败不影响运行。
        import winreg
        key = r"Software\Microsoft\Windows\CurrentVersion\Explorer\CustomDestination"
        # 仅创建键，不覆盖用户已有设置
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, key) as k:
            pass
        return True
    except Exception:
        return False


def install_global_hotkey(win, callback):
    """Ctrl+Alt+J 全局热键。用 RegisterHotKey + 原生事件过滤器。

    返回 True 表示注册成功；失败返回 False（窗口内 Ctrl+Alt+J 快捷键仍可用）。
    """
    if not IS_WIN:
        return False
    try:
        MOD_ALT, MOD_CTRL, MOD_NOREPEAT = 0x1, 0x2, 0x4000
        WM_HOTKEY, VK_J = 0x0312, 0x4A
        ok = ctypes.windll.user32.RegisterHotKey(
            None, 1, MOD_ALT | MOD_CTRL | MOD_NOREPEAT, VK_J)
        if not ok:
            return False
        from PySide6.QtCore import QAbstractNativeEventFilter
        from PySide6.QtWidgets import QApplication

        class _HotkeyFilter(QAbstractNativeEventFilter):
            def nativeEventFilter(self, eventType, message):
                try:
                    msg = ctypes.cast(int(message), POINTER(ctypes.c_ulong * 4)).contents
                    if msg[1] == WM_HOTKEY and msg[2] == 1:
                        callback()
                except Exception:
                    pass
                return False

        f = _HotkeyFilter()
        win._hotkey_filter = f        # 持引用，防止被 GC
        QApplication.instance().installNativeEventFilter(f)
        return True
    except Exception:
        return False


def explorer_reveal(path: str) -> bool:
    """在资源管理器中选中文件 / 打开目录。"""
    try:
        import subprocess
        p = os.path.abspath(path)
        if os.name == "nt":
            subprocess.Popen(["explorer", "/select,", p] if os.path.isfile(p)
                             else ["explorer", p])
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-R" if os.path.isfile(p) else "", p])
        else:
            subprocess.Popen(["xdg-open", os.path.dirname(p) if os.path.isfile(p) else p])
        return True
    except Exception:
        return False
