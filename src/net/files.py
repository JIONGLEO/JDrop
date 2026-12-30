# -*- coding: utf-8 -*-
"""落盘相关：临时文件命名、续传偏移、暂停登记、孤儿清扫、零拷贝推流。"""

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

PART_PREFIX = ".jdrop-"          # V4.13.2：内容寻址临时文件前缀（.jdrop-<sha16>-<size>.part）


def part_stem(file_id: str, sha: str = "", size: int = 0) -> str:
    """V4.13.2：未完成临时文件主名。

    有完整 SHA256 时按内容寻址——同一份内容无论来自哪个任务/会话、被重新拖入
    多少次，都落到同一个 .part 上，续传与去重自然成立；这也修复了旧实现
    「续传偏移要求 task_id 相同、而文件名却按每次新建的 file_id 生成」导致
    换任务必定从 0 重传的矛盾。
    无摘要（如手机端分片阶段）退回按 file_id 命名，与旧版完全兼容。
    """
    h = (sha or "").strip().lower()
    if len(h) == 64 and all(c in "0123456789abcdef" for c in h):
        try:
            return f"{PART_PREFIX}{h[:16]}-{int(size)}"
        except (TypeError, ValueError):
            return f"{PART_PREFIX}{h[:16]}"
    return f". {file_id}"


def part_paths(share_dir: Path, file_id: str, sha: str = "", size: int = 0):
    """返回 (part_path, meta_path)。命名规则见 part_stem。"""
    stem = part_stem(file_id, sha, size)
    return share_dir / f"{stem}.part", share_dir / f"{stem}.part.meta"


# ---- V4.13.2：暂停登记表 ---------------------------------------------------
# 发送端暂停时不发任何字节，接收端 rfile.read() 会在 handler.timeout(120s) 后
# 抛超时，把一次"用户主动暂停"误判成连接中断并关闭连接。这里维护一份
# "某任务正在暂停"的短期登记：发送端暂停时声明、每 30 秒续期、恢复时撤销；
# 接收端超时后先查这张表，命中就继续等而不是判死。
PAUSE_TTL = 75.0            # 声明有效期（秒）；发送端每 30s 续期，进程消失后自动失效
PAUSE_NOTIFY_INTERVAL = 30.0
PAUSE_MAX_WAIT = 1800.0     # 接收端单次等待上限（30 分钟）；登记失效会提前退出
_PAUSE_REG: dict = {}
_PAUSE_LOCK = threading.Lock()


def mark_pause(key: str, paused: bool, ttl: float = PAUSE_TTL) -> None:
    if not key:
        return
    with _PAUSE_LOCK:
        if paused:
            _PAUSE_REG[key] = time.time() + ttl
        else:
            _PAUSE_REG.pop(key, None)


def is_paused(key: str) -> bool:
    if not key:
        return False
    with _PAUSE_LOCK:
        until = _PAUSE_REG.get(key)
        if until is None:
            return False
        if time.time() > until:
            _PAUSE_REG.pop(key, None)
            return False
        return True


def calc_resume_offset(part_path: Path, meta: dict, size: int, sha: str,
                       task_id: str) -> int:
    """断点续传偏移：仅当元数据中的大小/摘要与本次一致时，沿用已落盘偏移。

    V4.13.2：内容寻址命名（.jdrop-*）下不再要求 task_id 相同——文件名本身
    已由 (sha256[:16], size) 唯一确定，内容一致即安全；旧命名（. <file_id>）
    仍保留 task_id 校验，避免不同文件复用同一 id 时误续。
    """
    if not part_path.exists() or not isinstance(meta, dict):
        return 0
    if meta.get("size") == size and meta.get("sha256") == sha:
        if part_path.name.startswith(PART_PREFIX) or meta.get("task_id") == task_id:
            try:
                return part_path.stat().st_size
            except OSError:
                return 0
    return 0


def _migrate_legacy_part(share_dir: Path, file_id: str, part_path: Path,
                         meta_path: Path, sha: str, size: int) -> bool:
    """V4.13.2：把旧命名（. <file_id>.part）的残留迁移到内容寻址命名。

    仅在目标尚不存在、且旧残留的 (size, sha256) 与本文件一致时迁移，
    避免把别的文件误认成本文件的续传点。返回是否发生了迁移。
    """
    if part_path.exists() or not part_path.name.startswith(PART_PREFIX):
        return False
    legacy_part = share_dir / f". {file_id}.part"
    legacy_meta = share_dir / f". {file_id}.part.meta"
    if not (legacy_part.exists() and legacy_meta.exists()):
        return False
    try:
        m = load_json(legacy_meta, {})
        if not isinstance(m, dict):
            return False
        if m.get("size") != size or (m.get("sha256") or "") != (sha or ""):
            return False
        os.replace(legacy_part, part_path)
        os.replace(legacy_meta, meta_path)
        return True
    except OSError:
        return False

