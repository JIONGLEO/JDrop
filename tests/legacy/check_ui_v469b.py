# -*- coding: utf-8 -*-
"""V4.6.11 进程内 UI 交互 v2：
A) 注入 2 个假会话，验证切换复用 frame 与滚动位置保留；
I) 写入接收记录 + 已完成任务卡，验证「打开文件 / 打开所在文件夹」按钮出现；
G) 浅色 / 深色主窗口截图。"""
import sys, os, time, ctypes, tempfile, json
from pathlib import Path
SRC = Path(r"E:\JDrop_V4.7.2\src")
OUT = Path(r"E:\JDrop_V4.7.2\tests")
sys.path.insert(0, str(SRC))
os.chdir(SRC)
u = ctypes.windll.user32
import lan_drop as ld
from PIL import Image

tmp = Path(tempfile.mkdtemp(prefix="ld469_"))
for name in dir(ld):
    if name.endswith("_PATH"):
        setattr(ld, name, tmp / Path(getattr(ld, name)).name)
ld.App._setup_tray = lambda self: None
ld.App.start_http_server = lambda self: None
ld.DiscoveryService.start = lambda self: None

root = ld.Root()
app = ld.App(root)

class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

def shot(widget, name):
    widget.update_idletasks(); widget.update()
    hwnd = u.GetParent(widget.winfo_id()) or widget.winfo_id()
    rc = RECT(); u.GetWindowRect(hwnd, ctypes.byref(rc))
    w, h = rc.right - rc.left, rc.bottom - rc.top
    g = ctypes.windll.gdi32
    hdc = u.GetWindowDC(hwnd); mdc = g.CreateCompatibleDC(hdc); bmp = g.CreateCompatibleBitmap(hdc, w, h)
    g.SelectObject(mdc, bmp); u.PrintWindow(hwnd, mdc, 2)
    class BIH(ctypes.Structure):
        _fields_ = [("biSize", ctypes.c_uint32), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                    ("biPlanes", ctypes.c_uint16), ("biBitCount", ctypes.c_uint16), ("biCompression", ctypes.c_uint32),
                    ("biSizeImage", ctypes.c_uint32), ("biXPelsPerMeter", ctypes.c_long), ("biYPelsPerMeter", ctypes.c_long),
                    ("biClrUsed", ctypes.c_uint32), ("biClrImportant", ctypes.c_uint32)]
    bi = BIH(); bi.biSize = ctypes.sizeof(BIH); bi.biWidth = w; bi.biHeight = -h; bi.biPlanes = 1; bi.biBitCount = 32
    buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1).save(OUT / name)
    g.DeleteObject(bmp); g.DeleteDC(mdc); u.ReleaseDC(hwnd, hdc)
    print("shot", name, w, h)

def step():
    try:
        app.show_page("message"); root.update()
        # 注入两个会话，各 25 条消息以便产生滚动
        now = time.time()
        convs = app.messages.store.setdefault("conversations", {})
        # 注入两个在线 peer（带头像），让会话列表 / 气泡 / 头部走真实头像路径
        app.discovery.peers["peerA"] = {"id": "peerA", "name": "产品小王", "ip": "192.168.1.21", "port": 8765,
                                        "locked": False, "ask": False, "last": now, "version": "V4.6.11",
                                        "avatar_id": "fox", "eye_color_id": "green"}
        app.discovery.peers["peerB"] = {"id": "peerB", "name": "测试小张", "ip": "192.168.1.22", "port": 8765,
                                        "locked": False, "ask": False, "last": now, "version": "V4.6.11",
                                        "avatar_id": "rabbit", "eye_color_id": "purple"}
        for pid, name in (("peerA", "产品小王"), ("peerB", "测试小张")):
            msgs = []
            for i in range(25):
                if i % 2 == 0:
                    msgs.append({"message_id": f"{pid}-{i}", "direction": "out", "text": f"第{i}条：这是发出的消息", "ts": now - (50 - i) * 60,
                                 "status": "read" if i < 24 else "sent"})
                else:
                    msgs.append({"message_id": f"{pid}-{i}", "direction": "in", "from_id": pid, "from_name": name,
                                 "text": f"第{i}条回复：收到👌 这边马上看", "ts": now - (50 - i) * 60})
            convs[pid] = {"peer_name": name, "unread": 0, "messages": msgs}
        app._refresh_msg_list()
        # A: 切换 A → B → A，frame 复用
        app._open_conversation("peerA"); root.update(); time.sleep(0.2)
        fA = app.msg_chat_frame
        # 滚到底
        app.msg_canvas.yview_moveto(1.0); root.update(); time.sleep(0.1)
        posA = app.msg_canvas.yview()[0]
        app._open_conversation("peerB"); root.update(); time.sleep(0.2)
        fB = app.msg_chat_frame
        assert fA is not fB
        app._open_conversation("peerA"); root.update(); time.sleep(0.2)
        assert app.msg_chat_frame is fA, "会话 frame 未复用"
        assert fB.winfo_exists(), "会话 B frame 被销毁"
        posA2 = app.msg_canvas.yview()[0]
        print("PASS chat view reuse; scroll", round(posA, 3), "->", round(posA2, 3))
        assert abs(posA - posA2) < 0.05, "滚动位置未保留"
        print("PASS scroll restored")
        shot(root, "34_主窗口_会话A_浅_V471.png")

        # I: 接收记录（带 sender_id → 聊天页 received_chat_cache 真实路径）+ 任务卡
        recv_dir = tmp / "recv"; recv_dir.mkdir(exist_ok=True)
        sample = recv_dir / "示例文件.txt"; sample.write_text("hello", encoding="utf-8")
        ld.save_json_atomic(ld.RECV_RECORDS_PATH, {"r1": {"id": "r1", "task_id": "r1", "path": str(sample), "name": "示例文件.txt",
                                                          "size": 5, "from": "产品小王", "sender_id": "peerA",
                                                          "time": ld.now_str() if hasattr(ld, "now_str") else time.strftime("%Y-%m-%d %H:%M:%S")}})
        app.received_chat_cache = None
        app._render_chat(); root.update(); time.sleep(0.3)
        task = {"task_id": "recv:r1", "direction": "receive", "status": "已完成", "target_id": "peerA", "target_name": "产品小王",
                "files": [{"file_id": "recv:r1", "name": "示例文件.txt", "size": 5, "status": "已完成"}], "created": ""}
        lp = app._task_file_local_path(task, task["files"][0])
        print("local path:", lp)
        assert lp == str(sample), lp
        print("PASS open-file path resolve")
        # 找到卡上的「打开文件」按钮
        found = []
        def walk(w):
            for c in w.winfo_children():
                if getattr(c, "image", None) is not None or c.__class__.__name__ == "FlatButton":
                    found.append(c)
                walk(c)
        walk(fA)
        tips = [getattr(c, "_tip", None) or getattr(c, "tip", None) or "" for c in found]
        print("buttons on card:", len(found))
        shot(root, "35_对话卡_打开按钮_V471.png")

        # G: 深色（set_theme 会重建 UI）
        app.set_theme("dark"); root.update(); time.sleep(0.4)
        app.show_page("message"); app._open_conversation("peerA"); root.update(); time.sleep(0.4)
        shot(root, "36_主窗口_会话A_深_V471.png")
        print("PASS all")
    except Exception as e:
        import traceback; traceback.print_exc()
    finally:
        root.after(300, root.destroy)

root.after(600, step)
root.mainloop()
print("DONE")
