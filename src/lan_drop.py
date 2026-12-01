# -*- coding: utf-8 -*-
"""
JDrop（原局域网传输助手） LAN Drop V4.7.2
- 三栏工作台 / 传输中心 / 接收中心 / 消息中心 / 成员设备 / 历史记录 / 设置
- 2 MiB 分块流式传输（发送端 http.client 手动分块，禁止整文件入内存）
- 三态接收：开放 / 询问 / 有条件（当日累计容量 + 在途预留，原子检查）
- 单次授权绑定设备+任务+清单摘要+容量+有效期，防重放；DPAPI 用户级密钥 + TOFU 指纹连续性（无 PKI / 非对称认证）
- 零人工信任：无配对码 / 好友申请 / 信任门槛；消息与申请不受接收策略阻断
依赖：tkinterdnd2（打包进 exe）、pystray、pillow；其余为标准库。
版本：V4.7.2  署名：小囧同学
"""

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
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

try:
    from tkinterdnd2 import TkinterDnD, DND_FILES
except Exception:
    TkinterDnD = None
    DND_FILES = None

try:
    import winsound
except Exception:
    winsound = None

try:
    import pystray
    from PIL import Image as PILImage
except Exception:
    pystray = None
    PILImage = None

# ---- V4.6.7 已交付逻辑 / 资源模块（同目录，打包后位于 _MEIPASS 根） ----
sys.path.insert(0, str(Path(__file__).parent))
try:
    import flat_widgets
    import file_categories
    import time_service
    import single_instance
    import system_info
    import avatar_library
    import app_icon
    import system_notify
except Exception:  # pragma: no cover - 模块缺失时退化为内置最小桩，避免 import 崩溃
    flat_widgets = None
    file_categories = None
    time_service = None
    single_instance = None
    system_info = None
    avatar_library = None
    app_icon = None
    system_notify = None

# ----------------------------- 常量与主题 Token -----------------------------

DISCOVERY_PORT = 39876
HTTP_BASE_PORT = 8765
HEARTBEAT_INTERVAL = 2.0
PEER_TIMEOUT = 10.0
BROADCAST_ADDR = "255.255.255.255"
APP_SHORT = "JDrop"
APP_NAME = "JDrop（原局域网传输助手）"
APP_VERSION = "V4.7.3"
COPYRIGHT = "Copyright © 2026 小囧同学"
NOTIFY_TTL_MS = 4500

CHUNK_SIZE = 2 * 1024 * 1024          # 2 MiB 分块
MAX_CONCURRENT_TARGETS = 2            # 接收人维度并发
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
PRIMARY = "#3370FF"
PRIMARY_DARK = "#2B5BD0"
TEXT = "#172033"
MUTED = "#64748B"
BORDER = "#D3DCE9"
SUCCESS = "#15803D"
WARNING = "#B45309"
DANGER = "#DC2626"
SOFT_BG = "#EAF0FE"
INPUT_BG = "#F8FAFC"

# ---- 主题色板（规范 3.1：浅色默认；深色背景 #10141C；主色保持 #3370FF）----
import ui_theme
from ui_components import Surface, adaptive_scrollbar
import ui_icons
from ui_theme import LIGHT_PALETTE, DARK_PALETTE
from ui_components import AppShell, ProgressStrip, scroll_at_pointer, search_input, FlatListBox, FlatCheckRow, FlatNavButton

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

# ----------------------------- 更新日志（关于页展示） -----------------------------
# 按版本倒序；每项 (版本, 日期, [条目...])。内容为本产品真实开发历程摘要。
CHANGELOG: list = [
    ("V4.7.3", "2026-12-01", [
        "头像完全重绘：15 个动物形象（中文命名）× 6 套可选配色（自然本色 / 奶油橘 / 樱花粉 / 薄荷蓝 / 香芋紫 / 柠檬黄），扁平萌系矢量风格；删除瞳色选择，改为带实时预览的中文头像 / 配色选择器。",
        "通信页可见文件传输：发送与接收均生成文件气泡卡片（图标 / 文件名 / 大小 / 进度条 / 状态），点击打开文件或目录；会话列表预览显示「[文件] 文件名」。",
        "修复：文件页历史页签内容超出视口时卡片被压缩为 0 高度导致「记录不显示」；滚动容器改最小尺寸约束，恢复纵向滚动。",
        "修复：好友栏出现横向滚动条；禁止横滚，行宽自适应，时间与未读徽标任何窗宽下完整可见。",
        "修复：多选群发无勾选标记；行首新增圆形勾选态，选中行主色底。",
        "修复：系统通知点击无法打开文件；通知携带文件 / 目录路径，点击直达；IPC 唤醒与通知回调改线程安全投递（修复后台线程调 QTimer 失效）。",
        "修复：退出时 toast 定时器操作已销毁对象抛 RuntimeError（打包版弹未处理异常框）。",
        "修复：手动连接探测不存在的 /api/ping 接口导致永远失败；改回 TCP 连接探测。",
        "本机信息全中文化：操作系统 / 系统版本 / 架构 / 处理器 / 内存（GB 格式化）/ 已运行时长（天 / 小时 / 分钟）。",
        "SpinBox 步进按钮与下拉弹窗统一圆角扁平风，融入整体 UI；单选指示器改主色圆环。",
        "补齐：已接收历史未读圆点 + 已读按钮；设备备注编辑入口；虚拟网卡纳入发现开关；失败消息右键重试。",
        "性能：头像渲染缓存；会话列表与气泡增量更新，消除每 2 秒全量重建的闪烁与滚动跳回。",
        "说明：本版仅发行 Windows 包，macOS 封装顺延；后端协议 / 传输 / 安全护栏零改动。",
    ]),
    ("V4.7.2", "2026-12-01", [
        "界面完全重构：弃用 Tkinter，改用 PySide6（Qt）重写整个 UI 层；发现 / 传输 / 消息 / 配额 / 单实例等后端协议零改动复用。",
        "全新设计语言：扁平 + 轻玻璃，统一色板 / 圆角 / 间距 / 字号令牌；左侧图标导航导轨 + 通信 / 文件 / 设置三页；浅色 / 深色 / 跟随系统三主题一键切换。",
        "通信页：会话列表（头像 + 预览 + 时间 + 未读徽标）、圆角气泡、多选群发、表情面板、文件 / 文件夹拖拽发送、接收审批横幅、右键撤回 / 复制。",
        "文件页：胶囊分段页签（正在传输 / 已接收 / 已发送 / 失败任务），进度卡片支持暂停 / 继续 / 取消 / 重试，历史一键打开 / 目录 / 复制路径。",
        "设置页：个人资料 / 接收与传输 / 局域网设备 / 本机信息 / 网络诊断与修复 / 消息与通知 / 外观与常规 / 关于软件 八分组。",
        "全新 Logo「双气泡 · J」：白色圆角底 + 亮蓝 / 深蓝两个咬合对话气泡 + 白色 J 笔画，全套图标 / 托盘三态重绘，16px 仍清晰。",
        "说明：本版仅发行 Windows 包，macOS 封装与真机验证顺延至后续版本。",
    ]),
    ("V4.7.1", "2026-12-01", [
        "修复：EXE 文件版本 / 产品版本仍显示 4.6.8.0，现统一为 4.7.1.0；原始文件名与实际文件名一致。",
        "修复：更名后进程识别过宽，路径含「JDrop」的第三方程序可能被误判并结束；现收紧为专属命名形态。",
        "安全：断点续传文件标识加白名单校验，杜绝越目录写入与误删；临时文件清理限定共享目录内。",
        "安全：四处 JSON 接口统一 256 KB 请求体上限，超大请求不再占用接收线程。",
        "安全：新增单文件接收上限护栏（默认 20 GB，可调），开放模式不再可能写满磁盘。",
        "安全：设备 / 发送者显示名长度上限 32 字，超长名称不再撑爆会话列表。",
        "流畅：窗口拖动时圆角面板改为按帧合并渲染，不再逐像素重绘；进度条位图缓存量化，减少全窗口重绘。",
        "兼容：macOS 可执行文件更名为 JDrop，活动监视器不再显示旧名。",
    ]),
    ("V4.7", "2026-11-30", [
        "全新品牌名「JDrop（原局域网传输助手）」：统一 WiFi（局域网）下任何两台设备自由沟通与传输文件；界面 / 关于 / 窗口标题 / 安装包 / 系统通知 全局统一。",
        "修复：主窗口顶部白边（header 与内容区之间的浅色空隙）。",
        "优化：全部按钮 / 导航瓦片 / 气泡圆角抗锯齿，消除「狗牙」。",
        "优化：Windows 任务栏图标清晰度（多尺寸 ICO + 高分辨率渲染）。",
    ]),
    ("V4.6.11", "2026-11-30", [
        "系统通知点击直达对应会话：Windows toast 经 jdrop:// 协议 + 本地 IPC 转发；macOS 原生通知中心点击回调直接打开会话。",
        "修复 macOS 对话气泡边框不直：圆角面板改密采样折线圆角（smooth=False），直边不再被样条拉弯。",
        "应用图标与 Logo 整体重设计：渐变蓝圆角底 + 白色传送气泡 + 囧脸负空间，全尺寸矢量渲染。",
    ]),
    ("V4.6.10", "2026-11-30", [
        "通知：改用 Windows / macOS 系统级通知，长停留、连续消息平滑合并过渡，点击唤醒主窗口",
        "图标：全新「囧脸循环箭头」标识（方案 B），程序化矢量渲染，16px 起全尺寸清晰",
        "修复：任务栏快速点击最小化/恢复时的黑色加载块（窗口类背景刷换浅色）",
        "修复：会话概率性沉底、需上滑很久才见记录（切换后重算滚动区并钳制，新增回到底部钮）",
        "修复：顶栏与原生标题栏重复显示软件名（顶栏去重，名称交由系统标题栏）",
        "修复：更新日志排版（版本标题 + 当前徽标 + 悬挂缩进 + 版本分隔）",
        "性能：成员/消息搜索 150ms 防抖，减少输入时高频重绘",
        "兼容：启动写入 install.json，为 V5 安装版覆盖安装铺路；标识跨版本冻结",
        "兼容：旧版强杀扩展至 V1.0→最新（产品专属文件名兜底 + 安装目录布局识别）",
    ]),
    ("V4.6.9", "2026-11-30", [
        "聊天：切换会话改用视图缓存池，不再销毁重建，保留各会话滚动位置",
        "聊天：输入框 emoji 可整颗删除（Backspace / Delete / Ctrl+Backspace / 方向键），点击可正常聚焦",
        "聊天：emoji 选择器扩容至 700+，新增分类页签、中文搜索、最近使用、6 档肤色",
        "对话卡片：已接收 / 已发送文件可直接「打开文件」「打开所在文件夹」",
        "界面：系统级图标全量重绘（24 网格 2px 圆头线性，8× 超采样）",
        "界面：内置头像库 24 款全部重绘（渐变底托、扁平五官、腮红高光，深浅主题适配）",
        "界面：Mac 左侧导航按钮去框线（Canvas 自绘瓦片），Win / Mac 导航样式统一",
        "界面：整体 UI 打磨（间距 / 圆角 / 字阶 / 状态态 / 深色对比度）",
        "性能：事件轮询自适应——活跃传输 200ms，空闲逐步回退 800ms，降低空闲 CPU",
    ]),
    ("V4.6.8", "2026-11-30", [
        "软件更名为「JDrop（原局域网传输助手）」，过渡期保留原名便于识别，后续将去掉括号；内部数据目录与设备身份不变，老数据原样可用。",
        "界面统一极简扁平：去除玻璃、渐变与阴影，按钮收敛为实色/浅灰/文字三种，虚线焦点框改细实线，附件待发送区由立体列表改为扁平行。",
        "Windows 与 macOS 各用一套设计语言：Windows 主色 #3370FF、圆角 6；macOS 系统蓝、圆角 8、原生灰阶与侧栏，贴合各自系统而非照搬。",
        "macOS 原生交互：Command+Q 退出、Command+W 关闭窗口、Command+, 打开设置。",
        "修复同一文件发给多人时切页签崩溃：彻底移除冗余隐藏表格，任务行改用「任务:文件」复合键，卡片不再因键冲突丢失。",
        "切换提速：仅刷新当前可见页，任务行与聊天气泡按内容签名增量更新，时间线惰性重排，页切换更顺滑。",
        "聊天自动定位到最新消息；上翻查看历史时不被新消息打断；空会话提示置顶，不再留大片空白。",
        "会话与成员卡显示对方助手版本，旧版本报文无该字段时标注「旧版本」。",
        "新增网络自检面板：逐项检测发现端口、HTTP 服务、防火墙与共享设置，给出结论并可一键修复、复检、导出诊断报告。",
        "一键防火墙：Windows 经一次 UAC 提权写入入站规则（UDP 发现端口 + TCP 服务端口 + 程序规则）；macOS 在应用防火墙开启时加入允许列表，并引导开启本地网络权限。",
        "启动时直接强制退出旧版本进程，零弹窗确认；同版本仍走单实例唤醒。",
        "仅交付 Windows x64 与 macOS Apple Silicon（arm64）两个版本。",
    ]),
    ("V4.6.7", "2026-11-30", [
        "稳定性专项加固版，不新增功能。",
        "新增全局异常兜底：主线程、后台线程、界面回调的未捕获异常统一写入本地 crash.log，不再静默消失。",
        "设备发现监听支持自动重连：端口被占用或网络抖动后退避重试，拔网线、休眠唤醒、切换网卡后可自行恢复，无需重启软件。",
        "广播、消息投递和 HTTP 服务三大后台循环加守护：单次异常只记录并继续，线程不再意外退出。",
        "修复界面心跳链可能中断的隐患：进度刷新、通知、消息轮询在异常后自动续跑，避免“看起来卡死”。",
        "HTTP 单请求异常统一返回 500 并记录，后续请求继续处理。",
        "回传授权决定、撤回、已读回执失败时写入日志，便于定位状态不一致。",
        "退出时等待发现线程回收，最多 3 秒，确保端口释放，下次启动不冲突。",
        "新增稳定性专项自动化测试 8 项（线程自愈、循环存活、HTTP 容错、心跳链、崩溃日志等）。",
    ]),
    ("V4.6.6", "2026-11-29", [
        "修复跨机发送失败：开启分类归档时接收端调用不存在的 classify_name 导致连接中断，已更正为 classify。",
        "Mac 打包改为原生运行时组装：zig 交叉编译启动器加原生 Python 3.13 运行时，在 Windows 上即可产出 arm64 与 x86_64 两种架构分发包。",
        "Mac 规避 macOS 27 beta 与 Tk 的三处原生崩溃：禁用全局菜单栏改自绘菜单条、Mac 下禁用托盘、全局扁平化 relief。",
        "Mac 与 Windows 版本号统一，便于同步迭代。",
    ]),
    ("V4.6.5", "2026-11-28", [
        "设置页个人资料分组重构，硬件与磁盘信息实时读取。",
        "修复 Mac 下 pystray 后台线程操作 NSStatusItem 导致的 EXC_BREAKPOINT 崩溃。",
        "消息中心彩色 Emoji、头像与导航细节优化。",
    ]),
    ("V4.6.4", "2026-11-27", [
        "传输中心三页签：进行中、已接收、已发送，默认进入传输页。",
        "IP 合并去重、设备备注保存与清除。",
        "批量会话与群发草稿。",
    ]),
    ("V4.6.2", "2026-11-25", [
        "网络诊断页数据真实化：UDP 真实收包、TCP 真实监听、实时硬件与磁盘。",
        "网络修复向导与诊断报告。",
    ]),
    ("V4.6.0", "2026-11-23", [
        "批量发送稳定性：失败接收人单独重试、消息 ID 稳定、持久化失败回滚。",
        "接收中心与历史记录按来源设备归档。",
    ]),
    ("V4.5.1", "2026-11-21", [
        "修复上传（upload）环节发送崩溃。",
        "Windows 单文件 exe 重新打包交付。",
    ]),
    ("V4.2.x", "2026-11-15", [
        "Apple Liquid Glass 风格玻璃化界面，提供标准、轻量、纯色三档并支持性能降级。",
        "共享玻璃组件库，统一按钮、开关、输入框、菜单和进度条的视觉。",
        "零人工信任：移除配对码、好友、信任名单门槛，保留 DPAPI 持久密钥、TOFU 公钥、授权和路径校验。",
        "设备按持久 ID 去重，增量渲染无闪烁，整卡选择。",
        "内置 24 款矢量头像 + 8 种虹膜色（不开放本地上传）。",
        "跨版本单实例互斥与旧实例核验清理。",
        "本地时间修复：上午误显示“下午好”，改用本地时区。",
        "统一 NavItem 导航、任务栏高清多尺寸图标。",
    ]),
    ("V4.1", "2026-11-08", [
        "接收权限重构为唯一有效的三态：开放接收、可接受询问、有条件接收。",
        "有条件接收：自然日累计容量（十进制）、默认阈值 5GB、在途原子预留、手动重置、跨日与重启持久化。",
        "明确移除锁定与完全拒收模式。",
    ]),
    ("V4.0", "2026-11-02", [
        "三栏工作台界面：左侧导航、中部主区、右侧成员栏。",
        "流式分块传输引擎：.part 临时文件、原子改名、实时进度、速度与剩余时间、任务状态机。",
        "团队消息中心：纯文本 + Unicode Emoji，支持单聊、群发、建群。",
    ]),
    ("V3.5", "2026-10-20", [
        "临时网页共享、历史记录、托盘常驻。",
    ]),
    ("V3.4", "2026-10-12", [
        "Bug 修复与稳定性改进，重新打包。",
    ]),
    ("V3.3", "2026-09-28", [
        "横向布局重构。",
        "首次提供 Mac 版本。",
        "版权信息「© 小囧同学」写入界面、关于与可执行文件。",
    ]),
    ("V3.2", "2026-09-15", [
        "文件夹传输、断点续传、SHA256 完整性校验。",
    ]),
    ("V3.0", "2026-09-01", [
        "设备发现与手动 IP 直连，支持单人和多人发送。",
        "修订：滚动适配、刷新、IP 备注。",
    ]),
    ("V1.0 → V2.x", "2026-08", [
        "V1.0：单文件 Python 程序，UDP 广播发现 + HTTP 局域网直传，打包为单 exe。",
        "V2.x：拖拽发送、桌面通知、文件撤回。",
    ]),
]


# ----------------------------- JSON 与原子写 -----------------------------

def load_json(path: Path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json_atomic(path: Path, data) -> bool:
    """原子写：先落临时文件再 os.replace，避免中断损坏台账。"""
    try:
        tmp = path.with_suffix(path.suffix + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
        return True
    except Exception:
        return False


# ----------------------------- 配置（契约第 3 节） -----------------------------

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
        if not avatar_library.is_valid_avatar(avatar_id):
            avatar_id = avatar_library.DEFAULT_AVATAR_ID
        if not avatar_library.is_valid_eye_color(eye_color_id):
            eye_color_id = avatar_library.DEFAULT_EYE_COLOR_ID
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
        "avatar_id": avatar_id,
        "eye_color_id": eye_color_id,
        "profile_revision": int(raw.get("profile_revision", 0) or 0),
        # 可选分类归档（默认关闭，保持 V4.1 接收路径）
        "archive_by_category": _bool(raw.get("archive_by_category"), False),
        # 减少动态效果
        "reduced_motion": _bool(raw.get("reduced_motion"), False),
    }
    if not cfg["device_id"]:
        cfg["device_id"] = uuid.uuid4().hex[:12]
        save_config(cfg)
    return cfg


def save_config(cfg: dict) -> bool:
    return save_json_atomic(CONFIG_PATH, cfg)


# ----------------------------- 网络与大小工具 -----------------------------

def get_local_ips() -> list:
    ips = set()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        ips.add(s.getsockname()[0])
    except Exception:
        pass
    finally:
        s.close()
    try:
        for info in socket.gethostbyname_ex(socket.gethostname())[2]:
            if info and not info.startswith("127."):
                ips.add(info)
    except Exception:
        pass
    return sorted(ips)


def get_default_ip() -> str:
    ips = get_local_ips()
    return ips[0] if ips else "127.0.0.1"


def human_size(n) -> str:
    try:
        n = float(n)
    except Exception:
        return "-"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def now_str() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime())


def _trace(msg: str):
    """打包启动诊断：分阶段写启动日志（不阻塞主线程，失败静默）。"""
    try:
        with open(user_data.data_dir() / "startup_trace.log", "a", encoding="utf-8") as f:
            f.write(f"{now_str()} {msg}\n")
    except Exception:
        pass


# ----------------------------- V4.6.7 全局异常兜底 -----------------------------

_crash_log_lock = threading.Lock()
_crash_log_count = 0


def log_crash(kind: str, exc: BaseException, where: str = "") -> None:
    """把未捕获异常完整写入 crash.log（带节流与轮转，纯本地，不上传）。

    kind: main / thread / tk ；where: 线程名或回调描述。
    """
    global _crash_log_count
    try:
        import traceback
        path = user_data.data_dir() / "crash.log"
        # 单文件超 1 MB 时轮转为 crash.old.log，只保留一份，避免长期运行占满磁盘
        try:
            if path.exists() and path.stat().st_size > 1_000_000:
                old = path.with_name("crash.old.log")
                old.unlink(missing_ok=True)
                path.rename(old)
        except OSError:
            pass
        with _crash_log_lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write(f"\n===== {now_str()} [{kind}] {where} =====\n")
                f.write("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)))
                _crash_log_count += 1
        try:
            network_tools.log.error("uncaught %s in %s: %s: %s",
                                    kind, where, type(exc).__name__, exc, exc_info=exc)
        except Exception:
            pass
    except Exception:
        # 兜底函数自身绝不抛出，避免递归崩溃
        pass


def install_exception_hooks(root=None) -> None:
    """安装全局异常钩子（V4.6.7）：

    - sys.excepthook：主线程未捕获异常
    - threading.excepthook：任何后台线程未捕获异常（此前后台线程会静默死亡且无记录）
    - Tk report_callback_exception：回调内异常只记录，不弹原生错误框、不杀界面
    """
    import traceback

    def _thread_hook(args):
        if args.exc_type is SystemExit or args.exc_type is KeyboardInterrupt:
            return
        name = getattr(args.thread, "name", "?") if args.thread else "?"
        log_crash("thread", args.exc_value or args.exc_type(), f"thread={name}")
        if args.exc_type is RuntimeError and "main thread is not in main loop" in str(args.exc_value):
            return

    def _sys_hook(tp, value, tb):
        if tp is SystemExit or tp is KeyboardInterrupt:
            return
        log_crash("main", value, f"thread={threading.current_thread().name}")
        try:
            sys.__excepthook__(tp, value, tb)
        except Exception:
            pass

    try:
        threading.excepthook = _thread_hook
    except Exception:
        pass
    try:
        sys.excepthook = _sys_hook
    except Exception:
        pass
    if root is not None:
        def _tk_hook(exc, val, tbk):
            log_crash("tk", val, "tk-callback")
            try:
                network_tools.log.warning("tk callback error: %s", "".join(
                    traceback.format_exception(exc, val, tbk)[-3:]))
            except Exception:
                pass
        try:
            root.report_callback_exception = _tk_hook
        except Exception:
            pass
    _trace("exception hooks installed")


def enable_dpi_awareness():
    """在创建 Tk 窗口前声明 DPI 感知，避免高缩放下文字模糊。"""
    if sys.platform != "win32":
        return
    try:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


# ----------------------------- DPAPI 用户级密钥 + TOFU 指纹连续性 -----------------------------
# 规范 5A.2 / 10.2：持久设备密钥存 Windows 用户级安全存储；广播报文携带本机密钥指纹
# （仅 16 位指纹，不含密钥本体）。首次连接自动记录对端指纹（TOFU），后续比对连续性；
# 同一持久 ID 的指纹变化标记轮换、隔离旧会话并提示。
# 基线边界：网络身份连续性仅基于广播密钥指纹的 TOFU，无 PKI / 非对称签名认证，
# 不防御同网段中间人（MITM）；HMAC 不用于网络挑战，公司可信证书为后续增强。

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


def get_device_secret() -> bytes:
    """读取（或首次生成）本机持久设备密钥；落盘经 DPAPI 用户级加密。"""
    data = load_identity()
    secret = _dpapi_decrypt(data.get("secret", ""))
    if not secret or len(secret) != 32:
        secret = secrets.token_bytes(32)
        data["secret"] = _dpapi_encrypt(secret)
        data["created"] = now_str()
        save_json_atomic(IDENTITY_PATH, data)
    return secret


def device_fingerprint() -> str:
    """本机指纹（对外广播最小身份位，不含密钥本体）。"""
    return hashlib.sha256(get_device_secret()).hexdigest()[:16]


def verify_peer_key(peer_id: str, peer_fp: str) -> tuple[bool, str]:
    """
    TOFU 校验：首次连接记录指纹；后续一致性校验；指纹变化标记轮换并隔离旧会话。
    返回 (ok, status)，status ∈ tofu_new / ok / rotated。
    """
    if not peer_id or not peer_fp:
        return False, "bad"
    data = load_identity()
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
            save_json_atomic(IDENTITY_PATH, data)
        return True, "ok"
    # 指纹变化：不静默继承旧身份；标记轮换，旧会话隔离，提示用户
    entry["mismatch"] = True
    entry["last_fp"] = entry.get("fp")
    entry["fp"] = peer_fp
    entry["rotated_at"] = now_str()
    save_json_atomic(IDENTITY_PATH, data)
    return False, "rotated"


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


# ----------------------------- UDP 设备发现（契约第 4 节） -----------------------------

class DiscoveryService:
    def __init__(self, device_id: str, host_name: str, http_port: int,
                 mode: str = POLICY_OPEN):
        self.device_id = device_id
        self.host_name = host_name
        self.http_port = http_port
        self.mode = mode if mode in POLICY_MODES else POLICY_OPEN
        self.peers = {}          # key = device_id 或 manual:<ip>
        self._lock = threading.Lock()
        self._running = True
        self._profile: dict = {}
        self.listen_error = ""
        self.broadcast_error = ""
        self.broadcast_generation = 0
        self._announce_now = threading.Event()
        self._refresh_interfaces = threading.Event()
        self.interfaces = ()
        self.interface_error = ""
        self.listen_ready = False
        self.reply_peers = {}
        self.announcements_received = 0
        self.include_virtual = False

    def update_policy(self, mode: str):
        self.mode = mode if mode in POLICY_MODES else POLICY_OPEN

    def set_profile(self, profile: dict):
        """同步自身头像资料（仅白名单 avatar_id / eye_color_id / profile_revision）。"""
        self._profile = profile or {}

    def payload(self) -> bytes:
        data = {
            "type": "announce",
            "id": self.device_id,
            "name": self.host_name,
            "port": self.http_port,
            "version": APP_VERSION,
            "group_chat": 1,
            "mode": self.mode,
            # 旧字段兼容位（V4.0.x 解析），仅作读取辅助
            "locked": False,
            "ask": self.mode == POLICY_ASK,
            # 头像资料白名单字段；不含图片、路径或凭据
            "avatar_id": self._profile.get("avatar_id", ""),
            "eye_color_id": self._profile.get("eye_color_id", ""),
            "profile_revision": int(self._profile.get("profile_revision", 0) or 0),
            # 本机密钥指纹（16 位，不含密钥本体）；旧版 V4.0/V4.1 不携带该字段
            "fp": device_fingerprint(),
        }
        return json.dumps(data, ensure_ascii=False).encode("utf-8")

    def _peer_from_message(self, msg: dict, addr: tuple):
        """解析发现报文为成员卡片；本机回环 / 自身报文返回 None。

        TOFU 优先使用报文携带的真实密钥指纹 fp；不发 fp 的 V4.0/V4.1 旧版
        回退 ID 派生指纹并标记 fp_legacy。
        """
        pid = str(msg.get("id", ""))
        if pid and pid == self.device_id:
            return None
        if not pid and addr[0] in set(get_local_ips()):
            return None
        port = int(msg.get("port", HTTP_BASE_PORT))
        if not 1 <= port <= 65535 or len(pid) > 128:
            return None
        key = (pid, addr[0], port) if pid else f"manual:{addr[0]}"
        peer = {
            "id": pid or key,
            "name": str(msg.get("name", "未知设备")),
            "ip": addr[0],
            "port": int(msg.get("port", HTTP_BASE_PORT)),
            "group_chat": msg.get("group_chat") == 1,
            "mode": str(msg.get("mode")
                        or (POLICY_ASK if msg.get("ask") else POLICY_OPEN)),
            "locked": False,
            "ask": bool(msg.get("ask", False)),
            "avatar_id": str(msg.get("avatar_id", "") or ""),
            "eye_color_id": str(msg.get("eye_color_id", "") or ""),
            "profile_revision": int(msg.get("profile_revision", 0) or 0),
            # V4.6.8（E）：对方助手版本；V4.0/V4.1 旧版报文不带该字段
            "version": str(msg.get("version", "") or ""),
            "fp": "",
            "fp_legacy": False,
            "isolated": False,
            "last": time.time(),
            "manual": False,
        }
        try:
            raw_fp = str(msg.get("fp", "") or "")
            if raw_fp:
                peer["fp"] = raw_fp
                peer["fp_legacy"] = False
                tofu_fp = raw_fp
            else:
                tofu_fp = hashlib.sha256(str(pid or key).encode("utf-8")).hexdigest()[:16]
                peer["fp"] = tofu_fp
                peer["fp_legacy"] = True
            _ok, _status = verify_peer_key(str(pid or key), tofu_fp)
            peer["tofu"] = _status
            peer["isolated"] = (_status == "rotated")
        except Exception:
            peer["tofu"] = "unknown"
        peer["key"] = key
        return peer

    def _listen_loop(self):
        """UDP 发现监听（V4.6.7 稳定性加固）。

        - bind 失败或运行中 socket 异常后不再退出线程，改为指数退避自动重连
          （1→2→4→8→8…秒），网络抖动 / 休眠唤醒 / 网卡切换后可自行恢复。
        - 单条报文解析异常只丢弃该报文，不影响监听。
        """
        backoff = 1.0
        while self._running:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            if IS_WINDOWS and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                try:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
                except OSError:
                    pass
            try:
                sock.bind(("", DISCOVERY_PORT))
                self.listen_error = ""
                self.listen_ready = True
                backoff = 1.0
                network_tools.log.info("UDP listen OK port=%s", DISCOVERY_PORT)
            except OSError as error:
                self.listen_error = str(error)
                self.listen_ready = False
                network_tools.log.error("UDP bind failed port=%s error=%s", DISCOVERY_PORT, error)
                sock.close()
                if not self._running:
                    return
                self._refresh_interfaces.wait(backoff)
                backoff = min(backoff * 2, 8.0)
                continue
            sock.settimeout(1.0)
            try:
                self._listen_serve(sock)
            finally:
                self.listen_ready = False
                try:
                    sock.close()
                except OSError:
                    pass
            if not self._running:
                return
            # socket 异常退出：退避后重建 socket 继续监听
            self._refresh_interfaces.wait(backoff)
            backoff = min(backoff * 2, 8.0)

    def _listen_serve(self, sock):
        while self._running:
            try:
                data, addr = sock.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError as error:
                self.listen_error = str(error)
                network_tools.log.warning("UDP recv error, will rebind: %s", error)
                return
            try:
                msg = json.loads(data.decode("utf-8"))
                if msg.get("type") != "announce":
                    continue
                peer = self._peer_from_message(msg, addr)
                if peer is None:
                    continue
                key = peer["key"]
                with self._lock:
                    old = self.peers.get(key, {})
                    peer["manual"] = old.get("manual", False)
                    self.peers[key] = peer
                self.announcements_received += 1
                if not old:
                    network_tools.log.info("UDP new endpoint %s:%s", peer["ip"], peer["port"])
                previous = self.reply_peers.get(key, 0)
                now = time.monotonic()
                if not msg.get("reply") and (not old or msg.get("probe")) and now - previous >= 2:
                    self.reply_peers[key] = now
                    try:
                        answer = json.loads(self.payload())
                        answer["reply"] = True
                        sock.sendto(json.dumps(answer).encode("utf-8"), (addr[0], DISCOVERY_PORT))
                    except OSError as error:
                        network_tools.log.warning("UDP reply failed: %s", error)
            except Exception as error:
                network_tools.log.warning("UDP packet dropped: %s", error)

    def _broadcast_loop(self):
        """UDP 广播循环（V4.6.7 加固）：单轮任何意外异常只记录并继续，线程永不退出。"""
        state = {"next_enumeration": 0, "targets": ()}
        while self._running:
            try:
                self._broadcast_round(state)
            except Exception as error:
                network_tools.log.warning("broadcast round failed: %s", error, exc_info=True)
            try:
                self._announce_now.wait(HEARTBEAT_INTERVAL)
                self._announce_now.clear()
            except Exception:
                pass

    def _broadcast_round(self, state):
        requested = self._refresh_interfaces.is_set()
        if requested or time.monotonic() >= state["next_enumeration"]:
            self._refresh_interfaces.clear()
            try:
                cards = tuple(network_tools.query_interfaces(self.include_virtual))
                if cards != self.interfaces or requested:
                    for card in cards:
                        network_tools.log.info("interface %s: %s/%s broadcast=%s profile=%s",
                                               card.get("Index"), card["IP"], card["Prefix"],
                                               card["Broadcast"], card.get("Profile"))
                self.interfaces = cards
                self.interface_error = ""
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                self.interface_error = str(error)
                network_tools.log.warning("interface enumeration: %s", error)
            state["targets"] = tuple((card["IP"], card["Broadcast"]) for card in self.interfaces)
            state["next_enumeration"] = time.monotonic() + 20
        targets = state["targets"]
        if not targets and self.interface_error:
            targets = tuple((ip, BROADCAST_ADDR) for ip in get_local_ips())
        data = json.loads(self.payload())
        if requested:
            data["probe"] = True
        payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
        sent = False
        errors = []
        for address, broadcast in targets:
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                    sock.bind((address, 0))
                    sock.sendto(payload, (broadcast, DISCOVERY_PORT))
                sent = True
                if requested or not self.broadcast_generation:
                    network_tools.log.info("UDP send OK %s -> %s:%s", address, broadcast, DISCOVERY_PORT)
            except OSError as error:
                errors.append(str(error))
        self.broadcast_error = "" if sent else (errors[-1] if errors else "无可用 IPv4 广播接口")
        if self.broadcast_error:
            network_tools.log.warning("UDP send failed: %s", self.broadcast_error)
        self.broadcast_generation += 1

    def refresh_now(self):
        self._refresh_interfaces.set()
        self._announce_now.set()

    def add_manual(self, ip: str, port: int):
        key = f"manual:{ip}"
        with self._lock:
            self.peers[key] = {
                "id": key, "name": "手动直连", "ip": ip, "port": port,
                "locked": False, "ask": False, "last": time.time(),
                "manual": True, "version": "",
            }

    def start(self):
        self._running = True
        self._threads = [threading.Thread(target=worker, daemon=True)
                         for worker in (self._listen_loop, self._broadcast_loop)]
        for thread in self._threads:
            thread.start()

    def stop(self):
        self._running = False
        # 同时唤醒两个等待点，避免重连退避期间退出最多卡 8 秒
        self._announce_now.set()
        self._refresh_interfaces.set()

    def join(self, timeout: float = 3.0) -> bool:
        """等待发现线程退出（V4.6.7）：返回是否全部退出，供退出流程释放端口。"""
        ok = True
        for thread in getattr(self, "_threads", ()):
            if thread is threading.current_thread():
                continue
            thread.join(timeout=timeout)
            if thread.is_alive():
                ok = False
        return ok

    def restart(self):
        self.stop()
        for thread in getattr(self, "_threads", ()):
            thread.join(timeout=8)
            if thread.is_alive():
                raise RuntimeError("发现线程尚未释放，暂未重新绑定")
        self._refresh_interfaces.set()
        self.start()

    def snapshot(self) -> list:
        now = time.time()
        with self._lock:
            dead = [k for k, p in self.peers.items() if now - p["last"] > PEER_TIMEOUT]
            for k in dead:
                self.peers.pop(k, None)
                self.reply_peers.pop(k, None)
            return [dict(p) for p in self.peers.values()]

    def snapshot_groups(self) -> list:
        """按稳定身份归并设备端点，隐藏同 IP 的手工地址别名。"""
        peers = self.snapshot()
        groups: dict[str, list] = {}
        for p in peers:
            groups.setdefault(p["id"], []).append(p)
        announced_ips = {p["ip"] for p in peers if not p["id"].startswith("manual:")}
        result = []
        for endpoints in groups.values():
            rep = max(endpoints, key=lambda peer: peer["last"])
            if rep["id"].startswith("manual:") and rep["ip"] in announced_ips:
                continue
            eps = endpoints
            online = any(time.time() - e.get("last", 0) <= PEER_TIMEOUT for e in eps)
            result.append({
                # 主键取代表端点 ID（兼容既有按身份增量渲染）；group_id 记录合并组
                "id": rep["id"],
                "group_id": rep["id"],
                "ip": rep["ip"],
                "name": rep.get("name", "未知设备"),
                "port": rep.get("port", HTTP_BASE_PORT),
                "mode": rep.get("mode", POLICY_OPEN),
                "locked": False,
                "ask": bool(rep.get("ask", False)),
                "avatar_id": rep.get("avatar_id", ""),
                "eye_color_id": rep.get("eye_color_id", ""),
                "profile_revision": rep.get("profile_revision", 0),
                "last": rep.get("last", 0),
                "online": online,
                "manual": any(e.get("manual", False) for e in eps),
                "endpoints": [dict(e) for e in eps],
                "endpoint_count": len(eps),
            })
        result.sort(key=lambda g: (not g["online"], g["name"], g["ip"]))
        return result

    def get_group(self, group_id: str):
        for g in self.snapshot_groups():
            if g["group_id"] == group_id or g["id"] == group_id:
                return g
        return None

    def resolve_target(self, target_id: str):
        """发送任务和已有会话始终按已选设备身份解析。"""
        return self.get_peer(target_id)

    def get_peer(self, pid: str):
        candidates = [peer for peer in self.snapshot() if peer["id"] == pid]
        return max(candidates, key=lambda peer: peer["last"], default=None)


# ----------------------------- 授权 Grant / 申请 Request / 策略 -----------------------------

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


# ----------------------------- 三态策略 / 当日累计配额（规范 2.1–2.4） -----------------------------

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

    def reserve(self, rid: str, nbytes: int) -> tuple:
        """原子检查 + 预留。返回 (ok, code, msg, used_bytes)。
        仅条件模式按阈值拦截；开放/询问模式登记预留但不限当日容量。

        V4.7.1（V47-06）：所有模式统一加单文件绝对上限护栏，避免开放模式下
        局域网设备把接收方磁盘写满（此前只有满盘前一刻的磁盘剩余检查）。
        """
        nbytes = max(0, int(nbytes))
        limit = single_file_limit(self.cfg)
        if limit > 0 and nbytes > limit:
            return (False, "BAD_REQUEST",
                    f"单个文件超过接收上限（{limit / 1024 ** 3:.0f} GB）", 0)
        with self._lock:
            self._rollover()
            threshold = self.threshold_bytes()
            used = self.completed + sum(self.reserved.values())
            if self.cfg.get("receive_mode") == POLICY_CONDITIONAL:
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

    def reset_today(self):
        """手动重置当日累计，不清在途预留。"""
        with self._lock:
            self._rollover()
            self.completed = 0
            self._persist()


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
    entry = files.get(file_meta.get("name", ""))
    if not entry:
        return False, "文件不在授权清单内"
    if entry.get("size") != file_meta.get("size"):
        return False, "文件大小与授权清单不一致"
    if entry.get("sha256") != file_meta.get("sha256"):
        return False, "文件摘要与授权清单不一致"
    consumed = grant.get("consumed", [])
    if file_meta.get("name") in consumed:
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
        name = str(f.get("name", ""))
        size = int(f.get("size") or 0)
        files_map[name] = {"size": size, "sha256": f.get("sha256", "")}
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
    grants = load_grants()
    grants[grant_id] = grant
    save_grants(grants)
    return grant


def consume_grant_file(grant_id: str, name: str):
    grants = load_grants()
    g = grants.get(grant_id)
    if g:
        g.setdefault("consumed", [])
        if name not in g["consumed"]:
            g["consumed"].append(name)
        save_grants(grants)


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


# ----------------------------- 任务状态机（契约第 6 节） -----------------------------

# 中文状态标签冻结
STATUS_CHAIN = ["待发送", "等待接收", "排队", "传输中", "校验中", "已完成"]
STATUS_PAUSED = "已暂停"
STATUS_RECONNECT = "等待重连"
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
                                           STATUS_REFUSED, STATUS_RECALLED):
                    t["status"] = STATUS_FAILED
                    t["message"] = "程序重启，未完成"
                    for f in t.get("files", []):
                        if f.get("status") not in ("已完成",):
                            f["status"] = STATUS_FAILED
                    changed = True
            if changed:
                self._persist()

    def _persist(self):
        save_json_atomic(TASKS_PATH, self.tasks)

    def get(self, task_id: str):
        with self.lock:
            return self.tasks.get(task_id)

    def all_tasks(self) -> list:
        with self.lock:
            return list(self.tasks.values())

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
            t.update(kw)
            t["updated"] = now_str()
            self._persist()
        self.event_queue.put({"type": "task_update", "task_id": task_id})

    def set_file(self, task_id: str, file_id: str, **kw):
        with self.lock:
            t = self.tasks.get(task_id)
            if not t:
                return
            for f in t.get("files", []):
                if f.get("file_id") == file_id:
                    f.update(kw)
            t["updated"] = now_str()
            self._persist()
        self.event_queue.put({"type": "task_update", "task_id": task_id})

    def wait_request(self, task_id: str, timeout: float):
        ev = threading.Event()
        with self.lock:
            self._request_events[task_id] = ev
        ok = ev.wait(timeout=timeout)
        with self.lock:
            self._request_events.pop(task_id, None)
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
                t["request_state"] = state
                if grant_id:
                    t["grant_id"] = grant_id
                t["updated"] = now_str()
                self._persist()
        self.wake_request(task_id)
        self.event_queue.put({"type": "task_update", "task_id": task_id})

    def retry_task(self, task_id: str):
        with self.lock:
            t = self.tasks.get(task_id)
            if not t:
                return
            t["status"] = "排队"
            t["grant_id"] = ""
            t["request_state"] = "null"
            t["message"] = ""
            for f in t.get("files", []):
                f["done_bytes"] = 0
                f["status"] = "排队"
            t["updated"] = now_str()
            self._persist()


