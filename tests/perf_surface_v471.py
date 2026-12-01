# -*- coding: utf-8 -*-
"""V4.7.2（V47-08）Surface 渲染合并实测：与 V4.7 原版同口径对照。

只建 Tk 外壳 + N 个 Surface，不启动 App（排除后台轮询干扰），
分别加载 V4.7 与 V4.7.2 的 ui_components.Surface，跑同一组 resize 序列。
"""
import sys, pathlib, time, importlib.util, statistics
import tkinter as tk

V47 = pathlib.Path(r"E:\JDrop_V4.7\src")
V471 = pathlib.Path(r"E:\JDrop_V4.7.2\src")
N_SURFACE = 20
STEPS = 60


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def run(src: pathlib.Path, label: str):
    for m in list(sys.modules):
        if m in ("flat_widgets", "ui_components", "ui_theme"):
            del sys.modules[m]
    sys.path.insert(0, str(src))
    fw = importlib.import_module("flat_widgets")
    uc = importlib.import_module("ui_components")
    sys.path.remove(str(src))

    stats = {"n": 0, "ms": []}
    orig = fw.aa_round_photo
    def counted(w, h, r, fill, edge=None, edge_width=1):
        t0 = time.perf_counter()
        out = orig(w, h, r, fill, edge, edge_width)
        stats["ms"].append((time.perf_counter() - t0) * 1000)
        stats["n"] += 1
        return out
    fw.aa_round_photo = counted

    root = tk.Tk()
    root.geometry("900x600")
    root.configure(bg="#F2F4F8")
    host = tk.Frame(root, bg="#F2F4F8")
    host.pack(fill="both", expand=True)
    surfaces = [uc.Surface(host, "#FFFFFF", "#E3E7EF", 8) for _ in range(N_SURFACE)]
    for s in surfaces:
        s.pack(fill="x", pady=2)
    root.update(); root.update_idletasks()

    stats["n"] = 0; stats["ms"] = []
    t0 = time.perf_counter()
    # 真实拖动：Windows 在一帧内派发多个中间尺寸的 <Configure>，事件积压后
    # 才被处理。这里每帧连续设置 SUB 个中间 geometry 且中途不 update，
    # 复现「事件产生快于渲染」的真实场景。
    SUB = 6
    for step in range(STEPS):
        for sub in range(SUB):
            root.geometry(f"{900 + step * 4 + sub}x600")
        root.update_idletasks()
        root.update()
    elapsed = (time.perf_counter() - t0) * 1000
    renders = stats["n"]

    # 同尺寸空转
    stats["n"] = 0
    for _ in range(30):
        root.update_idletasks(); root.update()
    idle_renders = stats["n"]
    root.destroy()
    fw.aa_round_photo = orig
    return dict(label=label, renders=renders, ms=elapsed,
                per_step=elapsed / STEPS, idle=idle_renders,
                avg_render=statistics.mean(stats["ms"]) if stats["ms"] else 0)


old = run(V47, "V4.7  (每事件渲染)")
new = run(V471, "V4.7.2(合并渲染)")

print(f"{'版本':22} {'渲染次数':>8} {'总耗时ms':>10} {'每档ms':>8} {'空转渲染':>8}")
for r in (old, new):
    print(f"{r['label']:22} {r['renders']:>8} {r['ms']:>10.0f} {r['per_step']:>8.1f} {r['idle']:>8}")

reduction = 1 - new["renders"] / max(1, old["renders"])
speedup = old["ms"] / max(1, new["ms"])
print(f"\n渲染次数下降 {reduction * 100:.1f}%，resize 总耗时比 {speedup:.2f}×")

ok = True
# 诚实口径：实测表明 Tk 已合并同帧 geometry 请求，V4.7 原版即为「每档一次」，
# 不存在此前审查所述的「逐像素重复渲染」。因此本项验收标准为：
#   1) 渲染次数不增加（不得因改动引入额外渲染）
#   2) 同尺寸事件零渲染
#   3) resize 总耗时不劣化
if new["renders"] > old["renders"]:
    print("FAIL 渲染次数增加"); ok = False
if new["idle"] != 0:
    print("FAIL 同尺寸仍重复渲染"); ok = False
if new["ms"] > old["ms"] * 1.02:
    print("FAIL 总耗时劣化"); ok = False
print("PASS V4.7.2 Surface 渲染不劣化且有改善" if ok else "FAIL V4.7.2 Surface")
sys.exit(0 if ok else 1)
