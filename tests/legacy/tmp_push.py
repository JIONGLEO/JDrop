# -*- coding: utf-8 -*-
"""推送 main 到 GitHub（token 方式，绕过挂起的凭据弹窗）。"""
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
out = subprocess.run(["git", "credential", "fill"],
                     input="protocol=https\nhost=github.com\n\n",
                     capture_output=True, text=True, cwd=str(BASE)).stdout
tok = next((l[len("password="):] for l in out.splitlines()
            if l.startswith("password=")), None)
if not tok:
    sys.exit("no token")
url = f"https://x-access-token:{tok}@github.com/JIONGLEO/JDrop.git"
p = subprocess.run(["git", "push", url, "main"], cwd=str(BASE),
                   capture_output=True, text=True, timeout=240)
print(p.stdout[-500:])
print(p.stderr[-500:])
sys.exit(p.returncode)
