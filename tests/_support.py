# -*- coding: utf-8 -*-
"""测试公用件：路径、临时目录、假窗口、断言小工具。"""
import os
import sys
import time
import tkinter as tk

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from dsniper import winapi

winapi.enable_dpi_awareness()
winapi.enable_high_res_timer()

TMP = os.path.join(os.environ.get("TEMP") or "/tmp", "dsniper_tests")
os.makedirs(TMP, exist_ok=True)

_fails = []


def check(name, cond, extra=""):
    if cond:
        print(f"  ✓ {name} {extra}")
    else:
        print(f"  ✗ {name} {extra}")
        _fails.append(name)
    return bool(cond)


# 锁屏 / 安全桌面 / 会话被切走时，任何注入都会被系统丢弃。
# 这种环境下"窗口有没有收到点击"根本没法验证——不是引擎的错，
# 所以这类断言改成跳过并说明原因，而不是误报失败。
INPUT_BLOCKED = winapi.input_blocked()


def check_click(name, cond, extra=""):
    """验证"真的点到窗口"的断言；注入被系统拦掉时跳过。"""
    if INPUT_BLOCKED:
        print(f"  · {name} 跳过（{INPUT_BLOCKED}）")
        return True
    return check(name, cond, extra)


def note_input_state():
    if INPUT_BLOCKED:
        print(f"  ! 当前桌面不接受输入注入：{INPUT_BLOCKED}")
        print("    → 点击类断言会跳过；判定 / 抓屏 / 时序断言照常验证。")


def done(tag):
    if _fails:
        print(f"FAIL {tag}: {len(_fails)} 项没过 -> {_fails}")
        sys.exit(1)
    print(f"{tag}_OK")
    sys.exit(0)


class FakeWindow:
    """一块可以按时间变色的窗口，用来当"假按钮"。"""

    def __init__(self, x, y, w, h, color="#3a4150", topmost=True):
        self.x, self.y, self.w, self.h = x, y, w, h
        self.root = tk.Tk()
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.overrideredirect(True)
        if topmost:
            self.root.attributes("-topmost", True)
        self.canvas = tk.Canvas(self.root, width=w, height=h, bg="#2a2f3a",
                                highlightthickness=0)
        self.canvas.pack()
        self.rect = self.canvas.create_rectangle(
            8, 8, w - 8, h - 8, fill=color, outline="")
        self.clicks = []
        self.canvas.bind("<Button-1>",
                         lambda e: self.clicks.append((time.time(), e.x, e.y)))
        self.root.update()

    @property
    def region(self):
        return [self.x, self.y, self.w, self.h]

    def fill(self, color="#3ddc97"):
        self.canvas.itemconfigure(self.rect, fill=color)
        self.root.update()

    def schedule(self, delay, color="#3ddc97"):
        state = {"t": None}

        def go():
            state["t"] = time.time()
            self.fill(color)

        self.root.after(int(delay * 1000), go)
        self._state = state
        return state

    def center(self):
        return self.x + self.w // 2, self.y + self.h // 2

    def close(self):
        try:
            self.root.destroy()
        except Exception:
            pass


def pump(root, seconds):
    """不跑 mainloop 也让窗口刷新。"""
    end = time.time() + seconds
    while time.time() < end:
        root.update()
        time.sleep(0.005)
