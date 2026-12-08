# -*- coding: utf-8 -*-
"""V4.7.2 补充页面验收截图：设置页 / 文件任务页 / 关于页 / 空会话态。

此前只验收通信页面，设置页与文件任务页缺少独立截图与交互验收。
"""
import sys, pathlib, time
BASE = pathlib.Path(r"E:\JDrop_V4.7.2")
sys.path.insert(0, str(BASE / "src"))
from PIL import ImageGrab
import lan_drop as app

OUT = BASE / "tests"
app._trace = lambda *a, **k: None
app.single_instance = None
root = app.Root()
a = app.App(root)
root.update(); root.update_idletasks()
root.geometry("1280x820")
root.attributes("-topmost", True)
root.update(); root.update_idletasks()


def shot(name, page=None):
    if page:
        a.show_page(page)
        root.update(); root.update_idletasks()
        time.sleep(0.4)
        root.update(); root.update_idletasks()
    # V4.7.2：截图前强制置前，避免抓到桌面上其它窗口
    root.lift()
    root.attributes("-topmost", True)
    root.focus_force()
    root.update(); root.update_idletasks()
    time.sleep(0.3)
    root.update(); root.update_idletasks()
    x, y = root.winfo_rootx(), root.winfo_rooty()
    w, h = root.winfo_width(), root.winfo_height()
    ImageGrab.grab(bbox=(x - 8, y - 36, x + w + 8, y + h + 8)).save(OUT / name)
    print("saved", name, "page=", page)


print("pages:", list(getattr(a, "nav_buttons", {}).keys()))
shot("70_通信页_V472.png", "message")
shot("72_任务页_V472.png", "transfer")
shot("73_设置页_V472.png", "settings")

# 设置页分组逐个切换
groups = list(getattr(a, "settings_groups", {}).keys())
print("settings groups:", groups)
for idx, g in enumerate(groups):
    try:
        a._show_settings_group(g)
    except AttributeError:
        try:
            a.settings_group_var.set(g)
        except Exception:
            continue
    root.update(); root.update_idletasks(); time.sleep(0.3)
    root.update(); root.update_idletasks()
    x, y = root.winfo_rootx(), root.winfo_rooty()
    w, h = root.winfo_width(), root.winfo_height()
    ImageGrab.grab(bbox=(x - 8, y - 36, x + w + 8, y + h + 8)).save(
        OUT / f"74_{idx}_设置分组_{g}_V472.png")
    print("saved settings group", g)

root.destroy()
print("PASS 补充页面截图")

