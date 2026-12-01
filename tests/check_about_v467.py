# -*- coding: utf-8 -*-
"""V4.6.7 关于页 + 更新日志窗口 实测与截图。"""
import sys, tempfile, threading, time
from pathlib import Path
from PIL import ImageGrab

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base / "src"))
import lan_drop as app

OUT = base / "tests"
with tempfile.TemporaryDirectory() as directory:
    for key in vars(app).copy():
        if key.endswith("_PATH") and isinstance(getattr(app, key), Path):
            setattr(app, key, Path(directory) / key)
    app.App._setup_tray = lambda _: None
    app.start_http_server = lambda ctx: (type("S", (), {"shutdown": lambda s: None,
                                                        "server_close": lambda s: None})(), 0)
    app.DiscoveryService.start = lambda _: None
    root = app.Root()
    errors = []
    root.report_callback_exception = lambda _, error, __: errors.append(error)
    app.install_exception_hooks(root)
    ui = app.App(root)
    root.attributes("-topmost", True)
    root.geometry("1280x800+60+40")
    root.update()

    assert app.APP_VERSION == "V4.6.7", app.APP_VERSION
    assert app.CHANGELOG and app.CHANGELOG[0][0] == "V4.6.7"
    assert len(app.CHANGELOG) >= 15, len(app.CHANGELOG)
    # 版权三处
    assert "小囧同学" in app.COPYRIGHT

    # 关于页
    ui._show_about()
    root.update()
    about = next(w for w in root.winfo_children()
                 if isinstance(w, app.tk.Toplevel) and w.title().startswith("关于"))
    about.attributes("-topmost", True)
    root.update(); about.update()
    about.lift(); root.update(); time.sleep(0.3); about.update()
    x, y = about.winfo_rootx(), about.winfo_rooty()
    w, h = about.winfo_width(), about.winfo_height()
    ImageGrab.grab(bbox=(x - 8, y - 36, x + w + 8, y + h + 8)).save(OUT / "17_关于_V4.6.7.png")
    print("about size", w, h)

    # 更新日志
    ui._show_changelog(about)
    root.update()
    log_win = next(w for w in root.winfo_children()
                   if isinstance(w, app.tk.Toplevel) and "更新日志" in w.title())
    log_win.attributes("-topmost", True)
    root.update(); log_win.update()
    log_win.lift(); root.update(); time.sleep(0.3); log_win.update()
    x, y = log_win.winfo_rootx(), log_win.winfo_rooty()
    w, h = log_win.winfo_width(), log_win.winfo_height()
    ImageGrab.grab(bbox=(x - 8, y - 36, x + w + 8, y + h + 8)).save(OUT / "18_更新日志_V4.6.7.png")
    def find_widgets(widget, cls):
        found = []
        for c in widget.winfo_children():
            if c.winfo_class() == cls:
                found.append(c)
            found.extend(find_widgets(c, cls))
        return found
    txt = find_widgets(log_win, "Text")[0]
    body = txt.get("1.0", "end")
    for ver in ("V4.6.7", "V4.6.6", "V4.5.1", "V4.2.x", "V4.1", "V4.0", "V3.3", "V1.0"):
        assert ver in body, ver
    assert txt.cget("state") == "disabled"
    print("log size", w, h, "chars", len(body))
    log_win.destroy()
    about.destroy()
    root.update()
    assert not errors, errors
    print("PASS: about page with changelog button, changelog window renders all versions, no tk errors")
    root.destroy()
