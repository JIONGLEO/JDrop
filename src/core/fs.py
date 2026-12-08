# -*- coding: utf-8 -*-
"""路径安全、拖放解析、目录扫描、首页 HTML、日期/摘要/单文件上限。"""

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

def parse_drop_paths(data: str) -> list:
    items, cur, in_brace = [], "", False
    for ch in data:
        if ch == "{":
            in_brace = True
        elif ch == "}":
            in_brace = False
            if cur:
                items.append(cur)
            cur = ""
        elif ch == " " and not in_brace:
            if cur:
                items.append(cur)
            cur = ""
        else:
            cur += ch
    if cur:
        items.append(cur)
    return [p for p in items if p]


# ----------------------------- HTTP 文件服务（契约第 5 节） -----------------------------

PAGE_CSS = """
<style>
* { box-sizing: border-box; font-family: 'Microsoft YaHei', Arial, sans-serif; }
body { margin:0; background:#F4F6FA; color:#172033; }
.wrap { max-width:820px; margin:32px auto; background:#fff; border-radius:12px;
        box-shadow:0 4px 18px rgba(0,0,0,.08); padding:28px 32px; }
h1 { font-size:22px; margin:0 0 4px; }
.sub { color:#64748B; font-size:13px; margin-bottom:22px; }
.card { border:1px solid #E2E8F0; border-radius:10px; padding:18px; margin-bottom:20px; }
.badge { display:inline-block; padding:3px 10px; border-radius:12px; font-size:12px; }
.btn { display:inline-block; background:#3370FF; color:#fff; border:none; padding:9px 20px;
       border-radius:8px; cursor:pointer; font-size:14px; }
table { width:100%; border-collapse:collapse; font-size:14px; }
th,td { text-align:left; padding:9px 8px; border-bottom:1px solid #eee; }
th { color:#64748B; font-weight:600; }
a { color:#3370FF; text-decoration:none; }
.empty { color:#999; padding:14px 0; }
</style>
"""


def build_index_html(cfg: dict, host_name: str) -> bytes:
    # 规范 5.6：网页端不暴露整个接收目录，文件仅通过带凭证的分享链接访问。
    file_html = ('<div class="empty">文件需通过接收方生成的临时分享链接（含凭证）访问，'
                 '本页不列出接收目录内容。</div>')
    _mode = cfg.get("receive_mode", POLICY_OPEN)
    if _mode == POLICY_ASK:
        lock_badge = '<span class="badge" style="background:#FEF3C7;color:#B45309;">🛡 可接受询问：需确认后发送</span>'
    elif _mode == POLICY_CONDITIONAL:
        lock_badge = '<span class="badge" style="background:#FEF3C7;color:#B45309;">📊 有条件接收：按当日累计容量</span>'
    else:
        lock_badge = '<span class="badge" style="background:#DCFCE7;color:#15803D;">开放接收</span>'
    page = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">
