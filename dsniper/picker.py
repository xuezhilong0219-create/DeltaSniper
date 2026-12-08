"""屏幕框选器：全屏半透明遮罩，拖拽选定区域或单击取点。

必须在 enable_dpi_awareness() 之后创建，否则在 125%/150% 缩放下坐标会偏。
"""
from __future__ import annotations

import tkinter as tk

from . import winapi


class _Overlay:
    def __init__(self, root: tk.Tk, mode: str, origin: tuple[int, int],
                 size: tuple[int, int], multi: bool = False):
        self.root = root
        self.mode = mode          # "rect" 或 "point"
        self.multi = multi
        self.ox, self.oy = origin
        self.sw, self.sh = size
        self.start = None
        self.rects: list[list[int]] = []
        self.points: list[list[int]] = []
        self.canvas_rects = []
        self.preview = None
        self.done = False

        root.overrideredirect(True)
        root.geometry(f"{self.sw}x{self.sh}+{self.ox}+{self.oy}")
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", 0.30)
        except Exception:
            pass
        root.configure(bg="#000000")

        self.canvas = tk.Canvas(root, bg="#000000", highlightthickness=0, cursor="crosshair")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        root.bind("<Escape>", lambda e: self._finish(cancel=True))

        hint = ("拖拽框选区域（可多选）· 右键/Enter 完成 · Esc 取消" if multi
                else ("单击取点 · Esc 取消" if mode == "point" else "拖拽框选区域 · Esc 取消"))
        self.canvas.create_text(
            20, 20, anchor="nw", fill="#7CFFB2",
            text=hint, font=("Microsoft YaHei UI", 16, "bold"))
        root.bind("<Return>", lambda e: self._finish())
        root.bind("<Button-3>", lambda e: self._finish())

    def _to_screen(self, ev) -> tuple[int, int]:
        return self.ox + ev.x, self.oy + ev.y

    def _on_press(self, ev):
        x, y = self._to_screen(ev)
        if self.mode == "point":
            self.points.append([x, y])
            self.canvas.create_oval(ev.x - 8, ev.y - 8, ev.x + 8, ev.y + 8,
                                    outline="#7CFFB2", width=2)
            self._finish()
            return
        self.start = (ev.x, ev.y)
        if self.preview is not None:
            self.canvas.delete(self.preview)
        self.preview = self.canvas.create_rectangle(
            ev.x, ev.y, ev.x, ev.y, outline="#7CFFB2", width=2, fill="#1eff9a")

    def _on_drag(self, ev):
        if self.mode == "point" or self.start is None:
            return
        x0, y0 = self.start
        if self.preview is not None:
            self.canvas.coords(self.preview, x0, y0, ev.x, ev.y)
            self.canvas.itemconfigure(self.preview, stipple="gray12")

    def _on_release(self, ev):
        if self.mode == "point" or self.start is None:
            return
        x0, y0 = self.start
        sx0, sy0 = self._to_screen(ev)  # placeholder to keep types simple
        a = self._to_screen(_Pt(x0, y0))
        b = self._to_screen(_Pt(ev.x, ev.y))
        left, right = sorted((a[0], b[0]))
        top, bottom = sorted((a[1], b[1]))
        w, h = right - left, bottom - top
        self.start = None
        if self.preview is not None:
            self.canvas.delete(self.preview)
            self.preview = None
        if w < 4 or h < 4:
            return
        self.rects.append([left, top, w, h])
        self.canvas.create_rectangle(x0, y0, ev.x, ev.y,
                                     outline="#FFD166", width=2)
        self.canvas.create_text(left - self.ox + 4, top - self.oy - 12, anchor="sw",
                                fill="#FFD166", text=f"{w}x{h} @({left},{top})",
                                font=("Consolas", 12))
        if not self.multi:
            self._finish()

    def _finish(self, cancel: bool = False):
        if self.done:
            return
        self.done = True
        self.cancelled = cancel
        try:
            self.root.quit()
        except Exception:
            pass


class _Pt:
    __slots__ = ("x", "y")

    def __init__(self, x, y):
        self.x, self.y = x, y


def pick(kind: str = "rect", multi: bool = False) -> list[list[int]]:
    """打开框选器。kind: "rect" 返回 [[x,y,w,h], ...]；"point" 返回 [[x,y], ...]。"""
    winapi.enable_dpi_awareness()
    ox, oy, sw, sh = winapi.virtual_screen()
    root = tk.Tk()
    ov = _Overlay(root, kind, (ox, oy), (sw, sh), multi=multi)
    try:
        root.mainloop()
    finally:
        try:
            root.destroy()
        except Exception:
            pass
    if getattr(ov, "cancelled", False):
        return []
    return ov.points if kind == "point" else ov.rects


def pick_once(kind: str = "rect") -> list[int] | None:
    res = pick(kind, multi=False)
    return res[0] if res else None
