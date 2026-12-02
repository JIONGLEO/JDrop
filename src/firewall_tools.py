"""V4.6.8（F）：一键防火墙与网络自检辅助。

Windows：经一次 UAC 提权写入入站规则（UDP 发现端口 + TCP 服务端口段 + 程序规则）。
macOS：应用防火墙开启时把本程序加入允许列表（osascript 管理员授权），
       并引导开启「本地网络」权限（macOS 15+ 不能代开，只能跳转系统设置）。
所有写操作均由用户主动触发；提权由系统强制弹窗，程序不绕过。
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"

RULE_PREFIX = "JDrop"


def _ps_executable():
    return str(Path(os.environ.get("SystemRoot", r"C:\Windows"))
               / "System32/WindowsPowerShell/v1.0/powershell.exe")


def windows_network_categories():
    """返回 [(网卡别名, 网络类别)]，用于提示「公用」改「专用」。"""
    if not IS_WINDOWS:
        return []
    try:
        result = subprocess.run(
            [_ps_executable(), "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[System.Text.Encoding]::UTF8; "
             "Get-NetConnectionProfile | Select-Object InterfaceAlias,NetworkCategory "
             "| ConvertTo-Json -Compress"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=8,
            creationflags=subprocess.CREATE_NO_WINDOW)
        rows = json.loads(result.stdout or "[]")
        if isinstance(rows, dict):
            rows = [rows]
        return [(str(r.get("InterfaceAlias", "")), str(r.get("NetworkCategory", "")))
                for r in rows]
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return []


def windows_apply_firewall(executable, udp_port, tcp_start, tcp_count):
    """一次 UAC 提权写入入站规则。返回 (是否成功, 说明)。"""
    if not IS_WINDOWS:
        return False, "仅 Windows 支持该一键修复"
    prog = str(Path(executable).resolve())
    tcp_end = tcp_start + max(1, tcp_count) - 1
    names = [f"{RULE_PREFIX} 发现UDP", f"{RULE_PREFIX} 服务TCP", f"{RULE_PREFIX} 程序"]
    with tempfile.TemporaryDirectory(prefix="jdrop-fw-") as tmp:
        result_path = Path(tmp) / "result.json"
        script_path = Path(tmp) / "apply.ps1"
        deletes = "\n".join(
            f'netsh advfirewall firewall delete rule name="{n}" 2>$null | Out-Null'
            for n in names)
        adds = (
            f'$r1 = netsh advfirewall firewall add rule name="{names[0]}" dir=in action=allow '
            f'protocol=UDP localport={udp_port} profile=any 2>&1; $e1 = $LASTEXITCODE\n'
            f'$r2 = netsh advfirewall firewall add rule name="{names[1]}" dir=in action=allow '
            f'protocol=TCP localport={tcp_start}-{tcp_end} profile=any 2>&1; $e2 = $LASTEXITCODE\n'
            f'$r3 = netsh advfirewall firewall add rule name="{names[2]}" dir=in action=allow '
            f'program="{prog}" profile=any 2>&1; $e3 = $LASTEXITCODE\n'
        )
        script = (
            "$ErrorActionPreference='Continue'\n"
            f"{deletes}\n{adds}"
            # V4.9.5：逐条捕获退出码——旧实现只看最后一条，前两条失败仍报成功
            "$ok = (($e1 -eq 0) -and ($e2 -eq 0) -and ($e3 -eq 0))\n"
            "$text = (@($r1,$r2,$r3) | ForEach-Object { \"$_\" }) -join \"`n\"\n"
            f"@{{ ok=$ok; output=$text }} | ConvertTo-Json -Compress "
            f"| Set-Content -Encoding UTF8 -LiteralPath '{result_path}'\n"
        )
        script_path.write_text(script, encoding="utf-8-sig")
        launch = (
            f"Start-Process powershell -Verb RunAs -Wait -ArgumentList "
            f"'-NoProfile','-ExecutionPolicy','Bypass','-File','{script_path}'"
        )
        try:
            proc = subprocess.run(
                [_ps_executable(), "-NoProfile", "-NonInteractive", "-Command", launch],
                capture_output=True, encoding="utf-8", errors="replace", timeout=120,
                creationflags=subprocess.CREATE_NO_WINDOW)
        except subprocess.TimeoutExpired:
            return False, "提权操作超时"
        if proc.returncode != 0:
            # 用户取消 UAC 时 Start-Process 抛错
            return False, "已取消管理员授权，未修改防火墙"
        try:
            data = json.loads(result_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return False, "未能读取修复结果，请重试"
        if data.get("ok"):
            return True, "已写入入站规则：发现 UDP、服务 TCP 端口段与程序规则"
        return False, "规则写入失败：" + str(data.get("output", ""))[:200]


def mac_firewall_state():
    if not IS_MAC:
        return ""
    try:
        result = subprocess.run(
            ["/usr/libexec/ApplicationFirewall/socketfilterfw", "--getglobalstate"],
            text=True, capture_output=True, timeout=4)
        return result.stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return "无法获取状态"


def mac_app_in_allowlist(app_path):
    if not IS_MAC:
        return False
    try:
        result = subprocess.run(
            ["/usr/libexec/ApplicationFirewall/socketfilterfw", "--listapps"],
            text=True, capture_output=True, timeout=5)
        return str(app_path) in result.stdout
    except (OSError, subprocess.TimeoutExpired):
        return False


def mac_apply_firewall(app_path):
    """把本程序加入 macOS 应用防火墙允许列表（需管理员授权）。返回 (是否成功, 说明)。"""
    if not IS_MAC:
        return False, "仅 macOS 支持该一键修复"
    state = mac_firewall_state()
    if "disabled" in state.lower() or "关闭" in state:
        return True, "应用防火墙当前已关闭，无需额外放行"
    app = str(app_path)
    # 通过 osascript 请求管理员权限执行 socketfilterfw
    cmd = (f'/usr/libexec/ApplicationFirewall/socketfilterfw --add "{app}" ; '
           f'/usr/libexec/ApplicationFirewall/socketfilterfw --unblockapp "{app}"')
    script = f'do shell script "{cmd}" with administrator privileges'
    try:
        proc = subprocess.run(["/usr/bin/osascript", "-e", script],
                              capture_output=True, text=True, timeout=120)
    except subprocess.TimeoutExpired:
        return False, "授权操作超时"
    if proc.returncode != 0:
        return False, "已取消管理员授权，未修改防火墙"
    if mac_app_in_allowlist(app):
        return True, "已把本程序加入应用防火墙允许列表"
    return False, "未能确认加入允许列表，请在系统设置中核对"


def mac_open_local_network_settings():
    """跳转系统设置的「本地网络」隐私页（macOS 15+ 权限不能代开）。"""
    if not IS_MAC:
        return
    url = "x-apple.systempreferences:com.apple.preference.security?Privacy_LocalNetwork"
    try:
        subprocess.run(["/usr/bin/open", url], timeout=5,
                       capture_output=True)
    except (OSError, subprocess.TimeoutExpired):
        pass