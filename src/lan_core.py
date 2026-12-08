# -*- coding: utf-8 -*-
"""
JDrop · 局域网传输助手 LAN Core V4.8.3
- 三栏工作台 / 传输中心 / 接收中心 / 消息中心 / 成员设备 / 历史记录 / 设置
- 2 MiB 分块流式传输（发送端 http.client 手动分块，禁止整文件入内存）
- 三态接收：开放 / 询问 / 有条件（当日累计容量 + 在途预留，原子检查）
- 单次授权绑定设备+任务+清单摘要+容量+有效期，防重放；DPAPI 用户级密钥 + TOFU 指纹连续性（无 PKI / 非对称认证）
- 零人工信任：无配对码 / 好友申请 / 信任门槛；消息与申请不受接收策略阻断
依赖：仅标准库（V4.8.0 起 UI 层与后端彻底分离，本模块不含任何 GUI 依赖）。
版本：V4.7.2  署名：小囧同学
"""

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
sys.path.insert(0, str(Path(__file__).parent))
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

# ----------------------------- 常量与主题 Token -----------------------------

DISCOVERY_PORT = 39876
HTTP_BASE_PORT = 8765
HEARTBEAT_INTERVAL = 2.0
PEER_TIMEOUT = 10.0
BROADCAST_ADDR = "255.255.255.255"
APP_SHORT = "JDrop"
APP_NAME = "JDrop"
APP_SUBTITLE = "局域网传输助手"
APP_FULL_NAME = "JDrop · 局域网传输助手"
APP_VERSION = "V4.13.2"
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

