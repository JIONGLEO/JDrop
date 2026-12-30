# -*- coding: utf-8 -*-
"""版本链链式兼容断言工具（V5.3 起）。

历史专项回归不得锁死在各自发布时的精确版本号；只要当前版本链整体一致且
不低于该历史版本，即视为“未回退”。返回 (ok, detail)。
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# 仅收集真正的版本赋值（忽略注释/docstring 中的历史版本号）
CHAIN_FILES = (
    ("src/single_instance.py", "CURRENT_VERSION"),
    ("src/installer.py", "VERSION"),
    ("src/core/constants.py", "APP_VERSION"),
    ("macos/package.py", "VERSION"),
    ("build/JDrop_V4.10.iss", "#define MyAppVersion"),
    ("build/version_launcher.py", "filevers"),
    ("build/selfcheck.py", "VERSION"),
    ("file_version_info.py", "filevers"),
)


def vtuple(v: str):
    nums = [int(x) for x in re.findall(r"\d+", v)]
    return tuple((nums + [0, 0, 0, 0])[:4])


def _extract(text: str, key: str):
    if key.startswith("#define"):
        m = re.search(r'#define\s+MyAppVersion\s*"(\d+(?:\.\d+)+)"', text)
        return m.group(1) if m else ""
    if key == "filevers":
        m = re.search(r'filevers\s*=\s*\((\d+,\s*\d+,\s*\d+,\s*\d+)\)', text)
        return m.group(1).replace(",", ".").replace(" ", "") if m else ""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return ""
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if key not in targets:
                continue
            val = node.value
            if isinstance(val, ast.IfExp):
                val = val.orelse
            if isinstance(val, ast.Constant) and isinstance(val.value, str):
                return val.value.lstrip("V")
    return ""


def chain_versions():
    """返回 {相对路径: 版本号字符串}。"""
    out = {}
    for rel, key in CHAIN_FILES:
        p = ROOT / rel
        if not p.exists():
            continue
        v = _extract(p.read_text(encoding="utf-8-sig", errors="replace"), key)
        if v:
            out[rel] = v
    return out


def chain_ok(minimum: str, consistency: bool = True):
    versions = chain_versions()
    if not versions:
        return False, "no version found"
    min_t = vtuple(minimum)
    bad = {k: v for k, v in versions.items() if vtuple(v) < min_t}
    if bad:
        return False, f"below {minimum}: {bad}"
    if consistency:
        quads = {v for v in versions.values() if len(v.split(".")) == 4}
        if len(quads) > 1:
            return False, f"inconsistent: {versions}"
    return True, str(sorted(set(versions.values())))
