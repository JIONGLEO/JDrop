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


IPC_PORT = 39877          # 与 lan_core._IPC_PORT 一致（启动器不 import lan_core）
HEALTH_MAX = 25.0


def _health_ok(timeout: float = HEALTH_MAX, expect_version: str = "") -> bool:
    """V4.9：启动健康验证——新实例单实例 IPC 应答即视为启动成功。"""
    import socket
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", IPC_PORT), timeout=1.5) as s:
                s.sendall(json.dumps({"cmd": "ping"}).encode())
                raw = s.recv(256)
                if raw:
                    if expect_version:
                        try:
                            got = json.loads(raw.decode("utf-8", "ignore")).get("version", "")
                        except ValueError:
                            got = ""
                        if got.lstrip("vV").lower() != expect_version.lstrip("vV").lower():
                            time.sleep(0.7)
                            continue
                    return True
        except OSError:
            pass
        time.sleep(0.7)
    return False


def _finish_health(target: Path, backup: Path, relaunch: bool = True,
                   expect_version: str = "") -> bool:
    """覆盖后健康验证：通过则清理备份；失败回滚旧版并拉起。"""
    if _health_ok(expect_version=expect_version):
        try:
            backup.unlink()
        except OSError:
            pass
        return True
    try:
        if backup.exists():
            os.replace(backup, target)
    except OSError:
        pass
    _msg("新版启动健康检查失败，已回滚到旧版本。\n更新包保留在更新目录，可稍后重试。",
         error=True)
    if relaunch:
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
    if expect_sha:
        actual = _sha256(staged)
        if actual.lower() != expect_sha.lower():
            _msg("更新包 SHA256 校验不符，已拒绝应用。", error=True)
            return False
    # 等待主程序退出
    deadline = time.monotonic() + WAIT_EXIT_MAX
    while not _writable(target):
        if time.monotonic() > deadline:
            _msg("JDrop 仍在运行，更新未应用。\n请退出 JDrop 后重新打开快捷方式，"
                 "更新会自动完成。", error=True)
            return False
        time.sleep(0.5)
    # 原子覆盖（带重试；备份旧版以便回滚）
    backup = target.with_suffix(".exe.old")
    last_err = None
    for _ in range(APPLY_RETRY):
        try:
            if target.exists():
                try:
                    backup.unlink()
                except OSError:
                    pass
                os.rename(target, backup)
            os.replace(staged, target)
            last_err = None
            break
        except OSError as e:
            last_err = e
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
        return 0 if ok else 1

    # 快捷方式入口：先应用遗留更新，再启动
    pending = here / "pending.json"
    pmeta = {}
    if pending.is_file():
        try:
            pmeta = json.loads(pending.read_text("utf-8"))
            staged, target = Path(pmeta["src"]), Path(pmeta["dst"])
            if apply_update(staged, target, str(pmeta.get("sha256", "")), restart=False,
                            expect_version=str(pmeta.get("version", ""))):
                pending.unlink()
        except Exception:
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
