"""V4.6.9 D：现代线性图标集（24 网格、2px 圆头描边、4x 超采样抗锯齿）。

每个图标是一组绘制指令：
  ("l", [(x,y), ...])            折线（圆头、圆角连接）
  ("a", (x1,y1,x2,y2), start, end) 椭圆弧
  ("c", (cx,cy), r)              空心圆
  ("d", (cx,cy), r)              实心圆点
  ("r", (x1,y1,x2,y2), radius)   圆角矩形（描边）
"""
import math
import tkinter as tk
from PIL import Image, ImageDraw, ImageTk

# 线宽（24 网格单位）
STROKE = 2.0

ICONS = {
    # ---- 导航 ----
    "chat": [
        ("r", (3, 4, 21, 18), 5),
        ("l", [(8, 18), (6, 21)]),
        ("l", [(8, 9.5), (16, 9.5)]),
        ("l", [(8, 13), (13, 13)]),
    ],
    "folder": [
        ("l", [(3, 7), (3, 18), (3, 18)]),
        ("l", [(3, 18), (3, 6.5), (3, 6.5)]),
        ("l", [(3, 6.5), (9, 6.5), (11.5, 9.5), (21, 9.5), (21, 18.5), (3, 18.5)]),
    ],
    "settings": [
        ("c", (12, 12), 3.2),
        ("a", (3, 3, 21, 21), 0, 360),
        ("l", [(12, 2.5), (12, 5.5)]), ("l", [(12, 18.5), (12, 21.5)]),
        ("l", [(2.5, 12), (5.5, 12)]), ("l", [(18.5, 12), (21.5, 12)]),
        ("l", [(5.3, 5.3), (7.4, 7.4)]), ("l", [(16.6, 16.6), (18.7, 18.7)]),
        ("l", [(5.3, 18.7), (7.4, 16.6)]), ("l", [(16.6, 7.4), (18.7, 5.3)]),
    ],
    # ---- 文件 / 传输 ----
    "file": [
        ("l", [(6, 3), (14, 3), (19, 8), (19, 21), (6, 21), (6, 3)]),
        ("l", [(14, 3), (14, 8), (19, 8)]),
    ],
    "video": [
        ("r", (3, 5, 15, 19), 3),
        ("l", [(15, 10), (21, 6.5), (21, 17.5), (15, 14)]),
    ],
    "archive": [
        ("r", (3, 4, 21, 20), 3),
        ("l", [(3, 9.5), (21, 9.5)]),
        ("l", [(9, 13.5), (15, 13.5)]),
    ],
    "send": [
        ("l", [(4, 12), (20, 4), (14, 20), (11, 13.5), (4, 12)]),
        ("l", [(11, 13.5), (20, 4)]),
    ],
    "download": [
        ("l", [(12, 4), (12, 15)]),
        ("l", [(7, 10.5), (12, 15.5), (17, 10.5)]),
        ("l", [(4, 19), (20, 19)]),
    ],
    "upload": [
        ("l", [(12, 16), (12, 5)]),
        ("l", [(7, 9.5), (12, 4.5), (17, 9.5)]),
        ("l", [(4, 19), (20, 19)]),
    ],
    "external": [
        ("l", [(14, 4), (20, 4), (20, 10)]),
        ("l", [(20, 4), (11, 13)]),
        ("l", [(18, 14), (18, 19), (5, 19), (5, 6), (10, 6)]),
    ],
    "refresh": [
        ("a", (4, 4, 20, 20), 35, 320),
        ("l", [(20, 4), (20, 9.5), (14.5, 9.5)]),
    ],
    "check": [
        ("l", [(5, 12.5), (10, 17.5), (19, 7)]),
    ],
    "close": [
        ("l", [(6, 6), (18, 18)]), ("l", [(18, 6), (6, 18)]),
    ],
    "plus": [
        ("l", [(12, 5), (12, 19)]), ("l", [(5, 12), (19, 12)]),
    ],
    "minus": [
        ("l", [(5, 12), (19, 12)]),
    ],
    "search": [
        ("c", (10.5, 10.5), 6.5),
        ("l", [(15.5, 15.5), (20.5, 20.5)]),
    ],
    "copy": [
        ("r", (8, 8, 20, 20), 2.5),
        ("l", [(16, 6), (6, 6), (6, 16)]),
    ],
    "smile": [
        ("c", (12, 12), 9),
        ("a", (8, 8.5, 16, 15.5), 20, 160),
        ("d", (9, 9.5), 1.1), ("d", (15, 9.5), 1.1),
    ],
    "pin": [
        ("l", [(9, 4), (15, 4), (15, 10), (18, 13), (18, 15), (6, 15), (6, 13), (9, 10), (9, 4)]),
        ("l", [(12, 15), (12, 21)]),
    ],
    "info": [
        ("c", (12, 12), 9),
        ("l", [(12, 11), (12, 16.5)]),
        ("d", (12, 7.5), 1.1),
    ],
    "warning": [
        ("l", [(12, 3.5), (22, 20.5), (2, 20.5), (12, 3.5)]),
        ("l", [(12, 10), (12, 14.5)]),
        ("d", (12, 17.5), 1.1),
    ],
    "trash": [
        ("l", [(4, 7), (20, 7)]),
        ("l", [(9, 7), (9, 4), (15, 4), (15, 7)]),
        ("l", [(6, 7), (7, 21), (17, 21), (18, 7)]),
        ("l", [(10, 11), (10, 17)]), ("l", [(14, 11), (14, 17)]),
    ],
    "edit": [
        ("l", [(4, 20), (4, 16), (15.5, 4.5), (19.5, 8.5), (8, 20), (4, 20)]),
        ("l", [(13.5, 6.5), (17.5, 10.5)]),
    ],
    "link": [
        ("a", (3, 8, 13, 18), 90, 270),
        ("a", (11, 6, 21, 16), 270, 90),
        ("l", [(9, 15), (15, 9)]),
    ],
    "shield": [
        ("l", [(12, 3), (20, 6), (20, 12), (12, 21), (4, 12), (4, 6), (12, 3)]),
        ("l", [(8.5, 12), (11, 14.5), (15.5, 9.5)]),
    ],
    "bell": [
        ("l", [(6, 16), (6, 11), (8, 6), (12, 4.5), (16, 6), (18, 11), (18, 16)]),
        ("l", [(4, 16), (20, 16)]),
        ("a", (10, 17, 14, 21), 0, 180),
    ],
    "wifi": [
        ("a", (3, 6, 21, 24), 225, 315),
        ("a", (7, 10, 17, 20), 225, 315),
        ("d", (12, 17), 1.4),
    ],
    "user": [
        ("c", (12, 8), 4),
        ("a", (4, 14, 20, 30), 180, 360),
    ],
    "users": [
        ("c", (9, 8.5), 3.5),
        ("a", (2.5, 14, 15.5, 28), 180, 360),
        ("l", [(16, 5), (16, 5)]),
        ("a", (15.5, 5, 22.5, 12), 270, 90),
        ("a", (14, 14, 23, 26), 200, 340),
    ],
    "lock": [
        ("r", (5, 10.5, 19, 21), 2.5),
        ("a", (8, 3, 16, 13), 180, 360),
        ("l", [(8, 9.5), (8, 10.5)]), ("l", [(16, 9.5), (16, 10.5)]),
        ("d", (12, 15.5), 1.2),
    ],
    "unlock": [
        ("r", (5, 10.5, 19, 21), 2.5),
        ("a", (8, 3, 16, 13), 270, 90),
        ("l", [(16, 8), (16, 10.5)]),
    ],
    "clock": [
        ("c", (12, 12), 9),
        ("l", [(12, 7), (12, 12), (15.5, 14)]),
    ],
    "grid": [
        ("r", (4, 4, 10.5, 10.5), 1.8), ("r", (13.5, 4, 20, 10.5), 1.8),
        ("r", (4, 13.5, 10.5, 20), 1.8), ("r", (13.5, 13.5, 20, 20), 1.8),
    ],
    "list": [
        ("d", (5, 6), 1.1), ("d", (5, 12), 1.1), ("d", (5, 18), 1.1),
        ("l", [(9, 6), (20, 6)]), ("l", [(9, 12), (20, 12)]), ("l", [(9, 18), (20, 18)]),
    ],
    "image": [
        ("r", (3, 4, 21, 20), 3),
        ("c", (8.5, 9.5), 1.8),
        ("l", [(21, 15), (16, 10), (6, 20)]),
    ],
    "music": [
        ("l", [(9, 18), (9, 5), (19, 3), (19, 16)]),
        ("c", (6.5, 18), 2.5), ("c", (16.5, 16), 2.5),
    ],
    "doc": [
        ("l", [(6, 3), (14, 3), (19, 8), (19, 21), (6, 21), (6, 3)]),
        ("l", [(14, 3), (14, 8), (19, 8)]),
        ("l", [(9, 13), (16, 13)]), ("l", [(9, 17), (14, 17)]),
    ],
    "arrow_right": [
        ("l", [(4, 12), (20, 12)]),
        ("l", [(14, 6), (20, 12), (14, 18)]),
    ],
    "arrow_left": [
        ("l", [(20, 12), (4, 12)]),
        ("l", [(10, 6), (4, 12), (10, 18)]),
    ],
    "more": [
        ("d", (5, 12), 1.6), ("d", (12, 12), 1.6), ("d", (19, 12), 1.6),
    ],
    "eye": [
        ("l", [(2, 12), (5, 8), (9, 5.5), (12, 5), (15, 5.5), (19, 8), (22, 12), (19, 16), (15, 18.5), (12, 19), (9, 18.5), (5, 16), (2, 12)]),
        ("c", (12, 12), 3.2),
    ],
    "terminal": [
        ("l", [(5, 7), (10, 12), (5, 17)]),
        ("l", [(12, 17), (19, 17)]),
    ],
    "zap": [
        ("l", [(13, 2), (4, 14), (11, 14), (11, 22), (20, 10), (13, 10), (13, 2)]),
    ],
}