# ----------------------------- 更新日志（关于页展示） -----------------------------
# 按版本倒序；每项 (版本, 日期, [条目...])。内容为本产品真实开发历程摘要。
CHANGELOG: list = [
    ("V4.13.2", "2026-12-08", [
        "【P0】有条件接收模式不再“传完才拦”：新增 /api/upload/preflight 准入预检——发送端先用元数据（任务/设备/文件名/大小/摘要）换取接收端决定（接收 / 需申请 / 拒绝）与实际磁盘余量，通过后才发送文件体。此前超过当日阈值的文件会先被完整推送一遍、被丢弃、等用户点“允许”后再从 0 重传一遍，一个大文件耗时为正常值的两倍。旧接收端无此接口时自动退化为原流程，协议向后兼容。",
        "【P0】修复并发接收误报“磁盘空间不足”：磁盘预检把同一批在途数据扣了两次（.part 已占字节 + 配额预留的完整声明大小），并发两个大文件时第二个必被拒。现只按在途预留扣减，.part 实际占用仅在预留缺失时兜底。",
        "【P1】暂停不再被 120 秒读超时踢断：新增 /api/pause 暂停声明，接收端在读取循环超时后查询暂停登记表并续期，长暂停（最长 30 分钟）恢复后仍是原连接续传，不再出现“等待重连”闪烁与一次多余的握手。",
        "【P1】断点续传改按内容寻址：未完成临时文件以 (SHA256 前缀, 大小) 命名（.jdrop-<hash16>-<size>.part），换任务、换会话、把同一个文件重新拖进来都能续上，不再因 task_id 不同从 0 重传；旧命名自动迁移，手机端（无预置摘要）仍用原命名。",
        "【P1】清理桌面端孤儿临时文件：启动时与每小时扫描接收目录，删除超过 7 天且无在途任务的 .jdrop-* / .<id>.part(.meta)，此前中断后的残留会永久占盘且用户在资源管理器里看得见却不敢删。",
        "【P1】接收端哈希队列上限由 256 块改为 8 块（256×4MiB=1GiB → 32MiB），消除慢盘+高速网络组合下的内存暴涨，与“接收端内存增量约 4MB”的对外承诺对齐。",
        "【P1】发送进度不再每 1 秒把整个任务表深拷贝+缩进序列化+fsync 到磁盘（原先同步执行在发送线程内，位于 conn.send 循环中间，任务越多卡顿越明显）；进度只记内存，状态变化才落盘，续传偏移以接收端 .part 为准。设备/任务 JSON 改为紧凑分隔符，体积与写入时间同步下降。",
        "【性能】监听套接字在 listen() 之前设置接收缓冲（此前在 accept 之后设置，窗口缩放在 SYN 阶段已协商完毕，对大带宽时延积链路基本无效）。",
        "【性能】网页分享与手机端文件下载推流改造：POSIX 上走 sendfile(2) 零拷贝，其余平台分块由 1MiB 提到 4MiB（syscall 少四分之三），出错自动回退。",
        "【安装包】默认安装目录不再硬编码 E:\\JDropanzhuang：改为 {autopf}\\JDrop，E 盘存在且为固定磁盘时才作为推荐路径；卸载时清理开机自启（HKCU Run 与 macOS LaunchAgent），不再残留指向已删除程序的启动项；打包关闭 UPX 压缩，降低杀软误报与冷启动耗时。",
    ]),
    ("V4.13.1", "2026-12-08", [
        "紧急修复 macOS \已损坏/危害安全\无法打开：V4.12–4.13 的 Mach-O 瘦身改写了 PySide6/shiboken 二进制字节，破坏其自带代码签名，macOS Gatekeeper 判定损坏且无法放行。现停止对二进制做任何改写（保留原始 universal2），签名完好即可正常打开；体积仍靠依赖闭包+模块剔除从 134MB 降到约 58MB。首次打开请在系统设置→隐私与安全性→\仍要打开\放行（未签名应用的正常流程）。",
    ]),
    ("V4.13.0", "2026-12-08", [
        "紧急修复 macOS 无法启动：V4.12 体积裁剪误删了 QtGui 依赖的 QtDBus 框架，导致平台插件加载失败打不开。改为按 Mach-O 依赖闭包自动计算需保留的框架（从 QtCore/QtGui/QtWidgets/QtSvg + 插件出发，沿引用补齐 QtDBus 等隐式依赖），既修好启动又继续剔除真正无用的 QtQuick/QtQml/QtOpenGL 等，包体仍约 42MB。",
        "修复个人中心设置头像后首页仍不同步：改为点击头像即刻持久化并广播、立即重绘首页身份条本人头像，不再依赖单独点击“保存资料”。",
    ]),
    ("V4.12.0", "2026-12-08", [
        "修复个人中心改头像后首页不同步：保存资料后立即重绘首页身份条的本人头像。",
        "自 V4.12 起不再提供 macOS Intel(x86_64) 版本，仅分发 Apple Silicon(arm64)；更新检测按架构严格匹配，Intel Mac 检查更新时明确提示不再支持，不再误下 arm64 包。",
        "macOS 体积深度压缩：把 universal2 二进制（Qt/shiboken/pillow 的 .so/.dylib）用纯 Python 解析 Mach-O fat 头瘦身为仅 arm64 切片，并提高 zip 压缩级别，包体显著减小。",
    ]),
    ("V4.11.1", "2026-12-08", [
        "自动更新修复（Windows）：正式版只分发 Setup.exe（不含便携 JDrop.exe），旧更新器却仍按 JDrop.exe 下载导致“未提供资产”失败；现按平台从 Release 真实资产名匹配，Windows 下载并静默运行 Setup.exe 完成覆盖升级（安装器自动结束旧进程并重启新版）。",
        "自动更新修复（macOS）：资产名不再用 tag 拼接（v4.11 与实际 V4.11.1.0 不一致导致检测失败），改为按 CPU 架构匹配 arm64/x86_64 的 macOS zip。",
        "新增“开机自动启动”设置项（外观与常驻页），默认开启；Windows 写 HKCU Run、macOS 写用户级 LaunchAgent，启动时按配置幂等同步；勾选 --autostart 启动时最小化到托盘。",
    ]),
    ("V4.11.0", "2026-12-07", [
        "下拉框蓝色▼压字彻底修复（正式版）：定位真根因——Windows 原生 QComboBox 箭头(SC_ComboBoxArrow)与样式箭头叠加成双箭头，短文本也存在，历版调 padding/溢出均无效。改为全取自绘 Combo 控件（自画圆角边框+文字省略+单个矢量 chevron，不再触发原生箭头），地址/主题/方向等所有下拉统一换用；地址下拉收起态只显示纯 IP，完整“IP 网卡名”交给下拉列表与悬停提示。",
        "下拉框越界修复：扫码地址卡片固定宽 238、内宽仅 206，原下拉最小宽 230 撑破卡片右边界；改为不超过内宽并由布局拉伸填满。",
        "手机网页设备区重做：卡片式条目 + 在线/历史分区标题条（数量徽标 + 折叠箭头）+ 合并单一空态占位 + 历史为空时隐藏多余标题，层级清晰。",
        "删除旧 PIL 头像牛/羊/鹰/鲨鱼（无官方资产的旧绘制形象），仅保留 20 款官方新设计；历史选择平滑映射：牛→熊猫、羊→考拉、鹰→猫头鹰、鲨鱼→企鹅。",
        "macOS 与 Windows 全量一致：共用同一 Qt 源码与自绘控件，覆盖安装自动替换旧 .app 并进入“应用程序”，打包深度瘦身排除死代码。",
        "验证：真实 EXE --selftest-ui 客观确认地址下拉单箭头无蓝▼、卡片内不越界、手机设备区单一空态；回归/路由/安全/端到端/UI 冒烟全绿。",
    ]),
    ("V4.10.2", "2026-12-04", [
        "下拉框文字被蓝色箭头遮挡——彻底修复。根因：v4.10.1 的 padding-right(10px) 小于下拉区宽度(30px)，箭头区向左多占约 20px 压在文字上。现 padding-right(38px) 大于下拉区(32px) 并留 6px 间隙。用 Qt 自身 subControlRect 几何校验：主题/方向/地址三个下拉文字区右边界与箭头左边界均有约 39px 间隙，任何长度文字都不压线。",
        "双平台发布（Windows 安装版 + macOS 双架构）。",
    ]),
    ("V4.10.1", "2026-12-04", [
        "修复下拉框文字被箭头/分隔线遮挡（V4.10.0 未彻底解决）：改用 QComboBox 标准 subcontrol-origin: padding，Qt 才会从文字矩形真正扣除下拉宽度，长文本亦不压线。",
        "端口占用一键修复真正生效：修复诊断 NameError（缺 import os）；当端口被其它残留 JDrop 进程占用时自动结束该残留进程并立即重绑监听，无需手动重启；第三方占用则如实提示不擅自结束。",
        "双平台发布（Windows 安装版 + macOS 双架构）。",
    ]),
    ("V4.10.0", "2026-12-04", [
        "正式版：修复下拉框文字被右侧分隔线/箭头遮挡的 bug（全局 QComboBox 样式重做右侧留白与分隔线位置，长文本亦不压线）。",
        "正式版：修复同网段自动互信误把回环地址（127.0.0.1）当作局域网对端的隐患——回环/链路本地/组播地址不再自动互信，手动确认安全不变量保持。",
        "传输稳定性与速度：4MiB 分块、下载推流 1MB、双向 4MiB 套接字缓冲 + TCP_NODELAY、接收元数据 2s 节流与后台哈希校验，长传与多目标更稳更快。",
        "手机网页设备页优化：展开/收起改为精致的分区标题条（含箭头与数量徽标），在线/历史分组逻辑与空态提示重做。",
        "局域网设备默认互信：同一子网内的 JDrop 电脑自动加入可信接收目标，无需手动授权确认；保留接收策略与撤销入口。",
        "macOS 版优化：覆盖安装自动替换旧 .app 并自动进入「应用程序」目录、启动即用新版；深度瘦身移除未用 Qt 模块/翻译/旧代码，包体显著减小。",
        "全局 UI 自检精修：下拉、单选/复选、卡片、按钮状态与间距统一复核，深色/浅色一致性提升。",
    ]),
    ("V4.10.2-beta3", "2026-12-03", [
        "记录页筛选修复：筛选下拉与日期框随消息页签正常显示、点击生效；下拉控件主题化重做（圆角/边框/箭头随明暗主题）。",
        "消息右键菜单增强：新增删除本条、批量删除（多选）、全部清除，保留复制；危险操作二次确认。",
        "设备页滚动逻辑修复：局域网电脑列表不再自带内层滚动条，与整页滚动合并为单层，消除双滚动条嵌套。",
        "手机网页设备 UI 重做：卡片式条目（红绿灯状态点、名称、平台、IP、操作按钮直出），与整体设计统一。",
        "设备页按钮布局优化：刷新与恢复显示不再挤在一起，统一卡片底部操作条样式。",
        "传输稳定性提速：TCP_NODELAY、发送缓冲加大、分块 4MB、进度合并上报，局域网吞吐与长传稳定性提升。",
        "更新体验升级：安装/更新自动结束旧版全部进程并直接启动新版；数据库、配置、快捷方式全面替代旧版本。",
        "发布形态调整：GitHub 仅分发安装版与 macOS 版（含启动器），不再提供便携直跑形态。",
    ]),
    ("V4.10.2-beta2", "2026-12-03", [
        "记录页顶栏布局修复：搜索框与筛选控件不再互相挤压截断。",
        "设备页局域网设备行重修：头像圆形裁切不再溢出堆叠，行高与信息布局规整。",
        "手机网页设备选中态修复：不再白底白字；在线/离线改为红绿灯圆点标识。",
        "设置页头像预览修复：右侧大预览不再被裁切残缺。",
        "设置-本机信息页 UI 升级：卡片式布局，与设备页本机卡片一致。",
        "消息记录方向识别强化：收到/发出改为彩色徽标（不再仅靠小箭头区分）。",
        "在线/离线全面改为红绿灯圆点（绿=在线、红=离线），设备行与网页设备条目统一。",
    ]),
    ("V4.10.2-beta1", "2026-12-03", [
        "修复严重问题：官方新头像未随安装包分发——打包清单遗漏 avatars_v2 目录，运行时全部回退到内置绘制的旧版头像；现已打包并通过资源一致性校验。",
        "按 Beta 规范整顿：首页仅显示在线且可接收的设备；离线历史设备统一移入设备管理（不删除身份与历史记录）。",
        "设备卡片信息增强：显示对方 JDrop 版本、操作系统/设备类型、当前可达 IP 与在线状态；旧客户端缺失字段显示\"未知\"。",
        "设备管理增强：在线优先、历史离线默认折叠；提供搜索、查看详情、忘记设备、撤销网页授权入口。",
        "新增网络诊断：TCP/UDP/Web 端口绑定与占用进程（PID）检测、残留进程识别、防火墙规则诊断；诊断只读，修复需确认。",
        "本机信息卡片增强：头像、昵称、操作系统、版本、设备 ID、网卡与 IP、实际端口、发现/传输服务状态与复制入口（不含授权令牌）。",
        "消息记录重做：全局消息页改为紧凑记录查看器（头像/设备/方向/时间/内容/复制），支持设备、方向、日期、关键词筛选；单设备会话气泡宽度上限 70%。",
        "移动设备选择器等全局控件修复：白底白字、选中状态不明确等可见性问题；停用头像配色与背景色选择（保留历史配置，不影响已保存资料）。",
    ]),
    ("V4.9.9.1", "2026-12-03", [
        "内置头像全面替换为官方资产（PNG+SVG 双格式，24 个形象）：保留全部原有头像名称、ID 与用户选择记录；Windows/macOS 客户端 Qt 原生 QPixmap 加载（零 Pillow 运行时解码）；新增形象 外星人/机器人/彩蛋/猴子/猫头鹰，恢复 熊/老虎/狐狸/企鹅/小鸡/考拉/仓鼠。",
        "新增头像背景色 12 选 1（透明底官方头像下方垫色），选择随资料保存并广播给对方。",
        "修复设备页 P0 崩溃（setForeground 误传字符串）与更新日志网格参数错误；新增全页面 grab 实渲染冒烟 + EXE 冷启动页面截图校验拦截同类问题。",
        "品牌资产管线加固：官方 PNG/ICO 字节级直用（零变形），master.svg 设计母版入库，PyInstaller 目录式 datas 修复同目录覆盖 bug。",
        "修复消息库写盘失败丢脏标记（重启回退风险）；修复设备页忘记设备；离线手机不再混入首页。",
        "macOS 安装包瘦身至 134MB（Qt 未用模块裁剪）。",
    ]),
    ("V4.9.9", "2026-12-03", [
        "官方品牌资产全平台替换：以 SVG 母版为唯一设计源（蓝底 #2159D9 + 白色 J 与双向箭头，几何精确还原），自动生成 Windows ICO 全 10 档 / PySide6 全尺寸 PNG / Web PWA 192·512 / macOS ICNS 与菜单栏单色模板，附生成清单（SHA256）；品牌目录 resources/brand，禁止二次设计。",
        "设备页重设计：局域网电脑与手机网页设备分区展示，整页滚动；手机条目支持断开 / 忘记（删除历史）；离线设备不再混入首页发送目标（首页只列在线设备），历史统一在设备页管理。",
        "修复离线设备堆积：历史手机会话不再出现在首页和发送目标里；设备离线立即移出已选集合。",
        "更新日志重做：真实 Widget 卡片（时间线圆点 + 版本卡片 + 条目分类着色），替换富文本『蓝底复制文本』观感；主题切换保留滚动位置；新增『复制全部』。",
        "修复左下设置按钮无图标；设备页随主题刷新；刷新同时更新电脑与手机设备；页面整页滚动不再裁切。",
        "消息气泡修复与优化：署名行不再被裁切；撤回消息显示灰字提示并禁复制；内容签名不变时跳过重建（不打断阅读）；多行消息换行保留；缓存键含主题/颜色/字体（深色不再黑字）。",
        "消息库写盘失败保留脏标记重试（不再『看似已更新、重启回退』）。",
        "macOS：安装包大范围瘦身（Qt 未用模块 Quick/Qml/Pdf/Multimedia 等白名单裁剪 + 插件/翻译/Python 标准库最小集，预计体积约减 40%）；应用内更新按架构识别 macOS zip 资产并校验 SHA256，下载完成后访达定位、手动解压替换（独立版本并存，不覆盖 /Applications）。",
        "修复 Mac 更新识别：安装版判定支持 .app 包结构。",
        "双平台同版发布：Windows x64 + macOS（arm64/x86_64，macOS 14+）。",
    ]),
    ("V4.9.8", "2026-12-03", [
        "全新界面架构：左侧导航改为 传输 / 记录 / 设备；左下角头像入口移除、改为【设置】；设置中的局域网设备管理整体移植为独立【设备】页（发现/手动连接/隐藏恢复/手机接入，设备与网页设备数量一目了然）。",
        "首页顶部新增身份条：自己的头像、设备名、本机 IP 与设备 ID 一眼可见。",
        "全新应用图标与 Logo：「纸飞机 · 传输」主题（蓝渐变底 + 白色纸飞机 + 速度线），主色不变；新 icon 全尺寸同步到窗口/托盘/安装器。",
        "传输速度：keep-alive 真正生效（服务端不再对成功响应强制断开，多文件任务单连接连续发送）。",
        "传输稳定：接收端哈希线程停止契约重设计（哨兵丢失导致的假死 300 秒与线程泄漏修复）；瞬态重试成功后任务状态正确恢复「传输中」；接收配额结算改原子幂等。",
        "修复 4.9.7.1 启动崩溃（头像渲染函数误导入）并新增三层防复发：头像设备行进冒烟、--selftest-ui 冷启动自检、构建后 PE 版本 + 冷启动强制自检。",
        "修复检查更新 403：版本探测改走 Release 重定向页（不再消耗 GitHub API 配额，多设备共享 IP 也不会限流）；触发限流自动退避 10 分钟；提示文案区分「限流」与「失败」。",
        "撤回体验完善：确认操作移到后台线程（不再冻结窗口）；待确认卡片不限条数；撤回请求计入记录角标；已处理请求自动清理。",
        "消息气泡性能与行高修正：渲染文档按消息缓存、行宽随窗口缩放同步（缩放后不再截断/重叠）；方向与未读标记改字段判定。",
        "进入「已接收」页签即视为已读（角标清除）；「消息」页签不再显示历史总数误导为角标；发送成功后不再误弹清空确认；设备行随对端头像变化即时刷新；通知去重按来源区分（不再吞掉不同同事的通知）。",
        "严格一版一号：V4.9.7/4.9.7.1/4.9.7.2 独立 tag 独立资产，V4.9.8 延续该纪律。",
        "双平台同版发布：Windows x64 + macOS（arm64/x86_64，macOS 14+）。",
    ]),
    ("V4.9.7", "2026-12-03", [
        "传输速度大幅提升：同一任务多文件复用 keep-alive 连接（不再每文件重新握手），1.5GB 端到端实测 168.6→249.6 MB/s。",
        "传输稳定性双星：WiFi 抖动等瞬态网络错误自动重试（1/2/4 秒退避，显示「重连中」），失败文件以断点续传接续，不再一次断线就整文件报废；续传前缀哈希改后台计算（1GB 残留不再阻塞接收 5–15 秒）。",
        "消息页签升级为气泡式会话流：左右对齐气泡、长消息全文换行展示、右键复制、主题配色统一，切入即自动已读（角标同步清零，修复未读永久累积）。",
        "修复手机断点续传被下载票据打断：票据改 5 分钟窗口内可复用（Range 续传不再 403）；下载接口移除凭证 URL 回落；吊销设备即时拒绝票据。",
        "修复备注解析借用设备名函数导致的问题：空备注不再被写成「同事」、备注真正支持 200 字、按 emoji 感知簇截断，两端显示一致。",
        "手机下载完成后文件立即从列表消失（不再残留 24 小时）；已领文件重复下载不再取票成功后 404。",
        "修复删除对话弹窗时带走了消息已读逻辑；修复取消与允许回调竞态（终态闸门，取消后回调迟到不再照发）。",
        "修复取消/暂停中断发送时连接未关闭（不再积压半开 socket）；磁盘空间预扣补上配额在途预留（并发上传不再超卖）；配额结算改原子幂等（崩溃重启不重复计入当日累计）。",
        "设备过滤/直达按设备 ID 精确匹配：设备改名或重名不再串扰；历史记录无 id 时回退名称匹配。",
        "界面优化：设备列表同步显示对方头像（不再千篇一律电脑图标）；一键全选/取消全选在线设备；备注框仅在有待发文件时可用；清空待发清单二次确认；撤回文案明示「待对方确认」并给离线引导。",
        "提醒去重：同一来源 5 秒内只弹一次系统通知（进度洪泛不再连环打扰）。",
        "更新日志重设计：卡片式版本块 + 时间线圆点 + 条目按「修复/优化/新增」分类着色。",
        "手机网页：后台自动暂停轮询省电、回前台/网络恢复立即刷新、重连指数退避（4s→60s 封顶）、投递轮询加 24 小时上限。",
        "并发目标槽 2→4（多目标并行吞吐提升）。",
        "修复消息气泡文字颜色随主题脱节（浅色下署名几乎不可见、深色下气泡文字发黑）：颜色显式指定；文件撤回恢复完整闭环——接收方首页新增「允许撤回/拒绝」确认卡片（4.9.6 删除对话弹窗时把入口带走了，导致撤回永远无法完成）。",
        "双平台同版发布：Windows x64 + macOS（arm64/x86_64，macOS 14+）。",
    ]),
    ("V4.9.6", "2026-12-03", [
        "一切以传输为主：对话弹窗彻底移除，文字消息统一进入记录页「消息」页签；设备双击直达该设备的往来记录。",
        "文件可撤回：记录页「已发送」右键新增「撤回文件」，对方在线即可把已送达文件撤回（对方移入回收站）。",
        "文件可携带文字备注：发送前填写备注（最多 200 字），随传输头送达，双方记录页都会显示。",
        "传输速度优化：手机下载缓冲 64KB→1MB；进度事件按任务合流（小文件洪泛不再积压事件泵）；消息库改为脏标记合并落盘且不再持锁写盘；路由分发/巡检的磁盘与跨网关 I/O 移出全局锁（慢网关不再拖垮全部传输）。",
        "修复发送线程异常静默死亡（任务永久卡「传输中」）：任何未捕获异常现在都会落到失败终态并释放并发槽。",
        "修复「等待接收」阶段取消失灵：取消即时收口，不再空等 300 秒占用并发槽。",
        "修复进度写入与持久化并发竞态导致的任务状态丢失（重启后回退）。",
        "修复升级时旧实例被强杀：退出请求改走 IPC quit + 自定义退出消息，托盘模式不再吞掉退出请求。",
        "macOS：修复程序坞点击无法打开窗口（激活即恢复主窗口）；单实例锁改 fcntl/O_EXCL 真互斥（旧实现两个实例可同时运行）；应用内互斥锁移入用户数据目录。",
        "更新链路加固：更新包或本机版本资源不可读时拒绝应用（降级防护不再被绕过）；更新失败自动回拉旧版并隔离失败清单；健康检查失败先重试再回滚。",
        "安全加固：跨网关中继 sender_id 绑定校验、分块文件名与任务声明一致性校验、文件摘要缺失拒绝交付；恢复码按网关限速防穷举；nonce 重启后旧签名拒绝重放；手机下载改一次性票据（长期凭证不再进入 URL）；恢复凭证探测限流。",
        "手机端：断点续传恢复不再丢失目标路由（带目标的续传正确送达目标设备）；上传完成与分片写入互斥；init 未分片的僵尸上传定期清理。",
        "修复对话满 300 条后新消息不再自动滚动；修复并发同名接收时气泡互相串写状态与路径；修复目录传输中途新增文件时首页卡片标签不刷新。",
        "首页可见「局域网发现不可用」警告（UDP 39876 被占用时不再无提示）；修复发现限流清理策略可被伪造源 IP 击穿；修复磁盘空间检查不扣减在途临时文件。",
        "双平台同版发布：Windows x64 安装器 + macOS 原生 .app（Apple Silicon / Intel，macOS 14+）。",
    ]),
    ("V4.9.5", "2026-12-02", [
        "修复暂停中取消导致全局发送停摆：取消现在会唤醒暂停等待并释放并发槽；重试按钮真正重新发送（只重传未完成文件，不再把已送达文件重复发一遍）。",
        "修复网页→电脑传输成功 24 小时后被误判失败：路由巡检状态对齐，暂存与配额正常释放，成功结果不再被过期清理覆盖。",
        "接收失败/中断/校验失败不再显示「完成」；多文件接收进度不再串扰（每个文件独立气泡状态）。",
        "对话弹窗实时刷新恢复：新消息、文件进度、已读/送达回执、撤回即时上屏；对话窗给手机发文件/文字恢复可用。",
        "三态接收策略恢复设计语义：有条件模式未超限直接接收，超限才弹确认；审批通过后不再被配额二次拦截（手机上传死循环修复）。",
        "撤回修复：离线撤回的消息不再在对方上线后照常送达；群消息撤回逐成员同步；「已同步」计数反映真实结果。",
        "数据安全加固：台账/授权并发写入加锁防丢记录防损坏，损坏时自动从备份恢复；同名并发接收不再静默覆盖；配额预留崩溃泄漏启动自动对账；接收连接超时保护。",
        "跨网关安全加固：信任须双方确认、控制通道请求体上限、防重放原子校验、中继分块归属/边界/摘要校验、恢复码一次性原子兑换、取消与领取确认跨网关可靠同步。",
        "手机网页端：下载完整确认后才清理暂存（断线续传不再丢文件）、重启后可断点续传、孤儿临时文件自动清理、接入后桌面二维码立即刷新、失败任务轮询自动停止。",
        "应用内更新修复：跨盘覆盖更新（C: 下载 / E: 安装）恢复正常；全新安装版不再被误判为便携版；更新清单原子写入、缺校验信息拒绝应用；健康检查版本归一化、回滚结果如实报告；覆盖安装先请求旧版优雅退出。",
        "体验修复：记录页按钮点击热区对齐、等待审批任务不再隐身、首页传输卡片不再因刷新丢失点击、网页设备在线状态正确显示、防火墙修复结果逐条核验。",
        "仅发布 Windows x64 包；macOS 停留 V4.8.4。",
    ]),
    ("V4.9.4", "2026-12-02", [
        "对话里发出的传输现在全程可见：气泡显示 发送中(进度)/已暂停/已发送/发送失败(原因)/已取消/对方已拒绝/待领取，并显示 已读 / 已送达 回执；之前中文状态未被识别，气泡只显示大小、看不到任何结果。",
        "记录页不再漏记：每个文件传完即写入「已发送」台账，失败/取消/对方拒绝/目标离线也逐文件记录并带原因（含未轮到发送的文件）；之前只有整包全部成功才记一笔，失败批次在记录页完全看不到。",
        "局域网传输提速与稳定性：接收端元数据落盘由每 2MiB 一次改为 2 秒节流，发送端进度持久化 250ms 节流；TCP_NODELAY + 4MiB 收发缓冲；准备阶段已算过的摘要不再重算；文件夹与多文件摘要 4 线程并行。1.5GB 单文件端到端（含摘要）实测约 150–190 MB/s。",
        "UI 修复：正在传输行的进度条改到独立第三行并显示 百分比 · 速度 · 剩余时间，不再压在副标题文字上；对话文件气泡进度条独占一行；已发送记录的状态标签让到按钮左侧不再被遮挡。",
        "导航角标归位：未读接收记录 + 未读消息的红色角标改挂「记录」（之前挂在「传输」上，但传输页里找不到对应内容）；打开文件或对话后自动清零。",
        "网关信任请求不再反复打扰也不再「找不到」：每个网关只提醒一次，Toast 可点击直达，传输首页增加常驻卡片「信任 / 忽略」。",
        "仅发布 Windows x64 包；macOS 停留 V4.8.4。",
    ]),
    ("V4.9.3", "2026-12-02", [
        "对话中文件气泡点击逻辑重做：单个文件左击直接打开文件，右击弹出 删除记录 / 打开文件夹 / 打开文件；多个文件左击直接打开所在文件夹，右击弹出 打开文件夹 / 删除记录。删除记录仅从对话移除该条消息，不删文件、不影响对方。",
        "修复记录页「删除记录」无响应：原因为任务存储缺少删除接口且已发送记录无行标识；现已真实删除（已接收/已发送/失败任务三类），删除前二次确认，不删文件。",
        "记录页新增批量操作：行前勾选框、全选/取消全选、删除所选、一键清空传输记录；进行中的任务自动跳过不受影响。",
        "头像库重设计：仅保留 猫、狗、猪、牛、羊、熊猫、狮子、蜜蜂、青蛙、老鹰、兔子、鲨鱼 12 个形象，每个支持 自然本色/樱花粉/薄荷蓝 3 种换肤；旧版头像/配色 ID 自动映射到新形象，无需重新设置。",
        "仅发布 Windows x64 包；macOS 停留 V4.8.4。",
    ]),
    ("V4.9.2", "2026-12-02", [
        "设备右键菜单：查看消息、查看往来传输文件（记录页按设备过滤）、备注、从首页删除（仅隐藏，设置→局域网设备仍检测并可恢复显示）。",
        "记录页操作重做：移除复制路径/标为已读，改为 打开文件/打开文件夹/删除记录 三选项（行内按钮+右键菜单+双击打开）；删除记录仅删历史不删文件；打开即自动已读。",
        "修复设置页按钮白底白字显示不清：根因为滚动区视口/内容 widget 的 widget 级样式与 autoFill/palette 缓存问题，已统一修复，浅色/深色全控件清晰。",
        "自查冗余：会话列表/多选/通信栏次级入口随消息页移除；复制路径/标为已读死逻辑清除。传输协议与安全校验不变。",
        "仅发布 Windows x64 包；macOS 停留 V4.8.4。",
    ]),
    ("V4.9.1", "2026-12-01", [
        "修复深色主题下滚动区视口残留白色底块（设备列表/设置/会话管理等所有 QScrollArea），深色全界面统一暗色层级；二维码白底为扫码必需予以保留。",
        "提示 toast 改为顶部居中，不再遮挡底部正在传输进度条与取消按钮。",
        "仅发布 Windows x64 包；macOS 停留 V4.8.4。",
    ]),
    ("V4.9", "2026-12-01", [
        "传输首页重做：打开即见常驻真实二维码与文件发送工作台——拖入/选择文件、多选在线设备、一键发送；接收请求首页接受/拒绝；正在传输轻量进度与取消；导航精简为 传输/记录/设置，记录页统一搜索/重试/打开目录。",
        "长期设备身份：手机重复扫码、刷新、关浏览器重开、断网重连、网关重启均恢复原设备，不再产生重复成员；凭证轮换/吊销/忘记设备；旧版会话数据可重入迁移并备份。",
        "统一设备网络：网页端是完整轻量传输客户端，自动看到同局域网所有已接入设备（含其他手机/平板/其他电脑浏览器）；跨网关安全路由与流式暂存中继，手机↔手机、手机↔非接入电脑六路径互传；网关信任桌面一次确认记忆。",
        "跨网关身份恢复：原已授权页面生成一次性恢复码，换网关扫码后 device_id 不变、旧凭证立即失效、历史与待领取保留。",
        "安全加固：Host/Origin 校验防 DNS rebinding 与跨站；网关控制通道 HMAC 签名+时间窗+nonce 防重放；暂存按任务隔离、配额预检、24h 过期与取消清理；上传至网关不等于接收完成，下载确认后才标记完成。",
        "更新链路成熟化：应用更新前等待传输完成；启动器覆盖后做启动健康检查，失败自动回滚旧版；SHA256SUMS 校验缺失或不符拒绝安装。",
        "本版仅发布 Windows x64 包；macOS 停留 V4.8.4（协议互通不受影响）。",
    ]),
    ("V4.8.4", "2026-12-01", [
        "安装体验重做：Windows 分发改为单一安装器 JDrop_V4.8.4_Setup.exe（Inno Setup 标准向导），双击 → 选目录 → 安装 → 自动启动，一步到位；自动检测并关闭运行中的旧版后覆盖安装，聊天记录与接收文件完整保留；附带标准卸载项。不再单独分发便携 exe。",
        "手机互传快捷化：消息页左上角新增「手机互传」按钮，扫码弹窗随手可开；手机扫码接入后自动切到消息页并选中该手机会话，无需再去列表里找；托盘通知点击直达窗口。",
        "双平台交付：本版同步发行 Windows x64 安装器与 macOS Apple Silicon 原生 .app（内含 Python 3.13 运行时与 PySide6，双击即用），协议与功能完全一致，两端互传互通。",
        "应用内更新延续 V4.8.3 链路：启动静默检查 GitHub Releases，弹窗确认 → 下载 → SHA256 校验 → 启动器覆盖重启；自本版起 Windows 安装版可完整走通软件内升级。",
        "命名延续：JDrop · 局域网传输助手。",
    ]),
    ("V4.8.3", "2026-12-01", [
        "命名统一：产品名自本版起为 JDrop，副标题「局域网传输助手」；窗口标题 / 安装包 / 版本资源 / 关于页全部同步，不再使用「原局域网传输助手」。",
        "新增：手机扫码互传（PWA）——桌面端「手机互传」弹出二维码，手机相机扫码即开网页，零安装；支持添加到主屏幕像轻应用一样使用（iOS / Android 通用）。上传分块流式落盘、断线续传、下载支持 Range；页面全部本机托管，零 CDN 零统计零云端。",
        "安全：接入码 5 分钟有效单次兑换；会话凭证只存哈希；仅私有网段可访问；只能下载明确发给本会话的文件；上传遵循桌面三态接收策略（开放 / 询问 / 有条件）；网页设备可在设置中查看与一键断开；页面明示 HTTP 明文传输边界，不虚假宣称加密。",
        "新增：聊天窗头部显示对方版本与设备平台（Windows / macOS）；发现协议新增 platform 字段，与 V4.8.2 及更早版本双向互通，旧版对端显示「未知平台」。",
        "新增：GitHub 自动更新——启动静默检查 + 手动检查；发现新版后台下载并 SHA256 校验，弹窗确认后覆盖安装自动重启；自动检查可在设置中关闭；检查失败静默不打扰。",
        "架构：分发 exe 改为安装器（Setup），默认安装到 E:\\JDropanzhuang，生成桌面 / 开始菜单快捷方式；快捷方式指向启动器，主程序可被更新安全覆盖；自此版本起支持覆盖安装升级，用户数据完整保留。",
        "说明：本版仅发行 Windows x64 安装器；macOS 本版不打包，协议与功能保持互通。",
    ]),
    ("V4.8.2", "2026-12-01", [
        "修复：消息撤回对对方无效——根因有两处：① 发送端从未向对方推送撤回通知（接收端接口一直存在但没人调用，Tk 时代遗留缺口），现撤回时按目标逐一向对方 POST 同步，群发消息按每个接收者各自的 message_id 分别推送；② 界面层无论后端成败一律提示「已撤回」，现按真实结果区分提示：成功 / 对方离线（本地已撤、对方下次上线不会同步）/ 部分同步 / 超过 2 分钟不可撤回 / 非本人消息不可撤回。",
        "新增：选文件后内嵌预览——原仅弹出「已选择 1 个文件」提示过于简陋；现输入框上方内嵌附件托盘，每项显示文件类型图标 + 文件名 + 大小（文件夹以橙色标识并标注「文件夹 · 大小」），可逐项 ×移除；超过 3 项折叠为「+N 项」；输入框右侧实时显示「待发送 N 项」；拖拽文件入会话同样进入托盘；全成员离线发送失败时附件自动回填托盘不丢失。",
        "修复：UDP 发现报文 port / profile_revision 字段畸形（如 port:\"abc\"）时解析抛异常刷日志——现做类型校验直接丢弃；成员表对 3000 报文轰炸 / 200 设备重复宣告保持 key 唯一、自身报文过滤正常。",
        "修复：多人同时传输时偶发连接被重置——HTTP accept 队列由默认 5 提升到 64（macOS 上 20 任务并发曾因此失败 5/20，修复后 20/20）。",
        "macOS 版（同版号 V4.8.2）：Apple Silicon 原生 .app + .dmg，界面字体 PingFang SC、原生通知（含点击直达会话）、菜单栏托盘、fcntl 真单实例锁、右键菜单中文化，协议与功能与 Windows 版完全一致，两端互传互通。",
        "优化：撤回气泡「该消息已撤回」被折成两行——paint 与 sizeHint 改用同一字体来源，并对单行收窄留 10px 余量，消除斜体字距亚像素差导致的边界折行。",
        "稳定性自查（不含拔网线）：20 任务并发传输 20/20 成功且 SHA256 一致；512 MB 大文件接收端内存增量峰值 4 MB（流式落盘不整读）；传输中途客户端断开后服务端存活、.part/.meta 完整保留、按协议续传后 SHA256 一致且无残留；200 小文件顺序传输全部成功无残留；HTTP 端口 8765 起被占时自动递增至可用端口。",
        "说明：本版为近期最后一版，Windows x64 包；Mac 版同版号在 MacBook 环境单独制作，协议与功能一致。",
    ]),
    ("V4.8.1", "2026-12-01", [
        "体积优化：exe 体积大幅缩减。在 PyInstaller Analysis 层新增 DLL/数据过滤器，剔除未使用的 Qt 模块依赖链（QtQuick / QtQml / QtPdf / QtNetwork / QtOpenGL / VirtualKeyboard / opengl32sw 等）与 PIL 未用编解码器（avif / webp / tiff / jpeg2000 等）；翻译文件仅保留 qtbase_zh_CN。",
        "修复：已读后会话列表未读徽标仍显示——标记已读是界面主动调用、不产生后端事件，原逻辑未刷新列表快照；现选中会话即刷新会话列表、导航徽标与托盘提示。",
        "修复：对话气泡盖住时间戳——行间距原为 10px，小于气泡下方 14px 的时间戳/状态行；现调整为 24px 并统一 sizeHint 与 paint 使用相同字体（撤回消息斜体）和排版宽度，消除高度不一致。",
        "优化：气泡宽度按内容自适应——多行短文本不再撑满最大宽度，按最长一行实际宽度收窄；自动换行长文本仍按最大宽度。",
        "修复：输入框右键菜单显示英文（Undo / Redo / Cut / Copy / Paste / Select All）——根因是未加载 Qt 官方简体中文翻译；现启动时加载 qtbase_zh_CN.qm，通信输入框 / 设置页昵称 / 共享目录 / 手动连接 / 本机信息 / 网络诊断 / 弹窗输入等全部输入控件标准菜单均已中文化（已逐控件验证 12 处无英文残留）。",
        "说明：本版仅发行 Windows x64 包，不新增业务功能；启动速度 / 通信 / 传输性能不劣化。",
    ]),
    ("V4.8.0", "2026-12-01", [
        "架构重构：彻底移除 Tkinter / ttk / Canvas 自绘 / tkinterdnd2 全部 UI 依赖，源码零 Tk 引用，运行时零 Tk 模块加载，不允许新旧 GUI 框架混合运行。",
        "后端剥离：协议 / 发现 / 传输 / 消息 / 配额 / 单实例等核心逻辑切分为独立纯 Python 模块 lan_core，不含任何 GUI 符号，UI 层与后端彻底解耦。",
        "全新 PySide6 界面：通信 / 文件 / 设置三个一级导航及全部二级页面重新设计；视觉参考微信 PC 与飞书，极简扁平，无玻璃效果、大面积渐变与复杂动画。",
        "统一样式系统：单一 QSS 令牌生成约 9.4 KB 样式表，按钮 / 菜单 / 弹窗 / 输入框 / 滚动条 / 头像 / 通知 / 托盘全部统一定制，不使用默认 Qt 控件外观；40+ 内联 SVG 线性矢量图标按颜色 / 尺寸 / DPR 缓存光栅化。",
        "列表性能：会话列表 / 成员列表 / 文件任务列表 / 聊天消息流全部改为 Qt Model/View + Delegate（QAbstractListModel），不再堆叠 QWidget，消除大数据量下的卡顿与闪烁。",
        "线程模型：后端事件通过 Qt Signal/Slot 事件桥接层（EventBridge）统一投递主线程更新界面，禁止跨线程直接操作 UI。",
        "主题与显示：浅色 / 深色 / 跟随系统三主题，令牌级切换；Windows 高 DPI（DPI 比例 / 模糊缩放）完整支持。",
        "兼容：协议 / 设备身份 / 历史消息 / 传输记录 / 接收策略 / 用户配置全部保留，新旧版本双向互通；已通过新旧双向通信、群发、大文件、断点续传、数据双向兼容自动化测试。",
        "修复（V4.7.4 并入）：会话栏时间列被裁切——右列改按字体实测宽度，未读徽标无未读时隐藏；名称 / 预览按可用空间自适应省略。",
        "修复（V4.7.4 并入）：文件气泡右键误触发打开——气泡仅响应左键打开，右键转上下文菜单；会话行仅左键选中。",
        "补齐（V4.7.4 并入）：更新日志入口——关于页新增「更新日志」按钮，打开独立对话框完整浏览历史版本。",
        "体积：移除 Tcl/Tk 运行时、全平台 tkdnd 二进制、pystray 等 Tk 全家桶约 16 MB 未压缩内容；PyInstaller 排除清单显式剔除 tkinter / _tkinter / tkinterdnd2 / pystray。",
        "说明：本版仅发行 Windows x64 包，不新增业务功能；启动速度 / 通信稳定性 / 文件传输性能不劣化（冷启动 189 ms）。",
    ]),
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

# V4.9.5：每路径可重入锁，串行化"读-改-写"，防止多线程并发覆盖台账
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


def _safe_int(value, default: int = 0) -> int:
    """UDP 报文字段安全转 int：畸形值（None/"abc"/浮点字符串）回退默认，不抛异常。"""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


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
        # V4.9.5：UDP 风暴熔断——按源 IP 限流，超限熔断 10 秒；成员表上限
        self._udp_rate = {}      # ip -> [window_start, count]
        self._udp_blocked = {}   # ip -> block_until (monotonic)
        self.udp_dropped = 0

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
            # V4.8.3：设备平台（windows/macos）；旧版报文无该字段，解析侧回退「未知平台」
            "platform": APP_PLATFORM,
            "group_chat": 1,
            "mode": self.mode,
            # 旧字段兼容位（V4.0.x 解析），仅作读取辅助
            "locked": False,
            "ask": self.mode == POLICY_ASK,
            # 头像资料白名单字段；不含图片、路径或凭据
            "avatar_id": self._profile.get("avatar_id", ""),
            "eye_color_id": self._profile.get("eye_color_id", ""),
            "avatar_bg": str(self._profile.get("avatar_bg", "") or "")[:24],   # V4.9.9.1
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
        # V4.8.2：端口字段先做类型/范围校验，畸形报文（如 port:"abc"）直接丢弃而不是抛异常刷日志
        try:
            port = int(msg.get("port", HTTP_BASE_PORT))
        except (TypeError, ValueError):
            return None
        if not 1 <= port <= 65535 or len(pid) > 128:
            return None
        key = (pid, addr[0], port) if pid else f"manual:{addr[0]}"
        peer = {
            "id": pid or key,
            "name": str(msg.get("name", "未知设备")),
            "ip": addr[0],
            "port": port,
            "group_chat": msg.get("group_chat") == 1,
            "mode": str(msg.get("mode")
                        or (POLICY_ASK if msg.get("ask") else POLICY_OPEN)),
            "locked": False,
            "ask": bool(msg.get("ask", False)),
            "avatar_id": str(msg.get("avatar_id", "") or ""),
            "eye_color_id": str(msg.get("eye_color_id", "") or ""),
            "avatar_bg": str(msg.get("avatar_bg", "") or "")[:24],   # V4.9.9.1
            "profile_revision": _safe_int(msg.get("profile_revision", 0)),
            # V4.6.8（E）：对方助手版本；V4.0/V4.1 旧版报文不带该字段
            "version": str(msg.get("version", "") or ""),
            # V4.8.3：对方设备平台；旧版不带 → 空串（UI 显示「未知平台」）
            "platform": str(msg.get("platform", "") or "")[:16],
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
            # V4.9.5：按源 IP 限流（2 秒窗 30 包），超限熔断 10 秒，
            # 防止伪造报文轰炸触发 TOFU 磁盘读写与成员表无界增长
            now_m = time.monotonic()
            src_ip = addr[0]
            blocked_until = self._udp_blocked.get(src_ip, 0)
            if now_m < blocked_until:
                self.udp_dropped += 1
                continue
            win = self._udp_rate.get(src_ip)
            if win is None or now_m - win[0] > 2.0:
                self._udp_rate[src_ip] = [now_m, 1]
            else:
                win[1] += 1
                if win[1] > 30:
                    self._udp_blocked[src_ip] = now_m + 10.0
                    self.udp_dropped += 1
                    network_tools.log.warning(
                        "UDP storm from %s: blocked 10s", src_ip)
                    continue
            if len(self._udp_rate) > 4096:
                # V4.9.6：只淘汰过期窗口，不再 clear() 一刀切——
                # 旧实现连 _udp_blocked 一起清空，熔断中的攻击源立即复活，
                # 攻击者轮换伪造源 IP 即可周期性重置所有限流
                for ip, win in list(self._udp_rate.items()):
                    if now_m - win[0] > 2.0:
                        self._udp_rate.pop(ip, None)
                for ip, until in list(self._udp_blocked.items()):
                    if now_m >= until:
                        self._udp_blocked.pop(ip, None)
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
                    # V4.9.5：成员表上限 512，超限淘汰最旧的非手动成员
                    if not old and len(self.peers) >= 512:
                        evictable = [k for k, v in self.peers.items()
                                     if not v.get("manual")]
                        if evictable:
                            oldest = min(evictable,
                                         key=lambda k: self.peers[k].get("last", 0))
                            self.peers.pop(oldest, None)
                        else:
                            continue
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
        pid, name, fp = key, "手动直连", ""
        mode, group_chat, version = POLICY_OPEN, False, ""
        try:
            status, res = http_post_json(ip, port, "/api/whoami", {}, timeout=2)
            if status == 200 and res.get("ok"):
                d = res.get("data", {})
                pid = str(d.get("id") or key)
                name = str(d.get("name") or name)
                fp = str(d.get("fp") or "")
                # V4.9.5：补齐策略/群聊/版本字段，手动直连不再退化为开放模式
                m = str(d.get("mode") or "")
                if m in POLICY_MODES:
                    mode = m
                group_chat = d.get("group_chat") == 1
                version = str(d.get("version") or "")
        except Exception:
            pass
        with self._lock:
            self.peers[key] = {
                "id": pid, "name": name, "ip": ip, "port": port,
                "locked": False, "ask": mode == POLICY_ASK, "last": time.time(),
                "manual": True, "version": version, "fp": fp,
                "mode": mode, "group_chat": group_chat,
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
            dead = [k for k, p in self.peers.items()
                    if now - p["last"] > PEER_TIMEOUT and not p.get("manual")]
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


# ----------------------------- 任务状态机（契约第 6 节） -----------------------------

# 中文状态标签冻结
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


def make_handler(ctx):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        rbufsize = 4 * 1024 * 1024   # V4.9.4 速度：接收缓冲 4MiB，减少小读次数
        wbufsize = 256 * 1024
        # V4.9.5：socket 读超时——对端休眠/拔网线（无 FIN/RST）时，
        # 旧实现 rfile.read 无限阻塞，接收线程/.part/配额预留永久挂起。
        # 超时走"中断保留续传"路径，释放预留，线程回收。
        timeout = 120

        def setup(self):
            super().setup()
            # V4.9.4 速度：接收端 TCP_NODELAY + 4MiB 接收缓冲，与发送端对齐
            try:
                self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                self.connection.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 * 1024 * 1024)
            except OSError:
                pass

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

        def _json(self, code: int, obj: dict, keep: bool = False):
            """keep=True 时保持 HTTP/1.1 连接（V4.9.8：仅用于已完整消费
            请求体的 200 成功响应——/upload 多文件 keep-alive 热路径；
            错误/策略路径仍断开，防止未排空的请求体导致连接失步）。"""
            out = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(out)))
            if not keep:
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

        # ---------- V4.9：Host / Origin 校验（防 DNS rebinding / 跨站，规范 §6） ----------
        def _allowed_hosts(self) -> set:
            hosts = {"127.0.0.1", "localhost", "::1", "[::1]",
                     socket.gethostname().lower()}
            for card in getattr(ctx.discovery, "interfaces", ()) or ():
                ip = str(card.get("IP", "")).lower()
                if ip:
                    hosts.add(ip)
            for extra in (ctx.cfg.get("qr_bind_ip", ""), get_default_ip() or ""):
                if extra:
                    hosts.add(str(extra).lower())
            hosts.discard("")
            return hosts

        @staticmethod
        def _host_only(value: str) -> str:
            v = value.strip().lower()
            if v.startswith("["):
                return v[1:v.index("]")] if "]" in v else v
            if v.count(":") == 1:
                return v.split(":", 1)[0]
            return v

        def _guard(self) -> bool:
            host = self._host_only(self.headers.get("Host") or "")
            if not host or host not in self._allowed_hosts():
                self._json(403, {"ok": False, "code": "BAD_HOST",
                                 "msg": "Host 不在本机允许入口内", "data": {}})
                return False
            origin = self.headers.get("Origin")
            if origin:
                try:
                    pu = urllib.parse.urlparse(origin)
                    oh = self._host_only(pu.netloc)
                    port = pu.port or (80 if pu.scheme == "http" else 443)
                    listen = self.server.server_address[1]
                    if pu.scheme != "http" or oh not in self._allowed_hosts() or port != listen:
                        raise ValueError(origin)
                except Exception:
                    self._json(403, {"ok": False, "code": "BAD_ORIGIN",
                                     "msg": "跨站请求被拒绝", "data": {}})
                    return False
            return True

        # ---------- GET ----------
        def do_GET(self):
            if not self._guard():
                return
            parsed = urllib.parse.urlparse(self.path)
            # V4.9：跨网关控制通道（HMAC 签名 + 信任记忆）
            if parsed.path.startswith("/api/gw/"):
                import gateway_link
                ctx.federation.handle(self, ctx, parsed)
                return
            # V4.9：手动直连 / 网关发现的身份探针（仅私网）
            if parsed.path == "/api/whoami":
                import ipaddress
                try:
                    addr = ipaddress.ip_address(self.client_address[0])
                    priv = addr.is_private or addr.is_loopback or addr.is_link_local
                except ValueError:
                    priv = False
                if not priv:
                    self._json(403, {"ok": False, "msg": "仅限局域网"})
                    return
                self._json(200, {"ok": True, "data": {
                    "id": ctx.cfg["device_id"], "name": ctx.host_name,
                    "fp": device_fingerprint(), "version": APP_VERSION,
                    "platform": APP_PLATFORM}})
                return
            # V4.8.3：手机网页接入（PWA）——独立模块处理，含私有网段/凭证校验
            if parsed.path == "/m" or parsed.path.startswith("/m/") \
                    or parsed.path.startswith("/api/m/"):
                import mobile_web
                mobile_web.handle(self, ctx, parsed)
                return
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
                # V4.13.2：零拷贝推流（Windows TransmitFile / POSIX sendfile）
                try:
                    with open(p, "rb") as f:
                        stream_file_to_socket(self, f, p.stat().st_size)
                except OSError:
                    pass
                return
            self.send_error(404)

        # ---------- POST ----------
        def do_POST(self):
            if not self._guard():
                return
            path = urllib.parse.urlparse(self.path).path
            if path == "/api/whoami":
                self._json(200, {"ok": True, "data": {
                    "id": ctx.cfg["device_id"], "name": ctx.host_name,
                    "fp": device_fingerprint(), "version": APP_VERSION,
                    "platform": APP_PLATFORM,
                    # V4.9.5：手动直连也能拿到接收策略与群聊能力
                    "mode": ctx.cfg.get("receive_mode", POLICY_OPEN),
                    "group_chat": 1}})
                return
            # V4.9：跨网关控制通道
            if path.startswith("/api/gw/"):
                import gateway_link
                ctx.federation.handle(self, ctx, urllib.parse.urlparse(self.path))
                return
            # V4.8.3：手机网页接入 API
            if path.startswith("/api/m/") or path == "/m" or path.startswith("/m/"):
                import mobile_web
                mobile_web.handle(self, ctx, urllib.parse.urlparse(self.path))
                return
            # V4.13.2：暂停声明——让接收端不要把"用户暂停"当成连接中断
            if path == "/api/pause":
                self._handle_pause()
                return
            if path == "/recall":
                self._handle_recall()
                return
            if path == "/api/recall/confirm":
                self._handle_recall_confirm()
                return
            if path == "/upload":
                self._handle_upload()
                return
            # V4.13.2：准入预检——只带元数据，不产生文件、不占配额
            if path == "/api/upload/preflight":
                self._handle_preflight()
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
            # V4.13.2：命名与上传路径保持一致（有摘要即内容寻址）
            part, meta = part_paths(share_dir, file_id, sha, size)
            offset = calc_resume_offset(part, load_json(meta, {}), size, sha, task_id)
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

        # ---------- /api/pause 暂停声明（V4.13.2） ----------
        def _handle_pause(self):
            """发送端暂停/恢复时声明，避免接收端把暂停当断连。

            请求体：{"task_id": "...", "file_id": "...", "paused": true|false}
            发送端每 30 秒续期一次；进程消失后登记 75 秒自动失效。
            """
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "暂停声明不是合法 JSON")
                return
            key = str(body.get("task_id") or body.get("file_id") or "")
            if not key:
                self._respond_policy("BAD_REQUEST", "缺少任务标识")
                return
            mark_pause(key, bool(body.get("paused", True)))
            self._json(200, {"ok": True, "code": "OK", "msg": "ok", "data": {}})

        def _await_pause_release(self, key: str) -> bool:
            """读超时后调用：若对端在暂停，阻塞等待直到恢复或登记过期。

            返回 True 表示"对方仍在暂停且登记有效，可以继续读"；
            返回 False 表示登记已失效（对端进程消失或从未声明），按原逻辑判中断。
            """
            if not is_paused(key):
                return False
            deadline = time.monotonic() + PAUSE_MAX_WAIT
            while time.monotonic() < deadline:
                time.sleep(0.5)
                if not is_paused(key):
                    # 恢复：重置 socket 超时，继续本次读取
                    try:
                        self.connection.settimeout(self.timeout)
                    except OSError:
                        pass
                    return True
            return False

        # ---------- /api/upload/preflight 准入预检（V4.13.2） ----------
        def _handle_preflight(self):
            """只收元数据、不读文件体，回答"能不能发、要不要申请、磁盘够不够"。

            动机：旧流程下超过当日阈值的文件，发送端必须先把整个文件推完，
            接收端 decide_policy() 才返回 NEED_CONFIRM 并把 body 全部排空丢弃；
            用户批准后发送端再从 0 重传一遍——一个大文件白跑两趟。预检把
            这个判断提前到 0 字节处。
            """
            body = self._read_json_body()
            if not isinstance(body, dict):
                self._respond_policy("BAD_REQUEST", "预检内容不是合法 JSON")
                return
            files = body.get("files") or []
            if not isinstance(files, list):
                files = []
            from_id = str(body.get("from_id", ""))
            task_id = str(body.get("task_id", ""))
            grant_id = str(body.get("grant_id", "") or "")
            quota = getattr(ctx, "quota", None)
            limit = single_file_limit(ctx.cfg)

            decision, code, msg = "accept", "OK", "可以接收"
            needed = 0
            for f in files[:512]:
                if not isinstance(f, dict):
                    continue
                name = str(f.get("name", ""))
                try:
                    size = int(f.get("size") or 0)
                except (TypeError, ValueError):
                    size = 0
                sha = str(f.get("sha256", "") or "").strip().lower()
                ok_name, safe_name, reason = sanitize_received_name(name)
                if not ok_name:
                    decision, code, msg = "reject", "BAD_REQUEST", reason
                    break
                if limit > 0 and size > limit:
                    decision, code, msg = ("reject", "BAD_REQUEST",
                                           f"单个文件超过接收上限（{limit / 1024 ** 3:.0f} GB）")
                    break
                meta = {"name": safe_name, "size": size, "sha256": sha,
                        "file_id": "", "rel": str(f.get("rel", "") or "")}
                ok, c, m = decide_policy(ctx.cfg, quota, from_id, task_id, meta, grant_id)
                if not ok:
                    decision = "need_confirm" if c == "NEED_CONFIRM" else "reject"
                    code, msg = c, m
                    break
                needed += max(0, size)

            free = 0
            try:
                share_dir = self._share_dir()
                share_dir.mkdir(parents=True, exist_ok=True)
                free = shutil.disk_usage(share_dir).free
                parts_bytes = 0
                for pp in share_dir.glob("*.part"):
                    try:
                        parts_bytes += pp.stat().st_size
                    except OSError:
                        pass
                reserved_bytes = 0
                if quota is not None:
                    try:
                        reserved_bytes = int(quota.reserved_total() or 0)
                    except Exception:
                        reserved_bytes = 0
                free -= max(parts_bytes, reserved_bytes)
            except Exception:
                free = needed
            if decision == "accept" and needed > free:
                decision, code, msg = "reject", "INTERNAL", "磁盘空间不足，无法接收"

            self._json(200, {"ok": True, "code": "OK", "msg": msg,
                             "data": {"decision": decision, "code": code,
                                      "msg": msg, "needed_bytes": needed,
                                      "free_bytes": max(0, int(free)),
                                      "single_limit": limit}})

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
            # V4.9.7：备注独立解析——不再借用 clamp_display_name（空值 fallback
            # "同事" 污染台账、32 字截断破坏 200 字语义），两端显示保持一致
            note = urllib.parse.unquote(headers.get("X-Note", "") or "")
            # V4.9.8：与发送端一致按感知簇截 200（旧字符切片会把 emoji 截半）
            note = "".join(split_graphemes(note)[:200]).replace("\x00", "").strip()
            # V4.9.5：授权清单按相对路径建键，文件夹内同名文件不再互相串扰
            file_meta["rel"] = rel_raw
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
                # V4.9.5：按 Content-Length 排空（续传时 body 只有 size-offset，
                # 旧实现按 declared_size 多读 offset 字节，挂到对端超时且错误原因失真）
                self._drain_body(int(headers.get("Content-Length", 0) or 0))
                self._respond_policy(code, msg)
                return

            share_dir = self._share_dir()
            share_dir.mkdir(parents=True, exist_ok=True)

            part_path, meta_path = part_paths(share_dir, file_id,
                                              declared_sha, declared_size)
            stem = part_path.name[:-len(".part")]

            # V4.9.5：同一临时文件互斥，拒绝在途重复请求（防 .part 交叉写入）
            # V4.13.2：锁键由 file_id 改为临时文件主名——内容寻址后两个不同
            # file_id 可能指向同一个 .part，仍按 file_id 加锁会双双写坏文件。
            up_lock = _upload_lock(stem)
            if not up_lock.acquire(blocking=False):
                self._drain_body(int(headers.get("Content-Length", 0) or 0))
                self._respond_policy("INTERNAL", "同一文件正在接收中，请稍后重试")
                return

            # 断点续传：比对已存在 .part 的任务元数据（大小/摘要），一致则续传偏移
            # V4.9.7：前缀哈希改后台线程——旧实现同步整读 .part，1GB 残留阻塞
            # 接收 5~15 秒且期间连接无人读；改为收数与哈希并行，最终摘要汇合校验
            # V4.13.2：若新命名下没有残留，尝试从旧命名（. <file_id>.part）迁移，
            # 让升级前未完成的续传点不丢失。
            _migrate_legacy_part(share_dir, file_id, part_path, meta_path,
                                 declared_sha, declared_size)
            resume_offset = 0
            meta = {}
            if part_path.exists() and meta_path.exists():
                meta = load_json(meta_path, {})
                resume_offset = calc_resume_offset(part_path, meta, declared_size,
                                                   declared_sha, task_id)

            length = int(headers.get("Content-Length", 0) or 0)
            expected_length = max(0, declared_size - resume_offset)
            if length != expected_length:
                up_lock.release()
                self._drain_body(length)
                self._respond_policy("BAD_REQUEST",
                                     "Content-Length 与本次待发字节数不一致")
                return

            # 传输前磁盘空间检查（并发预留由配额层负责）
            # V4.13.2（P0 修复）：旧实现把同一批在途数据扣了两次——
            #   ① 扣本目录全部 .part 已落盘的字节；② 又扣 quota.reserved_total()
            #   而预留记录的正是这些任务【完整的声明大小】。于是在途 10GB/已写 5GB
            #   时，磁盘真实剩 10GB 却被算成 0GB，并发第二个任务必被误判“磁盘不足”。
            # 现只按在途预留扣减；预留缺失（如配额未启用）时再用 .part 实际占用兜底，
            # 二者取大而非相加。
            try:
                free = shutil.disk_usage(share_dir).free
                parts_bytes = 0
                for pp in share_dir.glob("*.part"):
                    try:
                        parts_bytes += pp.stat().st_size
                    except OSError:
                        pass
                reserved_bytes = 0
                if quota is not None:
                    try:
                        reserved_bytes = int(quota.reserved_total() or 0)
                    except Exception:
                        reserved_bytes = 0
                free -= max(parts_bytes, reserved_bytes)
            except Exception:
                free = expected_length
            if expected_length > free:
                up_lock.release()
                self._drain_body(length)
                self._respond_policy("INTERNAL", "磁盘空间不足，无法接收")
                return

            # 3. 原子检查 + 在途预留；条件模式超限在此拦截
            reserved = False
            if quota is not None:
                # V4.9.5：已授权任务豁免条件阈值（审批通过后不再被拦截）
                rok, rcode, rmsg, _ = quota.reserve(
                    file_id, declared_size, grant_ok=bool(grant_id and ok))
                if not rok:
                    up_lock.release()
                    self._drain_body(length)
                    self._respond_policy(rcode, rmsg)
                    return
                reserved = True

            view_key = uuid.uuid4().hex
            # V4.13.2：暂停登记键（发送端按同一规则声明：task_id 优先，退化到 file_id）
            pause_key = task_id or file_id
            ctx.event_queue.put({"type":"incoming_start", "key":view_key, "task_id":task_id or file_id,
                                 "peer_id":from_id, "peer":from_name, "name":fname, "file_id":file_id,
                                 "size":declared_size, "offset":resume_offset})
            success = False
            try:
                received = resume_offset
                # V4.9.7：哈希线程——先吞前缀，再消费入块队列（有界 256×2MiB，
                # 哈希跟不上时背压阻塞收包，内存有上限）；摘要在线程内汇合
                # V4.9.8：停止契约改 Event + get(timeout) 轮询——旧哨兵 None
                # 入队在队列满时丢失，导致 hash_done 永不置位（假死 300s + 线程泄漏）
                # V4.13.2：上限按块数算死过 1GiB（256 × CHUNK_SIZE(4MiB)）。
                # 慢盘 + 高速网络时收包远快于写盘+哈希，队列会一路涨到上限，
                # 与“接收端内存增量约 4MB”的对外说法矛盾。改为 8 块 = 32MiB 硬顶。
                h_q: queue.Queue = queue.Queue(maxsize=HASH_QUEUE_CHUNKS)
                hash_stop = threading.Event()
                hash_done = threading.Event()
                hash_result = {"digest": None}

                def _hash_worker():
                    try:
                        h = hashlib.sha256()
                        if resume_offset > 0:
                            with open(part_path, "rb") as rf:
                                left = resume_offset
                                while left > 0:
                                    c = rf.read(min(CHUNK_SIZE * 4, left))
                                    if not c:
                                        break
                                    h.update(c)
                                    left -= len(c)
                        while not hash_stop.is_set():
                            try:
                                item = h_q.get(timeout=0.5)
                            except queue.Empty:
                                continue
                            if item is None:   # 正常收尾哨兵（队列有空间时）
                                break
                            h.update(item)
                        hash_result["digest"] = h.hexdigest()
                    except Exception:
                        hash_result["digest"] = None
                    finally:
                        hash_done.set()

                threading.Thread(target=_hash_worker, daemon=True).start()
                last_push = 0.0
                last_meta = time.monotonic()
                meta_dirty = False
                started = time.monotonic()
                interrupted = False
                try:
                    with open(part_path, "ab" if resume_offset > 0 else "wb") as out:
                        while received < declared_size:
                            want = min(CHUNK_SIZE, declared_size - received)
                            # V4.13.2：读超时先看"对端是否在暂停"。发送端暂停时
                            # 一个字节都不发，旧实现 120s 后直接判死断连，用户
                            # 暂停超过两分钟就必然看到一次"等待重连"。现在命中
                            # 暂停登记表就继续等，直到对方续期失效或恢复。
                            try:
                                chunk = self.rfile.read(want)
                            except (socket.timeout, TimeoutError):
                                if self._await_pause_release(pause_key):
                                    continue
                                raise
                            if not chunk:
                                break
                            out.write(chunk)
                            h_q.put(chunk)   # 队列满即背压（哈希线程追上为止）
                            received += len(chunk)
                            # V4.9.4 速度修复：断点元数据改为每 2s 落盘一次（原先每 2MiB 块都
                            # 原子写+fsync，直接卡在 socket 读循环里，是局域网速度的主要瓶颈）。
                            # 元数据只用于崩溃后续传，2s 粒度最多重传 2s 数据，可接受。
                            meta_dirty = True
                            now_mono = time.monotonic()
                            if now_mono - last_meta >= 2.0:
                                last_meta = now_mono
                                save_json_atomic(meta_path, {
                                    "file_id": file_id, "task_id": task_id,
                                    "from_id": from_id, "name": fname,
                                    "size": declared_size, "sha256": declared_sha,
                                    "offset": received, "updated": time.time()})
                                meta_dirty = False
                            now = time.time()
                            if now - last_push >= 0.2:
                                last_push = now
                                ctx.event_queue.put({
                                    "type": "incoming_progress", "key": view_key,
                                    "speed": (received-resume_offset)/max(.001,now_mono-started),
                                    "file_id": file_id, "done_bytes": received,
                                    "total_bytes": declared_size, "t": now})
                        out.flush()
                except Exception:
                    interrupted = True
                # V4.9.8 停止契约：
                # - 正常完成 → 阻塞投递哨兵（线程按序消化完全部积压块后才轮到
                #   哨兵，digest 完整；队列满时 put 随线程消化依次腾位不死锁），
                #   【不得】置 stop——过早置位会让线程带着未消化数据退出，摘要缺尾；
                # - 中断 → stop Event 放行轮询退出（digest 作废，走中断分支）
                if interrupted or hash_done.is_set():
                    hash_stop.set()
                else:
                    h_q.put(None)
                if meta_dirty and received < declared_size:
                    # 中断且未落盘：补写一次元数据保证续传点准确
                    try:
                        save_json_atomic(meta_path, {
                            "file_id": file_id, "task_id": task_id,
                            "from_id": from_id, "name": fname,
                            "size": declared_size, "sha256": declared_sha,
                            "offset": received, "updated": time.time()})
                    except Exception:
                        pass

                hash_done.wait(timeout=120)   # V4.9.8：等哈希线程汇合
                actual_sha = hash_result["digest"]
                if interrupted or actual_sha is None:
                    # 中断 / 哈希线程异常：保留 .part 与元数据待续传；释放本次预留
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
                    # V4.9.5：落盘失败时清掉 O_EXCL 占位的空文件
                    try:
                        if final_name.exists() and final_name.stat().st_size == 0:
                            final_name.unlink()
                    except OSError:
                        pass
                    self._cleanup_part(part_path)
                    self._cleanup_part(meta_path)
                    if reserved and quota is not None:
                        quota.release(file_id)
                    self._respond_policy("INTERNAL", f"落盘失败：{e}")
                    return

                if reserved and quota is not None:
                    # 完成：V4.9.8 改原子结算（预留存在才计入，崩溃重启不重复）
                    quota.settle(file_id, received)

                if grant_id:
                    # V4.9.5：按相对路径消费授权（与清单键一致）
                    consume_grant_file(grant_id, rel_raw or fname)

                # 写接收台账（V4.9.5：路径锁内读-改-写，多接收线程不再互相覆盖）
                def _put_record(records):
                    records[file_id] = {
                        "name": final_name.name,
                        "path": str(final_name),
                        "from": from_name,
                        "sender_id": from_id,
                        "time": now_str(),
                        "size": received,
                        "unread": True,
                        "task_id": task_id,
                        "note": note,   # V4.9.6：发送方随文件携带的文字备注
                    }
                update_json(RECV_RECORDS_PATH, {}, _put_record)
                ctx.event_queue.put({
                    "type": "received", "from": from_name, "from_id": from_id,
                    "name": final_name.name, "size": received, "id": file_id,
                    "task_id": task_id})
                success = True
                # V4.9.8：请求体已完整消费 → keep-alive（多文件热路径复用连接）
                self._json(200, {"ok": True, "code": "OK", "msg": "接收成功",
                                 "data": {"name": final_name.name}}, keep=True)
            finally:
                up_lock.release()
                # V4.9.5：携带成功标志——中断/校验失败不再被 UI 误标"完成"
                ctx.event_queue.put({"type":"incoming_end", "key":view_key,
                                     "ok": success})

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
            # V4.9.5：按 (from_id, task_id) 维护申请——同设备并发两批不再互相
            # 覆盖 task_id（旧实现第一批永远等不到批准）；限流只约束提醒频率。
            # 读-改-写全程持路径锁，防并发丢申请。
            with _path_lock(REQUESTS_PATH):
                requests = load_requests()
                existing = next((r for r in requests
                                 if r.get("from_id") == from_id
                                 and r.get("task_id") == task_id
                                 and r.get("state") == "等待确认"), None)
                should_notify = True
                if existing:
                    if now - existing.get("last_notify", 0) < NOTIFY_RATE_LIMIT:
                        should_notify = False
                    existing["files"] = files
                    existing["message"] = body.get("message", "")
                    existing["sent_at"] = now
                    if should_notify:
                        existing["last_notify"] = now
                else:
                    requests = [r for r in requests
                                if not (r.get("from_id") == from_id
                                        and r.get("task_id") == task_id)]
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
                pending.pop(fid, None)   # V4.9.8：已处理即清除（pending 文件不再膨胀）
                save_json_atomic(RECALL_PENDING_PATH, pending)
                self._json(200, {"ok": True, "code": "OK", "msg": "已确认撤回", "data": {}})
                ctx.event_queue.put({"type": "recalled",
                                     "from": pnd.get("sender_name", "同事"),
                                     "name": pnd.get("name", "")})
            else:
                self._json(500, {"ok": False, "code": "INTERNAL",
                                 "msg": "回收站操作失败", "data": {}})

        def _unique_dest(self, fname: str, base: Path = None) -> Path:
            """V4.9.5：O_EXCL 占位防并发竞态——两台设备同时传同名文件时，
            旧实现都探测到"不存在"拿同一路径，os.replace 静默覆盖先到文件。"""
            base = base or self._share_dir()
            base.mkdir(parents=True, exist_ok=True)
            stem, suffix = Path(fname).stem, Path(fname).suffix
            candidates = [base / Path(fname).name]
            candidates += (base / f"{stem}({i}){suffix}" for i in range(1, 10000))
            for p in candidates:
                try:
                    fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                    os.close(fd)
                    return p
                except FileExistsError:
                    continue
                except OSError:
                    # 占位失败（权限等）：退回存在性探测，交由上层落盘报错
                    if not p.exists():
                        return p
                    continue
            raise OSError("无法生成唯一接收文件名")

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
    # V4.8.2：accept 队列由默认 5 提升到 64。macOS(BSD) 内核 backlog 上限 128，
    # 多人同时传输时 5 个槽位瞬间打满会直接 reset 连接（Errno 55/54）。
    request_queue_size = 64
    listen_rcvbuf = 4 * 1024 * 1024   # V4.13.2：监听套接字接收缓冲

    def server_bind(self):
        """V4.13.2：接收缓冲必须在 listen() 之前设置。

        旧实现在 handler.setup()（即 accept 之后）才设 SO_RCVBUF，而 TCP 窗口
        缩放在 SYN 阶段就已协商完成，对已建立的连接基本无效；被 accept 的套接字
        会继承监听套接字的缓冲设置，所以这里设一次即可覆盖全部连接。
        """
        try:
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF,
                                   self.listen_rcvbuf)
        except OSError:
            pass
        super().server_bind()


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


