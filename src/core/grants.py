# -*- coding: utf-8 -*-
"""授权 / 申请 / 网页分享。"""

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
from .quota import *  # noqa: F401,F403

def load_grants() -> dict:
    data = load_json(GRANTS_PATH, {})
    return data if isinstance(data, dict) else {}


def save_grants(data: dict):
    save_json_atomic(GRANTS_PATH, data)


def load_requests() -> list:
    data = load_json(REQUESTS_PATH, [])
    return data if isinstance(data, list) else []


def save_requests(data: list):
    save_json_atomic(REQUESTS_PATH, data)

def validate_grant(cfg: dict, grant: dict, from_id: str, task_id: str,
                   file_meta: dict):
    """校验单次授权：未过期、身份/任务绑定、文件在清单、大小+摘要一致、未消费、未撤销。"""
    if not grant:
        return False, "授权不存在或已过期"
    now = time.time()
    if grant.get("revoked"):
        return False, "授权已撤销"
    if now > grant.get("expires", 0):
        return False, "授权已过期"
    if grant.get("from_id") != from_id:
        return False, "授权与发送设备不匹配"
    if grant.get("task_id") != task_id:
        return False, "授权与任务不匹配"
    files = grant.get("files", {})
    # V4.9.5：优先按相对路径取清单条目（文件夹内同名文件不再串扰）；
    # 兼容旧版按 basename 建键的授权
    key = file_meta.get("rel") or file_meta.get("name", "")
    entry = files.get(key)
    if not entry and key != file_meta.get("name", ""):
        key = file_meta.get("name", "")
        entry = files.get(key)
    if not entry:
        return False, "文件不在授权清单内"
    if entry.get("size") != file_meta.get("size"):
        return False, "文件大小与授权清单不一致"
    if entry.get("sha256") != file_meta.get("sha256"):
        return False, "文件摘要与授权清单不一致"
    consumed = grant.get("consumed", [])
    if key in consumed:
        return False, "授权已被使用（单次授权不可重放）"
    return True, "ok"


def decide_policy(cfg: dict, quota: QuotaManager, from_id: str, task_id: str,
                  file_meta: dict, grant_id: str = ""):
    """
    三态策略判定（读取 body 之前执行）。
    返回 (ok, code, msg)。机器码：OK / NEED_CONFIRM / GRANT_INVALID / BAD_REQUEST。
    身份仅作绑定校验，开放模式不再以信任表硬拦截；文字消息与申请不受策略阻断。
    """
    grant = load_grants().get(grant_id) if grant_id else None
    ok_grant, reason = validate_grant(cfg, grant, from_id, task_id, file_meta)
    if ok_grant:
        return True, "OK", "授权通过"
    if grant_id:
        return False, "GRANT_INVALID", f"授权无效：{reason}"

    mode = cfg.get("receive_mode", POLICY_OPEN)
    if mode == POLICY_ASK:
        return False, "NEED_CONFIRM", "可接受询问模式：需接收方确认后才能发送"
    if mode == POLICY_CONDITIONAL:
        size = int(file_meta.get("size") or 0)
        used = quota.used_bytes()
        if used + size > quota.threshold_bytes():
            return False, "NEED_CONFIRM", "累计容量超限，需申请授权"
        return True, "OK", "有条件接收：未超当日阈值"
    return True, "OK", "开放接收"


def create_grant(task_id: str, from_id: str, to_id: str, files: list,
                 message: str = "", ttl: int = GRANT_TTL) -> dict:
    """单次授权：绑定设备+任务+清单摘要+容量+有效期，仅本次有效。"""
    grant_id = uuid.uuid4().hex[:16]
    now = time.time()
    files_map = {}
    capacity = 0
    for f in (files or []):
        # V4.9.5：按相对路径建键（无 rel 时退化为文件名），
        # 文件夹内 a/readme.txt 与 b/readme.txt 不再互相覆盖
        key = str(f.get("rel") or f.get("name", ""))
        size = int(f.get("size") or 0)
        files_map[key] = {"size": size, "sha256": f.get("sha256", "")}
        capacity += size
    grant = {
        "grant_id": grant_id,
        "task_id": task_id,
        "from_id": from_id,
        "to_id": to_id,
        "manifest_digest": manifest_digest(files),
        "capacity": capacity,
        "files": files_map,
        "message": message,
        "created": now,
        "expires": now + int(ttl),
        "consumed": [],
        "revoked": False,
    }
    update_json(GRANTS_PATH, {}, lambda grants: grants.__setitem__(grant_id, grant))
    return grant


def consume_grant_file(grant_id: str, name: str):
    def _consume(grants):
        g = grants.get(grant_id)
        if g:
            g.setdefault("consumed", [])
            if name not in g["consumed"]:
                g["consumed"].append(name)
    update_json(GRANTS_PATH, {}, _consume)


def revoke_grant(grant_id: str):
    grants = load_grants()
    g = grants.get(grant_id)
    if g:
        g["revoked"] = True
        save_grants(grants)


# ----------------------------- 网页临时共享（规范 5.6，默认关闭） -----------------------------

WEB_SHARE_TTL = 30 * 60               # 默认 30 分钟过期
_WEB_SHARE_RATE = {}                  # token -> [count, first_ts]
_WEB_SHARE_RATE_MAX = 60
_WEB_SHARE_RATE_WINDOW = 60


def load_web_share() -> dict:
    data = load_json(WEB_SHARE_PATH, {})
    return data if isinstance(data, dict) else {}


def create_web_share(files: list, ttl: int = WEB_SHARE_TTL) -> dict:
    """仅分享明确选定的文件；随机凭证，过期自动失效。"""
    token = secrets.token_urlsafe(24)
    data = {"token": token, "expires": time.time() + int(ttl),
            "files": [str(f) for f in (files or [])], "revoked": False,
            "created": time.time()}
    save_json_atomic(WEB_SHARE_PATH, data)
    return data


def verify_web_share(token: str, name: str) -> bool:
    d = load_web_share()
    if not d or d.get("revoked"):
        return False
    if not token or not secrets.compare_digest(str(token), str(d.get("token", ""))):
        return False
    if time.time() > d.get("expires", 0):
        return False
    if str(name) not in [str(x) for x in d.get("files", [])]:
        return False
    # 访问限频
    now = time.time()
    bucket = _WEB_SHARE_RATE.setdefault(str(token), [0, now])
    if now - bucket[1] > _WEB_SHARE_RATE_WINDOW:
        bucket[0], bucket[1] = 0, now
    bucket[0] += 1
    return bucket[0] <= _WEB_SHARE_RATE_MAX


def revoke_web_share():
    d = load_web_share()
    if d:
        d["revoked"] = True
        save_json_atomic(WEB_SHARE_PATH, d)

__all__ = [k for k in list(globals()) if not k.startswith('__')]
