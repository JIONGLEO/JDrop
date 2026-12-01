# -*- coding: utf-8 -*-
"""分析 PyInstaller Analysis TOC 体积构成（按顶层目标目录聚合）。TOC 为 repr 格式。"""
import os, sys, collections

path = sys.argv[1]
data = eval(open(path, encoding="utf-8").read())
agg = collections.Counter()
cnt = collections.Counter()
for dest, spath, kind in data[2] if isinstance(data, list) and len(data) > 2 and isinstance(data[2], list) else []:
    pass
# 实际结构: ([scripts],[paths],[(dest,src,kind),...]) 可能嵌套，递归找三元组
def walk(o):
    if isinstance(o, (list, tuple)):
        if len(o) == 3 and all(isinstance(x, str) for x in o) and os.path.sep in o[1]:
            dest, spath, kind = o
            try:
                sz = os.path.getsize(spath)
            except OSError:
                return
            top = dest.replace("\\", "/").split("/")[0] or dest
            agg[(kind, top)] += sz
            cnt[(kind, top)] += 1
            return
        for x in o:
            walk(x)
walk(data)
n = int(sys.argv[2]) if len(sys.argv) > 2 else 30
for (k, t), s in agg.most_common(n):
    print(f"{s/1048576:7.1f} MB  {cnt[(k,t)]:4d}  {k:9s} {t}")
print("TOTAL", f"{sum(agg.values())/1048576:.1f} MB")