def start_http_server(ctx):
    last_err = None
    for port in range(HTTP_BASE_PORT, HTTP_BASE_PORT + 10):
        try:
            server = StrictHTTPServer(("0.0.0.0", port), make_handler(ctx))
            server.daemon_threads = True
            threading.Thread(target=_serve_forever_guarded, args=(server,),
                             daemon=True, name="http-serve").start()
            start_part_sweeper(ctx)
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


def friendly_send_error(e: BaseException) -> str:
    """把连接类异常翻译成用户能读懂的失败原因（V4.9.4）。"""
    s = str(e)
    if isinstance(e, ConnectionError) or any(k in s for k in ("10061", "10054", "10053")) \
            or "refused" in s.lower() or "reset" in s.lower():
        return "目标设备离线或连接中断"
    if isinstance(e, socket.timeout) or isinstance(e, TimeoutError) or "timed out" in s.lower() or "超时" in s:
        return "连接目标设备超时"
    if "No route" in s or "10051" in s or "10065" in s or "unreachable" in s.lower() or "Name or service" in s:
        return "无法到达目标设备（网络不可达）"
    if "WinError" in s:
        return f"网络错误（{s.split(']')[0].strip('[')}）"
    return s[:120] or "发送失败"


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
        # V4.9.5：暂停中的任务必须被唤醒，否则 worker 永远卡在 pause_ev.wait()，
        # 信号量泄漏，两个并发槽占满后所有发送全局停摆
        ev = self._pause.get(task_id)
        if ev is not None:
            ev.set()
        # V4.9.6："等待接收"阶段取消——置终态并唤醒 wait_request 事件，
        # worker 不再空等 REQUEST_TTL（300s）占住并发槽
        try:
            with self.tasks.lock:
                t = self.tasks.tasks.get(task_id)
                if t and t.get("request_state") == "等待确认":
                    t["request_state"] = "已取消"
                    t["updated"] = now_str()
                    self.tasks._persist()
            self.tasks.wake_request(task_id)
        except Exception:
            pass

    def clear_flags(self, task_id: str):
        """V4.9.5：重试前清除取消/暂停残留（旧实现 _cancel 只增不减）。"""
        with self._lock:
            self._cancel.discard(task_id)
        self._pause.pop(task_id, None)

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
        conn_holder = {}   # V4.9.7：keep-alive 连接持有（finally 兜底关闭）
        sem.acquire()
        try:
            if self._is_cancelled(task_id):
                self._finalize_terminal(task_id, STATUS_CANCELLED, "已取消")
                return

            # 目标需要申请：先 /api/request，等待回调
            # V4.9.5：条件模式不再每批都弹确认——先直传，接收端超限回
            # NEED_CONFIRM 时才转申请流程（三态策略恢复设计语义）
            peer = self.ctx.discovery.resolve_target(task["target_id"])
            peer_mode = (peer or {}).get("mode", POLICY_OPEN)

            # V4.13.2：准入预检（P0）。先在 0 字节处问清楚"能不能发"，
            # 取代"整包推完 → 被拒 → 排空 → 批准 → 从 0 重传一遍"的旧路径。
            # 对端为旧版本（无此接口）时返回 unknown，退回下面的 peer_mode 推断。
            decision, pre_msg, _pre = self._preflight(task)
            if decision == "reject":
                self._finalize_terminal(task_id, STATUS_FAILED,
                                        pre_msg or "对方拒绝接收")
                return
            if decision == "need_confirm" and not task.get("grant_id"):
                if not self._request_and_wait(task):
                    return
            elif decision == "unknown" and peer_mode == POLICY_ASK \
                    and not task.get("grant_id"):
                if not self._request_and_wait(task):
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
            self.tasks.update(task_id, status="传输中")
            recorded: set = set()
            for f in task["files"]:
                if self._is_cancelled(task_id):
                    self._finalize_terminal(task_id, STATUS_CANCELLED, "已取消")
                    return
                if f.get("status") == "已完成":
                    continue
                ok, reason = self._send_one_retry(task, f, speed_win, conn_holder)
                # V4.9.5：条件模式超限被拒 → 转申请流程，批准后自动续发
                if not ok and reason == "NEED_CONFIRM" and not task.get("grant_id"):
                    if self._request_and_wait(task):
                        ok, reason = self._send_one_retry(task, f, speed_win, conn_holder)
                if not ok:
                    # V4.9.4：失败/取消都写台账——记录页必须能看见"发了什么、结果如何"
                    if self._is_cancelled(task_id):
                        self._finalize_terminal(task_id, STATUS_CANCELLED, "已取消")
                    else:
                        # V4.9.6：内部哨兵串不再原样漏给用户
                        if reason == "NEED_CONFIRM":
                            reason = "对方授权已失效，请重新发送申请"
                        self._finalize_terminal(task_id, STATUS_FAILED, reason)
                    return
                self.tasks.set_file(task_id, f["file_id"], status="已完成",
                                    done_bytes=f["size"])
                self._record_sent(task_id, only_status="已完成", skip=recorded)
                recorded.add(f["file_id"])
            self.tasks.update(task_id, status="已完成")
            self._emit_terminal(task_id)
        except Exception as exc:
            # V4.9.6：worker 顶层兜底——任何未捕获异常不能再让线程静默死亡
            # （任务永久卡"传输中"、不发终态、占住并发槽）
            network_tools.log.error("sender worker crashed: %s", exc, exc_info=True)
            try:
                self._finalize_terminal(
                    task_id, STATUS_FAILED,
                    f"内部错误：{exc.__class__.__name__}")
            except Exception:
                pass
        finally:
            self._drop_conn(conn_holder)
            sem.release()
            # V4.9.5：终态后清理标志，避免 _cancel/_pause 无界增长与重试残留
            with self._lock:
                self._cancel.discard(task_id)
            self._pause.pop(task_id, None)

    def _notify_pause(self, task: dict, paused: bool) -> None:
        """V4.13.2：把暂停/恢复状态通知接收端（失败静默，不影响主流程）。"""
        try:
            key = str(task.get("task_id") or "")
            if not key:
                return
            p = {"task_id": key, "paused": bool(paused),
                 "from_id": self.ctx.cfg["device_id"]}
            http_post_json(task["target_ip"], task["target_port"],
                           "/api/pause", p, timeout=3)
        except Exception:
            pass

    def _preflight(self, task: dict) -> tuple:
        """V4.13.2：发送前准入预检。返回 (decision, msg, data)。

        decision: "accept" / "need_confirm" / "reject" / "unknown"
        - 对端不支持该接口（404/异常/非本协议响应）→ "unknown"，调用方走旧流程；
        - 预检失败不阻塞传输：任何异常都降级为 unknown，绝不因预检本身导致发不出去。
        """
        files = [f for f in task.get("files", []) if f.get("status") != "已完成"]
        if not files:
            return "accept", "", {}
        payload = {
            "task_id": task["task_id"],
            "from_id": self.ctx.cfg["device_id"],
            "grant_id": task.get("grant_id", ""),
            "files": [{"name": f.get("name", ""),
                       "size": f.get("size", 0),
                       "sha256": f.get("sha256", ""),
                       "rel": f.get("rel", "")} for f in files[:512]],
        }
        try:
            status, res = http_post_json(task["target_ip"], task["target_port"],
                                         "/api/upload/preflight", payload, timeout=8)
        except Exception:
            return "unknown", "", {}
        if status != 200 or not isinstance(res, dict):
            return "unknown", "", {}
        data = res.get("data") or {}
        decision = str(data.get("decision") or "").strip().lower()
        if decision not in ("accept", "need_confirm", "reject"):
            return "unknown", "", {}
        return decision, str(data.get("msg") or res.get("msg") or ""), data

    def _request_and_wait(self, task: dict) -> bool:
        """V4.9.5：发送申请并等待接收方决定；批准返回 True（grant_id 已写入任务）。"""
        task_id = task["task_id"]
        self.tasks.update(task_id, status="等待接收", request_state="等待确认")
        files_meta = [{"name": f["name"], "size": f["size"],
                       "sha256": f["sha256"], "rel": f.get("rel", f["name"])}
                      for f in task["files"]]
        payload = {
            "task_id": task_id, "from_id": self.ctx.cfg["device_id"],
            "from_name": self.ctx.host_name, "files": files_meta,
            "message": task.get("message", ""), "sent_at": time.time(),
        }
        try:
            http_post_json(task["target_ip"], task["target_port"],
                           "/api/request", payload)
        except Exception:
            self._finalize_terminal(task_id, STATUS_FAILED, "申请发送失败（目标离线）")
            return False
        self.tasks.update(task_id, status="等待接收")
        got = self.tasks.wait_request(task_id, REQUEST_TTL)
        t = self.tasks.get(task_id)
        if not got or not t or t.get("request_state") != "已允许":
            state = t.get("request_state") if t else "已过期"
            if state in ("null", "等待确认"):
                state = "已过期"
            # V4.9.6：等待中取消即时收口，不再卡满 300 秒占并发槽
            if state == "已取消" or self._is_cancelled(task_id):
                self._finalize_terminal(task_id, STATUS_CANCELLED, "已取消")
                return False
            self._finalize_terminal(
                task_id,
                STATUS_REFUSED if state == "已拒绝" else STATUS_FAILED,
                "对方未允许本次发送")
            return False
        return True

    def _finalize_terminal(self, task_id: str, status: str, message: str = ""):
        """V4.9.4：任务进入非完成终态的统一收口。
        - 把所有未完成的文件标成同一终态（否则后面未轮到的文件永远停在"排队"，
          记录页/对话框都看不到它们）；
        - 全量写台账（已完成的保留"已送达"，其余按终态）；
        - 推 task_terminal 事件让对话框/记录页立刻刷新。"""
        t = self.tasks.get(task_id)
        if not t:
            return
        file_status = STATUS_CANCELLED if status == STATUS_CANCELLED else (
            STATUS_REFUSED if status == STATUS_REFUSED else STATUS_FAILED)
        for f in t.get("files", []):
            if f.get("status") != "已完成":
                self.tasks.set_file(task_id, f["file_id"], status=file_status)
        self.tasks.update(task_id, status=status, message=message)
        self._record_sent(task_id)
        self._emit_terminal(task_id)

    def _emit_terminal(self, task_id: str):
        """V4.9.4：任务终态显式推事件，对话框/记录页同步收口。"""
        t = self.tasks.get(task_id)
        if t:
            self.tasks.event_queue.put({"type": "task_terminal", "task_id": task_id,
                                        "status": t.get("status", "")})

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

    @staticmethod
    def _drop_conn(conn_holder):
        if conn_holder is not None:
            conn = conn_holder.pop("conn", None)
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def _send_one(self, task, f, speed_win):
        ok, reason, _transient = self._send_one_ex(task, f, speed_win)
        return ok, reason

    def _send_one_ex(self, task, f, speed_win, conn_holder=None):
        """V4.9.7：返回 (ok, reason, transient)——瞬态网络错误由
        _send_one_retry 自动重试续传（STATUS_RECONNECT 语义落地）。"""
        task_id = task["task_id"]
        path = Path(f["path"])
        if not path.is_file():
            return False, "本地文件不存在或已被删除", False
        # 发送前校验源文件未变，变更/删除则拒绝续发
        # V4.9.4 速度：准备阶段已算过 sha256，这里不再对整个文件重算（1.2GB 多读两遍）；
        # 改为"大小 + 修改时间 + 文件名"三重比对，任一变化才回退到全量摘要校验。
        try:
            st_ = path.stat()
            cur_size = st_.st_size
            if cur_size != f["size"]:
                return False, "源文件大小已变化，已取消发送", False
            if f.get("src_mtime") and abs(float(f["src_mtime"]) - st_.st_mtime) < 0.01:
                pass   # 未修改，沿用准备阶段摘要
            elif sha256_file(path) != f["sha256"]:
                return False, "源文件内容已变更，已取消发送", False
        except Exception as e:
            return False, f"源文件校验失败：{e}", False

        resume_offset = self._negotiate_resume(task, f)
        if resume_offset > f["size"]:
            resume_offset = 0
        # V4.9.5：不再无条件 set()——传输开始前/文件间隙点的"暂停"必须保留
        pause_ev = self._pause.get(task_id)
        if pause_ev is None:
            pause_ev = threading.Event()
            pause_ev.set()
            self._pause[task_id] = pause_ev
        conn = None
        if conn_holder is not None:
            conn = conn_holder.get("conn")   # V4.9.7：同任务多文件复用 keep-alive
        try:
            if conn is None:
                conn = http.client.HTTPConnection(
                    task["target_ip"], task["target_port"], timeout=60)
                # V4.9.4 速度：TCP_NODELAY 关 Nagle（2MiB 块本身就是大包，Nagle 只增加延迟），
                # 发送缓冲提到 4MiB 减少阻塞等待
                try:
                    conn.connect()
                    sock = conn.sock
                    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    try:
                        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 * 1024 * 1024)
                    except OSError:
                        pass
                except Exception:
                    pass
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
            # V4.9.7：文件可携带文字备注（随传输头送达，接收台账/记录页显示）；
            # 按感知簇截断，避免把 emoji/ZWJ 序列切出孤立代理对
            note = str(task.get("note", "") or task.get("message", "") or "").strip()
            if note:
                note = "".join(split_graphemes(note)[:200])
                headers["X-Note"] = urllib.parse.quote(note)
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
            last_push = 0.0
            with open(path, "rb") as fp:
                if resume_offset > 0:
                    fp.seek(resume_offset)
                while sent < remaining:
                    if not pause_ev.is_set():
                        self.tasks.update(task_id, status=STATUS_PAUSED)
                        # V4.13.2：声明暂停并每 30 秒续期，接收端据此跳过 120s
                        # 读超时判死，暂停再久也不会被踢下线。
                        self._notify_pause(task, True)
                        last_hb = time.monotonic()
                        # V4.9.5：带超时轮询，暂停中也能响应取消（双保险）
                        while not pause_ev.wait(0.5):
                            if self._is_cancelled(task_id):
                                self._notify_pause(task, False)
                                self._drop_conn(conn_holder)
                                return False, "已取消", False
                            if time.monotonic() - last_hb >= PAUSE_NOTIFY_INTERVAL:
                                last_hb = time.monotonic()
                                self._notify_pause(task, True)
                        self._notify_pause(task, False)
                        self.tasks.update(task_id, status="传输中")
                    if self._is_cancelled(task_id):
                        # V4.9.7：取消路径显式关闭连接（不再积压半开 socket）
                        self._drop_conn(conn_holder)
                        return False, "已取消", False
                    chunk = fp.read(min(CHUNK_SIZE, remaining - sent))
                    if not chunk:
                        break
                    conn.send(chunk)
                    sent += len(chunk)
                    done = resume_offset + sent
                    speed_win.append((time.time(), done))
                    speed = 0.0
                    if len(speed_win) >= 2:
                        _t0, b0 = speed_win[0]
                        t1, b1 = speed_win[-1]
                        dt = t1 - _t0
                        if dt > 0:
                            speed = (b1 - b0) / dt
                    eta = (f["size"] - done) / speed if speed > 0 else None
                    # V4.9.7：进度字段一律走持锁 set_file（250ms 节流）——
                    # 彻底移除 worker 对 f 的无锁直写（持久化竞态根因）
                    now_t = time.monotonic()
                    if now_t - last_push >= 0.25 or done >= f["size"]:
                        last_push = now_t
                        self.tasks.set_file(task_id, f["file_id"], done_bytes=done,
                                            speed=speed, eta=eta)
                        self.ctx.event_queue.put({
                            "type": "progress", "task_id": task_id,
                            "file_id": f["file_id"], "done_bytes": done,
                            "total_bytes": f["size"], "t": time.time()})
            resp = conn.getresponse()
            raw = resp.read().decode("utf-8", "ignore")
            # V4.9.8：keep-alive 真生效——服务端对 /upload 成功响应保持连接，
            # will_close=False 时把【打开的】连接存回 holder（4.9.7 误存已关闭连接）
            if not resp.will_close and conn_holder is not None:
                conn_holder["conn"] = conn
            else:
                try:
                    conn.close()
                except Exception:
                    pass
                if conn_holder is not None:
                    conn_holder["conn"] = None
            try:
                result = json.loads(raw)
            except Exception:
                result = {"ok": False, "msg": raw}
            if resp.status == 200 and result.get("ok"):
                return True, "ok", False
            # V4.9.5：条件模式超限哨兵，worker 据此转申请流程
            if result.get("code") == "NEED_CONFIRM":
                return False, "NEED_CONFIRM", False
            return False, result.get("msg", f"HTTP {resp.status}"), False
        except Exception as e:
            self._drop_conn(conn_holder)
            # V4.9.4：对话里给用户看的是可读原因，不裸露 WinError/套接字错误码
            reason = friendly_send_error(e)
            s = str(e).lower()
            transient = isinstance(e, (socket.timeout, TimeoutError, ConnectionError,
                                       ConnectionResetError, BrokenPipeError)) or any(
                m in s for m in ("timed out", "timeout", "10054", "10060", "10053",
                                 "connection reset", "broken pipe",
                                 "connection aborted", "远程主机强迫关闭"))
            return False, reason, transient

    def _send_one_retry(self, task, f, speed_win, conn_holder):
        """V4.9.7 稳定性双星：瞬态网络错误（WiFi 抖动/半开连接）自动重试，
        接收端已有 .part 偏移，重发经 X-Resume 断点续传；取消随时中断。
        V4.9.8：成功即恢复「传输中」（4.9.7 卡在「等待重连」的显示失真修复）。"""
        reason = ""
        for attempt in range(3):
            ok, reason, transient = self._send_one_ex(task, f, speed_win, conn_holder)
            if ok:
                self.tasks.update(task["task_id"], status="传输中")
                return True, "ok"
            if not transient or attempt == 2:
                return False, reason
            if self._is_cancelled(task["task_id"]):
                return False, "已取消"
            self.tasks.update(task["task_id"], status=STATUS_RECONNECT)
            delay = 1.0 * (2 ** attempt)
            deadline = time.monotonic() + delay
            while time.monotonic() < deadline:
                if self._is_cancelled(task["task_id"]):
                    self._drop_conn(conn_holder)
                    return False, "已取消"
                time.sleep(0.2)
        return False, reason

    _FILE_STATUS_TO_RECORD = {"已完成": "已送达", STATUS_FAILED: "发送失败",
                              STATUS_CANCELLED: "已取消", STATUS_REFUSED: "已拒绝"}

    def _record_sent(self, task_id: str, only_status=None, skip: set = ()):
        """V4.9.4：写发送台账（幂等，按 file_id 去重）。
        - 每个文件完成即落一条（不再等整包成功），失败/取消也落一条带状态；
        - 从 TaskManager 实时读取，不依赖 worker 持有的快照。"""
        task = self.tasks.get(task_id)
        if not task:
            return
        # V4.9.5：路径锁内读-改-写，多发送 worker 并发完成不再互相覆盖丢记录
        with _path_lock(SENT_RECORDS_PATH):
            records = load_json(SENT_RECORDS_PATH, [])
            existing = {r.get("id") for r in records}
            now = now_str()
            n = 0
            for f in task.get("files", []):
                fid = f.get("file_id")
                if not fid or fid in existing or fid in skip:
                    continue
                st = f.get("status")
                rec_status = self._FILE_STATUS_TO_RECORD.get(st)
                if rec_status is None:
                    continue
                if only_status is not None and st != only_status:
                    continue
                records.append({
                    "id": fid, "name": f.get("name", ""),
                    "target_name": task.get("target_name", ""),
                    "target_id": task.get("target_id", ""),   # V4.9.7：peer 过滤按 id
                    "target_ip": task.get("target_ip", ""),
                    "target_port": task.get("target_port", 0),
                    "time": now, "size": f.get("size", 0),
                    "status": rec_status, "sender_id": self.ctx.cfg["device_id"],
                    "task_id": task_id,
                    "note": str(task.get("note", "") or "")[:200],   # V4.9.6
                    "fail_reason": task.get("message", "") if st == STATUS_FAILED else "",
                })
                existing.add(fid)
                n += 1
            if n:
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


