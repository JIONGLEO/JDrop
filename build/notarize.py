# -*- coding: utf-8 -*-
"""build/notarize.py —— V4.14 / P-06 macOS 公证辅助。

build_macos_arm64.sh 的[6/7]步骤独立封装，便于在 CI 里单独重跑公证：
    python build/notarize.py --profile JDropNotary --app dist/JDrop.app
必须在 arm64 Mac 上运行；非 macOS / 非 arm64 时明确报错退出，不伪造成功。
署名：小囧同学
"""
from __future__ import annotations

import argparse
import platform
import subprocess
import sys
from pathlib import Path


def run(cmd: list, check: bool = True):
    print("+", " ".join(str(x) for x in cmd))
    return subprocess.run(cmd, check=check, text=True, capture_output=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", required=True, help="notarytool keychain profile")
    ap.add_argument("--app", default="dist/JDrop.app")
    ap.add_argument("--staple-only", action="store_true")
    args = ap.parse_args()

    if sys.platform != "darwin":
        print("FATAL: 公证只能在 macOS 上执行（Windows 不能交叉公证）。")
        return 2
    if platform.machine() != "arm64":
        print("FATAL: 需在 Apple Silicon (arm64) 上原生执行，Rosetta 结果不可冒充 arm64。")
        return 2
    app = Path(args.app)
    if not app.exists():
        print(f"FATAL: 找不到 {app}")
        return 2

    try:
        if not args.staple_only:
            r = run(["xcrun", "notarytool", "submit", str(app),
                     "--keychain-profile", args.profile, "--wait"])
            print(r.stdout[-2000:])
            if r.returncode != 0:
                print(r.stderr[-2000:])
                return 1
        r = run(["xcrun", "stapler", "staple", str(app)])
        print(r.stdout[-1000:])
        r = run(["spctl", "--assess", "--type", "execute", "-vv", str(app)],
                check=False)
        print(r.stdout[-1000:], r.stderr[-1000:])
        print("NOTARIZE_OK" if r.returncode == 0 else "NOTARIZE_ASSESS_FAILED")
        return 0 if r.returncode == 0 else 1
    except subprocess.CalledProcessError as e:
        print("FATAL:", e.stderr[-2000:] if e.stderr else repr(e))
        return 1


if __name__ == "__main__":
    sys.exit(main())
