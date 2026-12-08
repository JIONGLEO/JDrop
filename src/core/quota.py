# -*- coding: utf-8 -*-
"""配额与在途预留。"""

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
from core.fs import *  # noqa: F401,F403

class QuotaManager:
    """当日已完成累计 + 在途预留；线程安全；持久化，重启不重复清零。

    state: {"day": "YYYY-MM-DD", "completed": int, "reserved": {rid: bytes}}
    - 跨日：完成数自动重置，在途预留保留，按实际完成日计入。
    - 手动重置：完成数清零，不清在途预留。
    """

    def __init__(self, cfg: dict, path=None):
        self.cfg = cfg
        self.path = Path(path) if path else QUOTA_PATH
        self._lock = threading.RLock()
        data = load_json(self.path, {})
        if not isinstance(data, dict):
            data = {}
        self.day = str(data.get("day") or local_day_str())
        self.completed = max(0, int(data.get("completed") or 0))
        self.reserved = {str(k): max(0, int(v))
                         for k, v in (data.get("reserved") or {}).items()}
        self._rollover()

    def _rollover(self):
        today = local_day_str()
        if self.day != today:
            self.day = today
            self.completed = 0

    def _persist(self):
        save_json_atomic(self.path, {"day": self.day,
                                     "completed": self.completed,
                                     "reserved": self.reserved})

    def threshold_bytes(self) -> int:
        try:
            mb = int(self.cfg.get("quota_threshold_mb", DEFAULT_QUOTA_MB))
        except Exception:
            mb = DEFAULT_QUOTA_MB
        return max(1, mb) * MB

    def used_bytes(self) -> int:
        with self._lock:
            self._rollover()
            return self.completed + sum(self.reserved.values())

    def snapshot(self) -> dict:
        with self._lock:
            self._rollover()
            reserved = sum(self.reserved.values())
            threshold = self.threshold_bytes()
            return {"day": self.day, "completed": self.completed,
                    "reserved": reserved, "threshold": threshold,
                    "remaining": max(0, threshold - self.completed - reserved)}

    def reserve(self, rid: str, nbytes: int, grant_ok: bool = False) -> tuple:
        """原子检查 + 预留。返回 (ok, code, msg, used_bytes)。
        仅条件模式按阈值拦截；开放/询问模式登记预留但不限当日容量。

        V4.7.1（V47-06）：所有模式统一加单文件绝对上限护栏，避免开放模式下
        局域网设备把接收方磁盘写满（此前只有满盘前一刻的磁盘剩余检查）。

        V4.9.5：grant_ok=True（已获接收方授权）时豁免条件阈值——
        旧实现审批通过后预留仍被拦截，手机上传陷入死循环。"""
        nbytes = max(0, int(nbytes))
        limit = single_file_limit(self.cfg)
        if limit > 0 and nbytes > limit:
            return (False, "BAD_REQUEST",
                    f"单个文件超过接收上限（{limit / 1024 ** 3:.0f} GB）", 0)
        with self._lock:
            self._rollover()
            threshold = self.threshold_bytes()
            used = self.completed + sum(self.reserved.values())
            if self.cfg.get("receive_mode") == POLICY_CONDITIONAL and not grant_ok:
                if used + nbytes > threshold:
                    return False, "NEED_CONFIRM", "当日累计容量已达阈值，需申请授权", used
            self.reserved[str(rid)] = self.reserved.get(str(rid), 0) + nbytes
            self._persist()
            return True, "OK", "已预留", used

    def commit(self, rid: str, nbytes: int):
        """任务完成：预留转当日累计（授权超限任务同样计入）。"""
        with self._lock:
            self._rollover()
            self.reserved.pop(str(rid), None)
            self.completed += max(0, int(nbytes))
            self._persist()

    def release(self, rid: str):
        """失败/取消：释放未完成预留；可续传任务不应调用本方法（保留预留）。"""
        with self._lock:
            self.reserved.pop(str(rid), None)
            self._persist()

    def reserved_total(self) -> int:
        """V4.9.7：在途预留总字节（磁盘空间预扣用，防并发超卖）。"""
        with self._lock:
            return sum(self.reserved.values())

    def settle(self, rid: str, commit_bytes: int) -> bool:
        """V4.9.7：原子结算——预留存在才结算（存在即 pop + 计入），
        天然幂等：崩溃重启后预留已不在，不会重复计入当日累计。"""
        with self._lock:
            self._rollover()
            if str(rid) not in self.reserved:
                return False
            self.reserved.pop(str(rid), None)
            self.completed += max(0, int(commit_bytes))
            self._persist()
            return True

    def reset_today(self):
        """V4.9.5：手动重置当日累计，同时清在途预留。

        旧实现不清预留：崩溃/重启泄漏的死预留会永久占满阈值，
        用户唯一的重置按钮也清不掉，只能删配额文件。
        进行中任务的预留在 commit 时 pop 为空操作，不会重复计数。"""
        with self._lock:
            self._rollover()
            self.completed = 0
            self.reserved.clear()
            self._persist()

    def prune_stale(self, keep_rids):
        """V4.9.5：启动对账——只保留仍在途任务的预留，清除崩溃/重启泄漏。"""
        keep = {str(r) for r in keep_rids}
        with self._lock:
            stale = [k for k in self.reserved if k not in keep]
            if stale:
                for k in stale:
                    self.reserved.pop(k, None)
                self._persist()
            return len(stale)

__all__ = [k for k in list(globals()) if not k.startswith('__')]
