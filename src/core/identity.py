# -*- coding: utf-8 -*-
"""设备身份：DPAPI 加密、密钥缓存、指纹、TOFU 校验、提示音、回收站。"""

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
from .util import *  # noqa: F401,F403

IDENTITY_PATH = user_data.data_dir() / "lan_drop_identity.json"


def _dpapi_encrypt(blob: bytes) -> str:
    """用户级 DPAPI 加密；非 Windows 退化为 Base64（仅本机兜底）。"""
    if not IS_WINDOWS:
        import base64
        return "b64:" + base64.b64encode(blob).decode("ascii")
    try:
        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD),
                        ("pbData", ctypes.POINTER(ctypes.c_char))]
        blob_in = DATA_BLOB(len(blob), ctypes.cast(
            ctypes.create_string_buffer(blob, len(blob)),
            ctypes.POINTER(ctypes.c_char)))
        out = DATA_BLOB()
        if not ctypes.windll.crypt32.CryptProtectData(
                ctypes.byref(blob_in), None, None, None, None, 0,
                ctypes.byref(out)):
            return ""
        raw = ctypes.string_at(out.pbData, out.cbData)
        ctypes.windll.kernel32.LocalFree(out.pbData)
        import base64
        return "dpapi:" + base64.b64encode(raw).decode("ascii")
    except Exception:
        return ""


def _dpapi_decrypt(encoded: str) -> bytes:
    if not encoded:
        return b""
    try:
        import base64
        if encoded.startswith("dpapi:"):
            raw = base64.b64decode(encoded[6:])
            if not IS_WINDOWS:
                return b""
            class DATA_BLOB(ctypes.Structure):
                _fields_ = [("cbData", wintypes.DWORD),
                            ("pbData", ctypes.POINTER(ctypes.c_char))]
            bin_in = DATA_BLOB(len(raw), ctypes.cast(
                ctypes.create_string_buffer(raw, len(raw)),
                ctypes.POINTER(ctypes.c_char)))
            out = DATA_BLOB()
            if not ctypes.windll.crypt32.CryptUnprotectData(
                    ctypes.byref(bin_in), None, None, None, None, 0,
                    ctypes.byref(out)):
                return b""
            return ctypes.string_at(out.pbData, out.cbData)
        if encoded.startswith("b64:"):
            return base64.b64decode(encoded[4:])
    except Exception:
        return b""
    return b""


def load_identity() -> dict:
    data = load_json(IDENTITY_PATH, {})
    if not isinstance(data, dict):
        return {}
    return data


# V4.9.5：身份表内存缓存——每个 UDP 心跳都读盘会形成 I/O 风暴，
# 且伪造大量设备 id 可造成写放大。缓存后仅在内容变化时落盘。
_IDENTITY_LOCK = threading.RLock()
_IDENTITY_CACHE = None
_DEVICE_SECRET_CACHE = b""


def _identity_cached() -> dict:
    global _IDENTITY_CACHE
    with _IDENTITY_LOCK:
        if _IDENTITY_CACHE is None:
            _IDENTITY_CACHE = load_identity()
        return _IDENTITY_CACHE


def get_device_secret() -> bytes:
    """读取（或首次生成）本机持久设备密钥；落盘经 DPAPI 用户级加密。

    V4.9.5：加密失败不再把空 secret 落盘（否则每次重启指纹都变，
    全网设备互相判"轮换"）；保留内存密钥，下次调用重试持久化。
    """
    global _DEVICE_SECRET_CACHE
    with _IDENTITY_LOCK:
        if _DEVICE_SECRET_CACHE:
            return _DEVICE_SECRET_CACHE
        data = _identity_cached()
        secret = _dpapi_decrypt(data.get("secret", ""))
        if not secret or len(secret) != 32:
            secret = secrets.token_bytes(32)
            encoded = _dpapi_encrypt(secret)
            if encoded:
                data["secret"] = encoded
                data["created"] = now_str()
                save_json_atomic(IDENTITY_PATH, data)
            else:
                network_tools.log.warning(
                    "DPAPI 加密失败：设备密钥仅保留在内存，重启后指纹将变化")
        _DEVICE_SECRET_CACHE = secret
        return secret


