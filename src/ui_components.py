"""Shared Tk shell and scroll routing."""
import tkinter as tk
import sys
from tkinter import ttk

import ui_theme as theme


class AppShell(tk.Frame):
    def __init__(self, root, palette):
        super().__init__(root, bg=palette["BG"])
        self.pack(fill="both", expand=True)
        self.grid_columnconfigure(2, weight=1)
        self.grid_rowconfigure(1, weight=1)
        self.header = tk.Frame(self, bg=palette["CARD"], height=theme.TITLE_HEIGHT)
        self.header.grid(row=0, column=0, columnspan=3, sticky="ew")
        self.header.pack_propagate(False)
        self.navigation = tk.Frame(self, bg=palette["SIDEBAR_BG"], width=theme.NAV_WIDTH)
        self.navigation.grid(row=1, column=0, sticky="ns")
        self.navigation.pack_propagate(False)
        tk.Frame(self, bg=palette["BORDER"], width=theme.DIVIDER).grid(row=1, column=1, sticky="ns")
        self.content = tk.Frame(self, bg=palette["BG"])
        self.content.grid(row=1, column=2, sticky="nsew")
        self.footer = tk.Frame(self, bg=palette["BG"], height=24)
        self.footer.grid(row=2, column=0, columnspan=3, sticky="ew")
        self.footer.pack_propagate(False)


def scroll_at_pointer(event):
    widget = event.widget.winfo_containing(event.x_root, event.y_root)
    # Native controls handle their own wheel events.
    if isinstance(widget, (tk.Text, tk.Listbox, ttk.Treeview)):
        return
    while widget is not None:
        canvas = getattr(widget, "_scroll_canvas", None)
        if canvas is not None:
            if canvas.yview() != (0.0, 1.0):
                canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
            return "break"
        widget = getattr(widget, "master", None)


def search_input(parent, variable, prompt, palette, width=20):
    field = palette["CARD"] if parent.cget("bg") == palette["BG_TOP"] else palette["INPUT_BG"]
    box = Surface(parent, field, palette["BORDER"], radius=5)
    box.configure(width=width*8, height=34)
    box.pack_propagate(False)
    entry = tk.Entry(box.body, textvariable=variable, font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 9),
                     borderwidth=0, highlightthickness=0, bg=field, fg=palette["TEXT"],
                     insertbackground=palette["TEXT"], relief="flat")
    entry.pack(fill="both", expand=True, padx=6)
    hint = tk.Label(entry, text=prompt, bg=field, fg=palette["MUTED"], cursor="xterm", bd=0)
    hint.bind("<Button-1>", lambda _event: entry.focus_set())
    def sync(*_):
        if variable.get() or entry.focus_get() is entry:
            hint.place_forget()
        else:
            hint.place(x=0, rely=.5, anchor="w")
    token = variable.trace_add("write", sync)
    entry.bind("<Destroy>", lambda _event: variable.trace_remove("write", token))
    entry.bind("<FocusIn>", sync)
    entry.bind("<FocusOut>", sync)
    box.focus_set = entry.focus_set
    sync()
    return box


class ProgressStrip(tk.Canvas):
    def __init__(self, parent, track, color):
        super().__init__(parent, height=5, highlightthickness=0, borderwidth=0, bg=track)
        self.bar = self.create_rectangle(0, 0, 0, 5, fill=color, outline="")
        self.percent = 0
        self.bind("<Configure>", self._draw)

    def set_value(self, percent):
        if self.percent != percent:
            self.percent = percent
            self._draw()

    def _draw(self, _event=None):
        self.coords(self.bar, 0, 0, self.winfo_width() * self.percent / 100, 5)