# ----------------------------- 拖放路径解析 -----------------------------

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
    for dirpath, dirnames, filenames in os.walk(root, followlinks=False):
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
                size = fp.stat().st_size
            except OSError:
                continue
            files.append({"rel": rel, "size": size, "sha256": sha256_file(fp)})
            if len(files) >= max_files:
                return {"dirs": dirs, "files": files}
    return {"dirs": dirs, "files": files}


def resume_offset(part_path: Path, meta: dict, size: int, sha: str,
                  task_id: str) -> int:
    """断点续传偏移：仅当元数据中的任务/大小/摘要与本次一致时，沿用已落盘偏移。"""
    if not part_path.exists() or not isinstance(meta, dict):
        return 0
    if (meta.get("size") == size and meta.get("sha256") == sha
            and meta.get("task_id") == task_id):
        try:
            return part_path.stat().st_size
        except OSError:
            return 0
    return 0


def make_handler(ctx):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def handle_one_request(self):
            """V4.6.7：单请求级兜底。任何未预期异常都回 500 并记录，不让 ThreadingHTTPServer
            的工作线程因 traceback 直接断连，保证后续请求继续被服务。"""
            try:
                super().handle_one_request()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                raise
            except Exception as error:
                log_crash("http", error, f"{self.command} {self.path}")
                try:
                    self._json(500, {"ok": False, "code": "INTERNAL",
                                     "msg": "服务端内部错误", "data": {}})
                except Exception:
                    pass

        def _share_dir(self) -> Path:
            return Path(ctx.cfg["share_dir"])

        def _safe_path(self, name: str):
            p = (self._share_dir() / Path(name).name).resolve()
            base = self._share_dir().resolve()
            if base not in p.parents and p != base:
                return None
            return p

        def _json(self, code: int, obj: dict):
            out = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(out)))
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                self.wfile.write(out)
            except Exception:
                pass

        def _respond_policy(self, code: int, msg: str):
            code_map = {"UNTRUSTED": 403, "LOCKED": 403, "NEED_CONFIRM": 409,
                        "GRANT_INVALID": 403, "BAD_REQUEST": 400,
                        "HASH_MISMATCH": 500, "RATE_LIMITED": 429,
                        "HASH_RECALL_WINDOW": 403, "INTERNAL": 500}
            self._json(code_map.get(code, 403),
                       {"ok": False, "code": code, "msg": msg, "data": {}})

        # ---------- GET ----------
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            share_on = bool(ctx.cfg.get("web_share_enabled", False))
            if parsed.path in ("/", "/index.html"):
                if not share_on:
                    body = ("<!doctype html><meta charset='utf-8'>"
                            "<h3>网页临时共享已关闭</h3>"
                            "<div>仅在明确开启并选定文件后，方可通过凭证访问。</div>")
                    body = body.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(body)))
                    self.send_header("Connection", "close")
                    self.end_headers()
                    try:
                        self.wfile.write(body)
                    except Exception:
                        pass
                    return
                body = build_index_html(ctx.cfg, ctx.host_name)
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Connection", "close")
                self.end_headers()
                try:
                    self.wfile.write(body)
                except Exception:
                    pass
                return
            if parsed.path == "/api/resume":
                self._handle_resume_query(parsed)
                return
            if parsed.path.startswith("/download/"):
                name = urllib.parse.unquote(parsed.path[len("/download/"):])
                token = urllib.parse.parse_qs(parsed.query).get("token", [""])[0]
                if not share_on or not verify_web_share(token, name):
                    self._json(403, {"ok": False, "code": "UNTRUSTED",
                                     "msg": "共享凭证无效或已过期/撤销", "data": {}})
                    return
                p = self._safe_path(name)
                if not p or not p.is_file():
                    self.send_error(404, "File Not Found")
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition",
                                 "attachment; filename*=UTF-8''" + urllib.parse.quote(p.name))
                self.send_header("Content-Length", str(p.stat().st_size))
                self.end_headers()
                with open(p, "rb") as f:
                    while True:
                        chunk = f.read(65536)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                return
            self.send_error(404)

        # ---------- POST ----------
        def do_POST(self):
            path = urllib.parse.urlparse(self.path).path
            if path == "/recall":
                self._handle_recall()
                return
            if path == "/api/recall/confirm":
                self._handle_recall_confirm()
                return
            if path == "/upload":
                self._handle_upload()
                return
            if path == "/api/request":
                self._handle_request()
                return
            if path == "/api/request/callback":
                self._handle_callback()
                return
            if path == "/api/folder-manifest":
                self._handle_folder_manifest()
                return

            # >>> MSG_ROUTES_BEGIN
            if path == "/api/message":
                self._handle_message()
                return
            if path == "/api/message/receipt":
                self._handle_message_receipt()
                return
            if path == "/api/message/recall":
                self._handle_message_recall()
                return
            # <<< MSG_ROUTES_END

            self.send_error(404)

        # ---------- /api/resume 断点续传偏移协商 ----------
        def _handle_resume_query(self, parsed):
            qs = urllib.parse.parse_qs(parsed.query)
            task_id = qs.get("task_id", [""])[0]
            file_id = qs.get("file_id", [""])[0]
            try:
                size = int(qs.get("size", ["0"])[0])
            except ValueError:
                size = 0
            sha = qs.get("sha", [""])[0].strip().lower()
            # V4.7.1（V47-04）：file_id 参与路径拼接，非法直接拒绝，杜绝 ../ 穿越
            if not is_valid_file_id(file_id):
                self._respond_policy("BAD_REQUEST", "文件标识非法")
                return
            share_dir = self._share_dir()
            part = share_dir / f". {file_id}.part"
            meta = share_dir / f". {file_id}.part.meta"
            offset = resume_offset(part, load_json(meta, {}), size, sha, task_id)
            self._json(200, {"ok": True, "code": "OK",
                             "data": {"offset": offset}})

        # ---------- /api/folder-manifest 文件夹清单（建空目录 + 校验相对路径） ----------
        def _handle_folder_manifest(self):
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "清单不是合法 JSON")
                return
            dirs = body.get("dirs", []) or []
            files = body.get("files", []) or []
            if not isinstance(dirs, list) or not isinstance(files, list):
                self._respond_policy("BAD_REQUEST", "清单结构不正确")
                return
            for d in dirs:
                dp, reason = self._resolve_rel_dir(str(d))
                if dp is None:
                    self._respond_policy("BAD_REQUEST", f"目录非法：{reason}")
                    return
            for f in files:
                rel = str(f.get("rel", ""))
                parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
                dp, reason = self._resolve_rel_dir(parent)
                if dp is None:
                    self._respond_policy("BAD_REQUEST", f"文件路径非法：{reason}")
                    return
            self._json(200, {"ok": True, "code": "OK", "msg": "目录清单已接收",
                             "data": {"dirs": len(dirs), "files": len(files)}})

        # ---------- /upload 流式接收 ----------
        def _handle_upload(self):
            headers = self.headers
            file_id = headers.get("X-File-Id", "") or str(uuid.uuid4())
            # V4.7.1（V47-04）：白名单校验，拒绝目录穿越字符
            if not is_valid_file_id(file_id):
                self._drain_body(int(headers.get("Content-Length", 0) or 0))
                self._respond_policy("BAD_REQUEST", "文件标识非法")
                return
            from_id = headers.get("X-From-Id", "")
            from_name = clamp_display_name(urllib.parse.unquote(headers.get("X-From", "同事")))
            task_id = headers.get("X-Task-Id", "")
            grant_id = headers.get("X-Grant-Id", "")
            fname = urllib.parse.unquote(headers.get("X-File-Name", "received.bin"))
            try:
                declared_size = int(headers.get("X-Size", "0") or "0")
            except ValueError:
                declared_size = 0
            declared_sha = headers.get("X-Sha256", "").strip().lower()

            file_meta = {"name": fname, "size": declared_size,
                         "sha256": declared_sha, "file_id": file_id}

            # 1. 文件名 / 路径安全校验（先于策略，拒绝越界与设备名）
            ok_name, safe_name, reason = sanitize_received_name(fname)
            if not ok_name:
                self._drain_body(int(headers.get("Content-Length", 0) or 0))
                self._respond_policy("BAD_REQUEST", reason)
                return
            fname = safe_name

            rel_raw = urllib.parse.unquote(headers.get("X-Rel-Path", "") or "")
            rel_parent = rel_raw.rsplit("/", 1)[0] if "/" in rel_raw else ""
            dest_dir, rel_reason = self._resolve_rel_dir(rel_parent)
            if dest_dir is None:
                self._drain_body(int(headers.get("Content-Length", 0) or 0))
                self._respond_policy("BAD_REQUEST", rel_reason)
                return
            # 可选分类归档：单文件按类型落子目录；文件夹清单保持原相对结构
            if ctx.cfg.get("archive_by_category") and not rel_parent \
                    and file_categories is not None:
                cat = file_categories.classify(fname)
                sub = file_categories.CATEGORY_NAMES.get(cat, "其他")
                dest_dir = dest_dir / sub
                dest_dir.mkdir(parents=True, exist_ok=True)

            # 2. 三态策略校验，先于读取 body
            quota = getattr(ctx, "quota", None)
            ok, code, msg = decide_policy(
                ctx.cfg, quota, from_id, task_id, file_meta, grant_id)
            if not ok:
                self._drain_body(declared_size)
                self._respond_policy(code, msg)
                return

            share_dir = self._share_dir()
            share_dir.mkdir(parents=True, exist_ok=True)

            part_path = share_dir / f". {file_id}.part"
            meta_path = share_dir / f". {file_id}.part.meta"

            # 断点续传：比对已存在 .part 的任务元数据（大小/摘要），一致则续传偏移
            resume_offset = 0
            h = hashlib.sha256()
            meta = {}
            if part_path.exists() and meta_path.exists():
                meta = load_json(meta_path, {})
                if (meta.get("size") == declared_size
                        and meta.get("sha256") == declared_sha
                        and meta.get("task_id") == task_id):
                    resume_offset = part_path.stat().st_size
                    with open(part_path, "rb") as rf:
                        while True:
                            c = rf.read(CHUNK_SIZE)
                            if not c:
                                break
                            h.update(c)

            length = int(headers.get("Content-Length", 0) or 0)
            expected_length = max(0, declared_size - resume_offset)
            if length != expected_length:
                self._drain_body(length)
                self._respond_policy("BAD_REQUEST",
                                     "Content-Length 与本次待发字节数不一致")
                return

            # 传输前磁盘空间检查（并发预留由配额层负责）
            try:
                free = shutil.disk_usage(share_dir).free
            except Exception:
                free = expected_length
            if expected_length > free:
                self._drain_body(length)
                self._respond_policy("INTERNAL", "磁盘空间不足，无法接收")
                return

            # 3. 原子检查 + 在途预留；条件模式超限在此拦截
            reserved = False
            if quota is not None:
                rok, rcode, rmsg, _ = quota.reserve(file_id, declared_size)
                if not rok:
                    self._drain_body(length)
                    self._respond_policy(rcode, rmsg)
                    return
                reserved = True

            view_key = uuid.uuid4().hex
            ctx.event_queue.put({"type":"incoming_start", "key":view_key, "task_id":task_id or file_id,
                                 "peer_id":from_id, "peer":from_name, "name":fname, "file_id":file_id,
                                 "size":declared_size, "offset":resume_offset})
            try:
                received = resume_offset
                last_push = 0.0
                started = time.monotonic()
                interrupted = False
                try:
                    with open(part_path, "ab" if resume_offset > 0 else "wb") as out:
                        while received < declared_size:
                            want = min(CHUNK_SIZE, declared_size - received)
                            chunk = self.rfile.read(want)
                            if not chunk:
                                break
                            out.write(chunk)
                            h.update(chunk)
                            received += len(chunk)
                            save_json_atomic(meta_path, {
                                "file_id": file_id, "task_id": task_id,
                                "from_id": from_id, "name": fname,
                                "size": declared_size, "sha256": declared_sha,
                                "offset": received, "updated": time.time()})
                            now = time.time()
                            if now - last_push >= 0.2:
                                last_push = now
                                ctx.event_queue.put({
                                    "type": "incoming_progress", "key": view_key,
                                    "speed": (received-resume_offset)/max(.001,time.monotonic()-started),
                                    "file_id": file_id, "done_bytes": received,
                                    "total_bytes": declared_size, "t": now})
                except Exception:
                    interrupted = True

                if interrupted:
                    # 异常中断：保留 .part 与元数据待续传；释放本次预留（续传时重新预留）
                    if reserved and quota is not None:
                        quota.release(file_id)
                    self._respond_policy("INTERNAL", "传输中断，临时文件保留可续传")
                    return

                # 4. 长度 / 摘要校验
                if received < declared_size:
                    # 连接中断 / 未传完：保留 .part 与元数据待续传，释放本次预留
                    if reserved and quota is not None:
                        quota.release(file_id)
                    self._respond_policy("INTERNAL", "传输中断，临时文件保留可续传")
                    return
                actual_sha = h.hexdigest()
                if declared_sha and actual_sha != declared_sha:
                    self._cleanup_part(part_path)
                    self._cleanup_part(meta_path)
                    if reserved and quota is not None:
                        quota.release(file_id)
                    self._respond_policy("HASH_MISMATCH", "文件摘要校验失败，临时文件已清理")
                    return

                # 5. 原子改名；同名自动重命名，绝不静默覆盖
                final_name = self._unique_dest(fname, dest_dir)
                try:
                    os.replace(part_path, final_name)
                    self._cleanup_part(meta_path)
                except Exception as e:
                    self._cleanup_part(part_path)
                    self._cleanup_part(meta_path)
                    if reserved and quota is not None:
                        quota.release(file_id)
                    self._respond_policy("INTERNAL", f"落盘失败：{e}")
                    return

                if reserved and quota is not None:
                    # 完成：预留转当日累计（授权超限任务同样计入，不自动提阈值）
                    quota.commit(file_id, received)

                if grant_id:
                    consume_grant_file(grant_id, fname)

                # 写接收台账
                records = load_json(RECV_RECORDS_PATH, {})
                records[file_id] = {
                    "name": final_name.name,
                    "path": str(final_name),
                    "from": from_name,
                    "sender_id": from_id,
                    "time": now_str(),
                    "size": received,
                    "unread": True,
                    "task_id": task_id,
                }
                save_json_atomic(RECV_RECORDS_PATH, records)
                ctx.event_queue.put({
                    "type": "received", "from": from_name, "from_id": from_id,
                    "name": final_name.name, "size": received, "id": file_id,
                    "task_id": task_id})
                self._json(200, {"ok": True, "code": "OK", "msg": "接收成功",
                                 "data": {"name": final_name.name}})
            finally:
                ctx.event_queue.put({"type":"incoming_end", "key":view_key})

        def _cleanup_part(self, part_path: Path):
            # V4.7.1（V47-04）第二道防线：只允许删除共享目录内的续传临时文件
            # （.part 与 .part.meta 两种），即便上游校验被绕过也不会误删目录外文件。
            try:
                share = self._share_dir().resolve()
                target = Path(part_path).resolve()
                if share not in target.parents:
                    return
                if not target.name.endswith((".part", ".part.meta")):
                    return
                if target.exists():
                    target.unlink()
            except Exception:
                pass

        def _drain_body(self, length: int):
            try:
                remaining = max(0, int(length or 0))
                while remaining > 0:
                    chunk = self.rfile.read(min(CHUNK_SIZE, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
            except Exception:
                pass

        # ---------- /api/request 申请（仅元数据，不产生文件） ----------
        def _handle_request(self):
            # V4.7.1（V47-05）：改用带上限的统一 JSON 入口
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "申请内容不是合法 JSON")
                return

            from_id = str(body.get("from_id", ""))
            # 规范 2.6：申请在任何模式下都不被阻断；身份仅记录，不作准入硬拦截。
            if not from_id:
                self._respond_policy("BAD_REQUEST", "缺少发送设备标识")
                return

            task_id = str(body.get("task_id", ""))
            files = body.get("files", [])
            if not isinstance(files, list):
                files = []
            now = time.time()
            requests = load_requests()

            # 60 秒限流：同 from_id 既有待处理申请则合并，不重复提醒
            existing = next((r for r in requests
                             if r.get("from_id") == from_id
                             and r.get("state") == "等待确认"), None)
            should_notify = True
            if existing:
                if now - existing.get("last_notify", 0) < NOTIFY_RATE_LIMIT:
                    should_notify = False
                existing["files"] = files
                existing["message"] = body.get("message", "")
                existing["sent_at"] = now
                existing["task_id"] = task_id
                if should_notify:
                    existing["last_notify"] = now
            else:
                requests = [r for r in requests if r.get("from_id") != from_id]
                requests.append({
                    "task_id": task_id,
                    "from_id": from_id,
                    "from_name": clamp_display_name(body.get("from_name", "同事")),
                    "files": files,
                    "message": str(body.get("message", ""))[:MSG_MAX_CHARS],
                    "sent_at": now,
                    "state": "等待确认",
                    "last_notify": now,
                })
            save_requests(requests)

            if should_notify:
                ctx.event_queue.put({"type": "request_in", "from_id": from_id,
                                     "from_name": clamp_display_name(body.get("from_name", "同事")),
                                     "task_id": task_id, "files": files,
                                     "message": body.get("message", "")})
            self._json(202, {"ok": True, "code": "OK", "msg": "申请已受理",
                             "data": {"task_id": task_id}})

        # ---------- /api/request/callback 决定回送 ----------
        def _handle_callback(self):
            # V4.7.1（V47-05）：改用带上限的统一 JSON 入口
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "回调内容不是合法 JSON")
                return
            task_id = str(body.get("task_id", ""))
            decision = str(body.get("decision", ""))
            grant_id = str(body.get("grant_id", "") or "")
            state_map = {"allow": "已允许", "deny": "已拒绝", "later": "等待确认"}
            state = state_map.get(decision)
            if state is None:
                self._respond_policy("BAD_REQUEST", "decision 取值非法")
                return
            ctx.tasks.mark_request_state(task_id, state, grant_id)
            self._json(200, {"ok": True, "code": "OK", "msg": "决定已送达", "data": {}})

        # ---------- 消息中心三条路由（契约 8.2） ----------
        def _read_json_body(self):
            # V4.7.1（V47-05）：统一 JSON 入口，超限立即断开，不再按对端声明的
            # Content-Length 无上限 read()，避免单个请求拖死 handler 线程。
            try:
                length = int(self.headers.get("Content-Length", 0) or 0)
                if not 0 < length <= JSON_BODY_MAX:
                    self.close_connection = True
                    return None
                raw = self.rfile.read(length)
                if len(raw) != length:
                    self.close_connection = True
                    return None
                return json.loads(raw.decode("utf-8"))
            except Exception:
                self.close_connection = True
                return None

        def _handle_message(self):
            body = self._read_json_body()
            if body is None:
                self._respond_policy("BAD_REQUEST", "消息不是合法 JSON")
                return
            ok, code, msg = ctx.messages.add_incoming(body)
            if not ok:
                self._respond_policy(code, msg)
                return
            self._json(200, {"ok": True, "code": "OK", "msg": msg, "data": {}})

        def _handle_message_receipt(self):
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "回执不是合法 JSON")
                return
            ok, code, msg = ctx.messages.apply_receipt(
                str(body.get("message_id", "")), str(body.get("from_id", "")),
                str(body.get("status", "")))
            if not ok:
                self._respond_policy(code, msg)
                return
            self._json(200, {"ok": True, "code": "OK", "msg": msg, "data": {}})

        def _handle_message_recall(self):
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "撤回请求不是合法 JSON")
                return
            ok, code, msg = ctx.messages.recall(
                str(body.get("message_id", "")), str(body.get("from_id", "")))
            if not ok:
                self._respond_policy(code, msg)
                return
            self._json(200, {"ok": True, "code": "OK", "msg": msg, "data": {}})

        # ---------- /recall 文件撤回：仅发起请求，须接收方确认（规范 5.7） ----------
        def _handle_recall(self):
            # V4.7.1（V47-05）：第四处裸读一并收口到带上限的统一 JSON 入口
            req = self._read_json_body()
            if not isinstance(req, dict):
                self._respond_policy("BAD_REQUEST", "撤回请求不是合法 JSON")
                return
            fid = str(req.get("file_id", ""))
            from_id = str(req.get("from_id", ""))
            records = load_json(RECV_RECORDS_PATH, {})
            rec = records.get(fid)
            if not rec:
                self._json(404, {"ok": False, "code": "BAD_REQUEST",
                                 "msg": "记录不存在", "data": {}})
                return
            if rec.get("sender_id") and rec.get("sender_id") != from_id:
                self._respond_policy("UNTRUSTED", "撤回设备与原发送设备不匹配")
                return
            p = Path(rec["path"])
            if not p.exists():
                self._json(409, {"ok": False, "code": "BAD_REQUEST",
                                 "msg": "文件已被移动或删除", "data": {}})
                ctx.event_queue.put({"type": "recall_failed", "name": rec["name"],
                                     "from": rec.get("from", "")})
                return
            # 已接收文件不得被远程静默删除：挂起待接收方确认
            pending = load_json(RECALL_PENDING_PATH, {})
            pending[fid] = {"file_id": fid, "sender_id": from_id,
                            "sender_name": rec.get("from", ""),
                            "name": rec["name"], "path": rec["path"],
                            "status": "等待确认", "time": now_str()}
            save_json_atomic(RECALL_PENDING_PATH, pending)
            ctx.event_queue.put({"type": "recall_request_in", "file_id": fid,
                                 "from": rec.get("from", "同事"), "name": rec["name"]})
            self._json(202, {"ok": True, "code": "OK",
                             "msg": "撤回请求已送达，待接收方确认", "data": {}})

        # ---------- /api/recall/confirm 接收方确认文件撤回 ----------
        def _handle_recall_confirm(self):
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "确认内容不是合法 JSON")
                return
            fid = str(body.get("file_id", ""))
            from_id = str(body.get("from_id", ""))
            accept = bool(body.get("accept", False))
            pending = load_json(RECALL_PENDING_PATH, {})
            pnd = pending.get(fid)
            if not pnd:
                self._json(404, {"ok": False, "code": "BAD_REQUEST",
                                 "msg": "撤回请求不存在或已处理", "data": {}})
                return
            if pnd.get("sender_id") != from_id:
                self._respond_policy("UNTRUSTED", "确认设备与撤回发起设备不匹配")
                return
            records = load_json(RECV_RECORDS_PATH, {})
            rec = records.get(fid)
            if not accept:
                pnd["status"] = "已拒绝"
                save_json_atomic(RECALL_PENDING_PATH, pending)
                ctx.event_queue.put({"type": "recall_refused",
                                     "name": pnd.get("name", ""),
                                     "from": pnd.get("sender_name", "")})
                self._json(200, {"ok": True, "code": "OK", "msg": "已拒绝撤回", "data": {}})
                return
            p = Path(pnd["path"])
            if not p.exists():
                self._json(409, {"ok": False, "code": "BAD_REQUEST",
                                 "msg": "文件已被移动或删除", "data": {}})
                return
            if move_to_recycle_bin(p):
                records.pop(fid, None)
                save_json_atomic(RECV_RECORDS_PATH, records)
                pnd["status"] = "已允许"
                save_json_atomic(RECALL_PENDING_PATH, pending)
                self._json(200, {"ok": True, "code": "OK", "msg": "已确认撤回", "data": {}})
                ctx.event_queue.put({"type": "recalled",
                                     "from": pnd.get("sender_name", "同事"),
                                     "name": pnd.get("name", "")})
            else:
                self._json(500, {"ok": False, "code": "INTERNAL",
                                 "msg": "回收站操作失败", "data": {}})

        def _unique_dest(self, fname: str, base: Path = None) -> Path:
            base = base or self._share_dir()
            base.mkdir(parents=True, exist_ok=True)
            candidate = base / Path(fname).name
            if not candidate.exists():
                return candidate
            stem, suffix = candidate.stem, candidate.suffix
            i = 1
            while True:
                p = base / f"{stem}({i}){suffix}"
                if not p.exists():
                    return p
                i += 1

        def _resolve_rel_dir(self, rel_raw: str):
            """校验相对路径：拒绝越界/设备名/分隔符穿越；返回 (dir_path, None) 或 (None, reason)。"""
            share_dir = self._share_dir()
            if not rel_raw:
                return share_dir, None
            rel_norm = rel_raw.replace("\\", "/").strip("/")
            if not rel_norm:
                return share_dir, None
            parts = rel_norm.split("/")
            for p in parts:
                ok, _, reason = sanitize_received_name(p)
                if not ok:
                    return None, f"相对路径非法：{reason}"
            dp = safe_join(share_dir, rel_norm)
            if dp is None:
                return None, "相对路径越界"
            dp.mkdir(parents=True, exist_ok=True)
            return dp, None

    return Handler


class StrictHTTPServer(ThreadingHTTPServer):
    # 关闭默认 REUSEADDR，端口占用即顺延
    allow_reuse_address = False


def _serve_forever_guarded(server):
    """V4.6.7：serve_forever 守护。select/poll 级异常若让服务循环退出，
    记录后 1 秒重新进入循环，而不是让 HTTP 接收能力静默消失。"""
    backoff = 1.0
    while True:
        try:
            server.serve_forever(poll_interval=0.5)
            return  # 正常 shutdown() 退出
        except Exception as error:
            log_crash("http-serve", error, "serve_forever")
            time.sleep(backoff)
            backoff = min(backoff * 2, 8.0)


def start_http_server(ctx):
    last_err = None
    for port in range(HTTP_BASE_PORT, HTTP_BASE_PORT + 10):
        try:
            server = StrictHTTPServer(("0.0.0.0", port), make_handler(ctx))
            server.daemon_threads = True
            threading.Thread(target=_serve_forever_guarded, args=(server,),
                             daemon=True, name="http-serve").start()
            return server, port
        except OSError as e:
            last_err = e
    raise last_err


# ----------------------------- 发送端流式引擎 -----------------------------

def http_post_json(ip: str, port: int, path: str, payload: dict, timeout: int = 15):
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    conn = http.client.HTTPConnection(ip, port, timeout=timeout)
    conn.putrequest("POST", path)
    conn.putheader("Content-Type", "application/json; charset=utf-8")
    conn.putheader("Content-Length", str(len(body)))
    conn.endheaders()
    conn.send(body)
    resp = conn.getresponse()
    raw = resp.read().decode("utf-8", "ignore")
    conn.close()
    try:
        return resp.status, json.loads(raw)
    except Exception:
        return resp.status, {"ok": False, "msg": raw}


class SenderEngine:
    """发送端：每任务一个 worker，目标维度并发 2，同一目标内文件串行。"""

    def __init__(self, ctx, tasks: TaskManager):
        self.ctx = ctx
        self.tasks = tasks
        self._cancel = set()
        self._pause = {}
        self._lock = threading.Lock()

    def request_cancel(self, task_id: str):
        with self._lock:
            self._cancel.add(task_id)

    def toggle_pause(self, task_id: str, pause: bool):
        ev = self._pause.setdefault(task_id, threading.Event())
        if pause:
            ev.clear()
        else:
            ev.set()

    def _is_cancelled(self, task_id: str) -> bool:
        with self._lock:
            return task_id in self._cancel

    def start_task(self, task: dict):
        threading.Thread(target=self._worker, args=(task,), daemon=True).start()

    def _worker(self, task: dict):
        task_id = task["task_id"]
        sem = self.tasks._sem
        sem.acquire()
        try:
            if self._is_cancelled(task_id):
                self.tasks.update(task_id, status=STATUS_CANCELLED)
                return

            # 目标需要申请：先 /api/request，等待回调
            peer = self.ctx.discovery.resolve_target(task["target_id"])
            peer_mode = (peer or {}).get("mode", POLICY_OPEN)
            need_request = peer_mode in (POLICY_ASK, POLICY_CONDITIONAL)
            if need_request:
                self.tasks.update(task_id, status="等待接收",
                                  request_state="等待确认")
                files_meta = [{"name": f["name"], "size": f["size"],
                               "sha256": f["sha256"]} for f in task["files"]]
                payload = {
                    "task_id": task_id, "from_id": self.ctx.cfg["device_id"],
                    "from_name": self.ctx.host_name, "files": files_meta,
                    "message": task.get("message", ""), "sent_at": time.time(),
                }
                try:
                    http_post_json(task["target_ip"], task["target_port"],
                                   "/api/request", payload)
                except Exception:
                    self.tasks.update(task_id, status=STATUS_FAILED,
                                      message="申请发送失败（目标离线）")
                    return
                self.tasks.update(task_id, status="等待接收")
                got = self.tasks.wait_request(task_id, REQUEST_TTL)
                t = self.tasks.get(task_id)
                if not got or not t or t["request_state"] != "已允许":
                    state = t["request_state"] if t else "已过期"
                    if state in ("null", "等待确认"):
                        state = "已过期"
                    self.tasks.update(task_id, status=STATUS_REFUSED
                                      if state == "已拒绝" else STATUS_FAILED,
                                      request_state=state,
                                      message="对方未允许本次发送")
                    return

            self.tasks.update(task_id, status="排队")

            # 文件夹整包：先同步目录清单（建空目录 + 校验相对路径）
            if task.get("dirs") or any(f.get("rel") for f in task["files"]):
                manifest_payload = {
                    "task_id": task_id, "from_id": self.ctx.cfg["device_id"],
                    "dirs": task.get("dirs", []),
                    "files": [{"rel": f.get("rel", f["name"]), "name": f["name"],
                               "size": f["size"], "sha256": f["sha256"]}
                              for f in task["files"]],
                }
                try:
                    http_post_json(task["target_ip"], task["target_port"],
                                   "/api/folder-manifest", manifest_payload)
                except Exception:
                    pass

            speed_win = deque(maxlen=30)
            for f in task["files"]:
                if self._is_cancelled(task_id):
                    self.tasks.update(task_id, status=STATUS_CANCELLED)
                    return
                if f.get("status") == "已完成":
                    continue
                ok, reason = self._send_one(task, f, speed_win)
                if not ok:
                    self.tasks.set_file(task_id, f["file_id"], status=STATUS_FAILED)
                    self.tasks.update(task_id, status=STATUS_FAILED, message=reason)
                    return
                self.tasks.set_file(task_id, f["file_id"], status="已完成",
                                    done_bytes=f["size"])
            self.tasks.update(task_id, status="已完成")
            # 写发送台账
            self._record_sent(task)
        finally:
            sem.release()

    def _negotiate_resume(self, task: dict, f: dict) -> int:
        """向接收端协商断点偏移；失败/无残留返回 0。"""
        try:
            conn = http.client.HTTPConnection(
                task["target_ip"], task["target_port"], timeout=15)
            q = (f"/api/resume?task_id={urllib.parse.quote(task['task_id'])}"
                 f"&file_id={urllib.parse.quote(f['file_id'])}"
                 f"&size={f['size']}&sha={f['sha256']}")
            conn.request("GET", q)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", "ignore")
            conn.close()
            data = json.loads(raw)
            return int((data.get("data") or {}).get("offset", 0) or 0)
        except Exception:
            return 0

    def _send_one(self, task: dict, f: dict, speed_win: deque) -> tuple:
        task_id = task["task_id"]
        path = Path(f["path"])
        if not path.is_file():
            return False, "本地文件不存在或已被删除"
        # 发送前校验源文件未变（大小 + 摘要），变更/删除则拒绝续发
        try:
            cur_size = path.stat().st_size
            if cur_size != f["size"]:
                return False, "源文件大小已变化，已取消发送"
            if sha256_file(path) != f["sha256"]:
                return False, "源文件内容已变更，已取消发送"
        except Exception as e:
            return False, f"源文件校验失败：{e}"

        resume_offset = self._negotiate_resume(task, f)
        if resume_offset > f["size"]:
            resume_offset = 0
        pause_ev = self._pause.setdefault(task_id, threading.Event())
        pause_ev.set()
        conn = None
        try:
            conn = http.client.HTTPConnection(
                task["target_ip"], task["target_port"], timeout=60)
            rel = f.get("rel", "")
            headers = {
                "Content-Type": "application/octet-stream",
                "X-Task-Id": task_id,
                "X-File-Id": f["file_id"],
                "X-File-Name": urllib.parse.quote(f["name"]),
                "X-Rel-Path": urllib.parse.quote(rel),
                "X-From": urllib.parse.quote(self.ctx.host_name),
                "X-From-Id": self.ctx.cfg["device_id"],
                "X-Size": str(f["size"]),
                "X-Sha256": f["sha256"],
                "X-Resume": "1" if resume_offset > 0 else "0",
            }
            if task.get("grant_id"):
                headers["X-Grant-Id"] = task["grant_id"]
            remaining = f["size"] - resume_offset
            conn.putrequest("POST", "/upload")
            for k, v in headers.items():
                conn.putheader(k, v)
            conn.putheader("Content-Length", str(max(0, remaining)))
            conn.endheaders()

            sent = 0
            t0 = time.time()
            with open(path, "rb") as fp:
                if resume_offset > 0:
                    fp.seek(resume_offset)
                while sent < remaining:
                    pause_ev.wait()
                    if self._is_cancelled(task_id):
                        return False, "已取消"
                    chunk = fp.read(min(CHUNK_SIZE, remaining - sent))
                    if not chunk:
                        break
                    conn.send(chunk)
                    sent += len(chunk)
                    done = resume_offset + sent
                    f["done_bytes"] = done
                    speed_win.append((time.time(), done))
                    speed = 0.0
                    if len(speed_win) >= 2:
                        _t0, b0 = speed_win[0]
                        t1, b1 = speed_win[-1]
                        dt = t1 - _t0
                        if dt > 0:
                            speed = (b1 - b0) / dt
                    f["speed"] = speed
                    f["eta"] = (f["size"] - done) / speed if speed > 0 else None
                    self.tasks.set_file(task_id, f["file_id"], done_bytes=done,
                                         speed=speed, eta=f["eta"])
                    self.ctx.event_queue.put({
                        "type": "progress", "task_id": task_id,
                        "file_id": f["file_id"], "done_bytes": done,
                        "total_bytes": f["size"], "t": time.time()})
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", "ignore")
            conn.close()
            try:
                result = json.loads(raw)
            except Exception:
                result = {"ok": False, "msg": raw}
            if resp.status == 200 and result.get("ok"):
                return True, "ok"
            return False, result.get("msg", f"HTTP {resp.status}")
        except Exception as e:
            try:
                if conn:
                    conn.close()
            except Exception:
                pass
            return False, str(e)

    def _record_sent(self, task: dict):
        records = load_json(SENT_RECORDS_PATH, [])
        now = now_str()
        for f in task["files"]:
            if f.get("status") != "已完成":
                continue
            records.append({
                "id": f["file_id"], "name": f["name"],
                "target_name": task["target_name"],
                "target_ip": task["target_ip"],
                "target_port": task["target_port"],
                "time": now, "size": f["size"],
                "status": "已送达", "sender_id": self.ctx.cfg["device_id"],
            })
        save_json_atomic(SENT_RECORDS_PATH, records)


def recall_file(record: dict, device_id: str, on_done):
    def worker():
        try:
            body = json.dumps({"file_id": record["id"],
                                "from_id": device_id}).encode("utf-8")
            conn = http.client.HTTPConnection(
                record["target_ip"], record["target_port"], timeout=30)
            conn.putrequest("POST", "/recall")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", str(len(body)))
            conn.endheaders()
            conn.send(body)
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", "ignore")
            conn.close()
            try:
                result = json.loads(raw)
            except Exception:
                result = {"ok": False, "msg": raw}
            on_done(resp.status == 200 and result.get("ok"),
                    result.get("msg", ""))
        except Exception as e:
            on_done(False, str(e))
    threading.Thread(target=worker, daemon=True).start()


# ----------------------------- 消息中心存储与调度（契约第 8 节） -----------------------------

