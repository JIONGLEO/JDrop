# -*- coding: utf-8 -*-
"""V4.7.2（V47-03）真机误杀验证：路径/文件名含 JDrop 的无关进程不得被结束。

做法：把一个真实无关 exe（系统 ping）复制到含 JDrop 字样的目录与文件名，
启动后运行 V4.7.2，验证这些进程仍存活；同时真正的 V4.7 旧版必须被强杀。
"""
import os, pathlib, shutil, subprocess, sys, time

BASE = pathlib.Path(r"E:\JDrop_V4.7.2")
NEW = BASE / "dist" / "JDrop（原局域网传输助手）_V4.7.2.exe"
OLD = pathlib.Path(r"E:\JDrop_V4.7\dist\JDrop（原局域网传输助手）_V4.7.exe")
OLD2 = pathlib.Path(r"E:\JDrop_V4.7.1\dist\JDrop（原局域网传输助手）_V4.7.1.exe")
TMP = pathlib.Path(r"E:\JDrop_V4.7.2\tests\_kill_probe")
FAIL = []


def check(name, cond, detail=""):
    print(("OK   " if cond else "FAIL ") + name + (f"   {detail}" if detail else ""))
    if not cond:
        FAIL.append(name)


# 用 ping.exe 作无关进程样本：真实独立 exe，-t 可持续运行；
# notepad.exe 是 stub 会自退，不适合做存活样本。
PROBE_SRC = pathlib.Path(os.environ["WINDIR"]) / "System32" / "PING.EXE"
assert PROBE_SRC.exists(), PROBE_SRC
PROBE_ARGS = ["-t", "127.0.0.1"]

# 三种「含 JDrop 但非本产品」的命名形态
cases = [
    (TMP / "JDropHelper.exe", "JDropHelper.exe（短名子串）"),
    (TMP / "JDrop_fork" / "build" / "something.exe", "路径含 JDrop_fork"),
    (TMP / "JDrop 工具集" / "helper.exe", "路径含 JDrop 空格"),
]
for path, _ in cases:
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(PROBE_SRC, path)

subprocess.run(["taskkill", "/F", "/IM", NEW.name], capture_output=True)
subprocess.run(["taskkill", "/F", "/IM", OLD.name], capture_output=True)
subprocess.run(["taskkill", "/F", "/IM", OLD2.name], capture_output=True)
time.sleep(1)

procs = []
for path, label in cases:
    p = subprocess.Popen([str(path)] + PROBE_ARGS, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    procs.append((p, label, path))
old_proc = subprocess.Popen([str(OLD)]) if OLD.exists() else None
old2_proc = subprocess.Popen([str(OLD2)]) if OLD2.exists() else None
time.sleep(4)

for p, label, _ in procs:
    check(f"启动 {label}", p.poll() is None)
if old_proc:
    check("旧版 V4.7 已启动", old_proc.poll() is None)
if old2_proc:
    check("旧版 V4.7.1 已启动", old2_proc.poll() is None)

new_proc = subprocess.Popen([str(NEW)])
deadline = time.monotonic() + 20
while time.monotonic() < deadline:
    done_old = old_proc is None or old_proc.poll() is not None
    done_old2 = old2_proc is None or old2_proc.poll() is not None
    if done_old and done_old2:
        break
    time.sleep(0.3)
time.sleep(2)

print("\n--- 启动 V4.7.2 之后 ---")
for p, label, path in procs:
    alive = p.poll() is None
    check(f"无关进程存活：{label}", alive, f"pid={p.pid}")
if old_proc:
    check("真正的旧版 V4.7 被强杀", old_proc.poll() is not None)
if old2_proc:
    check("真正的旧版 V4.7.1 被强杀", old2_proc.poll() is not None)
check("V4.7.2 自身存活", new_proc.poll() is None)

for p, _, _ in procs:
    if p.poll() is None:
        p.terminate()
subprocess.run(["taskkill", "/F", "/IM", NEW.name], capture_output=True)
if old_proc and old_proc.poll() is None:
    old_proc.terminate()
if old2_proc and old2_proc.poll() is None:
    old2_proc.terminate()
time.sleep(1)
shutil.rmtree(TMP, ignore_errors=True)

print(f"\n失败项 {len(FAIL)} {FAIL}")
sys.exit(1 if FAIL else 0)