def save_messages(data: dict, path: Path | None = None):
    return save_json_atomic(path or MESSAGES_PATH, data)


class MessageManager:
    """消息持久化、离线 outbox 与独立调度线程；与文件传输 worker 隔离。"""

    def __init__(self, app, path: Path | None = None):
        self.app = app
        self.cfg = app.cfg
        self.path = path or MESSAGES_PATH  # V4.8.2：多实例（测试/多账户）可各自独立落盘
        self.store = load_messages()
        self.lock = threading.Lock()
        self._stop = threading.Event()
        threading.Thread(target=self._dispatch_loop, daemon=True).start()

    # ---------- 基础存取 ----------
    def _persist(self):
        return save_messages(self.store, self.path)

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
        # V4.9.5：已撤回消息永不投递（双保险，recall 已移出 outbox）
        if m and m.get("recalled"):
            with self.lock:
                if message_id in self.store.get("outbox", []):
                    self.store["outbox"].remove(message_id)
                    self._persist()
            return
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
            # V4.9.5：网页设备走统一路由（inbox / 网关中继），
            # 旧实现只查原生 discovery，对话发文字给手机永远卡 sending
            route = self.app.resolve_route(m["to_id"]) \
                if hasattr(self.app, "resolve_route") else None
            if route and route.get("kind") == "web" and route.get("online"):
                self._deliver_web(message_id, m, route)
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

    def _deliver_web(self, message_id: str, m: dict, route: dict):
        """V4.9.5：文字消息投递到网页设备（本网关 inbox / 跨网关中继）。"""
        msg = {"message_id": message_id, "from_id": self.cfg["device_id"],
               "from_name": self.app.host_name, "text": m["text"], "ts": m["ts"]}
        ok = False
        try:
            if route.get("gateway_id") == self.cfg["device_id"]:
                ok = self.app.mobile.push_message(route["sid"], dict(msg))
            else:
                fed = getattr(self.app, "federation", None)
                gw_peer = self.app.discovery.get_peer(route["gateway_id"])
                if fed is not None and gw_peer:
                    st, res = fed._post(
                        route["gateway_id"], gw_peer, "/api/gw/message",
                        json.dumps({"target_device_id": m["to_id"],
                                    "msg": msg}).encode())
                    ok = st == 200 and bool(res.get("ok"))
        except Exception as error:
            network_tools.log.warning("web message %s -> %s failed: %s",
                                      message_id, m["to_id"], error)
        if ok:
            self._update_status(message_id, "sent")
            self._remove_outbox(message_id)
        else:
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
            if m.get("kind") == "file" and m.get("direction") == "out":
                # V4.9.4：文件消息的 status 承载传输状态，已读回执单独存 receipt，互不覆盖
                if m.get("receipt") != "read":
                    m["receipt"] = status
            elif "targets" in m:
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
        """撤回本人发送的消息。本地标记 + 推送对方同步撤回（V4.8.2 补齐双向同步）。
        返回 (ok, code, msg)；msg 中附带对方是否在线的信息供 UI 提示。

        V4.9.5：
        - 撤回即移出 outbox 并置终态——离线撤回的消息不再在对方上线后照常投递；
        - 群消息（targets 字典）按成员逐一推送撤回（旧实现 targets={None:mid} 直接落空）；
        - _send_recall 改同步短超时，"已同步"计数反映真实 POST 结果。"""
        with self.lock:
            conv, m = self.find_message(message_id)
            if not m:
                return False, "BAD_REQUEST", "消息不存在"
            if m.get("from_id") != from_id:
                return False, "UNTRUSTED", "只能撤回本人发送的消息"
            if time.time() - float(m.get("ts", 0)) > MSG_RECALL_WINDOW:
                return False, "HASH_RECALL_WINDOW", "撤回超时（超过 2 分钟）"
            m["recalled"] = True
            targets: dict = {}
            if "targets" in m:
                # 群消息：所有成员共用同一 message_id
                for pid in m["targets"]:
                    m["targets"][pid] = "recalled"
                    targets[pid] = message_id
            else:
                m["status"] = "recalled"
                if m.get("to_id"):
                    targets[m["to_id"]] = message_id
            # 群发 batch：其它目标会话里的副本一并标记并收集各自 message_id
            batch = m.get("batch_id")
            if batch:
                for c in self.store.get("conversations", {}).values():
                    for x in c.get("messages", []):
                        if x.get("batch_id") == batch and x.get("from_id") == from_id:
                            x["recalled"] = True
                            x["status"] = "recalled"
                            if x.get("to_id"):
                                targets[x["to_id"]] = x.get("message_id")
            # 移出 outbox，终止一切后续投递
            for mid_ in {message_id, *targets.values()}:
                if mid_ in self.store.get("outbox", []):
                    self.store["outbox"].remove(mid_)
            self._persist()
        self.app.event_queue.put({
            "type": "message_recalled", "message_id": message_id})
        # 通知各接收端同步撤回（各自 message_id）；离线目标静默跳过
        delivered = 0
        for pid, mid_ in targets.items():
            if self._send_recall(pid, mid_, from_id):
                delivered += 1
        if not targets:
            return True, "OK", "已撤回"
        if delivered == 0:
            return True, "OK_OFFLINE", "已撤回（对方不在线，消息不会再投递）"
        if delivered < len(targets):
            return True, "OK_PARTIAL", f"已撤回（{delivered}/{len(targets)} 位已同步）"
        return True, "OK", "已撤回"

    def delete_message(self, message_id: str, from_id: str = "") -> bool:
        """V4.9.3 本地删除一条消息记录（仅本机，不同步对端，不删文件）。"""
        with self.lock:
            for c in self.store.get("conversations", {}).values():
                msgs = c.get("messages", [])
                for i, m in enumerate(msgs):
                    if m.get("message_id") == message_id:
                        msgs.pop(i)
                        self._persist()
                        return True
        return False

    def delete_messages(self, ids) -> int:
        ids = set(ids)
        with self.lock:
            n = 0
            for c in self.store.get("conversations", {}).values():
                msgs = c.get("messages", [])
                keep = [m for m in msgs if m.get("message_id") not in ids]
                n += len(msgs) - len(keep)
                c["messages"] = keep
            if n:
                self._persist()
        return n

    def _send_recall(self, peer_id: str, message_id: str, from_id: str) -> bool:
        """向对端推送消息撤回。V4.9.5：同步短超时，返回真实 POST 结果
        （旧实现异步发射即返回 True，"已同步"提示是假的）。"""
        peer = self.app.discovery.get_peer(peer_id) if self.app.discovery else None
        if not peer:
            return False
        try:
            status, result = http_post_json(
                peer["ip"], peer["port"], "/api/message/recall",
                {"message_id": message_id, "from_id": from_id}, timeout=3)
            return status == 200 and bool(result.get("ok"))
        except Exception as error:
            network_tools.log.warning("recall %s -> %s failed: %s",
                                      message_id, peer.get("ip"), error)
            return False

    def mark_read(self, peer_id: str):
        # V4.9.8：落盘与回执移出锁——旧实现持锁内全量 JSON 写盘，
        # 多会话未读时切入消息页签是 UI 线程连续多次全局停顿
        receipts = []
        with self.lock:
            conv = self.store.get("conversations", {}).get(peer_id)
            if not conv:
                return
            conv["unread"] = 0
            # 向对方回送已读回执（逐条）
            for m in conv.get("messages", []):
                # V4.9.5：文件消息不参与已读改写——接收中文件被标 read 会让
                # 气泡提前显示"完成"，且 received 事件按状态回填路径永远落空
                if m.get("kind") == "file":
                    continue
                if m.get("direction") == "in" and m.get("status") != "read":
                    m["status"] = "read"
                    if m.get("from_id"):   # V4.9.3 自查：缺 from_id 的旧/损坏消息不再让打开会话崩溃
                        receipts.append((m["from_id"], m["message_id"]))
        for from_id, message_id in receipts:
            self._send_receipt(from_id, message_id, "read")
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