MSG_MAX_CHARS = 2000                 # Unicode 字符上限
MSG_MAX_BYTES = 8000                 # UTF-8 字节上限
MSG_RECALL_WINDOW = 120              # 消息撤回窗口 120 秒
MSG_DISPATCH_INTERVAL = 2.0          # 离线 outbox 重试间隔（独立调度线程）
MSG_QUICK_REPLIES = ["收到", "已完成", "请稍等"]
# ---- V4.6.9 B：grapheme 簇切分（Tk Text 索引按 UTF-16 码元计，星体 emoji = 2 码元）----
_EMOJI_BASE = (r"[\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF\u2190-\u21FF\u00A9\u00AE\u203C\u2049"
               r"\u2122\u2139\u2194-\u21AA\u231A-\u231B\u23E9-\u23EC\u23F0\u23F3\u3030\u303D\u3297\u3299]")
_CLUSTER_RE = re.compile(
    r"(?:[0-9#*\u00A9\u00AE][\uFE0E\uFE0F]?\u20E3"                       # keycap（含 ©️®️ 组合）
    r"|[\U0001F1E6-\U0001F1FF]{2}"                                        # 旗帜
    r"|\u2764\uFE0F"                                                      # ❤️
    r"|" + _EMOJI_BASE + r"(?:[\uFE0E\uFE0F]|[\U0001F3FB-\U0001F3FF])+"    # BMP 符号 + VS/肤色（有后续才算簇）
    r"|" + _EMOJI_BASE + r"(?:[\uFE0E\uFE0F]|[\U0001F3FB-\U0001F3FF])*"    # base+VS/肤色
    r"(?:\u200D" + _EMOJI_BASE + r"(?:[\uFE0E\uFE0F]|[\U0001F3FB-\U0001F3FF])*)*"  # ZWJ 序列
    r"|.)", re.DOTALL)


def split_graphemes(text):
    """按用户感知簇切分：emoji(含 VS16/肤色/ZWJ/旗帜/keycap) 为一个单元。"""
    return _CLUSTER_RE.findall(text)


def utf16_len(text):
    """Tk Text 的 `index ±Nc` 按 UTF-16 码元步进（且会自动跳过完整代理对，不切半）；
    因此簇长度用 UTF-16 码元数，再通过 ±Nc 让 Tk 自己落位。"""
    return len(text.encode("utf-16-le")) // 2


from emoji_data import EMOJI_CATEGORIES, MSG_EMOJIS, SKIN_TONES, apply_skin_tone, all_emoji
# 禁止出现在消息请求中的附件/二进制字段
MSG_FORBIDDEN_FIELDS = {
    "attachment", "attachments", "file", "files", "image", "images",
    "audio", "video", "gif", "sticker", "voice", "data", "payload",
    "blob", "binary", "thumbnail", "preview",
}