PART_SWEEP_INTERVAL = 3600.0          # V4.13.2：孤儿临时文件清扫周期
PART_STALE_SECONDS = 7 * 24 * 3600    # 超过 7 天未变动的未完成临时文件视为废弃
_part_sweeper_started = False


def sweep_part_files(share_dir: Path, stale: float = PART_STALE_SECONDS) -> int:
    """V4.13.2：清理长期未动的未完成临时文件（桌面端旧版从不清理）。

    判据只看 mtime：在途传输会持续写入，mtime 始终是新的；只有真正被放弃
    （断电、强杀、对方永久离线）的残留才会超过阈值。返回删除数量。
    """
    removed = 0
    now = time.time()
    try:
        share_dir = Path(share_dir)
        if not share_dir.is_dir():
            return 0
        entries = list(share_dir.glob("*.part")) + list(share_dir.glob("*.part.meta"))
    except OSError:
        return 0
    for p in entries:
        try:
            if now - p.stat().st_mtime < stale:
                continue
            p.unlink()
            removed += 1
        except OSError:
            pass
    return removed


def start_part_sweeper(ctx):
    """启动孤儿临时文件清扫线程（进程内只启一次）。"""
    global _part_sweeper_started
    if _part_sweeper_started:
        return
    _part_sweeper_started = True
    share = Path(ctx.cfg.get("share_dir") or default_share_dir())

    def _loop():
        while True:
            try:
                removed = sweep_part_files(share)
                if removed:
                    network_tools.log.info(
                        "part sweep: removed %s stale temp files in %s", removed, share)
            except Exception as error:
                network_tools.log.warning("part sweep failed: %s", error)
            time.sleep(PART_SWEEP_INTERVAL)

    threading.Thread(target=_loop, daemon=True, name="part-sweep").start()


def stream_file_to_socket(handler, fp, remaining: int) -> int:
    """V4.13.2：把文件剩余部分推给客户端。

    POSIX（有 os.sendfile）上走 sendfile(2) 零拷贝，省掉「读进 bytes → 写 socket」
    两次用户态拷贝；其余平台（含 Windows）走 4 MiB 分块读写——比旧的 1 MiB
    少四分之三的 syscall，且不依赖平台实现差异。
    返回实际写出的字节数；按文件游标差值计算，部分写出也准确。

    注意 socket.sendfile 的签名是 sendfile(file, offset=0, count=None)，
    第二个位置参数是【起始偏移】不是长度，必须显式传 fp.tell()。
    """
    if remaining <= 0:
        return 0
    start_pos = fp.tell()
    try:
        handler.wfile.flush()
    except Exception:
        pass
    sendfile = getattr(handler.connection, "sendfile", None)
    if sendfile is not None and hasattr(os, "sendfile"):
        try:
            sendfile(fp, start_pos, remaining)
        except (OSError, ValueError):
            try:
                fp.seek(start_pos)
            except OSError:
                pass
    sent = fp.tell() - start_pos
    while sent < remaining:
        chunk = fp.read(min(CHUNK_SIZE, remaining - sent))
        if not chunk:
            break
        handler.wfile.write(chunk)
        sent += len(chunk)
    return sent



# ---- V5.3 / T-05：统一的 .part 锁键与偏移元数据格式 ----
def part_lock_key(sha: str, size: int, file_id: str = "") -> str:
    """桌面/手机共用的内容寻址锁键，防同内容并发写同一个 .part。"""
    import hashlib
    digest = (sha or "").strip().lower()
    if not digest:
        digest = hashlib.sha256(str(file_id or "").encode("utf-8")).hexdigest()
    return f"jdrop-{digest[:16]}-{int(size or 0)}"


def part_meta_dict(file_id: str, name: str, size: int, offset: int,
                   sha: str = "", task_id: str = "", from_id: str = "",
                   targets=None) -> dict:
    """桌面/手机共用的 .part 偏移元数据格式（ts_epoch 统一毫秒）。"""
    return {
        "file_id": str(file_id), "task_id": str(task_id or file_id),
        "from_id": str(from_id), "name": str(name), "size": int(size or 0),
        "sha256": str(sha or ""), "offset": int(offset or 0),
        "lock_key": part_lock_key(sha, size, file_id),
        "updated": __import__("time").time(),
        "ts_epoch": int(__import__("time").time() * 1000),
        "targets": [str(t) for t in (targets or []) if t],
    }

__all__ = [k for k in list(globals()) if not k.startswith('__')]
