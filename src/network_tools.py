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