# ----------------------------------------------------------------------------
# 以下为启动 / 迁移 / IPC 辅助（V4.8.0 自 lan_drop.py 尾部剥离，已去 Tk）
# ----------------------------------------------------------------------------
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



def _set_aumid() -> None:
    """创建窗口前设置稳定、跨版本一致的 AppUserModelID（规范第 15 节）。"""
    if sys.platform == "win32" and single_instance is not None:
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                single_instance.AUMID)
        except Exception:
            pass


def _startup_blocked(message: str):
    """V4.8.0：无 GUI 依赖，改为抛出 StartupBlocked 由 UI 层弹窗后退出。"""
    raise StartupBlocked(message)


class StartupBlocked(RuntimeError):
    """启动被阻断（单实例冲突 / 数据目录异常等），message 供 UI 层展示。"""


def migrate_legacy_if_needed(legacy_dirs, pick_dir=None):
    """旧版数据迁移。多个候选目录且未指定 --migrate-from 时，调用 pick_dir(candidates)
    让 UI 层弹目录选择；pick_dir 为 None 则抛 LegacyAmbiguous。"""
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
            if pick_dir is None:
                raise LegacyAmbiguous(candidates)
            chosen = pick_dir(candidates)
            if not chosen:
                raise ValueError("已取消数据迁移")
            source = Path(chosen)
            if not user_data.has_data(source):
                raise ValueError("所选目录没有旧版数据")
    if source is not None:
        count = user_data.import_legacy(source, destination)
        _trace(f"legacy migration copied {count} files")


class LegacyAmbiguous(RuntimeError):
    def __init__(self, candidates):
        super().__init__("存在多个旧版数据目录，需要用户选择")
        self.candidates = list(candidates)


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
    """V4.9.5：读取并校验应答——端口被陌生进程占用时不再"连上即算唤起成功"。"""
    try:
        with socket.create_connection(("127.0.0.1", _IPC_PORT), timeout=1.5) as sock:
            sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
            sock.settimeout(1.5)
            raw = sock.recv(4096).decode("utf-8", "ignore")
        res = json.loads(raw)
        return bool(res.get("ok")) and str(res.get("version", "")) == APP_VERSION
    except Exception:
        return False


# 注：IPC 服务端由 Qt 层（qt_ui.start_ipc_server）实现，通过 Signal 投递到主线程。



