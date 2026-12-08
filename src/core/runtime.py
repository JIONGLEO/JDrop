# -*- coding: utf-8 -*-
"""运行时：资源路径、AUMID、安装清单、IPC。"""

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

from core.base import *  # noqa: F401,F403  基础层全量再导出

def resource_path(name: str) -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / name
    src = app_dir()
    for cand in (src / name, src.parent / "resources" / name):
        if cand.exists():
            return cand
    return src.parent / "resources" / name


_APP_ICON_PIL_CACHE: dict = {}



def _set_aumid() -> None:
    """创建窗口前设置稳定、跨版本一致的 AppUserModelID（规范第 15 节）。"""
    if sys.platform == "win32" and single_instance is not None:
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                single_instance.AUMID)
        except Exception:
            pass


def _startup_blocked(message: str):
    """V4.8.0：无 GUI 依赖，改为抛出 StartupBlocked 由 UI 层弹窗后退出。"""
    raise StartupBlocked(message)


class StartupBlocked(RuntimeError):
    """启动被阻断（单实例冲突 / 数据目录异常等），message 供 UI 层展示。"""


def migrate_legacy_if_needed(legacy_dirs, pick_dir=None):
    """旧版数据迁移。多个候选目录且未指定 --migrate-from 时，调用 pick_dir(candidates)
    让 UI 层弹目录选择；pick_dir 为 None 则抛 LegacyAmbiguous。"""
    destination = user_data.data_dir()
    if user_data.has_data(destination):
        return
    source = None
    if "--migrate-from" in sys.argv:
        index = sys.argv.index("--migrate-from") + 1
        if index >= len(sys.argv):
            raise ValueError("--migrate-from 缺少目录")
        source = Path(sys.argv[index])
        if not user_data.has_data(source):
            raise ValueError("指定旧目录没有可导入的数据")
    else:
        candidates = [path for path in dict.fromkeys([app_dir(), *legacy_dirs])
                      if path.resolve() != destination.resolve() and user_data.has_data(path)]
        if len(candidates) == 1:
            source = candidates[0]
        elif len(candidates) > 1:
            if pick_dir is None:
                raise LegacyAmbiguous(candidates)
            chosen = pick_dir(candidates)
            if not chosen:
                raise ValueError("已取消数据迁移")
            source = Path(chosen)
            if not user_data.has_data(source):
                raise ValueError("所选目录没有旧版数据")
    if source is not None:
        count = user_data.import_legacy(source, destination)
        _trace(f"legacy migration copied {count} files")


class LegacyAmbiguous(RuntimeError):
    def __init__(self, candidates):
        super().__init__("存在多个旧版数据目录，需要用户选择")
        self.candidates = list(candidates)


def _write_install_manifest():
    """V4.6.10（项 1）：在数据目录写 install.json，记录版本/可执行路径/渠道。"""
    try:
        import json
        exe = sys.executable if getattr(sys, "frozen", False) else str(Path(__file__).resolve())
        manifest = {
            "product": APP_SHORT,
            "product_name": APP_NAME,
            "version": APP_VERSION,
            "exe_path": exe,
            "channel": "portable",
            "data_dir": str(user_data.data_dir()),
            "aumid": single_instance.AUMID if single_instance else "XiaoJiong.LANDrop",
            "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        (user_data.data_dir() / "install.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass



# ---------------------------------------------------------------------------
# V4.6.11（项 1）：本地 IPC + 通知点击直达会话
# ---------------------------------------------------------------------------
_IPC_PORT = 39877


def _parse_launch_conv():
    """解析 jdrop://show?conv=<id> 或 --ipc-open <id> 启动参数。"""
    for i, a in enumerate(sys.argv):
        if a.startswith("jdrop://"):
            q = urllib.parse.urlparse(a).query
            return urllib.parse.parse_qs(q).get("conv", [None])[0]
        if a == "--ipc-open" and i + 1 < len(sys.argv):
            return sys.argv[i + 1]
    return None


def _ipc_send(payload: dict) -> bool:
    """V4.9.5：读取并校验应答——端口被陌生进程占用时不再"连上即算唤起成功"。"""
    try:
        with socket.create_connection(("127.0.0.1", _IPC_PORT), timeout=1.5) as sock:
            sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            sock.settimeout(1.5)
            raw = sock.recv(4096).decode("utf-8", "ignore")
        res = json.loads(raw)
        return bool(res.get("ok")) and str(res.get("version", "")) == APP_VERSION
    except Exception:
        return False

__all__ = [k for k in list(globals()) if not k.startswith('__')]