class Surface(tk.Frame):
    """Rounded panel surrounding native focusable controls.

    V4.7.1（V47-08）：<Configure> 不再同步做 4× 超采样渲染。窗口拖动时每个
    Surface 会逐像素收到事件，此前每像素都重生成位图导致明显掉帧。现在改为
    「尺寸未变直接跳过 + after_idle 合并同一帧内的多次事件」，一帧只渲染一次。
    """
    def __init__(self, parent, fill, edge, radius=6):
        super().__init__(parent, bg=parent.cget("bg"), bd=0)
        plate = tk.Canvas(self, bg=self["bg"], bd=0, highlightthickness=0)
        plate.place(relwidth=1, relheight=1)
        self.body = tk.Frame(self, bg=fill)
        self.body.pack(fill="both", expand=True, padx=radius, pady=radius)
        self._plate_size = (0, 0)
        self._plate_pending = None

        def render(w, h):
            from flat_widgets import aa_round_photo, round_rect_points
            if not plate.winfo_exists():
                return
            plate.delete("plate")
            photo = aa_round_photo(w, h, radius, fill, edge, 1)
            if photo is not None:
                self._aa_plate = photo
                plate.create_image(0, 0, image=photo, anchor="nw", tags="plate")
            else:
                plate.create_polygon(round_rect_points(.5, .5, w-1, h-1, radius),
                                     fill=fill, outline=edge, smooth=False, tags="plate")
            self._plate_size = (w, h)

        def flush():
            self._plate_pending = None
            try:
                w, h = plate.winfo_width(), plate.winfo_height()
            except tk.TclError:
                return
            if w > 1 and h > 1 and (w, h) != self._plate_size:
                render(w, h)

        def draw(event):
            if (event.width, event.height) == self._plate_size:
                return
            if self._plate_pending is None:
                try:
                    self._plate_pending = self.after_idle(flush)
                except tk.TclError:
                    pass

        plate.bind("<Configure>", draw)


def adaptive_scrollbar(canvas, scrollbar):
    def update(first, last):
        scrollbar.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            scrollbar.pack_forget()
        elif not scrollbar.winfo_manager():
            scrollbar.pack(side="right", fill="y", before=canvas)
    canvas.configure(yscrollcommand=update)


class FlatListBox(tk.Frame):
    """V4.6.8（C2）：扁平行选择列表，替代老旧 3D Listbox。

    仅实现附件待发送区用到的 Listbox API 子集：insert / delete /
    curselection / yview / configure(yscrollcommand) / see / size / get。
    单选（browse）行为，纯色行 + 悬停/选中态，无立体边框、无虚线焦点。
    """

    ROW_H = 26

    def __init__(self, parent, palette, height=3, yscrollcommand=None, **kw):
        super().__init__(parent, bg=palette["CARD"], bd=0, highlightthickness=0, **kw)
        self._pal = palette
        self._yscroll = yscrollcommand
        self._rows = []          # [(frame, label, text)]
        self._selected = set()
        self._canvas = tk.Canvas(self, bg=palette["CARD"], bd=0, highlightthickness=0,
                                 height=height * self.ROW_H)
        self._canvas.pack(side="left", fill="both", expand=True)
        self._inner = tk.Frame(self._canvas, bg=palette["CARD"])
        self._win = self._canvas.create_window((0, 0), window=self._inner, anchor="nw")
        self._inner.bind("<Configure>", self._sync_region)
        self._canvas.bind("<Configure>", lambda e: self._canvas.itemconfigure(self._win, width=e.width))
        self._canvas.configure(yscrollcommand=self._on_scroll)
        self._canvas._scroll_canvas = self._canvas
        for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            self._canvas.bind(seq, self._on_wheel)
            self._inner.bind(seq, self._on_wheel)

    # -- 内部 ----------------------------------------------------------
    def _sync_region(self, _e=None):
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _on_scroll(self, first, last):
        if self._yscroll:
            self._yscroll(first, last)

    def _on_wheel(self, event):
        if self._canvas.yview() == (0.0, 1.0):
            return
        if getattr(event, "num", None) == 4:
            step = -1
        elif getattr(event, "num", None) == 5:
            step = 1
        else:
            step = -1 if event.delta > 0 else 1
        self._canvas.yview_scroll(step, "units")
        return "break"

    def _paint(self, index):
        frame, label, _text = self._rows[index]
        p = self._pal
        if index in self._selected:
            bg, fg = p["SOFT_BG"], p["PRIMARY"]
        else:
            bg, fg = p["CARD"], p["TEXT"]
        frame.configure(bg=bg)
        label.configure(bg=bg, fg=fg)

    def _select(self, index):
        self._selected = {index}
        for i in range(len(self._rows)):
            self._paint(i)

    def _make_row(self, text):
        p = self._pal
        index = len(self._rows)
        frame = tk.Frame(self._inner, bg=p["CARD"], cursor="hand2")
        frame.pack(fill="x", pady=1)
        label = tk.Label(frame, text=text, bg=p["CARD"], fg=p["TEXT"], anchor="w",
                         font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 9),
                         padx=8, pady=3)
        label.pack(fill="x")
        def click(_e, i=index):
            self._select(i)
        def enter(_e, i=index):
            if i not in self._selected:
                self._rows[i][0].configure(bg=p["HOVER_BG"])
                self._rows[i][1].configure(bg=p["HOVER_BG"])
        def leave(_e, i=index):
            self._paint(i)
        for w in (frame, label):
            w.bind("<Button-1>", click)
            w.bind("<Enter>", enter)
            w.bind("<Leave>", leave)
            w.bind("<MouseWheel>", self._on_wheel)
            w.bind("<Button-4>", self._on_wheel)
            w.bind("<Button-5>", self._on_wheel)
        self._rows.append((frame, label, text))

    def _reindex(self):
        # 行删除后重建点击闭包索引
        for i, (frame, label, _t) in enumerate(self._rows):
            for w in (frame, label):
                w.bind("<Button-1>", lambda _e, idx=i: self._select(idx))
                w.bind("<Enter>", lambda _e, idx=i: self._hover(idx, True))
                w.bind("<Leave>", lambda _e, idx=i: self._hover(idx, False))
        self._selected = {i for i in self._selected if i < len(self._rows)}
        for i in range(len(self._rows)):
            self._paint(i)

    def _hover(self, index, on):
        if index in self._selected:
            return
        bg = self._pal["HOVER_BG"] if on else self._pal["CARD"]
        self._rows[index][0].configure(bg=bg)
        self._rows[index][1].configure(bg=bg)

    # -- Listbox 兼容 API ----------------------------------------------
    def insert(self, index, text):
        self._make_row(text)
        self._sync_region()

    def delete(self, first, last=None):
        if last is not None and str(last).lower() == "end":
            for frame, _l, _t in self._rows:
                frame.destroy()
            self._rows.clear()
            self._selected.clear()
        else:
            i = int(first)
            if 0 <= i < len(self._rows):
                self._rows.pop(i)[0].destroy()
                self._reindex()
        self._sync_region()

    def curselection(self):
        return tuple(sorted(self._selected))

    def size(self):
        return len(self._rows)

    def get(self, index):
        return self._rows[int(index)][2]

    def see(self, index):
        i = int(index)
        if self._rows:
            self._canvas.yview_moveto(i * self.ROW_H / max(1, len(self._rows) * self.ROW_H))

    def yview(self, *args):
        return self._canvas.yview(*args)

    def configure(self, **kw):
        if "yscrollcommand" in kw:
            self._yscroll = kw.pop("yscrollcommand")
        if kw:
            super().configure(**kw)

    config = configure


