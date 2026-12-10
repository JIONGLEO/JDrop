# -*- coding: utf-8 -*-
"""配置加载/保存（含迁移与默认值合并）。"""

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
from .jsonstore import *  # noqa: F401,F403

def load_config() -> dict:
    raw = load_json(CONFIG_PATH, {})
    if not isinstance(raw, dict):
        raw = {}

    def _str(v, default=""):
        return v if isinstance(v, str) and v else default

    def _bool(v, default=False):
        return v if isinstance(v, bool) else default

    share_dir = _str(raw.get("share_dir"), "")
    if not share_dir or not Path(share_dir).is_dir():
        share_dir = str(default_share_dir())

    notes = raw.get("notes", {})
    notes = notes if isinstance(notes, dict) else {}
    notes = {str(k): str(v) for k, v in notes.items()}

    manual_peers = raw.get("manual_peers", [])
    if not isinstance(manual_peers, list):
        manual_peers = []
    manual_peers = [p for p in manual_peers if isinstance(p, dict)]

    trusted = raw.get("trusted_devices", {})
    trusted = trusted if isinstance(trusted, dict) else {}

    # ---- V4.1.0 三态迁移（规范 2.3）：旧锁定/询问 → 可接受询问；其余开放 ----
    old_locked = _bool(raw.get("receive_locked"), False)
    # 缺失旧字段视为新装：默认开放；仅显式存在的旧 ask/locked 才迁移为询问
    old_ask = bool(raw.get("ask_before_receive", False))
    old_threshold = raw.get("quota_threshold_mb") or raw.get("capacity_mb")
    if "receive_mode" in raw and raw["receive_mode"] in POLICY_MODES:
        receive_mode = raw["receive_mode"]
    elif old_locked or old_ask:
        receive_mode = POLICY_ASK
    elif old_threshold:
        receive_mode = POLICY_CONDITIONAL
    else:
        receive_mode = POLICY_OPEN

    def _mb(v, default=DEFAULT_QUOTA_MB):
        try:
            n = int(float(v))
            return n if n > 0 else default
        except Exception:
            return default

    # 内置头像白名单校验；未知值回退默认（规范 11.4）
    avatar_id = _str(raw.get("avatar_id"), "")
    eye_color_id = _str(raw.get("eye_color_id"), "")
    if avatar_library is not None:
        # V4.9.3：旧版（V4.7.x 15 形象/6 配色）ID 映射到保留形象；未知值回退默认（规范 11.4）
        avatar_id = avatar_library.normalize_avatar(avatar_id)
        eye_color_id = avatar_library.normalize_eye_color(eye_color_id)
    else:
        avatar_id = avatar_id or "cat"
        eye_color_id = eye_color_id or "blue"

    cfg = {
        # 持久设备身份：首次运行生成 12 位 hex，之后不变
        "device_id": _str(raw.get("device_id"), ""),
        "share_dir": share_dir,
        "notes": notes,
        "tray_on_close": _bool(raw.get("tray_on_close"), True),
        "manual_peers": manual_peers,
        "receive_mode": receive_mode,
        "quota_threshold_mb": _mb(raw.get("quota_threshold_mb"), DEFAULT_QUOTA_MB),
        # 旧信任名单仅作历史数据迁移保留，不再作为发送 / 聊天门槛（规范 10.2）
        "auto_receive_trusted": _bool(raw.get("auto_receive_trusted"), False),
        "trusted_devices": trusted,
        "message_mute": _bool(raw.get("message_mute"), False),
        "message_sound": _bool(raw.get("message_sound"), True),
        "web_share_enabled": _bool(raw.get("web_share_enabled"), False),
        "theme_mode": _str(raw.get("theme_mode"), "light"),
        "window_geom": _str(raw.get("window_geom"), ""),
        "nav_collapsed": _bool(raw.get("nav_collapsed"), False),
        "members_hidden": _bool(raw.get("members_hidden"), False),
        # 内置头像资料（仅白名单字段同步，不上传图片）
        "nickname": _str(raw.get("nickname"), ""),
        "auto_start": _bool(raw.get("auto_start"), True),
        "include_virtual_interfaces": _bool(raw.get("include_virtual_interfaces"), False),
        # V4.10-beta4：同网段设备默认互信，无需手动授权
        "lan_auto_trust": _bool(raw.get("lan_auto_trust"), True),
        "avatar_id": avatar_id,
        "eye_color_id": eye_color_id,
        "profile_revision": int(raw.get("profile_revision", 0) or 0),
        # 可选分类归档（默认关闭，保持 V4.1 接收路径）
        "archive_by_category": _bool(raw.get("archive_by_category"), False),
        # 减少动态效果
        "reduced_motion": _bool(raw.get("reduced_motion"), False),
        # V4.8.3：手机网页接入总开关（默认开；仅私有网段可访问）
        "mobile_web_enabled": _bool(raw.get("mobile_web_enabled"), True),
        # V4.8.3：GitHub 自动检查更新（默认开；失败静默）
        "auto_update_check": _bool(raw.get("auto_update_check"), True),
    }
    # V4.15.1 F1：保留白名单之外、由 UI 或后续版本写入的键，修复「保存当次生效、
    # 重启即丢」缺陷（hidden_devices / qr_bind_ip / single_file_max_gb 都中过招）。
    # 已完成迁移的旧字段仍显式丢弃，避免脏键长期堆积。
    _LEGACY_DROP = {"receive_locked", "ask_before_receive", "capacity_mb",
                    "auto_receive_trusted_legacy"}
    for _k, _v in raw.items():
        if _k in cfg or _k in _LEGACY_DROP:
            continue
        if _v is None or isinstance(_v, (str, int, float, bool, list, dict)):
            cfg[_k] = _v
    if not cfg["device_id"]:
        cfg["device_id"] = uuid.uuid4().hex[:12]
        save_config(cfg)
    return cfg


def save_config(cfg: dict) -> bool:
    return save_json_atomic(CONFIG_PATH, cfg)


# ----------------------------- 网络与大小工具 -----------------------------


__all__ = [k for k in list(globals()) if not k.startswith('__')]
