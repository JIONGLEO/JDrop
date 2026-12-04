# -*- coding: utf-8 -*-
"""JDropLauncher —— V4.8.3 启动器 / 更新器（纯标准库，独立打包为小 exe）。

两种模式：
1. 无参（快捷方式入口）：若存在待应用更新（pending.json）先应用，再启动 JDrop.exe。
2. --apply <staged_exe> <target_exe> [--restart]：
   等待主程序退出（以目标文件可写为准，最长 90s）→ SHA256 复核（pending.json 记录）
   → 原子覆盖 → 清理 → --restart 时拉起新版。

设计要点：
- 运行中的 exe 在 Windows 上不可写但可改名；这里以「可写」判定进程已退出，
  避免旧进程未退时覆盖失败或新实例被单实例互斥弹回。
- 任何失败弹系统 MessageBox 说明原因，绝不静默丢更新。
- 本模块不 import lan_core / Qt，保证体积与依赖最小。
署名：小囧同学
"""
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

WAIT_EXIT_MAX = 90.0
APPLY_RETRY = 10


def _msg(text: str, title: str = "JDrop 更新", error: bool = False):
    if os.environ.get("JDROP_NO_MSG") == "1":   # 测试钩子：自动化验收不弹模态框
        return
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title,
                                         0x10 if error else 0x40)
    except Exception:
        pass


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            c = f.read(1024 * 1024)
            if not c:
                break
            h.update(c)
    return h.hexdigest()


def _writable(path: Path) -> bool:
    """目标 exe 可写 = 主程序已退出（运行中的镜像拒绝写访问）。"""
    if not path.exists():
        return True
    try:
        with open(path, "r+b"):
            return True
    except PermissionError:
        return False
    except OSError:
        return True


def _launch(target: Path):
    subprocess.Popen([str(target)], cwd=str(target.parent), close_fds=True,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                     | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))


def _exe_version(path: Path) -> tuple:
    """V4.9.5：读取 PE 固定版本资源（4 元组）；失败返回 ()。"""
    if os.name != "nt" or not path.is_file():
        return ()
    try:
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(str(path), None)
        if not size:
            return ()
        buf = ctypes.create_string_buffer(size)
        if not ver.GetFileVersionInfoW(str(path), 0, size, buf):
            return ()
        ptr = ctypes.c_void_p()
        length = ctypes.c_uint()
        if not ver.VerQueryValueW(buf, "\\", ctypes.byref(ptr), ctypes.byref(length)):
            return ()

        class VS_FIXEDFILEINFO(ctypes.Structure):
            _fields_ = [("dwSignature", ctypes.c_uint32),
                        ("dwStrucVersion", ctypes.c_uint32),
                        ("dwFileVersionMS", ctypes.c_uint32),
                        ("dwFileVersionLS", ctypes.c_uint32),
                        ("dwProductVersionMS", ctypes.c_uint32),
                        ("dwProductVersionLS", ctypes.c_uint32),
                        ("dwFileFlagsMask", ctypes.c_uint32),
                        ("dwFileFlags", ctypes.c_uint32),
                        ("dwFileOS", ctypes.c_uint32),
                        ("dwFileType", ctypes.c_uint32),
                        ("dwFileSubtype", ctypes.c_uint32),
                        ("dwFileDateMS", ctypes.c_uint32),
                        ("dwFileDateLS", ctypes.c_uint32)]
        ffi = ctypes.cast(ptr, ctypes.POINTER(VS_FIXEDFILEINFO)).contents
        ms, ls = ffi.dwFileVersionMS, ffi.dwFileVersionLS
        return (ms >> 16, ms & 0xFFFF, ls >> 16, ls & 0xFFFF)
    except Exception:
        return ()


def _stale_update(staged: Path, target: Path) -> bool:
    """V4.9.5：更新包版本不高于当前目标 → 遗留清单，禁止应用。

    场景：旧版应用内更新失败留下 pending.json（指向旧版包），
    用户随后手动安装了更新版；快捷方式补完时若盲目应用会把新版降级回旧版。
    V4.9.6：任一侧版本资源不可读一律拒绝应用（fail-closed）——
    旧实现 `bool(sv) and bool(tv)` 缺版本时放行，降级防护被整体绕过。"""
    sv, tv = _exe_version(staged), _exe_version(target)
    if not sv or not tv:
        return True
    return sv <= tv


IPC_PORT = 39877          # 与 lan_core._IPC_PORT 一致（启动器不 import lan_core）
HEALTH_MAX = 45.0         # V4.9.5：PyInstaller 冷启动 + 杀毒扫描可能超 25s


