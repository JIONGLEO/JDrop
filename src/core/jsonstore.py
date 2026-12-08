# -*- coding: utf-8 -*-
"""JSON 原子读写、路径锁、上传互斥锁。"""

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

_JSON_LOCKS: dict = {}
_JSON_LOCKS_GUARD = threading.Lock()


def _path_lock(path: Path) -> threading.RLock:
    key = str(path)
    with _JSON_LOCKS_GUARD:
        lk = _JSON_LOCKS.get(key)
        if lk is None:
            lk = threading.RLock()
            _JSON_LOCKS[key] = lk
        return lk


def load_json(path: Path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except Exception:
        # V4.9.5：主文件损坏时尝试上一份完好备份，避免历史被静默清零
        try:
            bak = path.with_suffix(path.suffix + ".bak")
            with open(bak, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return default


def save_json_atomic(path: Path, data, compact: bool = False) -> bool:
    """原子写：随机名临时文件 + fsync + os.replace；滚动保留上一份完好副本。

    V4.9.5：固定 .tmp 名在并发写下会互相截断；改为每路径锁 + 唯一临时名。
    V4.13.2：compact=True 写紧凑 JSON（无缩进），任务表/台账这类纯机器读的
    大文件体积与序列化耗时可降三到四成。
    """
    try:
        with _path_lock(path):
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(
                path.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                if compact:
                    json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
                else:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            # 滚动备份（30 秒节流；硬链接优先，失败退化为拷贝）
            try:
                bak = path.with_suffix(path.suffix + ".bak")
                if path.is_file() and (
                        not bak.exists()
                        or time.time() - bak.stat().st_mtime > 30):
                    try:
                        if bak.exists():
                            bak.unlink()
                        os.link(path, bak)
                    except OSError:
                        shutil.copy2(path, bak)
            except Exception:
                pass
            os.replace(tmp, path)
            return True
    except Exception:
        return False


def update_json(path: Path, default, mutator):
    """V4.9.5：在同一把路径锁内完成 读→改→写，返回 mutator 的结果。

    用于台账/授权等并发热点，杜绝"后写覆盖先写"丢记录。
    """
    with _path_lock(path):
        data = load_json(path, default)
        result = mutator(data)
        save_json_atomic(path, data)
        return result


# V4.9.5：同一 file_id 的 /upload 互斥——发送端超时重试与旧 handler 并存时，
# 两个请求同时 append 同一 .part 会交错损坏文件
_UPLOAD_LOCKS: dict = {}
_UPLOAD_LOCKS_GUARD = threading.Lock()


def _upload_lock(file_id: str) -> threading.Lock:
    with _UPLOAD_LOCKS_GUARD:
        lk = _UPLOAD_LOCKS.get(file_id)
        if lk is None:
            if len(_UPLOAD_LOCKS) > 1024:
                for k in [k for k, v in _UPLOAD_LOCKS.items() if not v.locked()]:
                    _UPLOAD_LOCKS.pop(k, None)
            lk = threading.Lock()
            _UPLOAD_LOCKS[file_id] = lk
        return lk

__all__ = [k for k in list(globals()) if not k.startswith('__')]