# 兼容旧 key
_ALIASES = {"video": "video", "archive": "archive"}


def _draw_icon(draw, key, color, f):
    w = int(round(STROKE * f))
    for item in ICONS.get(key, ICONS["file"]):
        kind = item[0]
        if kind == "l":
            pts = [(x * f, y * f) for x, y in item[1]]
            if len(pts) >= 2:
                draw.line(pts, fill=color, width=w, joint="curve")
                for (x, y) in (pts[0], pts[-1]):
                    r = w / 2
                    draw.ellipse((x - r, y - r, x + r, y + r), fill=color)
        elif kind == "a":
            box, start, end = item[1], item[2], item[3]
            draw.arc(tuple(c * f for c in box), start, end, fill=color, width=w)
            # 圆头
            cx = (box[0] + box[2]) / 2 * f
            cy = (box[1] + box[3]) / 2 * f
            rx = (box[2] - box[0]) / 2 * f
            ry = (box[3] - box[1]) / 2 * f
            for ang in (start, end):
                if end - start >= 360:
                    break
                ax = cx + rx * math.cos(math.radians(ang))
                ay = cy + ry * math.sin(math.radians(ang))
                r = w / 2
                draw.ellipse((ax - r, ay - r, ax + r, ay + r), fill=color)
        elif kind == "c":
            (cx, cy), r = item[1], item[2]
            draw.ellipse(((cx - r) * f, (cy - r) * f, (cx + r) * f, (cy + r) * f),
                         outline=color, width=w)
        elif kind == "d":
            (cx, cy), r = item[1], item[2]
            rr = r * f
            draw.ellipse((cx * f - rr, cy * f - rr, cx * f + rr, cy * f + rr), fill=color)
        elif kind == "r":
            x1, y1, x2, y2 = item[1]
            draw.rounded_rectangle((x1 * f, y1 * f, x2 * f, y2 * f), radius=item[2] * f,
                                   outline=color, width=w)