def _ver_tuple(s: str) -> tuple:
    """V4.9.5：版本数值归一化——tag v4.9.5.0 与 V4.9.5 视为同版，
    旧实现严格字符串相等导致健康门永不符、误回滚。"""
    nums = [int(x) for x in re.findall(r"\d+", str(s or ""))[:4]]
    while nums and nums[-1] == 0:
        nums.pop()
    return tuple(nums)


def _ipc_quit():
    """V4.9.5：请求运行中的实例真正退出（托盘隐藏不等于退出）。"""
    import socket
    try:
        with socket.create_connection(("127.0.0.1", IPC_PORT), timeout=1.5) as s:
            s.sendall(json.dumps({"cmd": "quit"}).encode())
            s.recv(256)
    except OSError:
        pass


def _kill_stale(app_dir: Path):
    """V4.10-beta3：一键杀死旧版——仅按安装目录路径过滤强杀，
    不误伤其他目录的便携版/历史版本。"""
    import subprocess
    try:
        subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command",
             "Get-Process JDrop,JDropLauncher -ErrorAction SilentlyContinue | "
             "Where-Object { $_.Path -and $_.Path.StartsWith('" +
             str(app_dir).replace("'", "''") + "', [StringComparison]::OrdinalIgnoreCase) } | "
             "Stop-Process -Force"],
            timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        pass


def _health_ok(timeout: float = HEALTH_MAX, expect_version: str = "") -> bool:
    """V4.9：启动健康验证——新实例单实例 IPC 应答即视为启动成功。"""
    import socket
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", IPC_PORT), timeout=1.5) as s:
                s.sendall(json.dumps({"cmd": "ping"}).encode())
                s.settimeout(1.5)
                raw = s.recv(4096)
                if raw:
                    try:
                        res = json.loads(raw.decode("utf-8", "ignore"))
                    except ValueError:
                        res = {}
                    if not res.get("ok"):
                        time.sleep(0.7)
                        continue
                    if expect_version:
                        got = str(res.get("version", ""))
                        if _ver_tuple(got) != _ver_tuple(expect_version):
                            time.sleep(0.7)
                            continue
                    return True
        except OSError:
            pass
        time.sleep(0.7)
    return False


def _finish_health(target: Path, backup: Path, relaunch: bool = True,
                   expect_version: str = "") -> bool:
    """覆盖后健康验证：通过则清理备份；失败回滚旧版并拉起。

    V4.9.5：回滚前先请求新实例退出并等待文件可写；回滚失败如实报错，
    不再吞掉 OSError 谎称"已回滚"。"""
    if _health_ok(expect_version=expect_version):
        try:
            backup.unlink()
        except OSError:
            pass
        return True
    # V4.9.6：慢盘 / 杀毒全量扫描首启超时误判——先重试一次再回滚
    if _health_ok(timeout=30.0, expect_version=expect_version):
        try:
            backup.unlink()
        except OSError:
            pass
        return True
    _ipc_quit()
    deadline = time.monotonic() + 15
    while not _writable(target) and time.monotonic() < deadline:
        time.sleep(0.5)
    rolled = False
    try:
        if backup.exists():
            os.replace(backup, target)
            rolled = True
    except OSError:
        pass
    if rolled:
        _msg("新版启动健康检查失败，已回滚到旧版本。\n更新包保留在更新目录，可稍后重试。",
             error=True)
    else:
        _msg(f"新版启动健康检查失败，且自动回滚未成功。\n"
             f"旧版备份保留在：{backup}\n请退出 JDrop 后重新运行安装器。", error=True)
    if relaunch and rolled:
        try:
            _launch(target)
        except Exception:
            pass
    return False


