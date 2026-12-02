# -*- coding: utf-8 -*-
"""
system_info.py — JDrop（原局域网传输助手）V4.7.2 本机信息与网络诊断

依据开发规范第 5A.5 节与 docs/模块接口契约.md 第 5 节实现：
- 计算机名 / 系统版本架构 / CPU / 内存 / 运行时长；磁盘余量；网卡列表
  （标注 VPN / 虚拟网卡）；默认网卡；ARP 邻居；防火墙状态；脱敏诊断。
- 仅使用系统公开接口、无需管理员；读不到的字段填「未知」，任何路径都不崩溃。
- 不收集序列号、登录用户名、凭据；不广播硬件详情、MAC、完整目录或网关。
- Windows 实现优先注册表 / ctypes / ipconfig 等本机命令，禁止外网调用。

版本：V4.2.1
署名：小囧同学
"""

from __future__ import annotations

import ctypes
import platform
import shutil
import socket
import subprocess
import sys
if sys.platform == "win32":
    import winreg
from typing import Optional

UNKNOWN = "未知"

# 虚拟网卡关键字（描述 / 名称小写命中）
_VIRTUAL_KEYWORDS = (
    "virtual", "vmware", "virtualbox", "hyper-v", "hyperv", "veth",
    "wsl", "docker", "tap", "tun", "loopback", "vpn", "pptp", "l2tp",
    "wireguard", "forticlient", "anyconnect", "globalprotect", "zerotier",
    "miniport", "kernel debug", "bluetooth", "wi-fi direct", "wifidirect",
)

# 敏感字段：脱敏诊断中一律剔除
_SENSITIVE_KEYS = (
    "mac", "serial", "username", "user", "password", "passwd", "key",
    "token", "secret", "credential", "gateway", "mac_address",
)


# ---------------------------------------------------------------------------
# 通用容错辅助
# ---------------------------------------------------------------------------

def _safe_registry_value(root, path: str, name: str):
    try:
        with winreg.OpenKey(root, path) as key:
            value, _ = winreg.QueryValueEx(key, name)
            return value
    except OSError:
        return None


def _is_windows() -> bool:
    return sys.platform == "win32"


# ---------------------------------------------------------------------------
# 本机基础信息
# ---------------------------------------------------------------------------

def computer_info() -> dict:
    """
    本机基础信息。读不到的字段填「未知」，永不抛异常。

    键：hostname, os_name, os_version, arch, cpu_model, memory_total,
    uptime_seconds。memory_total / uptime_seconds 失败时为「未知」。
    """
    info: dict[str, object] = {
        "hostname": UNKNOWN,
        "os_name": UNKNOWN,
        "os_version": UNKNOWN,
        "arch": UNKNOWN,
        "cpu_model": UNKNOWN,
        "memory_total": UNKNOWN,
        "uptime_seconds": UNKNOWN,
    }

    # 计算机名
    try:
        info["hostname"] = socket.gethostname() or UNKNOWN
    except OSError:
        pass

    # 系统版本 / 架构
    try:
        info["os_name"] = platform.system() or UNKNOWN
        release = platform.release()
        version = platform.version()
        info["os_version"] = f"{release} ({version})" if release else UNKNOWN
        info["arch"] = platform.machine() or UNKNOWN
    except Exception:
        pass

    if sys.platform == "darwin":
        info.update(os_name="macOS", os_version=platform.mac_ver()[0], cpu_model=platform.machine())
        for field, key in (("cpu_model","machdep.cpu.brand_string"), ("memory_total","hw.memsize")):
            try:
                value = subprocess.check_output(["/usr/sbin/sysctl", "-n", key], text=True, timeout=2).strip()
                if value:
                    info[field] = int(value) if field == "memory_total" else value
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
        return info

    # 注册表补充：Windows 产品名 / 显示版本
    try:
        product = _safe_registry_value(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "ProductName")
        display = _safe_registry_value(
            winreg.HKEY_LOCAL_MACHINE,
            r"SOFTWARE\Microsoft\Windows NT\CurrentVersion", "DisplayVersion")
        if product:
            info["os_name"] = str(product)
        if display:
            info["os_version"] = str(display)
    except Exception:
        pass

    # CPU 型号
    try:
        cpu = _safe_registry_value(
            winreg.HKEY_LOCAL_MACHINE,
            r"HARDWARE\DESCRIPTION\System\CentralProcessor\0",
            "ProcessorNameString")
        if cpu:
            info["cpu_model"] = str(cpu).strip()
    except Exception:
        pass

    # 物理内存总量（字节）
    try:
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]
        stat = MEMORYSTATUSEX()
        stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
            info["memory_total"] = int(stat.ullTotalPhys)
    except Exception:
        pass

    # 运行时长（秒）
    try:
        # V4.9.5：显式 restype——ctypes 默认 c_int 把 ULONGLONG 截断为
        # 有符号 32 位，机器连续运行约 24.8 天后显示负数
        _gtc = ctypes.windll.kernel32.GetTickCount64
        _gtc.restype = ctypes.c_ulonglong
        info["uptime_seconds"] = int(_gtc() / 1000)
    except Exception:
        pass

    return info


