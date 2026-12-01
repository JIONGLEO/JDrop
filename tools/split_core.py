# -*- coding: utf-8 -*-
"""从 lan_drop.py 切出纯后端 lan_core.py（V4.8.0 去 Tk 重构）。

保留：1–3299 行（常量 / 配置 / 身份 / 发现 / 配额 / 授权 / 任务 / HTTP / 发送引擎 /
消息管理）+ 7856 行起（resource_path / 迁移 / 安装清单 / IPC / 启动辅助，剔除 Tk 相关函数）。
剔除：所有 tkinter / tkinterdnd2 / pystray / ui_components / ui_icons / flat_widgets import，
以及 3300–7855 的 Tk UI 类。
"""
import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "lan_drop.py"
OUT = SRC.with_name("lan_core.py")
lines = SRC.read_text(encoding="utf-8").splitlines(keepends=True)

head = lines[:3299]
tail = lines[7855:]

# ---- 头部清理 ----
drop_patterns = [
    r"^import tkinter as tk\n",
    r"^from tkinter import .*\n",
    r"^try:\n    from tkinterdnd2 import TkinterDnD, DND_FILES\nexcept Exception:\n    TkinterDnD = None\n    DND_FILES = None\n",
    r"^try:\n    import pystray\n    from PIL import Image as PILImage\nexcept Exception:\n    pystray = None\n    PILImage = None\n",
    r"^from ui_components import .*\n",
    r"^import ui_icons\n",
    r"^\s+import flat_widgets\n",
    r"^\s+flat_widgets = None\n",
    r"^import ui_theme\n",
    r"^from ui_theme import .*\n",
]
text = "".join(head)
for pat in drop_patterns:
    text, n = re.subn(pat, "", text, flags=re.M)
    assert n >= 1, f"pattern not found: {pat[:40]}"

# 依赖说明行
text = text.replace(
    "依赖：tkinterdnd2（打包进 exe）、pystray、pillow；其余为标准库。",
    "依赖：仅标准库（V4.8.0 起 UI 层与后端彻底分离，本模块不含任何 GUI 依赖）。")
text = text.replace(
    'APP_VERSION = "V4.7.3"', 'APP_VERSION = "V4.8.0"')
text = text.replace(
    '"""JDrop（原局域网传输助手） LAN Drop V4.7.2',
    '"""JDrop 后端核心（lan_core）V4.8.0 —— 纯逻辑层，无 GUI 依赖。\n'
    '由 V4.7.x lan_drop.py 剥离 Tk UI 而来；协议 / 数据路径 / 安全护栏零改动。\n'
    '原说明：JDrop（原局域网传输助手） LAN Drop V4.7.2')

# ---- 尾部清理：只保留非 Tk 的辅助函数 ----
tail_text = "".join(tail)
# 剔除 app_icon_photo（PIL/Tk PhotoImage）与 main()（Tk 启动）
tail_text = re.sub(r"def app_icon_photo\(size: int\):.*?(?=\ndef |\nIPC_PORT|\n_IPC_PORT)", "", tail_text, flags=re.S)
tail_text = re.sub(r"def main\(\):.*?(?=\nif __name__)", "", tail_text, flags=re.S)
tail_text = tail_text.replace('if __name__ == "__main__":\n    main()\n', "")
# _start_notify_bridge 依赖 Tk root.after，改名为 Qt 层自行实现的桥接（此处直接剔除）
tail_text = re.sub(r"def _start_notify_bridge\(root, app\):.*?(?=\ndef main\(\)|\Z)", "", tail_text, flags=re.S)
# migrate_legacy_if_needed 内若有 tk.Tk() 隐藏根，剔除
tail_text = re.sub(r"\n\s+root = tk\.Tk\(\)\n\s+root\.withdraw\(\)\n", "\n", tail_text)
tail_text = tail_text.replace("if PILImage is None or app_icon is None:\n", "if app_icon is None:\n")

out = text + "\n\n# " + "-" * 76 + "\n# 以下为启动 / 迁移 / IPC 辅助（V4.8.0 自 lan_drop.py 尾部剥离，已去 Tk）\n# " + "-" * 76 + "\n" + tail_text
OUT.write_text(out, encoding="utf-8")
print("written", OUT, len(out.splitlines()), "lines")
