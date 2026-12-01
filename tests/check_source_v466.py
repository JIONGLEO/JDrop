import ctypes
import sys, tempfile, time
from ctypes import wintypes
from unittest.mock import patch
from pathlib import Path
from PIL import ImageGrab

base = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(base / "src"))
import lan_drop as app

with tempfile.TemporaryDirectory() as directory:
    for key in vars(app).copy():
        if key.endswith("_PATH") and isinstance(getattr(app, key), Path):
            setattr(app, key, Path(directory) / key)
    app.App._setup_tray = lambda _: None
    import http.client, threading
    def test_server(ctx):
        server = app.ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(ctx))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server, server.server_port
    app.start_http_server = test_server
    app.DiscoveryService.start = lambda _: None
    root = app.Root()
    errors = []
    root.report_callback_exception = lambda _, error, __: errors.append(error)
    ui = app.App(root)
    ui.messages._send_receipt = lambda *_args: None
    root.attributes("-topmost", True)
    root.geometry("1000x650+50+45")
    assert ui._current_page == "message" and len(ui.nav_buttons) == 3
    peers = [
        {"id": f"peer-{i}", "name": f"测试设备 {i}", "ip": f"192.168.1.{21+i}",
         "port": 8765, "mode": app.POLICY_OPEN, "last": time.time()}
        for i in range(2)
    ]
    duplicate = dict(peers[0], ip="192.168.2.30", last=time.time()-5)
    ui.discovery.snapshot = lambda: [*peers, duplicate]
    assert len(next(group for group in ui.discovery.snapshot_groups() if group["id"] == "peer-0")["endpoints"]) == 2
    assert ui.nav_avatar.cget("image")
    assert ui.nav_avatar.winfo_class() == "Label"
    # V4.7 H：导航按钮改为 FlatNavButton（Canvas 自绘，无框线）
    from ui_components import FlatNavButton
    assert isinstance(ui.nav_buttons["message"], FlatNavButton), ui.nav_buttons["message"].winfo_class()
    assert ui.nav_buttons["message"]._label == "通信"
    assert all(b._icon_source(True) is not None for b in ui.nav_buttons.values())
    with patch.object(app.simpledialog, "askstring", return_value="剪辑电脑"):
        ui._add_note(peers[0])
    assert app.load_config()["notes"]["peer-0"] == "剪辑电脑"
    assert "剪辑电脑" in ui.msg_list.rows["peer-0"].name.cget("text")
    assert ui.msg_list.rows["peer-0"].avatar.cget("image")
    with patch.object(app.simpledialog, "askstring", return_value=""):
        ui._add_note(peers[0])
    assert "测试设备 0" in ui.msg_list.rows["peer-0"].name.cget("text")
    original_image = ui.nav_avatar.cget("image")
    other_avatar = next(name.stem for name in (base / "resources/avatars").glob("*.svg")
                        if name.stem != ui.cfg["avatar_id"])
    ui._save_profile(ui.host_name, other_avatar, ui.cfg["eye_color_id"])
    assert ui.nav_avatar.cget("image") != original_image
    ui._refresh_msg_list()
    assert set(ui.msg_list.rows) == {"peer-0", "peer-1"}
    ui.msg_list.rows["peer-0"].invoke()
    ui.msg_text.insert("1.0", "测试")
    root.update()
    assert not ui.send_btn._disabled
    ui._toggle_batch_panel()
    ui._select_batch(True)
    assert len(ui._communication_targets()) == 2
    assert "群发" in ui.msg_chat_head_label["text"]
    ui._close_batch_panel()
    assert ui.msg_text.get("1.0", "end-1c") == "测试"
    ui._add_pending([str(Path(directory) / f"test-{i}.bin") for i in range(100)])
    root.update()
    assert ui.send_btn.winfo_ismapped()
    assert ui.send_btn.winfo_rooty() + ui.send_btn.winfo_height() <= root.winfo_rooty() + 650
    ui._clear_pending()
    assert not errors, errors
    # V4.6.8：卡片键改为复合键 task_id:file_id，按 file_id 后缀定位
    def find_card(fid):
        return next((k for k in ui.file_card_rows if k.endswith(":" + fid)), None)
    def has_card(fid):
        return any(k.endswith(":" + fid) for k in ui.file_card_rows)
    live = ui.tasks.create_task(
        "send", "peer-0", "测试设备 0", "192.168.1.21", 8765,
        [{"file_id": "live-file", "name": "产品宣传片_终版.mp4", "size": 3070901616, "done_bytes": 2211049163,
          "status": "传输中", "speed": 85983232, "eta": 10}], "")
    failed = ui.tasks.create_task(
        "send", "peer-1", "测试设备 1", "192.168.1.21", 8765,
        [{"file_id": "failed-file", "name": "测试文档.txt", "size": 1000, "done_bytes": 0,
          "status": "失败"}], "")
    ui.tasks.update(live["task_id"], status="传输中")
    ui.tasks.update(failed["task_id"], status=app.STATUS_FAILED)
    ui._select_file_tab()
    assert len(ui.file_card_rows) == 1 and find_card("live-file")
    ui.file_tab.set("失败任务")
    ui._select_file_tab()
    assert len(ui.file_card_rows) == 1 and find_card("failed-file")
    ui.file_search.set("不存在")
    assert not ui.file_card_rows
    ui.file_search.set("")
    ui.file_tab.set("正在传输")
    ui._select_file_tab()
    ui.file_type.set("文档")
    assert not ui.file_card_rows
    ui.file_type.set("全部文件类型")
    assert len(ui.file_card_rows) == 1 and find_card("live-file")
    prior_conversation = ui.msg_selected
    prior_input = ui.msg_text.get("1.0", "end-1c")
    ui.msg_search_var.set("192.168")
    prior_scroll = ui.msg_list.master.yview()
    ui._refresh_peers_now()
    assert ui.discovery._announce_now.is_set()
    assert "正在刷新" in ui.member_summary.cget("text")
    before, generation, _ = ui._peer_refresh
    ui.discovery.broadcast_generation += 1
    ui._peer_refresh = (before, generation, time.monotonic() - 1)
    ui._finish_peer_refresh()
    assert "未发现新设备" in ui.status_var.get()
    assert ui.msg_selected == prior_conversation
    assert ui.msg_text.get("1.0", "end-1c") == prior_input
    assert ui.msg_search_var.get() == "192.168"
    assert ui.msg_list.master.yview() == prior_scroll
    ui.msg_search_var.set("")
    output = base / "tests" / "screenshots_V4.6.6"
    output.mkdir(exist_ok=True, parents=True)
    get_ancestor = ctypes.windll.user32.GetAncestor
    get_ancestor.argtypes = (wintypes.HWND, wintypes.UINT)
    get_ancestor.restype = wintypes.HWND
    def screenshot(widget, name):
        root.update()
        hwnd = get_ancestor(widget.winfo_id(), 2)
        ImageGrab.grab(window=hwnd).save(output / f"{name}.png")
    photo = ui._emoji_photo("😊")
    assert photo is not None
    colors = {photo._PhotoImage__photo.get(x, y)
              for x in range(photo.width()) for y in range(photo.height())}
    assert any(red > blue + 30 and green > blue + 20 for red, green, blue in colors)
    picker_anchor = ui.send_btn
    ui._show_emoji_picker(picker_anchor)
    root.update()
    assert ui._emoji_picker.winfo_exists()
    # V4.7 C：选择器重写为 分类 + 搜索 + 最近 + 肤色；默认「最近」8 个，搜索命中应非空
    assert ui._emoji_state["cat"] == "最近" and len(ui._emoji_grid.winfo_children()) == 8
    ui._emoji_search_entry.insert(0, "笑")
    root.update()
    assert 1 <= len(ui._emoji_grid.winfo_children()) <= len(app.MSG_EMOJIS)
    screenshot(ui._emoji_picker, "彩色表情")
    ui._emoji_picker.destroy()
    widget = ui._message_body(ui.msg_chat_frame, "你好 😊", app.CARD, app.TEXT)
    assert widget.image_names()
    widget.destroy()
    ui._show_settings_group("接收与传输")
    new_dir = str(Path(directory) / "新接收目录")
    with patch.object(app.filedialog, "askdirectory", return_value=new_dir):
        ui._change_dir()
    assert ui.receive_folder_label.cget("text") == new_dir
    assert ui.cfg["share_dir"] == new_dir and app.load_config()["share_dir"] == new_dir
    assert ui._note_current_peer
    screenshot(root, "接收与传输")
    ui._show_settings_group("个人资料")
    screenshot(root, "个人资料")
    root.update()
    assert ui.profile_name["text"] == ui.host_name
    assert ui.profile_picture["image"]
    assert ui._settings_group == "个人资料"
    ui._show_settings_group("网络诊断与修复")
    ui._show_network_report("测试：UDP 与 TCP 独立状态")
    screenshot(root, "网络诊断")
    ui._show_settings_group("本机信息")
    until = time.monotonic() + 6
    while getattr(ui, "_hardware_pending", False) and time.monotonic() < until:
        root.update()
        time.sleep(.02)
    assert not ui._hardware_pending
    assert ui.hardware_values["system"].get() not in ("读取中…", "尚未读取", "无法读取")
    assert ui.hardware_values["ram"].get() not in ("读取中…", "无法读取")
    assert ui.hardware_values["disk"].get() != "读取中…"
    screenshot(root, "本机信息")
    ui._show_settings_group("个人资料")
    editor = ui._edit_profile()
    root.update()
    controls = [widget for group in editor.winfo_children() for widget in group.winfo_children()
                if isinstance(widget, app.FlatChoice)]
    assert controls[0].labels["cat"] == "小猫"
    controls[1]._choose("green")
    assert controls[1].get() == "green"
    editor.destroy()
    ui._show_settings_group("外观与常规")
    assert ui.cfg["auto_start"] and ui.auto_start_switch.on
    screenshot(root, "自动启动")
    with patch.object(ui, "_apply_auto_start") as register:
        ui._set_auto_start(False)
        register.assert_called_once_with(False)
        assert not app.load_config()["auto_start"]
    ui.show_page("message")
    ui._open_conversation("peer-0")
    ui.msg_list.rows["peer-0"].focus_force()
    root.update()
    assert ui.msg_list.rows["peer-0"].selected and ui.msg_list.rows["peer-0"]["background"] == app.SOFT_BG
    screenshot(root, "同事列表选中")
    ui.show_page("settings")
    from types import SimpleNamespace
    calls = []
    button = ui._btn(root, "测试按钮", lambda: calls.append("activated"))
    button.pack()
    root.update()
    button._press(SimpleNamespace(x=5, y=5))
    button._activate_pointer(SimpleNamespace(x=-1, y=5))
    assert not calls
    button._press(SimpleNamespace(x=5, y=5))
    button._activate_pointer(SimpleNamespace(x=5, y=5))
    assert calls == ["activated"]
    button._on_key_activate(SimpleNamespace(keysym="space"))
    assert calls == ["activated", "activated"]
    button.set_enabled(False)
    button._on_key_activate(SimpleNamespace(keysym="Return"))
    assert calls == ["activated", "activated"]
    button.destroy()
    # Incoming message while a settings view is selected creates an unread label and toast.
    accepted = ui.messages.add_incoming({
        "from_id": "peer-1", "from_name": "测试设备 1", "to_id": ui.cfg["device_id"],
        "message_id": "toast-461", "text": "你好 😊", "ts": time.time(),
    })
    assert accepted[0]
    # V4.7（项 10）：系统通知优先；测试里强制走回退浮窗以验证浮窗路径，
    # 同时记录系统通知确实被尝试（tag=会话）。
    import types as _types
    _notify_calls = []
    def _fake_async(title, body, tag="info", on_fail=None, conv=None):
        _notify_calls.append(tag)
        if on_fail:
            on_fail()
    app.system_notify = _types.SimpleNamespace(notify_async=_fake_async)
    with patch.object(app, "play_alert") as alert:
        ui._poll_events()
        alert.assert_called_once()
    root.update()
    assert _notify_calls, "系统通知未被尝试"
    assert ui.msg_list.rows["peer-1"].unread_badge.winfo_manager() == "place"
    # V4.7 H：导航角标改为 Canvas 自绘（tag="badge"），不再有 unread_badge 子控件
    assert ui.nav_buttons["message"].find_withtag("badge"), "导航消息角标未绘制"
    assert ui.notification_windows and ui.notification_windows[-1].winfo_exists()
    screenshot(ui.notification_windows[-1], "消息提醒")
    for notification in ui.notification_windows:
        notification.destroy()
    output = base / "tests" / "screenshots_V4.6.6"
    output.mkdir(exist_ok=True, parents=True)
    ui._open_conversation("peer-0")
    for key, name in (("message", "传输"), ("transfer", "文件"), ("settings", "设置")):
        ui.show_page(key)
        root.update()
        assert not errors, errors
        get_ancestor = ctypes.windll.user32.GetAncestor
        get_ancestor.argtypes = (wintypes.HWND, wintypes.UINT)
        get_ancestor.restype = wintypes.HWND
        hwnd = get_ancestor(root.winfo_id(), 2)
        ImageGrab.grab(window=hwnd).save(output / f"{name}.png")
    assert ui.shell.header.winfo_height() == 22  # V4.7：header 压缩为细状态条
    assert ui.nav_frame.winfo_width() == 64
    ui.show_page("message")
    left = ui.msg_search.master.master
    assert left.winfo_width() == 256
    assert (root.winfo_width(), root.winfo_height()) == (1000, 650)
    screenshot(root, "14_窗口_1000x650")
    root.geometry("1280x800+20+20")
    ui._open_conversation(None)
    screenshot(root, "01_通信_无会话")
    ui._open_conversation("peer-0")
    ui.messages.store["conversations"]["peer-0"] = {"unread": 0, "messages": [
        {"message_id": "ui-in", "direction": "in", "from_id": "peer-0", "text": "这份素材请发给我。", "ts": time.time()},
        {"message_id": "ui-out", "direction": "out", "text": "好的，我这就发。", "ts": time.time(),
         "status": "sent"}
    ]}
    ui.tasks.update(live["task_id"], created=time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time()+5)))
    ui._render_chat()
    root.update()
    assert ui.msg_search.master.master.winfo_width() == 260
    compact = next(iter(ui.msg_chat_frame.task_cards.values()))
    assert compact.winfo_width() == 380
    assert compact.winfo_rooty() > ui.msg_chat_frame.rows["ui-out"][1].winfo_rooty()
    screenshot(root, "02_通信_单聊")
    screenshot(root, "05_通信_文件传输卡片")
    ui.messages.store["conversations"]["peer-0"]["messages"].append(
        {"message_id": "ui-emoji", "direction": "out", "text": "收到 😊", "ts": time.time(), "status": "sent"})
    ui._render_chat()
    screenshot(root, "04_通信_文字与Emoji")
    screenshot(root, "15_窗口_1280x800")
    root.geometry("1920x1080+0+0")
    screenshot(root, "16_窗口_1920x1080")
    root.geometry("1280x800+20+20")
    held_chat_row = next(iter(ui.msg_chat_frame.task_cards.values()))
    held_file_row = ui.file_card_rows[find_card("live-file")]
    ui._refresh_transfer()
    ui._render_chat()
    assert next(iter(ui.msg_chat_frame.task_cards.values())) is held_chat_row
    assert ui.file_card_rows[find_card("live-file")] is held_file_row
    ui._toggle_batch_panel()
    ui._select_batch(True)
    assert ui.batch_count["text"] == "已选择 2 人"
    screenshot(root, "03_通信_多选群发")
    ui._close_batch_panel()
    with patch.object(app, "load_requests", return_value=[{
            "state": "等待确认", "from_id": "peer-0", "task_id": "fixture-request",
            "from_name": "测试设备 0", "files": [{"name": "待确认文件.mov"}]}]):
        ui._refresh_receive()
        assert "fixture-request" in ui.request_box.rows
        screenshot(root, "08_receive_request")
    ui.show_page("transfer")
    second = ui.tasks.create_task("receive", "peer-1", "剪辑工作站", "192.168.1.22", 8765,
        [{"file_id":"archive-file", "name":"拍摄原始素材.zip", "size":8804682956, "done_bytes":3345779523,
          "status":"传输中","speed":58720256,"eta":93}],"")
    ui.tasks.update(second["task_id"],status="传输中")
    ui._choose_file_tab("正在传输")
    assert ui.file_count["text"] == "正在进行 2 个任务"
    screenshot(root, "06_文件_正在传输")
    app.save_json_atomic(app.RECV_RECORDS_PATH, {"fixture": {
        "name":"测试已接收.mov", "time":"2026-11-30 10:00", "size":1024, "from":"测试成员",
        "path":new_dir}})
    ui._choose_file_tab("已接收")
    assert len(ui.history_widgets) == 1 and not ui.history_tree.winfo_ismapped()
    screenshot(root, "07_文件_已接收")
    ui._choose_file_tab("失败任务")
    screenshot(root, "08_文件_失败任务")
    ui.file_search.set("测试")
    ui.file_type.set("文档")
    ui._show_settings_group("局域网设备")
    ui.set_theme("dark")
    root.update()
    assert ui._settings_group == "局域网设备"
    assert (ui.file_tab.get(), ui.file_search.get(), ui.file_type.get()) == ("失败任务", "测试", "文档")
    ui.set_theme("light")
    root.update()
    for group, path in (("个人资料", "09_设置_个人资料"),
                        ("接收与传输", "10_设置_接收与传输"),
                        ("局域网设备", "11_设置_局域网设备"),
                        ("网络诊断与修复", "12_设置_网络诊断"),
                        ("外观与常规", "13_设置_外观与常规")):
        ui._show_settings_group(group)
        screenshot(root, path)
    peer_row = ui.member_box.rows["peer-0"]
    ui._refresh_members_page()
    assert ui.member_box.rows["peer-0"] is peer_row
    get_dpi = ctypes.windll.user32.GetDpiForWindow
    get_dpi.argtypes = (wintypes.HWND,)
    get_dpi.restype = wintypes.UINT
    dpi = get_dpi(get_ancestor(root.winfo_id(), 2))
    print(f"CAPTURE: Windows DPI {dpi}; layout 1280×800 and 1000×650")
    assert not errors, errors
    ui._set_policy(app.POLICY_OPEN)
    ui._show_settings_group("个人资料")
    root.update()
    assert ui.profile_health["text"] == "正常"
    ui._choose_file_tab("正在传输")
    ui.show_page("transfer")
    ui.file_search.set("")
    ui.file_type.set("全部文件类型")
    new_dir = str(Path(directory) / "rx")
    Path(new_dir).mkdir()
    ui.cfg["share_dir"] = new_dir
    payload = b"a" * (app.CHUNK_SIZE + 1)
    conn = http.client.HTTPConnection("127.0.0.1", ui.http_port, timeout=5)
    conn.putrequest("POST", "/upload")
    for key, value in {"X-File-Id":"roundtrip-466", "X-Task-Id":"real-task", "X-From-Id":"peer-0",
                       "X-From":"QA", "X-Size":str(len(payload)), "Content-Length":str(len(payload)),
                       "X-File-Name":"roundtrip.bin", "X-Sha256":app.hashlib.sha256(payload).hexdigest()}.items():
        conn.putheader(key,value)
    conn.endheaders()
    conn.send(payload[:-1])
    def wait_for(predicate):
        deadline = time.monotonic() + 8
        while not predicate() and time.monotonic() < deadline:
            root.update()
            time.sleep(.02)
        assert predicate()
    wait_for(lambda: has_card("recv:roundtrip-466") and
             ui.file_card_rows[find_card("recv:roundtrip-466")].parts[2].percent > 0)
    conn.send(payload[-1:])
    response = conn.getresponse()
    assert response.status == 200, response.read()
    response.read()
    conn.close()
    wait_for(lambda: not has_card("recv:roundtrip-466"))
    assert (Path(new_dir) / "roundtrip.bin").read_bytes() == payload
    ui._choose_file_tab("已接收")
    assert any(item["name"] == "roundtrip.bin" for item in ui._history_rows)
    ui.show_page("message")
    ui._open_conversation("peer-0")
    assert ("recv:real-task", "recv:roundtrip-466") in ui.msg_chat_frame.task_cards
    ui.http_server.shutdown()
    ui.http_server.server_close()
    assert not errors, errors
    root.destroy()
print("PASS: real HTTP loopback upload, live receive card, file contents, history and chat completion")
print("PASS: live hardware and disk, Chinese choices, selection, auto-start configuration; color emoji, path update, profile controls, unread toast and sound; refresh keeps selection/search/draft/scroll; 3 pages, default transfer, IP merge, note save/clear, avatars and navigation, chat and batch drafts, 100 attachments")
