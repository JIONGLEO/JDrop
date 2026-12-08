# -*- coding: utf-8 -*-
"""V4.9 F：启动器更新健康/回滚 真 exe 隔离验收。

三案（真实 dist 构建 + 真实 JDropLauncher.exe 子进程）：
R 坏包回滚：staged 为损坏 exe → 健康失败 → 回滚旧版并拉起旧版；
H 健康通过：staged 为真实新包 → IPC 版本应答匹配 → 备份清理；
M 版本门：pending.version 与应答不符 → 25s 超时回滚（归一比较不误判）。
隔离：独立目录 iso49；测试期间暂停安装版实例以免 IPC/互斥污染，结束恢复。
"""
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
DIST = BASE / "dist"
ISO = Path(__file__).parent / "tmp_iso49"
INSTALLED = Path(r"E:\JDropanzhuang\JDrop.exe")
PS = ["powershell", "-NoProfile", "-Command"]

passed = failed = 0


def check(name, cond, extra=""):
    global passed, failed
    if cond:
        passed += 1
        print("PASS", name, flush=True)
    else:
        failed += 1
        print("FAIL", name, extra, flush=True)


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def procs(path_like):
    cmd = ("Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like '"
           + path_like + "' } | Select-Object ProcessId,ExecutablePath | ConvertTo-Json")
    r = subprocess.run(PS + [cmd], capture_output=True, text=True)
    try:
        d = json.loads(r.stdout or "null")
    except ValueError:
        return []
    if d is None:
        return []
    return d if isinstance(d, list) else [d]


def kill(path_like):
    for p in procs(path_like):
        subprocess.run(PS + [f"Stop-Process -Id {p['ProcessId']} -Force -Confirm:$false"],
                       capture_output=True)
    time.sleep(1.0)


def ipc_version(timeout=8):
    import socket
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", 39877), timeout=1.5) as s:
                s.sendall(json.dumps({"cmd": "ping"}).encode())
                raw = s.recv(256)
                return json.loads(raw.decode("utf-8", "ignore")).get("version", "")
        except OSError:
            time.sleep(0.5)
    return ""


def run_launcher(staged, target, version):
    (ISO / "pending.json").write_text(json.dumps(
        {"src": str(staged), "dst": str(target), "sha256": sha(staged), "version": version}),
        "utf-8")
    env = dict(os.environ, JDROP_NO_MSG="1")
    r = subprocess.run([str(ISO / "JDropLauncher.exe"), "--apply", str(staged),
                        str(target), "--restart"], env=env, capture_output=True,
                       timeout=180)
    return r.returncode


def main():
    kill(str(ISO / "JDrop.exe"))
    if ISO.exists():
        shutil.rmtree(ISO, ignore_errors=True)
        time.sleep(1.0)
        shutil.rmtree(ISO, ignore_errors=True)
    ISO.mkdir(parents=True)
    real = DIST / "JDrop.exe"
    old_sha = sha(real)
    shutil.copy2(DIST / "JDropLauncher.exe", ISO / "JDropLauncher.exe")
    target = ISO / "JDrop.exe"
    shutil.copy2(real, target)
    # 暂停安装版，避免 IPC/单实例互斥污染隔离案
    kill("E:\\JDropanzhuang\\JDrop.exe")
    check("安装版已暂停", not procs("E:\\JDropanzhuang\\JDrop.exe"))

    # R：损坏包 → 回滚
    bad = ISO / "staged_bad.exe"
    data = bytearray(real.read_bytes())
    for i in range(0x400, 0x4000, 0x37):
        data[i] ^= 0xFF
    bad.write_bytes(bytes(data))
    rc = run_launcher(bad, target, "V4.9.4")
    check("R 坏包应用返回失败", rc != 0, f"rc={rc}")
    check("R 回滚后目标=旧版SHA", sha(target) == old_sha)
    check("R 回滚后旧版被拉起", ipc_version() .lstrip("vV").lower() == "4.9.4")
    check("R 备份已消耗", not target.with_suffix(".exe.old").exists())
    kill(str(ISO / "JDrop.exe"))
    time.sleep(1.0)

    # H：真实新包 → 健康通过 + 备份清理
    good = ISO / "staged_good.exe"
    shutil.copy2(real, good)
    good_sha = sha(good)
    rc = run_launcher(good, target, "V4.9.4")
    check("H 应用返回成功", rc == 0, f"rc={rc}")
    check("H 目标=新包SHA", sha(target) == good_sha)
    check("H 健康后无备份残留", not target.with_suffix(".exe.old").exists())
    check("H 新版IPC应答V4.9.4", ipc_version().lstrip("vV").lower() == "4.9.4")
    kill(str(ISO / "JDrop.exe"))
    time.sleep(1.0)

    # M：版本门不符 → 超时回滚
    shutil.copy2(real, target)
    good2 = ISO / "staged_m.exe"
    shutil.copy2(real, good2)
    rc = run_launcher(good2, target, "v9.9.9")
    check("M 版本不符返回失败", rc != 0, f"rc={rc}")
    check("M 回滚后目标=旧版SHA", sha(target) == old_sha)
    kill(str(ISO / "JDrop.exe"))

    # 恢复安装版
    subprocess.Popen([str(INSTALLED.parent / "JDropLauncher.exe")],
                     cwd=str(INSTALLED.parent), close_fds=True)
    time.sleep(6)
    check("安装版已恢复运行", ipc_version().lstrip("vV").lower() == "4.9.4")
    print(f"{passed} passed, {failed} failed", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
