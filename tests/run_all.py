# -*- coding: utf-8 -*-
"""JDrop V5.3 全量回归门禁。

运行：py -3.13 tests/run_all.py
逐项执行历史专项回归 + 传输/安全/路由 smoke + V5.3 专项 + UI 截图检查 + 手机 Node 行为回归。
每项独立隔离 JDROP_DATA_DIR，避免相互污染。
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "tests"

PY_CASES = [
    "check_globals.py",
    "qt_arch_check.py",
    "smoke_v4132.py",
    "security_v49.py",
    "routing_v49.py",
    "regression_v4134.py",
    "regression_v4140.py",
    "regression_v4150.py",
    "regression_v4151.py",
    "regression_v4160.py",
    "regression_v500.py",
    "regression_v501.py",
    "regression_v502.py",
    "regression_v503.py",
    "regression_v504.py",
    "regression_v510.py",
    "regression_v520.py",
    "ui_v530_check.py",
    "regression_v530.py",
    "ui_v531_check.py",
    "regression_v531.py",
]
NODE_CASES = ["regression_v530_mobile.js"]


def run_case(name: str, cmd: list[str]) -> tuple[bool, str]:
    env = os.environ.copy()
    env["QT_QPA_PLATFORM"] = "offscreen"
    # 由各专项脚本自行隔离（routing_v49 / security_v49 用 LOCALAPPDATA 做双网关隔离，
    # 若强行注入同一个 JDROP_DATA_DIR 会让两个网关共享数据目录，破坏信任建立）
    env.pop("JDROP_DATA_DIR", None)
    t0 = time.monotonic()
    p = subprocess.run(cmd, cwd=str(ROOT), env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    dt = time.monotonic() - t0
    out = (p.stdout or "") + (("\n[stderr]\n" + p.stderr) if p.stderr else "")
    tail = " | ".join([ln.strip() for ln in out.splitlines() if ln.strip()][-3:])
    ok = p.returncode == 0
    print(f"{'PASS' if ok else 'FAIL'}  {name:<34} {dt:5.1f}s  {tail[:150]}")
    return ok, out


def main():
    results = []
    for f in PY_CASES:
        ok, out = run_case(f, [sys.executable, str(TESTS / f)])
        results.append((f, ok, out))
    for f in NODE_CASES:
        ok, out = run_case(f, ["node", str(TESTS / f)])
        results.append((f, ok, out))
    bad = [r for r in results if not r[1]]
    print("\n" + "=" * 68)
    print(f"RUN_ALL  {len(results) - len(bad)}/{len(results)} PASS")
    if bad:
        print("FAILED:")
        for name, _, out in bad:
            print(f"  - {name}")
            for ln in out.splitlines():
                if "FAIL" in ln or "Traceback" in ln or "Error" in ln:
                    print("      " + ln[:160])
        return 1
    print("BUILD_ALL_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
