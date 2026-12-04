"""Windows interface and local network diagnostics; no system policy mutations."""
import ipaddress
import json
import logging
import os
import subprocess
import sys
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path

log = logging.getLogger("landrop.discovery")


def init_log(directory):
    if log.handlers:
        return
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(directory / "network.log", maxBytes=512_000,
                                  backupCount=2, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False


def powershell(script, timeout=7):
    if os.name != "nt":
        raise OSError("当前系统无法读取 Windows 网络信息")
    executable = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    result = subprocess.run(
        [str(executable), "-NoProfile", "-NonInteractive", "-Command",
         "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; " + script],
        capture_output=True, encoding="utf-8", errors="replace", timeout=timeout,
        creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        raise OSError("Windows 网络查询失败")
    return result.stdout


def broadcast_interfaces(records, include_virtual=False):
    interfaces = []
    for row in records:
        alias = str(row.get("Alias") or "")
        virtual = any(word in alias.lower() for word in ("loopback", "vethernet", "docker", "wsl", "vpn", "tunnel", "virtual"))
        try:
            address = ipaddress.IPv4Interface(f"{row['IP']}/{row['Prefix']}")
        except (KeyError, ValueError):
            continue
        if (address.ip.is_loopback or address.ip.is_unspecified or address.ip.is_multicast
                or address.ip.is_link_local or address.network.prefixlen >= 31
                or (virtual and not include_virtual)):
            continue
        interfaces.append(dict(row, Broadcast=str(address.network.broadcast_address)))
    return interfaces


def mac_interfaces(output, include_virtual=False):
    rows = []
    alias = None
    for line in output.splitlines():
        if line and not line[0].isspace():
            alias = line.split(":", 1)[0] if "UP" in line.partition("<")[2].partition(">")[0].split(",") else None
            if alias and alias.startswith(("utun", "awdl", "llw", "gif", "stf", "vmenet", "vmnet", "bridge")) and not include_virtual:
                alias = None
        elif alias:
            match = re.search(r"\binet (\S+) netmask (0x[0-9a-fA-F]+|[0-9.]+) broadcast ", line)
            if match:
                address, mask = match.groups()
                mask = str(ipaddress.IPv4Address(int(mask, 16))) if mask.startswith("0x") else mask
                rows.append({"IP":address, "Prefix":ipaddress.IPv4Network("0.0.0.0/"+mask).prefixlen,
                             "Alias":alias, "Profile":alias})
    return broadcast_interfaces(rows, include_virtual)


def query_interfaces(include_virtual=False):
    if sys.platform == "darwin":
        result = subprocess.run(["/sbin/ifconfig", "-a"], capture_output=True, text=True, timeout=5, check=True)
        return mac_interfaces(result.stdout, include_virtual)
    result = powershell("""
$ErrorActionPreference = 'Stop'
$profiles = @{}
Get-NetConnectionProfile | ForEach-Object { $profiles[[int]$_.InterfaceIndex] = [string]$_.NetworkCategory }
$gateways = @{}
Get-NetRoute -AddressFamily IPv4 -DestinationPrefix "0.0.0.0/0" | Sort-Object RouteMetric | ForEach-Object {
    $index = [int]$_.InterfaceIndex
    if (-not $gateways.ContainsKey($index)) { $gateways[$index] = $_.NextHop }
}
$active = @{}
Get-NetIPInterface -AddressFamily IPv4 -ConnectionState Connected | ForEach-Object {
    $active[[int]$_.InterfaceIndex] = $true
}
$rows = Get-NetIPAddress -AddressFamily IPv4 -AddressState Preferred | Where-Object {
    $active.ContainsKey([int]$_.InterfaceIndex) -and -not $_.SkipAsSource
} | ForEach-Object {
    $index = [int]$_.InterfaceIndex
    [pscustomobject]@{IP=$_.IPAddress; Prefix=$_.PrefixLength; Alias=$_.InterfaceAlias;
      Index=$index; Profile=$profiles[$index]; Gateway=$gateways[$index]}
}
ConvertTo-Json -Compress -InputObject @($rows | Where-Object { $_ })
""")
    return broadcast_interfaces(json.loads(result or "[]"), include_virtual)


def firewall_summary(executable):
    path = str(Path(executable).resolve()).replace("'", "''")
    script = """
$ErrorActionPreference = 'Stop'
$profiles = Get-NetFirewallProfile | Select-Object Name, Enabled, DefaultInboundAction
$rules = @(Get-NetFirewallApplicationFilter | Where-Object {
    $_.Program -eq '%s'
} | Get-NetFirewallRule | Where-Object { $_.Direction -eq 'Inbound' } |
    Select-Object Enabled, Profile, Action)
ConvertTo-Json -Compress -InputObject @{ Profiles=@($profiles); Rules=@($rules) }
""" % path
    return json.loads(powershell(script) or "{}")


def port_owners(ports, executable_hint=None):
    """V4.10：查询指定端口的占用进程（PID / 进程名）。

    诊断只读；返回 {proto(端口): [{"pid": int, "name": str}, ...]}。
    Windows 走 Get-NetTCPConnection/Get-NetUDPEndpoint；mac 走 lsof。
    第三方占用只报告，不结束进程。"""
    owners = {}
    uniq = sorted({int(p) for p in ports if p})
    if not uniq:
        return owners
    try:
        if sys.platform == "win32":
            port_list = ",".join(str(p) for p in uniq)
            # PowerShell 5.1 的 ConvertTo-Json 不支持整数键哈希表
            # （NonStringKeyInDictionary）——键必须用字符串端口号。
            script = """
$ports = @(%s)
$out = @{}
foreach ($p in $ports) { $out["$p"] = @() }
try {
  Get-NetTCPConnection -ErrorAction SilentlyContinue | Where-Object {
    $_.LocalPort -in $ports -and $_.State -eq 'Listen' } | ForEach-Object {
    $proc = Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue
    $out[[string]$_.LocalPort] += @{ pid = $_.OwningProcess; name = if ($proc) { $proc.ProcessName } else { '?' } } }
  Get-NetUDPEndpoint -ErrorAction SilentlyContinue | Where-Object {
    $_.LocalPort -in $ports } | ForEach-Object {
    $proc = Get-Process -Id $_.OwningProcess -ErrorAction SilentlyContinue
    $out[[string]$_.LocalPort] += @{ pid = $_.OwningProcess; name = if ($proc) { $proc.ProcessName } else { '?' } } }
} catch {}
ConvertTo-Json -Compress -InputObject $out
""" % port_list
            data = json.loads(powershell(script, timeout=12) or "{}")
            if isinstance(data, dict):
                for k, v in data.items():
                    if isinstance(v, list):
                        owners[int(k)] = [{"pid": int(i.get("pid", 0) or 0),
                                           "name": str(i.get("name", "?"))}
                                          for i in v if isinstance(i, dict)]
                    elif isinstance(v, dict):   # 单条目时 PowerShell 不给数组
                        owners[int(k)] = [{"pid": int(v.get("pid", 0) or 0),
                                           "name": str(v.get("name", "?"))}]
        else:
            for p in uniq:
                try:
                    r = subprocess.run(["lsof", "-nP", "-iTCP:%d" % p, "-sTCP:LISTEN"],
                                       capture_output=True, text=True, timeout=5)
                    rows = []
                    for line in (r.stdout or "").splitlines()[1:]:
                        parts = line.split()
                        if len(parts) >= 2:
                            rows.append({"pid": int(parts[1]) if parts[1].isdigit() else 0,
                                         "name": parts[0]})
                    if rows:
                        owners[p] = rows
                except (OSError, subprocess.SubprocessError):
                    pass
    except (ValueError, OSError) as e:
        log.debug("port_owners failed: %s", e)
    return owners


def jdrop_processes(self_exe=None):
    """V4.10：找出所有疑似 JDrop 残留进程（不含当前进程）。

    返回 [{"pid": int, "name": str}...]；残留进程仅提示用户处理，
    绝不自动结束。"""
    out = []
    me = os.getpid()
    try:
        if sys.platform == "win32":
            script = """
Get-Process | Where-Object { $_.ProcessName -match '^(JDrop|JDropLauncher)$' } |
  Select-Object Id, ProcessName | ConvertTo-Json -Compress
"""
            raw = powershell(script, timeout=10)
            data = json.loads(raw or "[]")
            if isinstance(data, dict):
                data = [data]
            for i in data or []:
                pid = int(i.get("Id", 0) or 0)
                if pid and pid != me:
                    out.append({"pid": pid, "name": str(i.get("ProcessName", ""))})
        else:
            r = subprocess.run(["pgrep", "-fl", "JDrop"], capture_output=True,
                               text=True, timeout=5)
            for line in (r.stdout or "").splitlines():
                parts = line.split(None, 1)
                if len(parts) == 2 and parts[0].isdigit() and int(parts[0]) != me:
                    out.append({"pid": int(parts[0]), "name": parts[1][:60]})
    except (ValueError, OSError) as e:
        log.debug("jdrop_processes failed: %s", e)
    return out


def kill_pid(pid: int) -> bool:
    """V4.10.1：结束指定 PID 进程（仅供端口修复调用，调用方须已确认
    该进程是残留 JDrop，且绝不结束当前进程）。返回是否成功。"""
    try:
        if sys.platform == "win32":
            r = subprocess.run(
                ["taskkill", "/PID", str(int(pid)), "/F"],
                capture_output=True, timeout=10,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return r.returncode == 0
        import os as _os
        _os.kill(int(pid), 15)
        return True
    except (ValueError, OSError, subprocess.SubprocessError) as e:
        log.debug("kill_pid(%s) failed: %s", pid, e)
        return False


def port_owner_is_jdrop(name: str) -> bool:
    """进程名是否为 JDrop 家族（残留实例可安全结束）。"""
    n = (name or "").lower()
    return n.startswith("jdrop") or n.startswith("jdroplauncher")