<title>{APP_NAME} - {html.escape(host_name)}</title>{PAGE_CSS}</head>
<body><div class="wrap">
<h1>📡 {html.escape(host_name)} 的共享空间</h1>
<div class="sub">局域网文件互传 · {lock_badge}</div>
<div class="card"><form action="/upload" method="post" enctype="multipart/form-data">
<input type="file" name="file" multiple required>
<button class="btn" type="submit">上传文件</button></form>
<div class="sub" style="margin-top:8px;">网页上传同样受本机接收策略约束，未授权设备无法绕过。</div></div>
<div class="card">{file_html}</div>
</div></body></html>"""
    return page.encode("utf-8")


# ----------------------------- 路径与文件名安全校验（规范 5.1） -----------------------------

_WIN_DEVICE_NAMES = {"CON", "PRN", "AUX", "NUL"} | {f"COM{i}" for i in range(1, 10)} \
    | {f"LPT{i}" for i in range(1, 10)}


def sanitize_received_name(name):
    """校验落盘文件名：拒绝空名、分隔符、`..` 穿越、保留设备名、非法字符。
    返回 (ok, safe_basename, reason)。"""
    if not name or not isinstance(name, str):
        return False, "", "文件名为空"
    if "\x00" in name:
        return False, "", "文件名含非法字符（NUL）"
    if "/" in name or "\\" in name:
        return False, "", "文件名含路径分隔符，禁止越界"
    if ".." in name:
        return False, "", "文件名含 `..` 穿越片段"
    if name in (".", ".."):
        return False, "", "非法路径名"
    main = name.split(".")[0].upper()
    if main in _WIN_DEVICE_NAMES:
        return False, "", "Windows 保留设备名非法"
    return True, name, "ok"


def safe_join(base: Path, rel: str):
    """校验相对路径不越界，返回解析后路径；越界（含 `..`）返回 None。"""
    try:
        base = Path(base).resolve()
        candidate = (base / str(rel)).resolve()
    except Exception:
        return None
    if candidate == base or base in candidate.parents:
        return candidate
    return None


def is_dangerous_link(p: Path) -> bool:
    """检测符号链接 / junction，接收侧不跟随。"""
    try:
        if p.is_symlink():
            return True
        if sys.platform == "win32":
            attr = os.stat(p).st_file_attributes  # type: ignore[attr-defined]
            if attr & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
                return True
    except Exception:
        return False
    return False


def scan_folder(root: Path, max_files: int = 10000) -> dict:
    """递归扫描待发送文件夹，保留相对路径与空目录；不跟随符号链接 / junction。
    返回 {"dirs": [rel], "files": [{"rel","size","sha256"}]}。"""
    root = Path(root).resolve()
    dirs, files = [], []
    full = False
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
        if full:
            break   # V4.9.5：达到上限终止整个 walk（旧实现 break 只跳出当前目录）
        dp = Path(dirpath)
        dirnames[:] = [d for d in dirnames if not is_dangerous_link(dp / d)]
        rel_dir = dp.relative_to(root)
        rel_dir_s = "" if str(rel_dir) == "." else str(rel_dir).replace(os.sep, "/")
        if rel_dir_s:
            dirs.append(rel_dir_s)
        for fn in filenames:
            fp = dp / fn
            if is_dangerous_link(fp):
                continue
            rel = fn if not rel_dir_s else f"{rel_dir_s}/{fn}"
            try:
                st_ = fp.stat()
            except OSError:
                continue
            files.append({"rel": rel, "size": st_.st_size, "path": str(fp), "mtime": st_.st_mtime})
            if len(files) >= max_files:
                full = True
                break
    # V4.9.4 速度：摘要并行计算（4 线程）。121 个大文件原先串行要等数分钟才开始传输。
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as ex:
        shas = list(ex.map(lambda fi: sha256_file(Path(fi["path"])), files))
    for fi, sha in zip(files, shas):
        fi["sha256"] = sha
        fi.pop("path", None)
    return {"dirs": dirs, "files": files}

def local_day_str() -> str:
    return time.strftime("%Y-%m-%d", time.localtime())


def file_digest(name: str, size, sha: str) -> str:
    return hashlib.sha256(
        f"{name}|{size}|{sha}".encode("utf-8")).hexdigest()[:32]


def manifest_digest(files: list) -> str:
    """清单摘要：文件名+大小+摘要排序后哈希，授权绑定整批清单。"""
    parts = sorted(
        f"{f.get('name', '')}|{f.get('size', 0)}|{f.get('sha256', '')}"
        for f in (files or []))
    return hashlib.sha256("||".join(parts).encode("utf-8")).hexdigest()[:32]


def single_file_limit(cfg: dict) -> int:
    """V4.7.1（V47-06）：单文件接收上限（字节）。0 表示不限制。

    配置键 single_file_max_gb，默认 20 GB；非法值回退默认，负数视为不限制。
    """
    raw = cfg.get("single_file_max_gb", SINGLE_FILE_MAX_BYTES / 1024 ** 3)
    try:
        gb = float(raw)
    except (TypeError, ValueError):
        return SINGLE_FILE_MAX_BYTES
    if gb < 0:
        return 0
    return int(gb * 1024 ** 3)

__all__ = [k for k in list(globals()) if not k.startswith('__')]
