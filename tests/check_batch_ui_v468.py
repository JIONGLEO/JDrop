# -*- coding: utf-8 -*-
"""V4.6.8 多选同事面板扁平化截图验证。"""
import sys, tempfile, time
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
    app.start_http_server = lambda ctx: (type("S", (), {"shutdown": lambda s: None, "server_close": lambda s: None})(), 0)
    app.DiscoveryService.start = lambda _: None
    root = app.Root()
    errors = []
    root.report_callback_exception = lambda _, error, __: errors.append(error)
    app.install_exception_hooks(root)
    ui = app.App(root)
    names = ["leo苹果mac", "梁会苗", "张桂艳", "李超亮", "江嘉龙", "钟玉良"]
    peers = [{"id": f"peer-{i}", "name": names[i], "ip": f"192.168.121.{124+i}",
              "port": 8765, "mode": app.POLICY_OPEN, "last": time.time()} for i in range(6)]
    ui.discovery.snapshot = lambda: peers
    root.attributes("-topmost", True)
    root.geometry("1280x800+60+40")
    ui.show_page("message")
    root.update()
    ui._toggle_batch_panel()
    root.update()
    # 选中前两人，展示选中态
    picks = list(ui._batch_pick.values())
    picks[0][0].set(True)
    picks[2][0].set(True)
    ui._batch_selection_changed()
    root.update(); time.sleep(0.3); root.update()
    ImageGrab.grab(bbox=(root.winfo_rootx(), root.winfo_rooty(),
                         root.winfo_rootx()+root.winfo_width(),
                         root.winfo_rooty()+root.winfo_height())).save(OUT / "22_多选同事_扁平_V4.6.8.png")
    assert ui.batch_count["text"] == "已选择 2 人", ui.batch_count["text"]
    assert len(ui._communication_targets()) == 2
    # 全选
    ui.batch_all.set(True)
    ui._select_batch(True)
    root.update()
    assert len(ui._communication_targets()) == 6
    ImageGrab.grab(bbox=(root.winfo_rootx(), root.winfo_rooty(),
                         root.winfo_rootx()+root.winfo_width(),
                         root.winfo_rooty()+root.winfo_height())).save(OUT / "23_多选同事_全选_V4.6.8.png")
    assert not errors, errors
    print("PASS: flat batch multi-select panel, selection + select-all work, no tk errors")
    root.destroy()