def disk_free_bytes(path) -> int:
    """
    指定路径所在磁盘的剩余字节数；路径不可读 / 不存在时返回 -1，不抛异常。
    """
    try:
        usage = shutil.disk_usage(str(path))
        return int(usage.free)
    except (OSError, ValueError, TypeError):
        return -1


# ---------------------------------------------------------------------------
# 网卡列表
# ---------------------------------------------------------------------------

def _classify_adapter(description: str, name: str, if_type: int) -> tuple[bool, bool]:
    """返回 (is_virtual, is_vpn)。"""
    haystack = f"{description} {name}".lower()
    is_virtual = any(k in haystack for k in _VIRTUAL_KEYWORDS)
    is_vpn = if_type == 131 or any(
        k in haystack for k in ("vpn", "pptp", "l2tp", "wireguard",
                                 "forticlient", "anyconnect", "globalprotect"))
    if if_type == 24:  # loopback
        is_virtual = True
    return is_virtual, is_vpn


def _registry_multi(key, name: str) -> list[str]:
    """读取 REG_MULTI_SZ，失败返回空列表。"""
    try:
        value, _ = winreg.QueryValueEx(key, name)
        if isinstance(value, str):
            return [value]
        return [str(v) for v in value if v]
    except OSError:
        return []


def _tcpip_address(guid: str) -> tuple[str, str]:
    """从 Tcpip 接口注册表读取 IPv4 与子网掩码；DHCP 字段兜底。"""
    path = (r"SYSTEM\CurrentControlSet\Services\Tcpip\Parameters"
            r"\Interfaces\\" + guid)
    ipv4, mask = UNKNOWN, UNKNOWN
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as key:
            ips = _registry_multi(key, "IPAddress")
            masks = _registry_multi(key, "SubnetMask")
            ips = [ip for ip in ips if ip and ip != "0.0.0.0"]
            if ips:
                ipv4 = ips[0]
                if masks:
                    mask = masks[0]
            if ipv4 == UNKNOWN:
                dhcp_ips = _registry_multi(key, "DhcpIPAddress")
                dhcp_masks = _registry_multi(key, "DhcpSubnetMask")
                dhcp_ips = [ip for ip in dhcp_ips if ip and ip != "0.0.0.0"]
                if dhcp_ips:
                    ipv4 = dhcp_ips[0]
                    if dhcp_masks:
                        mask = dhcp_masks[0]
    except OSError:
        pass
    return ipv4, mask


def adapters() -> list[dict]:
    """
    网卡列表。每条键：name, ipv4, ipv6, mask, prefix, is_virtual, is_vpn,
    link_type, link_speed。读不到的字段填「未知」；无可用网卡返回空列表。

    通过注册表枚举网络适配器（无需管理员、无 ctypes 指针布局风险）；
    IPv6 与链路速率在系统未提供时填「未知」。
    """
    result: list[dict] = []
    if not _is_windows():
        return result

    class_path = (r"SYSTEM\CurrentControlSet\Control\Class"
                  r"\{4D36E972-E325-11CE-BFC1-08002BE10318}")
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, class_path) as root:
            index = 0
            while True:
                try:
                    subname = winreg.EnumKey(root, index)
                    index += 1
                except OSError:
                    break
                if not subname.isdigit():
                    continue
                try:
                    with winreg.OpenKey(root, subname) as key:
                        desc = ""
                        try:
                            desc, _ = winreg.QueryValueEx(key, "DriverDesc")
                        except OSError:
                            desc = ""
                        guid = ""
                        try:
                            guid, _ = winreg.QueryValueEx(key, "NetCfgInstanceId")
                        except OSError:
                            guid = ""
                        if not guid:
                            continue
                        ipv4, mask = _tcpip_address(str(guid))
                        desc = str(desc or "")
                        is_virtual, is_vpn = _classify_adapter(desc, str(guid), 0)
                        link_type = "无线" if any(
                            k in desc.lower() for k in ("wi-fi", "wireless", "无线", "wlan")
                        ) else ("有线" if any(
                            k in desc.lower() for k in
                            ("ethernet", "eth", "realtek", "intel", "网卡", "以太网")
                        ) else UNKNOWN)
                        result.append({
                            "name": desc or str(guid),
                            "description": desc or UNKNOWN,
                            "ipv4": ipv4,
                            "ipv6": UNKNOWN,
                            "mask": mask,
                            "prefix": UNKNOWN,
                            "is_virtual": bool(is_virtual),
                            "is_vpn": bool(is_vpn),
                            "link_type": link_type,
                            "link_speed": UNKNOWN,
                        })
                except OSError:
                    continue
    except OSError:
        return result

    return result