class FlatNavButton(tk.Canvas):
    """V4.6.9：自绘导航项，替代 tk.Button。

    macOS 下 tk.Button 即便 relief=flat 也会被系统主题画框线；改为 Canvas
    自绘：选中态圆角浅蓝底 + 主色图标，未选灰字，悬停浅灰，无任何边框。
    """

    W, H = 52, 60

    def __init__(self, parent, palette, key, label, icon_source, command, **kw):
        super().__init__(parent, width=self.W, height=self.H, bg=palette["SIDEBAR_BG"],
                         highlightthickness=0, bd=0, cursor="hand2", takefocus=True, **kw)
        self._pal = palette
        self._key = key
        self._label = label
        self._icon_source = icon_source   # callable(selected: bool) -> PhotoImage
        self._command = command
        self.selected = False
        self._hover = False
        self.configure(height=self.H)
        self.bind("<Button-1>", self._click)
        self.bind("<Enter>", lambda _e: self._set_hover(True))
        self.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<Return>", lambda _e: self._click())
        self.bind("<space>", lambda _e: self._click())
        self.bind("<Configure>", lambda _e: self._paint())
        self._paint()

    def _click(self, _e=None):
        if self._command:
            self._command()
        return "break"

    def _set_hover(self, on):
        self._hover = on
        self._paint()

    def set_selected(self, selected: bool):
        self.selected = bool(selected)
        self._paint()

    def _paint(self):
        self.delete("all")
        p = self._pal
        w, h = int(self.winfo_width() or self.W), int(self.winfo_height() or self.H)
        if self.selected:
            tile = p["SOFT_BG"]
        elif self._hover:
            tile = p["HOVER_BG"]
        else:
            tile = p["SIDEBAR_BG"]
        self.configure(bg=p["SIDEBAR_BG"])
        # 圆角底块：图标瓦片 44x36 + 底部 12px 文字
        from flat_widgets import round_points, aa_round_photo
        tw, th = 44, 36
        x0, y0 = (w - tw) // 2, 4
        tile_photo = aa_round_photo(tw, th, 9, tile, tile, 0)
        if tile_photo is not None:
            self._aa_tile = tile_photo
            self.create_image(x0, y0, image=tile_photo, anchor="nw")
        else:
            self.create_polygon(round_points(x0 + .5, y0 + .5, x0 + tw - .5, y0 + th - .5, 9),
                                smooth=True, fill=tile, outline=tile)
        fg = p["PRIMARY"] if self.selected else p["MUTED"]
        try:
            img = self._icon_source(self.selected)
            if img is not None:
                self._img = img
                self.create_image(w // 2, y0 + th // 2, image=img)
        except tk.TclError:
            pass
        self.create_text(w // 2, h - 6, text=self._label, fill=fg,
                         font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 8))

    def set_badge(self, count):
        for item in self.find_withtag("badge"):
            self.delete(item)
        if count:
            txt = str(min(count, 99)) if count < 100 else "99+"
            w = int(self.winfo_width() or self.W)
            x0 = (w - 44) // 2
            r = 8 if len(txt) < 3 else 13
            cx = x0 + 44 - 2
            self.create_oval(cx - r, 1, cx + r, 1 + 2 * r, fill=self._pal["DANGER"],
                             outline=self._pal["SIDEBAR_BG"], width=2, tags="badge")
            self.create_text(cx, 1 + r, text=txt, fill="white",
                             font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 7, "bold"),
                             tags="badge")