def device_fingerprint() -> str:
    """本机指纹（对外广播最小身份位，不含密钥本体）。"""
    return hashlib.sha256(get_device_secret()).hexdigest()[:16]


def verify_peer_key(peer_id: str, peer_fp: str) -> tuple[bool, str]:
    """
    TOFU 校验：首次连接记录指纹；后续一致性校验；指纹变化标记轮换并隔离旧会话。
    返回 (ok, status)，status ∈ tofu_new / ok / rotated。

    V4.9.5：轮换后不再立即采纳新指纹（旧实现下一个心跳就自动"解除隔离"）。
    保持 mismatch 直到对端恢复旧指纹或用户显式确认（confirm_peer_rotation）。
    """
    if not peer_id or not peer_fp:
        return False, "bad"
    with _IDENTITY_LOCK:
        data = _identity_cached()
        known = data.setdefault("peers", {})
        entry = known.get(peer_id)
        if not entry:
            known[peer_id] = {"fp": peer_fp, "first_seen": now_str(),
                              "mismatch": False}
            save_json_atomic(IDENTITY_PATH, data)
            return True, "tofu_new"
        if entry.get("fp") == peer_fp:
            if entry.get("mismatch"):
                entry["mismatch"] = False
                entry.pop("pending_fp", None)
                save_json_atomic(IDENTITY_PATH, data)
            return True, "ok"
        # 指纹变化：不静默继承旧身份；记录候选指纹，持续隔离直到确认
        changed = (not entry.get("mismatch")
                   or entry.get("pending_fp") != peer_fp)
        entry["mismatch"] = True
        entry["pending_fp"] = peer_fp
        if changed:
            entry["last_fp"] = entry.get("fp")
            entry["rotated_at"] = now_str()
            save_json_atomic(IDENTITY_PATH, data)
        return False, "rotated"


def confirm_peer_rotation(peer_id: str) -> bool:
    """V4.9.5：用户显式确认对端指纹轮换（重装/换机），采纳新指纹解除隔离。"""
    with _IDENTITY_LOCK:
        data = _identity_cached()
        entry = data.get("peers", {}).get(peer_id)
        if not entry or not entry.get("mismatch"):
            return False
        pending = entry.get("pending_fp") or entry.get("fp")
        entry["fp"] = pending
        entry["mismatch"] = False
        entry.pop("pending_fp", None)
        entry["confirmed_at"] = now_str()
        save_json_atomic(IDENTITY_PATH, data)
        return True


# ----------------------------- 平台：提示音 / 回收站 -----------------------------

def play_alert():
    try:
        if IS_WINDOWS and winsound:
            winsound.MessageBeep(winsound.MB_ICONASTERISK)
        elif IS_MAC:
            subprocess.Popen(
                ["afplay", "/System/Library/Sounds/Glass.aiff"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def move_to_recycle_bin(path: Path) -> bool:
    """把文件移入系统回收站（可恢复），支持 Windows / macOS。"""
    try:
        if IS_WINDOWS:
            class SHFILEOPSTRUCTW(ctypes.Structure):
                _fields_ = [
                    ("hwnd", wintypes.HWND),
                    ("wFunc", ctypes.c_uint),
                    ("pFrom", wintypes.LPCWSTR),
                    ("pTo", wintypes.LPCWSTR),
                    ("fFlags", ctypes.c_ushort),
                    ("fAnyOperationsAborted", wintypes.BOOL),
                    ("hNameMappings", ctypes.c_void_p),
                    ("lpszProgressTitle", wintypes.LPCWSTR),
                ]
            FO_DELETE = 3
            FOF_ALLOWUNDO = 0x40
            FOF_NOCONFIRMATION = 0x10
            FOF_SILENT = 0x4
            op = SHFILEOPSTRUCTW()
            op.wFunc = FO_DELETE
            op.pFrom = str(path) + "\0\0"
            op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT
            return ctypes.windll.shell32.SHFileOperationW(
                ctypes.byref(op)) == 0
        if IS_MAC:
            from Foundation import NSFileManager, NSURL
            ok, _, _ = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(
                NSURL.fileURLWithPath_(str(path.absolute())), None, None)
            return bool(ok)
    except Exception:
        return False
    return False

__all__ = [k for k in list(globals()) if not k.startswith('__')]
