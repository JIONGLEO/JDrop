# -*- coding: utf-8 -*-
"""V4.8.2 打包版右键菜单中文化验证：exe --selftest-ctxmenu=<file> → 读文件断言无英文。"""
import subprocess, sys, time, tempfile
from pathlib import Path

EXE = Path(__file__).resolve().parents[1] / "dist" / "JDrop（原局域网传输助手）_V4.8.2.exe"
out = Path(tempfile.gettempdir()) / "jdrop_ctxmenu_v482.txt"
if out.exists():
    out.unlink()
p = subprocess.run([str(EXE), f"--selftest-ctxmenu={out}"], cwd=str(EXE.parent), timeout=60)
time.sleep(0.5)
if not out.exists():
    print("FAIL 自检文件未生成")
    sys.exit(1)
line = out.read_text(encoding="utf-8")
items = [t for t in line.split("|") if t]
en = [t for t in items if t.split("\t")[0].strip() in ("Undo", "Redo", "Cut", "Copy", "Paste", "Delete", "Select All", "Clear")]
zh = [t for t in items if any(k in t for k in ("撤", "剪切", "复制", "粘贴", "删除", "全选"))]
print("MENU_ITEMS:", items)
print(("OK   " if (zh and not en) else "FAIL ") + f"打包版输入框右键菜单中文  zh={len(zh)} en={en}")
sys.exit(0 if (zh and not en) else 1)