def load_messages() -> dict:
    data = load_json(MESSAGES_PATH, {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("conversations", {})
    data.setdefault("outbox", [])
    data.setdefault("batches", {})
    return data


def save_messages(data: dict):
    return save_json_atomic(MESSAGES_PATH, data)


class MessageManager:
    """消息持久化、离线 outbox 与独立调度线程；与文件传输 worker 隔离。"""

    def __init__(self, app):
        self.app = app
        self.cfg = app.cfg
        self.store = load_messages()
        self.lock = threading.Lock()
        self._stop = threading.Event()
        threading.Thread(target=self._dispatch_loop, daemon=True).start()

    # ---------- 基础存取 ----------
    def _persist(self):
        return save_messages(self.store)

    def _conv(self, peer_id: str, peer_name: str = "") -> dict:
        convs = self.store.setdefault("conversations", {})
        conv = convs.setdefault(peer_id, {
            "peer_name": peer_name, "unread": 0, "messages": []})
        if peer_name and not conv.get("peer_name"):
            conv["peer_name"] = peer_name
        return conv

    def find_message(self, message_id: str):
        for conv in self.store.get("conversations", {}).values():
            for m in conv.get("messages", []):
                if m.get("message_id") == message_id:
                    return conv, m
        return None, None

    def unread_total(self) -> int:
        return sum(c.get("unread", 0)
                   for c in self.store.get("conversations", {}).values())

    # ---------- 入站消息 ----------
    def validate_incoming(self, body: dict):
        """返回 (ok, code, msg, normalized)。校验身份、长度、类型、附件字段。"""
        if not isinstance(body, dict):
            return False, "BAD_REQUEST", "消息结构不正确", None
        for key in MSG_FORBIDDEN_FIELDS:
            if key in body:
                return False, "BAD_REQUEST", "消息不允许携带附件字段", None

        local_id = self.cfg["device_id"]
        to_id = str(body.get("to_id", ""))
        if to_id and to_id != local_id:
            return False, "BAD_REQUEST", "接收设备不匹配", None

        from_id = str(body.get("from_id", ""))
        # 规范 2.6：消息在任何接收模式下都不被策略阻断；身份仅记录，不作信任表硬拦截。
        if not from_id:
            return False, "BAD_REQUEST", "缺少发送设备标识", None

        text = body.get("text")
        if not isinstance(text, str):
            return False, "BAD_REQUEST", "消息正文必须为纯文本", None
        text = text.strip()
        if len(text) < 1:
            return False, "BAD_REQUEST", "消息内容为空", None
        if len(text) > MSG_MAX_CHARS:
            return False, "BAD_REQUEST", f"消息超过 {MSG_MAX_CHARS} 字符上限", None
        if len(text.encode("utf-8")) > MSG_MAX_BYTES:
            return False, "BAD_REQUEST", "消息超过 UTF-8 字节上限", None

        try:
            timestamp = float(body.get("ts", time.time()))
            time.localtime(timestamp)
        except (TypeError, ValueError, OverflowError, OSError):
            return False, "BAD_REQUEST", "消息时间无效", None

        normalized = {
            "message_id": str(body.get("message_id", "")),
            "from_id": from_id,
            "from_name": clamp_display_name(body.get("from_name", "同事")),
            "to_id": local_id,
            "batch_id": str(body.get("batch_id", "") or ""),
            "text": text,
            "ts": timestamp,
        }
        if not normalized["message_id"]:
            return False, "BAD_REQUEST", "缺少 message_id", None
        return True, "OK", "ok", normalized

    def add_incoming(self, body: dict):
        ok, code, msg, norm = self.validate_incoming(body)
        if not ok:
            return False, code, msg
        group = body.get("group")
        conversation = norm["from_id"]
        if group is not None:
            try:
                group_id = str(uuid.UUID(group["id"]))
                members = group["members"]
                name = group["name"]
                if not isinstance(members, list) or not 3 <= len(members) <= 64:
                    raise ValueError
                if any(not isinstance(member, str) or not 1 <= len(member) <= 128
                       for member in members):
                    raise ValueError
                if (len(set(members)) != len(members) or norm["to_id"] not in members
                        or norm["from_id"] not in members or not isinstance(name, str)
                        or not 1 <= len(name) <= 100):
                    raise ValueError
            except (AttributeError, KeyError, TypeError, ValueError):
                return False, "BAD_REQUEST", "群聊信息无效"
            conversation = f"group:{group_id}"
            group = {"id": group_id, "members": sorted(members), "name": name}
        with self.lock:
            known = self.store.get("conversations", {}).get(conversation)
            if known and known.get("group") != group:
                return False, "BAD_REQUEST", "群聊成员或名称不匹配"
            conv, existing = self.find_message(norm["message_id"])
            if existing:
                if (conv is not known or existing.get("from_id") != norm["from_id"]
                        or existing.get("text") != norm["text"]):
                    return False, "BAD_REQUEST", "消息 ID 冲突"
                # 幂等去重：重复投递不重复入库
                return True, "OK", "已存在（幂等）"
            conv = self._conv(conversation, group["name"] if group else norm["from_name"])
            if group:
                conv["group"] = group
            conv["messages"].append({
                "message_id": norm["message_id"],
                "direction": "in",
                "from_name": norm["from_name"],
                "from_id": norm["from_id"],
                "to_id": norm["to_id"],
                "batch_id": norm["batch_id"],
                "text": norm["text"],
                "ts": norm["ts"],
                "status": "delivered",
                "recalled": False,
            })
            conv["unread"] = conv.get("unread", 0) + 1
            if not self._persist():
                conv["messages"].pop()
                conv["unread"] -= 1
                if known is None:
                    self.store["conversations"].pop(conversation, None)
                return False, "BAD_REQUEST", "写入消息失败，请稍后重试"
        # 异步回送 delivered 回执（独立线程，不阻塞响应）
        self._send_receipt(norm["from_id"], norm["message_id"], "delivered")
        self.app.event_queue.put({
            "type": "message_in", "peer_id": conversation, "text": norm["text"],
            "peer_name": norm["from_name"], "message_id": norm["message_id"]})
        return True, "OK", "已接收"

    # ---------- 出站消息 ----------
    def compose_out(self, peer_ids: list, text: str, batch_id: str = "") -> str:
        text = text.strip()
        if not batch_id:
            batch_id = str(uuid.uuid4())
        now = time.time()
        with self.lock:
            previous_batch = self.store["batches"].get(batch_id)
            previous_state = dict(previous_batch["state"]) if previous_batch else {}
            appended = []
            batch = self.store.setdefault("batches", {}).setdefault(
                batch_id, {"peer_ids": list(peer_ids), "state": {}})
            for pid in peer_ids:
                mid = str(uuid.uuid4())
                existed = pid in self.store["conversations"]
                conv = self._conv(pid)
                appended.append((pid, mid, existed))
                conv["messages"].append({
                    "message_id": mid,
                    "direction": "out",
                    "from_id": self.cfg["device_id"],
                    "to_id": pid,
                    "batch_id": batch_id,
                    "text": text,
                    "ts": now,
                    "status": "sending",
                    "recalled": False,
                })
                batch["state"][pid] = "sending"
                if mid not in self.store.setdefault("outbox", []):
                    self.store["outbox"].append(mid)
            if not self._persist():
                for pid, mid, existed in reversed(appended):
                    self.store["outbox"].remove(mid)
                    if existed:
                        self.store["conversations"][pid]["messages"].pop()
                    else:
                        self.store["conversations"].pop(pid)
                if previous_batch is None:
                    self.store["batches"].pop(batch_id)
                else:
                    batch["state"] = previous_state
                raise OSError("write message history failed")
        return batch_id

    def create_group(self, members, name):
        gid = str(uuid.uuid4())
        conversation = f"group:{gid}"
        with self.lock:
            self._conv(conversation, name)["group"] = {
                "id": gid, "name": name,
                "members": sorted({self.cfg["device_id"], *members}),
            }
            self._persist()
        return conversation

    def compose_group(self, conversation, text):
        with self.lock:
            conv = self.store["conversations"][conversation]
            mid = str(uuid.uuid4())
            local = self.cfg["device_id"]
            targets = {pid: "sending" for pid in conv["group"]["members"] if pid != local}
            conv["messages"].append({
                "message_id": mid, "direction": "out", "from_id": local,
                "text": text, "ts": time.time(), "status": "sending",
                "targets": targets, "recalled": False,
            })
            self.store["outbox"].append(mid)
            if not self._persist():
                self.store["outbox"].pop()
                conv["messages"].pop()
                raise OSError("write group message history failed")

    def _deliver_group(self, conversation, message):
        mid = message["message_id"]
        for pid, state in list(message["targets"].items()):
            if state not in ("sending", "offline"):
                continue
            peer = self.app.discovery.resolve_target(pid)
            state = "offline"
            if peer and peer.get("group_chat"):
                payload = {
                    "message_id": mid, "from_id": self.cfg["device_id"],
                    "from_name": self.app.host_name, "to_id": pid,
                    "text": message["text"], "ts": message["ts"],
                    "group": conversation["group"],
                }
                try:
                    status, result = http_post_json(
                        peer["ip"], peer["port"], "/api/message", payload, timeout=3)
                    state = "delivered" if status == 200 and result.get("ok") else "failed"
                except (OSError, ValueError, http.client.HTTPException):
                    state = "failed"
            elif peer:
                state = "unsupported"
            with self.lock:
                if message["targets"][pid] == "read" or message["targets"][pid] == state:
                    continue
                message["targets"][pid] = state
                self._persist()
            self.app.event_queue.put({"type": "message_status", "message_id": mid})
        with self.lock:
            if (mid in self.store["outbox"] and not
                    any(state in ("sending", "offline") for state in message["targets"].values())):
                self.store["outbox"].remove(mid)
                self._persist()

    def retry_group(self, message_id):
        with self.lock:
            _, message = self.find_message(message_id)
            for pid, state in message["targets"].items():
                if state in ("failed", "unsupported"):
                    message["targets"][pid] = "sending"
            if message_id not in self.store["outbox"]:
                self.store["outbox"].append(message_id)
            self._persist()

    def retry_batch(self, batch_id):
        changes = []
        with self.lock:
            batch = self.store["batches"].get(batch_id)
            if not batch:
                return False
            for pid, state in batch["state"].items():
                if state != "failed":
                    continue
                conv = self.store["conversations"].get(pid, {})
                message = next((item for item in conv.get("messages", [])
                                if item.get("batch_id") == batch_id and item.get("status") == "failed"
                                and not item.get("recalled")), None)
                if message:
                    message["status"] = "sending"
                    changes.append((pid, message))
            new_outbox = []
            for pid, message in changes:
                batch["state"][pid] = "sending"
                mid = message["message_id"]
                if mid not in self.store["outbox"]:
                    self.store["outbox"].append(mid)
                    new_outbox.append(mid)
            if not self._persist():
                for pid, message in changes:
                    batch["state"][pid] = "failed"
                    message["status"] = "failed"
                for mid in new_outbox:
                    self.store["outbox"].remove(mid)
                return False
        return bool(changes)

    def _dispatch_loop(self):
        """消息投递调度（V4.6.7 加固）：单条投递异常不影响其他消息与调度线程本身。"""
        while not self._stop.wait(MSG_DISPATCH_INTERVAL):
            try:
                self._flush_outbox()
            except Exception as error:
                network_tools.log.warning("flush outbox failed: %s", error, exc_info=True)

    def _flush_outbox(self):
        with self.lock:
            pending = list(self.store.get("outbox", []))
        for mid in pending:
            try:
                self._try_deliver(mid)
            except Exception as error:
                network_tools.log.warning("deliver %s failed: %s", mid, error, exc_info=True)

    def _try_deliver(self, message_id: str):
        conv, m = self.find_message(message_id)
        if m and "targets" in m:
            self._deliver_group(conv, m)
            return
        if not m or m.get("status") not in ("sending", "failed"):
            return
        batch = self.store["batches"].get(m.get("batch_id"), {})
        if m.get("status") == "failed" and len(batch.get("peer_ids", [])) > 1:
            return
        peer = self.app.discovery.resolve_target(m["to_id"])
        if not peer:
            return  # 离线：留在 outbox，待在线重试
        payload = {
            "message_id": message_id,
            "from_id": self.cfg["device_id"],
            "from_name": self.app.host_name,
            "to_id": m["to_id"],
            "batch_id": m.get("batch_id", ""),
            "text": m["text"],
            "ts": m["ts"],
        }
        try:
            status, result = http_post_json(
                peer["ip"], peer["port"], "/api/message", payload, timeout=10)
            if status == 200 and result.get("ok"):
                self._update_status(message_id, "sent")
                self._remove_outbox(message_id)
            else:
                self._update_status(message_id, "failed")
        except Exception as error:
            network_tools.log.warning("message %s -> %s failed: %s",
                                      message_id, m["to_id"], error)
            self._update_status(message_id, "failed")

    def _update_status(self, message_id: str, status: str):
        with self.lock:
            conv, m = self.find_message(message_id)
            if not m:
                return
            if m.get("status") in ("read", "delivered") and status in ("sent", "failed"):
                return
            m["status"] = status
            bid = m.get("batch_id")
            if bid:
                batch = self.store.get("batches", {}).get(bid)
                if batch:
                    batch.setdefault("state", {})[m["to_id"]] = status
            self._persist()
        self.app.event_queue.put({
            "type": "message_status", "message_id": message_id, "status": status})

    def _remove_outbox(self, message_id: str):
        with self.lock:
            if message_id in self.store.get("outbox", []):
                self.store["outbox"].remove(message_id)
                self._persist()

    def apply_receipt(self, message_id: str, from_id: str, status: str):
        with self.lock:
            conv, m = self.find_message(message_id)
            if not m:
                return False, "BAD_REQUEST", "回执对应的消息不存在"
            if m.get("to_id") != from_id and from_id not in m.get("targets", {}):
                return False, "UNTRUSTED", "回执设备与消息接收方不匹配"
            if status not in ("delivered", "read"):
                return False, "BAD_REQUEST", "回执状态非法"
            if "targets" in m:
                if m["targets"][from_id] != "read":
                    m["targets"][from_id] = status
            elif m.get("status") != "read":
                m["status"] = status
            bid = m.get("batch_id")
            if bid:
                batch = self.store.get("batches", {}).get(bid)
                if batch:
                    batch.setdefault("state", {})[from_id] = status
            self._persist()
        self.app.event_queue.put({
            "type": "message_status", "message_id": message_id, "status": status})
        return True, "OK", "回执已更新"

    def recall(self, message_id: str, from_id: str):
        with self.lock:
            conv, m = self.find_message(message_id)
            if not m:
                return False, "BAD_REQUEST", "消息不存在"
            if m.get("from_id") != from_id:
                return False, "UNTRUSTED", "只能撤回本人发送的消息"
            if time.time() - float(m.get("ts", 0)) > MSG_RECALL_WINDOW:
                return False, "HASH_RECALL_WINDOW", "撤回超时（超过 2 分钟）"
            m["recalled"] = True
            self._persist()
        self.app.event_queue.put({
            "type": "message_recalled", "message_id": message_id})
        return True, "OK", "已撤回"

    def mark_read(self, peer_id: str):
        with self.lock:
            conv = self.store.get("conversations", {}).get(peer_id)
            if not conv:
                return
            conv["unread"] = 0
            # 向对方回送已读回执（逐条）
            for m in conv.get("messages", []):
                if m.get("direction") == "in" and m.get("status") != "read":
                    self._send_receipt(m["from_id"], m["message_id"], "read")
                    m["status"] = "read"
            self._persist()

    def clear_conversation(self, peer_id: str):
        with self.lock:
            self.store.get("conversations", {}).pop(peer_id, None)
            self._persist()

    def clear_all(self):
        with self.lock:
            self.store["conversations"] = {}
            self.store["outbox"] = []
            self.store["batches"] = {}
            self._persist()

    def _send_receipt(self, peer_id: str, message_id: str, status: str):
        peer = self.app.discovery.get_peer(peer_id)
        if not peer:
            return

        def worker():
            try:
                http_post_json(peer["ip"], peer["port"], "/api/message/receipt",
                               {"message_id": message_id, "from_id": self.cfg["device_id"],
                                "status": status}, timeout=10)
            except Exception as error:
                network_tools.log.warning("receipt %s -> %s failed: %s",
                                          message_id, peer.get("ip"), error)
        threading.Thread(target=worker, daemon=True).start()


# ----------------------------- 图形界面组件 -----------------------------

class Root(TkinterDnD.Tk if TkinterDnD else tk.Tk):
    pass


class ToggleSwitch(tk.Canvas):
    """Compact settings toggle with an explicit label and keyboard focus."""
    def __init__(self, parent, on: bool, command=None, **kw):
        super().__init__(parent, width=72, height=28, bg=CARD, cursor="hand2",
                         takefocus=True, highlightthickness=1, highlightbackground=CARD,
                         highlightcolor=PRIMARY, **kw)
        self.on = bool(on)
        self.command = command
        self.bind("<ButtonRelease-1>", self._toggle)
        self.bind("<space>", self._toggle)
        self.bind("<Return>", self._toggle)
        self._draw()

    def _toggle(self, _evt=None):
        self.set_state(not self.on)
        if self.command:
            self.command(self.on)
        return "break"

    def _draw(self):
        self.delete("all")
        color = PRIMARY_DARK if self.on else BORDER
        # V4.7：抗锯齿轨道 + 圆钮（4× 超采样），消除 Canvas 硬边狗牙
        from flat_widgets import aa_round_photo, aa_oval_photo
        track = aa_round_photo(42, 20, 10, color, color, 0)
        knob = aa_oval_photo(14, 14, "#FFFFFF", "#FFFFFF", 0)
        if track is not None and knob is not None:
            self._aa_track, self._aa_knob = track, knob
            self.create_image(2, 4, image=track, anchor="nw")
            x = 26 if self.on else 6
            self.create_image(x, 7, image=knob, anchor="nw")
        else:
            self.create_oval(2, 4, 22, 24, fill=color, outline=color)
            self.create_oval(22, 4, 42, 24, fill=color, outline=color)
            self.create_rectangle(12, 4, 32, 24, fill=color, outline=color)
            x = 24 if self.on else 4
            self.create_oval(x, 6, x + 16, 22, fill="#FFFFFF", outline="#FFFFFF")
        self.create_text(53, 14, text="开" if self.on else "关", fill=TEXT,
                         font=(UI_FONT, 9))

    def set_state(self, on: bool):
        self.on = bool(on)
        self._draw()


# ----------------------------- 应用外壳 -----------------------------

NAV_ITEMS = [
    ("message", "", "通信"),
    ("transfer", "", "文件"),
    ("settings", "", "设置"),
]


AVATAR_NAMES = {
    "alien": "外星人", "bear": "小熊", "bee": "蜜蜂", "bot": "小助手",
    "cat": "小猫", "chick": "小鸡", "dog": "小狗", "egg": "小蛋", "fox": "狐狸",
    "frog": "青蛙", "hamster": "仓鼠", "koala": "考拉", "lion": "狮子",
    "monkey": "猴子", "owl": "猫头鹰", "panda": "熊猫", "penguin": "企鹅",
    "pig": "小猪", "rabbit": "兔子", "robot": "机器人", "rocket": "火箭",
    "sprout": "嫩芽", "star": "星星", "tiger": "老虎",
}
EYE_COLOR_NAMES = {
    "blue": "蓝色", "green": "绿色", "purple": "紫色", "brown": "棕色",
    "gray": "灰色", "black": "黑色", "amber": "琥珀色", "cyan": "青色",
}


def _make_menu(parent):
    """V4.7.2（UI 批次①）：统一菜单工厂——自绘浮层优先，组件库缺失退回原生。"""
    if flat_widgets is not None:
        return flat_widgets.GlassMenu(parent)
    return tk.Menu(parent, tearoff=False)


def _menu_add(menu, label, command):
    if flat_widgets is not None and isinstance(menu, flat_widgets.GlassMenu):
        menu.add_command(label, command)
    else:
        menu.add_command(label=label, command=command)


class FlatChoice(Surface):
    """Read-only selector with native keyboard-operable options."""
    def __init__(self, parent, *, values, width=14, textvariable=None, labels=None):
        self.labels = labels or {}
        self.value = textvariable if textvariable is not None else tk.StringVar(parent)
        self.caption = tk.StringVar(parent)
        super().__init__(parent, INPUT_BG, BORDER, radius=5)
        self.configure(width=width*8+28, height=34, takefocus=True, cursor="hand2")
        self.pack_propagate(False)
        # V4.7.2（UI 批次①）：下拉选项改自绘浮层菜单，替代原生 tk.Menu
        self._values = list(values)
        self.options = None
        if flat_widgets is not None:
            self.options = flat_widgets.GlassMenu(self)
            for value in self._values:
                self.options.add_command(self.labels.get(value, value), lambda v=value: self._choose(v))
        else:
            self.options = tk.Menu(self, tearoff=False, bg=CARD, fg=TEXT,
                                   activebackground=SOFT_BG, activeforeground=TEXT)
            for value in self._values:
                self.options.add_command(label=self.labels.get(value, value), command=lambda v=value: self._choose(v))
        text = tk.Label(self.body, textvariable=self.caption, bg=INPUT_BG, fg=TEXT, bd=0, anchor="w")
        text.pack(side="left", padx=5, fill="x", expand=True)
        arrow = tk.Label(self.body, text="▾", bg=INPUT_BG, fg=MUTED, bd=0)
        arrow.pack(side="right", padx=4)
        for widget in (self, *self.winfo_children(), text, arrow):
            widget.bind("<Button-1>", self._open)
        for key in ("<Return>", "<space>", "<Down>"):
            self.bind(key, self._open)
        self.bind("<FocusIn>", lambda _e: text.configure(fg=PRIMARY))
        self.bind("<FocusOut>", lambda _e: text.configure(fg=TEXT))
        trace = self.value.trace_add("write", self._sync)
        self.bind("<Destroy>", lambda _e: self.value.trace_remove("write", trace))
        self._sync()

    def _open(self, _event):
        self.focus_set()
        if flat_widgets is not None and isinstance(self.options, flat_widgets.GlassMenu):
            self.options.popup_below(self)
            return "break"
        try:
            self.options.tk_popup(self.winfo_rootx(), self.winfo_rooty()+self.winfo_height())
        finally:
            self.options.grab_release()
        return "break"

    def _sync(self, *_):
        value = self.value.get()
        self.caption.set(self.labels.get(value, value))

    def get(self):
        return self.value.get()

    def set(self, value):
        self.value.set(value)

    def _choose(self, value):
        self.set(value)
        self.event_generate("<<ComboboxSelected>>")


class ConversationRow(tk.Frame):
    """One stable, mouse- and keyboard-selectable conversation row."""
    def __init__(self, parent, command):
        super().__init__(parent, bg=BG_TOP, height=ui_theme.MEMBER_HEIGHT, takefocus=True, cursor="hand2")
        self.pack_propagate(False)
        self.command = command
        self.selected = self.hovered = self.focused = False
        self.avatar = tk.Label(self, borderwidth=0)
        self.avatar.place(x=16, rely=.5, width=38, height=38, anchor="w")
        self.name = tk.Label(self, font=(UI_FONT, 10, "bold"), anchor="w", borderwidth=0)
        self.name.place(x=65, y=10, relwidth=1, width=-126)
        self.detail = tk.Label(self, font=(UI_FONT, 8), anchor="w", borderwidth=0)
        self.detail.place(x=65, y=32, relwidth=1, width=-93)
        self.presence = tk.Canvas(self, width=9, height=9, highlightthickness=0)
        self.presence.place(x=46, y=43)
        self.timestamp = tk.Label(self, font=(UI_FONT, 8), borderwidth=0)
        self.timestamp.place(relx=1, x=-12, y=10, anchor="ne")
        self.unread_badge = tk.Label(self, bg=DANGER, fg="white", padx=5,
                                     font=(UI_FONT, 8, "bold"))
        self.stripe = tk.Frame(self, width=3, takefocus=False)
        self.divider = tk.Frame(self, bg=BORDER, height=1)
        self.divider.place_forget()
        self.parts = (self, self.avatar, self.name, self.detail, self.timestamp, self.unread_badge, self.presence)
        for widget in self.parts:
            widget.bind("<ButtonRelease-1>", lambda _event: self.invoke())
            widget.bind("<Enter>", lambda _event: self._set_hover(True))
            widget.bind("<Leave>", lambda _event: self.after_idle(self._check_hover))
        self.bind("<FocusIn>", lambda _event: self._set_focus(True))
        self.bind("<FocusOut>", lambda _event: self._set_focus(False))
        for event in ("<Return>", "<space>"):
            self.bind(event, lambda _event: self.invoke())

    def invoke(self):
        self.command()
        return "break"

    def _check_hover(self):
        if not self.winfo_exists():
            return
        x, y = self.winfo_pointerxy()
        self._set_hover(self.winfo_rootx() <= x < self.winfo_rootx() + self.winfo_width()
                        and self.winfo_rooty() <= y < self.winfo_rooty() + self.winfo_height())

    def _set_hover(self, value):
        if self.hovered != value:
            self.hovered = value
            self._paint()

    def _set_focus(self, value):
        self.focused = value
        self._paint()

    def update_content(self, entry, picture, selected, context):
        self.selected = selected
        self.online = bool(entry.get("ip"))
        self.avatar.configure(image=picture or "", text="" if picture else (entry["name"] or "?")[:1])
        self.avatar.picture = picture
        self.name.configure(text=entry["name"][:12])
        preview = " ".join(entry["preview"].split())
        detail = preview if preview else (entry.get("ip") or "暂时离线")
        if entry.get("ip") and not preview:
            detail = entry["ip"] + " · 在线"
        self.detail.configure(text=detail[:22])
        timestamp = time.localtime(entry["ts"]) if entry["ts"] else None
        self.timestamp.configure(text=time.strftime(
            "%H:%M" if timestamp and timestamp[:3] == time.localtime()[:3] else "%m/%d", timestamp)
            if timestamp else "")
        if entry["unread"]:
            self.unread_badge.configure(text=str(entry["unread"]) if entry["unread"] < 100 else "99+")
            self.unread_badge.place(relx=1, x=-12, y=32, anchor="ne")
        else:
            self.unread_badge.place_forget()
        if context:
            for widget in self.parts:
                widget.bind("<<LandropContext>>", context)
        else:
            for widget in self.parts:
                widget.unbind("<<LandropContext>>")
        self._paint()

    def _paint(self):
        color = SOFT_BG if self.selected else (HOVER_BG if self.hovered else BG_TOP)
        self.configure(bg=color)
        self.presence.configure(bg=color)
        self.presence.delete("all")
        dot = SUCCESS if getattr(self, "online", False) else DISABLED
        self.presence.create_oval(1, 1, 8, 8, fill=dot, outline=color)
        for widget in (self.avatar, self.name, self.detail, self.timestamp):
            widget.configure(bg=color, fg=TEXT if widget in (self.avatar, self.name) else MUTED)
        if self.focused:
            self.stripe.configure(bg=PRIMARY)
            self.stripe.place(x=0, y=4, relheight=1, height=-8)
        else:
            self.stripe.place_forget()


class App:
    def __init__(self, root):
        _trace("App.__init__ enter")
        self.cfg = load_config()
        self.host_name = self.cfg.get("nickname") or socket.gethostname()
        self.root = root
        context_events = ("<Button-2>", "<Control-Button-1>", "<Button-3>") if IS_MAC else ("<Button-3>",)
        root.event_add("<<LandropContext>>", *context_events)
        self._apply_theme_palette()
        self.time_service = time_service.TimeService() if time_service else None
        self._apply_component_palette()
        if self.time_service:
            self.time_service.start()
            self.time_service.add_greeting_listener(self._on_greeting_change)
        root.title(f"{APP_NAME}  {APP_VERSION}")
        self._restore_geometry()
        root.minsize(*ui_theme.MIN_SIZE)
        root.configure(bg=BG)
        self._setup_window_icon()
        self._setup_ttk_theme()

        self.event_queue = queue.Queue()
        self.tasks = TaskManager(self.event_queue)
        self.quota = QuotaManager(self.cfg)
        self.engine = SenderEngine(self, self.tasks)

        # 上下文（HTTP handler 闭包取数）
        class Ctx:
            pass
        self.ctx = Ctx()
        self.ctx.cfg = self.cfg
        self.ctx.host_name = self.host_name
        self.ctx.event_queue = self.event_queue
        self.ctx.tasks = self.tasks
        self.ctx.quota = self.quota
        self.messages = MessageManager(self)
        self.ctx.messages = self.messages

        self.http_error = ""
        try:
            self.http_server, self.http_port = start_http_server(self.ctx)
        except OSError as error:
            self.http_server, self.http_port = None, 0
            self.http_error = str(error)
            network_tools.log.error("HTTP bind range %s–%s failed: %s", HTTP_BASE_PORT,
                                    HTTP_BASE_PORT + 9, error)
        self.discovery = DiscoveryService(
            self.cfg["device_id"], self.host_name, self.http_port,
            self.cfg.get("receive_mode", POLICY_OPEN))
        self.ctx.discovery = self.discovery
        self._diagnostic_running = False
        self._diagnostic_text = "尚未检测"
        self.discovery.include_virtual = bool(self.cfg.get("include_virtual_interfaces", False))
        self.discovery.set_profile({
            "avatar_id": self.cfg.get("avatar_id", ""),
            "eye_color_id": self.cfg.get("eye_color_id", ""),
            "profile_revision": int(self.cfg.get("profile_revision", 0) or 0),
        })
        if self.http_port:
            self.discovery.start()

        self.peers = []
        self.selected_targets = {}      # target_id -> peer dict
        self.pending_files = []
        self.incoming_views = {}
        self.received_chat_cache = None
        self.notification_windows = []
        self.tray_icon = None
        self.nav_badges = {}
        self.msg_selected = None
        self.msg_search_var = tk.StringVar()
        # 成员列表增量渲染：持久 ID -> 行控件映射（禁止整表重建）
        self._member_widgets: dict = {}
        # 批量收件人内联勾选（主窗口内，不使用聊天 Toplevel）
        self._batch_pick: dict = {}
        self._batch_panel_open = False

        self._build_ui()
        self._setup_tray()
        self.root.after_idle(self._sync_auto_start)
        self._refresh_peers()
        self._poll_events()
        root.protocol("WM_DELETE_WINDOW", self._on_close)
        if IS_MAC:
            root.createcommand("tk::mac::ReopenApplication", self._show_window)
            root.createcommand("tk::mac::Quit", self._quit_app)
            root.bind("<Command-o>", lambda _e: (self.show_page("message"), self._pick_files()))
            root.bind("<Command-comma>", lambda _e: self.show_page("settings"))
            # V4.6.8（C7）：macOS 原生快捷键 Command+Q 退出 / Command+W 关闭窗口
            root.bind("<Command-q>", lambda _e: self._quit_app())
            root.bind("<Command-w>", lambda _e: self._on_close())
        _trace("App.__init__ done")

    # ---------- 共享纯色按钮 ----------
    def _btn(self, parent, text, cmd, kind="primary", **kw):
        if flat_widgets is not None:
            gkind = {"soft": "secondary"}.get(kind, kind)
            # 仅保留组件支持的关键字，其余布局参数由 .pack/.grid 承担
            supported = ("height", "width", "anchor", "icon", "disabled", "loading")
            gkw = {k: v for k, v in kw.items() if k in supported}
            return flat_widgets.FlatButton(
                parent, text=text, command=cmd, kind=gkind, **gkw)
        # 退化兜底（组件库不可用时）：实色按钮，无白底
        palette = {
            "primary": (PRIMARY, "#FFFFFF", PRIMARY_DARK),
            "soft": (SOFT_BG, PRIMARY, SOFT_BG),
            "ghost": (BORDER, TEXT, BORDER),
            "danger": (DANGER, "#FFFFFF", "#B91C1C"),
        }
        bg, fg, hover = palette.get(kind, palette["ghost"])
        btn = tk.Button(parent, text=text, command=cmd, bg=bg, fg=fg,
                        activebackground=hover, activeforeground=fg,
                        relief="flat", cursor="hand2", borderwidth=0,
                        font=(UI_FONT, 9), padx=10, pady=5)
        btn._disabled_palette = ("#CBD5E1", "#F1F5F9")
        return btn

    def _setup_ttk_theme(self):
        """统一 ttk 主题：Treeview / 滚动条 / 输入 / 下拉走同一套 token。"""
        try:
            style = ttk.Style(self.root)
            style.theme_use("clam")
            style.configure(".", font=(UI_FONT, 9), background=BG, foreground=TEXT)
            # Treeview
            style.configure("Treeview", background=CARD, foreground=TEXT,
                            fieldbackground=INPUT_BG, rowheight=34,
                            bordercolor=BORDER, relief="flat", padding=2)
            style.map("Treeview",
                      background=[("selected", PRIMARY)],
                      foreground=[("selected", "#FFFFFF")])
            style.configure("Treeview.Heading", background=BG, foreground=TEXT,
                            font=(UI_FONT, 9, "bold"), padding=(8, 6),
                            relief="flat")
            style.map("Treeview.Heading",
                      background=[("active", SOFT_BG)])
            # 滚动条
            style.configure("Vertical.TScrollbar", troughcolor=BG,
                            background=BORDER, bordercolor=BG, arrowcolor=MUTED, arrowsize=9)
            style.configure("Horizontal.TScrollbar", troughcolor=BG,
                            background=BORDER, bordercolor=BG, arrowcolor=MUTED, arrowsize=9)
            style.configure("Horizontal.TProgressbar", troughcolor=SOFT_BG,
                            background=PRIMARY, bordercolor=SOFT_BG, lightcolor=PRIMARY,
                            darkcolor=PRIMARY, thickness=7, borderwidth=0)
            # 输入 / 下拉
            style.configure("TEntry", fieldbackground=INPUT_BG, bordercolor=BORDER,
                            relief="flat", padding=(8, 6))
            style.configure("TCombobox", fieldbackground=INPUT_BG, bordercolor=BORDER,
                            relief="flat", padding=(8, 6), arrowcolor=MUTED)
            style.map("TCombobox",
                      fieldbackground=[("readonly", INPUT_BG)],
                      selectbackground=[("readonly", INPUT_BG)],
                      selectforeground=[("readonly", TEXT)],
                      bordercolor=[("focus", PRIMARY)])
            # 下拉弹层列表统一配色
            for pattern, value in (
                ("*TCombobox*Listbox.background", CARD),
                ("*TCombobox*Listbox.foreground", TEXT),
                ("*TCombobox*Listbox.selectBackground", SOFT_BG),
                ("*TCombobox*Listbox.selectForeground", TEXT),
                ("*TCombobox*Listbox.relief", "flat"),
                ("*TCombobox*Listbox.borderWidth", 0),
            ):
                self.root.option_add(pattern, value)
            # 单选 / 复选（扁平实色指示器，无立体边框）
            style.configure("TRadiobutton", background=BG, foreground=TEXT,
                            fieldbackground=CARD, indicatorcolor=PRIMARY,
                            indicatormargin=4, relief="flat", borderwidth=0,
                            focusthickness=1, focuscolor=PRIMARY)
            style.map("TRadiobutton",
                      background=[("active", BG)],
                      foreground=[("active", TEXT)],
                      indicatorcolor=[("selected", PRIMARY), ("!selected", BORDER)])
            style.configure("TCheckbutton", background=BG, foreground=TEXT,
                            fieldbackground=CARD, indicatorcolor=PRIMARY,
                            indicatormargin=4, relief="flat", borderwidth=0,
                            focusthickness=1, focuscolor=PRIMARY)
            style.map("TCheckbutton",
                      background=[("active", BG)],
                      foreground=[("active", TEXT)],
                      indicatorcolor=[("selected", PRIMARY), ("!selected", BORDER)])
        except Exception:
            pass

    # ---------- 主题管理器 ----------
    def _resolve_theme_mode(self) -> str:
        m = self.cfg.get("theme_mode", "light")
        if m not in THEME_MODES:
            m = "light"
        if m == "system":
            return detect_system_theme()
        return m

    def _apply_theme_palette(self):
        scheme = self._resolve_theme_mode()
        pal = DARK_PALETTE if scheme == "dark" else LIGHT_PALETTE
        globals().update(pal)
        self._apply_component_palette()
        self._apply_menu_theme()
        self._setup_ttk_theme()

    def _apply_menu_theme(self):
        """V4.6.8（C）：所有原生弹出菜单统一扁平配色，随主题切换。"""
        try:
            for pattern, value in (
                ("*Menu.background", CARD), ("*Menu.foreground", TEXT),
                ("*Menu.activeBackground", SOFT_BG), ("*Menu.activeForeground", TEXT),
                ("*Menu.relief", "flat"), ("*Menu.borderWidth", 0),
                ("*Menu.tearOff", 0), ("*Menu.font", (UI_FONT, 9)),
            ):
                self.root.option_add(pattern, value)
        except Exception:
            pass

    def _apply_component_palette(self):
        """同步当前纯色主题。"""
        if flat_widgets is None:
            return
        pal = dict(LIGHT_PALETTE)
        for k in pal:
            if k in globals():
                pal[k] = globals()[k]
        flat_widgets.configure(palette=pal, reduced_motion=True)

    def _on_greeting_change(self, greeting: str):
        """问候语仅更新对应文本，不重建页面、不丢失草稿（规范 13.1）。"""
        lbl = getattr(self, "greeting_label", None)
        if lbl is not None and lbl.winfo_exists():
            lbl.configure(text=f"{greeting} · 开始一次文件传输")

    def set_theme(self, mode: str):
        if mode not in THEME_MODES:
            return
        self.cfg["theme_mode"] = mode
        save_config(self.cfg)
        self._apply_theme_palette()
        self._rebuild_ui()
        self.root.after(200, self._fix_window_bg_brush)
        self.status_var.set(f"✅ 外观主题：{ {'light': '浅色', 'dark': '深色', 'system': '跟随系统'}[mode] }")

    def _rebuild_ui(self):
        """重建外壳时保留当前页面和输入。"""
        active = self._current_page
        active_group = self._settings_group
        file_state = (self.file_tab.get(), self.file_search.get(), self.file_type.get())
        history_selection = self.history_tree.selection()
        history_scroll = self.history_cards.master.yview()[0]
        cards_scroll = self.file_cards.master.yview()[0]
        peers_scroll = self.msg_list.master.yview()[0]
        settings_scroll = self.settings_groups[active_group].master.yview()[0]
        text = self.msg_text.get("1.0", "end-1c")
        chat_position = self.msg_canvas.yview()[0]
        transfer_selection = getattr(self, "transfer_selection", None)
        transfer_filter = self.transfer_filter.get()
        search = self.msg_search_var.get()
        focused = self.root.focus_get()
        focus_name = next((name for name in ("msg_text", "msg_entry", "msg_search",
                                             "pend_box")
                           if getattr(self, name, None) is focused), None)
        for child in list(self.root.winfo_children()):
            child.destroy()
        self.nav_badges = {}
        self.nav_buttons = {}
        self.nav_indicators = {}
        self._member_widgets.clear()
        self._build_ui()
        self.msg_text.insert("1.0", text)
        self.msg_search_var.set(search)
        self.transfer_filter.set(transfer_filter)
        self.file_tab.set(file_state[0])
        self.file_search.set(file_state[1])
        self.file_type.set(file_state[2])
        self._select_file_tab()
        self.history_tree.selection_set([row for row in history_selection if self.history_tree.exists(row)])
        self._show_settings_group(active_group, navigate=False)
        self._refresh_transfer()
        self.transfer_selection = transfer_selection
        self.show_page(active)
        self._render_chat()
        self.root.update_idletasks()
        self.msg_canvas.yview_moveto(chat_position)
        self.history_cards.master.yview_moveto(history_scroll)
        self.file_cards.master.yview_moveto(cards_scroll)
        self.msg_list.master.yview_moveto(peers_scroll)
        self.settings_groups[active_group].master.yview_moveto(settings_scroll)
        if focus_name:
            getattr(self, focus_name).focus_set()

    # ---------- 窗口尺寸 / 位置记忆 ----------
    def _restore_geometry(self):
        g = self.cfg.get("window_geom", "")
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        try:
            if g and ("x" in g or "+" in g):
                self.root.geometry(g)
                self.root.update_idletasks()
                x, y = self.root.winfo_x(), self.root.winfo_y()
                w, h = self.root.winfo_width(), self.root.winfo_height()
                x = max(0, min(x, max(0, sw - w - 16)))
                y = max(0, min(y, max(0, sh - h - 16)))
                self.root.geometry(f"{w}x{h}+{x}+{y}")
                return
        except Exception:
            pass
        self.root.geometry("{}x{}".format(*ui_theme.APP_SIZE))

    def _save_window_geom(self):
        try:
            g = self.root.geometry()
            if g:
                self.cfg["window_geom"] = g
                save_config(self.cfg)
        except Exception:
            pass

    def _setup_window_icon(self):
        try:
            ico = resource_path("app_icon.ico")
            png = resource_path("app_icon.png")
            if IS_WINDOWS and ico.exists():
                # V4.7：不再用 iconbitmap(default=ico)（Tk 取 ICO 首档 16px 当大小图标），
                # 改为 iconphoto 给 32px 窗口图标 + 之后按任务栏真实尺寸 SendMessage 精确设档。
                img = app_icon_photo(32)
                if img is not None:
                    self.root.iconphoto(True, img)
                    self._app_icon_img = img
                self.root.after_idle(self._sync_windows_taskbar_icon, ico)
            elif png.exists():
                img = tk.PhotoImage(file=str(png))
                self.root.iconphoto(False, img)
                self._app_icon_img = img
        except Exception:
            pass

    def _sync_windows_taskbar_icon(self, ico):
        user = ctypes.windll.user32
        user.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
        user.GetAncestor.restype = wintypes.HWND
        user.LoadImageW.argtypes = (wintypes.HINSTANCE, wintypes.LPCWSTR, wintypes.UINT,
                                    ctypes.c_int, ctypes.c_int, wintypes.UINT)
        user.LoadImageW.restype = wintypes.HANDLE
        user.SendMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
        user.SendMessageW.restype = ctypes.c_ssize_t
        hwnd = user.GetAncestor(self.root.winfo_id(), 2)
        if not hwnd:
            return
        # V4.7：修复任务栏图标模糊。
        #  旧逻辑 ICON_BIG 用 SM_CXSMICON(16) 加载，再被任务栏拉伸到 24/32px → 糊。
        #  改为：ICON_BIG 按任务栏按钮真实高度取档（由 SHAppBarMetrics 得到，兜底 DPI 比例），
        #  ICON_SMALL 用 SM_CXSMICON 与 DPI 对齐（高 DPI 下 20/24 而非固定 16）。
        #  LR_LOADTRANSPARENT 不用（会丢 alpha）；用 0x10=LR_LOADFROMFILE 让系统按 ICO 档位精确匹配。
        try:
            user.GetDpiForWindow.argtypes = (wintypes.HWND,)
            user.GetDpiForWindow.restype = wintypes.UINT
            dpi = int(user.GetDpiForWindow(hwnd)) or 96
        except Exception:
            dpi = 96
        scale = dpi / 96.0
        # 任务栏按钮高度：ABM_GETTASKBARPOS → rc；取不到则用 DPI 推算
        big = 0
        try:
            class APPBARDATA(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND),
                            ("uCallbackMessage", wintypes.UINT), ("uEdge", wintypes.UINT),
                            ("rc", wintypes.RECT), ("lParam", ctypes.c_ssize_t)]
            abd = APPBARDATA()
            abd.cbSize = ctypes.sizeof(APPBARDATA)
            shell = ctypes.windll.shell32
            shell.SHAppBarMessage.argtypes = (wintypes.DWORD, ctypes.c_void_p)
            shell.SHAppBarMessage.restype = ctypes.c_size_t
            if shell.SHAppBarMessage(5, ctypes.byref(abd)):  # ABM_GETTASKBARPOS
                th = abd.rc.bottom - abd.rc.top
                if th > 0:
                    # 按钮区约占任务栏高度的 2/3（Win10/11）；向上取到 ICO 档位
                    big = int(th * 2 / 3)
        except Exception:
            pass
        if big <= 0:
            big = int(32 * scale)
        # 吸附到 ICO 已有档位，避免系统二次缩放
        for target in (16, 20, 24, 32, 40, 48, 64, 96, 128, 256):
            if target >= big:
                big = target
                break
        else:
            big = 256
        small = 16 if scale <= 1.0 else (20 if scale <= 1.25 else (24 if scale <= 1.5 else 32))
        for kind, size in ((1, small), (0, big)):  # 先小后大；ICON_SMALL=1, ICON_BIG=0
            icon = user.LoadImageW(None, str(ico), 1, size, size, 0x10)
            if icon:
                user.SendMessageW(hwnd, 0x0080, kind, icon)

    def _set_btn_enabled(self, btn, enabled: bool):
        """按钮禁用/启用态（灰底禁用，避免白底按钮）。"""
        if not btn or not btn.winfo_exists():
            return
        if hasattr(btn, "set_enabled"):
            btn.set_enabled(enabled)
            return
        if enabled:
            btn.configure(state="normal")
        else:
            dbg, dfg = getattr(btn, "_disabled_palette", ("#CBD5E1", "#F1F5F9"))
            btn.configure(state="disabled", bg=dbg, fg=dfg)

    def _card(self, parent, title=None, bg=None, expand=False):
        outer = Surface(parent, bg or CARD, BORDER)
        outer.pack(fill="both" if expand else "x", expand=expand, pady=(0, 14))
        if title:
            tk.Label(outer.body, text=title, bg=bg or CARD, fg=TEXT, font=(UI_FONT, 10, "bold"),
                     anchor="w").pack(fill="x", padx=12, pady=(8, 4))
        return outer, outer.body

    # ---------- 外壳搭建 ----------
    def _build_ui(self):
        self._setup_ttk_theme()
        colors = DARK_PALETTE if self._resolve_theme_mode() == "dark" else LIGHT_PALETTE
        self.shell = AppShell(self.root, colors)
        header = self.shell.header
        # V4.7：修复顶部白边——4.6.10 顶栏去名后 header 行只剩右侧状态，42px 纯白
        # 横贯全宽形成「白边」。改为：高度压到 22px 的细状态条，底色与内容区 BG 一致，
        # 与下方页面无缝衔接；不再有左侧占位块。
        header.configure(bg=BG, height=22)
        self.net_dot = tk.Canvas(header, width=10, height=10, bg=BG, highlightthickness=0)
        self.net_dot.pack(side="right", padx=(0, 14))
        self.net_label = tk.Label(header, text="正在发现设备…", bg=BG, fg=MUTED,
                                  font=(UI_FONT, 8), cursor="hand2", takefocus=True)
        self.net_label.pack(side="right", padx=(0, 6))
        for event in ("<Button-1>", "<Return>", "<space>"):
            self.net_label.bind(event, lambda _event: self._show_settings_group("网络诊断与修复"))
        self._draw_net_dot(False)
        self.body = self.shell
        self.nav_frame = self.shell.navigation
        self.center = self.shell.content
        self.pages, self.page_frames, self.nav_buttons = {}, {}, {}
        self.shell.footer.grid_remove()
        self.status_var = tk.StringVar(value="就绪")
        feedback = tk.Label(header, bg=BG, fg=MUTED, font=(UI_FONT, 8))
        feedback.pack(side="right", padx=12)
        def show_feedback(*_):
            feedback.configure(text=self.status_var.get()[:64])
            timer = getattr(feedback, "timer", None)
            if timer:
                feedback.after_cancel(timer)
            feedback.timer = feedback.after(5000, lambda: feedback.configure(text=""))
        self.status_var.trace_add("write", show_feedback)
        self._build_nav()
        self._build_pages()
        self.root.bind("<MouseWheel>", scroll_at_pointer)

        self.root.bind("<Control-o>", lambda _e: (self.show_page("message"), self._pick_files()))
        # V4.6.10（项 2）：浅色窗口类画刷消除快速切换黑块（重绘由 Tk 自身完成，
        # 不再额外绑 <Map> 触发 update_idletasks，避免事件重入递归）
        self.root.after(300, self._fix_window_bg_brush)

    def _build_logo(self, parent):
        cv = tk.Canvas(parent, width=28, height=32, bg=CARD,
                       highlightthickness=0)
        cv.pack(side="left", padx=(12, 0))
        photo = app_icon_photo(24)
        if photo is not None:
            self._app_logo_img = photo  # 保持生命周期
            cv.create_image(14, 16, image=photo)
        else:
            # 兜底：三节点三角互联（与 master.svg 一致），不再画四向箭头
            cv.create_polygon([10, 10, 26, 10, 18, 28], outline=PRIMARY,
                               width=2, fill="")
            for cx, cy in ((10, 10), (26, 10), (18, 28)):
                cv.create_oval(cx - 3, cy - 3, cx + 3, cy + 3,
                                fill=PRIMARY, outline=PRIMARY)

    def _fix_window_bg_brush(self):
        """V4.6.10（项 2）：Win32 窗口类背景刷默认黑，Tk 重绘间隙露黑底。
        换成与卡片同色的实心画刷，快速最小化/恢复不再闪黑块。"""
        if sys.platform != "win32":
            return
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            hexcol = str(BG).lstrip("#")  # V4.7：画刷与窗口底色 BG 一致
            r, g, b = (int(hexcol[i:i + 2], 16) for i in (0, 2, 4))
            brush = ctypes.windll.gdi32.CreateSolidBrush((b << 16) | (g << 8) | r)
            ctypes.windll.user32.SetClassLongPtrW(hwnd, -10, brush)  # GCLP_HBRBACKGROUND
        except Exception:
            pass

    def _draw_net_dot(self, online: bool):
        self.net_dot.delete("all")
        color = SUCCESS if online else "#CBD5E1"
        self.net_dot.create_oval(0, 0, 9, 9, fill=color, outline=color)

    def _build_nav(self):
        self.nav_buttons = {}
        self.nav_icons = {}
        self.nav_avatar = tk.Label(self.nav_frame, bg=self.nav_frame["bg"], borderwidth=0)
        self.nav_avatar.pack(pady=(14, 10))
        self._refresh_nav_avatar()
        _npal = {k: globals()[k] for k in ("SIDEBAR_BG", "SOFT_BG", "HOVER_BG", "PRIMARY", "MUTED", "DANGER")}
        for key, _, label in NAV_ITEMS:
            button = FlatNavButton(
                self.nav_frame, _npal, key, label,
                icon_source=lambda sel, k=key: self._nav_icon(k, PRIMARY if sel else MUTED),
                command=lambda target=key: self.show_page(target))
            button.pack(side="bottom" if key == "settings" else "top", padx=6, pady=4)
            self.nav_buttons[key] = button

    def _refresh_nav_avatar(self):
        photo = self._avatar_photo(self.cfg, 36)
        self.nav_avatar.configure(image=photo or "", text="" if photo else (self.host_name or "我")[:1])
        self.nav_avatar.photo = photo

    def _nav_icon(self, key, color):
        icon = {"message": "chat", "transfer": "folder", "settings": "settings"}[key]
        # V4.6.9：FlatNavButton 自绘瓦片，这里只返回纯图标
        return ui_icons.photo(self.root, icon, color, 22)

    def _icon_button(self, parent, key, label, command):
        # V4.7.2：工具栏图标按钮统一 32×32 命中区，ghost 透明底 + 圆角悬停
        button = self._btn(parent, "", command, "ghost", width=32, height=32)
        button.image = ui_icons.photo(self.root, key, MUTED, 18)
        button._render()
        ui_icons.tooltip(button, label, DARK_PALETTE if self._resolve_theme_mode() == "dark" else LIGHT_PALETTE)
        return button

    def set_nav_badge(self, key, count):
        if key == "message" and key in self.nav_buttons:
            self.nav_buttons[key].set_badge(count)

    def _build_pages(self):
        for key, _, _ in NAV_ITEMS:
            self.page_frames[key] = frame = tk.Frame(self.center, bg=BG)
            frame.place(relwidth=1, relheight=1)
        self.build_message_page(self.page_frames["message"])
        self._build_file_page(self.page_frames["transfer"])
        self._build_grouped_settings(self.page_frames["settings"])
        self.show_page("message")

    def show_page(self, key):
        key = {"workspace": "message", "receive": "message", "history": "transfer",
               "members": "settings"}.get(key, key)
        self._current_page = key
        self.page_frames[key].tkraise()
        callback = getattr(self, f"on_show_{key}", None)
        if callback:
            callback()
        for nav_key, button in self.nav_buttons.items():
            button.set_selected(key == nav_key)

    def _build_file_page(self, parent):
        parent.configure(bg=CARD)
        top = tk.Frame(parent, bg=CARD)
        top.pack(fill="x", padx=(28, 40), pady=(26, 0))
        tk.Label(top, text="文件", bg=CARD, fg=TEXT, font=(UI_FONT, 18, "bold")).pack(anchor="w")
        tk.Label(top, text="统一管理发送、接收和历史文件", bg=CARD, fg=MUTED).pack(anchor="w", pady=(3, 8))
        tabs = tk.Frame(top, bg=CARD)
        tabs.pack(fill="x", pady=(16, 10))
        self.file_tab = tk.StringVar(value="正在传输")
        self.file_search = tk.StringVar()
        self.file_type = tk.StringVar(value="全部文件类型")
        # V4.7.2（UI 批次①）：四个页签统一为胶囊分段控件，
        # 替代「ghost 按钮 + 下划线 + 原生焦点框」三种形态混排。
        self.file_tabs_widget = flat_widgets.FlatTabs(
            tabs, ("正在传输", "已接收", "已发送", "失败任务"),
            command=self._choose_file_tab) if flat_widgets is not None else None
        if self.file_tabs_widget is not None:
            self.file_tabs_widget.pack(anchor="w")
        else:
            self.file_tabs = {}
            self.file_tab_lines = {}
            for label in ("正在传输", "已接收", "已发送", "失败任务"):
                item = tk.Frame(tabs, bg=CARD)
                item.pack(side="left", padx=(0, 6))
                button = self._btn(item, label, lambda value=label: self._choose_file_tab(value),
                                   "ghost", height=29)
                button.pack(fill="x")
                underline = tk.Frame(item, bg=CARD, height=2)
                underline.pack(fill="x")
                self.file_tab_lines[label] = underline
                self.file_tabs[label] = button
        tk.Frame(top, height=1, bg=BORDER).pack(fill="x")
        filters = tk.Frame(top, bg=CARD)
        filters.pack(fill="x", pady=(16, 12))
        colors = DARK_PALETTE if self._resolve_theme_mode() == "dark" else LIGHT_PALETTE
        search_input(filters, self.file_search, "搜索文件名称", colors, width=35).pack(side="left", ipady=2)
        FlatChoice(filters, textvariable=self.file_type, width=14,
                     values=("全部文件类型", "视频", "图片", "音频", "工程文件", "文档",
                             "字幕", "表格", "压缩包", "文件夹", "其他")).pack(side="right")
        footer = tk.Frame(parent, bg=CARD)
        footer.pack(side="bottom", fill="x", padx=(28, 40), pady=(6, 20))
        self.file_count = tk.Label(footer, bg=CARD, fg=MUTED)
        self.file_count.pack(side="left")
        self._btn(footer, "打开接收目录", self._open_share_dir, "tab_active", height=30).pack(side="right")
        container = tk.Frame(parent, bg=BG)
        container.pack(fill="both", expand=True)
        self.active_file_page = tk.Frame(container, bg=BG)
        self.history_file_page = tk.Frame(container, bg=BG)
        for frame in (self.active_file_page, self.history_file_page):
            frame.place(relwidth=1, relheight=1)
        self.build_transfer_page(self.active_file_page)
        self.build_history_page(self.history_file_page)
        self.file_search.trace_add("write", lambda *_: self._select_file_tab())
        self.file_type.trace_add("write", lambda *_: self._select_file_tab())
        self._select_file_tab()

    def _choose_file_tab(self, label):
        self.file_tab.set(label)
        self._select_file_tab()

    def _select_file_tab(self):
        tab = self.file_tab.get()
        if self.file_tabs_widget is not None:
            self.file_tabs_widget.select(tab)
        else:
            for label, button in self.file_tabs.items():
                button.configure(kind="tab_active" if label == tab else "ghost")
                self.file_tab_lines[label].configure(bg=PRIMARY if label == tab else CARD)
        if tab in ("已接收", "已发送"):
            self.history_filter.set("接收" if tab == "已接收" else "发送")
            self.history_file_page.tkraise()
            self._refresh_history()
            count = len(self.history_tree.get_children())
        else:
            self.active_file_page.tkraise()
            self._refresh_transfer(force=True)
            count = len(self.file_card_rows)
        if tab != "正在传输":
            self.file_count.configure(text=f"{count} 条记录")

    def _build_grouped_settings(self, parent):
        rail = tk.Frame(parent, bg=BG, width=ui_theme.SETTINGS_WIDTH)
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        tk.Label(rail, text="设置", bg=BG, fg=TEXT, font=(UI_FONT, 15, "bold")).pack(anchor="w", padx=24, pady=(24, 12))
        content = tk.Frame(parent, bg=CARD)
        content.pack(side="left", fill="both", expand=True)
        panels = tk.Frame(content, bg=CARD)
        panels.pack(anchor="nw", fill="y", expand=False, padx=(36, 0))
        panels.pack_propagate(False)
        content.bind("<Configure>", lambda event: panels.configure(
            width=min(ui_theme.SETTINGS_MAX_WIDTH, max(1, event.width - 80)),
            height=event.height))
        self.settings_groups = {}
        self.settings_panels = {}
        self.settings_buttons = {}
        for label in ("个人资料", "接收与传输", "局域网设备", "本机信息", "网络诊断与修复", "消息与通知", "外观与常规", "关于软件"):
            frame = tk.Frame(panels, bg=CARD)
            frame.place(relwidth=1, relheight=1)
            self.settings_panels[label] = frame
            self.settings_groups[label] = self._scrolling_content(frame, CARD)
            if label == "本机信息":
                continue
            button = self._btn(rail, "网络诊断" if label == "网络诊断与修复" else label, lambda group=label: self._show_settings_group(group),
                               "rail", width=216, height=38, anchor="w")
            button.pack(pady=3)
            self.settings_buttons[label] = button
        for label in ("接收与传输", "消息与通知", "外观与常规", "关于软件", "局域网设备"):
            tk.Label(self.settings_groups[label], text=label, bg=CARD, fg=TEXT,
                     font=(UI_FONT, 15, "bold")).pack(anchor="w", pady=(26, 18))
        self.build_settings_page(content)
        self.build_members_page(self.settings_groups["局域网设备"])
        self._build_my_device_card(self.settings_groups["本机信息"])
        self._build_network_diagnostics(self.settings_groups["网络诊断与修复"])
        panel = self.settings_groups["个人资料"]
        tk.Label(panel, text="个人资料", bg=CARD, fg=TEXT, font=(UI_FONT, 15, "bold")).pack(anchor="w", pady=(26, 6))
        tk.Label(panel, text="管理你的团队身份和接收状态", bg=CARD, fg=MUTED).pack(anchor="w")
        identity = Surface(panel, CARD, BORDER)
        identity.pack(fill="x", pady=(22, 0))
        identity.configure(height=148)
        identity.pack_propagate(False)
        self.profile_picture = tk.Label(identity.body, bg=CARD, bd=0)
        self.profile_picture.place(x=18, y=18, width=72, height=72)
        self.profile_name = tk.Label(identity.body, bg=CARD, fg=TEXT, font=(UI_FONT, 11, "bold"), anchor="w")
        self.profile_name.place(x=110, y=19, relwidth=.46)
        self.profile_network = tk.Label(identity.body, bg=CARD, fg=MUTED, anchor="w")
        self.profile_network.place(x=110, y=47)
        self._btn(identity.body, "修改资料", self._edit_profile, "outline", width=120, height=32).place(
            relx=1, x=-18, y=24, anchor="ne")
        def section(caption):
            tk.Label(panel, text=caption, bg=CARD, fg=TEXT, font=(UI_FONT, 10, "bold")).pack(anchor="w", pady=(28, 10))
            surface = Surface(panel, CARD, BORDER)
            surface.pack(fill="x")
            return surface.body
        receive = section("接收状态")
        self.policy_dot = tk.Label(receive, text="●", bg=CARD, fg=SUCCESS)
        self.policy_dot.pack(side="left", padx=(18, 0))
        self.profile_policy = tk.Label(receive, bg=CARD, fg=TEXT, anchor="w")
        self.profile_policy.pack(side="left", padx=(2, 18), pady=16)
        options = _make_menu(receive)
        for key, label in POLICY_LABELS.items():
            _menu_add(options, label, lambda mode=key: self._set_policy(mode))
        choice = self._btn(receive, "当前状态  ▾", lambda: self._popup_for_button(options, choice),
                           "tab_active", width=100, height=32)
        choice.pack(side="right", padx=12)
        device = section("本机信息")
        self.profile_address = tk.StringVar()
        self.profile_health = tk.Label(device, bg=CARD, anchor="w")
        for i, (label, value) in enumerate((("设备名称", socket.gethostname()), ("局域网 IPv4", self.profile_address),
                                           ("软件版本", APP_VERSION), ("运行状态", None))):
            tk.Label(device, text=label, bg=CARD, fg=MUTED).grid(row=i, column=0, sticky="w", padx=(18, 70), pady=8)
            widget = self.profile_health if value is None else tk.Label(device, bg=CARD, fg=TEXT,
                        **({"textvariable":value} if isinstance(value, tk.Variable) else {"text":value}))
            widget.grid(row=i, column=1, sticky="w")
        self._btn(device, "详细信息", lambda: self._show_settings_group("本机信息"), "tab_active",
                  height=28).grid(row=0, column=2, sticky="e", padx=12)
        device.grid_columnconfigure(2, weight=1)
        self._refresh_profile_summary()
        self._show_settings_group("个人资料", navigate=False)

    def _refresh_profile_summary(self):
        photo = self._avatar_photo(self.cfg, 72)
        self.profile_picture.configure(image=photo or "", text="" if photo else self.host_name[:1])
        self.profile_picture.photo = photo
        self.profile_name.configure(text=self.host_name)
        broken = self.http_error or self.discovery.listen_error or self.discovery.broadcast_error
        ready = self.http_port and not broken
        self.profile_health.configure(text="正常" if ready else "网络服务异常" if broken else "未监听",
                                      fg=SUCCESS if ready else WARNING)
        self.profile_network.configure(text="本机设备身份 · " + self.net_label.cget("text"))
        self.profile_address.set(getattr(self, "_hardware", ({}, "", ""))[2] or "正在获取地址…")
        self.profile_policy.configure(text=POLICY_LABELS[self.cfg["receive_mode"]])
        self.policy_dot.configure(fg=SUCCESS if self.cfg["receive_mode"] == POLICY_OPEN else WARNING)

    def _edit_profile(self):
        dialog = tk.Toplevel(self.root)
        dialog.withdraw()
        dialog.title("修改资料")
        dialog.configure(bg=CARD)
        dialog.transient(self.root)
        dialog.resizable(False, False)
        profile = tk.Frame(dialog, bg=CARD, padx=24, pady=24)
        profile.pack()
        name = tk.StringVar(value=self.cfg.get("nickname") or self.host_name)
        avatar = tk.StringVar(value=self.cfg.get("avatar_id", "cat"))
        eyes = tk.StringVar(value=self.cfg.get("eye_color_id", "blue"))
        avatars = sorted(item.stem for item in (app_dir().parent / "resources" / "avatars").glob("*.svg"))
        if getattr(sys, "frozen", False):
            avatars = sorted(item.stem for item in (Path(sys._MEIPASS) / "resources" / "avatars").glob("*.svg"))
        preview = tk.Label(profile, bg=BG_TOP, width=74, height=74)
        preview.grid(row=0, column=0, rowspan=3, sticky="n", padx=(0, 18))
        def update_avatar(*_):
            photo = self._avatar_photo({"avatar_id": avatar.get(), "eye_color_id": eyes.get()}, 72)
            preview.configure(image=photo or "", text="" if photo else "头像")
            preview.photo = photo
        for variable in (avatar, eyes):
            variable.trace_add("write", update_avatar)
        update_avatar()
        controls = (("昵称", ttk.Entry(profile, textvariable=name, width=24)),
                    ("内置头像", FlatChoice(profile, textvariable=avatar, values=avatars, width=19, labels=AVATAR_NAMES)),
                    ("眼睛颜色", FlatChoice(profile, textvariable=eyes, width=19,
                                         values=avatar_library.EYE_COLOR_IDS if avatar_library else ("blue",), labels=EYE_COLOR_NAMES)))
        for row, (label, control) in enumerate(controls):
            tk.Label(profile, text=label, bg=BG_TOP, fg=TEXT).grid(row=row, column=1, sticky="w", padx=(0, 10))
            control.grid(row=row, column=2, sticky="w", pady=4)
        def save():
            if self._save_profile(name.get(), avatar.get(), eyes.get()):
                dialog.destroy()
            else:
                messagebox.showwarning("修改资料", self.status_var.get(), parent=dialog)
        self._btn(profile, "保存资料", save, "primary").grid(row=3, column=2, sticky="e", pady=(14, 0))
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.bind("<Return>", lambda _event: save())
        dialog.update_idletasks()
        dialog.geometry(f"+{self.root.winfo_rootx()+(self.root.winfo_width()-dialog.winfo_reqwidth())//2}"
                        f"+{self.root.winfo_rooty()+(self.root.winfo_height()-dialog.winfo_reqheight())//2}")
        dialog.deiconify()
        dialog.grab_set()
        controls[0][1].focus_set()
        return dialog

    def on_show_settings(self):
        if self._settings_group == "个人资料" and not getattr(self, "_hardware", None):
            self._request_hardware()
        self._refresh_members_page()

    def _build_network_diagnostics(self, panel):
        tk.Label(panel, text="网络诊断与修复", bg=CARD, fg=TEXT,
                 font=(UI_FONT, 18, "bold")).pack(anchor="w", padx=18, pady=(14, 4))
        tk.Label(panel, text="分别检查发现广播与文件服务，复测后可复制报告。",
                 bg=CARD, fg=MUTED).pack(anchor="w", padx=18)
        actions = tk.Frame(panel, bg=CARD)
        actions.pack(fill="x", padx=18, pady=10)
        # V4.7.2（UI 批次②）：按钮三级制分组——主操作 1 个 primary，
        # 修复类 2 个 secondary，查看类 4 个 ghost，组间留 16px 呼吸位。
        self.network_detect_button = self._btn(actions, "一键检测", self._diagnose_network, "primary", height=32)
        self.network_detect_button.pack(side="left")
        self.network_repair_button = self._btn(actions, "修复并复测", self._confirm_network_repair, "secondary", height=32)
        self.network_repair_button.pack(side="left", padx=(8, 0))
        self.network_firewall_button = self._btn(actions, "一键防火墙", self._one_click_firewall, "secondary", height=32)
        self.network_firewall_button.pack(side="left", padx=(8, 0))
        self._btn(actions, "重新扫描", self._refresh_peers_now, "ghost", height=32).pack(side="left", padx=(16, 0))
        self._btn(actions, "复制报告", self._copy_network_report, "ghost", height=32).pack(side="left", padx=(4, 0))
        self._btn(actions, "导出报告", self._export_network_report, "ghost", height=32).pack(side="left", padx=(4, 0))
        self._btn(actions, "日志目录", lambda: self._open_path(str(user_data.data_dir())),
                  "ghost", height=32).pack(side="left", padx=(4, 0))
        interface_row = tk.Frame(panel, bg=CARD)
        interface_row.pack(anchor="w", padx=18)
        ToggleSwitch(interface_row, self.discovery.include_virtual, command=self._set_virtual_interfaces).pack(side="left")
        tk.Label(interface_row, text="在发现中包含 VPN 和虚拟网卡", bg=CARD, fg=TEXT).pack(side="left", padx=6)
        self.diagnostic_text = tk.Text(panel, height=17, wrap="word", bg=BG, fg=TEXT,
                                       borderwidth=0, padx=12, pady=10,
                                       font=(UI_FONT, 10), highlightthickness=1,
                                       highlightbackground=BORDER)
        self.diagnostic_text.pack(fill="x", padx=18, pady=12)
        self._show_network_report(self._diagnostic_text)

    def _set_virtual_interfaces(self, enabled):
        if not save_config(dict(self.cfg, include_virtual_interfaces=enabled)):
            self.status_var.set("网卡设置保存失败")
            return
        self.cfg["include_virtual_interfaces"] = enabled
        self.discovery.include_virtual = enabled
        self.discovery.refresh_now()

    def _copy_network_report(self):
        self.root.clipboard_clear()
        self.root.clipboard_append(self._diagnostic_text)
        self.status_var.set("诊断报告已复制")

    def _export_network_report(self):
        """V4.6.8（F）：把当前诊断报告导出为文本文件。"""
        from tkinter import filedialog
        default = f"JDrop网络诊断_{time.strftime('%Y%m%d_%H%M%S')}.txt"
        path = filedialog.asksaveasfilename(
            parent=self.root, title="导出诊断报告", defaultextension=".txt",
            initialfile=default, filetypes=[("文本文件", "*.txt")])
        if not path:
            return
        try:
            header = (f"{APP_NAME} {APP_VERSION}\n设备 ID：{self.cfg['device_id']}\n"
                      f"导出时间：{now_str()}\n{'-'*40}\n")
            Path(path).write_text(header + (self._diagnostic_text or ""), encoding="utf-8")
            self.status_var.set(f"诊断报告已导出：{path}")
        except OSError as error:
            self.status_var.set(f"导出失败：{error}")

    def _one_click_firewall(self):
        """V4.6.8（F）：一键配置防火墙（Win 一次 UAC / Mac 管理员授权）。"""
        if getattr(self, "_firewall_running", False):
            return
        self._firewall_running = True
        self._set_btn_enabled(self.network_firewall_button, False)
        self.status_var.set("正在配置防火墙，请按系统提示完成授权…")
        threading.Thread(target=self._firewall_worker, daemon=True).start()

    def _firewall_worker(self):
        try:
            if IS_MAC:
                app_path = self._mac_app_bundle_path()
                ok, msg = firewall_tools.mac_apply_firewall(app_path)
            else:
                ok, msg = firewall_tools.windows_apply_firewall(
                    sys.executable, DISCOVERY_PORT, HTTP_BASE_PORT, 10)
            extra = ""
            if IS_WINDOWS:
                public = [alias for alias, cat in firewall_tools.windows_network_categories()
                          if cat.lower() == "public"]
                if public:
                    extra = ("；检测到公用网络（" + "、".join(public)
                             + "），建议在系统设置改为专用网络以便发现")
            self.event_queue.put({"type": "firewall_result", "ok": ok, "text": msg + extra})
        except Exception as error:
            log_crash("firewall", error, "_firewall_worker")
            self.event_queue.put({"type": "firewall_result", "ok": False,
                                  "text": f"配置异常：{error}"})

    def _mac_app_bundle_path(self):
        """返回 .app 包路径（打包后）或可执行文件路径（源码运行）。"""
        exe = Path(sys.executable).resolve()
        for parent in exe.parents:
            if parent.suffix == ".app":
                return str(parent)
        return str(exe)

    def _on_firewall_result(self, ok, text):
        self._firewall_running = False
        self._set_btn_enabled(self.network_firewall_button, True)
        self.status_var.set(("✅ " if ok else "⚠ ") + text)
        if IS_MAC:
            if messagebox.askyesno(
                    "本地网络权限",
                    text + "\n\nmacOS 15 及以上还需在「系统设置 → 隐私与安全性 → 本地网络」"
                    "允许本程序，否则无法发现设备。是否现在打开该设置页？",
                    parent=self.root):
                firewall_tools.mac_open_local_network_settings()
        # 修复后自动复检
        self._diagnose_network()

    def _show_network_report(self, report):
        self._diagnostic_text = report
        self.diagnostic_text.configure(state="normal")
        self.diagnostic_text.delete("1.0", "end")
        self.diagnostic_text.insert("1.0", report)
        self.diagnostic_text.configure(state="disabled")

    def _confirm_network_repair(self):
        if self._diagnostic_running:
            return
        if messagebox.askokcancel("修复设备发现",
                                  "重新绑定本程序发现端口并重新枚举网卡，然后复测。"
                                  "现有传输保持运行。", parent=self.root):
            self._diagnose_network(repair=True)

    def _diagnose_network(self, repair=False):
        if self._diagnostic_running:
            return
        self._diagnostic_running = True
        self._show_network_report("正在后台检测…")
        self._set_btn_enabled(self.network_detect_button, False)
        self._set_btn_enabled(self.network_repair_button, False)
        threading.Thread(target=self._network_diagnostic_worker, args=(repair,), daemon=True).start()

    def _network_diagnostic_worker(self, repair):
        from tempfile import TemporaryDirectory
        generation = self.discovery.broadcast_generation
        lines = [f"{APP_NAME} {APP_VERSION} · {now_str()}",
                 f"程序位置：{app_dir()}"]
        service = self.discovery
        try:
            if repair and self.http_port:
                service.restart()
                lines.append("修复：已重启本程序发现线程")
            generation = service.broadcast_generation
            service.refresh_now()
            deadline = time.monotonic() + 8
            while self.http_port and generation == service.broadcast_generation and time.monotonic() < deadline:
                time.sleep(.1)
        except (OSError, RuntimeError) as error:
            lines.append(f"修复失败：{error}")
        lines.append(f"网卡：{len(service.interfaces)} 个 · {service.interface_error or '枚举完成'}")
        for card in service.interfaces:
            lines.append(f"  {card['IP']}/{card['Prefix']} → {card['Broadcast']} · "
                         f"{card.get('Profile') or '配置未知'} · 网关 {card.get('Gateway') or '无'}")
        lines.append(f"UDP 监听 {DISCOVERY_PORT}：{service.listen_error or ('正常' if service.listen_ready else '未启动')}")
        sent = service.broadcast_generation > generation
        lines.append(f"UDP 广播：{service.broadcast_error or ('已发送' if sent else '未确认')} · 已接收 {service.announcements_received} 次")
        lines.append(f"TCP 服务：{self.http_error or (f'监听 0.0.0.0:{self.http_port}' if self.http_port else '未启动')}")
        peers = [p for p in service.snapshot_groups() if not p["id"].startswith("manual:")]
        if peers:
            peer = peers[0]
            try:
                with socket.create_connection((peer["ip"], peer["port"]), timeout=2):
                    pass
                lines.append(f"到 {peer['ip']}:{peer['port']} 的 TCP：可达。请对端验证本机入站。")
            except OSError as error:
                lines.append(f"到 {peer['ip']}:{peer['port']} 的 TCP：不可达（{error}）")
        else:
            lines.append("跨设备 TCP：未检测，暂未发现在线设备。")
        try:
            with TemporaryDirectory(prefix=".probe-", dir=user_data.data_dir()) as probe:
                path = Path(probe) / "test"
                path.write_bytes(b"ok")
                assert path.read_bytes() == b"ok"
            lines.append("数据目录读写：正常")
        except (OSError, AssertionError):
            lines.append("数据目录读写：失败")
        if IS_MAC:
            try:
                result = subprocess.run(["/usr/libexec/ApplicationFirewall/socketfilterfw", "--getglobalstate"],
                                        text=True, capture_output=True, timeout=3)
                lines.append("macOS 防火墙：" + (result.stdout.strip() or "无法获取状态"))
            except (OSError, subprocess.TimeoutExpired):
                lines.append("macOS 防火墙：无法获取状态")
            self.event_queue.put({"type":"network_report", "text":"\n".join(lines)})
            return
        try:
            firewall = network_tools.firewall_summary(sys.executable)
            profiles = ", ".join(f"{item['Name']}={item['Enabled']}"
                                 for item in firewall.get("Profiles", []))
            rules = firewall.get("Rules", [])
            lines.append(f"防火墙配置：{profiles or '未知'}")
            lines.append(f"当前应用的入站规则：{len(rules)} 条"
                         + ("，含阻止规则" if any(str(rule.get("Action")) in ("Block", "4")
                                                    for rule in rules) else ""))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            lines.append("防火墙规则：未能读取，请由网络管理员核对。")
        lines.append("诊断未修改系统规则。公用网络的入站权限请由管理员核对。")
        self.event_queue.put({"type": "network_report", "text": "\n".join(lines)})

    def _show_settings_group(self, group, navigate=True):
        if navigate:
            self.show_page("settings")
        self._settings_group = group
        self.settings_panels[group].tkraise()
        for label, button in self.settings_buttons.items():
            button.configure(kind="secondary" if label == ("个人资料" if group == "本机信息" else group) else "rail")
        if group == "局域网设备":
            self._refresh_members_page()
        elif group in ("个人资料", "本机信息") and (navigate or group == "本机信息") and not getattr(self, "_hardware", None):
            self._request_hardware()

    def _save_profile(self, name, avatar, eyes):
        name = name.strip()
        if not name or len(name) > 40:
            self.status_var.set("昵称应为 1–40 个字符")
            return
        profile = dict(self.cfg, nickname=name, avatar_id=avatar, eye_color_id=eyes,
                       profile_revision=self.cfg.get("profile_revision", 0) + 1)
        if not save_json_atomic(CONFIG_PATH, profile):
            self.status_var.set("保存失败，请检查配置目录")
            return
        self.cfg.update(profile)
        self.host_name = self.discovery.host_name = name
        self.discovery.set_profile(profile)
        self._refresh_nav_avatar()
        self._refresh_profile_summary()
        self.status_var.set("资料已保存")
        return True

    def _refresh_side_bar(self):
        if not hasattr(self, "side_frame"):
            return
        # 消息中心自带会话列表，隐藏重复的全局成员栏
        hide = self.cfg.get("members_hidden", False) \
            or getattr(self, "_current_page", "") != "workspace"
        if hide:
            self.side_frame.grid_remove()
            self.body.grid_columnconfigure(3, minsize=0)
        else:
            self.body.grid_columnconfigure(3, minsize=240)
            self.side_frame.grid()

    # ---------- 右在线成员栏 ----------
    def _build_right_members(self, body):
        side = tk.Frame(body, bg=BG, width=240)
        side.grid(row=0, column=3, sticky="nsew", padx=(4, 8), pady=10)
        self.side_frame = side
        side.pack_propagate(False)
        head = tk.Frame(side, bg=BG)
        head.pack(fill="x", padx=12, pady=(10, 4))
        self.member_count_lbl = tk.Label(head, text="在线成员 0", bg=BG,
                                         fg=TEXT, font=(UI_FONT, 10, "bold"))
        self.member_count_lbl.pack(side="left")
        self.member_search = tk.Entry(side, bg=INPUT_BG, fg=TEXT,
                                      relief="flat", font=(UI_FONT, 9))
        self.member_search.pack(fill="x", padx=12, pady=(0, 6))
        self.member_search.bind("<KeyRelease>", lambda _e: self._render_members())
        self.member_list = tk.Frame(side, bg=BG)
        self.member_list.pack(fill="both", expand=True, padx=8, pady=(0, 8))

    def _apply_layout(self):
        if not hasattr(self, "nav_frame"):
            return
        if self.cfg.get("nav_collapsed"):
            self.nav_frame.grid_remove()
        else:
            self.nav_frame.grid()
        self._refresh_side_bar()

    def _toggle_nav(self):
        self.cfg["nav_collapsed"] = not self.cfg.get("nav_collapsed", False)
        save_config(self.cfg)
        self._apply_layout()

    def _toggle_members(self):
        self.cfg["members_hidden"] = not self.cfg.get("members_hidden", False)
        save_config(self.cfg)
        self._apply_layout()

    def _peer_display(self, p: dict) -> str:
        return self._peer_note(p) or p["name"]

    def _peer_note(self, peer):
        notes = self.cfg.get("notes", {})
        return notes.get(peer["id"], notes.get(peer["ip"], ""))

    def _group_subtitle(self, g: dict) -> str:
        """合并卡副标题：多端点显示端点数 + 代表端点地址。"""
        if g.get("endpoint_count", 1) > 1:
            return f"{g['endpoint_count']} 端点 · {g['ip']}:{g['port']}"
        return f"{g['ip']}:{g['port']}"

    def _avatar_photo(self, peer: dict, size: int = 30):
        """按头像资料白名单渲染内置头像；失败回退字母头像（由调用方画首字符）。"""
        if avatar_library is None:
            return None
        try:
            aid = peer.get("avatar_id") or avatar_library.DEFAULT_AVATAR_ID
            eye = peer.get("eye_color_id") or avatar_library.DEFAULT_EYE_COLOR_ID
            if not avatar_library.is_valid_avatar(aid):
                aid = avatar_library.DEFAULT_AVATAR_ID
            if not avatar_library.is_valid_eye_color(eye):
                eye = avatar_library.DEFAULT_EYE_COLOR_ID
            theme = "dark" if self._resolve_theme_mode() == "dark" else "light"
            key = (aid, eye, theme, size)
            cache = getattr(self, "_avatar_cache", {})
            if key not in cache:
                from PIL import ImageTk
                image = avatar_library.render(aid, size, eye_color_id=eye, theme=theme)
                cache[key] = ImageTk.PhotoImage(image.resize((size, size)), master=self.root)
                self._avatar_cache = cache
            return cache[key]
        except Exception:
            return None

    def _render_members(self):
        """按设备身份更新右侧成员行。"""
        kw = self.member_search.get().strip().lower()
        groups = self.discovery.snapshot_groups()
        notes = self.cfg.get("notes", {})
        current: dict[str, dict] = {}
        online_n = 0
        for g in groups:
            g["display"] = notes.get(g["ip"]) or notes.get(g["id"]) or g["name"]
            if kw and kw not in g["display"].lower() and kw not in g["ip"]:
                continue
            g["online"] = time.time() - g["last"] <= PEER_TIMEOUT
            if g["online"]:
                online_n += 1
            current[g["id"]] = g

        # 清理已不在当前集合的行
        stale = [pid for pid in self._member_widgets if pid not in current]
        for pid in stale:
            w = self._member_widgets.pop(pid)
            try:
                w["frame"].destroy()
            except Exception:
                pass

        self.member_count_lbl.configure(text=f"在线成员 {online_n}")
        for pid, g in current.items():
            self._upsert_member_card(g)
        self.peers = list(current.values())

    def _upsert_member_card(self, p: dict):
        online = p["online"]
        entry = self._member_widgets.get(p["id"])
        selected = p["id"] in self.selected_targets
        if entry is None:
            card = tk.Frame(self.member_list, bg=CARD, cursor="hand2",
                            highlightthickness=1, highlightbackground=BORDER)
            card.pack(fill="x", padx=4, pady=3)
            av = tk.Canvas(card, width=30, height=30, bg=CARD,
                           highlightthickness=0)
            av.pack(side="left", padx=(8, 6), pady=8)
            right = tk.Frame(card, bg=CARD)
            right.pack(side="left", fill="x", expand=True)
            name_row = tk.Frame(right, bg=CARD)
            name_row.pack(fill="x")
            name_lbl = tk.Label(name_row, text=p["display"], bg=CARD,
                                fg=TEXT if online else MUTED, font=(UI_FONT, 9),
                                anchor="w")
            name_lbl.pack(side="left")
            mode_lbl = tk.Label(name_row, text="", bg=CARD, fg=MUTED,
                                font=(UI_FONT, 8))
            mode_lbl.pack(side="left", padx=4)
            check_lbl = tk.Label(name_row, text="", bg=CARD, fg=SUCCESS,
                                 font=(UI_FONT, 10, "bold"))
            check_lbl.pack(side="right", padx=6)
            sub_lbl = tk.Label(right, text=self._group_subtitle(p), bg=CARD,
                               fg=MUTED, font=(UI_FONT, 8), anchor="w")
            sub_lbl.pack(fill="x")
            dot = tk.Canvas(card, width=10, height=10, bg=CARD,
                            highlightthickness=0)
            dot.pack(side="right", padx=8)
            entry = {"frame": card, "avatar": av, "name": name_lbl,
                     "mode": mode_lbl, "check": check_lbl, "sub": sub_lbl,
                     "dot": dot, "photo": None, "right": right, "name_row": name_row}
            self._member_widgets[p["id"]] = entry

            def _toggle(_e=None, pid=p["id"], peer=p):
                if pid in self.selected_targets:
                    self.selected_targets.pop(pid, None)
                else:
                    for other, selected_peer in list(self.selected_targets.items()):
                        if selected_peer["ip"] == peer["ip"]:
                            del self.selected_targets[other]
                    self.selected_targets[pid] = peer
                self._render_members()
                self._refresh_workspace_recipients()
            for w in (card, av, right, name_row):
                w.bind("<Button-1>", _toggle)

        # 增量更新内容与选中态（不重建控件）
        card, av = entry["frame"], entry["avatar"]
        entry["name"].configure(text=p["display"], fg=TEXT if online else MUTED)
        peer_mode = p.get("mode", POLICY_OPEN)
        mode_txt = POLICY_LABELS.get(peer_mode, "") if peer_mode != POLICY_OPEN else ""
        entry["mode"].configure(text=mode_txt)
        entry["check"].configure(text="✓" if selected else "")
        entry["sub"].configure(text=self._group_subtitle(p))
        dot_color = SUCCESS if online else "#CBD5E1"
        entry["dot"].delete("all")
        entry["dot"].create_oval(2, 2, 8, 8, fill=dot_color, outline=dot_color)
        row_bg = SOFT_BG if selected else CARD
        card.configure(highlightbackground=PRIMARY if selected else BORDER, bg=row_bg)
        # V4.7.2：头像圆形底托直接坐在行底色上；选中态整行（含子容器）同色，
        # 不再出现「蓝边白芯」的补丁感。
        for w in (av, entry["right"], entry["name_row"], entry["name"],
                  entry["mode"], entry["check"], entry["sub"], entry["dot"]):
            w.configure(bg=row_bg)
        # 头像：内置头像优先，缺失则首字符
        photo = self._avatar_photo(p)
        av.delete("all")
        if photo is not None:
            entry["photo"] = photo
            av.create_image(15, 15, image=photo)
        else:
            av.create_oval(2, 2, 28, 28, fill=SOFT_BG, outline=SOFT_BG)
            av.create_text(15, 15, text=p["display"][:1], fill=PRIMARY,
                           font=(UI_FONT, 10, "bold"))

    def _refresh_peers(self):
        """设备列表周期刷新（V4.6.7 加固）：after 在 finally 中注册，单次异常不断链。"""
        try:
            self._refresh_peers_once()
        except Exception as error:
            log_crash("poll", error, "_refresh_peers")
        finally:
            try:
                self.root.after(2000, self._refresh_peers)
            except Exception:
                pass

    def _refresh_peers_once(self):
        error = self.http_error or self.discovery.listen_error or self.discovery.broadcast_error
        online = sum(not peer["id"].startswith("manual:") for peer in self.discovery.snapshot_groups())
        state = "发现异常" if error else "局域网已连接" if online else "暂未发现设备"
        self.net_label.configure(text=state)
        self._draw_net_dot(bool(online and not error))
        self._refresh_profile_summary()
        if error and error != getattr(self, "_last_discovery_error", ""):
            self.status_var.set(f"设备发现失败：{error}")
        self._last_discovery_error = error
        if getattr(self, "_current_page", "") == "message":
            self._refresh_msg_list()
            self._refresh_workspace_meta()

    # ---------- 工作台页 ----------
    def _refresh_workspace_meta(self):
        targets = self._communication_targets()
        active = bool(targets)
        has_content = bool(self.pending_files or self.msg_text.get("1.0", "end-1c").strip())
        busy = getattr(self, "_preparing_send", False)
        label = f"发送给 {len(targets)} 台" if len(targets) > 1 else "发送"
        self.send_btn.configure(text="准备中…" if busy else label)
        self._set_btn_enabled(self.send_btn, active and has_content and not busy)
        if not active:
            hint = "先选择接收设备"
        elif not has_content:
            hint = "输入消息或添加文件"
        else:
            hint = f"已选 {len(targets)} 台" if len(targets) > 1 else f"发给 {self._msg_peer_display(targets[0])[:14]}"
            if self.pending_files:
                hint += f" · {len(self.pending_files)} 个附件"
                peers = [self.discovery.resolve_target(pid) for pid in targets]
                offline = sum(peer is None for peer in peers)
                if offline:
                    hint += f" · {offline} 台离线"
                if any(peer and peer.get("mode") in (POLICY_ASK, POLICY_CONDITIONAL) for peer in peers):
                    hint += " · 部分附件可能需审批"
        if not self.msg_text.get("1.0", "end-1c") and self.root.focus_get() is not self.msg_text:
            self.composer_prompt.place(x=2, y=2)
        else:
            self.composer_prompt.place_forget()
        self.send_hint.configure(text="Enter 发送 · Shift + Enter 换行" if active and not has_content else hint)
        if len(targets) > 1 and not self.recipient_review.winfo_manager():
            self.recipient_review.pack(side="right", padx=6, after=self.send_btn)
        elif len(targets) <= 1:
            self.recipient_review.pack_forget()
        if self.pending_files and not self.attachments.winfo_manager():
            self.attachments.pack(fill="x", before=self.msg_text, pady=3)
        elif not self.pending_files:
            self.attachments.pack_forget()

    def build_transfer_page(self, parent):
        parent.configure(bg=CARD)
        card = tk.Frame(parent, bg=CARD)
        card.pack(fill="both", expand=True, padx=(28, 40), pady=(0, 0))
        self.transfer_filter = tk.StringVar(value="全部")
        # V4.6.8（B1）：移除隐藏 Treeview（旧版用 file_id 做行 ID，多目标任务重复插入即崩）。
        # 选中态改为轻量复合键 "task_id:file_id"，由文件卡片点击维护。
        self.transfer_selection = None
        self.file_cards = self._scrolling_content(card, CARD)
        self.file_card_rows = {}
        ops = tk.Frame(card, bg=CARD)
        self.task_action = self._btn(ops, "任务操作", None, "primary")

        self.task_cancel = self._btn(ops, "取消任务", self._op_cancel, "ghost")

        self._refresh_transfer()

    def _selected_task(self):
        key = getattr(self, "transfer_selection", None)
        if not key or ":" not in key:
            return None, None
        task_id, fid = key.split(":", 1)
        t = self.tasks.get(task_id)
        if t and any(f["file_id"] == fid for f in t["files"]):
            return t, fid
        return None, None

    def _op_cancel(self, task_id=None):
        t = self.tasks.get(task_id) if task_id else self._selected_task()[0]
        if not t:
            return
        self.engine.request_cancel(t["task_id"])
        self.tasks.update(t["task_id"], status=STATUS_CANCELLED)

    def _op_pause_resume(self, task_id=None):
        t = self.tasks.get(task_id) if task_id else self._selected_task()[0]
        if not t or t["direction"] != "send":
            return
        if t["status"] == STATUS_PAUSED:
            self.engine.toggle_pause(t["task_id"], False)
            self.tasks.update(t["task_id"], status="传输中")
        elif t["status"] == "传输中":
            self.engine.toggle_pause(t["task_id"], True)
            self.tasks.update(t["task_id"], status=STATUS_PAUSED)

    def _op_retry(self, task_id=None):
        t = self.tasks.get(task_id) if task_id else self._selected_task()[0]
        if not t:
            return
        self.tasks.retry_task(t["task_id"])
        self.engine.start_task(self.tasks.get(t["task_id"]))

    def _op_revoke(self, task_id=None):
        t = self.tasks.get(task_id) if task_id else self._selected_task()[0]
        if not t:
            return
        if t.get("target_ip"):
            try:
                http_post_json(t["target_ip"], t["target_port"],
                               "/api/request/callback", {
                    "task_id": t["task_id"], "to_id": t.get("target_id", ""),
                    "decision": "deny"})
            except Exception as error:
                network_tools.log.warning("revoke callback %s failed: %s",
                                          t["task_id"], error)
        self.tasks.mark_request_state(t["task_id"], "已撤销")
        self.tasks.update(t["task_id"], status=STATUS_REFUSED, message="发送方已撤销申请")

    def _visible_transfer_files(self):
        filt = self.transfer_filter.get()
        tab = self.file_tab.get()
        query = self.file_search.get().strip().lower()
        category = self.file_type.get()
        for t in sorted([*self.tasks.all_tasks(), *self.incoming_views.values()], key=lambda x: x.get("updated", ""),
                        reverse=True):
            if filt == "发送" and t["direction"] != "send":
                continue
            if filt == "接收" and t["direction"] != "receive":
                continue
            if tab == "失败任务":
                if t["status"] != STATUS_FAILED:
                    continue
            elif t["status"] in ("已完成", STATUS_FAILED, STATUS_CANCELLED, STATUS_REFUSED, STATUS_RECALLED):
                continue
            for f in t["files"]:
                if query and query not in f["name"].lower():
                    continue
                if category != "全部文件类型" and file_categories and category != file_categories.CATEGORY_NAMES.get(
                        file_categories.classify(f["name"]), "其他"):
                    continue
                yield t, f

    def _refresh_transfer(self, force=False):
        # V4.6.8（B3）：只在文件页可见时刷新；隐藏页不做无用功。
        # 用户主动切页签（force=True）始终渲染。
        if not force and getattr(self, "_current_page", "") != "transfer":
            return
        visible = list(self._visible_transfer_files())
        self._refresh_task_actions()
        self._render_file_cards(visible)
        if self.file_tab.get() not in ("已接收", "已发送"):
            count = len({task["task_id"] for task, _ in visible})
            if self.file_tab.get() == "正在传输":
                if self.file_tabs_widget is not None:
                    self.file_tabs_widget.set_text("正在传输", f"正在传输 {count}")
                else:
                    self.file_tabs["正在传输"].configure(text=f"正在传输 {count}")
            self.file_count.configure(text=f"正在进行 {count} 个任务" if self.file_tab.get() == "正在传输" else f"{len(visible)} 条记录")

    def _task_file_local_path(self, task, file):
        """V4.6.9（第 9 项）：返回任务文件在本机的落盘路径；不存在/未完成返回 None。"""
        try:
            fid = str(file.get("file_id", ""))
            if task.get("direction") != "receive" or not fid.startswith("recv:"):
                # 发送方向：源文件仍在本机则允许打开
                if task.get("direction") == "send":
                    src = file.get("path") or task.get("source_path") or ""
                    return src if src and Path(src).exists() else None
                return None
            if file.get("status") not in ("已完成", None) and task.get("status") != "已完成":
                return None
            rid = fid[5:]
            records = load_json(RECV_RECORDS_PATH, {})
            rec = records.get(rid)
            if not rec or not rec.get("path"):
                return None
            return rec["path"] if Path(rec["path"]).exists() else None
        except (OSError, ValueError, TypeError):
            return None

    def _task_controls(self, task):
        if task["direction"] != "send":
            return []
        state = task["status"]
        if task.get("request_state") == "等待确认":
            return [("撤销申请", self._op_revoke)]
        if state == STATUS_FAILED:
            return [("重试", self._op_retry)]
        if state in ("传输中", STATUS_PAUSED):
            return [("继续" if state == STATUS_PAUSED else "暂停", self._op_pause_resume),
                    ("取消", self._op_cancel)]
        if state in ("排队", STATUS_RECONNECT):
            return [("取消", self._op_cancel)]
        return []

    def _task_row(self, parent, compact=False):
        row = Surface(parent, CARD, BORDER)
        row.compact = compact
        if compact:
            row.configure(width=380, height=104)
            row.pack_propagate(False)
        body = row.body
        body.grid_columnconfigure(1, weight=1)
        row.icon = tk.Label(body, bg=SOFT_BG, bd=0)
        row.icon.grid(row=0, column=0, rowspan=2, padx=(10, 14), sticky="nw", pady=(9, 0))
        title = tk.Label(body, bg=CARD, fg=TEXT, font=(UI_FONT, 10, "bold"), anchor="w")
        title.grid(row=0, column=1, sticky="ew", pady=(9, 0))
        detail = tk.Label(body, bg=CARD, fg=MUTED, font=(UI_FONT, 8), anchor="w")
        detail.grid(row=1, column=1, sticky="ew")
        controls = tk.Frame(body, bg=CARD)
        controls.grid(row=0, column=2, rowspan=2, padx=(4, 10))
        meter = tk.Frame(body, bg=CARD)
        meter.grid(row=2, column=0 if compact else 1, columnspan=3 if compact else 1,
                   sticky="ew", padx=(10 if compact else 0, 10), pady=(4, 8))
        row.percent = tk.Label(meter, fg=PRIMARY, bg=CARD, font=(UI_FONT, 8))
        row.percent.pack(side="right", padx=(8, 0))
        progress = ProgressStrip(meter, BORDER, PRIMARY)
        progress.pack(side="left", fill="x", expand=True)
        row.parts = title, detail, progress, controls
        row.action_signature = None
        return row

    def _update_task_row(self, row, task, file):
        title, detail, progress, controls = row.parts
        actions = self._task_controls(task)
        signature = (tuple(label for label, _ in actions),
                     self._task_file_local_path(task, file) if row.compact else None)
        if row.action_signature != signature:
            for child in controls.winfo_children():
                child.destroy()
            menu = None
            if row.compact and actions:
                menu = _make_menu(controls)
                self._btn(controls, "···", lambda: self._popup_for_button(menu, controls),
                          "ghost", width=32, height=28).pack()
            # V4.6.9（第 9 项）：对话卡片内直接打开已落盘的接收文件 / 所在文件夹
            if row.compact:
                local = self._task_file_local_path(task, file)
                if local:
                    file_btn = self._btn(controls, "", lambda pp=local: self._open_path(pp), "ghost", width=30, height=28)
                    file_btn.image = ui_icons.photo(self.root, "external", PRIMARY, 16)
                    file_btn._render()
                    ui_icons.tooltip(file_btn, "打开文件", DARK_PALETTE if self._resolve_theme_mode() == "dark" else LIGHT_PALETTE)
                    file_btn.pack(side="left", padx=(4, 2))
                    dir_btn = self._btn(controls, "", lambda pp=local: self._open_dir_of(pp), "ghost", width=30, height=28)
                    dir_btn.image = ui_icons.photo(self.root, "folder", MUTED, 16)
                    dir_btn._render()
                    ui_icons.tooltip(dir_btn, "打开所在文件夹", DARK_PALETTE if self._resolve_theme_mode() == "dark" else LIGHT_PALETTE)
                    dir_btn.pack(side="left", padx=(0, 4))
            for label, action in actions:
                command = lambda tid=task["task_id"], fn=action: self._run_task_action(tid, fn)
                if menu is not None:
                    menu.add_command(label=label, command=command)
                else:
                    self._btn(controls, label, command, "soft", width=64, height=30).pack(side="left", padx=4)
            row.action_signature = signature
        # V4.6.8（B3/D4）：内容签名比对——只有变化的控件才 configure，
        # 传输中 200ms 心跳通常只动进度条与速度文字，其余零重绘。
        size = file.get("size", 0)
        speed = file.get("speed") or 0
        state = file.get("status") if file.get("status") == "已完成" else task["status"]
        pct = 100 if state == "已完成" else min(100, round(file.get("done_bytes", 0)*100/size)) if size else 0
        kind = file_categories.classify(file["name"]) if file_categories else ""
        icon_kind = {"video":"video", "archive":"archive"}.get(kind, "file")
        direction = "发送给" if task["direction"] == "send" else "来自"
        fields = [] if row.compact else [f"{direction} {task['target_name']}"]
        fields.append(human_size(size))
        if speed:
            fields.append(f"{human_size(speed)}/s")
        if state != "传输中" or not speed:
            fields.append(state)
        if speed and file.get("eta") is not None:
            fields.append(f"剩余约 {round(file['eta'])} 秒")
        if state == STATUS_FAILED and task.get("message"):
            fields.append(task["message"])
        detail_text = " · ".join(fields)
        sig = (file["name"], detail_text, pct, icon_kind, state == "已完成")
        previous = getattr(row, "_content_sig", None)
        if previous is None or previous[0] != sig[0]:
            title.configure(text=file["name"])
        if previous is None or previous[3] != sig[3]:
            image = ui_icons.photo(self.root, icon_kind, PRIMARY, 24)
            row.icon.configure(image=image, width=44, height=46)
        if previous is None or previous[1] != sig[1]:
            detail.configure(text=detail_text)
        if previous is None or previous[2] != sig[2]:
            row.percent.configure(text=f"{pct}%")
            progress.set_value(pct)
        # V4.6.9 G：对话卡完成后收起进度条与百分比（100% 已是既成事实，不再是状态），卡片收紧
        if row.compact and (previous is None or previous[4] != sig[4]):
            meter = progress.master
            if sig[4]:
                meter.grid_remove()
                row.configure(height=72)
            else:
                meter.grid()
                row.configure(height=104)
        row._content_sig = sig

    def _render_file_cards(self, visible):
        # V4.6.8（B2）：复合键 task_id:file_id —— 同一文件发多个目标不再互相覆盖。
        tasks = {f"{task['task_id']}:{file['file_id']}": (task, file) for task, file in visible}
        ids = list(tasks)
        rows = self.file_card_rows
        for key in set(rows) - set(ids):
            rows.pop(key).destroy()
        if getattr(self, "transfer_selection", None) not in tasks:
            self.transfer_selection = None
        if not hasattr(self.file_cards, "empty"):
            self.file_cards.empty = tk.Label(self.file_cards, text="暂无记录", bg=CARD, fg=MUTED)
        if ids:
            self.file_cards.empty.pack_forget()
        else:
            self.file_cards.empty.pack(pady=20)
        for key in ids:
            if key not in rows:
                row = rows[key] = self._task_row(self.file_cards)
                row.pack(fill="x", pady=(6, 8))
                row.bind("<Button-1>", lambda _e, k=key: self._select_transfer_row(k), add="+")
            self._update_task_row(rows[key], *tasks[key])

    def _select_transfer_row(self, key):
        self.transfer_selection = key
        self._refresh_task_actions()

    def _run_task_action(self, task_id, command):
        command(task_id)
        self._refresh_transfer()
        self._render_chat()

    # ---------- 接收中心页 ----------
    def build_receive_page(self, parent):
        wrap = tk.Frame(parent, bg=BG)
        wrap.pack(fill="both", expand=True, padx=16, pady=12)
        _, req_card = self._card(wrap, "待处理申请")
        self.request_box = tk.Frame(req_card, bg=CARD)
        self.request_box.pack(fill="x", padx=12, pady=(4, 10))
        _, rec_card = self._card(wrap, "已接收文件")
        self.receive_box = tk.Frame(rec_card, bg=CARD)
        self.receive_box.pack(fill="both", expand=True, padx=12, pady=(4, 10))
        self._refresh_receive()

    def _refresh_receive(self):
        requests = [r for r in load_requests()
                    if r.get("state") == "等待确认" and r.get("from_id") == self.msg_selected]
        request_rows = getattr(self.request_box, "rows", {})
        active = {r.get("request_id") or r["task_id"] for r in requests}
        if not active:
            active.add(None)
        for key in set(request_rows) - active:
            request_rows.pop(key).destroy()
        self.request_box.rows = request_rows
        for r in requests:
            key = r.get("request_id") or r["task_id"]
            if key in request_rows:
                continue
            row = tk.Frame(self.request_box, bg=CARD)
            request_rows[key] = row
            row.pack(fill="x", pady=4)
            names = "、".join(f["name"] for f in r.get("files", []))
            tk.Label(row, text=f"{r['from_name']}：{names}", bg=CARD, fg=TEXT,
                     font=(UI_FONT, 9), anchor="w").pack(side="left")
            ops = tk.Frame(row, bg=CARD)
            ops.pack(side="right")
            self._btn(ops, "允许本次", lambda rr=r: self._allow_request(rr),
                      "primary").pack(side="left", padx=3)
            self._btn(ops, "拒绝", lambda rr=r: self._respond_request(rr, "deny"),
                      "danger").pack(side="left", padx=3)

        records = load_json(RECV_RECORDS_PATH, {})
        record_rows = getattr(self.receive_box, "rows", {})
        self.receive_box.rows = record_rows
        active = set(records) or {None}
        for key in set(record_rows) - active:
            record_rows.pop(key)[1].destroy()
        items = sorted(records.items(), key=lambda item: item[1].get("time", ""), reverse=True)
        if not items and None not in record_rows:
            empty = tk.Label(self.receive_box, text="暂无接收文件", bg=CARD, fg=MUTED,
                             font=(UI_FONT, 9))
            empty.pack(anchor="w", pady=6)
            record_rows[None] = (None, empty)
        for key, rec in items:
            unread = rec.get("unread")
            rec_path = rec.get("path", "")
            missing = not rec_path or not Path(rec_path).exists()
            signature = (rec, missing)
            previous = record_rows.get(key)
            if previous and previous[0] == signature:
                continue
            row = tk.Frame(self.receive_box, bg=CARD)
            siblings = self.receive_box.pack_slaves()
            if previous:
                row.pack(fill="x", pady=3, before=previous[1])
                previous[1].destroy()
            elif siblings:
                row.pack(fill="x", pady=3, before=siblings[0])
            else:
                row.pack(fill="x", pady=3)
            record_rows[key] = (signature, row)
            name_txt = rec["name"] + ("（文件已缺失）" if missing else "")
            tk.Label(row, text=("● " if unread else "  ") + name_txt, bg=CARD,
                     fg=MUTED if missing else TEXT, font=(UI_FONT, 9),
                     anchor="w").pack(side="left")
            tk.Label(row, text=f"{rec.get('from', '')} · {rec.get('time', '')} · {human_size(rec.get('size', 0))}",
                     bg=CARD, fg=MUTED, font=(UI_FONT, 8)).pack(side="left", padx=8)
            ops = tk.Frame(row, bg=CARD)
            ops.pack(side="right")
            if not missing:
                self._btn(ops, "打开", lambda p=rec_path: self._open_path(p),
                          "soft").pack(side="left", padx=3)
                self._btn(ops, "目录", lambda p=rec_path: self._open_dir_of(p),
                          "ghost").pack(side="left", padx=3)
            self._btn(ops, "复制路径", lambda p=rec_path: self._copy_path(p),
                      "ghost").pack(side="left", padx=3)
            self._btn(ops, "已读", lambda rid=rec: self._mark_read(rid),
                      "ghost").pack(side="left", padx=3)

    def on_show_receive(self):
        self._refresh_receive()

    def _allow_request(self, req: dict):
        # 允许本次：本地创建单次授权（绑定设备+任务+清单摘要+容量+有效期），再回调发送方
        files = req.get("files", [])
        grant = create_grant(req["task_id"], req["from_id"],
                             self.cfg["device_id"], files,
                             message=str(req.get("message", "")))
        peer = self.discovery.get_peer(req["from_id"])
        if not peer:
            messagebox.showwarning(APP_NAME, "发送方当前离线，授权已本地保留")
            return
        try:
            http_post_json(peer["ip"], peer["port"], "/api/request/callback", {
                "task_id": req["task_id"], "to_id": self.cfg["device_id"],
                "decision": "allow", "grant_id": grant["grant_id"]})
        except Exception as e:
            messagebox.showwarning(APP_NAME, f"回调失败：{e}")
            return
        req["state"] = "已允许"
        save_requests([r for r in load_requests() if r["task_id"] != req["task_id"]])
        self._refresh_receive()

    def _respond_request(self, req: dict, decision: str):
        if decision == "later":
            return
        peer = self.discovery.get_peer(req["from_id"])
        if peer:
            try:
                http_post_json(peer["ip"], peer["port"], "/api/request/callback", {
                    "task_id": req["task_id"], "to_id": self.cfg["device_id"],
                    "decision": decision})
            except Exception as error:
                network_tools.log.warning("callback %s -> %s failed: %s",
                                          decision, req["from_id"], error)
        state = {"deny": "已拒绝", "later": "等待确认"}[decision]
        req["state"] = state
        save_requests([r for r in load_requests() if r["task_id"] != req["task_id"]])
        self._refresh_receive()

    def _mark_read(self, rec: dict):
        records = load_json(RECV_RECORDS_PATH, {})
        r = records.get(rec.get("id") or rec.get("file_id"))
        if r:
            r["unread"] = False
            save_json_atomic(RECV_RECORDS_PATH, records)
        self._refresh_receive()

    # ---------- 消息中心页（契约第 8.3 节） ----------
    def build_message_page(self, parent):
        wrap = tk.Frame(parent, bg=BG)
        wrap.pack(fill="both", expand=True, padx=0, pady=0)

        # 左：会话列表（260）
        left = tk.Frame(wrap, width=ui_theme.LIST_WIDTH, bg=BG_TOP)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        def resize_member_list(event):
            width = ui_theme.LIST_WIDTH_MIN if event.width < 1060 else ui_theme.LIST_WIDTH
            if int(left.cget("width")) != width:
                left.configure(width=width)
        wrap.bind("<Configure>", resize_member_list)
        left_body = left
        tk.Label(left, text="消息", bg=BG_TOP, fg=TEXT, font=(UI_FONT, 14, "bold")).pack(anchor="w", padx=16, pady=(12, 0))
        head = tk.Frame(left_body, bg=BG_TOP)
        head.pack(fill="x", padx=16, pady=(10, 8))
        options = _make_menu(head)
        _menu_add(options, "刷新同事", self._refresh_peers_now)
        _menu_add(options, "多选群发", self._toggle_batch_panel)
        _menu_add(options, "手动连接", self._add_manual_peer)
        add = self._btn(head, "＋", lambda: self._popup_for_button(options, add), "ghost", width=34, height=34)
        add.pack(side="right", padx=(8, 0))
        colors = DARK_PALETTE if self._resolve_theme_mode() == "dark" else LIGHT_PALETTE
        self.msg_search = search_input(head, self.msg_search_var, "搜索成员或消息", colors, width=9)
        self.msg_search.pack(side="left", fill="x", expand=True)
        self._msg_search_debounce = None
        def _debounced_refresh(*_a):
            if self._msg_search_debounce is not None:
                try: self.root.after_cancel(self._msg_search_debounce)
                except Exception: pass
            self._msg_search_debounce = self.root.after(150, self._refresh_msg_list)
        trace = self.msg_search_var.trace_add("write", _debounced_refresh)
        self.msg_search.bind("<Destroy>", lambda _event: self.msg_search_var.trace_remove("write", trace), add="+")
        self.member_summary = tk.Label(left_body, bg=BG_TOP, fg=MUTED, anchor="w")
        self.member_summary.pack(fill="x", padx=14, pady=(2, 8))
        # V4.7.2：原生 cascade 子菜单拍平为「接收状态 · ××」条目 + 分隔线
        if hasattr(options, "add_separator"):
            options.add_separator()
        for mode, caption in POLICY_LABELS.items():
            _menu_add(options, f"接收状态 · {caption}", lambda value=mode: self._set_policy(value))
        self._message_list_area = tk.Frame(left_body, bg=BG_TOP)
        self._message_list_area.pack(fill="both", expand=True)
        self.msg_list = self._scrolling_content(self._message_list_area, BG_TOP)
        # 群发内联面板（主窗口内，不使用聊天 Toplevel）
        self._batch_panel_open = False
        self._batch_panel = tk.Frame(left_body, bg=BG_TOP, highlightthickness=1,
                                     highlightbackground=BORDER)

        # 右：聊天窗
        right = tk.Frame(wrap, bg=BG)
        right.pack(side="left", fill="both", expand=True)
        right_body = right
        right_body.grid_columnconfigure(0, weight=1)
        right_body.grid_rowconfigure(2, weight=1)
        self.msg_chat_head = tk.Frame(right_body, bg=CARD_TOP, height=ui_theme.TOOLBAR_HEIGHT)
        self.msg_chat_head.grid(row=0, column=0, sticky="ew")
        self.msg_chat_head.pack_propagate(False)
        identity = tk.Frame(self.msg_chat_head, bg=CARD)
        identity.pack(side="left", padx=24)
        self.msg_chat_head_label = tk.Label(
            identity, text="选择会话开始聊天", bg=CARD, fg=TEXT,
            font=(UI_FONT, 10, "bold"))
        self.msg_chat_head_label.pack(anchor="w")
        menu = _make_menu(self.msg_chat_head)
        _menu_add(menu, "编辑设备备注", self._note_current_peer)
        _menu_add(menu, "清空当前会话", self._clear_current_conversation)
        more = self._btn(self.msg_chat_head, "···", lambda: self._popup_for_button(menu, more),
                         "ghost", width=34, height=30)
        more.pack(side="right", padx=ui_theme.CONTENT_PAD_X)
        self.chat_presence = tk.Label(identity, bg=CARD, fg=MUTED, font=(UI_FONT, 8))
        self.chat_presence.pack(anchor="w")
        self.request_box = tk.Frame(right_body, bg=CARD)
        self.request_box.grid(row=1, column=0, sticky="ew")
        self.receive_box = tk.Frame(right_body, bg=CARD)

        chat_wrap = tk.Frame(right_body, bg=CHAT_BG)
        chat_wrap.grid(row=2, column=0, sticky="nsew")
        self.msg_canvas = tk.Canvas(chat_wrap, bg=CHAT_BG, highlightthickness=0)
        vsb = ttk.Scrollbar(chat_wrap, orient="vertical",
                            command=self.msg_canvas.yview)
        adaptive_scrollbar(self.msg_canvas, vsb)
        vsb.pack(side="right", fill="y")
        self.msg_canvas.pack(side="left", fill="both", expand=True)
        # V4.6.9 A：会话视图缓存池。host 固定在 canvas window 中，每个会话一个
        # 独立 Frame 以 grid(row=0,column=0,sticky=nsew) 叠放，切换仅 grid_remove/grid。
        self.msg_chat_host = tk.Frame(self.msg_canvas, bg=CHAT_BG)
        self.msg_canvas._scroll_canvas = self.msg_canvas
        self.msg_chat_host._scroll_canvas = self.msg_canvas
        self._chat_views = {}                # conv_id -> Frame
        self._chat_scroll_pos = {}           # conv_id -> float (yview first)
        self.msg_chat_frame = self._chat_view("__none__")
        chat_window = self.msg_canvas.create_window(
            (0, 0), window=self.msg_chat_host, anchor="nw")
        self.msg_canvas.bind("<Configure>", lambda event: self.msg_canvas.itemconfigure(
            chat_window, width=event.width))
        self.msg_chat_host.bind(
            "<Configure>",
            lambda e: self.msg_canvas.configure(
                scrollregion=self.msg_canvas.bbox("all")))
        # V4.6.10（项 4）：回到底部悬浮钮，离开底部时出现
        self._back_bottom = flat_widgets.FlatButton(
            chat_wrap, text="↓ 回到底部", kind="soft", height=28, width=96,
            command=lambda: self.msg_canvas.yview_moveto(1.0)) if flat_widgets else None
        if self._back_bottom is not None:
            self._back_bottom.place(relx=1.0, x=-18, rely=1.0, y=-14, anchor="se")
            self._back_bottom.place_forget()
        _orig_set = vsb.set
        def _scroll_set(first, last):
            _orig_set(first, last)
            if self._back_bottom is not None:
                try:
                    if float(last) < 0.985 and self.msg_canvas.bbox("all"):
                        self._back_bottom.place(relx=1.0, x=-18, rely=1.0, y=-14, anchor="se")
                    else:
                        self._back_bottom.place_forget()
                except Exception:
                    pass
        self.msg_canvas.configure(yscrollcommand=_scroll_set)

        # V4.7.2（UI 批次②）：输入区整体收进圆角容器（INPUT_BG 底 + 细描边），
        # 工具栏 / 提示 / 发送键都在容器内，消除大留白与「漂浮控件」感。
        input_box = tk.Frame(right_body, bg=CHAT_BG)
        input_box.grid(row=3, column=0, sticky="ew")
        composer = Surface(input_box, INPUT_BG, BORDER, radius=10)
        composer.pack(fill="x", padx=16, pady=(8, 12))
        inner = composer.body
        footer = tk.Frame(inner, bg=INPUT_BG)
        footer.pack(side="bottom", fill="x", padx=4, pady=(2, 4))
        tools = tk.Frame(footer, bg=INPUT_BG)
        tools.pack(side="left", padx=(0, 8))
        emoji_button = self._icon_button(tools, "smile", "插入表情",
                                          lambda: self._show_emoji_picker(emoji_button))
        emoji_button.pack(side="left")
        self._icon_button(tools, "folder", "选择文件夹", self._pick_folder).pack(side="left", padx=4)
        self._icon_button(tools, "file", "选择文件", self._pick_files).pack(side="left")
        self.attachments = tk.Frame(inner, bg=INPUT_BG)
        side = tk.Frame(self.attachments, bg=INPUT_BG)
        side.pack(side="right")
        self._btn(side, "移除", self._remove_pending, "ghost", width=56, height=28).pack(side="left")
        self._btn(side, "清空", self._clear_pending, "ghost", width=56, height=28).pack(side="left")
        scrollbar = ttk.Scrollbar(self.attachments, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        _pend_pal = {k: globals()[k] for k in ("CARD", "TEXT", "PRIMARY", "SOFT_BG", "HOVER_BG", "BORDER", "MUTED")}
        _pend_pal["CARD"] = INPUT_BG
        self.pend_box = FlatListBox(self.attachments, _pend_pal, height=3, yscrollcommand=scrollbar.set)
        self.pend_box.pack(side="left", fill="x", expand=True)
        scrollbar.configure(command=self.pend_box.yview)
        self.msg_text = tk.Text(inner, height=3, bg=INPUT_BG, fg=TEXT, relief="flat",
                                font=(UI_FONT, 10), wrap="word", insertbackground=TEXT, insertwidth=2)
        self.msg_text.pack(fill="x", padx=4, pady=(4, 2))
        self.composer_prompt = tk.Label(self.msg_text, text="输入消息，或将文件拖到这里…",
                                        bg=INPUT_BG, fg=MUTED, cursor="xterm")
        self.composer_prompt.bind("<Button-1>", lambda _e: self.msg_text.focus_set())
        self.msg_text.bind("<Button-1>", self._composer_click)
        self.msg_text.bind("<FocusIn>", lambda _e: self.composer_prompt.place_forget())
        self.msg_text.bind("<FocusOut>", lambda _e: self._refresh_workspace_meta())
        self.msg_text.bind("<Return>", self._on_msg_return)
        self.msg_text.bind("<<Modified>>", self._on_composer_modified)
        # V4.6.9 B：grapheme 感知编辑——Backspace/Delete 按完整 emoji 簇删除
        self.msg_text.bind("<BackSpace>", self._composer_backspace)
        self.msg_text.bind("<Delete>", self._composer_delete)
        self.msg_text.bind("<Control-BackSpace>", self._composer_ctrl_backspace)
        self.msg_text.bind("<Left>", lambda _e: self._composer_move(-1))
        self.msg_text.bind("<Right>", lambda _e: self._composer_move(1))
        if DND_FILES:
            for widget in (self.msg_text, self.msg_canvas):
                widget.drop_target_register(DND_FILES)
                widget.dnd_bind("<<Drop>>", self._drop_pending)
        self.send_btn = self._btn(footer, "发送", self._send_message, "primary", height=32)
        self.send_btn.pack(side="right")
        self.recipient_review = self._btn(footer, "核对名单", self._show_recipient_review, "ghost", height=32)
        self.send_hint = tk.Label(footer, bg=INPUT_BG, fg=MUTED, anchor="w", font=(UI_FONT, 8))
        self.send_hint.pack(side="left", fill="x", expand=True)
        for name in self.pending_files:
            self.pend_box.insert(tk.END, self._pending_label(name))
        self._refresh_workspace_meta()
        self._refresh_msg_list()

    def _emoji_photo(self, symbol, size=24):
        import os
        from PIL import Image, ImageDraw, ImageFont, ImageTk

        photos = getattr(self, "_emoji_photos", {})
        self._emoji_photos = photos
        key = (symbol, size)
        if key not in photos:
            try:
                font = getattr(self, "_emoji_font", None)
                if font is None:
                    path = Path("/System/Library/Fonts/Apple Color Emoji.ttc") if IS_MAC else Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "seguiemj.ttf"
                    font = self._emoji_font = ImageFont.truetype(str(path), 64 if IS_MAC else 48)
                image = Image.new("RGBA", (96, 96))
                ImageDraw.Draw(image).text((6, 4), symbol, font=font, fill="#F5B824",
                                           embedded_color=True)
                box = image.getbbox()
                if box is None:
                    return None
                icon = image.crop(box)
                icon.thumbnail((size, size), Image.Resampling.LANCZOS)
                photos[key] = ImageTk.PhotoImage(icon, master=self.root)
            except (OSError, ValueError):
                return None
        return photos[key]

    def _record_recent_emoji(self, value):
        """V4.6.9 C：最近使用（内存，最多 32 个，去重置顶）。"""
        rec = getattr(self, "_emoji_recent", None)
        if rec is None:
            rec = self._emoji_recent = []
        if value in rec:
            rec.remove(value)
        rec.insert(0, value)
        del rec[32:]

    def _show_emoji_picker(self, button):
        """V4.6.9 C：分类 + 搜索 + 最近 + 肤色的扁平 emoji 选择器。"""
        existing = getattr(self, "_emoji_picker", None)
        if existing is not None and existing.winfo_exists():
            existing.destroy()
            self._emoji_picker = None
            self.msg_text.focus_set()
            return
        popup = self._emoji_picker = tk.Toplevel(self.root)
        popup.withdraw()
        popup.overrideredirect(True)
        popup.transient(self.root)
        popup.configure(bg=CARD)
        body = tk.Frame(popup, bg=CARD, highlightbackground=BORDER, highlightthickness=1)
        body.pack(fill="both", expand=True)
        state = {"cat": "最近", "query": "", "tone": ""}
        cols = 9
        self._emoji_picker_refs = []

        # --- 顶栏：搜索框 + 肤色 ---
        top = tk.Frame(body, bg=CARD)
        top.pack(fill="x", padx=10, pady=(10, 6))
        search_var = tk.StringVar()
        search = tk.Entry(top, textvariable=search_var, bg=SOFT_BG, fg=TEXT, relief="flat",
                          insertbackground=TEXT, font=(UI_FONT, 9), width=14,
                          highlightthickness=0, borderwidth=0)
        search.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 8))
        self._emoji_search_entry = search
        tone_btn = tk.Label(top, text="肤色", bg=CARD, fg=MUTED, font=(UI_FONT, 8), cursor="hand2")
        tone_btn.pack(side="right")
        tone_btn.bind("<Button-1>", lambda _e: self._cycle_skin_tone(state, tone_btn, redraw))

        # --- 分类页签 ---
        tabs = tk.Frame(body, bg=CARD)
        tabs.pack(fill="x", padx=10, pady=(0, 6))
        tab_labels = {}
        def select_tab(name):
            state["cat"] = name
            search_var.set("")
            state["query"] = ""
            for n, lb in tab_labels.items():
                lb.configure(bg=SOFT_BG if n == name else CARD, fg=PRIMARY if n == name else MUTED)
            redraw()
        for name, _items in [("最近", None)] + EMOJI_CATEGORIES:
            lb = tk.Label(tabs, text=name, bg=SOFT_BG if name == "最近" else CARD,
                          fg=PRIMARY if name == "最近" else MUTED, font=(UI_FONT, 8),
                          padx=6, pady=3, cursor="hand2")
            lb.pack(side="left", padx=1)
            lb.bind("<Button-1>", lambda _e, n=name: select_tab(n))
            tab_labels[name] = lb

        # --- 网格（可滚动）---
        grid_wrap = tk.Frame(body, bg=CARD)
        grid_wrap.pack(fill="both", expand=True, padx=6, pady=(0, 6))
        canvas = tk.Canvas(grid_wrap, bg=CARD, highlightthickness=0, width=cols * 38, height=7 * 38)
        vsb = ttk.Scrollbar(grid_wrap, orient="vertical", command=canvas.yview)
        vsb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        canvas.configure(yscrollcommand=vsb.set)
        grid = tk.Frame(canvas, bg=CARD)
        self._emoji_grid = grid  # 供测试 / 调试定位网格
        self._emoji_state = state
        grid_id = canvas.create_window((0, 0), window=grid, anchor="nw")
        grid.bind("<Configure>", lambda _e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(grid_id, width=e.width))
        canvas.bind("<MouseWheel>", lambda e: canvas.yview_scroll(int(-e.delta / 120), "units"))

        def do_insert(value):
            try:
                if popup.winfo_exists():
                    popup.destroy()
            except tk.TclError:
                pass
            self._emoji_picker = None
            self._insert_text(value)
            self._record_recent_emoji(value)

        def current_items():
            q = state["query"].strip()
            if q:
                out = []
                for _cat, items in EMOJI_CATEGORIES:
                    for emo, kw in items:
                        if q in kw or q in emo:
                            out.append((emo, kw))
                return out
            if state["cat"] == "最近":
                rec = getattr(self, "_emoji_recent", []) or ["👍", "🙏", "😂", "🎉", "✅", "❤️", "🔥", "⭐"]
                return [(e, "") for e in rec]
            for cat, items in EMOJI_CATEGORIES:
                if cat == state["cat"]:
                    return items
            return []

        def redraw():
            for w in grid.winfo_children():
                w.destroy()
            items = current_items()
            if not items:
                lb = tk.Label(grid, text="没有匹配的 emoji", bg=CARD, fg=MUTED, font=(UI_FONT, 9))
                lb.grid(row=0, column=0, columnspan=cols, pady=20)
                return
            for idx, (emo, _kw) in enumerate(items[:400]):
                shown = apply_skin_tone(emo, state["tone"]) if state["tone"] else emo
                pic = self._emoji_photo(shown, 22)
                cell = tk.Label(grid, image=pic or "", text="" if pic else shown,
                                bg=CARD, width=36, height=34, cursor="hand2",
                                font=(UI_FONT, 14), fg=TEXT)
                cell.grid(row=idx // cols, column=idx % cols, padx=1, pady=1)
                cell.image = pic
                cell.bind("<Button-1>", lambda _e, v=shown: do_insert(v))
                cell.bind("<Enter>", lambda _e, c=cell: c.configure(bg=SOFT_BG))
                cell.bind("<Leave>", lambda _e, c=cell: c.configure(bg=CARD))
            canvas.yview_moveto(0)

        def on_search(*_a):
            state["query"] = search_var.get()
            for n, lb in tab_labels.items():
                lb.configure(bg=CARD, fg=MUTED)
            redraw()
        search_var.trace_add("write", on_search)
        search.bind("<Escape>", lambda _e: close_picker())
        search.bind("<Return>", lambda _e: (do_insert(current_items()[0][0]) if current_items() else None))
        search.bind("<Down>", lambda _e: canvas.focus_set())

        def close_picker(_event=None):
            try:
                if popup is not None and popup.winfo_exists():
                    popup.destroy()
            except tk.TclError:
                pass
            self._emoji_picker = None
            self.msg_text.focus_set()

        popup.bind("<Escape>", close_picker)
        popup.protocol("WM_DELETE_WINDOW", close_picker)
        def close_outside(event):
            if not (popup.winfo_rootx() <= event.x_root < popup.winfo_rootx() + popup.winfo_width()
                    and popup.winfo_rooty() <= event.y_root < popup.winfo_rooty() + popup.winfo_height()):
                close_picker()
        popup.bind("<ButtonPress-1>", close_outside)

        redraw()
        popup.update_idletasks()
        pw, ph = cols * 38 + 44, 7 * 38 + 96
        popup.geometry(f"{pw}x{ph}")
        popup.update_idletasks()
        x = min(button.winfo_rootx(), popup.winfo_screenwidth() - pw - 8)
        y = button.winfo_rooty() - ph - 6
        if y < 0:
            y = button.winfo_rooty() + button.winfo_height() + 6
        popup.geometry(f"+{max(0, x)}+{max(0, y)}")
        popup.deiconify()
        popup.grab_set()
        search.focus_set()

    def _cycle_skin_tone(self, state, label, redraw):
        idx = SKIN_TONES.index(state["tone"]) if state["tone"] in SKIN_TONES else 0
        state["tone"] = SKIN_TONES[(idx + 1) % len(SKIN_TONES)]
        names = ["默认", "浅", "中浅", "中", "中深", "深"]
        label.configure(text="肤色·" + names[SKIN_TONES.index(state["tone"])], fg=PRIMARY if state["tone"] else MUTED)
        redraw()

    @staticmethod
    def _popup_at_pointer(menu, event):
        # V4.7.2：自绘 GlassMenu 与原生 tk.Menu 双兼容
        if flat_widgets is not None and isinstance(menu, flat_widgets.GlassMenu):
            menu.popup(event.x_root, event.y_root)
            return
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()

    @staticmethod
    def _popup_for_button(menu, button):
        if flat_widgets is not None and isinstance(menu, flat_widgets.GlassMenu):
            menu.popup_below(button)
            return
        try:
            menu.tk_popup(button.winfo_rootx(), button.winfo_rooty() + button.winfo_height())
        finally:
            menu.grab_release()

    def _scrolling_content(self, parent, background):
        canvas = tk.Canvas(parent, bg=background, highlightthickness=0, width=1, height=1)
        scrollbar = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        adaptive_scrollbar(canvas, scrollbar)
        content = tk.Frame(canvas, bg=background)
        content._scroll_canvas = canvas
        canvas._scroll_canvas = canvas
        window = canvas.create_window((0, 0), window=content, anchor="nw")
        canvas.bind("<Configure>", lambda event: canvas.itemconfigure(window, width=event.width))
        content.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        return content

    # ---------- 消息中心辅助 ----------
    def _msg_peer_display(self, pid: str) -> str:
        peer = self.discovery.resolve_target(pid)
        if peer:
            return self._peer_display(peer)
        conv = self.messages.store.get("conversations", {}).get(pid, {})
        return conv.get("peer_name") or pid

    def _msg_conversations(self) -> list:
        store = self.messages.store
        peers = {p["id"]: p for p in self.discovery.snapshot_groups()}
        conversations = store.get("conversations", {})
        entries = []
        for pid in dict.fromkeys([*peers, *conversations]):
            conv = conversations.get(pid, {})
            peer = peers.get(pid)
            msgs = conv.get("messages", [])
            last = msgs[-1] if msgs else {}
            entries.append({
                "pid": pid,
                "name": self._peer_display(peer) if peer else (self.cfg.get("notes", {}).get(pid) or conv.get("peer_name") or pid),
                "ip": peer["ip"] if peer else "",
                "peer": peer,
                "preview": last.get("text", ""), "ts": last.get("ts", 0),
                "unread": conv.get("unread", 0), "kind": "peer"})
        # 批量发送记录特殊会话
        if store.get("batches"):
            total = sum(len(b.get("peer_ids", [])) for b in store["batches"].values())
            entries.append({
                "pid": "__batch__", "name": "批量发送记录",
                "preview": f"已投递 {total} 位成员", "ts": 0, "unread": 0,
                "kind": "batch"})
        kw = self.msg_search_var.get().strip().lower()
        if kw:
            entries = [e for e in entries if kw in e["name"].lower()
                       or kw in e["preview"].lower() or kw in e.get("ip", "").lower()]
        entries.sort(key=lambda e: e["ts"], reverse=True)
        return entries

    def _refresh_msg_list(self):
        if self._batch_panel_open:
            self._filter_batch_members()
        if not getattr(self, "_peer_refresh", None):
            self.member_summary.configure(text=f"团队成员 · {len(self.discovery.snapshot_groups())} 人在线")
        entries = self._msg_conversations()
        rows = getattr(self.msg_list, "rows", {})
        current = {entry["pid"]: entry for entry in entries}
        for pid in set(rows) - set(current):
            rows.pop(pid).destroy()
        previous = None
        for entry in entries:
            pid = entry["pid"]
            row = rows.get(pid)
            if row is None:
                row = rows[pid] = ConversationRow(self.msg_list,
                                                  lambda target=pid: self._open_conversation(target))
            peer = entry.get("peer")
            photo = self._avatar_photo(peer, 36) if peer else None
            context = (lambda event, target=peer: self._show_peer_menu(event, target)) if peer else None
            row.update_content(entry, photo, pid == self.msg_selected, context)
            if previous is None:
                siblings = self.msg_list.pack_slaves()
                if siblings and siblings[0] != row:
                    row.pack(fill="x", before=siblings[0])
                else:
                    row.pack(fill="x")
            else:
                row.pack(fill="x", after=previous)
            previous = row
        self.msg_list.rows = rows
        self._refresh_msg_badge()

    def _open_conversation(self, pid: str):
        drafts = getattr(self, "_conversation_drafts", {})
        if self.msg_selected != pid:
            drafts[self.msg_selected] = self.msg_text.get("1.0", "end-1c")
            attachments = getattr(self, "_attachment_drafts", {})
            attachments[self.msg_selected] = list(self.pending_files)
            self.pending_files = attachments.get(pid, []).copy()
            self._attachment_drafts = attachments
            self.pend_box.delete(0, tk.END)
            for file in self.pending_files:
                self.pend_box.insert(tk.END, self._pending_label(file))
            self.msg_text.delete("1.0", "end")
            self.msg_text.insert("1.0", drafts.get(pid, ""))
        self._conversation_drafts = drafts
        self.msg_selected = pid
        if pid and not pid.startswith(("__", "multi:")):
            self.messages.mark_read(pid)
        self._refresh_msg_list()
        self._render_chat()
        self._refresh_receive()
        self.msg_text.focus_set()
        self._refresh_workspace_meta()

    def _refresh_msg_badge(self):
        total = self.messages.unread_total()
        self.set_nav_badge("message", total if total > 0 else None)

    def _restore_scroll(self, key):
        pos = self._chat_scroll_pos.get(key)
        try:
            self.msg_canvas.update_idletasks()
            self.msg_canvas.configure(scrollregion=self.msg_canvas.bbox("all"))
            if pos is not None:
                self.msg_canvas.yview_moveto(max(0.0, min(1.0, pos)))
        except tk.TclError:
            pass

    @staticmethod
    def _msg_sig(m: dict):
        """V4.6.8（B4）：气泡内容轻量签名，替代整条消息 json.dumps 比对。
        覆盖 _render_bubble 用到的全部字段。"""
        targets = m.get("targets")
        return (m.get("direction"), m.get("recalled", False), m.get("text", ""),
                m.get("from_id"), m.get("from_name"), m.get("ts"), m.get("status"),
                tuple(sorted(targets.items())) if targets else None,
                m.get("aggregate", False), m.get("batch_id"))

    def _chat_view(self, conv_id):
        """V4.6.9 A：取/建会话专属 Frame（不随切换销毁）。"""
        key = conv_id or "__none__"
        view = self._chat_views.get(key)
        if view is None or not view.winfo_exists():
            view = self._chat_views[key] = tk.Frame(self.msg_chat_host, bg=CHAT_BG)
            view._scroll_canvas = self.msg_canvas
            view.rows = {}
            view.task_cards = {}
            view.conversation = conv_id
        return view

    def _switch_chat_view(self):
        """切换当前会话视图：保存旧滚动、叠放新视图、恢复新滚动。"""
        prev_key = getattr(self.msg_chat_frame, "conversation", None) or "__none__"
        if self._chat_views.get(prev_key) is self.msg_chat_frame:
            try:
                self._chat_scroll_pos[prev_key] = self.msg_canvas.yview()[0]
            except tk.TclError:
                pass
        target = self._chat_view(self.msg_selected)
        if target is not self.msg_chat_frame:
            self.msg_chat_frame.grid_remove()
            self.msg_chat_frame = target
        target.grid(row=0, column=0, sticky="nsew")
        self.msg_chat_host.columnconfigure(0, weight=1)
        self.msg_chat_host.rowconfigure(0, weight=1)
        # V4.6.10（项 4）：切换后等布局完成重算滚动区，避免隐藏帧/气泡 fit 前高度失真导致沉底
        self.msg_canvas.after_idle(lambda: self.msg_canvas.configure(
            scrollregion=self.msg_canvas.bbox("all")))
        return target

    def _render_chat(self):
        frame = self._switch_chat_view()
        key = self.msg_selected or "__none__"
        switched = getattr(self, "_chat_active_key", None) != key
        self._chat_active_key = key
        # V4.7.1（V47-10）：原表达式两分支等价，化简为直接判定是否贴底
        follow = self.msg_canvas.yview()[1] >= 0.99
        if switched and key in self._chat_scroll_pos and frame.rows:
            # 恢复该会话上次滚动位置（有历史内容时）
            self.msg_canvas.after_idle(lambda: self._restore_scroll(key))
            follow = False
        elif switched and not frame.rows:
            follow = True
        if not hasattr(frame, "rows"):
            frame.rows = {}
        if not hasattr(frame, "task_cards"):
            frame.task_cards = {}
        frame.conversation = self.msg_selected
        if self.msg_selected == "__batch__":
            self._render_batch_record()
            return
        conv = self.messages.store.get("conversations", {}).get(self.msg_selected, {})
        title = self._msg_peer_display(self.msg_selected) if self.msg_selected else "选择会话"
        if self.msg_selected and self.msg_selected.startswith("multi:"):
            ids = self.msg_selected.removeprefix("multi:").split("|")
            title = f"群发（{len(ids)} 人） · " + "、".join(self._msg_peer_display(pid) for pid in ids)
        if conv.get("group"):
            names = "、".join(self._msg_peer_display(pid) if pid != self.cfg["device_id"] else "我"
                             for pid in conv["group"]["members"])
            title = f"{title}（{len(conv['group']['members'])} 人） · {names}"
        self.msg_chat_head_label.configure(text=title[:50], wraplength=430, justify="left")
        peer = self.discovery.resolve_target(self.msg_selected) if self.msg_selected else None
        if peer:
            ver = peer.get("version") or "旧版本"
            presence = f"●  在线 · {POLICY_LABELS.get(peer.get('mode'), '')} · {ver}"
        elif self.msg_selected and not conv.get("group") and not self.msg_selected.startswith("multi:"):
            presence = "离线"
        else:
            presence = ""
        self.chat_presence.configure(text=presence)
        messages = list(conv.get("messages", [])[-50:])
        if self.msg_selected and self.msg_selected.startswith("multi:"):
            target_ids = set(self.msg_selected.removeprefix("multi:").split("|"))
            for batch_id, batch in self.messages.store.get("batches", {}).items():
                if set(batch.get("peer_ids", [])) != target_ids:
                    continue
                copies = [message for pid in target_ids
                          for message in self.messages.store["conversations"].get(pid, {}).get("messages", [])
                          if message.get("batch_id") == batch_id]
                if copies:
                    messages.append(dict(copies[0], message_id=f"batch:{batch_id}", batch_id=batch_id,
                                         targets=dict(batch.get("state", {})), aggregate=True))
            messages = sorted(messages, key=lambda item: item.get("ts", 0))[-50:]
        ids = {message["message_id"] for message in messages}
        for mid in set(frame.rows) - ids:
            frame.rows.pop(mid)[1].destroy()
        rebuilt = False
        for index, message in enumerate(messages):
            mid = message["message_id"]
            previous = frame.rows.get(mid)
            sig = self._msg_sig(message)
            if previous and previous[0] == sig:
                continue
            if previous:
                previous[1].destroy()
            row = self._render_bubble(message)
            if index + 1 < len(messages):
                following = frame.rows.get(messages[index + 1]["message_id"])
                if following:
                    row.pack_configure(before=following[1])
            frame.rows[mid] = (sig, row)
            rebuilt = True
        self._render_conversation_tasks(frame)
        # V4.6.8（B4）：时间线仅在消息集合/顺序/任务卡变化或有气泡重建时重排。
        timeline_key = (tuple((m["message_id"], m.get("ts", 0)) for m in messages),
                        tuple(sorted((str(k), c.stamp) for k, c in frame.task_cards.items())),
                        rebuilt)
        if rebuilt or timeline_key[:2] != getattr(frame, "timeline_key", None):
            timeline = [(time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(m.get("ts", 0))), frame.rows[m["message_id"]][1]) for m in messages]
            timeline.extend((card.stamp, card) for card in frame.task_cards.values())
            timeline.sort(key=lambda pair: pair[0])
            sequence = tuple(widget for _, widget in timeline)
            if sequence and sequence != getattr(frame, "order", ()):
                if not getattr(frame, "date_marker", None) or not frame.date_marker.winfo_exists():
                    frame.date_marker = tk.Label(frame, bg=CHAT_BG, fg=MUTED, font=(UI_FONT, 8))
                stamp = timeline[0][0]
                frame.date_marker.configure(text=("今天 " if stamp[:10] == time.strftime("%Y-%m-%d") else stamp[:10]+" ") + stamp[11:16])
                frame.date_marker.pack(anchor="center", pady=(12, 8))
                previous = frame.date_marker
                for widget in sequence:
                    widget.pack_configure(after=previous)
                    previous = widget
            elif not sequence and getattr(frame, "date_marker", None) and frame.date_marker.winfo_exists():
                frame.date_marker.pack_forget()
            frame.order = sequence
            frame.timeline_key = timeline_key[:2]
        status = getattr(frame, "empty_text", None)
        if status is None or not status.winfo_exists():
            frame.empty_text = status = tk.Label(frame, bg=CHAT_BG, fg=MUTED, pady=24)
        if not messages and not frame.task_cards:
            status.configure(text="输入消息或拖入文件" if self._communication_targets()
                             else "选择一位同事开始传输")
            status.pack(fill="x")
        else:
            status.pack_forget()
        if follow:
            self.msg_canvas.update_idletasks()
            self.msg_canvas.yview_moveto(1.0)

    def _render_conversation_tasks(self, frame):
        visible = set(self._communication_targets())
        cards = getattr(frame, "task_cards", {})
        active = set()
        if self.received_chat_cache is None:
            self.received_chat_cache = {}
            records = load_json(RECV_RECORDS_PATH, {})
            for rid, rec in sorted(records.items(), key=lambda pair: pair[1].get("time", ""), reverse=True):
                peer = rec.get("sender_id")
                if not peer:
                    continue
                group = self.received_chat_cache.setdefault(peer, [])
                if len(group) < 50:
                    size = rec.get("size", 0)
                    group.append({"direction":"receive", "target_id":peer, "target_name":rec.get("from",""),
                                  "task_id":"recv:"+str(rec.get("task_id") or rid), "created":rec.get("time",""),
                                  "status":"已完成", "files":[{"file_id":"recv:"+rid, "size":size, "done_bytes":size,
                                                             "name":rec.get("name",""), "status":"已完成"}]})
        received = [task for pid in visible for task in self.received_chat_cache.get(pid, ())]
        for task in [*self.tasks.all_tasks(), *self.incoming_views.values(), *received]:
            if task.get("target_id") not in visible:
                continue
            for file in task["files"]:
                key = (task["task_id"], file["file_id"])
                active.add(key)
                row = cards.get(key)
                if row is None or not row.winfo_exists():
                    row = cards[key] = self._task_row(frame, compact=True)
                    row.pack(anchor="e" if task["direction"] == "send" else "w", padx=64, pady=8)
                row.stamp = task.get("created", "")
                self._update_task_row(row, task, file)
        for key in set(cards) - active:
            widget = cards.pop(key)
            if widget.winfo_exists():
                widget.destroy()
        frame.task_cards = cards

    def _render_batch_record(self):
        self.chat_presence.configure(text="")
        self.msg_chat_head_label.configure(text="批量发送记录")
        frame = self.msg_chat_frame
        batches = self.messages.store.get("batches", {})
        for key in set(frame.rows) - set(batches):
            frame.rows.pop(key)[1].destroy()
        for key, batch in batches.items():
            state = batch.get("state", {})
            text = "、".join(f"{self._msg_peer_display(pid)}:{state.get(pid, 'sending')}"
                           for pid in batch.get("peer_ids", []))
            if key not in frame.rows:
                label = tk.Label(frame, bg=CARD, fg=TEXT, anchor="w", wraplength=520)
                label.pack(fill="x", pady=4, padx=ui_theme.CONTENT_PAD_X)
                frame.rows[key] = (None, label)
            frame.rows[key][1].configure(text=text)

    def _message_body(self, parent, body, background, foreground):
        import re
        limit = min(520, max(220, round(self.msg_canvas.winfo_width() * .58) - 20))
        pattern = r"([\U0001F300-\U0001FAFF\u2600-\u27BF][\uFE0F\U0001F3FB-\U0001F3FF]?)"
        parts = re.split(pattern, body)
        if not any(self._emoji_photo(symbol, 19) for symbol in parts[1::2]):
            return tk.Label(parent, text=body, bg=background, fg=foreground,
                            font=(UI_FONT, 10), wraplength=limit, justify="left", padx=10, pady=6)
        from tkinter import font
        face = font.Font(root=self.root, font=(UI_FONT, 10))
        unit = max(1, face.measure("0"))
        width = min(limit, max(22, max(face.measure(line) for line in body.split("\n")) + 10))
        display = tk.Text(parent, height=1, width=max(2, width // unit), wrap="char",
                          font=(UI_FONT, 10), bg=background, fg=foreground,
                          borderwidth=0, highlightthickness=0, padx=10, pady=6, takefocus=False)
        for index, chunk in enumerate(parts):
            photo = self._emoji_photo(chunk, 19) if index % 2 else None
            if photo:
                display.image_create("end", image=photo, align="center", padx=1)
            else:
                display.insert("end", chunk)
        display.configure(state="disabled")

        def _fit_now(_event=None):
            if not display.winfo_exists():
                return
            info = display.count("1.0", "end-1c", "displaylines")
            display.configure(height=1 + (info[0] if info and info[0] else 0))

        def fit():
            # V4.6.9 G：会话视图池里被 grid_remove 隐藏的帧尚未映射，displaylines 不可信，
            # 等 <Map> 后再按真实布局算一次；映射中的直接算。
            if not display.winfo_exists():
                return
            if display.winfo_ismapped():
                _fit_now()
            else:
                display.bind("<Map>", _fit_now, add="+")

        display.bind("<Configure>", lambda e: (_fit_now(), display.unbind("<Configure")), add="+")
        display.after(60, fit)
        return display

    def _render_bubble(self, m: dict):
        is_out = m.get("direction") == "out"
        recalled = m.get("recalled", False)
        row = tk.Frame(self.msg_chat_frame, bg=CHAT_BG)
        row.pack(fill="x", padx=24, pady=(5, 8))
        side = "right" if is_out else "left"
        stack = tk.Frame(row, bg=CHAT_BG)
        stack.pack(side=side)
        line = tk.Frame(stack, bg=CHAT_BG)
        line.pack(anchor="e" if is_out else "w")
        sender = self.discovery.resolve_target(m.get("from_id", "")) or {}
        name = self.host_name if is_out else m.get("from_name") or self._msg_peer_display(m.get("from_id", ""))
        photo = self._avatar_photo(self.cfg if is_out else sender, 30) if is_out or sender.get("avatar_id") else None
        # V4.7.2（UI 批次③）：头像统一圆形单层容器（头像自带圆形底托），
        # 去掉「方块蓝底 + 白环」套娃；收发双方同一形态。
        avatar_box = tk.Canvas(line, width=32, height=32, bg=CHAT_BG,
                               highlightthickness=0, bd=0)
        avatar_box.pack(side=side, anchor="n", padx=(8, 0) if is_out else (0, 8))
        if photo is not None:
            avatar_box.picture = photo
            avatar_box.create_image(16, 16, image=photo)
        else:
            from flat_widgets import aa_oval_photo
            disc = aa_oval_photo(32, 32, SOFT_BG, SOFT_BG, 0) if flat_widgets is not None else None
            if disc is not None:
                avatar_box._disc = disc
                avatar_box.create_image(0, 0, image=disc, anchor="nw")
            else:
                avatar_box.create_oval(0, 0, 32, 32, fill=SOFT_BG, outline=SOFT_BG)
            avatar_box.create_text(16, 16, text="我" if is_out else (name or "?")[:1],
                                   fill=PRIMARY, font=(UI_FONT, 10, "bold"))
        surface = Surface(line, SOFT_BG if is_out else CARD, SOFT_BG if is_out else BORDER)
        surface.pack(side=side)
        bubble = surface.body
        body = "该消息已撤回" if recalled else m.get("text", "")
        group_chat = bool(self.msg_selected and self.msg_selected.startswith("group:"))
        if group_chat and not is_out:
            body = f"{m.get('from_name') or m['from_id']}\n{body}"
        body_widget = self._message_body(bubble, body, SOFT_BG if is_out else CARD, TEXT)
        body_widget.pack(side="top", anchor="e" if is_out else "w")
        meta = tk.Frame(stack, bg=CHAT_BG)
        meta.pack(anchor="e" if is_out else "w", padx=40)
        ts_txt = time.strftime("%H:%M", time.localtime(m.get("ts", 0)))
        status_map = {"sending": "发送中", "sent": "已送达", "delivered": "已送达",
                      "read": "已读", "failed": "失败"}
        status_txt = status_map.get(m.get("status", ""), "")
        meta_txt = ts_txt + (f" · {status_txt}" if is_out and status_txt and not recalled else "")
        # V4.7.2（UI 批次③）：时间 + 状态合并为一行 8pt 灰字，固定气泡下方，
        # 不再只有孤零零的「已送达」漂在右下角。
        tk.Label(meta, text=meta_txt, bg=CHAT_BG, fg=MUTED,
                 font=(UI_FONT, 8)).pack(anchor="e" if is_out else "w")
        if "targets" in m:
            labels = {"sent": "已送达", "sending": "发送中", "offline": "离线待发", "delivered": "已送达",
                      "read": "已读", "failed": "失败", "unsupported": "版本不支持"}
            results = "\n".join(f"{self._msg_peer_display(pid)} · {labels.get(state, state)}"
                                for pid, state in m["targets"].items())
            tk.Label(meta, text=results, bg=CHAT_BG, fg=MUTED, justify="left",
                     font=(UI_FONT, 8)).pack()
            if m.get("aggregate") and "failed" in m["targets"].values():
                self._btn(meta, "重试失败成员", lambda: self._retry_batch_from_chat(m["batch_id"]),
                          "ghost", height=30).pack()
            if not m.get("aggregate") and any(state in ("failed", "unsupported") for state in m["targets"].values()):
                self._btn(meta, "重试失败成员",
                          lambda: (self.messages.retry_group(m["message_id"]), self._render_chat()),
                          "ghost").pack()

        def _context(event, m=m, is_out=is_out, group_chat=group_chat, recalled=recalled, row=row):
            # V4.7.2：右键菜单按需创建（自绘浮层），避免每条消息预建一个菜单对象
            menu = getattr(row, "_ctx_menu", None)
            if menu is None or not menu.winfo_exists():
                menu = row._ctx_menu = _make_menu(row)
                _menu_add(menu, "复制", lambda t=m.get("text", ""): self._copy_text(t))
                if (is_out and not m.get("aggregate") and not group_chat and not recalled
                        and time.time() - float(m.get("ts", 0)) <= MSG_RECALL_WINDOW):
                    _menu_add(menu, "撤回", lambda mid=m["message_id"]: self._recall_message(mid))
            self._popup_at_pointer(menu, event)
        for widget in (bubble, body_widget):
            widget.bind("<<LandropContext>>", _context)
        return row

    def _copy_text(self, text: str):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.status_var.set("已复制到剪贴板")

    def _copy_path(self, path: str):
        if not path:
            self.status_var.set("⚠ 该记录没有本地路径")
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(path)
        self.status_var.set("已复制文件路径")

    def _composer_click(self, _event):
        """V4.6.9 B：点击输入区任意处必聚焦；占位符不拦截。"""
        self.msg_text.focus_set()
        if self.composer_prompt.winfo_ismapped():
            self.composer_prompt.place_forget()

    def _composer_backspace(self, _event):
        self._composer_del_cluster("left")
        return "break"

    def _composer_delete(self, _event):
        self._composer_del_cluster("right")
        return "break"

    @staticmethod
    def _cluster_start_index(w, index):
        """返回光标 index 左侧完整簇的起始 Tk 索引。

        Tk 的字符索引在星体 emoji/ZWJ 序列上语义不一致（±Nc 会跳代理对但
        数字索引不跳），因此不自行算偏移：从 index 逐字回退（Tk 自己保证
        不切半代理对），用 Python 侧 split_graphemes 校验是否已回到簇边界。
        """
        line, _char = map(int, index.split("."))
        if w.compare(index, "<=", f"{line}.0"):
            return index
        n = 1
        while True:
            cand = w.index(index + f" -{n}c")
            seg = w.get(cand, index)
            clusters = split_graphemes(seg)
            left = w.get(cand + " -1c", cand) if w.compare(cand, ">", f"{line}.0") else ""
            # seg 是单簇，且与左侧相邻字符合并后不再是一个簇 → cand 是真正的簇边界
            if len(clusters) == 1 and seg == clusters[0]:
                if not left:
                    return cand
                if left[-1] in "\u200d\ufe0f\ufe0e\U0001F3FB\U0001F3FC\U0001F3FD\U0001F3FE\U0001F3FF":
                    n += 1
                    continue
                merged = split_graphemes(left + seg)
                if not (len(merged) == 1 and merged[0] == left + seg):
                    return cand
            if w.compare(cand, "<=", f"{line}.0"):
                return cand
            n += 1
            if n > 24:          # 保护：极端长序列
                return cand

    @staticmethod
    def _cluster_end_index(w, index):
        """返回光标 index 右侧完整簇的结束 Tk 索引。"""
        line, _char = map(int, index.split("."))
        if w.compare(index, ">=", f"{line}.end"):
            return index
        n = 1
        while True:
            cand = w.index(index + f" +{n}c")
            seg = w.get(index, cand)
            clusters = split_graphemes(seg)
            right = w.get(cand, cand + " +1c") if w.compare(cand, "<", f"{line}.end") else ""
            if len(clusters) == 1 and seg == clusters[0]:
                if not right:
                    return cand
                if right[0] in "\u200d\ufe0f\ufe0e\U0001F3FB\U0001F3FC\U0001F3FD\U0001F3FE\U0001F3FF":
                    n += 1
                    continue
                merged = split_graphemes(seg + right)
                if not (len(merged) == 1 and merged[0] == seg + right):
                    return cand
            if w.compare(cand, ">=", f"{line}.end"):
                return cand
            n += 1
            if n > 24:
                return cand

    def _composer_del_cluster(self, direction):
        """Backspace/Delete 按完整 emoji 簇删除。返回 True=已处理。"""
        w = self.msg_text
        if w.tag_ranges("sel"):
            w.delete("sel.first", "sel.last")
            return True
        index = w.index("insert")
        line, _char = map(int, index.split("."))
        if direction == "left":
            if w.compare(index, "<=", "1.0"):
                return True
            if w.compare(index, "<=", f"{line}.0"):
                # 行首退格：并入上一行后再按簇删上一行末尾
                w.delete(index, index + " +1c")
                index = w.index("insert")
            w.delete(self._cluster_start_index(w, index), index)
            return True
        if w.compare(index, ">=", "end-1c"):
            return True
        if w.compare(index, ">=", f"{line}.end"):
            w.delete(index, index + " +1c")   # 行尾 Delete：并入下一行
            return True
        w.delete(index, self._cluster_end_index(w, index))
        return True

    def _composer_move(self, step):
        """左右方向键按簇移动光标。"""
        w = self.msg_text
        w.tag_remove("sel", "1.0", "end")
        index = w.index("insert")
        if step < 0:
            if w.compare(index, "<=", "1.0"):
                return "break"
            w.mark_set("insert", self._cluster_start_index(w, index))
        else:
            if w.compare(index, ">=", "end-1c"):
                return "break"
            w.mark_set("insert", self._cluster_end_index(w, index))
        w.see("insert")
        return "break"

    def _composer_ctrl_backspace(self, _event):
        """Ctrl+Backspace 按「词」删除，词边界不拆 emoji 簇。"""
        w = self.msg_text
        if w.tag_ranges("sel"):
            w.delete("sel.first", "sel.last")
            return "break"
        index = w.index("insert")
        line, _char = map(int, index.split("."))
        before = w.get(f"{line}.0", index)
        if not before:
            return "break"
        clusters = split_graphemes(before)
        cut = len(clusters)
        while cut > 0 and clusters[cut - 1].isspace():
            cut -= 1
        while cut > 0 and not clusters[cut - 1].isspace():
            cut -= 1
        # 逐簇回退到目标簇起点（用 Tk 自己的索引试探，保证不切半）
        target = index
        for _ in range(len(clusters) - cut):
            target = self._cluster_start_index(w, target)
        w.delete(target, index)
        return "break"

    def _insert_text(self, text: str):
        self.msg_text.insert("insert", text)
        self.msg_text.focus_set()
        self.msg_text.see("insert")

    def _on_msg_return(self, event):
        # Shift+Enter 换行；无 Shift 时 Enter 发送。
        # Tk 在输入法组词期间不会把组合态的 Return 派发为 <Return>，此处不再拦截组词。
        if event.state & 0x0001:
            return None
        self._send_message()
        return "break"

    def _toggle_batch_panel(self):
        if self._batch_panel_open:
            self._close_batch_panel()
            return
        self._single_before_batch = self.msg_selected
        self._batch_panel_open = True
        self._message_list_area.pack_forget()
        self._batch_panel.pack(fill="both", expand=True)
        for widget in self._batch_panel.winfo_children():
            widget.destroy()
        self._batch_pick = {}
        _bpal = {k: globals()[k] for k in ("CARD", "TEXT", "PRIMARY", "SOFT_BG", "HOVER_BG", "BORDER", "MUTED", "BG_TOP")}
        # V4.7.2（UI 批次③）：多选行融入列表底色，选中才浮起浅主色，
        # 不再整块蓝底 + 白色行条的「表格感」。
        _bpal["CARD"] = BG_TOP
        controls = tk.Frame(self._batch_panel, bg=BG_TOP)
        controls.pack(fill="x", padx=8, pady=(6, 2))
        self.batch_count = tk.Label(controls, text="已选择 0 人", bg=BG_TOP, fg=MUTED)
        self.batch_count.pack(side="left")
        self._btn(controls, "退出多选", self._close_batch_panel, "ghost",
                  height=ui_theme.COMPACT_BUTTON_HEIGHT).pack(side="right")
        self.batch_all = tk.BooleanVar(value=False)
        FlatCheckRow(self._batch_panel, self.batch_all, "全选可见在线成员", _bpal,
                     command=lambda: self._select_batch(self.batch_all.get())).pack(fill="x", padx=8, pady=(0, 4))
        self.batch_members = self._scrolling_content(self._batch_panel, BG_TOP)
        for peer in self.discovery.snapshot_groups():
            selected = tk.BooleanVar(value=False)
            row = FlatCheckRow(self.batch_members, selected, self._peer_display(peer)[:16], _bpal,
                               subtext=peer["ip"], command=self._batch_selection_changed)
            self._batch_pick[peer["id"]] = (selected, peer, row)
        self._filter_batch_members()
        self._batch_selection_changed()

    def _close_batch_panel(self):
        self._batch_panel.pack_forget()
        self._batch_panel_open = False
        self._message_list_area.pack(fill="both", expand=True)
        self._open_conversation(self._single_before_batch)

    def _filter_batch_members(self):
        search = self.msg_search_var.get().strip().lower()
        for _, peer, row in self._batch_pick.values():
            if search in self._peer_display(peer).lower() or search in peer["ip"]:
                row.pack(fill="x", pady=2)
            else:
                row.pack_forget()

    def _select_batch(self, selected):
        for variable, _, row in self._batch_pick.values():
            if row.winfo_manager():
                variable.set(selected)
        self._batch_selection_changed()

    def _batch_selection_changed(self):
        ids = sorted(self._communication_targets())
        self.batch_count.configure(text=f"已选择 {len(ids)} 人")
        target = ids[0] if len(ids) == 1 else None
        if len(ids) > 1:
            target = "multi:" + "|".join(ids)
        self._open_conversation(target)

    def _show_recipient_review(self):
        targets = self._communication_targets()
        visible = {pid for pid, (_, _, row) in self._batch_pick.items() if row.winfo_manager()}
        lines = []
        for pid in targets:
            peer = self.discovery.resolve_target(pid)
            name = self._msg_peer_display(pid)
            suffix = " · 已被搜索隐藏" if pid not in visible else ""
            lines.append(f"{name} · {peer['ip'] if peer else '离线'}{suffix}")
        messagebox.showinfo("本次接收名单", "\n".join(lines), parent=self.root)

    def _communication_targets(self):
        if getattr(self, "_batch_panel_open", False):
            return [pid for pid, (flag, _, _) in self._batch_pick.items() if flag.get()]
        if self.msg_selected and not self.msg_selected.startswith(("__", "multi:")):
            return [self.msg_selected]
        return []

    def _on_composer_modified(self, _event):
        if self.msg_text.edit_modified():
            self.msg_text.edit_modified(False)
            self._refresh_workspace_meta()

    def _pick_folder(self):
        folder = filedialog.askdirectory(parent=self.root)
        if folder:
            self._add_pending([folder])

    def _send_message(self):
        if getattr(self, "_preparing_send", False):
            return
        text = self.msg_text.get("1.0", "end-1c").strip()
        targets = self._communication_targets()
        if not targets or not (text or self.pending_files):
            return
        if len(text) > MSG_MAX_CHARS or len(text.encode("utf-8")) > MSG_MAX_BYTES:
            self.status_var.set("消息超出长度限制")
            return
        legacy_group = len(targets) == 1 and targets[0].startswith("group:")
        if legacy_group and self.pending_files:
            self.status_var.set("旧群聊仅支持发送文字")
            return
        if text:
            try:
                if legacy_group:
                    self.messages.compose_group(targets[0], text)
                else:
                    self.messages.compose_out(targets, text)
            except OSError:
                self.status_var.set("无法保存消息，已保留草稿")
                return
            self.msg_text.delete("1.0", "end")
        if self.pending_files:
            retry = getattr(self, "_attachment_retry", {}).get(self.msg_selected)
            attachment_targets = targets
            if retry and retry[0] == tuple(self.pending_files):
                attachment_targets = [pid for pid in targets if pid in retry[1]]
            peers = {pid: self.discovery.resolve_target(pid) for pid in attachment_targets}
            if not all(peers.values()):
                self.status_var.set("有设备离线，附件保留在草稿")
            else:
                self._preparing_send = True
                self.status_var.set("正在准备附件")
                threading.Thread(target=self._build_and_start,
                                 args=(list(self.pending_files), peers, "", self.msg_selected),
                                 daemon=True).start()
        self._refresh_msg_list()
        self._render_chat()
        self._refresh_workspace_meta()

    def _open_message_with(self, peer: dict):
        self.show_page("message")
        self._open_conversation(peer["id"])

    def _recall_message(self, message_id: str):
        _, m = self.messages.find_message(message_id)
        if not m:
            return
        ok, code, msg = self.messages.recall(message_id, self.cfg["device_id"])
        if not ok:
            self.status_var.set(f"撤回失败：{msg}")
            return
        peer = self.discovery.resolve_target(m["to_id"])
        if peer:
            try:
                http_post_json(peer["ip"], peer["port"], "/api/message/recall",
                               {"message_id": message_id,
                                "from_id": self.cfg["device_id"]}, timeout=10)
            except Exception as error:
                network_tools.log.warning("recall %s -> %s failed: %s",
                                          message_id, peer.get("ip"), error)
        self._refresh_msg_list()
        self._render_chat()

    def _clear_current_conversation(self):
        if not self.msg_selected or self.msg_selected == "__batch__":
            return
        if not messagebox.askyesno(APP_NAME, "确定清空与该成员的本地聊天记录吗？"):
            return
        self.messages.clear_conversation(self.msg_selected)
        self._refresh_msg_list()
        self._render_chat()

    def on_show_message(self):
        self._refresh_msg_list()
        self._render_chat()
        self._refresh_msg_badge()

    # ---------- 成员设备页 ----------
    def build_members_page(self, parent):
        wrap = tk.Frame(parent, bg=BG)
        wrap.pack(fill="both", expand=True, padx=16, pady=12)
        top = tk.Frame(wrap, bg=BG)
        top.pack(fill="x", pady=(0, 10))
        self._btn(top, "手动连接", self._add_manual_peer, "soft").pack(side="right")
        self.member_box = tk.Frame(wrap, bg=BG)
        self.member_box.pack(fill="both", expand=True)
        self._refresh_members_page()

    def _refresh_members_page(self):
        peers = self.discovery.snapshot_groups()
        rows = getattr(self.member_box, "rows", {})
        self.member_box.rows = rows
        active = {peer["id"] for peer in peers}
        for pid in set(rows) - active:
            rows.pop(pid).destroy()
        for peer in peers:
            pid = peer["id"]
            row = rows.get(pid)
            if row is None:
                row = rows[pid] = tk.Frame(self.member_box, bg=CARD,
                                            highlightthickness=1, highlightbackground=BORDER)
                row.pack(fill="x", pady=4)
                ops = tk.Frame(row, bg=CARD)
                ops.pack(side="right", padx=10)
                for label, action, kind in (("备注", self._add_note, "ghost"),
                                             ("发消息", self._open_message_with, "soft"),
                                             ("快速发送", self._quick_send, "primary")):
                    self._btn(ops, label, lambda command=action, current=row: command(current.peer),
                              kind, height=ui_theme.BUTTON_HEIGHT).pack(side="left", padx=3)
                avatar = tk.Label(row, bg=CARD)
                avatar.pack(side="left", padx=8)
                body = tk.Frame(row, bg=CARD)
                body.pack(side="left", fill="x", expand=True, pady=8)
                name = tk.Label(body, bg=CARD, fg=TEXT, font=(UI_FONT, 10, "bold"), anchor="w")
                name.pack(fill="x")
                info = tk.Label(body, bg=CARD, fg=MUTED, font=(UI_FONT, 8), anchor="w", justify="left")
                info.pack(fill="x")
                row.parts = avatar, name, info
            row.peer = peer
            avatar, name, info = row.parts
            display = self._peer_display(peer)
            photo = self._avatar_photo(peer, 34)
            avatar.configure(image=photo or "", text="" if photo else display[:1])
            avatar.photo = photo
            name.configure(text=display[:30])
            origin = "手动" if pid.startswith("manual:") else "自动发现"
            heartbeat = time.strftime("%H:%M:%S", time.localtime(peer["last"]))
            ver = peer.get("version") or "旧版本"
            sub = f"{self._group_subtitle(peer)} · {POLICY_LABELS.get(peer.get('mode', POLICY_OPEN), '')} · {ver}"
            sub += f"\nID …{pid[-6:]} · {origin} · 心跳 {heartbeat}"
            if self.cfg.get("receive_mode") == POLICY_CONDITIONAL:
                sub += f" · 本机剩余 {human_size(self.quota.snapshot()['remaining'])}"
            info.configure(text=sub)

    def _build_my_device_card(self, parent):
        heading = tk.Frame(parent, bg=CARD)
        heading.pack(fill="x", padx=18, pady=(14, 10))
        self.hardware_refresh = self._btn(heading, "刷新信息", self._request_hardware, "soft", height=32)
        self.hardware_refresh.pack(side="right")
        tk.Label(heading, text="本机信息", bg=CARD, fg=TEXT,
                 font=(UI_FONT, 18, "bold")).pack(side="left")
        body = tk.Frame(parent, bg=BG_TOP)
        body.pack(fill="x", padx=18, pady=(0, 8))
        body.grid_columnconfigure(1, weight=1)
        self.hardware_values = {}
        fields = (("name", "设备名称"), ("system", "系统与架构"), ("processor", "处理器"),
                  ("ram", "内存"), ("disk", "接收目录剩余"), ("network", "本机 IP 与端口"),
                  ("version", "软件版本与设备 ID"))
        for index, (field, label) in enumerate(fields):
            tk.Label(body, text=label, bg=BG_TOP, fg=MUTED, anchor="w",
                     font=(UI_FONT, 9)).grid(row=index, column=0, sticky="w", padx=14, pady=8)
            value = self.hardware_values[field] = tk.StringVar()
            tk.Label(body, textvariable=value, bg=BG_TOP, fg=TEXT, anchor="w", justify="left",
                     wraplength=480, font=(UI_FONT, 10)).grid(row=index, column=1, sticky="ew", padx=8)
        self.hardware_status = tk.Label(parent, bg=CARD, fg=MUTED, anchor="w")
        self.hardware_status.pack(fill="x", padx=18)
        self._render_hardware()

    def _request_hardware(self):
        if getattr(self, "_hardware_pending", False):
            return
        self._hardware_pending = True
        self._render_hardware()
        threading.Thread(target=self._read_hardware, args=(self.cfg["share_dir"],),
                         daemon=True).start()

    def _render_hardware(self):
        info, disk, address = getattr(self, "_hardware", ({}, "", ""))
        pending = getattr(self, "_hardware_pending", False)
        fallback = "读取中…" if pending else "尚未读取"
        if hasattr(self, "_hardware") and not pending:
            fallback = "无法读取"
        memory = info.get("memory_total")
        system = " · ".join(str(info[key]) for key in ("os_name", "os_version", "arch")
                            if info.get(key) not in (None, "", "未知"))
        values = {
            "name": info.get("hostname") or self.host_name,
            "system": system or fallback,
            "processor": info.get("cpu_model") or fallback,
            "ram": human_size(memory) if isinstance(memory, (int, float)) and memory > 0 else fallback,
            "disk": disk or fallback,
            "network": f"{address or fallback} · 端口 {self.http_port or '未监听'}",
            "version": f"{APP_VERSION} · …{self.cfg['device_id'][-6:]}",
        }
        if hasattr(self, "profile_address"):
            self.profile_address.set(address or fallback)
        for key, value in values.items():
            self.hardware_values[key].set(value if value != "未知" else "无法读取")
        self._set_btn_enabled(self.hardware_refresh, not pending)
        self.hardware_status.configure(text="正在读取本机信息…" if pending else (
            "读取结束，无法取得的项目已标明。" if hasattr(self, "_hardware") else "打开本页后自动读取。"))

    def _read_hardware(self, directory):
        try:
            info = system_info.computer_info() if system_info is not None else {}
        except Exception:
            info = {}
        try:
            free = shutil.disk_usage(directory).free
            disk = human_size(free)
        except OSError:
            disk = "无法读取"
        try:
            address = ", ".join(get_local_ips()) or "未发现可用 IPv4"
        except OSError:
            address = "无法读取"
        self.event_queue.put({"type": "hardware", "directory": directory, "data": (info, disk, address)})

    def _show_peer_menu(self, event, peer):
        # V4.7.2：自绘浮层菜单，按需重建以刷新回调
        menu = getattr(self, "_peer_note_menu", None)
        if menu is not None and menu.winfo_exists():
            try:
                menu.destroy()
            except Exception:
                pass
        menu = self._peer_note_menu = _make_menu(self.root)
        _menu_add(menu, "编辑设备备注", lambda: self._add_note(peer))
        self._popup_at_pointer(menu, event)

    def _note_current_peer(self):
        peer = self.discovery.resolve_target(self.msg_selected) if self.msg_selected else None
        if peer is None:
            self.status_var.set("请先选择一台在线设备")
            return
        self._add_note(peer)

    def _add_note(self, peer):
        value = simpledialog.askstring(
            "设备备注", f"给 {peer['name']}（{peer['ip']}）设置备注，留空清除。",
            initialvalue=self._peer_note(peer), parent=self.root)
        if value is None:
            return
        notes = dict(self.cfg.get("notes", {}))
        notes[peer["id"]] = value.strip()
        if not save_config(dict(self.cfg, notes=notes)):
            self.status_var.set("备注保存失败，请检查配置目录")
            return
        self.cfg["notes"] = notes
        self._refresh_members_page()
        self._refresh_msg_list()
        self._render_chat()
        self.status_var.set("备注已保存" if value.strip() else "备注已清除")

    def _add_manual_peer(self):
        value = simpledialog.askstring(
            "手动输入对方地址",
            "输入对方 IP 或 IP:端口，例如 192.168.1.20 或 192.168.1.20:8765",
            parent=self.root)
        if value is None:
            return
        value = value.strip().replace("http://", "")
        if not value:
            return
        if ":" in value:
            ip, port_s = value.split(":", 1)
            if not port_s.isdigit():
                messagebox.showwarning(APP_NAME, "端口格式不正确")
                return
            port = int(port_s)
        else:
            ip, port = value, HTTP_BASE_PORT
        try:
            ip = str(ipaddress.IPv4Address(ip.strip()))
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            self.status_var.set("请输入有效的 IPv4 地址和端口")
            return
        self.status_var.set(f"正在检测 {ip}:{port}…")
        threading.Thread(target=self._probe_manual_peer, args=(ip, port), daemon=True).start()

    def _probe_manual_peer(self, ip, port):
        error = ""
        try:
            with socket.create_connection((ip, port), timeout=2.0):
                pass
        except OSError as exc:
            error = str(exc)
        self.event_queue.put({"type": "manual_probe", "ip": ip, "port": port, "error": error})

    def _quick_send(self, p: dict):
        self.selected_targets = {p["id"]: p}
        self._open_message_with(p)

    def on_show_members(self):
        self._refresh_members_page()

    # ---------- 历史记录页 ----------
    def build_history_page(self, parent):
        parent.configure(bg=CARD)
        wrap = tk.Frame(parent, bg=CARD)
        wrap.pack(fill="both", expand=True, padx=(28, 40))
        self.history_filter = tk.StringVar(value="全部")
        self.history_search = ttk.Entry(wrap, textvariable=self.file_search)
        self.history_tree = ttk.Treeview(wrap, columns=("dir","name","cat","peer","time","size","status"))
        self.history_cards = self._scrolling_content(wrap, CARD)
        self.history_widgets = {}
        self.history_limit = 60
        self.history_more = self._btn(self.history_cards, "显示更多记录", self._more_history, "outline")
        self.history_empty = tk.Label(self.history_cards, text="暂无记录", bg=CARD, fg=MUTED)
        self._history_rows = []
        self._refresh_history()

    def _open_history_item(self, locate):
        record = self._history_selected()
        if not record or not record["path"]:
            self.status_var.set("本机没有此记录对应的接收文件")
        elif locate:
            self._open_dir_of(record["path"])
        else:
            self._open_path(record["path"])

    def _history_selected(self):
        sel = self.history_tree.selection()
        if not sel:
            return None
        return self._history_by_id.get(sel[0])

    def on_show_transfer(self):
        self._select_file_tab()

    def _history_mtime(self):
        source = RECV_RECORDS_PATH if self.file_tab.get() == "已接收" else SENT_RECORDS_PATH
        try:
            return source.stat().st_mtime_ns
        except OSError:
            return 0

    def _refresh_history(self):
        self._history_stamp = self._history_mtime()
        kw = self.history_search.get().strip().lower()

        def _cat_label(name: str) -> str:
            if file_categories is None:
                return "其他"
            return file_categories.CATEGORY_NAMES.get(
                file_categories.backfill_category(name), "其他")

        rows = []
        for r in load_json(SENT_RECORDS_PATH, []):
            name = r.get("name", "")
            rows.append({"dir": "发送", "name": name,
                         "cat": _cat_label(name),
                         "peer": r.get("target_name", ""), "time": r.get("time", ""),
                         "size": r.get("size", 0), "status": r.get("status", ""),
                         "path": "", "kind": "sent", "rid": r.get("id", "")})
        for rid, r in load_json(RECV_RECORDS_PATH, {}).items():
            name = r.get("name", "")
            rows.append({"dir": "接收", "name": name,
                         "cat": _cat_label(name),
                         "peer": r.get("from", ""), "time": r.get("time", ""),
                         "size": r.get("size", 0), "status": "已接收",
                         "path": r.get("path", ""), "kind": "recv", "rid": rid})
        rows.sort(key=lambda x: x["time"], reverse=True)
        filt = self.history_filter.get()
        self._history_rows = [x for x in rows
                              if (filt == "全部" or x["dir"] == filt)
                              and (self.file_type.get() == "全部文件类型" or x["cat"] == self.file_type.get())
                              and (not kw or kw in x["name"].lower()
                                   or kw in x["peer"].lower())]
        records = self._history_by_id = {}
        duplicates = {}
        desired = []
        for record in self._history_rows:
            key = f"{record['kind']}:{record['rid'] or (record['name'], record['time'], record['peer'])}"
            duplicates[key] = duplicates.get(key, 0) + 1
            iid = f"{key}:{duplicates[key]}"
            records[iid] = record
            desired.append(iid)
        existing = set(self.history_tree.get_children())
        for iid in existing - records.keys():
            self.history_tree.delete(iid)
        for index, iid in enumerate(desired):
            item = records[iid]
            values = (item["dir"], item["name"], item["cat"], item["peer"], item["time"],
                      human_size(item["size"]), item["status"])
            if self.history_tree.exists(iid):
                if tuple(self.history_tree.item(iid, "values")) != values:
                    self.history_tree.item(iid, values=values)
                if self.history_tree.index(iid) != index:
                    self.history_tree.move(iid, "", index)
            else:
                self.history_tree.insert("", index, iid=iid, values=values)

        self.received_chat_cache = None
        self._paint_history(desired)
        if self.file_tab.get() in ("已接收", "已发送"):
            self.file_count.configure(text=f"{len(desired)} 条记录")

    def _more_history(self):
        self.history_limit += 60
        self._paint_history(list(self._history_by_id))

    def _history_action(self, iid, action):
        self.history_tree.selection_set(iid)
        action()

    def _paint_history(self, order):
        visible = order[:self.history_limit]
        rows = self.history_widgets
        for iid in rows.keys() - set(visible):
            rows.pop(iid).destroy()
        self.history_more.pack_forget()
        self.history_empty.pack_forget()
        previous = None
        for iid in visible:
            record = self._history_by_id[iid]
            row = rows.get(iid)
            if row is None:
                row = rows[iid] = Surface(self.history_cards, CARD, BORDER)
                body = row.body
                row.icon = tk.Label(body, bg=SOFT_BG, bd=0)
                row.icon.pack(side="left", padx=(12, 16), pady=10)
                menu = _make_menu(body)
                for caption, action in (("打开文件", lambda: self._open_history_item(False)),
                                        ("打开所在目录", lambda: self._open_history_item(True)),
                                        ("删除记录", self._history_delete_record),
                                        ("移入回收站", self._history_delete_file)):
                    if not record["path"] and caption != "删除记录":
                        continue
                    _menu_add(menu, caption, lambda key=iid, fn=action: self._history_action(key, fn))
                more = self._btn(body, "···", lambda m=menu, r=row: self._popup_for_button(m, r.more), "ghost", width=36, height=30)
                row.more = more
                more.pack(side="right", padx=12)
                labels = tk.Frame(body, bg=CARD)
                labels.pack(side="left", fill="x", expand=True)
                row.title = tk.Label(labels, bg=CARD, fg=TEXT, font=(UI_FONT, 10, "bold"), anchor="w")
                row.title.pack(fill="x")
                row.detail = tk.Label(labels, bg=CARD, fg=MUTED, anchor="w")
                row.detail.pack(fill="x", pady=(4, 0))
                for widget in (row, body, labels, row.title, row.detail, row.icon):
                    widget.bind("<<LandropContext>>", lambda e, m=menu: self._popup_at_pointer(m, e))
                    if record["path"]:
                        widget.bind("<Double-1>", lambda _, key=iid: self._history_action(key, lambda: self._open_history_item(False)))
            row.icon.configure(image=ui_icons.photo(self.root, {"视频":"video","压缩包":"archive"}.get(record["cat"],"file"), PRIMARY, 24),
                               width=44, height=46)
            row.title.configure(text=record["name"])
            row.detail.configure(text=" · ".join(str(v) for v in (record["peer"], human_size(record["size"]), record["time"], record["status"]) if v))
            row.pack(fill="x", pady=(6, 8), **({"after":previous} if previous else {}))
            previous = row
        if not visible:
            self.history_empty.pack(pady=20)
        if len(order) > len(visible):
            self.history_more.pack(pady=8)

    def _history_delete_record(self):
        row = self._history_selected()
        if not row:
            messagebox.showinfo(APP_NAME, "请先在历史记录中选择一条记录。")
            return
        if not messagebox.askyesno("删除记录", "仅从历史清单中删除该记录，本地文件保留。确定继续？"):
            return
        if row["kind"] == "recv":
            records = load_json(RECV_RECORDS_PATH, {})
            records.pop(row["rid"], None)
            save_json_atomic(RECV_RECORDS_PATH, records)
        else:
            records = [r for r in load_json(SENT_RECORDS_PATH, [])
                       if r.get("id") != row["rid"]]
            save_json_atomic(SENT_RECORDS_PATH, records)
        self._refresh_history()
        self.status_var.set("✅ 记录已删除，本地文件保留")

    def _history_delete_file(self):
        row = self._history_selected()
        if not row:
            messagebox.showinfo(APP_NAME, "请先在历史记录中选择一条记录。")
            return
        if row["kind"] != "recv" or not row["path"]:
            messagebox.showinfo(APP_NAME, "发送记录对应远端文件，本机无本地文件可删除。")
            return
        if not messagebox.askyesno("删除文件", f"将把「{row['name']}」移入回收站，并删除对应记录。确定？"):
            return
        if move_to_recycle_bin(Path(row["path"])):
            records = load_json(RECV_RECORDS_PATH, {})
            records.pop(row["rid"], None)
            save_json_atomic(RECV_RECORDS_PATH, records)
            self.status_var.set("✅ 文件已移入回收站，记录已删除")
        else:
            messagebox.showwarning(APP_NAME, "文件已不存在或删除失败。")

    def on_show_history(self):
        self._refresh_history()

    # ---------- 设置页 ----------
    def build_settings_page(self, parent):
        _, rec_card = self._card(self.settings_groups["接收与传输"], "接收策略")
        self.policy_var = tk.StringVar(value=self.cfg.get("receive_mode", POLICY_OPEN))
        row_mode = tk.Frame(rec_card, bg=CARD)
        row_mode.pack(fill="x", padx=12, pady=(6, 2))
        policy_buttons = {}
        for mode in POLICY_MODES:
            button = self._btn(row_mode, POLICY_LABELS[mode], lambda selected=mode: self._set_policy(selected),
                               "ghost", height=33)
            button.pack(side="left", padx=(0, 6))
            policy_buttons[mode] = button

        def style_policy(*_):
            active = self.policy_var.get()
            for mode, button in policy_buttons.items():
                button.configure(kind="secondary" if mode == active else "ghost")
        self.policy_var.trace_add("write", style_policy)
        style_policy()
        row_quota = tk.Frame(rec_card, bg=CARD)
        row_quota.pack(fill="x", padx=12, pady=(4, 2))
        tk.Label(row_quota, text="条件模式阈值", bg=CARD, fg=TEXT,
                 font=(UI_FONT, 9)).pack(side="left")
        self.quota_combo = FlatChoice(row_quota, width=10,
                                        values=["500MB", "1GB", "2GB", "5GB",
                                                "10GB", "20GB"])
        self.quota_combo.pack(side="left", padx=8)
        self.quota_combo.bind("<<ComboboxSelected>>", self._on_quota_change)
        quota_summary = tk.Frame(rec_card, bg=CARD)
        quota_summary.pack(fill="x", padx=12, pady=(2, 6))
        self.quota_info = tk.Label(quota_summary, text="", bg=CARD, fg=MUTED,
                                   font=(UI_FONT, 8))
        self.quota_info.pack(side="left")
        self._btn(row_quota, "重置今日累计", self._on_reset_quota, "soft").pack(side="right")
        _, folder_card = self._card(self.settings_groups["接收与传输"], "接收目录")
        row_dir = tk.Frame(folder_card, bg=CARD)
        row_dir.pack(fill="x", padx=12, pady=(4, 10))
        self._btn(row_dir, "更改目录", self._change_dir, "soft").pack(side="right")
        self.receive_folder_label = folder_label = tk.Label(row_dir, text=self.cfg["share_dir"],
                                bg=INPUT_BG, fg=TEXT, font=(UI_FONT, 9), justify="left", anchor="w", padx=10, pady=8)
        folder_label.pack(side="left", fill="x", expand=True)
        folder_label.bind("<Configure>", lambda event: folder_label.configure(
            wraplength=max(1, event.width - 8)))
        row_custom = tk.Frame(rec_card, bg=CARD)
        row_custom.pack(fill="x", padx=12, pady=(0, 10))
        tk.Label(row_custom, text="自定义阈值（MB）", bg=CARD, fg=TEXT,
                 font=(UI_FONT, 9)).pack(side="left")
        self.quota_custom_var = tk.StringVar()
        tk.Entry(row_custom, textvariable=self.quota_custom_var, width=8,
                 bg=INPUT_BG, fg=TEXT, relief="flat",
                 font=(UI_FONT, 9)).pack(side="left", padx=8)
        self._btn(row_custom, "应用自定义", self._on_custom_quota,
                  "ghost").pack(side="left", padx=6)
        self._refresh_quota_info()

        # 外观分组（浅 / 深 / 跟随系统）
        _, startup_card = self._card(self.settings_groups["外观与常规"], "启动")
        startup_row = tk.Frame(startup_card, bg=CARD)
        startup_row.pack(fill="x", padx=12, pady=(5, 10))
        self.auto_start_switch = ToggleSwitch(startup_row, self.cfg.get("auto_start", True),
                                              command=self._set_auto_start)
        self.auto_start_switch.pack(side="left")
        tk.Label(startup_row, text="登录后自动启动", bg=CARD, fg=TEXT).pack(side="left", padx=8)

        _, app_card = self._card(self.settings_groups["外观与常规"], "外观")
        theme_mode = self.cfg.get("theme_mode", "light")
        row_theme = tk.Frame(app_card, bg=CARD)
        row_theme.pack(fill="x", padx=12, pady=(6, 10))
        for mode, label in (("light", "浅色"), ("dark", "深色"), ("system", "跟随系统")):
            self._btn(row_theme, label, lambda selected=mode: self.set_theme(selected),
                      "secondary" if mode == theme_mode else "ghost", height=33).pack(
                          side="left", padx=(0, 6))

        # 归档与动效分组（可选分类归档，默认关闭；减少动态效果）
        _, extra_card = self._card(self.settings_groups["接收与传输"], "归档")
        row_archive = tk.Frame(extra_card, bg=CARD)
        row_archive.pack(fill="x", padx=12, pady=(6, 2))
        self.archive_switch = ToggleSwitch(
            row_archive, self.cfg.get("archive_by_category", False),
            command=self._on_archive_toggle)
        self.archive_switch.pack(side="left")
        tk.Label(row_archive,
                 text="按类型分类归档接收文件（默认关闭，保持原有接收路径）",
                 bg=CARD, fg=TEXT, font=(UI_FONT, 9)
                 ).pack(side="left", padx=10)


        # 安全分组（临时网页共享，默认关闭）
        _, sec_card = self._card(self.settings_groups["接收与传输"], "安全")
        sec_row = tk.Frame(sec_card, bg=CARD)
        sec_row.pack(fill="x", padx=12, pady=(6, 10))
        self.webshare_switch = ToggleSwitch(
            sec_row, self.cfg.get("web_share_enabled", False),
            command=self._on_webshare_toggle)
        self.webshare_switch.pack(side="left")
        tk.Label(sec_row,
                 text="临时网页共享（默认关闭；开启后仅在本机局域网内生成限时访问链接）",
                 bg=CARD, fg=TEXT, font=(UI_FONT, 9)
                 ).pack(side="left", padx=10)

        # 消息分组（免打扰 / 提示音 / 清空历史）
        _, msg_card = self._card(self.settings_groups["消息与通知"], "消息")
        self.msg_settings_box = tk.Frame(msg_card, bg=CARD)
        self.msg_settings_box.pack(fill="x", padx=12, pady=(4, 10))
        row_mute = tk.Frame(self.msg_settings_box, bg=CARD)
        row_mute.pack(fill="x", pady=(2, 2))
        self.msg_mute_switch = ToggleSwitch(
            row_mute, self.cfg.get("message_mute", False),
            command=self._on_msg_mute_toggle)
        self.msg_mute_switch.pack(side="left")
        tk.Label(row_mute, text="消息免打扰（静默接收、保留未读，不弹窗不响铃）",
                 bg=CARD, fg=TEXT, font=(UI_FONT, 9)).pack(side="left", padx=10)
        row_sound = tk.Frame(self.msg_settings_box, bg=CARD)
        row_sound.pack(fill="x", pady=(2, 2))
        self.msg_sound_switch = ToggleSwitch(
            row_sound, self.cfg.get("message_sound", True),
            command=self._on_msg_sound_toggle)
        self.msg_sound_switch.pack(side="left")
        tk.Label(row_sound, text="消息提示音", bg=CARD, fg=TEXT,
                 font=(UI_FONT, 9)).pack(side="left", padx=10)
        row_clear = tk.Frame(self.msg_settings_box, bg=CARD)
        row_clear.pack(fill="x", pady=(6, 2))
        self._btn(row_clear, "清空消息历史", self._clear_all_messages,
                  "danger").pack(side="left")

        # 网络分组
        _, help_card = self._card(self.settings_groups["关于软件"], "帮助与版本")
        self.tray_close_var = tk.BooleanVar(value=self.cfg.get("tray_on_close", True))
        _tpal = {k: globals()[k] for k in ("CARD", "TEXT", "PRIMARY", "SOFT_BG", "HOVER_BG", "BORDER", "MUTED")}
        tray = FlatCheckRow(help_card, self.tray_close_var, "关闭窗口时最小化到托盘", _tpal,
                            command=self._set_tray_on_close)
        tray.pack(fill="x", padx=12, pady=(4, 0))
        help_row = tk.Frame(help_card, bg=CARD)
        help_row.pack(fill="x", padx=12, pady=(4, 8))
        for label, action in (("使用说明", self._show_help), ("诊断信息", self._show_diagnostics),
                              ("关于", self._show_about)):
            self._btn(help_row, label, action, "ghost", height=32).pack(side="left", padx=(0, 6))

        # 关于分组
        _, about_card = self._card(self.settings_groups["关于软件"], "关于")
        info = tk.Frame(about_card, bg=CARD)
        info.pack(fill="x", padx=12, pady=(6, 10))
        tk.Label(info, text=f"{APP_NAME}　{APP_VERSION}", bg=CARD, fg=TEXT,
                 font=(UI_FONT, 10, "bold")).pack(anchor="w")
        tk.Label(info, text=f"设备 ID：{self.cfg['device_id']}", bg=CARD, fg=MUTED,
                 font=(UI_FONT, 8)).pack(anchor="w")
        tk.Label(info, text=COPYRIGHT, bg=CARD, fg=MUTED,
                 font=(UI_FONT, 8)).pack(anchor="w")

    def _sync_menu_var(self, key: str, on: bool):
        if hasattr(self, "menu_vars") and key in self.menu_vars:
            self.menu_vars[key].set(on)

    def _refresh_quota_info(self):
        if not hasattr(self, "quota"):
            return
        snap = self.quota.snapshot()
        self.quota_info.config(
            text=f"已接收 {human_size(snap['completed'])}　在途预留 "
                 f"{human_size(snap['reserved'])}　剩余 {human_size(snap['remaining'])}")
        mb = int(self.cfg.get("quota_threshold_mb", DEFAULT_QUOTA_MB))
        label = MB_LABELS.get(mb, "5GB")
        if hasattr(self, "quota_combo"):
            self.quota_combo.set(label)

    def _on_policy_change(self):
        mode = self.policy_var.get()
        if mode not in POLICY_MODES:
            return
        self.cfg["receive_mode"] = mode
        save_config(self.cfg)
        self.discovery.update_policy(mode)
        self._refresh_profile_summary()
        self.status_var.set(f"接收策略：{POLICY_LABELS[mode]}")

    def _on_quota_change(self, _evt=None):
        label = self.quota_combo.get()
        mb = LABEL_MB.get(label, DEFAULT_QUOTA_MB)
        self.cfg["quota_threshold_mb"] = mb
        save_config(self.cfg)
        self._refresh_quota_info()
        self.status_var.set(f"✅ 条件模式阈值：{label}")

    def _on_custom_quota(self):
        v = self.quota_custom_var.get().strip()
        try:
            mb = int(float(v))
            if mb <= 0:
                raise ValueError
        except Exception:
            self.status_var.set("⚠ 自定义阈值需为正整数 MB")
            return
        self.cfg["quota_threshold_mb"] = mb
        save_config(self.cfg)
        self.quota.cfg = self.cfg
        self._refresh_quota_info()
        self.status_var.set(f"✅ 条件模式阈值：{mb}MB")

    def _on_archive_toggle(self, on: bool):
        self.cfg["archive_by_category"] = bool(on)
        save_config(self.cfg)
        self.status_var.set("✅ 分类归档已" + ("开启" if on else "关闭"))

    def _on_reduced_motion_toggle(self, on: bool):
        self.cfg["reduced_motion"] = bool(on)
        save_config(self.cfg)
        if flat_widgets is not None:
            flat_widgets.set_reduced_motion(bool(on))
        self.status_var.set("✅ 减少动态效果已" + ("开启" if on else "关闭"))

    def _on_webshare_toggle(self, on: bool):
        self.cfg["web_share_enabled"] = bool(on)
        save_config(self.cfg)
        if not on:
            revoke_web_share()
        self.status_var.set("✅ 临时网页共享已" + ("开启" if on else "关闭"))

    def _on_reset_quota(self):
        if not messagebox.askyesno("重置累计", "确定清零今日已接收累计？在途预留不会被清除。"):
            return
        self.quota.reset_today()
        self._refresh_quota_info()
        self.status_var.set("✅ 今日累计已重置")

    def _on_msg_mute_toggle(self, on: bool):
        self.cfg["message_mute"] = bool(on)
        save_config(self.cfg)
        self._sync_menu_var("message_mute", on)
        self.status_var.set("✅ 消息免打扰已" + ("开启" if on else "关闭"))

    def _on_msg_sound_toggle(self, on: bool):
        self.cfg["message_sound"] = bool(on)
        save_config(self.cfg)
        self._sync_menu_var("message_sound", on)
        self.status_var.set("✅ 消息提示音已" + ("开启" if on else "关闭"))

    def _clear_all_messages(self):
        if not messagebox.askyesno(APP_NAME, "确定清空全部本地消息历史吗？此操作不可恢复。"):
            return
        self.messages.clear_all()
        self.msg_selected = None
        # V4.6.9 A：清空会话视图缓存池
        for view in list(self._chat_views.values()):
            if view.winfo_exists():
                view.destroy()
        self._chat_views.clear()
        self._chat_scroll_pos.clear()
        self._chat_active_key = None
        self.msg_chat_frame = self._chat_view(None)
        self.msg_chat_frame.grid(row=0, column=0, sticky="nsew")
        self._refresh_msg_list()
        self._render_chat()
        self.status_var.set("✅ 消息历史已清空")

    # ---------- 待发区操作 ----------
    def _pick_files(self):
        files = filedialog.askopenfilenames(title="选择待发送文件（可多选）")
        self._add_pending(list(files))

    def _drop_pending(self, event):
        self._add_pending([p for p in parse_drop_paths(event.data) if Path(p).is_file() or Path(p).is_dir()])

    def _pending_label(self, fp: str) -> str:
        """待发清单条目：文件名 · 分类 · 大小（分类由统一字典给出，仅展示标签）。"""
        name = Path(fp).name
        if file_categories is not None:
            cat = file_categories.classify_path(fp)
            label = file_categories.CATEGORY_NAMES.get(cat, "其他")
        else:
            label = "其他"
        try:
            size = human_size(Path(fp).stat().st_size)
        except Exception:
            size = "-"
        return f"{name}　{label}　{size}"

    def _add_pending(self, files):
        added = 0
        for f in files:
            if f not in self.pending_files:
                self.pending_files.append(f)
                self.pend_box.insert(tk.END, self._pending_label(f))
                added += 1
        if added:
            self.status_var.set(f"已加入 {added} 个待发文件，共 {len(self.pending_files)} 个")
        self._refresh_workspace_meta()

    def _remove_pending(self):
        for i in reversed(self.pend_box.curselection()):
            self.pend_box.delete(i)
            del self.pending_files[i]
        self._refresh_workspace_meta()

    def _clear_pending(self):
        self.pending_files.clear()
        self.pend_box.delete(0, tk.END)
        self._refresh_workspace_meta()

    # ---------- 发送 ----------
    def _build_and_start(self, files: list, targets=None, message="", conversation=None):
        prepared = []
        dirs = []
        for fp in files:
            p = Path(fp)
            try:
                if p.is_dir():
                    manifest = scan_folder(p)
                    base = p.name
                    dirs.extend(f"{base}/{d}" for d in manifest["dirs"])
                    for ff in manifest["files"]:
                        rel = f"{base}/{ff['rel']}"
                        prepared.append({
                            "file_id": str(uuid.uuid4()),
                            "name": Path(ff["rel"]).name, "path": str(p / ff["rel"]),
                            "rel": rel, "size": ff["size"], "sha256": ff["sha256"],
                            "done_bytes": 0, "status": "排队",
                        })
                else:
                    size = p.stat().st_size
                    sha = sha256_file(p)
                    prepared.append({
                        "file_id": str(uuid.uuid4()), "name": p.name,
                        "path": str(p), "rel": p.name,
                        "size": size, "sha256": sha, "done_bytes": 0,
                        "status": "排队",
                    })
            except Exception as e:
                self.event_queue.put({"type": "send_prepared", "error": str(e)})
                return
        self.event_queue.put({"type": "send_prepared", "files": files, "prepared": prepared,
                              "dirs": dirs, "targets": targets or {}, "message": message,
                              "conversation": conversation})

    def _submit_prepared(self, event):
        self._preparing_send = False
        if "error" in event:
            self.status_var.set(f"读取文件失败：{event['error']}")
            self._refresh_workspace_meta()
            return
        submitted_ids = set()
        for pid, selected in event["targets"].items():
            peer = self.discovery.resolve_target(pid)
            if peer is None:
                continue
            task = self.tasks.create_task(
                "send", pid, self._peer_display(selected), peer["ip"], peer["port"],
                [dict(file) for file in event["prepared"]], event["message"])
            task["dirs"] = event["dirs"]
            self.engine.start_task(task)
            submitted_ids.add(pid)
        submitted = len(submitted_ids)
        conversation = event["conversation"]
        retry = getattr(self, "_attachment_retry", {})
        if submitted and submitted < len(event["targets"]):
            retry[conversation] = (tuple(event["files"]), set(event["targets"]) - submitted_ids)
        elif submitted:
            retry.pop(conversation, None)
        self._attachment_retry = retry
        if submitted == len(event["targets"]) and submitted:
            conversation = event["conversation"]
            if conversation == self.msg_selected:
                self.pending_files = [path for path in self.pending_files if path not in event["files"]]
                self.pend_box.delete(0, tk.END)
                for path in self.pending_files:
                    self.pend_box.insert(tk.END, self._pending_label(path))
            elif hasattr(self, "_attachment_drafts"):
                pending = self._attachment_drafts.get(conversation, [])
                self._attachment_drafts[conversation] = [path for path in pending if path not in event["files"]]
        self.status_var.set(f"已提交 {submitted}/{len(event['targets'])} 位成员")
        self._refresh_workspace_meta()

    # ---------- 事件轮询 ----------
    def _poll_interval(self):
        """V4.6.9 F：自适应轮询间隔。
        - 有进行中传输 / 窗口在前台：200ms（保证进度条流畅）
        - 窗口最小化或不在前台且无传输：600ms（空闲降频，省 CPU）
        - 连续多轮无任何事件：800ms
        """
        try:
            active_states = {"传输中", "排队", "暂停", "重连中", "等待确认"}
            if any(t.get("status") in active_states for t in self.tasks.all_tasks()) or self.incoming_views:
                self._poll_idle_rounds = 0
                return 200
            if self.root.state() == "iconic":
                return 800
            try:
                if self.root.focus_displayof() is not None:
                    self._poll_idle_rounds = 0
                    return 200
            except tk.TclError:
                pass
            idle = getattr(self, "_poll_idle_rounds", 0) + 1
            self._poll_idle_rounds = idle
            return 600 if idle < 25 else 800
        except Exception:
            return 200

    def _poll_events(self):
        """UI 心跳（V4.6.7 关键加固）：任何单个事件的处理异常都不能中断轮询链，
        否则进度冻结、通知不弹、界面表现为"卡死"。after 必须在 finally 中重新注册。
        V4.6.9 F：间隔按 _poll_interval() 自适应。"""
        try:
            self._poll_events_once()
        except Exception as error:
            log_crash("poll", error, "_poll_events")
        finally:
            # V4.6.9 F：间隔自适应；间隔计算本身出错绝不能拖垮 after 链（退回 500ms）
            try:
                interval = self._poll_interval()
            except Exception:
                interval = 500
            try:
                self.root.after(interval, self._poll_events)
            except Exception:
                pass  # 主窗口已销毁（退出中）

    def _poll_events_once(self):
        refresh = set()
        got_event = False
        try:
            for _ in range(200):
                ev = self.event_queue.get_nowait()
                got_event = True
                t = ev["type"]
                if t == "network_report":
                    self._diagnostic_running = False
                    self._show_network_report(ev["text"])
                    self._set_btn_enabled(self.network_detect_button, True)
                    self._set_btn_enabled(self.network_repair_button, True)
                elif t == "firewall_result":
                    self._on_firewall_result(ev["ok"], ev["text"])
                elif t == "manual_probe":
                    if ev["error"]:
                        self.status_var.set(f"无法连接 {ev['ip']}:{ev['port']} · {ev['error']}")
                    else:
                        self.discovery.add_manual(ev["ip"], ev["port"])
                        self.status_var.set(f"地址已添加，端口可达 · {ev['ip']}:{ev['port']}")
                        self._refresh_members_page()
                        self._refresh_msg_list()
                elif t == "hardware":
                    self._hardware_pending = False
                    if ev["directory"] != self.cfg["share_dir"]:
                        self._request_hardware()
                    else:
                        self._hardware = ev["data"]
                        self._render_hardware()
                elif t == "send_prepared":
                    self._submit_prepared(ev)
                elif t == "incoming_start":
                    self.incoming_views[ev["key"]] = {
                        "task_id":"recv:"+ev["task_id"], "target_id":ev["peer_id"], "target_name":ev["peer"],
                        "direction":"receive", "status":"传输中", "created":now_str(), "updated":now_str(),
                        "files":[{"file_id":"recv:"+ev["file_id"], "name":ev["name"], "size":ev["size"],
                                  "done_bytes":ev["offset"], "status":"传输中"}]}
                    refresh.add("transfer")
                elif t == "incoming_progress":
                    incoming = self.incoming_views.get(ev["key"])
                    if incoming:
                        file = incoming["files"][0]
                        file.update(done_bytes=ev["done_bytes"], speed=ev["speed"])
                        if ev["speed"] > 0:
                            file["eta"] = max(0, file["size"]-file["done_bytes"]) / ev["speed"]
                        refresh.add("transfer")
                elif t == "incoming_end":
                    self.incoming_views.pop(ev["key"], None)
                    refresh.add("transfer")
                elif t == "received":
                    self.received_chat_cache = None
                    if self.cfg.get("message_sound", True):
                        play_alert()
                    self._show_notification(
                        f"📥 收到 {ev['from']} 的文件",
                        f"{ev['name']}（{human_size(ev['size'])}）已保存到接收目录",
                        open_dir=True)
                    refresh.add("receive")
                elif t == "request_in":
                    if not self.cfg.get("message_mute", False):
                        play_alert()
                    refresh.add("receive")
                elif t == "recalled":
                    self._show_notification(
                        "↩ 文件被撤回",
                        f"{ev['from']} 撤回了 {ev['name']}，文件已移入回收站")
                elif t == "recall_failed":
                    self.status_var.set(f"撤回失败：{ev.get('name', '')} 文件已不在原位置")
                elif t == "message_in":
                    peer_id = ev["peer_id"]
                    focused = self.root.focus_displayof()
                    if not self.cfg.get("message_mute", False):
                        if self.cfg.get("message_sound", True):
                            play_alert()
                        self._show_notification(
                            f"{ev.get('peer_name') or '同事'} 发来消息",
                            ev.get("text", "收到新消息").replace("\n", " ")[:100],
                            conversation=peer_id)
                    refresh.add("messages")
                    if (focused is not None and focused.winfo_toplevel() is self.root
                            and self._current_page == "message" and self.root.state() == "normal"
                            and self.msg_selected == peer_id and self.msg_canvas.yview()[1] >= 0.99):
                        self.messages.mark_read(peer_id)

                elif t in ("message_status", "message_recalled"):
                    refresh.add("messages")
                elif t in ("progress", "task_update"):
                    refresh.add("transfer")
        except queue.Empty:
            pass
        if "messages" in refresh:
            self._refresh_msg_list()
            self._render_chat()
        if "receive" in refresh:
            self._refresh_receive()
        if self._current_page == "transfer" and self.file_tab.get() in ("已接收", "已发送") and refresh.intersection(("receive", "transfer")):
            if "receive" in refresh or getattr(self, "_history_stamp", None) != self._history_mtime():
                self._refresh_history()
        if "transfer" in refresh:
            self._refresh_transfer()
            if self._current_page == "message":
                self._render_chat()
        self._refresh_tray()
        return got_event

    # ---------- 通知 ----------
    def _show_notification(self, title, body, open_dir=False, conversation=None):
        # V4.6.10（项 10）：优先系统级通知（长停留 + 连续消息平滑合并）；
        # 系统通道不可用时回退应用内浮窗。tag 用会话/类型，连续同 tag 由系统原地更新。
        if system_notify is not None:
            tag = conversation or ("recv" if open_dir else "info")
            fallback = lambda: self.root.after(0, lambda: self._show_notification_fallback(
                title, body, open_dir, conversation))
            try:
                system_notify.notify_async(title, body, tag=tag, on_fail=fallback,
                                           conv=conversation)
                return
            except Exception:
                pass
        self._show_notification_fallback(title, body, open_dir, conversation)

    def _show_notification_fallback(self, title, body, open_dir=False, conversation=None):
        self.notification_windows[:] = [item for item in self.notification_windows if item.winfo_exists()]
        if len(self.notification_windows) >= 4:
            self.notification_windows.pop(0).destroy()
        win = tk.Toplevel(self.root, takefocus=False)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        W, H = 360, 124 if open_dir or conversation else 96
        used_slots = {item.notification_slot for item in self.notification_windows}
        slot = win.notification_slot = next(index for index in range(4) if index not in used_slots)
        sh = self.root.winfo_screenheight()
        win.geometry(f"{W}x{H}+14+{max(0, sh - H - 56 - slot * 132)}")
        outer = tk.Frame(win, bg=BORDER)
        outer.pack(fill="both", expand=True)
        card = tk.Frame(outer, bg=CARD)
        card.pack(fill="both", expand=True, padx=1)
        tk.Frame(card, bg=DANGER if conversation else PRIMARY, width=4).pack(side="left", fill="y")
        content = tk.Frame(card, bg=CARD)
        content.pack(side="left", fill="both", expand=True, padx=14, pady=10)
        tk.Label(content, text=title, bg=CARD, fg=TEXT,
                 font=(UI_FONT, 10, "bold"), anchor="w").pack(fill="x")
        tk.Label(content, text=body, bg=CARD, fg=MUTED, font=(UI_FONT, 9),
                 anchor="w", wraplength=310, justify="left").pack(fill="x", pady=(3, 0))
        if open_dir:
            self._btn(content, "📂 打开接收目录", self._open_share_dir, "soft"
                      ).pack(anchor="w", pady=(7, 0))
        if conversation:
            def open_conversation():
                win.destroy()
                self._show_window()
                self.show_page("message")
                if self._batch_panel_open:
                    self._close_batch_panel()
                self._open_conversation(conversation)
            self._btn(content, "查看消息", open_conversation, "soft", height=27).pack(
                anchor="w", pady=(6, 0))
        close = tk.Label(card, text="✕", bg=CARD, fg=MUTED,
                         font=(UI_FONT, 9), cursor="hand2")
        close.pack(side="right", padx=(0, 10), anchor="n", pady=8)
        close.bind("<Button-1>", lambda _: win.winfo_exists() and win.destroy())
        self.notification_windows.append(win)
        win.after(NOTIFY_TTL_MS,
                  lambda: win.winfo_exists() and win.destroy())

    # ---------- V4.6.11：通知直达 / 推送更新 ----------
    def open_conversation_external(self, conv=None):
        """系统通知点击 / IPC 唤起：前台化并打开指定会话。"""
        self._show_window()
        self.show_page("message")
        if self._batch_panel_open:
            self._close_batch_panel()
        if conv:
            self._open_conversation(conv)

    def _pump_notify(self):
        if system_notify is not None:
            try:
                system_notify.pump()
            except Exception:
                pass
        self.root.after(150, self._pump_notify)

    # ---------- 文件 / 目录打开 ----------
    def _open_path(self, path: str):
        try:
            if IS_MAC:
                subprocess.run(["/usr/bin/open", str(Path(path).absolute())], check=True)
            else:
                os.startfile(path)
        except Exception as e:
            messagebox.showwarning(APP_NAME, f"打开失败：{e}")

    def _open_dir_of(self, path: str):
        try:
            if IS_MAC:
                subprocess.run(["/usr/bin/open", "-R", str(Path(path).absolute())], check=True)
            else:
                os.startfile(str(Path(path).parent))
        except Exception as e:
            messagebox.showwarning(APP_NAME, f"打开目录失败：{e}")

    def _open_share_dir(self):
        self._open_path(self.cfg["share_dir"])

    def _change_dir(self):
        d = filedialog.askdirectory(title="选择接收/共享目录")
        if not d:
            return
        target = Path(d)
        try:
            target.mkdir(parents=True, exist_ok=True)
            probe = target / f".write_test_{uuid.uuid4().hex[:6]}.tmp"
            with open(probe, "wb") as f:
                f.write(b"ok")
            probe.unlink()
        except Exception as e:
            messagebox.showerror(APP_NAME,
                f"该目录无法写入文件，接收目录未更改：\n{e}\n请更换有写权限的目录。")
            self.status_var.set("⚠ 目录不可写，已保持原目录")
            return
        if not save_config(dict(self.cfg, share_dir=str(target))):
            self.status_var.set("接收目录保存失败，仍使用原目录")
            messagebox.showwarning(APP_NAME, "配置写入失败，仍使用原接收目录。")
            return
        self.cfg["share_dir"] = str(target)
        self.receive_folder_label.configure(text=str(target))
        if hasattr(self, "_hardware"):
            self._request_hardware()
        self.status_var.set(f"接收目录已更新：{target}")


    # ---------- 原生菜单栏 ----------
    def _refresh_task_actions(self):
        task, _ = self._selected_task()
        state = None
        if task and task["direction"] == "send":
            state = "等待确认" if task.get("request_state") == "等待确认" else task.get("status")
        actions = {
            "传输中": ("暂停", self._op_pause_resume),
            "已暂停": ("继续", self._op_pause_resume),
            "暂停": ("继续", self._op_pause_resume),
            "失败": ("重试", self._op_retry),
            "等待确认": ("撤销申请", self._op_revoke),
            "等待审批": ("撤销申请", self._op_revoke),
        }
        label, callback = actions.get(state, ("任务操作", None))
        self.task_action.configure(text=label, command=callback)
        self._set_btn_enabled(self.task_action, callback is not None)
        self._set_btn_enabled(self.task_cancel, state in {
            "待发送", "等待接收", "排队", "传输中", STATUS_PAUSED, STATUS_RECONNECT})

    def _refresh_peers_now(self):
        if getattr(self, "_peer_refresh", None):
            return
        before = {peer["id"] for peer in self.discovery.snapshot_groups()
                  if not peer["id"].startswith("manual:")}
        generation = self.discovery.broadcast_generation
        self._peer_refresh = (before, generation, time.monotonic() + 9.5)
        self.discovery.refresh_now()
        self.member_summary.configure(text="正在刷新同事…")
        self.root.after(250, self._finish_peer_refresh)

    def _finish_peer_refresh(self):
        if not self._peer_refresh:
            return
        before, generation, deadline = self._peer_refresh
        if time.monotonic() < deadline:
            self.root.after(250, self._finish_peer_refresh)
            return
        self._peer_refresh = None
        current = {peer["id"] for peer in self.discovery.snapshot_groups()
                   if not peer["id"].startswith("manual:")}
        error = self.discovery.listen_error or self.discovery.broadcast_error
        if error or self.discovery.broadcast_generation == generation:
            self.status_var.set(f"刷新失败 · {error or '发现广播未完成'}")
        elif current - before:
            self.status_var.set(f"刷新完成 · 新增 {len(current - before)} 台设备")
        else:
            self.status_var.set("刷新完成 · 未发现新设备")
        self._refresh_msg_list()

    def _set_policy(self, mode: str):
        if mode not in POLICY_MODES:
            return
        self.cfg["receive_mode"] = mode
        save_config(self.cfg)
        self.discovery.update_policy(mode)
        if hasattr(self, "policy_var"):
            self.policy_var.set(mode)
        self._refresh_quota_info()
        self._refresh_profile_summary()
        self.status_var.set(f"接收策略：{POLICY_LABELS[mode]}")

    @staticmethod
    def _apply_auto_start(enabled):
        if IS_MAC:
            import mac_platform
            mac_platform.set_login_item(enabled)
            return
        if not IS_WINDOWS or not getattr(sys, "frozen", False):
            return
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Run",
                                0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                command = subprocess.list2cmdline([sys.executable, "--autostart"])
                winreg.SetValueEx(key, "XiaoJiong.LANDrop", 0, winreg.REG_SZ, command)
            else:
                try:
                    winreg.DeleteValue(key, "XiaoJiong.LANDrop")
                except FileNotFoundError:
                    pass

    def _sync_auto_start(self):
        try:
            self._apply_auto_start(self.cfg.get("auto_start", True))
        except OSError as error:
            self.status_var.set(f"无法更新登录自动启动：{error}")

    def _set_auto_start(self, enabled):
        previous = self.cfg.get("auto_start", True)
        try:
            self._apply_auto_start(enabled)
            if not save_config(dict(self.cfg, auto_start=enabled)):
                self._apply_auto_start(previous)
                raise OSError("配置保存失败")
        except OSError as error:
            self.auto_start_switch.set_state(previous)
            self.status_var.set(f"自动启动未更改：{error}")
            return
        self.cfg["auto_start"] = enabled
        self.status_var.set("登录自动启动已开启" if enabled else "登录自动启动已关闭")

    def _set_tray_on_close(self):
        self.cfg["tray_on_close"] = self.tray_close_var.get()
        save_config(self.cfg)

    def _show_help(self):
        text = (
            "传输：添加文件并选择设备。用顶部下拉查看进度、接收申请、历史或设备详情。\n"
            "消息：点击设备打开私聊。群发和建群通过成员选择器完成。\n"
            "设置：调整接收权限、存储、外观和通知。"
        )
        messagebox.showinfo(f"使用说明 · {APP_NAME}", text)

    def _check_update(self):
        messagebox.showinfo(f"检查更新 · {APP_NAME}",
                            f"当前版本 {APP_VERSION}。\n"
                            "更新服务未配置：本工具为局域网单机版，不提供联网更新通道，"
                            "无法在此判断是否为最新版本。")

    def _show_diagnostics(self):
        text = (
            f"软件：{APP_NAME} {APP_VERSION}\n"
            f"设备 ID：{self.cfg['device_id']}\n"
            f"本机 IP：{get_default_ip()}\n"
            f"HTTP 端口：{self.http_port}\n"
            f"发现端口：{DISCOVERY_PORT}\n"
            f"接收目录：{self.cfg['share_dir']}"
        )
        messagebox.showinfo(f"诊断信息 · {APP_NAME}", text)

    def _center_over_parent(self, win, parent=None):
        """V4.6.8：弹窗相对父窗口居中，避免默认落在屏幕左上角。"""
        parent = parent or self.root
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        gw, gh = win.winfo_width(), win.winfo_height()
        if gw > 1 and gh > 1:
            w, h = gw, gh
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        x = px + (pw - w) // 2
        y = py + (ph - h) // 2
        sw, sh = win.winfo_screenwidth(), win.winfo_screenheight()
        x = max(0, min(x, sw - w))
        y = max(0, min(y, sh - h))
        win.geometry(f"+{x}+{y}")
        # 二次校正：消除系统标题栏/边框造成的偏移，使内容区精确居中
        try:
            win.update_idletasks()
            dx, dy = x - win.winfo_rootx(), y - win.winfo_rooty()
            if dx or dy:
                win.geometry(f"+{x + dx}+{y + dy}")
        except tk.TclError:
            pass

    def _show_about(self):
        win = tk.Toplevel(self.root)
        win.title(f"关于 {APP_NAME}")
        win.resizable(False, False)
        win.configure(bg=CARD)
        win.transient(self.root)
        body = tk.Frame(win, bg=CARD)
        body.pack(fill="both", expand=True, padx=24, pady=20)
        # 图标位：与主图标同一数据源（app_icon.png 高清主图），三节点方案 C
        logo = tk.Canvas(body, width=52, height=52, bg=CARD, highlightthickness=0)
        logo.pack(anchor="center")
        logo_photo = app_icon_photo(48)
        if logo_photo is not None:
            self._about_logo_img = logo_photo
            logo.create_image(26, 26, image=logo_photo)
        else:
            logo.create_polygon([16, 14, 36, 14, 26, 38], outline=PRIMARY,
                                width=2, fill="")
            for cx, cy in ((16, 14), (36, 14), (26, 38)):
                logo.create_oval(cx - 4, cy - 4, cx + 4, cy + 4,
                                 fill=PRIMARY, outline=PRIMARY)
        tk.Label(body, text=APP_NAME, bg=CARD, fg=TEXT,
                 font=(UI_FONT, 14, "bold")).pack(pady=(12, 2))
        tk.Label(body, text=f"版本 {APP_VERSION}", bg=CARD, fg=MUTED,
                 font=(UI_FONT, 10)).pack()
        tk.Label(body, text="局域网直连文件传输 · 数据不出局域网", bg=CARD, fg=MUTED,
                 font=(UI_FONT, 9)).pack(pady=(8, 2))
        tk.Label(body, text=COPYRIGHT, bg=CARD, fg=MUTED,
                 font=(UI_FONT, 8)).pack(pady=(6, 0))
        # 更新日志入口（V4.6.7）
        btn_row = tk.Frame(body, bg=CARD)
        btn_row.pack(pady=(14, 0))
        if flat_widgets is not None:
            flat_widgets.FlatButton(btn_row, text="更新日志", kind="secondary",
                                    height=34, width=120,
                                    command=lambda: self._show_changelog(win)).pack()
        else:
            tk.Button(btn_row, text="更新日志", height=1, width=12,
                      command=lambda: self._show_changelog(win)).pack()
        win.bind("<Escape>", lambda _e: win.destroy())
        self._center_over_parent(win)
        win.grab_set()

    def _show_changelog(self, parent=None):
        """更新日志窗口（V4.6.7）：按版本倒序展示 CHANGELOG，可滚动、可复制。"""
        win = tk.Toplevel(self.root)
        win.title(f"更新日志 · {APP_NAME}")
        win.configure(bg=CARD)
        win.transient(parent or self.root)
        win.geometry("620x560")
        win.minsize(480, 360)
        body = tk.Frame(win, bg=CARD)
        body.pack(fill="both", expand=True, padx=20, pady=(16, 12))
        tk.Label(body, text="更新日志", bg=CARD, fg=TEXT,
                 font=(UI_FONT, 14, "bold"), anchor="w").pack(fill="x")
        tk.Label(body, text=f"当前版本 {APP_VERSION} · 从 V1.0 到现在的全部迭代",
                 bg=CARD, fg=MUTED, font=(UI_FONT, 9), anchor="w").pack(fill="x", pady=(2, 10))
        # 文本区
        frame = tk.Frame(body, bg=BORDER, highlightthickness=1,
                         highlightbackground=BORDER, highlightcolor=BORDER)
        frame.pack(fill="both", expand=True)
        sb = tk.Scrollbar(frame, orient="vertical", width=10)
        txt = tk.Text(frame, wrap="word", bg=CARD, fg=TEXT, relief="flat",
                      borderwidth=0, highlightthickness=0, padx=14, pady=12,
                      font=(UI_FONT, 10), yscrollcommand=sb.set, cursor="arrow")
        sb.config(command=txt.yview)
        sb.pack(side="right", fill="y")
        txt.pack(side="left", fill="both", expand=True)
        # V4.6.10（项 7）：版本号粗体标题 + 当前版本徽标 + 日期独立行 +
        # 条目悬挂缩进自动换行 + 版本间留白分隔，长文不再挤成一团。
        txt.tag_configure("date", font=(UI_FONT, 9), foreground=MUTED,
                          lmargin1=2, spacing3=6)
        txt.tag_configure("item", font=(UI_FONT, 10), foreground=TEXT,
                          lmargin1=16, lmargin2=30, spacing1=3, spacing3=3)
        txt.tag_configure("bullet", font=(UI_FONT, 10), foreground=PRIMARY)
        txt.tag_configure("badge", font=(UI_FONT, 8, "bold"), foreground="white",
                          background=PRIMARY)
        txt.tag_configure("sep", foreground=BORDER, spacing1=10, spacing3=2)
        for idx, (ver, date, items) in enumerate(CHANGELOG):
            first = idx == 0
            txt.tag_configure(f"ver{idx}", font=(UI_FONT, 13, "bold"),
                              foreground=PRIMARY, spacing1=(0 if first else 4), spacing3=2)
            txt.insert("end", ver, f"ver{idx}")
            if first:
                txt.insert("end", "  当前版本  ", "badge")
            txt.insert("end", "\n")
            txt.insert("end", f"{date}\n", "date")
            for line in items:
                txt.insert("end", "• ", "bullet")
                txt.insert("end", f"{line}\n", "item")
            if idx != len(CHANGELOG) - 1:
                txt.insert("end", "─" * 46 + "\n", "sep")
        txt.configure(state="disabled")
        # 底部关闭
        bottom = tk.Frame(body, bg=CARD)
        bottom.pack(fill="x", pady=(10, 0))
        if flat_widgets is not None:
            flat_widgets.FlatButton(bottom, text="关闭", kind="secondary",
                                    height=34, width=100,
                                    command=win.destroy).pack(side="right")
        else:
            tk.Button(bottom, text="关闭", command=win.destroy).pack(side="right")
        win.bind("<Escape>", lambda _e: win.destroy())
        txt.focus_set()
        self._center_over_parent(win, parent)
        win.grab_set()

    # ---------- 托盘 ----------
    def _load_tray_images(self):
        self._tray_images = {}
        for k in ("app_icon", "tray_ask", "tray_transfer", "tray_unread"):
            try:
                self._tray_images[k] = PILImage.open(resource_path(k + ".png"))
            except Exception:
                self._tray_images[k] = None

    def _active_task_count(self) -> int:
        running = {"传输中", "等待中", "排队中", "已申请", "待确认", "暂停中"}
        return sum(1 for t in self.tasks.all_tasks() if t.get("status") in running)

    def _refresh_tray(self):
        """托盘状态优先级：接收限制 > 传输中 > 未读 > 默认；其余状态写进提示文字。"""
        if not getattr(self, "tray_icon", None):
            return
        mode = self.cfg.get("receive_mode", POLICY_OPEN)
        key = "app_icon"
        parts = []
        if mode == POLICY_ASK:
            key, label = "tray_ask", "询问接收"
            parts.append(label)
        active = self._active_task_count()
        if active:
            if key == "app_icon":
                key = "tray_transfer"
            parts.append(f"{active} 项传输中")
        unread = self.messages.unread_total()
        if unread > 0:
            if key == "app_icon":
                key = "tray_unread"
            parts.append(f"{unread} 条未读")
        img = self._tray_images.get(key) or self._tray_images.get("app_icon")
        try:
            if img:
                self.tray_icon.icon = img
            self.tray_icon.title = f"{APP_NAME} {APP_VERSION} · {('，'.join(parts)) or '后台运行'}"
        except Exception:
            pass

    def _setup_tray(self):
        if not pystray or not PILImage:
            return
        self._load_tray_images()
        image = self._tray_images.get("app_icon")
        if not image:
            return

        def on_show():
            self.root.after(0, self._show_window)

        def on_policy(mode):
            def _do(icon, item):
                self.root.after(0, lambda: self._set_policy(mode))
            return _do

        def on_settings():
            self.root.after(0, lambda: (self._show_window(), self.show_page("settings")))

        def on_mute(icon, item):
            self.root.after(0, lambda: self._menu_toggle("message_mute"))

        policy_items = [
            pystray.MenuItem(POLICY_LABELS[m], on_policy(m),
                             checked=lambda i, m=m:
                             self.cfg.get("receive_mode") == m)
            for m in POLICY_MODES
        ]
        menu = pystray.Menu(
            pystray.MenuItem("显示主界面", on_show, default=True),
            pystray.MenuItem("接收策略", pystray.Menu(*policy_items)),
            pystray.MenuItem("累计容量 / 设置", on_settings),
            pystray.MenuItem("消息免打扰", on_mute,
                              checked=lambda i: self.cfg.get("message_mute", False)),
            pystray.MenuItem("退出程序", lambda: self.root.after(0, self._quit_app)),
        )
        self.tray_icon = pystray.Icon(APP_NAME, image, f"{APP_NAME} {APP_VERSION}", menu)
        if IS_MAC:
            self.tray_icon.run_detached(setup=lambda icon: self.root.after_idle(lambda: setattr(icon, "visible", True)))
        else:
            threading.Thread(target=self.tray_icon.run, daemon=True).start()
        self.root.after(500, self._refresh_tray)

    def _hide_to_tray(self):
        self.root.withdraw()
        self.status_var.set("已在后台运行，可从菜单栏恢复" if IS_MAC else "已在后台运行，双击托盘图标可恢复")
        if self.tray_icon:
            try:
                self.tray_icon.notify("已最小化到后台，将继续接收文件", APP_NAME)
            except Exception:
                pass

    def _show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def _on_close(self):
        if self.cfg.get("tray_on_close", True) and (IS_MAC or self.tray_icon):
            self._hide_to_tray()
        else:
            self._quit_app()

    def _quit_app(self):
        active = self._active_task_count()
        if active and not messagebox.askyesno(
                APP_NAME,
                f"当前有 {active} 项活动任务，确定退出吗？未完成的传输将中断。"):
            return
        self._save_window_geom()
        try:
            if self.tray_icon:
                self.tray_icon.stop()
            self.discovery.stop()
            if not self.discovery.join(3.0):
                _trace("quit: discovery threads still alive after 3s")
            if self.http_server:
                self.http_server.shutdown()
                self.http_server.server_close()
        except Exception as error:
            log_crash("quit", error, "_quit_app")
        self.root.destroy()


# ----------------------------- 资源路径 / 单实例 -----------------------------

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


def app_icon_photo(size: int):
    """V4.6.10（项 3/5）：单一数据源 app_icon.render(size) 程序化矢量渲染，
    任意尺寸 4× 超采样，16px 仍清晰；不再由 512 母版缩放导致小尺寸发糊。
    PhotoImage 按 Tk 实例新建并由调用方持有引用。"""
    if PILImage is None or app_icon is None:
        return None
    try:
        from PIL import ImageTk
        return ImageTk.PhotoImage(app_icon.render(size))
    except Exception:
        return None


def _set_aumid() -> None:
    """创建窗口前设置稳定、跨版本一致的 AppUserModelID（规范第 15 节）。"""
    if sys.platform == "win32" and single_instance is not None:
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                single_instance.AUMID)
        except Exception:
            pass


