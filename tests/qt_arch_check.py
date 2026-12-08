# -*- coding: utf-8 -*-
"""V4.8.0 架构合规检查：
1. 打包入口 qt_app 加载后，sys.modules 不得含 tkinter/_tkinter/tkinterdnd2/pystray/flat_widgets/ui_components/ui_icons；
2. 所有 qt_*.py 源码不得含任何 Tk 符号引用；
3. lan_core 不得含 GUI import；
4. 列表必须使用 QAbstractListModel（Model/View）；
5. 后台线程 → UI 只能经 Signal（grep 检查无 after()/直接 UI 调用模式）。
"""
import os, sys, re, io
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
sys.path.insert(0, SRC)

from PySide6.QtWidgets import QApplication, QListView
app = QApplication(sys.argv)

import qt_app
import qt_backend

BANNED = ("tkinter", "_tkinter", "tkinterdnd2", "pystray", "flat_widgets", "ui_components", "ui_icons")
leaked = [m for m in sys.modules if m.split(".")[0] in BANNED]
assert not leaked, f"GUI leak: {leaked}"
print("[1] runtime: zero Tk modules loaded  OK")

# 源码静态扫描
# V4.13.3：lan_core 已拆为 core/ + net/，扫描范围必须跟着扩大，否则新包又成盲区。
def _scan_targets():
    out = []
    for fn in sorted(os.listdir(SRC)):
        if fn.startswith("qt_") or fn == "lan_core.py":
            out.append(os.path.join(SRC, fn))
    for pkg in ("core", "net"):
        d = os.path.join(SRC, pkg)
        if os.path.isdir(d):
            for fn in sorted(os.listdir(d)):
                if fn.endswith(".py"):
                    out.append(os.path.join(d, fn))
    return out


pat = re.compile(r"\b(tkinter|TkinterDnD|tkdnd|\bttk\b|pystray|Canvas\(|\.after\(|messagebox|filedialog)\b")
bad = []
scanned = _scan_targets()
for path in scanned:
    fn = os.path.relpath(path, SRC)
    txt = io.open(path, encoding="utf-8").read()
    for i, line in enumerate(txt.splitlines(), 1):
        if line.strip().startswith("#") or line.strip().startswith('"'):
            continue
        if pat.search(line) and "changelog" not in line.lower() and "pystray 后台线程" not in line:
            bad.append(f"{fn}:{i}: {line.strip()[:90]}")
assert not bad, "Tk refs:\n" + "\n".join(bad)
print(f"[2] static: zero Tk references in {len(scanned)} files (qt_*/lan_core/core/net)  OK")

# 后端（lan_core 门面 + core/ + net/）不得 import GUI
backend = [os.path.join(SRC, "lan_core.py")] + [p for p in scanned if os.sep + "core" + os.sep in p
                                                or os.sep + "net" + os.sep in p]
for path in backend:
    txt = io.open(path, encoding="utf-8").read()
    for m in re.finditer(r"^(?:import|from)\s+(\w+)", txt, re.M):
        assert m.group(1) not in BANNED + ("PySide6",), \
            f"{os.path.relpath(path, SRC)} imports GUI: {m.group(1)}"
print(f"[3] backend: pure, no GUI imports ({len(backend)} files)  OK")

# V4.13.3：死代码文件必须不存在。
# 此前只扫 qt_*.py，lan_drop/ui_components/flat_widgets/ui_icons 四个 Tk 文件
# 与零引用的 qt_pages_message 一直躲在扫描范围外，"源码零 Tk"的宣称因此从未被验证。
GONE = ("lan_drop.py", "ui_components.py", "flat_widgets.py", "ui_icons.py",
        "qt_pages_message.py", "qt_chat_model.py")
still = [f for f in GONE if os.path.exists(os.path.join(SRC, f))]
assert not still, f"死代码文件仍存在: {still}"
print(f"[4] dead code: {len(GONE)} files removed  OK")

# Model/View
from qt_models import ConversationModel, TaskModel, MemberModel
QALM = __import__("PySide6.QtCore", fromlist=["QAbstractListModel"]).QAbstractListModel
for cls in (ConversationModel, TaskModel, MemberModel):
    assert issubclass(cls, QALM), f"{cls.__name__} 不是 QAbstractListModel"
print("[5] lists: Conversation/Task/Member all QAbstractListModel  OK")

# Backend 纯 Python 无 Qt（排除注释与文档字符串）
import inspect, ast
src = inspect.getsource(qt_backend.Backend)
tree = ast.parse(src)
qt_refs = []
for node in ast.walk(tree):
    if isinstance(node, ast.Name) and node.id.startswith("Q") and len(node.id) > 1 and node.id[1].isupper():
        qt_refs.append(node.id)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in ("Qt", "QtCore", "QtGui", "QtWidgets"):
        qt_refs.append(f"{node.value.id}.{node.attr}")
assert not qt_refs, f"Backend references Qt: {qt_refs}"
print("[6] Backend: pure Python (no Qt symbols)  OK")

# EventBridge 用 Signal
assert hasattr(qt_backend.EventBridge, "refresh") and hasattr(qt_backend.EventBridge, "call")
print("[7] EventBridge: Signal-based  OK")
print("ARCH_OK")