def default_adapter() -> Optional[dict]:
    """
    默认网卡：优先非虚拟、非 VPN、带 IPv4 的网卡；无符合项时返回 None。
    """
    candidates = adapters()
    for item in candidates:
        if (not item["is_virtual"] and not item["is_vpn"]
                and item["ipv4"] != UNKNOWN):
            return item
    for item in candidates:
        if item["ipv4"] != UNKNOWN:
            return item
    return None


# ---------------------------------------------------------------------------
# ARP 邻居
# ---------------------------------------------------------------------------

def arp_neighbors() -> list[dict]:
    """
    读取本机 ARP 邻居表（``arp -a``）。每条键：ip, name(可空), source。
    命令不可用或解析失败返回空列表，不抛异常。
    """
    neighbors: list[dict] = []
    if not _is_windows():
        return neighbors
    try:
        proc = subprocess.run(
            ["arp", "-a"], capture_output=True, text=True,
            encoding="mbcs", errors="ignore", timeout=5)
        if proc.returncode != 0:
            return neighbors
        for line in proc.stdout.splitlines():
            parts = line.split()
            if len(parts) >= 2 and "." in parts[0]:
                ip = parts[0]
                # 第二列为物理地址（aa-bb-...），主机名留空，避免反向解析拖慢
                neighbors.append({"ip": ip, "name": "", "source": "arp -a"})
    except (OSError, subprocess.SubprocessError):
        return neighbors
    return neighbors


# ---------------------------------------------------------------------------
# 防火墙状态
# ---------------------------------------------------------------------------

def firewall_status() -> dict:
    """
    读取三档防火墙（域 / 专用 / 公用）启用状态。读不到填「未知」。
    """
    result = {"domain": UNKNOWN, "private": UNKNOWN, "public": UNKNOWN}
    if not _is_windows():
        return result
    profiles = {
        "domain": r"SYSTEM\CurrentControlSet\Services\SharedAccess"
                  r"\Parameters\FirewallPolicy\DomainProfile",
        "private": r"SYSTEM\CurrentControlSet\Services\SharedAccess"
                   r"\Parameters\FirewallPolicy\StandardProfile",
        "public": r"SYSTEM\CurrentControlSet\Services\SharedAccess"
                  r"\Parameters\FirewallPolicy\PublicProfile",
    }
    for key, path in profiles.items():
        value = _safe_registry_value(winreg.HKEY_LOCAL_MACHINE, path, "EnableFirewall")
        if value is None:
            continue
        try:
            result[key] = "开启" if int(value) == 1 else "关闭"
        except (TypeError, ValueError):
            result[key] = UNKNOWN
    return result


# ---------------------------------------------------------------------------
# 脱敏诊断
# ---------------------------------------------------------------------------

def _redact(value):
    if isinstance(value, dict):
        return {k: _redact(v) for k, v in value.items()
                if not any(s in str(k).lower() for s in _SENSITIVE_KEYS)}
    if isinstance(value, list):
        return [_redact(v) for v in value]
    return value


def sanitized_diagnostics(extra: Optional[dict] = None) -> str:
    """
    生成脱敏诊断文本：不含密钥、序列号、MAC、登录用户名、完整 IP / 网关。
    ``extra`` 中的敏感键自动剔除；任何异常回退为最小诊断串，不崩溃。
    """
    try:
        base = computer_info()
        # 诊断只保留非硬件详情字段
        kept = {
            "hostname": base.get("hostname", UNKNOWN),
            "os_name": base.get("os_name", UNKNOWN),
            "os_version": base.get("os_version", UNKNOWN),
            "arch": base.get("arch", UNKNOWN),
            "cpu_model": base.get("cpu_model", UNKNOWN),
            "memory_total": base.get("memory_total", UNKNOWN),
            "uptime_seconds": base.get("uptime_seconds", UNKNOWN),
        }
        net = default_adapter()
        if net:
            kept["adapter"] = {
                "name": net.get("name", UNKNOWN),
                "link_type": net.get("link_type", UNKNOWN),
                "link_speed": net.get("link_speed", UNKNOWN),
                "is_virtual": net.get("is_virtual", False),
                "is_vpn": net.get("is_vpn", False),
            }
        kept["firewall"] = firewall_status()

        merged: dict = {}
        if isinstance(extra, dict):
            merged.update(extra)
        merged = _redact(merged)
        kept["extra"] = merged

        lines = ["JDrop（原局域网传输助手）诊断报告（小囧同学）"]
        for k, v in kept.items():
            lines.append(f"{k}: {v}")
        return "\n".join(lines)
    except Exception:
        return "JDrop 诊断：本机信息读取失败。"
