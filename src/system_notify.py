# -*- coding: utf-8 -*-
"""V4.6.11（第 1 项）：系统级通知 + 点击直达会话。

Windows：注册 HKCU AppUserModelId + jdrop:// 协议，经 WinRT ToastNotification 发送。
  - duration="long" 保证停留；同 Group+Tag 连续通知由系统原地更新（平滑过渡）；
  - 点击通知经 jdrop://show?conv=<id> 唤醒已运行实例并打开对应会话（IPC 转发）。
macOS：原生 NSUserNotification（Foundation，随 Cocoa 运行时内置），userInfo 携带会话 id；
  点击由 delegate 回调直接打开对应会话；需主循环定期 pump() 派发 Cocoa 事件。
  原生通道不可用时返回 False，调用方回退应用内浮窗（浮窗自带「查看消息」按钮）。
署名：小囧同学
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import urllib.parse
from pathlib import Path

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"

_AUMID = "XiaoJiong.LANDrop"
_DISPLAY = "JDrop"
_GROUP = "jdrop"
_ready = False
_lock = threading.Lock()
_ps1_path: Path | None = None

# Mac 原生通知状态
_mac_ready = False
_mac_center = None
_mac_delegate = None
_activation_handler = None  # fn(conv_id_or_None)
_main_dispatch = None  # fn(callable) 把调用切回主线程（Mac Cocoa 需主线程）


def set_activation_handler(fn):
    """注册点击通知后的回调（由 App 提供，内部自行切回主线程）。"""
    global _activation_handler
    _activation_handler = fn


def set_main_dispatch(fn):
    """注册主线程派发器（App 提供 root.after 包装）。"""
    global _main_dispatch
    _main_dispatch = fn


def _exe_path() -> str:
    if getattr(sys, "frozen", False):
        return sys.executable
    return str(Path(sys.executable).resolve())


def _hidden_run(args, timeout=8):
    si = None
    if IS_WIN:
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = 0
    return subprocess.run(args, capture_output=True, timeout=timeout,
                          startupinfo=si, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0) if IS_WIN else 0)


def _ensure_registered() -> bool:
    """注册 AUMID（显示名/图标）与 jdrop:// 协议（HKCU，无需管理员）。幂等。"""
    global _ready, _ps1_path
    if _ready:
        return True
    with _lock:
        if _ready:
            return True
        try:
            exe = _exe_path()
            base = rf"HKCU\Software\Classes\AppUserModelId\{_AUMID}"
            _hidden_run(["reg", "add", base, "/v", "DisplayName", "/t", "REG_SZ", "/d", _DISPLAY, "/f"])
            _hidden_run(["reg", "add", base, "/v", "IconUri", "/t", "REG_SZ", "/d", exe, "/f"])
            proto = r"HKCU\Software\Classes\jdrop"
            _hidden_run(["reg", "add", proto, "/ve", "/t", "REG_SZ", "/d", "URL:JDrop", "/f"])
            _hidden_run(["reg", "add", proto, "/v", "URL Protocol", "/t", "REG_SZ", "/d", "", "/f"])
            _hidden_run(["reg", "add", proto + r"\shell\open\command", "/ve", "/t", "REG_SZ",
                         "/d", f'"{exe}" "%1"', "/f"])
            data = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "XiaoJiong" / "LANDrop"
            data.mkdir(parents=True, exist_ok=True)
            _ps1_path = data / "toast.ps1"
            _ps1_path.write_text(_PS1, encoding="utf-8-sig")
            _ready = True
            return True
        except Exception:
            return False


_PS1 = r'''param([string]$Title, [string]$Body, [string]$Tag, [string]$Launch)
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime] | Out-Null
[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType=WindowsRuntime] | Out-Null
$t = [System.Security.SecurityElement]::Escape($Title)
$b = [System.Security.SecurityElement]::Escape($Body)
$xmlStr = @"
<toast activationType="protocol" launch="$Launch" duration="long">
  <visual><binding template="ToastGeneric"><text>$t</text><text>$b</text></binding></visual>
  <audio silent="true"/>
</toast>
"@
$xml = New-Object Windows.Data.Xml.Dom.XmlDocument
$xml.LoadXml($xmlStr)
$toast = New-Object Windows.UI.Notifications.ToastNotification $xml
$toast.Group = "jdrop"
$toast.Tag = $Tag
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier("XiaoJiong.LANDrop").Show($toast)
'''


