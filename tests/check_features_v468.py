# -*- coding: utf-8 -*-
"""V4.6.11 功能专项回归：B 复合键 / C 扁平组件与双平台 token / D 签名 / E 版本 / F 防火墙 / G 强杀。"""
import sys, tempfile
from pathlib import Path

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base / "src"))
import lan_drop as app
import ui_theme
import firewall_tools as ft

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
    root.update()

    # G：旧版确认框已删除，启动直接强杀
    assert not hasattr(app, "_confirm_upgrade"), "旧版确认框应已移除"

    # B1：隐藏 Treeview 已彻底移除
    assert not hasattr(ui, "transfer_tree"), "transfer_tree 应已移除"
    assert getattr(ui, "transfer_selection", "missing") is None

    # B2：同一 file_id 发多个目标 → 复合键不冲突
    visible = [({"task_id": "t1"}, {"file_id": "fA"}),
               ({"task_id": "t2"}, {"file_id": "fA"})]
    keys = {f"{t['task_id']}:{f['file_id']}" for t, f in visible}
    assert keys == {"t1:fA", "t2:fA"}, keys
    ui.tasks = {"t1": {"task_id": "t1", "files": [{"file_id": "fA"}]},
                "t2": {"task_id": "t2", "files": [{"file_id": "fA"}]}}
    ui.transfer_selection = "t1:fA"
    t, fid = ui._selected_task()
    assert t["task_id"] == "t1" and fid == "fA"
    ui.transfer_selection = "t2:fA"
    t, fid = ui._selected_task()
    assert t["task_id"] == "t2" and fid == "fA"
    ui.transfer_selection = "bad"
    assert ui._selected_task() == (None, None)

    # C：双平台 token + 扁平行列表
    if sys.platform == "darwin":
        assert ui_theme.LIGHT_PALETTE["PRIMARY"] == "#007AFF"
        assert ui_theme.DARK_PALETTE["PRIMARY"] == "#0A84FF"
        assert ui_theme.RADIUS == 8
    else:
        assert ui_theme.LIGHT_PALETTE["PRIMARY"] == "#3370FF"
        assert ui_theme.RADIUS == 6
    pal = {k: getattr(app, k) for k in ("CARD", "TEXT", "PRIMARY", "SOFT_BG", "HOVER_BG", "BORDER", "MUTED")}
    lb = app.FlatListBox(root, pal, height=3)
    lb.insert("end", "甲"); lb.insert("end", "乙"); lb.insert("end", "丙")
    assert lb.size() == 3
    lb._select(1)
    assert lb.curselection() == (1,)
    lb.delete(1)
    assert lb.size() == 2 and lb.get(1) == "丙"
    lb.delete(0, "end")
    assert lb.size() == 0
    lb.destroy()

    # D：消息轻量签名
    m = {"message_id": "m1", "direction": "out", "text": "hi", "ts": 1, "status": "sent"}
    s1 = app.App._msg_sig(m)
    assert app.App._msg_sig(dict(m)) == s1
    assert app.App._msg_sig(dict(m, status="read")) != s1
    assert app.App._msg_sig(dict(m, targets={"p": "sent"})) != s1

    # E：对方版本解析
    peer = ui.discovery._peer_from_message(
        {"id": "peerX", "name": "X", "port": 8765, "version": "V4.7.2"},
        ("192.168.1.50", 39876))
    assert peer and peer["version"] == "V4.7.2"
    peer2 = ui.discovery._peer_from_message(
        {"id": "peerY", "name": "Y", "port": 8765}, ("192.168.1.51", 39876))
    assert peer2 and peer2["version"] == ""

    # F：防火墙工具就绪
    assert callable(ft.windows_apply_firewall)
    assert callable(ft.mac_apply_firewall)
    assert callable(ft.mac_open_local_network_settings)
    assert isinstance(ft.windows_network_categories(), list)
    assert hasattr(ui, "_one_click_firewall") and hasattr(ui, "_export_network_report")

    root.update()
    assert not errors, errors
    print("PASS: V4.7 B/C/D/E/F/G feature regression, no tk errors")
    root.destroy()