# -*- coding: utf-8 -*-
"""V4.6.11 进程内 UI 交互：在 App 实例上打开会话 + emoji 选择器，PrintWindow 截图。"""
import sys, os, time, ctypes, subprocess
from pathlib import Path
SRC = Path(r"E:\JDrop_V4.7.2\src")
OUT = Path(r"E:\JDrop_V4.7.2\tests")
sys.path.insert(0, str(SRC))
os.chdir(SRC)
u = ctypes.windll.user32

import lan_drop as ld

# 隔离数据目录，避免污染真实数据
import tempfile
tmp = Path(tempfile.mkdtemp(prefix="ld469_"))
for name in dir(ld):
    if name.endswith("_PATH"):
        setattr(ld, name, tmp / Path(getattr(ld, name)).name)
ld.App._setup_tray = lambda self: None
ld.App.start_http_server = lambda self: None
ld.DiscoveryService.start = lambda self: None

root = ld.Root()
app = ld.App(root)

def shot(widget, name):
    widget.update_idletasks(); widget.update()
    hwnd = widget.winfo_id()
    # 顶层用 GetParent 取真正窗口句柄
    hwnd = u.GetParent(hwnd) or hwnd
    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]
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
    from PIL import Image
    Image.frombuffer("RGB", (w, h), buf, "raw", "BGRX", 0, 1).save(OUT / name)
    g.DeleteObject(bmp); g.DeleteDC(mdc); u.ReleaseDC(hwnd, hdc)

def step():
    try:
        # 1) 打开 emoji 选择器
        app.show_page("message")
        root.update()
        btn = None
        for w in app.root.winfo_children():
            pass
        # 找 smile 图标按钮
        from ui_components import FlatNavButton
        app._show_emoji_picker(app.msg_text)
        root.update()
        popup = app._emoji_picker
        assert popup is not None and popup.winfo_exists()
        time.sleep(0.3)
        shot(popup, "31_emoji选择器_V471.png")
        # 搜索"笑"
        app._emoji_search_entry.insert(0, "笑")
        root.update(); time.sleep(0.2)
        shot(popup, "32_emoji搜索_V471.png")
        # 2) 插入 emoji 并测试删除
        popup.destroy(); app._emoji_picker = None
        app.msg_text.insert("1.0", "hi😀👨‍👩‍👧‍👦")
        app.msg_text.mark_set("insert", "end-1c")
        app._composer_backspace(None)
        assert app.msg_text.get("1.0", "end-1c") == "hi😀", repr(app.msg_text.get("1.0", "end-1c"))
        app._composer_backspace(None)
        assert app.msg_text.get("1.0", "end-1c") == "hi"
        print("PASS in-app emoji backspace")
        # 3) 会话切换：打开两个会话，验证 frame 不销毁
        peers = [k for k in app.messages.store.get("conversations", {})][:2]
        if len(peers) >= 2:
            app._open_conversation(peers[0]); root.update()
            f1 = app.msg_chat_frame; id1 = str(f1)
            app._open_conversation(peers[1]); root.update()
            f2 = app.msg_chat_frame
            app._open_conversation(peers[0]); root.update()
            assert str(app.msg_chat_frame) == id1 and app.msg_chat_frame is f1, "会话 frame 未复用"
            assert f2.winfo_exists(), "另一会话 frame 被销毁"
            print("PASS chat view reuse")
        else:
            print("SKIP chat view reuse (need 2 conversations), have", len(peers))
        shot(root, "33_主窗口_会话_V471.png")
    finally:
        root.after(200, root.destroy)

root.after(600, step)
root.mainloop()
print("DONE")