def _win_notify(title, body, tag, conv=None) -> bool:
    if not _ensure_registered() or _ps1_path is None:
        return False
    launch = "jdrop://show"
    if conv:
        launch += "?conv=" + urllib.parse.quote(str(conv), safe="")
    try:
        r = _hidden_run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                         "-WindowStyle", "Hidden", "-File", str(_ps1_path),
                         "-Title", title, "-Body", body, "-Tag", tag, "-Launch", launch], timeout=10)
        return r.returncode == 0
    except Exception:
        return False


def _ensure_mac() -> bool:
    """初始化 NSUserNotificationCenter + delegate（幂等）。失败返回 False。"""
    global _mac_ready, _mac_center, _mac_delegate
    if _mac_ready:
        return True
    with _lock:
        if _mac_ready:
            return True
        try:
            import objc
            from Foundation import NSObject, NSUserNotification, NSUserNotificationCenter

            class _Delegate(NSObject):
                def userNotificationCenter_didActivateNotification_(self, center, note):
                    try:
                        info = note.userInfo() or {}
                        conv = info.get("conv")
                        if _activation_handler is not None:
                            _activation_handler(str(conv) if conv else None)
                    except Exception:
                        pass

                def userNotificationCenter_shouldPresentNotification_(self, center, note):
                    return True

            _mac_delegate = _Delegate.alloc().init()
            _mac_center = NSUserNotificationCenter.defaultUserNotificationCenter()
            _mac_center.setDelegate_(_mac_delegate)
            _mac_ready = True
            return True
        except Exception:
            return False


def pump():
    """Mac 主循环定期调用，派发 Cocoa 事件（含通知点击回调）。"""
    if not IS_MAC or not _mac_ready:
        return
    try:
        from Foundation import NSRunLoop, NSDate, NSDefaultRunLoopMode
        NSRunLoop.currentRunLoop().runMode_beforeDate_(
            NSDefaultRunLoopMode, NSDate.dateWithTimeIntervalSinceNow_(0.001))
    except Exception:
        pass


def _mac_notify(title, body, tag, conv=None) -> bool:
    if not _ensure_mac():
        return False
    try:
        from Foundation import NSUserNotification, NSDate
        note = NSUserNotification.alloc().init()
        note.setTitle_(title)
        note.setInformativeText_(body)
        note.setIdentifier_(f"{_GROUP}-{tag}")
        if conv:
            note.setUserInfo_({"conv": str(conv)})
        # 同 identifier 连续通知由系统合并更新；交付时间设为现在以触发横幅
        note.setDeliveryDate_(NSDate.date())
        _mac_center.deliverNotification_(note)
        return True
    except Exception:
        return False


def notify(title: str, body: str, tag: str = "info", conv=None) -> bool:
    """尝试系统通知；成功返回 True。在后台线程调用以免阻塞 UI。"""
    tag = (tag or "info")[:16]
    if IS_WIN:
        return _win_notify(title, body, tag, conv)
    if IS_MAC:
        return _mac_notify(title, body, tag, conv)
    return False


def notify_async(title: str, body: str, tag: str = "info", on_fail=None, conv=None):
    """发送通知；失败时回调 on_fail()（通常回退应用内浮窗）。
    Mac Cocoa 需主线程，经主线程派发器执行；其余平台后台线程。"""
    def run():
        ok = False
        try:
            ok = notify(title, body, tag, conv)
        except Exception:
            ok = False
        if not ok and on_fail is not None:
            try:
                on_fail()
            except Exception:
                pass
    if IS_MAC and _main_dispatch is not None:
        try:
            _main_dispatch(run)
            return
        except Exception:
            pass
    threading.Thread(target=run, daemon=True).start()