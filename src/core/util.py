# -*- coding: utf-8 -*-
"""通用工具：网卡探测、大小格式化、摘要、时间、崩溃日志、DPI、HTTP POST、字形切分。"""

import copy
import ctypes
import hashlib
import html
import http.client
import ipaddress
import json
import os
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
from collections import deque
from ctypes import wintypes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


try:
    import winsound
except Exception:
    winsound = None

# ---- V4.6.7 已交付逻辑 / 资源模块（同目录，打包后位于 _MEIPASS 根） ----
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
try:
    import file_categories
    import time_service
    import single_instance
    import system_info
    import avatar_library
    import app_icon
    import system_notify
except Exception:  # pragma: no cover - 模块缺失时退化为内置最小桩，避免 import 崩溃
    file_categories = None
    time_service = None
    single_instance = None
    system_info = None
    avatar_library = None
    app_icon = None
    system_notify = None

from .constants import *  # noqa: F401,F403

def get_local_ips() -> list:
    ips = set()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
    except Exception:
        pass
    finally:
        s.close()
    try:
        for info in socket.gethostbyname_ex(socket.gethostname())[2]:
            if info and not info.startswith("127."):
                ips.add(info)
    except Exception:
        pass
    return sorted(ips)


def get_default_ip() -> str:
    ips = get_local_ips()
    return ips[0] if ips else "127.0.0.1"


def human_size(n) -> str:
    try:
        n = float(n)
    except Exception:
        return "-"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())


def _trace(msg: str):
    """打包启动诊断：分阶段写启动日志（不阻塞主线程，失败静默）。"""
    try:
        with open(user_data.data_dir() / "startup_trace.log", "a", encoding="utf-8") as f:
            f.write(f"{now_str()} {msg}\n")
    except Exception:
        pass


# ----------------------------- V4.6.7 全局异常兜底 -----------------------------

_crash_log_lock = threading.Lock()
_crash_log_count = 0


def log_crash(kind: str, exc: BaseException, where: str = "") -> None:
    """把未捕获异常完整写入 crash.log（带节流与轮转，纯本地，不上传）。

    kind: main / thread / tk ；where: 线程名或回调描述。
    """
    global _crash_log_count
    try:
        import traceback
        path = user_data.data_dir() / "crash.log"
        # 单文件超 1 MB 时轮转为 crash.old.log，只保留一份，避免长期运行占满磁盘
        try:
            if path.exists() and path.stat().st_size > 1_000_000:
                old = path.with_name("crash.old.log")
                old.unlink(missing_ok=True)
                path.rename(old)
        except OSError:
            pass
        with _crash_log_lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"\n===== {now_str()} [{kind}] {where} =====\n")
                f.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
                _crash_log_count += 1
        try:
            network_tools.log.error("uncaught %s in %s: %s: %s",
                                    kind, where, type(exc).__name__, exc, exc_info=exc)
        except Exception:
            pass
    except Exception:
        # 兜底函数自身绝不抛出，避免递归崩溃
        pass


def install_exception_hooks(root=None) -> None:
    """安装全局异常钩子（V4.6.7）：

    - sys.excepthook：主线程未捕获异常
    - threading.excepthook：任何后台线程未捕获异常（此前后台线程会静默死亡且无记录）
    - Tk report_callback_exception：回调内异常只记录，不弹原生错误框、不杀界面
    """
    import traceback

    def _thread_hook(args):
        if args.exc_type is SystemExit or args.exc_type is KeyboardInterrupt:
            return
        name = getattr(args.thread, "name", "?") if args.thread else "?"
        log_crash("thread", args.exc_value or args.exc_type(), f"thread={name}")
        if args.exc_type is RuntimeError and "main thread is not in main loop" in str(args.exc_value):
            return

    def _sys_hook(tp, value, tb):
        if tp is SystemExit or tp is KeyboardInterrupt:
            return
        log_crash("main", value, f"thread={threading.current_thread().name}")
        try:
            sys.__excepthook__(tp, value, tb)
        except Exception:
            pass

    try:
        threading.excepthook = _thread_hook
    except Exception:
        pass
    try:
        sys.excepthook = _sys_hook
    except Exception:
        pass
    if root is not None:
        def _tk_hook(exc, val, tbk):
            log_crash("tk", val, "tk-callback")
            try:
                network_tools.log.warning("tk callback error: %s", "".join(
                    traceback.format_exception(exc, val, tbk)[-3:]))
            except Exception:
                pass
        try:
            root.report_callback_exception = _tk_hook
        except Exception:
            pass
    _trace("exception hooks installed")


def enable_dpi_awareness():
    """在创建 Tk 窗口前声明 DPI 感知，避免高缩放下文字模糊。"""
    if sys.platform != "win32":
        return
    try:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

def _safe_int(value, default: int = 0) -> int:
    """UDP 报文字段安全转 int：畸形值（None/"abc"/浮点字符串）回退默认，不抛异常。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default

def http_post_json(ip: str, port: int, path: str, payload: dict, timeout: int = 15):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    conn = http.client.HTTPConnection(ip, port, timeout=timeout)
    conn.putrequest("POST", path)
    conn.putheader("Content-Type", "application/json; charset=utf-8")
    conn.putheader("Content-Length", str(len(body)))
    conn.endheaders()
    conn.send(body)
    resp = conn.getresponse()
    raw = resp.read().decode("utf-8", "ignore")
    conn.close()
    try:
        return resp.status, json.loads(raw)
    except Exception:
        return resp.status, {"ok": False, "msg": raw}

_EMOJI_BASE = (r"[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2190-\u21FF\u00A9\u00AE\u203C\u2049"
               r"\u2122\u2139\u2194-\u21AA\u231A-\u231B\u23E9-\u23EC\u23F0\u23F3\u3030\u303D\u3297\u3299]")
_CLUSTER_RE = re.compile(
    r"(?:[0-9#*\u00A9\u00AE][\uFE0E\uFE0F]?\u20E3"                       # keycap（含 ©️®️ 组合）
    r"|[\U0001F1E6-\U0001F1FF]{2}"                                        # 旗帜
    r"|\u2764\uFE0F"                                                      # ❤️
    r"|" + _EMOJI_BASE + r"(?:[\uFE0E\uFE0F]|[\U0001F3FB-\U0001F3FF])+"    # BMP 符号 + VS/肤色（有后续才算簇）
    r"|" + _EMOJI_BASE + r"(?:[\uFE0E\uFE0F]|[\U0001F3FB-\U0001F3FF])*"    # base+VS/肤色
    r"(?:\u200D" + _EMOJI_BASE + r"(?:[\uFE0E\uFE0F]|[\U0001F3FB-\U0001F3FF])*)*"  # ZWJ 序列
    r"|.)", re.DOTALL)


def split_graphemes(text):
    """按用户感知簇切分：emoji(含 VS16/肤色/ZWJ/旗帜/keycap) 为一个单元。"""
    return _CLUSTER_RE.findall(text)


def utf16_len(text):
    """Tk Text 的 `index ±Nc` 按 UTF-16 码元步进（且会自动跳过完整代理对，不切半）；
    因此簇长度用 UTF-16 码元数，再通过 ±Nc 让 Tk 自己落位。"""
    return len(text.encode("utf-16-le")) // 2

__all__ = [k for k in list(globals()) if not k.startswith('__')]
