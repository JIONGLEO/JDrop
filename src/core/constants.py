# -*- coding: utf-8 -*-
"""常量、应用元信息、路径、策略与主题模式。"""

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

DISCOVERY_PORT = 39876
HTTP_BASE_PORT = 8765
HEARTBEAT_INTERVAL = 2.0
PEER_TIMEOUT = 10.0
BROADCAST_ADDR = "255.255.255.255"
APP_SHORT = "JDrop"
APP_NAME = "JDrop"
APP_SUBTITLE = "局域网传输助手"
APP_FULL_NAME = "JDrop · 局域网传输助手"
APP_VERSION = "V5.3.1"
APP_PLATFORM = "macos" if sys.platform == "darwin" else ("windows" if sys.platform.startswith("win") else sys.platform)
PLATFORM_LABELS = {"windows": "Windows", "macos": "macOS", "linux": "Linux"}
COPYRIGHT = "Copyright © 2026 小囧同学"
NOTIFY_TTL_MS = 4500

CHUNK_SIZE = 4 * 1024 * 1024          # V4.10-beta4：2→4 MiB 分块，减少 syscall 提升局域网吞吐
HASH_QUEUE_CHUNKS = 8                 # V4.13.2：接收侧哈希待处理块上限（8×4MiB=32MiB 内存硬顶）
MAX_CONCURRENT_TARGETS = 4            # 接收人维度并发
GRANT_TTL = 300                       # 单次授权有效期 5 分钟（规范 2.3 默认）
REQUEST_TTL = 300                     # 申请有效期 5 分钟
NOTIFY_RATE_LIMIT = 60                # 同设备提醒限流 60 秒

# V4.7.1（V47-04/05/06/07）安全护栏常量
FILE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")   # 断点续传临时文件标识白名单
JSON_BODY_MAX = 256 * 1024                          # JSON 请求体上限 256 KiB
SINGLE_FILE_MAX_BYTES = 20 * 1024 ** 3              # 单文件容量护栏默认 20 GiB
DISPLAY_NAME_MAX_CHARS = 32                         # 设备/发送者显示名长度上限


def is_valid_file_id(value: str) -> bool:
    """V4.7.1（V47-04）：file_id 参与 .part 路径拼接，必须白名单校验。

    放行字母数字下划线连字符（uuid4 / 时间戳形态均满足），拒绝 `/`、`\\`、
    `..`、NUL 等任何可能造成目录穿越的字符。
    """
    return bool(value) and FILE_ID_RE.match(value) is not None


def clamp_display_name(value, fallback: str = "同事") -> str:
    """V4.7.1（V47-07）：显示名截断，避免超长名字撑爆会话列表与存储。"""
    text = str(value or "").replace("\x00", "").strip()
    if not text:
        return fallback
    return text[:DISPLAY_NAME_MAX_CHARS]

# 三态接收策略（规范 2.1，唯一有效定义；取消完全拒收/锁定模式）
POLICY_OPEN = "open"                  # 开放接收：不限容量直接发送，允许申请
POLICY_ASK = "ask"                    # 可接受询问：每批确认，允许申请
POLICY_CONDITIONAL = "conditional"    # 有条件接收：累计未超直接发，超限必须申请
POLICY_MODES = (POLICY_OPEN, POLICY_ASK, POLICY_CONDITIONAL)
POLICY_LABELS = {POLICY_OPEN: "开放接收", POLICY_ASK: "可接受询问",
                 POLICY_CONDITIONAL: "有条件接收"}
# 条件模式阈值可选项（十进制 MB）
QUOTA_CHOICES_MB = [500, 1024, 2048, 5120, 10240, 20480]
DEFAULT_QUOTA_MB = 5120
MB = 1024 * 1024
MB_LABELS = {500: "500MB", 1024: "1GB", 2048: "2GB", 5120: "5GB",
             10240: "10GB", 20480: "20GB"}
LABEL_MB = {v: k for k, v in MB_LABELS.items()}

# 主题 token（契约第 1 节，禁止沿用旧 #2563eb）
BG = "#E8EEF6"
BG_TOP = "#E9EFF8"
BG_BOTTOM = "#F7F9FC"
CARD = "#FFFFFF"
CARD_TOP = "#FFFFFF"
CARD_BOTTOM = "#E7EEF7"
PRIMARY = "#007AFF"
PRIMARY_DARK = "#0062CC"
TEXT = "#172033"
MUTED = "#64748B"
BORDER = "#D3DCE9"
SUCCESS = "#15803D"
WARNING = "#B45309"
DANGER = "#DC2626"
SOFT_BG = "#E6F1FF"
INPUT_BG = "#F8FAFC"

# ---- 主题色板（规范 3.1：浅色默认；深色背景 #10141C；主色 #007AFF）----
# V4.8.0：UI 主题已由 qt_theme.py 的 Qt 令牌系统接管，后端只保留模式枚举，不再依赖 ui_theme。
THEME_MODES = ("light", "dark", "system")


def detect_system_theme() -> str:
    """轻量方案：启动 / 回前台时读注册表 AppsUseLightTheme（0=深色，1=浅色）。"""
    if IS_MAC:
        from Foundation import NSUserDefaults
        return "dark" if NSUserDefaults.standardUserDefaults().stringForKey_("AppleInterfaceStyle") == "Dark" else "light"
    if not IS_WINDOWS:
        return "light"
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                              r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize")
        val, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
        winreg.CloseKey(key)
        return "light" if int(val) == 1 else "dark"
    except Exception:
        return "light"


FONT_CN = "Microsoft YaHei UI"
FONT_CN_FB = "Microsoft YaHei"
FONT_EN = "Segoe UI"


import network_tools
import firewall_tools
import user_data


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).parent


def default_share_dir() -> Path:
    d = Path.home() / "Desktop" / f"{APP_SHORT}接收"
    d.mkdir(parents=True, exist_ok=True)
    return d


CONFIG_PATH = user_data.data_dir() / "lan_drop_config.json"
RECV_RECORDS_PATH = user_data.data_dir() / "received_records.json"
SENT_RECORDS_PATH = user_data.data_dir() / "sent_records.json"
TASKS_PATH = user_data.data_dir() / "lan_drop_tasks.json"
MESSAGES_PATH = user_data.data_dir() / "lan_drop_messages.json"
GRANTS_PATH = user_data.data_dir() / "lan_drop_grants.json"
REQUESTS_PATH = user_data.data_dir() / "lan_drop_requests.json"
QUOTA_PATH = user_data.data_dir() / "lan_drop_quota.json"
WEB_SHARE_PATH = user_data.data_dir() / "lan_drop_webshare.json"
RECALL_PENDING_PATH = user_data.data_dir() / "lan_drop_recall_pending.json"

IS_WINDOWS = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"
UI_FONT = (FONT_CN if IS_WINDOWS else "PingFang SC" if IS_MAC else "Noto Sans CJK SC")
MONO_FONT = ("Consolas" if IS_WINDOWS else "Menlo" if IS_MAC else "monospace")

__all__ = [k for k in list(globals()) if not k.startswith('__')]
