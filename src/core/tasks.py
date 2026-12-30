# -*- coding: utf-8 -*-
"""任务表：状态机、进度、节流持久化。"""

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
from .grants import *  # noqa: F401,F403

STATUS_CHAIN = ["待发送", "等待接收", "排队", "传输中", "校验中", "已完成"]
STATUS_PAUSED = "已暂停"
STATUS_RECONNECT = "等待重连"
ACTIVE_STATES = ("待发送", "等待同意", "等待接收", "排队", "发送中", "传输中",
                 "校验中", STATUS_PAUSED, STATUS_RECONNECT)
STATUS_CANCELLED = "已取消"
STATUS_REFUSED = "已拒绝"
STATUS_FAILED = "失败"
STATUS_RECALLED = "已撤回"

REQUEST_STATES = ["null", "等待确认", "已允许", "已拒绝", "已过期", "已撤销"]


class TaskManager:
    def __init__(self, event_queue: queue.Queue):
        self.event_queue = event_queue
        self.tasks = {}
        self.lock = threading.Lock()
        self._request_events = {}
        self._sem = threading.Semaphore(MAX_CONCURRENT_TARGETS)
        self._last_persist = 0.0   # V4.9.5：纯进度落盘节流
        self.engine = None         # V4.9.5：retry 统一负责重新拉起 worker
        self._load_restored()

    def _load_restored(self):
        data = load_json(TASKS_PATH, {})
        if isinstance(data, dict):
            self.tasks = data
        # 重启恢复：未完成任务置失败，标注“程序重启，未完成”，可重试
        with self.lock:
            changed = False
            for t in self.tasks.values():
                if t.get("status") not in ("已完成", STATUS_CANCELLED,
                                           STATUS_REFUSED, STATUS_RECALLED,
                                           ST_STOPPED_RECV, ST_FAILED):
                    t["status"] = STATUS_FAILED
                    t["message"] = "程序重启，未完成"
                    for f in t.get("files", []):
                        if f.get("status") not in ("已完成",):
                            f["status"] = STATUS_FAILED
                    changed = True
            if changed:
                self._persist()

    def _persist(self):
        # V4.9.6：序列化前深拷贝快照——worker 线程对 done_bytes/speed/eta 为无锁直写，
        # 直接 dump 可能撞上 dict 尺寸变化抛 RuntimeError 被 save 吞掉（持久化静默丢失）
        # V4.13.2：任务表是纯机器读的大文件，改紧凑序列化（缩进会多出 30%+ 字节）
        save_json_atomic(TASKS_PATH, copy.deepcopy(self.tasks), compact=True)

    def get(self, task_id: str):
        with self.lock:
            return self.tasks.get(task_id)

    def all_tasks(self) -> list:
        with self.lock:
            return list(self.tasks.values())

    def remove_task(self, task_id: str) -> bool:
        """V4.9.3：删除单条任务记录（仅终态；进行中不允许）。"""
        with self.lock:
            t = self.tasks.get(task_id)
            if not t or t.get("status") in ACTIVE_STATES:
                return False
            del self.tasks[task_id]
            self._persist()
            return True

    def remove_tasks(self, ids) -> int:
        """V4.9.3：批量删除终态任务，返回删除条数。"""
        ids = set(ids)
        n = 0
        with self.lock:
            for tid in list(self.tasks):
                if tid in ids and self.tasks[tid].get("status") not in ACTIVE_STATES:
                    del self.tasks[tid]
                    n += 1
            if n:
                self._persist()
        return n

    def clear_terminal(self) -> int:
        """V4.9.3：清空全部终态任务（进行中保留）。"""
        n = 0
        with self.lock:
            for tid in list(self.tasks):
                if self.tasks[tid].get("status") not in ACTIVE_STATES:
                    del self.tasks[tid]
                    n += 1
            if n:
                self._persist()
        return n

    def create_task(self, direction: str, target_id: str, target_name: str,
                     target_ip: str, target_port: int, files: list,
                     message: str = "") -> dict:
        task_id = str(uuid.uuid4())
        now = now_str()
        task = {
            "task_id": task_id,
            "direction": direction,
            "target_id": target_id,
            "target_name": target_name,
            "target_ip": target_ip,
            "target_port": target_port,
            "message": message,
            "note": str(message or "")[:200],   # V4.9.6：随文件的文字备注（失败原因改写 message 后仍在）
            "grant_id": "",
            "request_state": "null",
            "status": "待发送",
            "created": now,
            "updated": now,
            "files": files,
        }
        with self.lock:
            self.tasks[task_id] = task
            self._persist()
        return task

    def update(self, task_id: str, **kw):
        with self.lock:
            t = self.tasks.get(task_id)
            if not t:
                return
            # V4.9.8：request_state 终态闸门收口——update 不得把终态覆写为
            # 其他状态（合法变更必须经 mark_request_state）
            if "request_state" in kw:
                cur = t.get("request_state")
                if cur in ("已允许", "已拒绝", "已取消") and \
                        kw["request_state"] != cur:
                    kw.pop("request_state")
            # V5.3 / T-01：status 终态闸门——迟到的 task_update 不得把
            # 「已取消/已停止接收/失败/已完成」回写成「传输中」等活跃态
            if "status" in kw:
                cur_status = str(t.get("status") or "")
                if is_terminal(cur_status) and not is_terminal(str(kw["status"])):
                    kw.pop("status")
                elif "status" in kw and not is_terminal(cur_status) and \
                        not can_transition(cur_status, str(kw["status"])):
                    # 非法迁移一律拒绝（终态仍允许强制落定）
                    kw.pop("status")
            t.update(kw)
            t["updated"] = now_str()
            self._persist()
        seq = EVENTS.next(task_id, REGISTRY.epoch(task_id)) if "EVENTS" in globals() else 0
        self.event_queue.put({"type": "task_update", "task_id": task_id,
                              "seq": seq, "epoch": REGISTRY.epoch(task_id)
                              if "REGISTRY" in globals() else 0})

    def set_file(self, task_id: str, file_id: str, **kw):
        with self.lock:
            t = self.tasks.get(task_id)
            if not t:
                return
            for f in t.get("files", []):
                if f.get("file_id") == file_id:
                    f.update(kw)
            t["updated"] = now_str()
            # V4.9.5：纯进度字段（done_bytes/speed/eta）落盘节流 1s，
            # 状态变化立即持久化；崩溃最多丢 1s 进度，续传偏移以接收端 .part 为准
            # V4.13.2：进度干脆不落盘。这段调用发生在发送线程的 conn.send 循环里，
            # 每秒「深拷贝整张任务表 + 序列化 + fsync」会周期性卡住发送；
            # 而进度本身重启后必然由接收端 .part 重新校准，落盘收益为零。
            progress_only = set(kw) <= {"done_bytes", "speed", "eta"}
            if not progress_only:
                self._persist()
        self.event_queue.put({"type": "task_update", "task_id": task_id})

    def wait_request(self, task_id: str, timeout: float):
        # V4.9.5：回调可能先于事件注册到达（自动批准/极快点击），
        # 注册前后都检查终态，避免"已允许"仍空等 300 秒判过期
        # V4.9.6：已取消也是终态——request_cancel 会置状态并唤醒事件
        terminal = ("已允许", "已拒绝", "已取消")
        with self.lock:
            t = self.tasks.get(task_id)
            if t and t.get("request_state") in terminal:
                return True
            ev = self._request_events.get(task_id)
            if ev is None:
                ev = threading.Event()
                self._request_events[task_id] = ev
        ok = ev.wait(timeout=timeout)
        with self.lock:
            self._request_events.pop(task_id, None)
            t = self.tasks.get(task_id)
            if t and t.get("request_state") in terminal:
                return True
        return ok

    def wake_request(self, task_id: str):
        with self.lock:
            ev = self._request_events.get(task_id)
        if ev:
            ev.set()

    def mark_request_state(self, task_id: str, state: str, grant_id: str = ""):
        with self.lock:
            t = self.tasks.get(task_id)
            if t:
                # V4.9.7：终态闸门——已允许/已拒绝/已取消不可被改写成其他状态
                # （回调与取消竞态：用户取消后回调迟到不得覆写回"已允许"照发）
                terminal = ("已允许", "已拒绝", "已取消")
                if t.get("request_state") in terminal and \
                        t.get("request_state") != state:
                    self.wake_request(task_id)
                    return
                t["request_state"] = state
                if grant_id:
                    t["grant_id"] = grant_id
                t["updated"] = now_str()
                self._persist()
        self.wake_request(task_id)
        self.event_queue.put({"type": "task_update", "task_id": task_id})

    def retry_task(self, task_id: str):
        """V4.9.5 重写：
        - 只重置未完成文件（旧实现把"已完成"也清零，导致重复接收 name(1)）；
        - 清除取消/暂停残留标志；
        - 真正重新拉起发送 worker（旧实现只改状态，任务永远停在"排队"）。"""
        with self.lock:
            t = self.tasks.get(task_id)
            if not t or t.get("status") in ACTIVE_STATES:
                return
            t["status"] = "排队"
            t["grant_id"] = ""
            t["request_state"] = "null"
            t["message"] = ""
            for f in t.get("files", []):
                if f.get("status") != "已完成":
                    f["done_bytes"] = 0
                    f["status"] = "排队"
            t["updated"] = now_str()
            self._persist()
        engine = getattr(self, "engine", None)
        if engine is not None:
            engine.clear_flags(task_id)
            engine.start_task(t)
        self.event_queue.put({"type": "task_update", "task_id": task_id})

__all__ = [k for k in list(globals()) if not k.startswith('__')]
