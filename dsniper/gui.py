"""界面：档案栏 + 步骤树 + 分区编辑器 + 实时日志。

设计取舍：
  * 一屏放不下所有功能，所以右区用「标签页」分开——步骤编辑 / 场景与安全 /
    运行日志 / 使用说明。切标签不会丢正在编辑的内容。
  * 编辑器控件只创建一次，切换步骤时是「填值」而不是重建，所以点来点去不闪。
  * 引擎跑在后台线程，界面只轮询它的 live_* 数字；tkinter 控件绝不在别的
    线程里碰。
  * 试做（演练）用的是引擎自己的 dry-run 通路，点一下就知道会不会点歪。
"""
from __future__ import annotations

import copy
import json
import os
import threading
import time
import tkinter as tk
from tkinter import filedialog, font as tkfont, messagebox, simpledialog, ttk

from . import capture, config as cfgmod, deps, hotkeys, picker, presets, profiles, recorder
from . import vision, winapi
from .config import Config, Step
from .engine import APP_TITLE, Event, SniperEngine

# 设计令牌：深色开发者工具配色（青绿强调 + 绿色主操作），
# 层级用「底色 < 侧栏 < 卡片 < 输入框」四档拉开，避免一片糊。
BG = "#0B1120"        # 应用底色
SIDEBAR = "#0C1526"   # 左侧栏
PANEL = "#141F35"     # 卡片
PANEL2 = "#0F172A"    # 输入框 / 凹陷面
LINE = "#233250"      # 分隔线
FG = "#E7EEF9"        # 主文字（对 BG 对比度 ≈ 15:1）
MUTED = "#8DA0BA"     # 次要文字（≥ 4.5:1）
ACCENT = "#2DD4BF"    # 青绿：选中、强调、焦点
PRIMARY = "#22C55E"   # 绿色：开始
DANGER = "#F87171"    # 红色：停止 / 错误
OK = "#34D399"
WARN = "#FBBF24"
ERR = "#F87171"
FONT = "Microsoft YaHei UI"
MONO = "Consolas"

MODE_SHORT = {"green": "绿色", "color": "颜色", "point": "采样点",
              "template": "找图", "diff": "画面变化", "bright": "亮度",
              "text": "识字", "always": "立刻"}
ACTION_SHORT = {"click": "左键", "double": "双击", "right": "右键",
                "key": "按键", "text": "输入", "scroll": "滚轮",
                "move": "移动", "drag": "拖拽", "wait": "等待",
                "alert": "提醒", "none": "无"}


def _short(text: str, n: int = 22) -> str:
    text = (text or "").replace("\n", " ")
    return text if len(text) <= n else text[: n - 1] + "…"


class _Check(tk.Frame):
    """一个不依赖系统外观的复选框：☑ / ☐ + 文字，整块可点。"""

    def __init__(self, parent, text="", variable=None, bg=PANEL, command=None, **kw):
        super().__init__(parent, bg=bg, cursor="hand2", **kw)
        self.var = variable if variable is not None else tk.BooleanVar()
        self.command = command
        self._box = tk.Label(self, text="\u2610", bg=bg, fg=MUTED, font=(FONT, 11))
        self._box.pack(side="left")
        self._lbl = tk.Label(self, text=text, bg=bg, fg=FG, font=(FONT, 9),
                             anchor="w", justify="left")
        self._lbl.pack(side="left", padx=(4, 0))
        for w in (self, self._box, self._lbl):
            w.bind("<Button-1>", self._toggle)
        self.var.trace_add("write", lambda *_: self._sync())
        self._sync()

    def set_enabled(self, on: bool) -> None:
        """禁用时不响应点击、文字变灰；用于「并行模式下不生效」的开关。"""
        self._enabled = bool(on)
        try:
            self._lbl.configure(fg=FG if on else MUTED)
            for w in (self, self._box, self._lbl):
                w.configure(cursor="hand2" if on else "arrow")
        except Exception:
            pass

    def _toggle(self, _evt=None):
        if not getattr(self, "_enabled", True):
            return
        self.var.set(not bool(self.var.get()))
        if callable(self.command):
            self.command()

    def _sync(self):
        try:
            if not self._box.winfo_exists():
                return
        except Exception:
            return
        on = bool(self.var.get())
        self._box.configure(text="\u2611" if on else "\u2610",
                            fg=ACCENT if on else MUTED)




class Tooltip:
    """鼠标停一会儿才出现的提示气泡；不额外依赖，也不抢焦点。"""

    def __init__(self, widget, text, delay=450):
        self.widget = widget
        self.text = text
        self.delay = delay
        self._after = None
        self._tip = None
        widget.bind("<Enter>", self._enter, add="+")
        widget.bind("<Leave>", self._leave, add="+")
        widget.bind("<ButtonPress>", self._leave, add="+")

    def _enter(self, _e=None):
        self._cancel()
        self._after = self.widget.after(self.delay, self._show)

    def _leave(self, _e=None):
        self._cancel()
        self._hide()

    def _cancel(self):
        if self._after:
            try:
                self.widget.after_cancel(self._after)
            except Exception:
                pass
            self._after = None

    def _show(self):
        if self._tip or not self.text:
            return
        try:
            x = self.widget.winfo_rootx() + 10
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        except Exception:
            return
        tip = tk.Toplevel(self.widget)
        tip.wm_overrideredirect(True)
        tip.wm_geometry(f"+{x}+{y}")
        try:
            tip.attributes("-topmost", True)
        except Exception:
            pass
        tk.Label(tip, text=self.text, bg="#1B2942", fg=FG, font=(FONT, 8),
                 padx=8, pady=4, justify="left",
                 highlightthickness=1, highlightbackground=LINE).pack()
        self._tip = tip

    def _hide(self):
        if self._tip:
            try:
                self._tip.destroy()
            except Exception:
                pass
            self._tip = None


class _Tabs(tk.Frame):
    """自绘标签栏（ttk.Notebook 的标签在深色主题下没法调）。

    只实现本项目用到的接口：page / add / select / index / tab / tabs。
    """

    def __init__(self, parent, **kw):
        super().__init__(parent, bg=BG, **kw)
        self._titles = []
        self._pages = []
        self._tabs = []
        self._cur = -1
        self.bar = tk.Frame(self, bg=BG)
        self.bar.pack(fill="x")
        tk.Frame(self, bg=LINE, height=1).pack(fill="x", pady=(0, 12))
        self.stack = tk.Frame(self, bg=BG)
        self.stack.pack(fill="both", expand=True)
        self.on_change = None

    def page(self, title):
        return self.add(tk.Frame(self.stack, bg=BG), title)

    def add(self, page, text=""):
        title = (text or "").strip()
        idx = len(self._pages)
        self._titles.append(title)
        self._pages.append(page)
        holder = tk.Frame(self.bar, bg=BG, cursor="hand2")
        holder.pack(side="left", padx=(0, 2))
        lbl = tk.Label(holder, text=title, bg=BG, fg=MUTED,
                       font=(FONT, 10), padx=14, pady=8)
        lbl.pack()
        line = tk.Frame(holder, bg=BG, height=2)
        line.pack(fill="x", padx=10)
        self._tabs.append({"holder": holder, "label": lbl, "line": line})
        for w in (holder, lbl):
            w.bind("<Button-1>", lambda _e, i=idx: self.select(i))
            w.bind("<Enter>", lambda _e, i=idx: self._hover(i, True))
            w.bind("<Leave>", lambda _e, i=idx: self._hover(i, False))
        if self._cur < 0:
            self.select(0)
        return page

    def _hover(self, idx, on):
        if idx == self._cur:
            return
        t = self._tabs[idx]
        t["label"].configure(fg=FG if on else MUTED)
        t["line"].configure(bg=LINE if on else BG)

    def select(self, idx):
        if not self._pages:
            return
        idx = max(0, min(int(idx), len(self._pages) - 1))
        if idx == self._cur:
            return
        for i, page in enumerate(self._pages):
            if i == idx:
                page.pack(fill="both", expand=True)
            else:
                page.pack_forget()
        for i, t in enumerate(self._tabs):
            active = i == idx
            t["label"].configure(fg=FG if active else MUTED,
                                 font=(FONT, 10, "bold") if active else (FONT, 10))
            t["line"].configure(bg=ACCENT if active else BG)
        self._cur = idx
        if callable(self.on_change):
            self.on_change(idx)

    # --- 兼容 ttk.Notebook 的一小部分接口（测试里会用到）
    def index(self, what):
        if what == "end":
            return len(self._pages)
        return int(what)

    def tab(self, idx, option=None):
        i = int(idx)
        if option in (None, "text"):
            return self._titles[i]
        return ""

    def tabs(self):
        return tuple(str(i) for i in range(len(self._pages)))

    def identify_tab(self, x, y):
        return ""