def _startup_blocked(message: str):
    root = tk.Tk()
    root.withdraw()
    try:
        messagebox.showwarning("暂时无法启动", message, parent=root)
    finally:
        root.destroy()


def migrate_legacy_if_needed(legacy_dirs):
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
            root = tk.Tk()
            root.withdraw()
            try:
                chosen = filedialog.askdirectory(parent=root, title="选择要保留的旧版数据目录")
                if not chosen:
                    raise ValueError("已取消数据迁移")
                source = Path(chosen)
                if not user_data.has_data(source):
                    raise ValueError("所选目录没有旧版数据")
            finally:
                root.destroy()
    if source is not None:
        count = user_data.import_legacy(source, destination)
        _trace(f"legacy migration copied {count} files")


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
    try:
        with socket.create_connection(("127.0.0.1", _IPC_PORT), timeout=1.5) as sock:
            sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        return True
    except Exception:
        return False


def _start_ipc_server(app):
    def serve():
        try:
            srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            srv.bind(("127.0.0.1", _IPC_PORT))
            srv.listen(4)
            srv.settimeout(1.0)
        except Exception:
            return
        while True:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except Exception:
                break
            try:
                conn.settimeout(1.5)
                data = b""
                while b"\n" not in data:
                    chunk = conn.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                msg = json.loads(data.decode("utf-8", "ignore").strip() or "{}")
                if msg.get("cmd") == "open":
                    conv = msg.get("conv")
                    app.root.after(0, lambda c=conv: app.open_conversation_external(c))
                else:
                    app.root.after(0, app._show_window)
            except Exception:
                pass
            finally:
                try:
                    conn.close()
                except Exception:
                    pass
    threading.Thread(target=serve, daemon=True).start()