def render(key, color, size):
    """返回 PIL Image（RGBA）。"""
    f = 8
    image = Image.new("RGBA", (24 * f, 24 * f), (0, 0, 0, 0))
    _draw_icon(ImageDraw.Draw(image), key, color, f)
    return image.resize((size, size), Image.Resampling.LANCZOS)


def photo(root, key, color, size):
    cache = getattr(root, "_ui_icons", None)
    if cache is None:
        cache = root._ui_icons = {}
    token = ("glyph", key, color, size)
    if token not in cache:
        cache[token] = ImageTk.PhotoImage(render(key, color, size), master=root)
    return cache[token]


def nav_photo(root, key, color, tile, size=(48, 44)):
    """导航瓦片：圆角底 + 居中图标（V4.6.9：图标 22px，底块更圆润）。"""
    cache = getattr(root, "_ui_icons", None)
    if cache is None:
        cache = root._ui_icons = {}
    token = ("nav", key, color, tile, size)
    if token not in cache:
        w, h = size
        f = 4
        image = Image.new("RGBA", (w * f, h * f), (0, 0, 0, 0))
        d = ImageDraw.Draw(image)
        d.rounded_rectangle((0, 0, w * f - 1, h * f - 1), radius=12 * f, fill=tile)
        glyph = render(key, color, 22 * f)
        image.alpha_composite(glyph, ((w * f - glyph.width) // 2, (h * f - glyph.height) // 2))
        image = image.resize((w, h), Image.Resampling.LANCZOS)
        cache[token] = ImageTk.PhotoImage(image, master=root)
    return cache[token]


def tooltip(widget, text, colors):
    popup = None
    pending = None

    def show():
        nonlocal popup, pending
        pending = None
        popup = tk.Toplevel(widget)
        popup.overrideredirect(True)
        popup.attributes("-topmost", True)
        tk.Label(popup, text=text, bg=colors["CARD"], fg=colors["TEXT"],
                 padx=8, pady=4, highlightbackground=colors["BORDER"],
                 highlightthickness=1).pack()
        popup.geometry(f"+{widget.winfo_rootx()}+{widget.winfo_rooty()+widget.winfo_height()+4}")

    def begin(_event):
        nonlocal pending
        if pending is None and popup is None:
            pending = widget.after(500, show)

    def end(_event):
        nonlocal pending, popup
        if pending is not None:
            widget.after_cancel(pending)
            pending = None
        if popup is not None:
            if popup.winfo_exists():
                popup.destroy()
            popup = None

    for event in ("<Enter>", "<FocusIn>"):
        widget.bind(event, begin, add="+")
    for event in ("<Leave>", "<FocusOut>", "<Destroy>", "<ButtonPress>"):
        widget.bind(event, end, add="+")


def all_keys():
    return sorted(ICONS)