class App(tk.Tk):
    def __init__(self):
        # 必须赶在第一个窗口创建之前声明 DPI 感知，否则在 150% 缩放的屏幕上
        # 整个窗口会被 Windows 位图拉伸——字体发虚、坐标也被虚拟化。
        winapi.enable_dpi_awareness()
        super().__init__()
        self.title(f"{APP_TITLE} — 通用视觉自动化")
        self.geometry("1360x900")
        self.minsize(1200, 720)
        self.configure(bg=BG)

        cfgmod.ensure_dirs()
        profiles.seed_defaults()
        self.cfg: Config = Config.default()
        self.path: str | None = None
        self.engine = SniperEngine(log=self._engine_event)
        self._events: list[Event] = []
        self._cur = -1
        self._preview_job = None
        self._preview_on = tk.BooleanVar(value=False)
        self._photo = None
        self._ui_path = os.path.join(cfgmod.HOME_DIR, "ui.json")
        self._dirty = False
        self._show_wizard = self._load_ui_flag("show_wizard", True)
        self._wiz_step = 0
        self._wiz_scene = ""

        # 录制回放
        self._rec = recorder.Recorder()
        self._rec_events: list = []
        self._rec_job = None
        self._rec_t0 = 0.0

        self._styles()
        self._build()
        self._bind_all_keys()
        self._load_last()

        self._hk = hotkeys.HotkeyListener()
        self._hk.register(self.cfg.hotkey_start, lambda: self.after(0, self.start_run))
        self._hk.register(self.cfg.hotkey_stop, lambda: self.after(0, self.stop_run))
        self._hk.register(self.cfg.hotkey_panic, lambda: self.after(0, self.panic))
        self._hk.register(getattr(self.cfg, "hotkey_record", "F10") or "F10",
                          lambda: self.after(0, self.toggle_record))
        self._hk.start()

        self._refresh_deps()
        if deps.missing_required():
            miss = "、".join(s["package"] for s in deps.missing_required())
            messagebox.showerror(
                "缺少必需依赖",
                f"缺少：{miss}\n\n请先在本目录运行：\npip install -r requirements.txt\n"
                "装好后再启动。可选组件（OCR / 录制）缺失不影响其余功能。",
                parent=self)
        self.after(120, self._tick)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.log("info", "就绪：左侧挑一个档案或预设，右键开始（F9）")

    # ================================================================== 样式
    def _styles(self) -> None:
        st = ttk.Style(self)
        try:
            st.theme_use("clam")
        except Exception:
            pass
        st.configure(".", background=BG, foreground=FG, fieldbackground=PANEL2,
                     bordercolor=LINE, lightcolor=LINE, darkcolor=LINE,
                     font=(FONT, 9))
        st.configure("TFrame", background=BG)
        st.configure("Card.TFrame", background=PANEL)
        st.configure("TLabel", background=BG, foreground=FG)
        st.configure("Card.TLabel", background=PANEL, foreground=FG)

        # 按钮：默认是「安静」的次级按钮，主操作另有 Primary，危险操作另有 Stop
        st.configure("TButton", background=PANEL2, foreground=FG,
                     bordercolor=LINE, focuscolor=BG, borderwidth=1,
                     focusthickness=0, padding=(12, 6), relief="flat")
        st.map("TButton",
               background=[("pressed", "#182642"), ("active", "#1B2A47"),
                           ("disabled", PANEL2)],
               foreground=[("disabled", "#5B6B85")],
               bordercolor=[("active", "#31456B")])
        st.configure("Primary.TButton", background=PRIMARY, foreground="#052E16",
                     borderwidth=0, padding=(18, 8), font=(FONT, 10, "bold"))
        st.map("Primary.TButton",
               background=[("pressed", "#16A34A"), ("active", "#2FDD6E"),
                           ("disabled", "#1E3B2A")],
               foreground=[("disabled", "#6B8F7A")])
        st.configure("Stop.TButton", background="#1A141F", foreground=DANGER,
                     bordercolor="#4A2531", borderwidth=1, padding=(16, 7))
        st.map("Stop.TButton",
               background=[("active", "#2A1A24"), ("disabled", "#141019")],
               foreground=[("disabled", "#6B4A50")])
        st.configure("Small.TButton", padding=(8, 3), font=(FONT, 8))

        st.configure("TEntry", fieldbackground=PANEL2, foreground=FG,
                     insertcolor=ACCENT, bordercolor=LINE, padding=4,
                     lightcolor=LINE, darkcolor=LINE)
        st.map("TEntry", fieldbackground=[("readonly", PANEL)],
               bordercolor=[("focus", ACCENT)])
        st.configure("TSpinbox", fieldbackground=PANEL2, foreground=FG,
                     arrowcolor=MUTED, bordercolor=LINE, padding=3,
                     insertcolor=ACCENT)
        st.map("TSpinbox", bordercolor=[("focus", ACCENT)])

        st.configure("TCheckbutton", background=PANEL, foreground=FG,
                     focuscolor=PANEL)
        st.map("TCheckbutton", background=[("active", PANEL)],
               indicatorcolor=[("selected", ACCENT), ("!selected", PANEL2)])

        st.configure("TCombobox", fieldbackground=PANEL2, background=PANEL2,
                     foreground=FG, arrowcolor=MUTED, bordercolor=LINE,
                     padding=4, lightcolor=LINE, darkcolor=LINE)
        st.map("TCombobox",
               fieldbackground=[("readonly", PANEL2), ("disabled", PANEL)],
               foreground=[("readonly", FG), ("disabled", MUTED)],
               bordercolor=[("focus", ACCENT)],
               selectbackground=[("readonly", PANEL2)],
               selectforeground=[("readonly", FG)])
        self.option_add("*TCombobox*Listbox.background", PANEL)
        self.option_add("*TCombobox*Listbox.foreground", FG)
        self.option_add("*TCombobox*Listbox.selectBackground", "#1B3350")
        self.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")
        self.option_add("*TCombobox*Listbox.borderWidth", 0)

        st.configure("Treeview", background=PANEL2, fieldbackground=PANEL2,
                     foreground=FG, bordercolor=PANEL2, borderwidth=0,
                     rowheight=27)
        st.configure("Treeview.Heading", background=PANEL2, foreground=MUTED,
                     font=(FONT, 8), padding=(6, 5), relief="flat",
                     borderwidth=0)
        st.map("Treeview.Heading", background=[("active", PANEL2)])
        st.map("Treeview", background=[("selected", "#1B3A55")],
               foreground=[("selected", "#FFFFFF")])

        for orient in ("Vertical", "Horizontal"):
            st.configure(f"{orient}.TScrollbar", background="#26364F",
                         troughcolor=BG, bordercolor=BG,
                         arrowcolor=MUTED, darkcolor="#26364F",
                         lightcolor="#26364F", arrowsize=10, relief="flat",
                         width=9)
            st.map(f"{orient}.TScrollbar",
                   background=[("active", "#3A4E6E")],
                   arrowcolor=[("active", ACCENT)])

    # ================================================================== 布局
    def _build(self) -> None:
        self._build_status()          # 先占住底部，窗口再矮也不会把状态栏挤没
        self._build_top()
        self.container = tk.Frame(self, bg=BG)
        self.container.pack(fill="both", expand=True)
        self.expert_view = tk.Frame(self.container, bg=BG)
        self._build_left(self.expert_view)
        self._build_right(self.expert_view)
        self.wizard_view = tk.Frame(self.container, bg=BG)
        self._build_wizard(self.wizard_view)
        if self._show_wizard:
            self.show_wizard()
        else:
            self.show_expert()

    def _build_top(self) -> None:
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=(18, 20), pady=(14, 12))

        # 准星 logo：纯 Canvas 画，不依赖图片文件，缩放也不糊
        mark = tk.Canvas(top, width=40, height=40, bg=BG, highlightthickness=0)
        mark.pack(side="left")
        mark.create_oval(5, 5, 35, 35, outline=ACCENT, width=2)
        mark.create_line(20, 11, 20, 29, fill=ACCENT, width=2)
        mark.create_line(11, 20, 29, 20, fill=ACCENT, width=2)
        mark.create_oval(16, 16, 24, 24, fill=PRIMARY, outline="")

        box = tk.Frame(top, bg=BG)
        box.pack(side="left", padx=(11, 0))
        tk.Label(box, text="DeltaSniper", bg=BG, fg=FG,
                 font=(FONT, 15, "bold")).pack(anchor="w")
        tk.Label(box, text="视觉自动化 · 抢购 / 游戏 / 办公 / 监控", bg=BG,
                 fg=MUTED, font=(FONT, 8)).pack(anchor="w", pady=(1, 0))

        self.btn_stop = ttk.Button(top, text="■  停止", style="Stop.TButton",
                                   command=self.stop_run, state="disabled")
        self.btn_stop.pack(side="right", padx=(8, 0))
        Tooltip(self.btn_stop, "停止当前任务（F8）")
        self.btn_start = ttk.Button(top, text="▶  开始", style="Primary.TButton",
                                    command=self.start_run)
        self.btn_start.pack(side="right")
        Tooltip(self.btn_start, "开始执行（F9）")

        self.lbl_state = tk.Label(top, text="● 待机", bg="#12203A", fg=MUTED,
                                  font=(FONT, 9, "bold"), padx=13, pady=7,
                                  highlightthickness=1, highlightbackground=LINE)
        self.lbl_state.pack(side="right", padx=(0, 14))

        # 向导 / 高级模式 切换：勾了「以后不再显示向导」也永远回得来
        self.btn_mode = ttk.Button(top, text="🧭  新手向导", command=self._toggle_mode)
        self.btn_mode.pack(side="right", padx=(0, 10))
        Tooltip(self.btn_mode, "新手向导 ⇄ 高级模式（随时可以来回切）")

        self.lbl_screen = tk.Label(top, text="", bg=BG, fg=MUTED, font=(MONO, 8))
        self.lbl_screen.pack(side="right", padx=(0, 18))

    # ------------------------------------------------------------------ 左栏
    def _build_left(self, parent) -> None:
        left = tk.Frame(parent, bg=SIDEBAR, width=324)
        left.pack(side="left", fill="y", padx=(16, 0), pady=(0, 12))
        left.pack_propagate(False)

        # 档案
        box = self._card(left, "配置档案", sub="你存的一套配置（可改可存）")
        self.lst_profiles = tk.Listbox(
            box, bg=PANEL2, fg=FG, selectbackground="#1B3A55",
            selectforeground="#FFFFFF", highlightthickness=1,
            highlightbackground=LINE, activestyle="none", height=6,
            font=(FONT, 9), relief="flat", borderwidth=0)
        self.lst_profiles.pack(fill="x")
        self.lst_profiles.bind("<<ListboxSelect>>", self._on_profile_select)
        row = tk.Frame(box, bg=PANEL)
        row.pack(fill="x", pady=(7, 0))
        for text, cmd, tip in (("新建", self.profile_new, "用当前设置新建一个档案"),
                               ("另存", self.profile_save_as, "复制成新档案，原档案不动"),
                               ("删除", self.profile_delete, "删除选中的档案")):
            b = ttk.Button(row, text=text, style="Small.TButton", command=cmd)
            b.pack(side="left", padx=(0, 3))
            Tooltip(b, tip)
        row2 = tk.Frame(box, bg=PANEL)
        row2.pack(fill="x", pady=(4, 0))
        b = ttk.Button(row2, text="导入", style="Small.TButton", command=self.profile_import)
        b.pack(side="left", padx=(0, 3))
        Tooltip(b, "从 .json 文件导入档案")
        b = ttk.Button(row2, text="导出", style="Small.TButton", command=self.profile_export)
        b.pack(side="left", padx=(0, 3))
        Tooltip(b, "把当前档案导出成 .json，方便分享")
        b = ttk.Button(row2, text="保存", style="Small.TButton", command=self.save_cfg)
        b.pack(side="left")
        Tooltip(b, "把当前设置写回这个档案（Ctrl+S）")

        # 预设：自绘下拉（ttk.Combobox 的弹层宽度跟着控件走，长名字必被裁）
        box = self._card(left, "预设模板", sub="现成模板，载入即用")
        self._preset_rows = []
        self._preset_index = 0
        self._preset_pop = None
        self._preset_bound = False
        self.btn_preset = tk.Button(
            box, text="浏览预设 ▾", anchor="w", justify="left",
            bg=PANEL2, fg=FG, activebackground="#1B2942", activeforeground=FG,
            relief="flat", bd=0, padx=10, pady=7, cursor="hand2",
            font=(FONT, 9), highlightthickness=1, highlightbackground=LINE,
            command=self.toggle_preset_popup)
        self.btn_preset.pack(fill="x")
        Tooltip(self.btn_preset, "点开预设列表：单击预览，双击直接载入")
        self.lbl_preset_name = tk.Label(
            box, text="", bg=PANEL, fg=FG, anchor="w", justify="left",
            wraplength=272, font=(FONT, 9))
        self.lbl_preset_name.pack(fill="x", pady=(8, 0))
        self.lbl_preset = tk.Label(
            box, text="", bg=PANEL, fg=MUTED, anchor="w", justify="left",
            wraplength=272, font=(FONT, 8))
        self.lbl_preset.pack(fill="x", pady=(2, 8))
        row = tk.Frame(box, bg=PANEL)
        row.pack(fill="x")
        b = ttk.Button(row, text="载入", style="Small.TButton", command=self.load_preset)
        b.pack(side="left", padx=(0, 3))
        Tooltip(b, "用选中的预设覆盖当前档案的全部步骤")
        b = ttk.Button(row, text="另存为预设", style="Small.TButton", command=self.preset_save_as)
        b.pack(side="left", padx=(0, 3))
        Tooltip(b, "把当前这套配置存进「我的预设」，以后随时载入")
        self.btn_preset_del = ttk.Button(row, text="删除", style="Small.TButton",
                                         command=self.preset_delete)
        self.btn_preset_del.pack(side="left")
        Tooltip(self.btn_preset_del, "只删「★ 我的预设」；内置预设删不掉（升级后还会回来）")
        self._refresh_presets()

        # 步骤
        box = self._card(left, "步骤", expand=True)
        cols = ("n", "name", "mode", "act")
        self.tree = ttk.Treeview(box, columns=cols, show="headings", height=8)
        self.tree.heading("n", text="#")
        self.tree.heading("name", text="名称")
        self.tree.heading("mode", text="判定")
        self.tree.heading("act", text="动作")
        self.tree.column("n", width=28, anchor="center", stretch=False)
        self.tree.column("name", width=150, anchor="w")
        self.tree.column("mode", width=62, anchor="center", stretch=False)
        self.tree.column("act", width=52, anchor="center", stretch=False)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self._on_step_select)
        self.tree.tag_configure("off", foreground=MUTED)
        self.lbl_empty = tk.Label(box, text="还没有步骤\n点下面「＋」新建，或载入上方预设",
                                  bg=PANEL2, fg=MUTED, font=(FONT, 9),
                                  justify="center", bd=0)
        row = tk.Frame(box, bg=PANEL)
        row.pack(fill="x", pady=(7, 0))
        for text, cmd, tip in (("＋", self.step_add, "新增一步"),
                               ("副本", self.step_dup, "复制选中步骤"),
                               ("删除", self.step_del, "删除选中步骤"),
                               ("↑", lambda: self.step_move(-1), "上移"),
                               ("↓", lambda: self.step_move(1), "下移")):
            b = ttk.Button(row, text=text, width=5 if text not in ("副本", "删除") else 6,
                           style="Small.TButton", command=cmd)
            b.pack(side="left", padx=(0, 3))
            Tooltip(b, tip)

    def _scroll_page(self, nb, title: str) -> tk.Frame:
        """带竖向滚动的标签页，返回内容父容器（窗口小的时候不至于看不到下半截）。"""
        page = nb.page(title)
        canvas = tk.Canvas(page, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(page, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(canvas, bg=BG)
        win = canvas.create_window((0, 0), window=inner, anchor="nw")

        def _fit(_e=None):
            canvas.configure(scrollregion=canvas.bbox("all"))
            canvas.itemconfigure(win, width=canvas.winfo_width())

        inner.bind("<Configure>", _fit)
        canvas.bind("<Configure>", _fit)
        if not hasattr(self, "_canvases"):
            self._canvases = []
        self._canvases.append(canvas)
        return inner

    def _card(self, parent, title: str, sub: str = "", expand: bool = False) -> tk.Frame:
        """卡片：圆角做不了，用 1px 描边 + 左侧色条 + 标题排版做出层次。"""
        outer = tk.Frame(parent, bg=PANEL, highlightthickness=1,
                         highlightbackground=LINE)
        outer.pack(fill="both" if expand else "x",
                   expand=bool(expand), pady=(0, 10))
        head = tk.Frame(outer, bg=PANEL)
        head.pack(fill="x", padx=12, pady=(10, 6))
        tk.Frame(head, bg=ACCENT, width=3, height=12).pack(side="left", pady=1)
        tk.Label(head, text=title, bg=PANEL, fg=FG, anchor="w",
                 font=(FONT, 9, "bold")).pack(side="left", padx=(7, 0))
        if sub:
            tk.Label(head, text=sub, bg=PANEL, fg=MUTED,
                     font=(FONT, 8)).pack(side="right")
        inner = tk.Frame(outer, bg=PANEL)
        inner.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        return inner

    # ------------------------------------------------------------------ 右栏
    def _build_right(self, parent) -> None:
        right = tk.Frame(parent, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(14, 16))
        self.nb = _Tabs(right)
        self.nb.pack(fill="both", expand=True)
        self.nb.on_change = self._on_tab_change
        self._build_tab_step(self.nb)
        self._build_tab_scene(self.nb)
        self._build_tab_record(self.nb)
        self._build_tab_log(self.nb)
        self._build_tab_help(self.nb)

    def _build_tab_step(self, nb) -> None:
        page = nb.page("步骤编辑")

        head = tk.Frame(page, bg=BG)
        head.pack(fill="x", pady=(8, 0))
        self.lbl_step_head = tk.Label(head, text="未选择步骤", bg=BG, fg=FG,
                                      font=(FONT, 11, "bold"))
        self.lbl_step_head.pack(side="left", padx=2)
        self.lbl_step_sub = tk.Label(head, text="", bg=BG, fg=MUTED, font=(FONT, 9))
        self.lbl_step_sub.pack(side="left", padx=10, pady=(3, 0))
        self.lbl_step_issue = tk.Label(head, text="", bg=BG, fg=WARN, font=(FONT, 9),
                                       anchor="w")
        self.lbl_step_issue.pack(side="left", padx=10)

        wrap = tk.Frame(page, bg=BG)
        wrap.pack(fill="both", expand=True, pady=(6, 0))
        self.canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        hb = ttk.Scrollbar(wrap, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=sb.set, xscrollcommand=hb.set)
        sb.pack(side="right", fill="y")
        self._hbar = hb
        self._hbar_on = False
        self.canvas.pack(side="left", fill="both", expand=True)
        inner = tk.Frame(self.canvas, bg=BG)
        self._inner = inner
        win = self.canvas.create_window((0, 0), window=inner, anchor="nw",
                                        width=900)
        self._editor_win = win
        inner.bind("<Configure>", lambda e: self._fit_editor())
        self.canvas.bind("<Configure>", lambda e: self._fit_editor())
        self.bind_all("<MouseWheel>", self._on_wheel, add="+")

        self._build_editor(inner)

    def _fit_editor(self) -> None:
        """让编辑区既铺满画布，又在窗口太窄时按内容宽度出现横向滚动条。"""
        try:
            self.canvas.configure(scrollregion=self.canvas.bbox("all"))
            need = max(self.canvas.winfo_width() - 2,
                       self._inner.winfo_reqwidth())
            cur = int(float(self.canvas.itemcget(self._editor_win, "width") or 0))
            if abs(cur - need) > 2:
                self.canvas.itemconfigure(self._editor_win, width=need)
            want = need > self.canvas.winfo_width() + 2
            if want != self._hbar_on:
                self._hbar_on = want
                if want:
                    self._hbar.pack(side="bottom", fill="x")
                else:
                    self._hbar.pack_forget()
        except Exception:
            pass

    def _build_editor(self, parent) -> None:
        # ---------------- 基础
        b = self._section(parent, "基础")
        self.v_name = tk.StringVar()
        self.v_enabled = tk.BooleanVar(value=True)
        self.v_required = tk.BooleanVar(value=True)
        self.v_note = tk.StringVar()
        self._grid(b, 0, [("步骤名称", self._entry(b, self.v_name, 22)),
                          ("", None)])
        self._chk(b, text="启用", variable=self.v_enabled).grid(
            row=0, column=3, sticky="w", padx=(8, 4))
        self._chk(b, text="必须成功（失败就中止）",
                        variable=self.v_required).grid(row=0, column=4, columnspan=3,
                                                       sticky="w")
        self._grid(b, 1, [("备注", self._entry(b, self.v_note, 40))])
        b.grid_columnconfigure(1, weight=1)

        # ---------------- 观察
        b = self._section(parent, "① 什么时候动手（看哪里、看到什么）")
        self.v_mode = tk.StringVar()
        self.v_threshold = tk.StringVar()
        self.v_invert = tk.BooleanVar()
        self.v_stride = tk.StringVar()
        self._grid(b, 0, [
            ("判定方式", self._combo(b, self.v_mode,
                                 [cfgmod.MODE_LABELS[m] for m in cfgmod.MODES],
                                 self._on_mode_change, 22)),
            ("阈值", self._entry(b, self.v_threshold, 6)),
            ("", None),
        ])
        self._chk(b, text="取反（找消失 / 变灰）", variable=self.v_invert).grid(
            row=0, column=4, columnspan=2, sticky="w", padx=(10, 0))
        self._grid(b, 1, [("跳采样步长", self._spin(b, self.v_stride, 1, 8, 1, 5)),
                          ("", None)])
        tk.Label(b, text="1=最准，2=快 4 倍（推荐），4=更快但小按钮容易漏",
                 bg=PANEL, fg=MUTED, font=(FONT, 8)).grid(
            row=1, column=3, columnspan=3, sticky="w", padx=(8, 0))

        self.v_rx, self.v_ry = tk.StringVar(), tk.StringVar()
        self.v_rw, self.v_rh = tk.StringVar(), tk.StringVar()
        r = tk.Frame(b, bg=PANEL)
        r.grid(row=2, column=0, columnspan=6, sticky="w", pady=(6, 0))
        tk.Label(r, text="监视区域", bg=PANEL, fg=FG, width=7, anchor="w").pack(side="left")
        for lab, var in (("x", self.v_rx), ("y", self.v_ry),
                         ("宽", self.v_rw), ("高", self.v_rh)):
            tk.Label(r, text=lab, bg=PANEL, fg=MUTED).pack(side="left", padx=(5, 1))
            ttk.Entry(r, textvariable=var, width=5).pack(side="left")
        ttk.Button(r, text="框选", width=6, command=self.pick_region).pack(side="left", padx=(10, 3))
        ttk.Button(r, text="前台窗口", width=8,
                   command=self.region_from_window).pack(side="left", padx=3)
        ttk.Button(r, text="全屏", width=5, command=self.region_full).pack(side="left", padx=3)

        # 各判定方式的参数
        self.f_mode = tk.Frame(b, bg=PANEL)
        self.f_mode.grid(row=3, column=0, columnspan=6, sticky="we", pady=(8, 0))

        # 绿色
        self.f_green = tk.Frame(self.f_mode, bg=PANEL)
        self.v_min_g, self.v_diff_r, self.v_diff_b = (tk.StringVar(), tk.StringVar(),
                                                      tk.StringVar())
        self._grid(self.f_green, 0, [
            ("绿通道 ≥", self._spin(self.f_green, self.v_min_g, 0, 255, 5, 5)),
            ("比红高 ≥", self._spin(self.f_green, self.v_diff_r, 0, 255, 5, 5)),
            ("比蓝高 ≥", self._spin(self.f_green, self.v_diff_b, 0, 255, 5, 5)),
            ("", None),
        ])
        tk.Label(self.f_green, text="只看「偏绿的像素占比」，按钮由灰变绿时占比会跳变",
                 bg=PANEL, fg=MUTED, font=(FONT, 8)).grid(
            row=1, column=0, columnspan=6, sticky="w", pady=(2, 0))

        # 颜色
        self.f_color = tk.Frame(self.f_mode, bg=PANEL)
        self.v_cr, self.v_cg, self.v_cb = (tk.StringVar(), tk.StringVar(),
                                           tk.StringVar())
        self.v_tol = tk.StringVar()
        self._grid(self.f_color, 0, [
            ("目标色 R", self._spin(self.f_color, self.v_cr, 0, 255, 1, 5)),
            ("G", self._spin(self.f_color, self.v_cg, 0, 255, 1, 5)),
            ("B", self._spin(self.f_color, self.v_cb, 0, 255, 1, 5)),
            ("容差", self._spin(self.f_color, self.v_tol, 0, 128, 2, 5)),
        ])
        r = tk.Frame(self.f_color, bg=PANEL)
        r.grid(row=1, column=0, columnspan=6, sticky="w", pady=(4, 0))
        ttk.Button(r, text="从屏幕取色", command=self.pick_color).pack(side="left")
        self.swatch = tk.Label(r, text="　", bg="#3cdc78", width=4,
                               relief="flat", bd=0)
        self.swatch.pack(side="left", padx=8)
        tk.Label(r, text="判定「这个颜色占区域的比例」", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")

        # 采样点
        self.f_point = tk.Frame(self.f_mode, bg=PANEL)
        self.v_px, self.v_py = tk.StringVar(), tk.StringVar()
        self._grid(self.f_point, 0, [
            ("点偏移 x", self._spin(self.f_point, self.v_px, 0, 9999, 1, 6)),
            ("y", self._spin(self.f_point, self.v_py, 0, 9999, 1, 6)),
            ("容差", self._spin(self.f_point, self.v_tol, 0, 128, 2, 5)),
        ])
        r = tk.Frame(self.f_point, bg=PANEL)
        r.grid(row=1, column=0, columnspan=6, sticky="w", pady=(4, 0))
        ttk.Button(r, text="选屏幕上的点", command=self.pick_point_offset).pack(side="left")
        tk.Label(r, text="只比较一个小方块的颜色——按钮很小或颜色常变时用",
                 bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(side="left", padx=8)

        # 模板
        self.f_template = tk.Frame(self.f_mode, bg=PANEL)
        self.v_tpl = tk.StringVar()
        r = tk.Frame(self.f_template, bg=PANEL)
        r.pack(fill="x")
        tk.Label(r, text="模板图", bg=PANEL, fg=FG, width=8, anchor="w").pack(side="left")
        ttk.Entry(r, textvariable=self.v_tpl, width=48).pack(side="left")
        ttk.Button(r, text="选择", command=self.choose_template).pack(side="left", padx=4)
        ttk.Button(r, text="从屏幕截取", command=self.capture_template).pack(side="left", padx=4)
        ttk.Button(r, text="清空", command=lambda: self.v_tpl.set("")).pack(side="left")
        tk.Label(self.f_template,
                 text="把按钮/图标截成小图，屏幕上任何位置出现都能认出来（会稍微慢一点，建议配跳采样=1）",
                 bg=PANEL, fg=MUTED, font=(FONT, 8), anchor="w").pack(fill="x", pady=(3, 0))

        # 画面变化
        self.f_diff = tk.Frame(self.f_mode, bg=PANEL)
        self.v_ref = tk.StringVar()
        r = tk.Frame(self.f_diff, bg=PANEL)
        r.pack(fill="x")
        tk.Label(r, text="基准图", bg=PANEL, fg=FG, width=8, anchor="w").pack(side="left")
        ttk.Entry(r, textvariable=self.v_ref, width=48).pack(side="left")
        ttk.Button(r, text="设为当前画面", command=self.set_reference).pack(side="left", padx=4)
        ttk.Button(r, text="清空", command=lambda: self.v_ref.set("")).pack(side="left")
        tk.Label(self.f_diff, text="和「刚才的静止画面」比，画面变了就算命中——适合弹窗出现、加载完成",
                 bg=PANEL, fg=MUTED, font=(FONT, 8), anchor="w").pack(fill="x", pady=(3, 0))

        # 亮度
        self.f_bright = tk.Frame(self.f_mode, bg=PANEL)
        tk.Label(self.f_bright, text="区域平均亮度的占比（0~1）。配合「取反」可以找变暗，"
                                    "适合闪白、断电、加载黑屏。",
                 bg=PANEL, fg=MUTED, font=(FONT, 8), anchor="w").pack(fill="x")

        # 立刻命中
        self.f_always = tk.Frame(self.f_mode, bg=PANEL)
        tk.Label(self.f_always,
                 text="不判断画面，轮到这一步就动手（录制回放的每一步都是这种）。"
                      "节奏靠「动作后等待」控制。",
                 bg=PANEL, fg=MUTED, font=(FONT, 8), anchor="w",
                 justify="left", wraplength=760).grid(row=0, column=0,
                                                     columnspan=6, sticky="w")

        # 文字识别
        self.f_ocr = tk.Frame(self.f_mode, bg=PANEL)
        self.v_tpat = tk.StringVar()
        self.v_olang = tk.StringVar()
        self._grid(self.f_ocr, 0, [
            ("要找的内容", self._entry(self.f_ocr, self.v_tpat, 30)),
            ("语言", self._combo(self.f_ocr, self.v_olang,
                              ["自动（优先中文）", "中文", "英文"], None, 14)),
        ])
        r = tk.Frame(self.f_ocr, bg=PANEL)
        r.grid(row=1, column=0, columnspan=6, sticky="w", pady=(4, 0))
        tk.Label(r, text="直接写文字（「立即购买」）= 出现就算命中；"
                         "写数字条件（>=1000、<=5）= 满足就算命中；"
                         "写 /正则/ = 自定义匹配",
                 bg=PANEL, fg=MUTED, font=(FONT, 8), anchor="w",
                 justify="left").pack(side="left")
        tk.Label(self.f_ocr,
                 text="走系统自带 OCR（离线、免安装）。单次约 2~30ms，适合价格、倒计时、"
                      "血量等读数判断；拼速度的抢购请用「绿色亮块占比」。",
                 bg=PANEL, fg=MUTED, font=(FONT, 8), anchor="w",
                 justify="left").grid(row=2, column=0, columnspan=6,
                                     sticky="w", pady=(3, 0))

        r = tk.Frame(b, bg=PANEL)
        r.grid(row=4, column=0, columnspan=6, sticky="w", pady=(10, 0))
        ttk.Button(r, text="探测当前值", command=self.probe_step).pack(side="left")
        self.lbl_probe = tk.Label(r, text="", bg=PANEL, fg=MUTED, font=(MONO, 8),
                                  anchor="w")
        self.lbl_probe.pack(side="left", padx=10)

        # ---------------- 动作
        b = self._section(parent, "② 动手做什么")
        self.v_action = tk.StringVar()
        self._grid(b, 0, [
            ("动作", self._combo(b, self.v_action,
                             [cfgmod.ACTION_LABELS[a] for a in cfgmod.ACTIONS],
                             self._on_action_change, 26)),
            ("", None),
        ])
        ttk.Button(b, text="试做一次（演练）", command=self.try_action).grid(
            row=0, column=3, sticky="w", padx=(10, 0))
        self.lbl_action_note = tk.Label(b, text="", bg=PANEL, fg=MUTED, anchor="w",
                                        font=(FONT, 8))
        self.lbl_action_note.grid(row=0, column=4, columnspan=2, sticky="w")

        self.f_act = tk.Frame(b, bg=PANEL)
        self.f_act.grid(row=1, column=0, columnspan=6, sticky="we", pady=(6, 0))

        # 点击
        self.f_click = tk.Frame(self.f_act, bg=PANEL)
        self.v_cx, self.v_cy = tk.StringVar(), tk.StringVar()
        self.v_clicks, self.v_interval = tk.StringVar(), tk.StringVar()
        self.v_button = tk.StringVar()
        r = tk.Frame(self.f_click, bg=PANEL)
        r.pack(fill="x")
        tk.Label(r, text="点击坐标", bg=PANEL, fg=FG, width=8, anchor="w").pack(side="left")
        for lab, var in (("x", self.v_cx), ("y", self.v_cy)):
            tk.Label(r, text=lab, bg=PANEL, fg=MUTED).pack(side="left", padx=(6, 2))
            ttk.Entry(r, textvariable=var, width=6).pack(side="left")
        ttk.Button(r, text="屏幕取点", command=self.pick_click_point).pack(side="left", padx=6)
        ttk.Button(r, text="用区域中心",
                   command=self.use_region_center).pack(side="left", padx=4)
        r2 = tk.Frame(self.f_click, bg=PANEL)
        r2.pack(fill="x", pady=(4, 0))
        tk.Label(r2, text="连发次数", bg=PANEL, fg=MUTED).pack(side="left")
        ttk.Spinbox(r2, textvariable=self.v_clicks, from_=1, to=50, width=5).pack(side="left", padx=(4, 10))
        tk.Label(r2, text="间隔(秒)", bg=PANEL, fg=MUTED).pack(side="left")
        ttk.Entry(r2, textvariable=self.v_interval, width=7).pack(side="left", padx=(4, 10))
        tk.Label(r2, text="鼠标键", bg=PANEL, fg=MUTED).pack(side="left")
        ttk.Combobox(r2, textvariable=self.v_button, state="readonly", width=8,
                     values=["left", "right", "middle"]).pack(side="left", padx=4)

        # 拖拽
        self.f_drag = tk.Frame(self.f_act, bg=PANEL)
        self.v_dx, self.v_dy = tk.StringVar(), tk.StringVar()
        r = tk.Frame(self.f_drag, bg=PANEL)
        r.pack(fill="x")
        tk.Label(r, text="拖到", bg=PANEL, fg=FG, width=8, anchor="w").pack(side="left")
        for lab, var in (("x", self.v_dx), ("y", self.v_dy)):
            tk.Label(r, text=lab, bg=PANEL, fg=MUTED).pack(side="left", padx=(6, 2))
            ttk.Entry(r, textvariable=var, width=8).pack(side="left")
        ttk.Button(r, text="屏幕取终点", command=self.pick_drag_target).pack(side="left", padx=8)

        # 按键
        self.f_key = tk.Frame(self.f_act, bg=PANEL)
        self.v_keys = tk.StringVar()
        r = tk.Frame(self.f_key, bg=PANEL)
        r.pack(fill="x")
        tk.Label(r, text="按键", bg=PANEL, fg=FG, width=8, anchor="w").pack(side="left")
        ttk.Entry(r, textvariable=self.v_keys, width=22).pack(side="left")
        tk.Label(r, text="例：enter　ctrl+v　alt+F4　enter,space", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left", padx=8)

        # 文本
        self.f_text = tk.Frame(self.f_act, bg=PANEL)
        self.v_text = tk.StringVar()
        r = tk.Frame(self.f_text, bg=PANEL)
        r.pack(fill="x")
        tk.Label(r, text="输入文本", bg=PANEL, fg=FG, width=8, anchor="w").pack(side="left")
        ttk.Entry(r, textvariable=self.v_text, width=52).pack(side="left")
        tk.Label(r, text="中文也可直接输入", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left", padx=8)

        # 滚轮
        self.f_scroll = tk.Frame(self.f_act, bg=PANEL)
        self.v_scroll = tk.StringVar()
        r = tk.Frame(self.f_scroll, bg=PANEL)
        r.pack(fill="x")
        tk.Label(r, text="滚动格数", bg=PANEL, fg=FG, width=8, anchor="w").pack(side="left")
        ttk.Spinbox(r, textvariable=self.v_scroll, from_=-30, to=30, width=6).pack(side="left")
        tk.Label(r, text="负数向下，正数向上；在点击坐标处滚", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left", padx=8)

        # 通用时序
        r = tk.Frame(b, bg=PANEL)
        r.grid(row=2, column=0, columnspan=6, sticky="w", pady=(8, 0))
        tk.Label(r, text="动作后等待(秒)", bg=PANEL, fg=MUTED).pack(side="left")
        self.v_settle = tk.StringVar()
        ttk.Entry(r, textvariable=self.v_settle, width=7).pack(side="left", padx=(4, 12))
        tk.Label(r, text="给界面反应时间；抢购建议 0.03~0.08", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")

        # ---------------- 节奏
        b = self._collapsible_section(
            parent, "③ 高级：节奏与安全（抢购 / 挂机 / 监控）")
        self.v_spam = tk.BooleanVar()
        self.v_pre = tk.BooleanVar()
        self.v_preint = tk.StringVar()
        self.v_cool = tk.StringVar()
        self.v_timeout = tk.StringVar()
        self.v_verify = tk.BooleanVar()
        self.v_retries = tk.StringVar()
        self.v_repeat = tk.StringVar()
        self.chk_spam = self._chk(
            b, text="连点模式：命中后持续点，同时盯下一步（弹窗一出现立刻点掉）",
            variable=self.v_spam)
        self.chk_spam.grid(row=0, column=0, columnspan=6, sticky="w")
        r = tk.Frame(b, bg=PANEL)
        r.grid(row=1, column=0, columnspan=6, sticky="w", pady=(6, 0))
        self.chk_pre = self._chk(r, text="守候期就预热点击（按钮不换色也能抢）",
                                 variable=self.v_pre)
        self.chk_pre.pack(side="left")
        tk.Label(r, text=" 间隔", bg=PANEL, fg=MUTED).pack(side="left")
        ttk.Entry(r, textvariable=self.v_preint, width=6).pack(side="left", padx=4)
        tk.Label(r, text="秒　命中后冷却", bg=PANEL, fg=MUTED).pack(side="left", padx=(10, 0))
        ttk.Entry(r, textvariable=self.v_cool, width=6).pack(side="left", padx=4)
        tk.Label(r, text="秒", bg=PANEL, fg=MUTED).pack(side="left")

        r = tk.Frame(b, bg=PANEL)
        r.grid(row=2, column=0, columnspan=6, sticky="w", pady=(6, 0))
        tk.Label(r, text="本步超时(秒)", bg=PANEL, fg=MUTED).pack(side="left")
        ttk.Entry(r, textvariable=self.v_timeout, width=7).pack(side="left", padx=(4, 12))
        tk.Label(r, text="0 = 一直等", bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(side="left")
        tk.Label(r, text="　完成条件(0=常驻)", bg=PANEL, fg=MUTED).pack(side="left")
        ttk.Spinbox(r, textvariable=self.v_repeat, from_=0, to=9999,
                    width=5).pack(side="left", padx=4)

        r = tk.Frame(b, bg=PANEL)
        r.grid(row=3, column=0, columnspan=6, sticky="w", pady=(6, 0))
        self._chk(r, text="动作后校验（没生效就补做）",
                  variable=self.v_verify).pack(side="left")
        tk.Label(r, text="补做", bg=PANEL, fg=MUTED).pack(side="left", padx=(10, 0))
        ttk.Spinbox(r, textvariable=self.v_retries, from_=0, to=20,
                    width=4).pack(side="left", padx=4)
        tk.Label(b, text="「完成条件」=命中几次算这一步做完，0 表示一直盯到停止；"
                         "并行监控时同样是命中次数。",
                 bg=PANEL, fg=MUTED, font=(FONT, 8), anchor="w",
                 justify="left", wraplength=820).grid(
            row=4, column=0, columnspan=6, sticky="w", pady=(6, 0))

        self._show_mode_frame()
        self._show_action_frame()

    def _sync_parallel_controls(self) -> None:
        """并行模式下「连点 / 预热」不生效，把它们置灰并写清原因。"""
        parallel = "并行" in (self.v_rmode.get() or "")
        for name in ("chk_spam", "chk_pre"):
            w = getattr(self, name, None)
            if w is not None:
                w.set_enabled(not parallel)
        note = getattr(self, "lbl_rmode_note", None)
        if note is not None:
            note.configure(text="并行时「连点 / 预热」不生效，要连点请用顺序执行"
                           if parallel else "")

    # ------------------------------------------------------------------ 场景页
    def _build_tab_scene(self, nb) -> None:
        page = self._scroll_page(nb, "  场景与安全  ")

        b = self._section(page, "场景")
        self.v_cname = tk.StringVar()
        self.v_ccat = tk.StringVar()
        self.v_cdesc = tk.StringVar()
        self._grid(b, 0, [("场景名", self._entry(b, self.v_cname, 34)),
                          ("分类", self._combo(b, self.v_ccat, list(cfgmod.CATEGORIES),
                                            None, 10))])
        self._grid(b, 1, [("说明", self._entry(b, self.v_cdesc, 46))])
        b.grid_columnconfigure(1, weight=1)

        b = self._section(page, "运行方式")
        self.v_rmode = tk.StringVar()
        self.v_loop = tk.BooleanVar()
        self.v_loopint = tk.StringVar()
        self.v_poll = tk.StringVar()
        self.v_confirm = tk.StringVar()
        self.v_startat = tk.StringVar()
        self.v_auto = tk.BooleanVar()
        r = tk.Frame(b, bg=PANEL)
        r.grid(row=0, column=0, columnspan=6, sticky="w")
        tk.Label(r, text="模式", bg=PANEL, fg=MUTED).pack(side="left")
        self.cb_rmode = ttk.Combobox(
            r, textvariable=self.v_rmode, state="readonly", width=26,
            values=["顺序执行（抢购：一步步来）",
                    "并行监控（多个目标同时盯）"])
        self.cb_rmode.pack(side="left", padx=4)
        self.cb_rmode.bind("<<ComboboxSelected>>",
                           lambda _e: self._sync_parallel_controls())
        self.lbl_rmode_note = tk.Label(r, text="", bg=PANEL, fg=MUTED,
                                       font=(FONT, 8))
        self.lbl_rmode_note.pack(side="left", padx=(6, 0))
        self._chk(r, text="完成后重新开始", variable=self.v_loop).pack(side="left", padx=(14, 0))
        tk.Label(r, text="间隔", bg=PANEL, fg=MUTED).pack(side="left")
        ttk.Entry(r, textvariable=self.v_loopint, width=6).pack(side="left", padx=4)
        tk.Label(r, text="秒", bg=PANEL, fg=MUTED).pack(side="left")

        r = tk.Frame(b, bg=PANEL)
        r.grid(row=1, column=0, columnspan=6, sticky="w", pady=(8, 0))
        tk.Label(r, text="每轮额外 sleep", bg=PANEL, fg=MUTED).pack(side="left")
        ttk.Entry(r, textvariable=self.v_poll, width=6).pack(side="left", padx=4)
        tk.Label(r, text="秒（0=全速；纯监控时设 0.2 更省电）", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")

        r = tk.Frame(b, bg=PANEL)
        r.grid(row=2, column=0, columnspan=6, sticky="w", pady=(6, 0))
        tk.Label(r, text="定时开抢", bg=PANEL, fg=MUTED).pack(side="left")
        ttk.Entry(r, textvariable=self.v_startat, width=10).pack(side="left", padx=4)
        tk.Label(r, text="HH:MM:SS（留空=立刻；到点自动开始）", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")

        r = tk.Frame(b, bg=PANEL)
        r.grid(row=3, column=0, columnspan=6, sticky="w", pady=(6, 0))
        tk.Label(r, text="收尾补点", bg=PANEL, fg=MUTED).pack(side="left")
        ttk.Spinbox(r, textvariable=self.v_confirm, from_=0, to=5, width=4).pack(side="left", padx=4)
        tk.Label(r, text="次（点完再补几下，抢购可设 1）", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left")
        self._chk(r, text="开始前自动定位目标色块", variable=self.v_auto).pack(side="left", padx=(18, 0))

        b = self._section(page, "目标窗口（绑定后抓图快约 18 倍，窗口移动也不点错）")
        self.v_capmode = tk.StringVar()
        self.v_target = tk.StringVar()
        r = tk.Frame(b, bg=PANEL)
        r.grid(row=0, column=0, columnspan=6, sticky="w")
        tk.Label(r, text="抓图方式", bg=PANEL, fg=MUTED).pack(side="left")
        self.cmb_cap = ttk.Combobox(
            r, textvariable=self.v_capmode, state="readonly", width=14,
            values=["自动（推荐）", "窗口直抓（最快）", "屏幕抓图（兼容）"])
        self.cmb_cap.pack(side="left", padx=4)
        tk.Label(r, text="目标窗口标题", bg=PANEL, fg=MUTED).pack(side="left", padx=(14, 0))
        ttk.Entry(r, textvariable=self.v_target, width=24).pack(side="left", padx=4)
        ttk.Button(r, text="从当前窗口取", command=self.pick_target_window).pack(side="left", padx=3)

        r = tk.Frame(b, bg=PANEL)
        r.grid(row=1, column=0, columnspan=6, sticky="w", pady=(6, 0))
        b2 = ttk.Button(r, text="列出所有窗口…", command=self.choose_target_window)
        b2.pack(side="left")
        Tooltip(b2, "不知道目标窗口叫什么名字时，从这里挑一个")
        tk.Label(r, text="不知道窗口叫什么就点左边，从列表里挑", bg=PANEL, fg=MUTED,
                 font=(FONT, 8)).pack(side="left", padx=(8, 0))

        tk.Label(b, text="留空 = 用当前前台窗口。绑到具体窗口后，游戏/软件在后台、被别的窗口挡住也能抓到自己"
                        "的画面（窗口直抓读的是窗口自己的绘制表面，不受遮挡影响）；独占全屏游戏请改「屏幕抓图」。",
                 bg=PANEL, fg=MUTED, font=(FONT, 8), anchor="w", justify="left",
                 wraplength=940).grid(row=2, column=0, columnspan=6, sticky="w", pady=(6, 0))

        b = self._section(page, "安全阀")
        self.v_dry = tk.BooleanVar()
        self.v_maxclicks = tk.StringVar()
        self.v_maxruntime = tk.StringVar()
        self.v_requirefg = tk.BooleanVar()
        self.v_wintitle = tk.StringVar()
        self.v_prockw = tk.StringVar()
        self._chk(b, text="演练模式：只判定、不点击（第一次用新配置请先开着跑一遍）",
                        variable=self.v_dry).grid(row=0, column=0, columnspan=6, sticky="w")
        r = tk.Frame(b, bg=PANEL)
        r.grid(row=1, column=0, columnspan=6, sticky="w", pady=(6, 0))
        tk.Label(r, text="注入上限", bg=PANEL, fg=MUTED).pack(side="left")
        ttk.Entry(r, textvariable=self.v_maxclicks, width=7).pack(side="left", padx=4)
        tk.Label(r, text="次　最长运行", bg=PANEL, fg=MUTED).pack(side="left", padx=(10, 0))
        ttk.Entry(r, textvariable=self.v_maxruntime, width=8).pack(side="left", padx=4)
        tk.Label(r, text="秒（0=不限）", bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(side="left")

        self._chk(b, text="只在前台是目标程序时动手（防止点错窗口）",
                        variable=self.v_requirefg).grid(row=2, column=0, columnspan=6,
                                                       sticky="w", pady=(8, 0))
        self._grid(b, 3, [("窗口标题包含", self._entry(b, self.v_wintitle, 30)),
                          ("进程名包含", self._entry(b, self.v_prockw, 20))])
        tk.Label(b, text="标题或进程名任一命中就放行（逗号分隔多个）。",
                 bg=PANEL, fg=MUTED, font=(FONT, 8), anchor="w").grid(
            row=4, column=0, columnspan=6, sticky="w", pady=(4, 0))

        b = self._section(page, "快捷键与日志")
        self.v_hk_start = tk.StringVar()
        self.v_hk_stop = tk.StringVar()
        self.v_hk_panic = tk.StringVar()
        r = tk.Frame(b, bg=PANEL)
        r.grid(row=0, column=0, columnspan=6, sticky="w")
        from . import hotkeys as _hotkeys
        for lab, var in (("开始", self.v_hk_start), ("停止", self.v_hk_stop),
                         ("急停", self.v_hk_panic)):
            tk.Label(r, text=lab, bg=PANEL, fg=MUTED).pack(side="left")
            ttk.Combobox(r, textvariable=var, width=7, state="readonly",
                         values=_hotkeys.choices()).pack(side="left", padx=(4, 12))
        r2 = tk.Frame(b, bg=PANEL)
        r2.grid(row=1, column=0, columnspan=6, sticky="w", pady=(8, 0))
        ttk.Button(r2, text="环境自检", command=self.self_check).pack(side="left")
        ttk.Button(r2, text="打开日志文件夹", command=self.open_log_dir).pack(side="left", padx=(6, 0))
        ttk.Button(r2, text="打开配置文件夹", command=self.open_home_dir).pack(side="left", padx=6)
        self.lbl_deps = tk.Label(r2, text="", bg=PANEL, fg=MUTED, font=(FONT, 8))
        self.lbl_deps.pack(side="left", padx=8)

    def _refresh_deps(self) -> None:
        from . import deps
        miss = deps.missing_required()
        if miss:
            self.lbl_deps.configure(
                text="缺少必需组件：" + "、".join(s["package"] for s in miss), fg=ERR)
        else:
            self.lbl_deps.configure(text=deps.summary(), fg=MUTED)

    # ------------------------------------------------------------------ 自检
    def self_check(self) -> None:
        """在界面里跑一遍环境自检：DPI、前台识别、抓屏与判定耗时。"""
        if self.engine.running:
            self.log("warn", "正在运行，先按 F8 停止再自检。")
            return
        self.log("info", "开始环境自检…")
        steps = [s for s in self.cfg.steps if s.enabled] or self.cfg.steps

        def work():
            try:
                sw, sh = winapi.screen_size()
                vx, vy, vw, vh = winapi.virtual_screen()
                self.log("info", f"屏幕 {sw}×{sh}　虚拟桌面 {vw}×{vh} @ ({vx},{vy})　"
                                 f"DPI {winapi._dpi_mode}")
                ok, title, proc = SniperEngine.foreground_state(self.cfg)
                self.log("info", f"前台窗口：{title or '（无）'}　进程：{proc or '（未知）'}"
                                 f"　前台校验：{'通过' if ok else '不通过'}")

                step = steps[self._cur] if steps and 0 <= self._cur < len(steps) else (steps[0] if steps else None)
                if step is None:
                    self.log("warn", "还没有步骤，跳过耗时测量。先加一个步骤再自检。")
                    return
                det = vision.make_detector(step)
                if not det.ready:
                    self.log("warn", f"当前判定不可用：{det.error}")

                r = step.rect()
                with capture.Grabber(r) as g:
                    n = 40
                    t0 = time.perf_counter()
                    for _ in range(n):
                        img = g.grab()
                    t1 = time.perf_counter()
                    for _ in range(n):
                        det.detect(img)
                    t2 = time.perf_counter()
                grab = (t1 - t0) / n * 1000
                judge = (t2 - t1) / n * 1000
                self.log("ok", f"步骤「{step.name}」区域 {r[2]}×{r[3]}："
                               f"抓屏 {grab:.2f}ms/帧（约 {1000 / grab:.0f} 帧/秒）　"
                               f"判定 {judge:.3f}ms/帧")

                if det.ready:
                    hit, val = det.detect(img)
                    self.log("info", f"当前判定值 {val:.4f}（阈值 {step.threshold:g}）→ "
                                     f"{'已命中' if hit else '未命中'}")
                self.log("ok", "自检完成。第一次用新配置，建议先勾「演练模式」按 F9 跑一遍。")
            except Exception as ex:      # 自检本身不该把界面带崩
                self.log("error", f"自检失败：{ex}")

        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ 日志页
    # ------------------------------------------------------------------ 录制
    def _build_tab_record(self, nb) -> None:
        page = nb.page("录制回放")

        b = self._section(page, "录制（把手动操作录成步骤，适合固定流程）")
        self.v_rec_merge = tk.BooleanVar(value=True)
        self.v_rec_gap = tk.StringVar(value="0.25")
        self.v_rec_move = tk.BooleanVar(value=False)

        self._grid(b, 0, [("", None), ("", None)])
        row = tk.Frame(b, bg=PANEL)
        row.grid(row=0, column=0, columnspan=6, sticky="w")
        self.btn_rec = ttk.Button(row, text="● 开始录制（F10）", command=self.toggle_record)
        self.btn_rec.pack(side="left")
        self.btn_rec_apply = ttk.Button(row, text="生成步骤", command=self.apply_recorded)
        self.btn_rec_apply.pack(side="left", padx=(6, 0))
        self.btn_rec_clear = ttk.Button(row, text="清空", command=self.clear_recorded)
        self.btn_rec_clear.pack(side="left", padx=(6, 0))
        self.lbl_rec = tk.Label(row, text="没有录制内容", bg=PANEL, fg=MUTED,
                                font=(FONT, 9))
        self.lbl_rec.pack(side="left", padx=10)

        r2 = tk.Frame(b, bg=PANEL)
        r2.grid(row=1, column=0, columnspan=6, sticky="w", pady=(8, 0))
        self._chk(r2, "把连续点击合成一步", self.v_rec_merge).pack(side="left")
        tk.Label(r2, text="合并间隔", bg=PANEL, fg=MUTED).pack(side="left", padx=(10, 2))
        ttk.Entry(r2, textvariable=self.v_rec_gap, width=6).pack(side="left")
        tk.Label(r2, text="秒", bg=PANEL, fg=MUTED).pack(side="left", padx=(2, 12))
        self._chk(r2, "也记录鼠标移动", self.v_rec_move).pack(side="left")

        tk.Label(b, text=("录制中按 F10 或点上面的按钮结束。停止后点「生成步骤」，会把这段操作"
                          "写成若干「立刻命中」步骤，动作之间的时间差自动变成每步的「动作后等待」。"
                          "抢购这类要看画面变化的流程不要用录制，用颜色判定更准。"),
                 bg=PANEL, fg=MUTED, font=(FONT, 8), anchor="w", justify="left",
                 wraplength=880).grid(row=2, column=0, columnspan=6, sticky="w",
                                      pady=(10, 0))

        b2 = self._section(page, "录制到的动作")
        self.txt_rec = tk.Text(b2, bg=PANEL2, fg="#C7D8EA", relief="flat", height=16,
                               font=(MONO, 9), wrap="none", highlightthickness=1,
                               highlightbackground=LINE, padx=10, pady=8)
        sb = ttk.Scrollbar(b2, orient="vertical", command=self.txt_rec.yview)
        self.txt_rec.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt_rec.pack(side="left", fill="both", expand=True)
        self.txt_rec.insert("end", "（还没有录制内容。点上面的「开始录制」，然后正常操作一遍，"
                                   "回来按 F10 结束。）\n")
        self.txt_rec.configure(state="disabled")

    # ------------------------------------------------------------------ 录制逻辑
    def toggle_record(self) -> None:
        if self._rec.recording:
            self.stop_record()
            return
        self.start_record()

    def start_record(self) -> None:
        if self.engine.running:
            self.log("warn", "正在运行，先按 F8 停止再录制。")
            return
        if not self._rec.start():
            msg = self._rec.error or "录制器启动失败"
            self.log("error", f"录制失败：{msg}")
            messagebox.showerror("没法录制", msg, parent=self)
            return
        self._rec_events = []
        self._rec_t0 = time.time()
        self.btn_rec.configure(text="■ 停止录制（F10）")
        self.lbl_rec.configure(text="● 正在录制 0.0 秒 / 0 个动作", fg=ERR)
        self.log("warn", "开始录制：现在去正常操作，录完按 F10 回来")
        self._rec_tick()

    def _rec_tick(self) -> None:
        if not self._rec.recording:
            self._rec_job = None
            return
        secs = time.time() - self._rec_t0
        n = len(self._rec.events)
        self.lbl_rec.configure(text=f"● 正在录制 {secs:.1f} 秒 / {n} 个动作", fg=ERR)
        self._rec_job = self.after(150, self._rec_tick)

    def stop_record(self) -> None:
        if not self._rec.recording:
            return
        events = self._rec.stop()
        if self._rec_job:
            try:
                self.after_cancel(self._rec_job)
            except Exception:
                pass
            self._rec_job = None
        self._rec_events = events
        self.btn_rec.configure(text="● 开始录制（F10）")
        if not events:
            self.lbl_rec.configure(text="这次什么都没录到", fg=MUTED)
            self.log("warn", "录制结束：没有捕捉到任何动作")
        else:
            secs = events[-1].t - events[0].t if events else 0.0
            self.lbl_rec.configure(
                text=f"已录 {len(events)} 个动作 / {secs:.1f} 秒 - 点「生成步骤」",
                fg=OK)
            self.log("ok", "录制结束：" + recorder.describe(events))
        self._show_events(events)

    def _show_events(self, events) -> None:
        self.txt_rec.configure(state="normal")
        self.txt_rec.delete("1.0", "end")
        if not events:
            self.txt_rec.insert("end", "（没有内容）\n")
        else:
            t0 = events[0].t
            for ev in events:
                rel = ev.t - t0
                if ev.kind == "click":
                    what = f"点击 {ev.button} ({ev.x}, {ev.y})"
                elif ev.kind == "wheel":
                    what = f"滚轮 ({ev.x}, {ev.y})  {ev.key}"
                elif ev.kind == "press":
                    what = "按键 " + "+".join(list(ev.mods) + [ev.text or ev.key])
                elif ev.kind == "release":
                    what = "松开 " + (ev.text or ev.key)
                else:
                    what = f"移动 ({ev.x}, {ev.y})"
                self.txt_rec.insert("end", f"{rel:7.2f}s  {what}\n")
        self.txt_rec.configure(state="disabled")

    def clear_recorded(self) -> None:
        if self._rec.recording:
            self.stop_record()
        self._rec_events = []
        self.lbl_rec.configure(text="没有录制内容", fg=MUTED)
        self._show_events([])

    def apply_recorded(self) -> None:
        if self._rec.recording:
            self.log("warn", "先按 F10 结束录制。")
            return
        if not self._rec_events:
            messagebox.showinfo("没有内容", "先录一段操作再来。", parent=self)
            return
        merge = bool(self.v_rec_merge.get())
        try:
            gap = float(self.v_rec_gap.get())
        except Exception:
            gap = 0.25
        step_region = list(self.cfg.steps[0].region) if self.cfg.steps else None
        steps = recorder.build_steps(self._rec_events, base_region=step_region,
                                     merge_clicks=merge, merge_gap=max(0.02, gap),
                                     with_move=bool(self.v_rec_move.get()))
        if not steps:
            messagebox.showinfo("没有内容", "这段操作里没有可回放的动作。", parent=self)
            return
        n = len(steps)
        if self.cfg.steps and n:
            ans = messagebox.askyesnocancel(
                "生成步骤",
                f"当前场景已有 {len(self.cfg.steps)} 步。\n\n"
                f"是：替换成这 {n} 步\n"
                f"否：追加到末尾\n"
                f"取消：什么都不做",
                parent=self)
            if ans is None:
                return
            if ans:
                self.cfg.steps = []
        self.cfg.steps.extend(steps)
        self._cur = len(self.cfg.steps) - 1
        self._refresh_tree()
        self._select_row(self._cur)
        self._show_mode_frame()
        self.log("ok", f"已生成 {n} 个步骤（录制回放）")
        self.nb.select(0)

    def _build_tab_log(self, nb) -> None:
        page = nb.page("运行日志")
        left = tk.Frame(page, bg=BG)
        left.pack(side="left", fill="y", padx=(10, 6), pady=10)
        tk.Label(left, text="实时预览（选中的步骤）", bg=BG, fg=MUTED,
                 anchor="w").pack(fill="x")
        self.prev = tk.Canvas(left, width=320, height=190, bg=PANEL2,
                              highlightthickness=1, highlightbackground=LINE)
        self.prev.pack(pady=(4, 6))
        self.prev_text = self.prev.create_text(160, 95, text="预览关闭",
                                               fill=MUTED, font=(FONT, 9))
        self._chk(left, text="开启预览（约 6 帧/秒）",
                        variable=self._preview_on, bg=BG,
                        command=self._toggle_preview).pack(anchor="w")
        self.lbl_live = tk.Label(left, text="—", bg=BG, fg=MUTED, font=(MONO, 9),
                                 anchor="w", justify="left", wraplength=320)
        self.lbl_live.pack(fill="x", pady=(8, 0))

        right = tk.Frame(page, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(0, 10), pady=10)
        head = tk.Frame(right, bg=BG)
        head.pack(fill="x", pady=(0, 6))
        tk.Label(head, text="事件日志", bg=BG, fg=FG,
                 font=(FONT, 10, "bold")).pack(side="left")
        ttk.Button(head, text="清空", command=self.clear_log).pack(side="right")
        ttk.Button(head, text="打开日志文件夹",
                   command=self.open_log_dir).pack(side="right", padx=6)
        self.txt = tk.Text(right, bg=PANEL2, fg="#C7D8EA", insertbackground=FG,
                           relief="flat", font=(MONO, 9), wrap="word",
                           highlightthickness=1, highlightbackground=LINE,
                           padx=10, pady=8)
        sb = ttk.Scrollbar(right, orient="vertical", command=self.txt.yview)
        self.txt.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.txt.pack(side="left", fill="both", expand=True)
        for tag, color in (("info", "#a9b7c6"), ("ok", OK), ("warn", WARN),
                           ("error", ERR), ("dim", MUTED)):
            self.txt.tag_configure(tag, foreground=color)
        self.txt.configure(state="disabled")

    def _build_tab_help(self, nb) -> None:
        page = nb.page("使用说明")
        txt = tk.Text(page, bg=PANEL2, fg="#C7D8EA", relief="flat",
                      font=(FONT, 9), wrap="word", highlightthickness=1,
                      highlightbackground=LINE, padx=14, pady=12)
        txt.pack(fill="both", expand=True, padx=10, pady=10)
        txt.insert("1.0", HELP_TEXT)
        txt.configure(state="disabled")

    # ================================================================== 向导视图
    # (key, 标题, 说明, 分组)。分组只影响首屏排版：同组卡片放一起。
    WIZARD_SCENES = [
        ("delta_buy", "① 抢购皮肤 / 限量商品",
         "倒计时一结束、购买按钮变绿就立刻连点抢下，弹窗里的金额按钮也自动点掉。"
         "三角洲市场就是这一套。", "抢购"),
        ("delta_multi", "② 同时抢好几件",
         "一次盯多个商品，谁先解锁就先抢谁。适合多件皮肤、多个刷新点同时挂。", "抢购"),
        ("green_click", "③ 变绿就点（通用）",
         "区域里出现绿色按钮就点一下。软件里的「可用 / 确认」按钮也适用。", "通用"),
        ("color_click", "④ 指定颜色就点",
         "按钮是蓝 / 黄 / 红等任意颜色时点它。不是绿色的高亮按钮用这个。", "通用"),
        ("office_confirm", "⑤ 弹窗出现就确认",
         "弹窗里那个高亮按钮一亮就点下去。适合批量导出、打印、升级弹窗。", "办公"),
        ("office_key", "⑥ 连按回车过关",
         "画面一变就按一次回车，连过一串对话框，比一个个点按钮快得多。", "办公"),
        ("monitor_alert", "⑦ 出现就提醒",
         "只盯不动手，出现目标就响铃。适合盯库存、排队、报表跑完。", "监控"),
        ("price_alert", "⑧ 数字到线就提醒",
         "认屏幕上的数字或文字，到线就响铃。比如「<5」库存少于 5 件时提醒。", "监控"),
        ("idle_click", "⑨ 挂机连点",
         "不判断画面，定时一直点。适合挂机收菜、重复点技能。", "游戏"),
        ("recorded_flow", "⑩ 录一遍流程",
         "手动操作一遍，自动生成可回放步骤。适合固定顺序的办公重复操作。", "通用"),
    ]

    def show_wizard(self) -> None:
        self.expert_view.pack_forget()
        self.wizard_view.pack(fill="both", expand=True)
        self._wiz_render_home()
        self._sync_mode_button()
        self.lbl_status.configure(text="向导模式：跟着步骤走，拿不准就用默认值", fg=MUTED)

    def show_expert(self) -> None:
        self.wizard_view.pack_forget()
        self.expert_view.pack(fill="both", expand=True)
        self._sync_mode_button()
        self.lbl_status.configure(text="高级模式：所有参数都能改", fg=MUTED)

    def _sync_mode_button(self) -> None:
        b = getattr(self, "btn_mode", None)
        view = getattr(self, "wizard_view", None)
        if b is None or view is None:
            return
        try:
            on = bool(view.winfo_manager())
            b.configure(text="⚙  高级模式" if on else "🧭  新手向导")
        except Exception:
            pass

    def _toggle_mode(self) -> None:
        view = getattr(self, "wizard_view", None)
        if view is not None and view.winfo_manager():
            self.show_expert()
        else:
            self.show_wizard()

    def _build_wizard(self, parent) -> None:
        self.wiz_body = tk.Frame(parent, bg=BG)
        self.wiz_body.pack(fill="both", expand=True)

    def _wiz_clear(self) -> None:
        for w in self.wiz_body.winfo_children():
            w.destroy()
        # 向导页可能带自己的滚动画布，销毁后要把它从滚轮列表里摘掉
        if getattr(self, "_canvases", None):
            alive = []
            for c in self._canvases:
                try:
                    if c.winfo_exists():
                        alive.append(c)
                except Exception:
                    pass
            self._canvases = alive

    def _wiz_render_home(self) -> None:
        self._wiz_clear()
        head = tk.Frame(self.wiz_body, bg=BG)
        head.pack(fill="x", padx=28, pady=(22, 4))
        tk.Label(head, text="想让它帮你做什么？", bg=BG, fg=FG,
                 font=(FONT, 18, "bold")).pack(anchor="w")
        tk.Label(head,
                 text="选一个最接近的场景，跟着一步步点就行；拿不准就选第一个「抢购」。",
                 bg=BG, fg=MUTED, font=(FONT, 10)).pack(anchor="w", pady=(4, 0))

        # 卡片多到一屏放不下时能滚：画布 + 内嵌 Frame
        wrap = tk.Frame(self.wiz_body, bg=BG)
        wrap.pack(fill="both", expand=True, padx=(20, 8), pady=(10, 0))
        canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        grid = tk.Frame(canvas, bg=BG)
        win = canvas.create_window((0, 0), window=grid, anchor="nw")

        def _fit(_e=None):
            canvas.configure(scrollregion=canvas.bbox("all"))
            canvas.itemconfigure(win, width=canvas.winfo_width())

        grid.bind("<Configure>", _fit)
        canvas.bind("<Configure>", _fit)
        if not hasattr(self, "_canvases"):
            self._canvases = []
        self._canvases.append(canvas)

        # 按分组排：抢购 → 通用 → 办公 → 监控 → 游戏，每组前加一条小标题
        groups: list[tuple[str, list[tuple[str, str, str, str]]]] = []
        for key, title, desc, group in self.WIZARD_SCENES:
            for g, items in groups:
                if g == group:
                    items.append((key, title, desc, group))
                    break
            else:
                groups.append((group, [(key, title, desc, group)]))
        order = {"抢购": 0, "通用": 1, "办公": 2, "监控": 3, "游戏": 4}
        groups.sort(key=lambda g: order.get(g[0], 9))

        row = 0
        for gname, items in groups:
            gbar = tk.Frame(grid, bg=BG)
            gbar.grid(row=row, column=0, columnspan=3, sticky="we",
                      padx=8, pady=(6, 2))
            tk.Frame(gbar, bg=ACCENT, width=3, height=11).pack(side="left", pady=1)
            tk.Label(gbar, text=gname, bg=BG, fg=MUTED,
                     font=(FONT, 9, "bold")).pack(side="left", padx=(7, 0))
            row += 1
            for i, (key, title, desc, group) in enumerate(items):
                c = i % 3
                if c == 0 and i:
                    row += 1
                card = tk.Frame(grid, bg=PANEL, highlightthickness=1,
                                highlightbackground=LINE, padx=14, pady=12)
                card.grid(row=row, column=c, sticky="nsew", padx=8, pady=6)
                grid.columnconfigure(c, weight=1)
                tk.Label(card, text=title, bg=PANEL, fg=FG,
                         font=(FONT, 11, "bold")).pack(anchor="w")
                tk.Label(card, text=desc, bg=PANEL, fg=MUTED, font=(FONT, 9),
                         justify="left", wraplength=352).pack(anchor="w", pady=(6, 0))
                preset = presets.get(key)
                if preset is not None:
                    tk.Label(card, text=f"预设：{preset.name}", bg=PANEL,
                             fg=ACCENT, font=(FONT, 8)).pack(anchor="w",
                                                             pady=(8, 0))
                card.bind("<Button-1>", lambda _e, k=key: self._wizard_pick_scene(k))
                for child in card.winfo_children():
                    child.bind("<Button-1>",
                               lambda _e, k=key: self._wizard_pick_scene(k))
            row += 1

        foot = tk.Frame(self.wiz_body, bg=BG)
        foot.pack(fill="x", padx=28, pady=(6, 16))
        ttk.Button(foot, text="我自己来，进入高级模式",
                   command=self.show_expert).pack(side="right")
        self._wiz_no_more = tk.BooleanVar(value=not self._show_wizard)
        tk.Checkbutton(foot, text="以后不再显示向导（顶栏「🧭 新手向导」随时能回来）",
                       variable=self._wiz_no_more,
                       bg=BG, fg=MUTED, selectcolor=PANEL2, font=(FONT, 9),
                       command=self._on_wiz_no_more).pack(side="left")

    def _on_wiz_no_more(self) -> None:
        self._save_ui_flag("show_wizard", not self._wiz_no_more.get())

    def _wizard_pick_scene(self, key: str) -> None:
        self._apply_all()
        cfg = presets.build(key)
        if cfg is None:
            return
        cfg.name = profiles.unique_name(cfg.name)
        self.path = None
        self._install_cfg(cfg)
        self._wiz_scene = key
        self._wiz_step = 0
        self._wiz_render_steps()

    def _wiz_steps(self) -> list[int]:
        """当前场景对应的向导步骤序列（0 准备 / 1 框选 / 2 落点 / 3 探测 / 4 完成 / 9 录制）。"""
        if self._wiz_scene == "recorded_flow":
            return [0, 9]
        first = self.cfg.steps[0] if self.cfg.steps else None
        if first is not None and first.action == "alert":
            return [0, 1, 3, 4]
        return [0, 1, 2, 3, 4]

    def _wiz_render_steps(self) -> None:
        self._wiz_clear()
        steps = self._wiz_steps()
        self._wiz_step = max(0, min(self._wiz_step, len(steps) - 1))
        cur = steps[self._wiz_step]

        head = tk.Frame(self.wiz_body, bg=BG)
        head.pack(fill="x", padx=28, pady=(22, 4))
        tk.Button(head, text="← 换个场景", bg=BG, fg=MUTED, relief="flat",
                  activebackground=BG, activeforeground=MUTED,
                  command=self._wiz_render_home).pack(side="left")
        tk.Label(head, text=f"第 {self._wiz_step + 1} 步 / 共 {len(steps)} 步",
                 bg=BG, fg=MUTED, font=(FONT, 9)).pack(side="right")

        body = tk.Frame(self.wiz_body, bg=BG)
        body.pack(fill="both", expand=True, padx=28, pady=8)
        self._wiz_step_body = body
        self._wiz_step_content(body, cur)

        self.lbl_wiz_tip = tk.Label(self.wiz_body, text="", bg=BG, fg=ERR,
                                    font=(FONT, 9), justify="left", wraplength=780)
        self.lbl_wiz_tip.pack(fill="x", padx=28)

        foot = tk.Frame(self.wiz_body, bg=BG)
        foot.pack(fill="x", padx=28, pady=(6, 18))
        if self._wiz_step > 0:
            ttk.Button(foot, text="← 上一步", command=self._wiz_back).pack(side="left")
        if self._wiz_step < len(steps) - 1:
            ttk.Button(foot, text="下一步 →", style="Primary.TButton",
                       command=self._wiz_next).pack(side="right")

    def _wiz_step_content(self, body: tk.Frame, step: int) -> None:
        if step == 0:
            self._wiz_step_prepare(body)
        elif step == 1:
            self._wiz_step_region(body)
        elif step == 2:
            self._wiz_point(body)
        elif step == 3:
            self._wiz_probe(body)
        elif step == 4:
            self._wiz_step_done(body)
        elif step == 9:
            self._wiz_step_record(body)

    def _wiz_title(self, body: tk.Frame, title: str, desc: str) -> None:
        tk.Label(body, text=title, bg=BG, fg=FG, font=(FONT, 15, "bold")).pack(anchor="w")
        tk.Label(body, text=desc, bg=BG, fg=MUTED, font=(FONT, 10),
                 justify="left", wraplength=780).pack(anchor="w", pady=(6, 0))

    def _wiz_tip(self, body: tk.Frame, title: str, lines) -> None:
        """每一步底部那块「为什么 / 怎么做 / 做完什么样」的说明卡。

        向导只有按钮是不够的——新手不知道自己做得对不对。这里把判断标准写出来，
        用户照着念一遍就能确认自己这步做对了没有。
        """
        box = tk.Frame(body, bg=PANEL, highlightthickness=1,
                       highlightbackground=LINE, padx=14, pady=12)
        box.pack(fill="x", pady=(20, 0))
        tk.Label(box, text=title, bg=PANEL, fg=FG,
                 font=(FONT, 10, "bold")).pack(anchor="w")
        for line in lines:
            tk.Label(box, text=line, bg=PANEL, fg=MUTED, font=(FONT, 9),
                     justify="left", wraplength=860).pack(anchor="w", pady=(4, 0))

    def _wiz_scene_info(self) -> tuple[str, str]:
        """当前场景的（标题, 说明），给第 1 步做「你在配什么」的回顾。"""
        for key, title, desc, _group in self.WIZARD_SCENES:
            if key == self._wiz_scene:
                return title, desc
        return "", ""

    def _wiz_step_prepare(self, body: tk.Frame) -> None:
        title, desc = self._wiz_scene_info()
        if title:
            box = tk.Frame(body, bg=BG)
            box.pack(fill="x", pady=(0, 4))
            tk.Label(box, text=f"你选的是：{title}", bg=BG, fg=ACCENT,
                     font=(FONT, 10, "bold")).pack(anchor="w")
            tk.Label(box, text=desc, bg=BG, fg=MUTED, font=(FONT, 9),
                     justify="left", wraplength=780).pack(anchor="w", pady=(2, 0))
            tk.Frame(body, bg=LINE, height=1).pack(fill="x", pady=(12, 0))
        self._wiz_title(body, "第 1 步：把要盯的程序切到前台",
                        "切到你要自动化的那个窗口（游戏 / 软件），让它显示在最前面，再点下面的按钮。\n"
                        "这一步可以跳过：不选就按「开始那一刻的前台窗口」来。")
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", pady=(16, 0))
        ttk.Button(row, text="选择目标窗口", command=self.choose_target_window).pack(side="left")
        tk.Label(row, textvariable=self.v_target, bg=BG, fg=ACCENT,
                 font=(FONT, 9)).pack(side="left", padx=(12, 0))
        self._wiz_tip(body, "这一步在干什么？", [
            "· 绑定窗口后，截图直接从那个窗口拿，不再等屏幕刷新 —— 抢购能快 10 倍以上。",
            "· 窗口被别的窗口挡住、被拖到别的位置，也照样能抓到、坐标也跟着走。",
            "· 右边显示「(未选择)」也没关系，直接点「下一步」。",
        ])

    def _wiz_step_region(self, body: tk.Frame) -> None:
        self._wiz_title(body, "框出要盯的那块地方",
                        "点下面的按钮，在屏幕上拖一个框，圈住按钮 / 数字 / 提示那块。\n"
                        "框越紧，判定越快越准。")
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", pady=(16, 0))
        ttk.Button(row, text="框选区域", command=self.pick_region).pack(side="left")
        self.lbl_wiz_region = tk.Label(row, text="", bg=BG, fg=ACCENT, font=(MONO, 9))
        self.lbl_wiz_region.pack(side="left", padx=(12, 0))
        self.after(100, self._wiz_refresh_region)
        self._wiz_tip(body, "框多大合适？", [
            "· 只圈「会变的那一小块」：按钮本体、倒计时数字、提示条，别把整屏圈进去。",
            "· 区域越小判定越快（1 毫秒级），也不容易被旁边的动画干扰。",
            "· 框完看右边那行数字：宽高都在 20 以上、且完全落在目标窗口里，就是对的。",
        ])

    def _wiz_point(self, body: tk.Frame) -> None:
        self._wiz_title(body, "点一下真正要按的位置",
                        "点按钮上你平时会点的那个位置；不想单独点，就用区域中心。")
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", pady=(16, 0))
        ttk.Button(row, text="屏幕取点", command=self.pick_click_point).pack(side="left")
        ttk.Button(row, text="用区域中心", command=self.use_region_center).pack(side="left", padx=8)
        self.lbl_wiz_point = tk.Label(row, text="", bg=BG, fg=ACCENT, font=(MONO, 9))
        self.lbl_wiz_point.pack(side="left", padx=(12, 0))
        self.after(100, self._wiz_refresh_point)
        self._wiz_tip(body, "点哪儿？", [
            "· 就是平时你自己用鼠标点的那个位置 —— 按钮正中间最稳。",
            "· 懒一点就点「用区域中心」，它会取刚才那个框的正中间。",
            "· 想验证点得对不对：进高级模式，在「② 动手做什么」旁边点「试做一次」。",
        ])

    def _wiz_probe(self, body: tk.Frame) -> None:
        self._wiz_title(body, "测一下画面，自动定门槛",
                        "点探测，它会读当前画面的得分区间并给一个建议阈值，一键采纳即可。")
        s = self._current_step()
        mode = s.mode if s else ""
        if mode == "template":
            r2 = tk.Frame(body, bg=BG)
            r2.pack(fill="x", pady=(10, 0))
            ttk.Button(r2, text="截取模板图", command=self.capture_template).pack(side="left")
            tk.Label(r2, text="先框一张按钮小图（6×6 以上）作为认图依据，没有模板图探测会失败。",
                     bg=BG, fg=MUTED, font=(FONT, 9)).pack(side="left", padx=8)
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", pady=(16, 0))
        ttk.Button(row, text="探测当前画面", command=self.probe_step).pack(side="left")
        ttk.Button(row, text="采纳建议阈值", command=self._wiz_apply_suggest).pack(side="left", padx=8)
        self.lbl_wiz_probe = tk.Label(row, text="", bg=BG, fg=MUTED, font=(MONO, 9))
        self.lbl_wiz_probe.pack(side="left", padx=(12, 0))
        self._wiz_tip(body, "阈值是什么？为什么不用自己算？", [
            "· 程序每帧给这块区域打一个 0~1 的分：越像「可以点了」分越高。",
            "· 超过阈值就动手。阈值太低会误点，太高会永远等不到。",
            "· 点「探测当前画面」会读现在的分数，并给一个建议值 —— 点「采纳建议阈值」就自动填好。",
            "· 想更稳：先把目标停在「还没亮」的状态探测一次，再等它亮起来探测一次，取中间值。",
        ])

    def _wiz_step_done(self, body: tk.Frame) -> None:
        self._wiz_title(body, "都准备好了，先演练一遍",
                        "第一次务必先演练：只判定、不会真的点。看日志确认没点错，再关掉演练真跑。")
        self._chk(body, "演练模式（先勾上，确认无误再关掉）", self.v_dry,
                  bg=BG).pack(anchor="w", pady=(14, 0))
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", pady=(14, 0))
        ttk.Button(row, text="▶ 开始（F9）", style="Primary.TButton",
                   command=self.start_run).pack(side="left")
        ttk.Button(row, text="保存这套配置", command=self.save_cfg).pack(side="left", padx=10)
        ttk.Button(row, text="打开高级模式（更多设置）",
                   command=self.show_expert).pack(side="left", padx=10)

        # 跑过一轮就把结果摆在这儿，不用去翻日志
        st = getattr(self.engine, "stats", None)
        if st:
            rbox = tk.Frame(body, bg=PANEL2, highlightthickness=1,
                            highlightbackground=LINE, padx=14, pady=10)
            rbox.pack(fill="x", pady=(16, 0))
            reason = st.get("reason", "—")
            color = OK if reason == "完成" else (WARN if reason == "已中止" else ERR)
            tk.Label(rbox, text=f"上一轮结果：{reason}", bg=PANEL2, fg=color,
                     font=(FONT, 10, "bold")).pack(anchor="w")
            tk.Label(
                rbox,
                text=(f"耗时 {st.get('elapsed', 0):.2f}s　抓屏 {st.get('grabs', 0)} 次"
                      f"（{st.get('fps', 0):.0f} 帧/秒）　注入 {st.get('clicks', 0)} 次"
                      + ("　（演练，没有真的点）" if st.get("dry_run") else "")),
                bg=PANEL2, fg=MUTED, font=(FONT, 9)).pack(anchor="w", pady=(4, 0))

        # 「跑起来之后」这一段是闭环的关键：告诉新手怎么停、怎么看结果
        box = tk.Frame(body, bg=PANEL, highlightthickness=1,
                       highlightbackground=LINE, padx=14, pady=12)
        box.pack(fill="x", pady=(14, 0))
        tk.Label(box, text="点「开始」之后会怎样", bg=PANEL, fg=FG,
                 font=(FONT, 10, "bold")).pack(anchor="w")
        for line in (
            "① 顶部状态变成「● 运行中」，右下角一直刷新抓屏帧率与注入次数。",
            "② 立刻把目标程序切到前台，鼠标别乱动 —— 它会自己盯画面、自己点。",
            "③ 想停下按 F8；万一鼠标失控、界面卡住，按 F12 急停（会松开所有按住的键）。",
            "④ 停下后底部会写「上一轮：完成 / 已中止 / 失败」和耗时，日志页有逐步骤明细。",
        ):
            tk.Label(box, text=line, bg=PANEL, fg=MUTED, font=(FONT, 9),
                     justify="left", wraplength=820).pack(anchor="w", pady=(4, 0))
        row2 = tk.Frame(box, bg=PANEL)
        row2.pack(fill="x", pady=(10, 0))
        ttk.Button(row2, text="看运行日志", style="Small.TButton",
                   command=self._wiz_show_log).pack(side="left")
        ttk.Button(row2, text="回到这一步再演练", style="Small.TButton",
                   command=self._wiz_restart_dry).pack(side="left", padx=8)
        tk.Label(row2, text="快捷键：F9 开始 · F8 停止 · F12 急停 · F10 录制",
                 bg=PANEL, fg=MUTED, font=(FONT, 8)).pack(side="right")

    # ---------------------------------------------------------------- 向导·运行面板
    def _wiz_render_running(self) -> None:
        """向导里点「开始」之后，别让用户对着一屏配置发呆。

        直接把向导页换成运行面板：状态、帧率、注入次数、停止/急停按钮都在这儿，
        跑完自动回到「完成」步并把结果写出来。
        """
        if not self.wizard_view.winfo_manager():
            return
        self._wiz_clear()
        self._wiz_live = None
        self._wiz_live_was_running = True
        body = tk.Frame(self.wiz_body, bg=BG)
        body.pack(fill="both", expand=True, padx=28, pady=(30, 0))

        self._wiz_state = tk.Label(body, text="● 正在运行", bg=BG, fg=OK,
                                   font=(FONT, 20, "bold"))
        self._wiz_state.pack(anchor="w")
        self._wiz_sub = tk.Label(
            body, text="现在把目标程序切到前台，鼠标别乱动 —— 它会自己盯画面、自己点。",
            bg=BG, fg=MUTED, font=(FONT, 10))
        self._wiz_sub.pack(anchor="w", pady=(8, 0))

        self._wiz_live = tk.Label(body, text="准备中…", bg=BG, fg=FG,
                                  font=(MONO, 10), justify="left")
        self._wiz_live.pack(anchor="w", pady=(22, 0))

        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", pady=(26, 0))
        ttk.Button(row, text="■ 停止（F8）", style="Stop.TButton",
                   command=self.stop_run).pack(side="left")
        ttk.Button(row, text="⚑ 急停（F12）", command=self.panic).pack(side="left", padx=10)
        ttk.Button(row, text="看运行日志", command=self._wiz_show_log).pack(side="left", padx=10)

        box = tk.Frame(body, bg=PANEL, highlightthickness=1,
                       highlightbackground=LINE, padx=14, pady=12)
        box.pack(fill="x", pady=(24, 0))
        for line in (
            "· 停止后这一页会自动回到「完成」步，并写出本轮结果。",
            "· 鼠标失控 / 界面卡住：直接按 F12，它会停下并松开所有按住的键。",
            "· 想改参数：先停止，再点顶栏「⚙ 高级模式」。",
        ):
            tk.Label(box, text=line, bg=PANEL, fg=MUTED, font=(FONT, 9),
                     justify="left", wraplength=860).pack(anchor="w", pady=(2, 0))

    def _wiz_after_stop(self) -> None:
        """停止后：如果还在向导的运行面板上，回到「完成」步。"""
        try:
            if not self.wizard_view.winfo_manager():
                return
            if getattr(self, "_wiz_live", None) is None:
                return
            self._wiz_live = None
            steps = self._wiz_steps()
            self._wiz_step = steps.index(4) if 4 in steps else len(steps) - 1
            self._wiz_render_steps()
        except Exception:
            pass

    def _wiz_refresh_live(self) -> None:
        lbl = getattr(self, "_wiz_live", None)
        if lbl is None:
            return
        try:
            if not lbl.winfo_exists():
                self._wiz_live = None
                return
        except Exception:
            self._wiz_live = None
            return
        e = self.engine
        state = getattr(self, "_wiz_state", None)
        sub = getattr(self, "_wiz_sub", None)
        if state is not None:
            try:
                if e.running:
                    state.configure(text="● 正在运行", fg=OK)
                else:
                    state.configure(text="■ 已停止", fg=MUTED)
                    if sub is not None:
                        sub.configure(text="本轮结果如下；想再跑一次就点下面「回到这一步再演练」，"
                                           "或者按 F9 重新开始。")
            except Exception:
                pass
        if not e.running and getattr(self, "_wiz_live_was_running", False):
            # 自己跑完的（不是用户按的停止）：给一秒看清结果，再回「完成」步
            self._wiz_live_was_running = False
            self.after(1200, self._wiz_after_stop)
        if e.running:
            txt = (f"步骤 {e.live_step + 1}　得分 {e.live_score:.3f}\n"
                   f"抓屏 {e.live_fps:.0f} 帧/秒　已注入 {e.ops} 次")
            hint = e.live_hint or "守候中…"
            if hint:
                txt += f"\n{hint}"
        else:
            st = e.stats or {}
            txt = (f"上一轮：{st.get('reason', '已停止')}　"
                   f"{st.get('elapsed', 0):.2f}s\n"
                   f"抓屏 {st.get('grabs', 0)} 次"
                   f"（{st.get('fps', 0):.0f} 帧/秒）　"
                   f"注入 {st.get('clicks', 0)} 次")
        try:
            lbl.configure(text=txt)
        except Exception:
            pass

    def _wiz_show_log(self) -> None:
        """向导里的「看运行日志」：切到高级模式的日志页。"""
        self.show_expert()
        self._show_log_tab()

    def _wiz_restart_dry(self) -> None:
        """一键把演练模式打开并回到「探测」步，方便再核对一遍阈值。"""
        try:
            self.v_dry.set(True)
        except Exception:
            pass
        steps = self._wiz_steps()
        for i, s in enumerate(steps):
            if s == 3:
                self._wiz_step = i
                break
        self._wiz_render_steps()
        self.log("info", "已打开演练模式，回到「探测」这一步，可以再测一次。")

    def _wiz_step_record(self, body: tk.Frame) -> None:
        self._wiz_title(body, "录一遍你的操作",
                        "下面会带你到「录制回放」页：点开始录制，正常把操作做一遍，\n"
                        "结束后点「生成步骤」，它会按同样的时间顺序回放。")
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", pady=(18, 0))
        ttk.Button(row, text="去录制回放页", style="Primary.TButton",
                   command=self._goto_record_tab).pack(side="left")
        self._wiz_tip(body, "录制怎么用？", [
            "· 点「去录制回放页」→ 点「● 开始录制（F10）」→ 照平时的顺序操作一遍 → 再按 F10 停。",
            "· 点「生成步骤」，这段操作就变成可以重复播放的步骤，按 F9 就自动重来一遍。",
            "· 录制只记「点哪儿、按什么键、隔多久」，不看画面。画面会变的地方（比如抢购）请用前面的颜色判定。",
        ])

    def _goto_record_tab(self) -> None:
        self.show_expert()
        for i in range(self.nb.index("end")):
            if "录制" in self.nb.tab(i, "text"):
                self.nb.select(i)
                return

    def _wiz_note(self, text: str) -> None:
        lbl = getattr(self, "lbl_wiz_tip", None)
        try:
            if lbl is not None and lbl.winfo_exists():
                lbl.configure(text=text)
                return
        except Exception:
            pass
        if text:
            self.log("warn", text)

    def _wiz_block_reason(self) -> str:
        """下一步之前挡一下明显没做完的步骤，免得走到底才发现是空配置。"""
        steps = self._wiz_steps()
        cur = steps[min(self._wiz_step, len(steps) - 1)]
        first = self.cfg.steps[0] if self.cfg.steps else None
        if first is None:
            return "还没有步骤：点「← 换个场景」重新选一个。"
        if cur == 1:
            x, y, w, h = first.rect()
            if w < 8 or h < 8:
                return "先用「框选区域」圈出要看的一小块，再点下一步。"
        if cur == 2 and first.action in ("click", "double", "right", "move", "drag"):
            px, py = first.point_xy()
            if not px and not py:
                return "先用「屏幕取点」点一下要点的地方，再点下一步。"
        if cur == 3 and first.mode in ("template", "diff") and not (
                first.template or first.reference):
            return "这个判定要先选图：截一张模板图 / 存一张基准画面，再点下一步。"
        return ""

    def _wiz_next(self) -> None:
        why = self._wiz_block_reason()
        if why:
            self._wiz_note(why)
            return
        self._wiz_note("")
        self._wiz_step += 1
        self._wiz_render_steps()

    def _wiz_back(self) -> None:
        self._wiz_note("")
        self._wiz_step -= 1
        self._wiz_render_steps()

    def _wiz_refresh_region(self) -> None:
        w = getattr(self, "lbl_wiz_region", None)
        if w is None:
            return
        try:
            if not w.winfo_exists():
                return
            w.configure(text=f"区域 {self.v_rx.get()},{self.v_ry.get()} "
                              f"{self.v_rw.get()}×{self.v_rh.get()}")
        except Exception:
            pass

    def _wiz_refresh_point(self) -> None:
        w = getattr(self, "lbl_wiz_point", None)
        if w is None:
            return
        try:
            if not w.winfo_exists():
                return
            w.configure(text=f"落点 {self.v_cx.get()},{self.v_cy.get()}")
        except Exception:
            pass

    def _wiz_apply_suggest(self) -> None:
        s = self._current_step()
        if s is None:
            return
        try:
            self._vars_to_step(s)
            info = self.engine.probe(s, times=10, interval=0.03)
            self.v_threshold.set(f"{info['suggest']:.3f}")
            self._dirty = True
            self.log("ok", f"已采纳建议阈值 {info['suggest']:.3f}")
        except Exception as exc:
            self.log("error", f"采纳失败：{exc}")

    def _build_status(self) -> None:
        bar = tk.Frame(self, bg=SIDEBAR)
        bar.pack(fill="x", side="bottom")
        tk.Frame(bar, bg=LINE, height=1).pack(fill="x")
        inner = tk.Frame(bar, bg=SIDEBAR)
        inner.pack(fill="x", padx=16, pady=5)
        self.lbl_status = tk.Label(inner, text="就绪", bg=SIDEBAR, fg=MUTED,
                                   font=(FONT, 8), anchor="w")
        self.lbl_status.pack(side="left")
        self.lbl_meta = tk.Label(inner, text="", bg=SIDEBAR, fg=MUTED,
                                 font=(MONO, 8), anchor="e")
        self.lbl_meta.pack(side="right", padx=(10, 0))
        self.lbl_path = tk.Label(inner, text="", bg=SIDEBAR, fg=MUTED,
                                 font=(MONO, 8), anchor="e")
        self.lbl_path.pack(side="right", padx=(10, 0))
        tk.Label(inner, text="F9 开始 · F8 停止 · F12 急停 · F10 录制 · Ctrl+S 保存",
                 bg=SIDEBAR, fg="#5D6E88", font=(FONT, 8)).pack(side="right")

    # ================================================================== 小工具
    def _section(self, parent, title: str) -> tk.Frame:
        outer = tk.Frame(parent, bg=PANEL, highlightthickness=1,
                         highlightbackground=LINE)
        outer.pack(fill="x", padx=2, pady=(4, 8))
        head = tk.Frame(outer, bg=PANEL)
        head.pack(fill="x", padx=13, pady=(10, 2))
        tk.Frame(head, bg=ACCENT, width=3, height=12).pack(side="left", pady=1)
        tk.Label(head, text=title, bg=PANEL, fg=FG, anchor="w",
                 font=(FONT, 9, "bold")).pack(side="left", padx=(7, 0))
        body = tk.Frame(outer, bg=PANEL)
        body.pack(fill="x", padx=13, pady=(4, 11))
        return body

    def _collapsible_section(self, parent, title: str,
                             collapsed: bool = True) -> tk.Frame:
        """可折叠分区：标题行点击展开/收起，高级参数默认收起，减少新手负担。"""
        outer = tk.Frame(parent, bg=PANEL, highlightthickness=1,
                         highlightbackground=LINE)
        outer.pack(fill="x", padx=2, pady=(4, 8))
        head = tk.Frame(outer, bg=PANEL)
        head.pack(fill="x", padx=13, pady=(10, 2))
        arrow = tk.Label(head, text="▸", bg=PANEL, fg=ACCENT,
                         font=(FONT, 9, "bold"))
        arrow.pack(side="left")
        tk.Label(head, text=title, bg=PANEL, fg=FG, anchor="w",
                 font=(FONT, 9, "bold")).pack(side="left", padx=(7, 0))
        body = tk.Frame(outer, bg=PANEL)
        body.pack(fill="x", padx=13, pady=(4, 11))

        def toggle(_e=None):
            if body.winfo_manager():
                body.pack_forget()
                arrow.configure(text="▸")
            else:
                body.pack(fill="x", padx=13, pady=(4, 11))
                arrow.configure(text="▾")

        head.bind("<Button-1>", toggle)
        arrow.bind("<Button-1>", toggle)
        if collapsed:
            body.pack_forget()
            arrow.configure(text="▸")
        return body

    def _chk(self, parent, text, variable=None, bg=PANEL, **kw):
        """自绘复选框：ttk / tk 的原生指示器在深色主题下都是浅色方框，很突兀。"""
        return _Check(parent, text, variable, bg=bg, **kw)

    def _entry(self, parent, var, width=20) -> ttk.Entry:
        e = ttk.Entry(parent, textvariable=var, width=width)
        return e

    def _spin(self, parent, var, lo, hi, inc, width=5) -> ttk.Spinbox:
        return ttk.Spinbox(parent, textvariable=var, from_=lo, to=hi,
                           increment=inc, width=width)

    def _combo(self, parent, var, values, on_change, width=20) -> ttk.Combobox:
        c = ttk.Combobox(parent, textvariable=var, values=values,
                         state="readonly", width=width)
        if on_change:
            c.bind("<<ComboboxSelected>>", lambda e: on_change())
        return c

    def _grid(self, parent, row: int, cells) -> None:
        """cells = [(标签, 控件), ...]，两两成列：0/1、2/3、4/5。"""
        col = 0
        for label, widget in cells:
            if widget is None:
                col += 2
                continue
            tk.Label(parent, text=label, bg=PANEL, fg=MUTED, anchor="w").grid(
                row=row, column=col, sticky="e", padx=(0, 4), pady=3)
            widget.grid(row=row, column=col + 1, sticky="w", pady=3)
            col += 2

    # ================================================================== 电梯
    def _on_wheel(self, event) -> None:
        try:
            w = self.winfo_containing(event.x_root, event.y_root)
        except Exception:
            return
        canvases = [self.canvas] + list(getattr(self, "_canvases", []))
        node = w
        while node is not None:
            if node in canvases:
                node.yview_scroll(int(-event.delta / 120) * 3, "units")
                return
            node = getattr(node, "master", None)

    def _bind_all_keys(self) -> None:
        self.bind("<Control-s>", lambda e: self.save_cfg())
        self.bind("<Control-o>", lambda e: self.profile_open_dialog())

    # ================================================================== 状态/日志
    def _engine_event(self, ev: Event) -> None:
        self._events.append(ev)

    def log(self, level: str, message: str) -> None:
        self._events.append(Event(level, message, time.time()))
        try:  # 界面日志同时落盘，出问题能事后翻
            from .logger import get_logger
            get_logger().write(level, message)
        except Exception:
            pass

    def _drain(self) -> None:
        if not self._events:
            return
        batch, self._events = self._events, []
        self.txt.configure(state="normal")
        for ev in batch:
            tag = ev.level if ev.level in ("info", "ok", "warn", "error") else "info"
            stamp = time.strftime("%H:%M:%S", time.localtime(ev.ts))
            self.txt.insert("end", f"{stamp}  {ev.message}\n", tag)
        lines = int(self.txt.index("end-1c").split(".")[0])
        if lines > 3000:
            self.txt.delete("1.0", f"{lines - 2200}.0")
        self.txt.see("end")
        self.txt.configure(state="disabled")
        if any(ev.level == "error" for ev in batch):
            self._show_log_tab()

    def clear_log(self) -> None:
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.configure(state="disabled")

    def _tick(self) -> None:
        self._drain()
        self._refresh_live()
        self._wiz_refresh_live()
        if self.engine.running:
            self.lbl_state.configure(text="● 运行中", fg=OK, bg="#10291E",
                                  highlightbackground="#1E4A35")
            self.lbl_status.configure(
                text=self.engine.live_hint or "守候中…", fg=FG)
        else:
            self.lbl_state.configure(text="● 待机", fg=MUTED, bg="#12203A",
                                      highlightbackground=LINE)
        self.after(120, self._tick)

    def _refresh_live(self) -> None:
        e = self.engine
        if e.running:
            self.lbl_live.configure(
                text=f"步骤 {e.live_step + 1}　得分 {e.live_score:.3f}\n"
                     f"抓屏 {e.live_fps:.0f} 帧/秒　注入 {e.ops} 次")
        elif e.stats:
            st = e.stats
            self.lbl_live.configure(
                text=f"上一轮：{st.get('reason')}　{st.get('elapsed', 0):.3f}s\n"
                     f"抓屏 {st.get('grabs', 0)} 次"
                     f"（{st.get('fps', 0):.0f} 帧/秒）　注入 {st.get('clicks', 0)} 次")
            self.lbl_meta.configure(
                text=f"上一轮 {st.get('elapsed', 0):.3f}s · "
                     f"{st.get('fps', 0):.0f}fps · {st.get('clicks', 0)} 次注入")

    # ================================================================== 档案
    def _load_last(self) -> None:
        rows = profiles.list_profiles()
        self._fill_profiles(rows)
        last = None
        try:
            with open(self._ui_path, "r", encoding="utf-8") as f:
                last = json.load(f).get("last")
        except Exception:
            pass
        target = None
        if last and os.path.exists(last):
            target = last
        elif rows:
            target = rows[0]["path"]
        if target:
            self.load_profile(target)
        else:
            self._install_cfg(self.cfg)
        self._refresh_screen_label()

    def _fill_profiles(self, rows) -> None:
        self.lst_profiles.delete(0, "end")
        self._profile_rows = rows
        for r in rows:
            if r.get("broken"):
                self.lst_profiles.insert("end", f"⚠ {r['name']}（载入会先备份）")
            else:
                self.lst_profiles.insert("end", f"{r['name']}　（{r['steps']}步）")

    def _refresh_screen_label(self) -> None:
        try:
            sw, sh = winapi.screen_size()
            vx, vy, vw, vh = winapi.virtual_screen()
            self.lbl_screen.configure(
                text=f"屏幕 {sw}×{sh}（虚拟桌面 {vw}×{vh} @ {vx},{vy}）")
        except Exception:
            pass

    def _on_profile_select(self, _ev=None) -> None:
        if self.engine.running:
            return
        sel = self.lst_profiles.curselection()
        if not sel:
            return
        path = self._profile_rows[sel[0]]["path"]
        if path == self.path:
            return
        self.load_profile(path)

    def load_profile(self, path: str) -> None:
        if self.engine.running:
            messagebox.showwarning("正在运行", "先停止（F8）再切换档案。", parent=self)
            return
        try:
            cfg = profiles.load(path)
        except Exception as exc:
            messagebox.showerror("载入失败", f"{exc}", parent=self)
            return
        cfgmod.ensure_dirs()
        self.path = path
        self._install_cfg(cfg)
        for i, r in enumerate(self._profile_rows):
            if r["path"] == path:
                self.lst_profiles.selection_clear(0, "end")
                self.lst_profiles.selection_set(i)
                self.lst_profiles.see(i)
                break
        self.log("info", f"已载入档案「{cfg.name}」（{len(cfg.steps)} 步）")
        self._rebind_hotkeys()
        self._remember()

    def _install_cfg(self, cfg: Config) -> None:
        self.cfg = cfg
        self._cur = -1
        self._refresh_tree()
        if cfg.steps:
            self._select_row(0)
        self._cfg_to_vars(cfg)
        self._sync_parallel_controls()
        self._update_path_label()
        self._refresh_title()

    def _cfg_to_vars(self, cfg: Config) -> None:
        self.v_cname.set(cfg.name)
        self.v_ccat.set(cfg.category)
        self.v_cdesc.set(cfg.description)
        self.v_rmode.set("并行监控（多个目标同时盯）" if cfg.run_mode == "parallel"
                         else "顺序执行（抢购：一步步来）")
        self.v_loop.set(cfg.loop)
        self.v_loopint.set(f"{cfg.loop_interval:g}")
        self.v_poll.set(f"{cfg.poll_interval:g}")
        self.v_confirm.set(str(cfg.confirm_clicks))
        self.v_startat.set(getattr(cfg, "start_at", "") or "")
        self.v_auto.set(cfg.auto_locate)
        self.v_dry.set(cfg.dry_run)
        self.v_maxclicks.set(str(cfg.max_clicks))
        self.v_maxruntime.set(f"{cfg.max_runtime:g}")
        self.v_requirefg.set(cfg.require_foreground)
        self.v_wintitle.set(cfg.window_keyword)
        self.v_prockw.set(cfg.process_keyword)
        CAP_LABELS = {"auto": "自动（推荐）", "window": "窗口直抓（最快）",
                      "screen": "屏幕抓图（兼容）"}
        self.v_capmode.set(CAP_LABELS.get(cfg.capture_mode, CAP_LABELS["auto"]))
        self.v_target.set(cfg.target_title)
        self.v_hk_start.set(cfg.hotkey_start)
        self.v_hk_stop.set(cfg.hotkey_stop)
        self.v_hk_panic.set(cfg.hotkey_panic)

    def _vars_to_cfg(self) -> None:
        cfg = self.cfg
        cfg.name = self.v_cname.get().strip() or "未命名场景"
        cfg.category = self.v_ccat.get().strip() or "通用"
        cfg.description = self.v_cdesc.get().strip()
        cfg.run_mode = "parallel" if "并行" in self.v_rmode.get() else "sequence"
        cfg.loop = bool(self.v_loop.get())
        cfg.loop_interval = self._f(self.v_loopint, 2.0, 0.1)
        cfg.poll_interval = self._f(self.v_poll, 0.0, 0.0)
        cfg.confirm_clicks = self._i(self.v_confirm, 0, 0)
        cfg.start_at = (self.v_startat.get() or "").strip()
        cfg.auto_locate = bool(self.v_auto.get())
        cfg.dry_run = bool(self.v_dry.get())
        cfg.max_clicks = self._i(self.v_maxclicks, 600, 0)
        cfg.max_runtime = self._f(self.v_maxruntime, 0.0, 0.0)
        cfg.require_foreground = bool(self.v_requirefg.get())
        cfg.window_keyword = self.v_wintitle.get().strip()
        cfg.process_keyword = self.v_prockw.get().strip()
        cap = self.v_capmode.get()
        cfg.capture_mode = ("screen" if "屏幕" in cap
                            else "window" if "窗口" in cap else "auto")
        cfg.target_title = self.v_target.get().strip()
        cfg.hotkey_start = self.v_hk_start.get().strip() or "F9"
        cfg.hotkey_stop = self.v_hk_stop.get().strip() or "F8"
        cfg.hotkey_panic = self.v_hk_panic.get().strip() or "F12"

    def _update_path_label(self) -> None:
        self.lbl_path.configure(text=os.path.basename(self.path) if self.path else "未保存")
        self._refresh_title()

    def _refresh_title(self) -> None:
        star = " *" if self._dirty else ""
        self.title(f"{APP_TITLE} — {self.cfg.name}{star}")

    def _remember(self) -> None:
        try:
            os.makedirs(os.path.dirname(self._ui_path), exist_ok=True)
            data = self._read_ui()
            data["last"] = self.path
            with open(self._ui_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception:
            pass

    def _read_ui(self) -> dict:
        try:
            with open(self._ui_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _load_ui_flag(self, key: str, default):
        return self._read_ui().get(key, default)

    def _save_ui_flag(self, key: str, value) -> None:
        try:
            data = self._read_ui()
            data[key] = value
            os.makedirs(os.path.dirname(self._ui_path), exist_ok=True)
            with open(self._ui_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
        except Exception:
            pass

    def profile_new(self) -> None:
        name = simpledialog.askstring("新建档案", "档案名：", parent=self,
                                      initialvalue="新场景")
        if not name:
            return
        cfg = Config.blank(profiles.unique_name(name.strip()))
        cfg.steps = [Step(name="① 新步骤")]
        self._install_cfg(cfg)
        self.path = None
        self._update_path_label()
        self.save_cfg()

    def profile_save_as(self) -> None:
        self._apply_all()
        name = simpledialog.askstring("另存为", "新档案名：", parent=self,
                                      initialvalue=self.cfg.name + " 副本")
        if not name:
            return
        self.cfg.name = profiles.unique_name(name.strip())
        self.path = None
        self.save_cfg()

    def profile_delete(self) -> None:
        if not self.path:
            return
        if not messagebox.askyesno("删除档案",
                                   f"确定删除「{self.cfg.name}」？文件会直接删掉。",
                                   parent=self):
            return
        profiles.delete(self.path)
        self.path = None
        rows = profiles.list_profiles()
        self._fill_profiles(rows)
        if rows:
            self.load_profile(rows[0]["path"])
        else:
            self._install_cfg(Config.default())
        self.log("warn", "档案已删除")

    def profile_import(self) -> None:
        src = filedialog.askopenfilename(parent=self, title="导入档案",
                                         filetypes=[("配置", "*.json"), ("全部", "*.*")])
        if not src:
            return
        try:
            path = profiles.import_profile(src)
        except Exception as exc:
            messagebox.showerror("导入失败", str(exc), parent=self)
            return
        self._fill_profiles(profiles.list_profiles())
        self.load_profile(path)
        self.log("ok", f"已导入：{os.path.basename(path)}")

    def profile_export(self) -> None:
        self._apply_all()
        dest = filedialog.asksaveasfilename(
            parent=self, title="导出档案",
            initialfile=cfgmod.safe_filename(self.cfg.name) + ".json",
            defaultextension=".json", filetypes=[("配置", "*.json")])
        if not dest:
            return
        try:
            profiles.export_profile(self.path or profiles.save(self.cfg), dest)
            self.log("ok", f"已导出到 {dest}")
        except Exception as exc:
            messagebox.showerror("导出失败", str(exc), parent=self)

    def profile_open_dialog(self) -> None:
        path = filedialog.askopenfilename(parent=self, title="打开档案",
                                          initialdir=cfgmod.PROFILE_DIR,
                                          filetypes=[("配置", "*.json")])
        if path:
            self.load_profile(path)

    def save_cfg(self) -> None:
        self._apply_all()
        try:
            self.path = profiles.save(self.cfg, self.path)
        except Exception as exc:
            messagebox.showerror("保存失败", str(exc), parent=self)
            return
        self._fill_profiles(profiles.list_profiles())
        for i, r in enumerate(self._profile_rows):
            if r["path"] == self.path:
                self.lst_profiles.selection_clear(0, "end")
                self.lst_profiles.selection_set(i)
                break
        self._dirty = False
        self._update_path_label()
        self._remember()
        self._rebind_hotkeys()
        self.lbl_status.configure(text=f"已保存 {os.path.basename(self.path)}", fg=OK)
        self.log("ok", f"已保存：{self.path}")

    def _rebind_hotkeys(self) -> None:
        """保存后按新按键值重建热键绑定，不用重开软件。"""
        try:
            self._hk.set_bindings([
                (self.cfg.hotkey_start, lambda: self.after(0, self.start_run)),
                (self.cfg.hotkey_stop, lambda: self.after(0, self.stop_run)),
                (self.cfg.hotkey_panic, lambda: self.after(0, self.panic)),
                (getattr(self.cfg, "hotkey_record", "F10") or "F10",
                 lambda: self.after(0, self.toggle_record)),
            ])
        except Exception:
            pass

    # ================================================================== 预设
    def _preset_label(self, i: int) -> str:
        """列表里显示的名字：用户预设带 ★，内置预设不带分类后缀（名字里已有）。"""
        row = self._preset_rows[i]
        return ("★ " if row.user else "") + row.name

    def _current_preset(self):
        rows = self._preset_rows
        if not rows:
            return None
        self._preset_index = max(0, min(self._preset_index, len(rows) - 1))
        return rows[self._preset_index]

    def _refresh_presets(self, select_key: str = "", index=None) -> None:
        """重新读一遍预设（用户新增/删除后要刷）。"""
        self._preset_rows = presets.all_presets()
        rows = self._preset_rows
        if select_key:
            for i, r in enumerate(rows):
                if r.key == select_key:
                    self._preset_index = i
                    break
            else:
                self._preset_index = 0
        elif index is not None:
            self._preset_index = index
        self._preset_index = max(0, min(self._preset_index, len(rows) - 1)) if rows else 0
        self._show_preset_hint()

    def _show_preset_hint(self) -> None:
        if not hasattr(self, "lbl_preset_name"):
            return
        rows = self._preset_rows
        if not rows:
            self.lbl_preset_name.configure(text="没有可用预设")
            self.lbl_preset.configure(text="")
            self._update_preset_buttons()
            return
        row = self._current_preset()
        self.lbl_preset_name.configure(text=self._preset_label(self._preset_index))
        self.lbl_preset.configure(text=(row.summary or "") if row else "")
        self._update_preset_buttons()

    def _update_preset_buttons(self) -> None:
        if not hasattr(self, "btn_preset"):
            return
        row = self._current_preset()
        self.btn_preset.configure(text=f"浏览预设（{len(self._preset_rows)}）▾")
        self.btn_preset_del.configure(state="normal" if (row and row.user) else "disabled")

    @staticmethod
    def _fit_text(font, text: str, max_w: int) -> str:
        if font.measure(text) <= max_w:
            return text
        cut = text
        while cut and font.measure(cut + "…") > max_w:
            cut = cut[:-1]
        return (cut + "…") if cut else "…"

    # ---------------------------------------------------------------- 预设下拉
    def toggle_preset_popup(self) -> None:
        if self._preset_pop is not None:
            self._close_preset_popup()
        else:
            self._open_preset_popup()

    def _open_preset_popup(self) -> None:
        self._close_preset_popup()
        rows = self._preset_rows
        if not rows:
            return
        win = tk.Toplevel(self)
        win.withdraw()
        win.overrideredirect(True)
        win.configure(bg=LINE)
        try:
            win.attributes("-topmost", True)
        except tk.TclError:
            pass
        font = tkfont.Font(font=(FONT, 9))
        labels = [self._preset_label(i) for i in range(len(rows))]
        want = max(font.measure(t) for t in labels) + 48
        x = self.btn_preset.winfo_rootx()
        width = max(270, min(want, 470, self.winfo_screenwidth() - x - 24))

        inner = tk.Frame(win, bg=PANEL2)
        inner.pack(fill="both", expand=True, padx=1, pady=1)
        lb = tk.Listbox(inner, bg=PANEL2, fg=FG, selectbackground="#1B3A55",
                        selectforeground="#FFFFFF", activestyle="none",
                        highlightthickness=0, relief="flat", bd=0,
                        font=(FONT, 9), exportselection=False)
        if len(rows) > 11:
            sb = ttk.Scrollbar(inner, orient="vertical", command=lb.yview)
            sb.pack(side="right", fill="y")
            lb.configure(yscrollcommand=sb.set)
        lb.pack(side="left", fill="both", expand=True)
        for t in labels:
            lb.insert("end", self._fit_text(font, t, width - 36))
        lb.selection_set(self._preset_index)
        lb.activate(self._preset_index)
        lb.see(self._preset_index)

        # 先量出一行的真实像素高度，再定窗口高度，避免底下留一大片空白。
        # 窗口还没映射时 bbox() 返回 None，退回用 reqheight 差分量行高。
        lb.update_idletasks()
        row_h = 0
        try:
            box = lb.bbox(0)
            if box:
                row_h = box[3]
        except tk.TclError:
            row_h = 0
        if not row_h:
            lb.configure(height=1)
            lb.update_idletasks()
            h1 = lb.winfo_reqheight()
            lb.configure(height=2)
            lb.update_idletasks()
            row_h = max(8, lb.winfo_reqheight() - h1)
            lb.configure(height=len(rows))
        height = min(len(rows), 11) * row_h + 8
        y = self.btn_preset.winfo_rooty() + self.btn_preset.winfo_height() + 3
        if y + height > self.winfo_screenheight() - 60:
            y = max(24, self.btn_preset.winfo_rooty() - height - 3)
        win.geometry(f"{width}x{height}+{x}+{y}")

        def hover(_e):
            i = lb.nearest(_e.y)
            if 0 <= i < len(rows):
                self._preview_preset(i)

        def click(_e):
            i = lb.nearest(_e.y)
            if 0 <= i < len(rows):
                self._preset_pick(i)
            self._close_preset_popup()

        def dbl(_e):
            i = lb.nearest(_e.y)
            if 0 <= i < len(rows):
                self._preset_pick(i, load=True)
            self._close_preset_popup()

        lb.bind("<MouseWheel>", lambda e: (lb.yview_scroll(-1 if e.delta > 0 else 1, "units"),
                                           "break")[1])
        lb.bind("<Motion>", hover)
        lb.bind("<ButtonRelease-1>", click)
        lb.bind("<Double-Button-1>", dbl)
        lb.bind("<Escape>", lambda _e: self._close_preset_popup())
        lb.bind("<Return>", lambda _e: (self._preset_pick(lb.curselection()[0]
                                                        if lb.curselection() else -1,
                                                        load=True),
                                        self._close_preset_popup()))
        win.bind("<Escape>", lambda _e: self._close_preset_popup())
        self._preset_pop = win
        if not self._preset_bound:      # 只绑一次，否则每次开弹层都会叠一个回调
            self.bind("<Button-1>", self._preset_outside, add="+")
            self.bind("<Configure>", self._preset_window_moved, add="+")
            self._preset_bound = True
        win.deiconify()
        try:
            win.focus_force()
            lb.focus_set()
        except tk.TclError:
            pass

    def _preset_window_moved(self, event) -> None:
        """主窗口被拖动/缩放时，弹层还钉在旧位置，直接收起来。"""
        if event.widget is self and self._preset_pop is not None:
            self._close_preset_popup()

    def _preset_outside(self, event) -> None:
        if self._preset_pop is None:
            return
        try:
            w = self.winfo_containing(event.x_root, event.y_root)
        except Exception:
            w = None
        node = w
        while node is not None:
            if node is self._preset_pop:
                return
            if node is self.btn_preset:
                return          # 交给按钮自己的 toggle 关，避免开了又关
            node = getattr(node, "master", None)
        self._close_preset_popup()

    def _close_preset_popup(self) -> None:
        win = self._preset_pop
        self._preset_pop = None
        if win is not None:
            try:
                win.destroy()
            except tk.TclError:
                pass
        if hasattr(self, "lbl_preset_name"):
            self._show_preset_hint()

    def _preview_preset(self, i: int) -> None:
        if not (0 <= i < len(self._preset_rows)):
            return
        row = self._preset_rows[i]
        self.lbl_preset_name.configure(text=self._preset_label(i))
        self.lbl_preset.configure(text=(row.summary or ""))

    def _preset_pick(self, i: int, load: bool = False) -> None:
        if not (0 <= i < len(self._preset_rows)):
            return
        self._preset_index = i
        self._show_preset_hint()
        if load:
            self.load_preset()

    def _on_tab_change(self, _idx: int) -> None:
        self._close_preset_popup()

    # ---------------------------------------------------------------- 预设动作
    def load_preset(self) -> None:
        row = self._current_preset()
        if row is None:
            return
        if not messagebox.askyesno(
                "载入预设",
                "会用这个预设替换当前编辑的内容（未保存的改动会丢）。继续？",
                parent=self):
            return
        cfg = presets.build(row.key)
        if cfg is None:
            messagebox.showerror("载入失败", "这个预设读不出来，文件可能已损坏。", parent=self)
            return
        cfg.name = profiles.unique_name(cfg.name)
        self.path = None
        self._install_cfg(cfg)
        self._update_path_label()
        self.log("ok", f"已载入预设：{row.name}（记得点「保存」另存为档案）")

    def preset_save_as(self) -> None:
        """把当前这套配置存成「我的预设」，下次开机还在。"""
        name = simpledialog.askstring(
            "存为我的预设", "给这个预设起个名字（会出现在「预设模板」列表里）：",
            initialvalue=(self.cfg.name or "我的预设").strip(), parent=self)
        if not name:
            return
        try:
            key = presets.save_user(self.cfg, name)
        except ValueError as ex:
            messagebox.showwarning("换个名字", str(ex), parent=self)
            return
        except Exception as ex:  # noqa: BLE001 - 存盘失败要给用户看原因
            messagebox.showerror("存不了", f"写预设文件失败：{ex}", parent=self)
            return
        self._refresh_presets(select_key=key)
        self.log("ok", f"已存为我的预设「{name.strip()}」，可在预设列表里随时载入")

    def preset_delete(self) -> None:
        row = self._current_preset()
        if row is None or not row.user:
            messagebox.showinfo("不能删", "内置预设删不掉——它写在程序里，下次升级还会回来。\n"
                                    "只有「★ 我的预设」可以删除。", parent=self)
            return
        if not messagebox.askyesno("删除预设", f"删除「{row.name}」？删了就找不回来了。",
                                   parent=self):
            return
        if not presets.delete_user(row.key):
            messagebox.showerror("删不掉", "这个预设文件删不掉，可能正被别的程序占用。", parent=self)
            return
        keep = max(0, self._preset_index - 1)
        self._refresh_presets(index=keep)
        self.log("warn", f"已删除预设「{row.name}」")

    # ================================================================== 步骤
    def _refresh_tree(self) -> None:
        self.tree.delete(*self.tree.get_children())
        for i, s in enumerate(self.cfg.steps):
            self.tree.insert(
                "", "end", iid=str(i),
                values=(i + 1, _short(s.name, 18),
                        MODE_SHORT.get(s.mode, s.mode),
                        ACTION_SHORT.get(s.action, s.action)),
                tags=() if s.enabled else ("off",))
        if self.cfg.steps:
            self.lbl_empty.place_forget()
        else:
            self.lbl_empty.place(relx=0.5, rely=0.5, anchor="center", width=250)
        self._update_step_head()

    def _select_row(self, i: int) -> None:
        iid = str(i)
        if iid in self.tree.get_children():
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)
            self._cur = i
            self._step_to_vars(self.cfg.steps[i])

    def _on_step_select(self, _ev=None) -> None:
        sel = self.tree.selection()
        if not sel:
            return
        i = int(sel[0])
        if i == self._cur:
            return
        self._stash_editor()
        self._cur = i
        self._step_to_vars(self.cfg.steps[i])

    def _stash_editor(self) -> None:
        """切走前把编辑器内容写回当前步骤（不弹错）。"""
        if 0 <= self._cur < len(self.cfg.steps):
            try:
                self._vars_to_step(self.cfg.steps[self._cur])
                self._refresh_tree_silent()
                self._dirty = True
            except Exception:
                pass

    def _refresh_tree_silent(self) -> None:
        for i, s in enumerate(self.cfg.steps):
            iid = str(i)
            if iid in self.tree.get_children():
                self.tree.item(iid, values=(
                    i + 1, _short(s.name, 18), MODE_SHORT.get(s.mode, s.mode),
                    ACTION_SHORT.get(s.action, s.action)),
                    tags=() if s.enabled else ("off",))
        self._update_step_head()

    def _update_step_head(self) -> None:
        if 0 <= self._cur < len(self.cfg.steps):
            s = self.cfg.steps[self._cur]
            self.lbl_step_head.configure(text=f"步骤 {self._cur + 1} · {s.name}")
            extra = "" if s.action in ("alert", "none") else " · " + s.summary()
            self.lbl_step_sub.configure(
                text=f"{s.mode_label()} → {s.action_label()}{extra}")
        else:
            self.lbl_step_head.configure(text="未选择步骤")
            self.lbl_step_sub.configure(text="用左边「＋」新建一步")
        self._refresh_step_issue()

    def _refresh_step_issue(self) -> None:
        if not hasattr(self, "lbl_step_issue"):
            return
        if not (0 <= self._cur < len(self.cfg.steps)):
            self.lbl_step_issue.configure(text="")
            return
        issues = cfgmod.validate(self.cfg)
        mine = [i for i in issues if i.step == self._cur]
        if not mine:
            self.lbl_step_issue.configure(text="✓ 这一步配置完整", fg=OK)
            return
        i = mine[0]
        self.lbl_step_issue.configure(
            text=f"⚠ {i.message}（{i.hint}）", fg=ERR if i.level == "error" else WARN)

    def step_add(self) -> None:
        self._stash_editor()
        n = len(self.cfg.steps) + 1
        step = Step(name=f"步骤 {n}")
        fg_ok, title, _ = SniperEngine.foreground_state(self.cfg)
        try:
            if fg_ok and title:
                r = winapi.window_rect(winapi.foreground_hwnd())
                if r and r[2] > 200 and r[3] > 200:
                    step.region = [r[0], r[1], r[2], r[3]]
                    step.click_point = [r[0] + r[2] // 2, r[1] + r[3] // 2]
                    self.log("info", f"新步骤默认盯当前前台窗口：{title[:30]}")
        except Exception:
            pass
        self.cfg.steps.append(step)
        self._dirty = True
        self._refresh_tree()
        self._select_row(len(self.cfg.steps) - 1)

    def step_dup(self) -> None:
        if not (0 <= self._cur < len(self.cfg.steps)):
            return
        self._stash_editor()
        src = self.cfg.steps[self._cur]
        cp = copy.deepcopy(src)
        cp.name = src.name + " 副本"
        self.cfg.steps.insert(self._cur + 1, cp)
        self._dirty = True
        self._refresh_tree()
        self._select_row(self._cur + 1)

    def step_del(self) -> None:
        if not (0 <= self._cur < len(self.cfg.steps)):
            return
        s = self.cfg.steps[self._cur]
        if not messagebox.askyesno("删除步骤", f"删除「{s.name}」？", parent=self):
            return
        del self.cfg.steps[self._cur]
        self._cur = -1
        self._dirty = True
        self._refresh_tree()
        if self.cfg.steps:
            self._select_row(min(len(self.cfg.steps) - 1, max(0, self._cur)))
        else:
            self._update_step_head()

    def step_move(self, delta: int) -> None:
        if not (0 <= self._cur < len(self.cfg.steps)):
            return
        self._stash_editor()
        j = self._cur + delta
        if not (0 <= j < len(self.cfg.steps)):
            return
        st = self.cfg.steps
        st[self._cur], st[j] = st[j], st[self._cur]
        self._dirty = True
        self._refresh_tree()
        self._select_row(j)

    # ================================================================== 编辑器<->数据
    def _step_to_vars(self, s: Step) -> None:
        self.v_name.set(s.name)
        self.v_enabled.set(s.enabled)
        self.v_required.set(s.required)
        self.v_note.set(s.note)
        self.v_mode.set(cfgmod.MODE_LABELS.get(s.mode, s.mode))
        self.v_threshold.set(f"{s.threshold:g}")
        self.v_invert.set(s.invert)
        self.v_stride.set(str(s.stride))
        r = s.region
        self.v_rx.set(str(r[0])); self.v_ry.set(str(r[1]))
        self.v_rw.set(str(r[2])); self.v_rh.set(str(r[3]))
        self.v_min_g.set(str(s.min_g))
        self.v_diff_r.set(str(s.diff_r))
        self.v_diff_b.set(str(s.diff_b))
        c = s.color_rgb()
        self.v_cr.set(str(c[0])); self.v_cg.set(str(c[1])); self.v_cb.set(str(c[2]))
        self.v_tol.set(str(s.tol))
        p = list(s.point) + [0, 0]
        self.v_px.set(str(p[0])); self.v_py.set(str(p[1]))
        self.v_tpl.set(s.template)
        self.v_ref.set(s.reference)
        self.v_tpat.set(s.text_pattern)
        self.v_olang.set({"": "自动（优先中文）", "zh": "中文", "en": "英文"}.get(
            getattr(s, "ocr_lang", ""), "自动（优先中文）"))
        self.v_action.set(cfgmod.ACTION_LABELS.get(s.action, s.action))
        cx, cy = s.point_xy()
        self.v_cx.set(str(cx)); self.v_cy.set(str(cy))
        d = list(s.drag_to) + [0, 0]
        self.v_dx.set(str(d[0])); self.v_dy.set(str(d[1]))
        self.v_button.set(s.button or "left")
        self.v_clicks.set(str(s.clicks))
        self.v_interval.set(f"{s.click_interval:g}")
        self.v_keys.set(s.keys)
        self.v_text.set(s.text)
        self.v_scroll.set(str(s.scroll))
        self.v_settle.set(f"{s.settle:g}")
        self.v_timeout.set(f"{s.timeout:g}")
        self.v_verify.set(s.verify)
        self.v_retries.set(str(s.max_retries))
        self.v_spam.set(s.spam)
        self.v_pre.set(s.pre_click)
        self.v_preint.set(f"{s.pre_click_interval:g}")
        self.v_cool.set(f"{s.cooldown:g}")
        self.v_repeat.set(str(s.repeat))
        self._show_mode_frame()
        self._show_action_frame()
        self._update_swatch()
        self._update_step_head()
        self.lbl_probe.configure(text="")

    def _vars_to_step(self, s: Step) -> None:
        s.name = self.v_name.get().strip() or "未命名步骤"
        s.enabled = bool(self.v_enabled.get())
        s.required = bool(self.v_required.get())
        s.note = self.v_note.get().strip()
        s.mode = self._mode_key(self.v_mode.get())
        s.threshold = self._f(self.v_threshold, 0.05, 0.0)
        s.invert = bool(self.v_invert.get())
        s.stride = self._i(self.v_stride, 2, 1)
        s.region = [self._i(self.v_rx, 0, 0), self._i(self.v_ry, 0, 0),
                    max(1, self._i(self.v_rw, 100, 1)),
                    max(1, self._i(self.v_rh, 100, 1))]
        s.min_g = self._i(self.v_min_g, 90, 0)
        s.diff_r = self._i(self.v_diff_r, 25, 0)
        s.diff_b = self._i(self.v_diff_b, 12, 0)
        s.color = [self._i(self.v_cr, 60, 0), self._i(self.v_cg, 220, 0),
                   self._i(self.v_cb, 120, 0)]
        s.tol = self._i(self.v_tol, 32, 0)
        s.point = [self._i(self.v_px, 0, 0), self._i(self.v_py, 0, 0)]
        s.template = self.v_tpl.get().strip()
        s.reference = self.v_ref.get().strip()
        s.text_pattern = self.v_tpat.get().strip()
        s.ocr_lang = {"中文": "zh", "英文": "en"}.get(self.v_olang.get(), "")
        s.action = self._action_key(self.v_action.get())
        s.click_point = [self._i(self.v_cx, 0, 0), self._i(self.v_cy, 0, 0)]
        s.drag_to = [self._i(self.v_dx, 0, 0), self._i(self.v_dy, 0, 0)]
        s.button = self.v_button.get() or "left"
        s.clicks = max(1, self._i(self.v_clicks, 3, 1))
        s.click_interval = self._f(self.v_interval, 0.005, 0.0)
        s.keys = self.v_keys.get().strip() or "enter"
        s.text = self.v_text.get()
        s.scroll = self._i(self.v_scroll, -3, -30)
        s.settle = self._f(self.v_settle, 0.05, 0.0)
        s.timeout = self._f(self.v_timeout, 300.0, 0.0)
        s.verify = bool(self.v_verify.get())
        s.max_retries = self._i(self.v_retries, 6, 0)
        s.spam = bool(self.v_spam.get())
        s.pre_click = bool(self.v_pre.get())
        s.pre_click_interval = self._f(self.v_preint, 0.05, 0.01)
        s.cooldown = self._f(self.v_cool, 0.0, 0.0)
        s.repeat = self._i(self.v_repeat, 1, 0)
        self._update_step_head()

    def _apply_all(self) -> None:
        self._stash_editor()
        self._vars_to_cfg()
        if 0 <= self._cur < len(self.cfg.steps):
            self._vars_to_step(self.cfg.steps[self._cur])
        self._refresh_tree()
        self._dirty = False

    def _f(self, var, default: float, lo: float = -1e9) -> float:
        try:
            v = float(str(var.get()).strip().replace(",", "."))
        except Exception:
            return default
        return max(lo, v)

    def _i(self, var, default: int, lo: int = -10 ** 9) -> int:
        try:
            v = int(float(str(var.get()).strip()))
        except Exception:
            return default
        return max(lo, v)

    @staticmethod
    def _mode_key(label: str) -> str:
        for k, v in cfgmod.MODE_LABELS.items():
            if v == label:
                return k
        return "green"

    @staticmethod
    def _action_key(label: str) -> str:
        for k, v in cfgmod.ACTION_LABELS.items():
            if v == label:
                return k
        return "click"

    def _show_mode_frame(self) -> None:
        for f in (self.f_green, self.f_color, self.f_point, self.f_template,
                  self.f_diff, self.f_bright, self.f_ocr, self.f_always):
            f.pack_forget()
        key = self._mode_key(self.v_mode.get())
        target = {"green": self.f_green, "color": self.f_color,
                  "point": self.f_point, "template": self.f_template,
                  "diff": self.f_diff, "bright": self.f_bright,
                  "text": self.f_ocr, "always": self.f_always}.get(key, self.f_green)
        target.pack(fill="x", anchor="w")
        if key in ("color", "point"):
            self._update_swatch()
        if key == "point" and self._cur >= 0:
            self.lbl_probe.configure(text="")

    def _on_mode_change(self) -> None:
        self._show_mode_frame()
        self._dirty = True

    def _show_action_frame(self) -> None:
        for f in (self.f_click, self.f_drag, self.f_key, self.f_text, self.f_scroll):
            f.pack_forget()
        key = self._action_key(self.v_action.get())
        target = {"click": self.f_click, "double": self.f_click,
                  "right": self.f_click, "move": self.f_click,
                  "drag": self.f_drag, "key": self.f_key,
                  "text": self.f_text, "scroll": self.f_scroll}.get(key)
        if target is not None:
            target.pack(fill="x", anchor="w")
        self.lbl_action_note.configure(text=actions_note(key))

    def _on_action_change(self) -> None:
        self._show_action_frame()
        self._dirty = True

    def _update_swatch(self) -> None:
        try:
            r = self._i(self.v_cr, 60, 0)
            g = self._i(self.v_cg, 220, 0)
            b = self._i(self.v_cb, 120, 0)
            self.swatch.configure(bg=f"#{r:02x}{g:02x}{b:02x}")
        except Exception:
            pass

    # ================================================================== 取点/取色/区域
    def pick_region(self) -> None:
        self.withdraw_if_running()
        res = picker.pick_once("rect")
        self.deiconify()
        if not res:
            return
        self.v_rx.set(str(res[0])); self.v_ry.set(str(res[1]))
        self.v_rw.set(str(res[2])); self.v_rh.set(str(res[3]))
        self._dirty = True
        self.log("info", f"监视区域 = {res}")

    def pick_target_window(self) -> None:
        """把当前前台窗口的标题填进「目标窗口标题」。"""
        try:
            hwnd = winapi.foreground_hwnd()
            title = winapi.window_title(hwnd)
        except Exception as exc:
            self.log("error", f"取窗口失败：{exc}")
            return
        if not title:
            self.log("warn", "前台窗口没有标题，先切到目标窗口再点。")
            return
        if APP_TITLE.lower() in title.lower():
            self.log("warn", "这是本软件自己的窗口，先切到目标程序再点。")
            return
        self.v_target.set(title)
        self._dirty = True
        self.log("info", f"目标窗口 = 「{title}」")

    def choose_target_window(self) -> None:
        """列出现有窗口，选一个填进「目标窗口标题」。"""
        try:
            rows = [w for w in winapi.list_windows(min_size=200)
                    if APP_TITLE.lower() not in (w.get("title") or "").lower()]
        except Exception as exc:
            self.log("error", f"枚举窗口失败：{exc}")
            return
        if not rows:
            self.log("warn", "没有找到可绑定的窗口（是不是都最小化了？）")
            return
        rows.sort(key=lambda w: -(w["rect"][2] * w["rect"][3]))
        dlg = tk.Toplevel(self)
        dlg.title("选择目标窗口")
        dlg.configure(bg=BG)
        dlg.geometry("620x420")
        dlg.transient(self)
        dlg.grab_set()
        tk.Label(dlg, text="双击一行选中（面积大的排在前面）", bg=BG, fg=MUTED,
                 font=(FONT, 9)).pack(anchor="w", padx=12, pady=(10, 4))
        lst = tk.Listbox(dlg, bg=PANEL2, fg=FG, selectbackground="#1d3d5c",
                         selectforeground="#ffffff", highlightthickness=1,
                         highlightbackground=LINE, activestyle="none", font=(FONT, 9))
        lst.pack(fill="both", expand=True, padx=12)
        for w in rows:
            r = w["rect"]
            lst.insert("end", f"{w['title'][:52]:<54} {r[2]}×{r[3]}  {w.get('process', '')}")

        def take(_evt=None):
            sel = lst.curselection()
            if not sel:
                return
            w = rows[sel[0]]
            self.v_target.set(w["title"])
            self._dirty = True
            self.log("info", f"目标窗口 = 「{w['title']}」（{w['rect'][2]}×{w['rect'][3]}）")
            dlg.destroy()

        lst.bind("<Double-Button-1>", take)
        lst.bind("<Return>", take)
        row = tk.Frame(dlg, bg=BG)
        row.pack(fill="x", padx=12, pady=8)
        ttk.Button(row, text="选中", command=take).pack(side="left")
        ttk.Button(row, text="取消", command=dlg.destroy).pack(side="left", padx=6)
        ttk.Button(row, text="清空（用前台窗口）",
                   command=lambda: (self.v_target.set(""), dlg.destroy())).pack(side="left")

    def region_from_window(self) -> None:
        try:
            hwnd = winapi.foreground_hwnd()
            title = winapi.window_title(hwnd)
            r = winapi.window_rect(hwnd)
        except Exception as exc:
            self.log("error", f"取窗口失败：{exc}")
            return
        if not r or r[2] < 10 or r[3] < 10:
            self.log("warn", "当前前台窗口没有可用尺寸（最小化了？）")
            return
        # 用客户区（去掉标题栏/边框）填区域：窗口直抓按客户区相对坐标算，
        # 这样框出来的区域和抓图区域天然对齐。
        try:
            ox, oy = capture.client_origin(hwnd)
            cw, ch = capture.client_size(hwnd)
        except Exception:
            ox, oy, cw, ch = r[0], r[1], r[2], r[3]
        if cw < 10 or ch < 10:
            ox, oy, cw, ch = r[0], r[1], r[2], r[3]
        self.v_rx.set(str(ox)); self.v_ry.set(str(oy))
        self.v_rw.set(str(cw)); self.v_rh.set(str(ch))
        self._dirty = True
        self.log("info", f"监视区域 = 前台窗口「{title[:26]}」客户区 {cw}×{ch}")

    def region_full(self) -> None:
        vx, vy, vw, vh = winapi.virtual_screen()
        self.v_rx.set(str(vx)); self.v_ry.set(str(vy))
        self.v_rw.set(str(vw)); self.v_rh.set(str(vh))
        self._dirty = True
        self.log("info", f"监视区域 = 整个屏幕 {vw}×{vh}（找图/找色会自动搜全屏）")

    def pick_click_point(self) -> None:
        self.withdraw_if_running()
        p = picker.pick_once("point")
        self.deiconify()
        if not p:
            return
        self.v_cx.set(str(p[0])); self.v_cy.set(str(p[1]))
        self._dirty = True
        self.log("info", f"点击坐标 = ({p[0]},{p[1]})")

    def pick_drag_target(self) -> None:
        self.withdraw_if_running()
        p = picker.pick_once("point")
        self.deiconify()
        if not p:
            return
        self.v_dx.set(str(p[0])); self.v_dy.set(str(p[1]))
        self._dirty = True

    def use_region_center(self) -> None:
        x = self._i(self.v_rx, 0, 0); y = self._i(self.v_ry, 0, 0)
        w = self._i(self.v_rw, 100, 1); h = self._i(self.v_rh, 100, 1)
        self.v_cx.set(str(x + w // 2)); self.v_cy.set(str(y + h // 2))
        self._dirty = True

    def pick_point_offset(self) -> None:
        self.withdraw_if_running()
        p = picker.pick_once("point")
        self.deiconify()
        if not p:
            return
        x = self._i(self.v_rx, 0, 0); y = self._i(self.v_ry, 0, 0)
        self.v_px.set(str(max(0, p[0] - x)))
        self.v_py.set(str(max(0, p[1] - y)))
        self._dirty = True
        self._sample_rgb_at(p[0], p[1])

    def pick_color(self) -> None:
        self.withdraw_if_running()
        p = picker.pick_once("point")
        self.deiconify()
        if not p:
            return
        self._sample_rgb_at(p[0], p[1])
        self._update_swatch()

    def _sample_rgb_at(self, x: int, y: int) -> None:
        try:
            img = capture.grab_region((x - 2, y - 2, 5, 5))
            r, g, b = vision.patch_rgb(img, 2, 2, 2)
            self.v_cr.set(str(r)); self.v_cg.set(str(g)); self.v_cb.set(str(b))
            self.log("ok", f"取色 ({x},{y}) = RGB({r},{g},{b})")
        except Exception as exc:
            self.log("error", f"取色失败：{exc}")

    def withdraw_if_running(self) -> None:
        try:
            self.attributes("-topmost", False)
        except Exception:
            pass

    def choose_template(self) -> None:
        path = filedialog.askopenfilename(
            parent=self, title="选择模板图", initialdir=cfgmod.TEMPLATE_DIR,
            filetypes=[("图片", "*.png *.jpg *.jpeg *.bmp"), ("全部", "*.*")])
        if path:
            self.v_tpl.set(path)
            self._dirty = True

    def capture_template(self) -> None:
        res = picker.pick_once("rect")
        if not res:
            return
        x, y, w, h = res
        if w < 6 or h < 6:
            self.log("warn", "截取太小了，至少 6×6 像素")
            return
        try:
            img = capture.grab_region((x, y, w, h))
            name = f"tpl_{time.strftime('%H%M%S')}.png"
            path = os.path.join(cfgmod.TEMPLATE_DIR, name)
            os.makedirs(cfgmod.TEMPLATE_DIR, exist_ok=True)
            vision.save_image(path, img)
            self.v_tpl.set(path)
            self._dirty = True
            self.log("ok", f"已截取模板 {w}×{h} → {path}")
        except Exception as exc:
            self.log("error", f"截取模板失败：{exc}")

    def set_reference(self) -> None:
        x = self._i(self.v_rx, 0, 0); y = self._i(self.v_ry, 0, 0)
        w = self._i(self.v_rw, 100, 1); h = self._i(self.v_rh, 100, 1)
        try:
            img = capture.grab_region((x, y, w, h))
            name = f"ref_{time.strftime('%H%M%S')}.png"
            path = os.path.join(cfgmod.TEMPLATE_DIR, name)
            os.makedirs(cfgmod.TEMPLATE_DIR, exist_ok=True)
            vision.save_image(path, img)
            self.v_ref.set(path)
            self._dirty = True
            self.log("ok", f"基准图已保存：{path}")
        except Exception as exc:
            self.log("error", f"存基准图失败：{exc}")

    # ================================================================== 探测/试做
    def _current_step(self) -> Step | None:
        if 0 <= self._cur < len(self.cfg.steps):
            return self.cfg.steps[self._cur]
        return None

    def probe_step(self) -> None:
        s = self._current_step()
        if s is None:
            return
        try:
            self._vars_to_step(s)
        except Exception as exc:
            self.log("error", f"参数有误：{exc}")
            return
        self.lbl_probe.configure(text="采集中…")
        self.update_idletasks()
        try:
            info = self.engine.probe(s, times=10, interval=0.03)
        except Exception as exc:
            self.lbl_probe.configure(text=f"失败：{exc}")
            return
        if s.mode == "text":
            raw = (info.get("text") or "").strip()
            hit = info["max"] >= 0.5
            self.lbl_probe.configure(
                text=("识别到：" + (raw.replace("\n", " ／ ") if raw else "（什么都没读到）")
                      + ("　→ 命中" if hit else "　→ 未命中")))
            self.log("info", f"识别结果：{raw!r}" if raw else "识别结果：空")
            if not info.get("ready") and info.get("error"):
                self.log("warn", info["error"])
            if messagebox.askyesno("看看画面",
                                   "要不要把这一块画面弹出来看一眼？", parent=self):
                self._popup_image(info["image"], s.name)
            return
        self.lbl_probe.configure(
            text=f"最低 {info['min']:.3f} / 平均 {info['avg']:.3f} / 最高 {info['max']:.3f}"
                 f"　亮度 {info['brightness']:.0f}"
                 f"　RGB {info['rgb']}")
        suggest = info["suggest"]
        self.log("info", f"探测：{info['min']:.3f}~{info['max']:.3f}，"
                         f"建议阈值 {suggest:.3f}，当前 {s.threshold:.3f}")
        if messagebox.askyesno(
                "探测完成",
                f"当前得分区间 {info['min']:.3f} ~ {info['max']:.3f}\n"
                f"建议阈值 {suggest:.3f}（当前 {s.threshold:.3f}）\n\n"
                f"把阈值改成建议值吗？", parent=self):
            self.v_threshold.set(f"{suggest:.3f}")
            self._dirty = True
        if messagebox.askyesno("看看画面", "要不要把这一块画面弹出来看一眼？",
                               parent=self):
            self._popup_image(info["image"], s.name)

    def _popup_image(self, img, title: str) -> None:
        try:
            from PIL import Image, ImageTk
            top = tk.Toplevel(self)
            top.title(f"预览 — {title}")
            top.configure(bg=BG)
            rgb = img[:, :, ::-1]
            im = Image.fromarray(rgb)
            if im.width < 320:
                im = im.resize((im.width * 2, im.height * 2), Image.NEAREST)
            ph = ImageTk.PhotoImage(im)
            lab = tk.Label(top, image=ph, bg=BG)
            lab.image = ph
            lab.pack(padx=10, pady=10)
            tk.Label(top, text=f"{img.shape[1]}×{img.shape[0]}", bg=BG,
                     fg=MUTED).pack(pady=(0, 8))
        except Exception as exc:
            self.log("warn", f"弹图失败：{exc}")

    def try_action(self) -> None:
        """真的做一次，让用户当场看到点对了没有。

        以前这里只弹一段文字解释参数，等于没验证。现在：确认后真的注入一次，
        然后回报「做了几次 / 花了多久 / 有没有报错」，点歪了立刻就能发现。
        """
        s = self._current_step()
        if s is None:
            messagebox.showinfo("先选一步", "左边还没有选中的步骤。", parent=self)
            return
        try:
            self._vars_to_step(s)
        except Exception as exc:
            self.log("error", f"参数有误：{exc}")
            messagebox.showerror("参数有误", str(exc), parent=self)
            return
        from . import actions

        x, y = s.point_xy()
        times = 1 if s.action in ("alert", "wait", "none", "key", "text",
                                  "scroll", "move", "drag") else max(1, min(3, s.clicks))
        if not messagebox.askyesno(
                "试做一次（真的会动手）",
                f"动作：{s.action_label()}\n"
                f"落点：({x}, {y})\n"
                f"这次会做：{times} 次\n\n"
                f"确认后 3 秒开始，请把目标窗口切到前台。\n"
                f"（只想看参数、不想真点，就点「否」）",
                parent=self):
            self.log("info", actions.describe_dry(s, x, y, s.clicks))
            self.log("warn", "已取消试做，没有真的动手。")
            return

        probe = s.copy() if hasattr(s, "copy") else copy.deepcopy(s)
        probe.clicks = 1
        cfg = self.cfg.copy()
        cfg.dry_run = False
        cfg.require_foreground = False

        self.log("warn", f"试做：{s.summary()}（3 秒后开始）")

        def _go() -> None:
            for n in (3, 2, 1):
                self.log("info", f"  {n}…")
                time.sleep(1.0)
            t0 = time.time()
            try:
                done = actions.perform(probe, x, y, times, cfg)
            except Exception as exc:
                # 线程里不能碰 tk 控件，错误交给主线程弹
                self.log("error", f"试做失败：{exc}")
                self.after(0, lambda e=str(exc): messagebox.showerror(
                    "试做失败", e, parent=self))
                return
            cost = (time.time() - t0) * 1000
            if done:
                self.log("ok", f"试做完成：执行 {done} 次，用时 {cost:.0f} ms。"
                               f"如果目标程序有反应，就说明落点是对的。")
            else:
                why = getattr(actions, "last_error", "") or ""
                msg = "试做没有执行成功" + (f"：{why}" if why
                                          else "：动作被跳过或参数不合法")
                msg += "。若目标程序以管理员身份运行，本软件也要右键「以管理员身份运行」。"
                self.log("error", msg)

        threading.Thread(target=_go, daemon=True).start()

    # ================================================================== 运行
    def start_run(self) -> None:
        if self.engine.running:
            return
        self._close_preset_popup()
        self._apply_all()
        if not [s for s in self.cfg.steps if s.enabled]:
            messagebox.showwarning("没有步骤", "至少启用一步才能开始。", parent=self)
            return
        # 启动前体检：硬性问题直接拦下，软性问题写日志提醒
        issues = cfgmod.validate(self.cfg)
        errors = [i for i in issues if i.level == "error"]
        if errors:
            lines = "\n".join(f"· {i.message}\n  → {i.hint}" for i in errors)
            messagebox.showerror("还不能开始", lines, parent=self)
            for i in errors:
                self.log("error", f"步骤 {i.step + 1}：{i.message}（{i.hint}）")
            return
        for i in issues:
            self.log("warn", f"提醒：{i.message}（{i.hint}）")
        # 从向导直接开跑时，先把这套配置存成档案 —— 不然关掉软件就白配了
        if self.wizard_view.winfo_manager() and self.path is None:
            try:
                self.save_cfg()
            except Exception as exc:
                self.log("warn", f"顺手保存档案失败（不影响运行）：{exc}")
        self._preview_on.set(False)
        self._toggle_preview()
        cfg = self.cfg.copy()
        self.engine.close()
        self.engine = SniperEngine(log=self._engine_event)
        if not self.engine.start(cfg):
            return
        self.btn_start.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        self.lbl_state.configure(text="● 运行中", fg=OK)
        self._show_log_tab()
        if cfg.dry_run:
            self.log("warn", "演练模式：只判定，不会真的点击")
        if self.wizard_view.winfo_manager():
            self._wiz_render_running()

    def _show_log_tab(self) -> None:
        for i in range(self.nb.index("end")):
            if "日志" in self.nb.tab(i, "text"):
                self.nb.select(i)
                return

    def stop_run(self) -> None:
        if self.engine.running:
            self.engine.stop()
            self.log("warn", "已请求停止")
        self.btn_start.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        self._wiz_after_stop()

    def panic(self) -> None:
        self.engine.stop()
        # 急停最关键的一步：如果正按着鼠标/修饰键，必须抬起来，
        # 否则会卡在「一直按着」的状态，只能重启电脑。
        try:
            from . import inputs as _inputs
            _inputs.release_all()
            self.log("error", "急停！已松开所有按住的鼠标键和键盘键")
        except Exception as exc:
            self.log("error", f"急停！松开按键时出错：{exc}")
        self.btn_start.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        self._wiz_after_stop()

    # ================================================================== 预览
    def _toggle_preview(self) -> None:
        if self._preview_on.get() and not self.engine.running:
            self._preview_tick()
        elif self._preview_job:
            try:
                self.after_cancel(self._preview_job)
            except Exception:
                pass
            self._preview_job = None
            self.prev.delete("all")
            self.prev.create_text(160, 95, text="预览关闭", fill=MUTED,
                                  font=(FONT, 9))

    def _preview_tick(self) -> None:
        self._preview_job = None
        if not self._preview_on.get():
            return
        s = self._current_step()
        if s is None or self.engine.running:
            self._preview_job = self.after(200, self._preview_tick)
            return
        try:
            self._vars_to_step(s)
            img = capture.grab_region(s.rect())
            det = vision.make_detector(s)
            hit, score = det.detect(img)
            self._draw_preview(img, hit, score, s)
        except Exception as exc:
            self.prev.delete("all")
            self.prev.create_text(160, 95, text=f"预览失败：{exc}", fill=ERR,
                                  font=(FONT, 8), width=300)
        self._preview_job = self.after(160, self._preview_tick)

    def _draw_preview(self, img, hit: bool, score: float, s: Step) -> None:
        try:
            from PIL import Image, ImageTk
            rgb = img[:, :, ::-1]
            im = Image.fromarray(rgb)
            im.thumbnail((318, 168))
            ph = ImageTk.PhotoImage(im)
            self._photo = ph
            self.prev.delete("all")
            self.prev.create_image(160, 95, image=ph)
            self.prev.create_text(6, 6, anchor="nw",
                                  text=f"{'命中' if hit else '未命中'} {score:.3f}"
                                       f" / {s.threshold:.3f}",
                                  fill=OK if hit else MUTED, font=(MONO, 9))
        except Exception as exc:
            self.prev.delete("all")
            self.prev.create_text(160, 95, text=f"无法显示：{exc}", fill=WARN,
                                  font=(FONT, 8))

    # ================================================================== 杂项
    def open_log_dir(self) -> None:
        from .logger import LOG_DIR
        os.makedirs(LOG_DIR, exist_ok=True)
        try:
            os.startfile(LOG_DIR)
        except Exception:
            self.log("info", LOG_DIR)

    def open_home_dir(self) -> None:
        os.makedirs(cfgmod.HOME_DIR, exist_ok=True)
        try:
            os.startfile(cfgmod.HOME_DIR)
        except Exception:
            self.log("info", cfgmod.HOME_DIR)

    def _on_close(self) -> None:
        try:
            self.engine.stop()
            self.engine.wait(0.5)
            self.engine.close()
        except Exception:
            pass
        try:
            self._hk.stop()
        except Exception:
            pass
        self._remember()
        self.destroy()


HELP_TEXT = """DeltaSniper 使用说明

一句话：让它盯着屏幕的一小块，看到你要的状态，就替你点/按/输入。

软件有两种看法，顶栏右上角那个按钮随时来回切：
· 🧭 新手向导 —— 选场景、框选、取点、探测、演练，五步走完就能跑。第一次打开默认进这里。
· ⚙ 高级模式  —— 所有参数都能改。搞不懂某个字段时，回到向导走一遍再看就懂了。

────────────────────────────────
第一次用（3 分钟，跟向导走）
1. 打开软件 → 首屏「想让它帮你做什么？」选一个最像你需求的场景（拿不准选第一个「抢购」）。
2. 第 1 步「切到前台」：把目标程序切到前面，点「选择目标窗口」。跳过也行。
3. 第 2 步「框选区域」：点「框选区域」，拖一个框，只圈住会变的那一小块。
4. 第 3 步「屏幕取点」：点「屏幕取点」点一下按钮正中；懒就点「用区域中心」。
5. 第 4 步「探测」：点「探测当前画面」→ 点「采纳建议阈值」，阈值自动填好。
6. 第 5 步「完成」：先勾「演练模式」按 F9 跑一遍（只看不点），确认没问题再关掉演练真跑。
7. 点「开始」后向导会变成运行面板，写着帧率、注入次数，还有停止/急停按钮；
   停下自动回到第 5 步并写出本轮结果。

跑完怎么确认成功？看两处：底部一行「上一轮：完成 / 已中止 / 失败 · 耗时」，
以及「运行日志」里每个步骤的「命中 / 未命中 · 守候多少秒 · 峰值得分 · 响应多少毫秒」。

────────────────────────────────
高级模式速查（向导跳过的人看这里）
1. 左边点「浏览预设」挑一个（三角洲抢购 / 变绿就点 / 弹窗自动确认…），点「载入」。
2. 切到「步骤编辑」：框选区域 → 屏幕取点 → 探测当前值（建议值可直接采纳）。
3. 「试做一次（演练）」现在是真的会动手：确认后 3 秒开始，真点一次，然后告诉你
   「执行了几次、用了多少毫秒」。点歪了立刻就能发现，比只看参数靠谱。
4. 勾「演练模式」按 F9 跑整轮；关掉演练再按 F9 真跑。F8 停，F12 急停。

────────────────────────────────
判定方式怎么选
· 绿色：按钮由灰变绿（三角洲市场、多数游戏确认键）。最快最稳。
· 颜色：按钮不是绿色（蓝色高亮/黄色可点）。先「从屏幕取色」。
· 采样点：只看一个小方块的颜色，适合小按钮、图标。
· 找图：按钮长得复杂/会变位置。截一张小图，屏幕上任意位置出现都认。
· 画面变化：弹窗出现、加载完成（画面和上一帧不一样）。
· 亮度：闪白、断电、黑屏。
· 识字（OCR）：要认的是文字或数字（价格 1280、倒计时 0:05、库存 3）。
  写「1280」= 数字相等；「>=1000」「<5」= 比大小；「立即购买」= 出现这行字；
  「/^\d+件$/」= 正则。单次识别 2~27ms，适合低频判定，别用在抢购热路径。
· 立刻命中：不判断画面，轮到就动手。专给「录制回放」用。

阈值 = 「多大比例算出现」。先探测再定，别凭感觉。取反 = 找「消失」。

────────────────────────────────
抢购为什么快
· 绑定了目标窗口后抓屏约 0.3ms（不绑是 6ms，快 18 倍），判定 0.05ms，点击 0.06ms。
· 实测「按钮变绿 → 点击发出」12~16ms，「点中购买 → 点中弹窗金额」39~41ms。
· 连点模式：点完购买不等画面变，直接盯弹窗，弹窗一出现立刻点金额。
· 抢购建议：两步骤都勾「连点模式」，第一步动作=左键、clicks=2；第二步动作=左键。
  动作后等待给 0.03~0.08，别设 0（界面要一帧反应）。

────────────────────────────────
录制回放（办公流程最快上手的方式）
1. 切到「录制回放」，点「开始录制」（或按 F10）。
2. 正常操作一遍：点击、打字、快捷键、滚轮都会记下来。
3. 回来按 F10 结束，看一眼动作列表，点「生成步骤」。
4. 生成的都是「立刻命中」步骤，动作之间的时间差自动写进「动作后等待」，
   所以回放节奏和你手做的一样。想改节奏就改那一步的等待秒数。
注意：录制只认时间和坐标，不看画面。需要「等按钮变绿再点」的抢购流程别用它。

────────────────────────────────
预设不够用？存成自己的
· 调好一套配置（步骤、区域、阈值、安全阀都算）后，点预设卡片里的「另存为预设」。
· 它会带 ★ 出现在同一个列表里，下次开机还在；选中带 ★ 的项，删除按钮才可点。
· 内置预设写在程序里，删掉升级后还会回来，所以对它们删除是灰的——
  要改就「另存为预设」出一份自己的，在那份上改。

────────────────────────────────
安全（重要）
· 演练模式：只判定不点击，第一次务必跑一遍。
· 只在前台是目标程序时动手：填窗口标题/进程名关键词（逗号分隔），
  游戏没在前台时它会拦下所有动作并写日志。
· 目标窗口：填窗口标题（或点「列出窗口」挑一个）会绑定那个窗口抓图，
  又快又不怕窗口被遮挡；窗口被拖动，点击坐标也跟着走。独占全屏抓不到，退成无边框窗口。
· 注入上限 / 最长运行：防止「点了一晚上」。
· 收尾补点默认 0：有些界面点完会回到原按钮，补点可能又点开购买弹窗。
· 自己窗口的标题含 DeltaSniper，所以永远不会点到自己。

────────────────────────────────
定时开抢
· 「场景与安全 → 运行方式 → 定时开抢」填 20:00:00，按 F9 后等到点自动开始。
· 等待期间按 F8 取消；时间已经过了会顺延到明天；格式写错会拒绝启动并说明。

────────────────────────────────
快捷键
F9 开始　F8 停止　F12 急停　F10 开始/结束录制（可在「场景与安全」里改）。

────────────────────────────────
其他场景
· 办公：弹窗自动确认（找图）、批量导出（回车一路确认）、表单重复录入（录制回放最省事）。
· 游戏：挂机连点（亮度 + 取反 + 完成条件 0）、多目标监控（并行模式 + 响铃）。
· 监控：盯库存/排队，用「出现就提醒」，一行不点。

────────────────────────────────
文件在哪
· 配置：%USERPROFILE%\\.delta_sniper\\profiles\\*.json（可导出分享）
· 模板图：%USERPROFILE%\\.delta_sniper\\templates\\
· 日志：%USERPROFILE%\\.delta_sniper\\logs\\（每轮都有完整计时）
"""



def actions_note(key: str) -> str:
    return {
        "click": "命中后在点击坐标连点 clicks 次",
        "double": "命中后双击（系统双击间隔内）",
        "right": "命中后右键单击",
        "key": "命中后发送按键组合",
        "text": "命中后直接输入文本（Unicode）",
        "scroll": "在点击坐标处滚动滚轮",
        "move": "只把光标移过去",
        "drag": "从点击坐标按住拖到终点",
        "wait": "只等「动作后等待」秒",
        "alert": "响铃 + 日志提醒，不动鼠标",
        "none": "什么都不做，只在日志记一笔",
    }.get(key, "")


def main() -> None:
    app = App()
    _geo = os.environ.get("DSNIPER_GEO")
    if _geo:
        def _dump_geo():
            with open(_geo, "w", encoding="utf-8") as f:
                f.write(app.winfo_geometry() + " | " + str(app.state()))
        app.after(1500, _dump_geo)
    app.mainloop()


if __name__ == "__main__":
    main()