class FlatCheckRow(tk.Frame):
    """V4.6.8（C）：扁平复选行，替代原生 ttk.Checkbutton。

    以 tk.BooleanVar 为状态源（兼容既有 .get/.set 逻辑），点击整行切换，
    选中态浅蓝底 + 实色圆角勾选框，悬停浅灰，键盘 Space 切换，细实线焦点。
    """

    def __init__(self, parent, variable, text, palette, subtext="", command=None, **kw):
        super().__init__(parent, bg=palette["CARD"], cursor="hand2",
                         takefocus=True, highlightthickness=1,
                         highlightbackground=palette["CARD"], highlightcolor=palette["PRIMARY"], **kw)
        self._pal = palette
        self._var = variable
        self._command = command
        self._hover = False
        self.pack_propagate(False)
        self.configure(height=40)
        self._box = tk.Canvas(self, width=20, height=20, bg=palette["CARD"],
                              highlightthickness=0, bd=0)
        self._box.pack(side="left", padx=(10, 8), pady=10)
        textwrap = tk.Frame(self, bg=palette["CARD"])
        textwrap.pack(side="left", fill="both", expand=True, pady=6)
        self._name = tk.Label(textwrap, text=text, bg=palette["CARD"], fg=palette["TEXT"],
                              anchor="w", font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 10))
        self._name.pack(side="left")
        self._sub = tk.Label(textwrap, text=("  " + subtext) if subtext else "", bg=palette["CARD"],
                             fg=palette["MUTED"], anchor="w",
                             font=(("PingFang SC" if sys.platform == "darwin" else "Microsoft YaHei UI"), 9))
        self._sub.pack(side="left")
        self._widgets = (self, self._box, textwrap, self._name, self._sub)
        for w in self._widgets:
            w.bind("<Button-1>", self._toggle)
            w.bind("<Enter>", lambda _e: self._set_hover(True))
            w.bind("<Leave>", lambda _e: self._set_hover(False))
        self.bind("<space>", self._toggle)
        self.bind("<Return>", self._toggle)
        self._token = variable.trace_add("write", lambda *_: self._paint())
        self.bind("<Destroy>", lambda _e: variable.trace_remove("write", self._token))
        self._paint()

    def _toggle(self, _e=None):
        self._var.set(not self._var.get())
        if self._command:
            self._command()
        return "break"

    def _set_hover(self, on):
        self._hover = on
        self._paint()

    def _paint(self):
        p = self._pal
        checked = bool(self._var.get())
        bg = p["SOFT_BG"] if checked else (p["HOVER_BG"] if self._hover else p["CARD"])
        for w in self._widgets:
            try:
                w.configure(bg=bg)
            except tk.TclError:
                pass
        self.configure(highlightbackground=bg)
        self._box.delete("all")
        from flat_widgets import round_points, aa_round_photo
        box_photo = aa_round_photo(20, 20, 5, p["PRIMARY"] if checked else bg,
                                   p["PRIMARY"] if checked else p["BORDER"], 1)
        if box_photo is not None:
            self._aa_box = box_photo
            self._box.create_image(0, 0, image=box_photo, anchor="nw")
        elif checked:
            self._box.create_polygon(round_points(1, 1, 19, 19, 5), smooth=True,
                                     fill=p["PRIMARY"], outline=p["PRIMARY"])
        else:
            self._box.create_polygon(round_points(1, 1, 19, 19, 5), smooth=True,
                                     fill=bg, outline=p["BORDER"])
        if checked:
            self._box.create_line(5, 10, 9, 14, 15, 6, fill="#FFFFFF", width=2,
                                  capstyle="round", joinstyle="round")