def _start_notify_bridge(root, app):
    if system_notify is None:
        return
    try:
        system_notify.set_activation_handler(
            lambda conv: root.after(0, lambda: app.open_conversation_external(conv)))
        system_notify.set_main_dispatch(lambda fn: root.after(0, fn))
    except Exception:
        pass
    app._pump_notify()


def main():
    import traceback
    user_data.data_dir().mkdir(mode=0o700, parents=True, exist_ok=True)
    network_tools.init_log(user_data.data_dir())
    _write_install_manifest()
    install_exception_hooks()
    _trace("main enter")
    launch_conv = _parse_launch_conv()
    try:
        enable_dpi_awareness()
        _set_aumid()
        _trace("dpi/aumid done")

        # 无单实例模块兜底：直接进入主界面
        if single_instance is None:
            root = Root()
            install_exception_hooks(root)
            App(root)
            root.mainloop()
            return

        if IS_MAC:
            import mac_platform as instances
        else:
            instances = single_instance
        old = instances.find_old_instances()
        legacy_dirs = [Path(proc.exe_path).parent for proc in old if getattr(proc, "exe_path", None)]
        _trace(f"find_old_instances count={len(old)}")
        if IS_MAC:
            legacy_dirs.append(Path.home() / "AppData" / "Local" / "XiaoJiong" / "LANDrop")
        if old:
            # V4.6.8（G 项）：检测到旧版直接强制退出，零弹窗。
            # 白名单核验由 find_old_instances 完成（产品名新旧兼容 + 版本号 + 创建时间复核）。
            versions = "、".join(sorted({proc.version for proc in old}))
            _trace(f"force-closing {len(old)} old instances: {versions}")
            instances.close_old_instances(old)
            # 强杀为异步终止，轮询等待旧进程真正退出（验收：3 秒内消失），
            # 避免立即复核误判「残留」而自行退出。
            deadline = time.monotonic() + 3
            remaining = instances.find_old_instances()
            while remaining and time.monotonic() < deadline:
                time.sleep(0.15)
                remaining = instances.find_old_instances()
            if remaining:
                versions = "、".join(sorted({proc.version for proc in remaining}))
                _trace(f"old instances still alive: {versions}")
                _startup_blocked(f"仍有旧版在运行（{versions}）。请使用与旧版相同的权限启动新版。")
                return

        handle = instances.acquire_mutex()
        if old and handle is None:
            deadline = time.monotonic() + 1
            while handle is None and time.monotonic() < deadline:
                time.sleep(0.1)
                handle = instances.acquire_mutex()
        _trace(f"acquire_mutex handle={'yes' if handle else 'none'}")
        if handle is None:
            # V4.6.11（项 1）：二次启动（含 jdrop:// 通知点击）经 IPC 转发给已运行实例。
            _ipc_send({"cmd": "open", "conv": launch_conv} if launch_conv
                      else {"cmd": "front"})
            if not instances.wake_running_instance():
                _startup_blocked("运行中的传输助手无法核验，或未释放程序锁。")
            return

        try:
            migrate_legacy_if_needed(legacy_dirs)
        except (OSError, ValueError) as error:
            instances.release_mutex(handle)
            _startup_blocked(f"无法迁移旧数据：{error}")
            return
        _trace("creating Root")
        root = Root()
        install_exception_hooks(root)
        _trace("Root created, building App")
        try:
            app = App(root)
            _start_notify_bridge(root, app)
            _start_ipc_server(app)
            if launch_conv:
                root.after(400, lambda: app.open_conversation_external(launch_conv))
            _trace("App built, enter mainloop")
            root.mainloop()
        finally:
            instances.release_mutex(handle)
    except SystemExit:
        raise
    except Exception:
        _trace("FATAL: " + traceback.format_exc())
        raise


if __name__ == "__main__":
    main()
