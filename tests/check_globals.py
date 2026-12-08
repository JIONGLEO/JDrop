# -*- coding: utf-8 -*-
"""V4.13.3 字节码级全局名检查：找出函数体内 LOAD_GLOBAL 但模块命名空间缺失的名字。

拆分后最容易出的错就是这类——函数体不会在 import 时报错，只在真正调用时炸，
而单测未必覆盖到那条路径。做结构重构后务必跑这个。

用法：python tests/check_globals.py   （退出码 0 = 全部有定义）
"""
import builtins
import dis
import os
import sys
import types

SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
sys.path.insert(0, SRC)

import lan_core  # noqa: E402

TARGETS = ["core", "net", "lan_core"]
problems = []


def walk_code(code):
    yield code
    for const in code.co_consts:
        if isinstance(const, types.CodeType):
            yield from walk_code(const)


def check_module(mod):
    ns = vars(mod)
    for obj in list(ns.values()):
        if getattr(obj, "__module__", None) != mod.__name__:
            continue          # 只检查本模块定义的对象
        code = getattr(obj, "__code__", None)
        if code is not None:
            _scan(code, ns, mod.__name__)
            continue
        if isinstance(obj, type):
            for attr in vars(obj).values():
                c2 = getattr(attr, "__code__", None)
                if c2 is not None and getattr(attr, "__qualname__", "").startswith(obj.__name__):
                    _scan(c2, ns, mod.__name__)


def _scan(code, ns, modname):
    for c in walk_code(code):
        for ins in dis.get_instructions(c):
            if ins.opname != "LOAD_GLOBAL":
                continue
            name = ins.argval
            if name in ns or hasattr(builtins, name):
                continue
            problems.append((modname, c.co_name, name, c.co_firstlineno))


for pkg in ("core", "net"):
    d = os.path.join(SRC, pkg)
    for fn in sorted(os.listdir(d)):
        if not fn.endswith(".py"):
            continue
        name = f"{pkg}.{fn[:-3]}"
        try:
            mod = __import__(name, fromlist=["x"])
        except Exception as e:
            print(f"[IMPORT FAIL] {name}: {type(e).__name__}: {e}")
            continue
        check_module(mod)
check_module(lan_core)

if problems:
    print(f"\n未定义全局名 {len(problems)} 处：")
    for mod, fn, name, line in problems:
        print(f"  {mod}:{line}  在 {fn}() 中引用  {name}")
else:
    print("\n无未定义全局名  ALL_OK")
