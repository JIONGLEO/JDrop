# -*- coding: utf-8 -*-
"""V4.7.2 版本号批量提升（tests 全量 + src 头部定点）。"""
import pathlib, re

ROOT = pathlib.Path(r"E:\JDrop_V4.7.2")

# 1) tests：目录 / exe 名 / 版本断言整体提升（V4.7 基线路径不受影响）
for p in (ROOT / "tests").glob("*.py"):
    s = p.read_text(encoding="utf-8")
    o = s
    s = s.replace("JDrop_V4.7.2", "JDrop_V4.7.2")
    s = s.replace("_V4.7.2.exe", "_V4.7.2.exe")
    s = s.replace("V4.7.2", "V4.7.2")
    s = s.replace("4.7.2.0", "4.7.2.0")
    if s != o:
        p.write_text(s, encoding="utf-8")
        print("tests:", p.name)

# 2) src 定点（保留历史 CHANGELOG 与历史注释中的 V4.7.2 字样）
edits = {
    "src/lan_drop.py": [
        ("LAN Drop V4.7.2", "LAN Drop V4.7.2"),
        ("版本：V4.7.2  署名", "版本：V4.7.2  署名"),
        ('APP_VERSION = "V4.7.2"', 'APP_VERSION = "V4.7.2"'),
    ],
    "src/single_instance.py": [
        ("JDrop V4.7.2 跨版本", "JDrop V4.7.2 跨版本"),
        ("版本：V4.7.2", "版本：V4.7.2"),
        ('CURRENT_VERSION = "4.7.2.0"', 'CURRENT_VERSION = "4.7.2.0"'),
        ("版本 < 4.7.2.0", "版本 < 4.7.2.0"),
        ("同版本（4.7.2.0）", "同版本（4.7.2.0）"),
    ],
    "src/flat_widgets.py": [("V4.7.2 全局玻璃组件库", "V4.7.2 全局玻璃组件库")],
    "src/avatar_library.py": [("V4.7.2 —— 内置头像库", "V4.7.2 —— 内置头像库")],
    "src/file_categories.py": [("V4.7.2 统一文件分类", "V4.7.2 统一文件分类")],
    "src/system_info.py": [("V4.7.2 本机信息", "V4.7.2 本机信息")],
    "src/time_service.py": [("V4.7.2 统一时间服务", "V4.7.2 统一时间服务")],
    "macos/package.py": [('VERSION = "4.7.1"', 'VERSION = "4.7.2"')],
}
for rel, pairs in edits.items():
    p = ROOT / rel
    s = p.read_text(encoding="utf-8")
    for a, b in pairs:
        assert a in s, (rel, a)
        s = s.replace(a, b)
    p.write_text(s, encoding="utf-8")
    print("src:", rel)

# 3) file_version_info.py / build_windows.bat / spec 整体提升
for rel in ("file_version_info.py", "build_windows.bat"):
    p = ROOT / rel
    s = p.read_text(encoding="utf-8")
    s = s.replace("4.7.1", "4.7.2")
    p.write_text(s, encoding="utf-8")
    print("root:", rel)

spec_old = ROOT / "build" / "JDrop（原局域网传输助手）_V4.7.2.spec"
spec_new = ROOT / "build" / "JDrop（原局域网传输助手）_V4.7.2.spec"
if spec_old.exists():
    s = spec_old.read_text(encoding="utf-8").replace("V4.7.2", "V4.7.2")
    spec_new.write_text(s, encoding="utf-8")
    spec_old.unlink()
    print("spec renamed")
print("DONE")