def apply_update(staged: Path, target: Path, expect_sha: str = "",
                 restart: bool = True, expect_version: str = "") -> bool:
    if not staged.is_file():
        _msg(f"更新包不存在：\n{staged}", error=True)
        return False
    # V4.9.5：fail-closed——缺少校验信息一律拒绝（旧实现 expect 为空则
    # 完全跳过 SHA256 复核，pending 损坏时可应用任意 staged）
    if not expect_sha:
        _msg("更新缺少 SHA256 校验信息，已拒绝应用。\n请在应用内重新检查更新。", error=True)
        return False
    actual = _sha256(staged)
    if actual.lower() != expect_sha.lower():
        _msg("更新包 SHA256 校验不符，已拒绝应用。", error=True)
        return False
    # V4.9.5：降级防护——更新包不高于当前版本时拒绝应用
    if _stale_update(staged, target):
        _msg("更新包版本不高于当前已安装版本，已跳过（遗留更新清单）。", error=False)
        return False
    # 等待主程序退出（V4.9.5：先经 IPC 请求旧实例退出，不再干等 90 秒）
    if not _writable(target):
        _ipc_quit()
    deadline = time.monotonic() + WAIT_EXIT_MAX
    while not _writable(target):
        # V4.10-beta3：一键杀死旧版——IPC 优雅退出请求 10 秒内未生效，
        # 直接按安装目录路径强杀 JDrop/JDropLauncher（不误伤其他目录便携版），
        # 用户无需手动退出旧软件
        if not _writable(target) and time.monotonic() > deadline - WAIT_EXIT_MAX + 10:
            _kill_stale(target.parent)
        if time.monotonic() > deadline:
            _msg("JDrop 仍在运行，更新未应用。\n请退出 JDrop 后重新打开快捷方式，"
                 "更新会自动完成。", error=True)
            return False
        time.sleep(0.5)
    # 原子覆盖（带重试；备份旧版以便回滚）
    backup = target.with_suffix(".exe.old")
    local_tmp = target.with_suffix(".exe.new")
    last_err = None
    for _ in range(APPLY_RETRY):
        try:
            if target.exists():
                try:
                    backup.unlink()
                except OSError:
                    pass
                os.rename(target, backup)
            # V4.9.5：跨卷（下载目录 C: / 安装目录 E:）os.replace 必失败，
            # 先复制到目标同目录临时文件再原子替换
            shutil.copyfile(staged, local_tmp)
            os.replace(local_tmp, target)
            last_err = None
            break
        except OSError as e:
            last_err = e
            try:
                if local_tmp.exists():
                    local_tmp.unlink()
            except OSError:
                pass
            time.sleep(0.5)
    if last_err is not None:
        # 回滚
        try:
            if backup.exists() and not target.exists():
                os.rename(backup, target)
        except OSError:
            pass
        _msg(f"覆盖更新失败：{last_err}\n旧版本已保留。", error=True)
        return False
    if restart:
        try:
            _launch(target)
        except Exception as e:
            _msg(f"更新完成，但启动失败：{e}\n已保留旧版备份，可手动回滚。", error=True)
            try:
                if backup.exists():
                    os.replace(backup, target)
            except OSError:
                pass
            return False
        return _finish_health(target, backup, expect_version=expect_version)
    return True


def main() -> int:
    here = Path(sys.executable).parent if getattr(sys, "frozen", False) \
        else Path(__file__).parent
    args = sys.argv[1:]

    if "--apply" in args:
        i = args.index("--apply")
        try:
            staged, target = Path(args[i + 1]), Path(args[i + 2])
        except IndexError:
            _msg("更新参数不完整。", error=True)
            return 2
        pending = here / "pending.json"
        expect = ""
        meta = {}
        try:
            meta = json.loads(pending.read_text("utf-8"))
            if Path(meta.get("dst", "")) == target:
                expect = str(meta.get("sha256", ""))
        except Exception:
            meta = {}
        ok = apply_update(staged, target, expect, restart="--restart" in args,
                          expect_version=str(meta.get("version", "")))
        if ok:
            try:
                pending.unlink()
            except OSError:
                pass
        else:
            # V4.9.6：失败即隔离 pending（不再每次启动重放失败流程），
            # 并回拉旧版主程序——机器上不能"没有任何 JDrop 在运行"
            try:
                if pending.is_file():
                    pending.rename(pending.with_suffix(".json.bad"))
            except OSError:
                pass
            if target.is_file():
                try:
                    _launch(target)
                except Exception:
                    pass
        return 0 if ok else 1

    # 快捷方式入口：先应用遗留更新，再启动
    pending = here / "pending.json"
    pmeta = {}
    if pending.is_file():
        try:
            pmeta = json.loads(pending.read_text("utf-8"))
            staged, target = Path(pmeta["src"]), Path(pmeta["dst"])
            # V4.9.5：遗留清单指向旧版包（用户已手动装新版）→ 静默清除，绝不降级
            if _stale_update(staged, target):
                pending.unlink()
            elif apply_update(staged, target, str(pmeta.get("sha256", "")), restart=False,
                              expect_version=str(pmeta.get("version", ""))):
                pending.unlink()
        except Exception:
            # V4.9.5：损坏 pending 不再静默永久跳过——告知用户并隔离坏文件
            _msg("待应用更新信息已损坏，本次更新被跳过。\n请在应用内重新检查更新。",
                 error=True)
            try:
                pending.rename(pending.with_suffix(".json.bad"))
            except OSError:
                pass
    target = here / "JDrop.exe"
    if not target.is_file():
        _msg(f"未找到主程序：\n{target}\n请重新运行安装器。", error=True)
        return 1
    try:
        _launch(target)
    except Exception as e:
        _msg(f"启动失败：{e}", error=True)
        return 1
    # V4.9：遗留更新应用后的启动健康验证（备份在 apply 中保留）
    backup = target.with_suffix(".exe.old")
    if backup.exists():
        _finish_health(target, backup, expect_version=str(pmeta.get("version", "")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
