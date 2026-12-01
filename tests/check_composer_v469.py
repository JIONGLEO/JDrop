# -*- coding: utf-8 -*-
"""V4.6.11 输入框簇编辑：在真实 Tk Text 上通过 App 方法验证。"""
import sys, ast, re, pathlib
SRC = pathlib.Path(r"E:\JDrop_V4.7.2\src")
sys.path.insert(0, str(SRC))
import tkinter as tk

# 从 lan_drop.py 抽取模块级工具 + App 中的三个方法，绑定到 stub 上
tree = ast.parse((SRC / "lan_drop.py").read_text(encoding="utf-8"))
ns = {"re": re}
keep_funcs = {"split_graphemes", "utf16_len"}
keep_assigns = {"_EMOJI_BASE", "_CLUSTER_RE"}
for node in tree.body:
    if isinstance(node, ast.FunctionDef) and node.name in keep_funcs:
        exec(compile(ast.Module([node], []), "ld", "exec"), ns)
    if isinstance(node, ast.Assign) and any(getattr(t, "id", "") in keep_assigns for t in node.targets):
        exec(compile(ast.Module([node], []), "ld", "exec"), ns)
app_cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "App")
methods = [n for n in app_cls.body if isinstance(n, ast.FunctionDef)
           and n.name in ("_composer_del_cluster", "_composer_move", "_composer_ctrl_backspace",
                          "_cluster_start_index", "_cluster_end_index")]
exec(compile(ast.Module(methods, []), "ld", "exec"), ns)

class Stub:
    _composer_del_cluster = ns["_composer_del_cluster"]
    _composer_move = ns["_composer_move"]
    _composer_ctrl_backspace = ns["_composer_ctrl_backspace"]
    _cluster_start_index = ns["_cluster_start_index"]
    _cluster_end_index = ns["_cluster_end_index"]

root = tk.Tk(); root.withdraw()
w = tk.Text(root)
st = Stub(); st.msg_text = w

def text():
    return w.get("1.0", "end-1c")

# 1) 光标在末尾，Backspace 删整颗 family
w.delete("1.0", "end"); w.insert("1.0", "a😀b👨‍👩‍👧‍👦c"); w.mark_set("insert", "end-1c")  # 在 c 前
w.mark_set("insert", "end")  # 末尾
st._composer_del_cluster("left");  assert text() == "a😀b👨‍👩‍👧‍👦", repr(text())
st._composer_del_cluster("left");  assert text() == "a😀b", repr(text())
st._composer_del_cluster("left");  assert text() == "a😀", repr(text())
st._composer_del_cluster("left");  assert text() == "a", repr(text())
st._composer_del_cluster("left");  assert text() == "", repr(text())
st._composer_del_cluster("left");  assert text() == "", "首行行首不应越界"
print("PASS backspace clusters")

# 2) Delete 向右按簇
w.delete("1.0", "end"); w.insert("1.0", "🇨🇳👍🏽x"); w.mark_set("insert", "1.0")
st._composer_del_cluster("right"); assert text() == "👍🏽x", repr(text())
st._composer_del_cluster("right"); assert text() == "x", repr(text())
print("PASS delete clusters")

# 3) 方向键按簇移动（用 get 验证位置，不依赖数字索引）
w.delete("1.0", "end"); w.insert("1.0", "ab😀cd"); w.mark_set("insert", "end-1c")
st._composer_move(-1); assert w.get("insert", "end-1c") == "d", repr(w.get("insert", "end-1c"))
st._composer_move(-1); assert w.get("insert", "end-1c") == "cd", repr(w.get("insert", "end-1c"))
st._composer_move(-1); assert w.get("insert", "end-1c") == "😀cd", repr(w.get("insert", "end-1c"))
st._composer_move(-1); assert w.get("insert", "end-1c") == "b😀cd", repr(w.get("insert", "end-1c"))
st._composer_move(1);  assert w.get("insert", "end-1c") == "😀cd", repr(w.get("insert", "end-1c"))
st._composer_move(1);  assert w.get("insert", "end-1c") == "cd", repr(w.get("insert", "end-1c"))
print("PASS arrow move clusters")

# 4) Ctrl+Backspace 按词
w.delete("1.0", "end"); w.insert("1.0", "hello 😀 world"); w.mark_set("insert", "end")
st._composer_ctrl_backspace(None); assert text() == "hello 😀 ", repr(text())
st._composer_ctrl_backspace(None); assert text() == "hello ", repr(text())
print("PASS ctrl-backspace words")

# 5) 有选区时 Backspace 删除选区（Tk 自动规整选区边界，不切半个 emoji）
w.delete("1.0", "end"); w.insert("1.0", "abc😀def")
w.tag_add("sel", w.search("b", "1.0"), w.search("e", "1.0"))
st._composer_del_cluster("left")
assert text() in ("aef", "adef"), repr(text())   # 两种规整结果均为合法行为
assert "sel" not in w.tag_names("1.0"), "选区应已清除"
print("PASS selection delete")
root.destroy()
print("ALL PASS")
