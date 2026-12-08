"""录制回放：把手动操作录成步骤，之后一键重放。

定位：办公场景里的重复性流程（点按钮、填表单、切窗口），以及游戏里的
固定开场（点开始游戏、跳过动画、进背包）。**不用于抢购**——抢购要看
按钮变绿的那一帧，录制回放追不上。

原理：
  * pynput 全局监听鼠标/键盘（不抢焦点，游戏里也能录）。
  * 记下每个动作的「时刻 + 坐标 + 内容」，然后把相邻动作的时间差
    写成上一步的 settle（动作后等待），这样回放的节奏和录的时候一致。
  * 生成出来的步骤用 mode="always"（立刻命中），靠 settle 控制节奏。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from .config import Step


# --------------------------------------------------------------------- 事件
@dataclass
class Event:
    kind: str                 # click / press / release / wheel
    t: float
    x: int = 0
    y: int = 0
    button: str = "left"
    key: str = ""             # 已转换成 combos 风格的名字
    text: str = ""            # 可打印字符
    mods: tuple = ()          # 按下时按住的修饰键


# ----------------------------------------------------------- 键名转换
_KEY_ALIAS = {
    "ctrl_l": "ctrl", "ctrl_r": "ctrl", "shift_l": "shift", "shift_r": "shift",
    "alt_l": "alt", "alt_r": "alt", "alt_gr": "alt",
    "cmd": "win", "cmd_l": "win", "cmd_r": "win", "win": "win",
    "space": "space", "enter": "enter", "return": "enter", "tab": "tab",
    "backspace": "backspace", "delete": "delete", "insert": "insert",
    "esc": "esc", "home": "home", "end": "end", "page_up": "pageup",
    "page_down": "pagedown", "up": "up", "down": "down", "left": "left",
    "right": "right", "caps_lock": "capslock", "num_lock": "numlock",
    "print_screen": "printscreen", "menu": "menu", "pause": "pause",
}
_MOD_SET = ("ctrl", "shift", "alt", "win")


def key_name(key) -> str:
    """pynput Key -> 我们 send_combo 认识的名字。"""
    name = getattr(key, "name", None)
    if name:
        if name.startswith("f") and name[1:].isdigit():
            return name
        return _KEY_ALIAS.get(name, name)
    ch = getattr(key, "char", None)
    if ch:
        return ch
    return ""


# --------------------------------------------------------------------- 录制器
class Recorder:
    """后台线程录鼠标键盘。线程安全，可随时 start/stop。"""

    def __init__(self):
        self.events: list[Event] = []
        self._lock = threading.Lock()
        self._t0 = 0.0
        self._mouse = None
        self._kbd = None
        self._mods: set[str] = set()
        self._last_click: Event | None = None
        self.recording = False
        self.error = ""
        self.counts = {"click": 0, "key": 0, "wheel": 0, "move": 0}

    # ---------------- 开关
    def start(self) -> bool:
        if self.recording:
            return True
        try:
            from pynput import keyboard, mouse
        except Exception as exc:              # 没装 pynput
            self.error = f"缺少 pynput，无法录制：{exc}"
            return False
        with self._lock:
            self.events = []
            self.counts = {"click": 0, "key": 0, "wheel": 0, "move": 0}
            self._mods = set()
            self._last_click = None
            self._t0 = time.time()
        try:
            self._mouse = mouse.Listener(on_click=self._on_click,
                                         on_scroll=self._on_scroll,
                                         on_move=self._on_move)
            self._kbd = keyboard.Listener(on_press=self._on_press,
                                          on_release=self._on_release)
            self._mouse.start()
            self._kbd.start()
        except Exception as exc:
            self.error = f"监听失败：{exc}"
            self._teardown()
            return False
        self.recording = True
        self.error = ""
        return True

    def stop(self) -> list[Event]:
        self.recording = False
        self._teardown()
        with self._lock:
            return list(self.events)

    def _teardown(self) -> None:
        for listener in (self._mouse, self._kbd):
            try:
                if listener is not None:
                    listener.stop()
            except Exception:
                pass
        self._mouse = self._kbd = None

    # ---------------- 回调（pynput 线程）
    def _push(self, ev: Event) -> None:
        if not self.recording:
            return
        ev.t = time.time() - self._t0
        with self._lock:
            self.events.append(ev)
            if ev.kind == "click":
                self.counts["click"] += 1
            elif ev.kind == "wheel":
                self.counts["wheel"] += 1
            elif ev.kind in ("press", "combo", "text"):
                self.counts["key"] += 1

    def _on_click(self, x, y, button, pressed) -> None:
        if not pressed:
            return
        name = getattr(button, "name", "left")
        self._last_click = Event(kind="click", t=0.0, x=int(x), y=int(y),
                                 button=name)
        self._push(self._last_click)

    def _on_scroll(self, x, y, dx, dy) -> None:
        self._push(Event(kind="wheel", t=0.0, x=int(x), y=int(y),
                         button="down" if dy < 0 else "up", key=str(int(dy))))

    def _on_move(self, x, y) -> None:
        # 只在没有任何点击的静默期记「移动」，避免刷屏；真正要移动点的
        # 场景很少，默认不生成步骤，只统计数量。
        with self._lock:
            n = self.counts.get("move", 0) + 1
            self.counts["move"] = n

    def _on_press(self, key) -> None:
        name = key_name(key)
        if not name:
            return
        if name in _MOD_SET:
            self._mods.add(name)
            return
        mods = tuple(sorted(self._mods))
        ch = getattr(key, "char", None)
        printable = bool(ch) and ch.isprintable() and not (set(mods) - {"shift"})
        self._push(Event(kind="press", t=0.0, key=name, text=ch or "",
                         mods=mods, button="text" if printable else "key"))

    def _on_release(self, key) -> None:
        name = key_name(key)
        if name in _MOD_SET:
            self._mods.discard(name)


# --------------------------------------------------------------------- 生成步骤
def build_steps(events: list[Event], base_region=None,
                merge_clicks: bool = True, merge_gap: float = 0.25,
                merge_dist: int = 8, min_gap: float = 0.03,
                with_move: bool = False) -> list[Step]:
    """把事件列表转成步骤。相邻动作的时间差写进上一步的 settle。"""
    if not events:
        return []
    # ---- 1) 归并：连点合并成一步、连续打字合并成一段
    actions: list[dict] = []
    for ev in events:
        if ev.kind == "click":
            last = actions[-1] if actions else None
            if (merge_clicks and last and last["act"] == "click"
                    and last["button"] == ev.button
                    and ev.t - last["t"] <= merge_gap
                    and abs(ev.x - last["x"]) <= merge_dist
                    and abs(ev.y - last["y"]) <= merge_dist):
                last["clicks"] += 1
                last["gap_sum"] += ev.t - last["t"]
                last["t_end"] = ev.t
                continue
            actions.append({"act": "click", "t": ev.t, "t_end": ev.t,
                            "x": ev.x, "y": ev.y, "button": ev.button,
                            "clicks": 1, "gap_sum": 0.0})
        elif ev.kind == "wheel":
            actions.append({"act": "scroll", "t": ev.t, "t_end": ev.t,
                            "x": ev.x, "y": ev.y,
                            "scroll": int(ev.key or 0)})
        elif ev.kind == "press":
            ch = ev.text
            if ch and not ev.mods:
                last = actions[-1] if actions else None
                if last and last["act"] == "text" and ev.t - last["t_end"] <= 0.6:
                    last["text"] += ch
                    last["t_end"] = ev.t
                    continue
                actions.append({"act": "text", "t": ev.t, "t_end": ev.t,
                                "text": ch})
            else:
                combo = "+".join(list(ev.mods) + [ev.key])
                last = actions[-1] if actions else None
                if (last and last["act"] == "key" and last["keys"] == combo
                        and ev.t - last["t_end"] <= 0.15):
                    last["t_end"] = ev.t
                    last["repeat"] += 1
                    continue
                actions.append({"act": "key", "t": ev.t, "t_end": ev.t,
                                "keys": combo, "repeat": 1})
        elif ev.kind == "move" and with_move:
            actions.append({"act": "move", "t": ev.t, "t_end": ev.t,
                            "x": ev.x, "y": ev.y})

    if not actions:
        return []

    # ---- 2) 时间差 -> settle
    for i, a in enumerate(actions):
        nxt = actions[i + 1]["t"] if i + 1 < len(actions) else None
        if nxt is None:
            a["settle"] = 0.08
        else:
            a["settle"] = max(min_gap, min(30.0, nxt - a["t_end"]))

    # ---- 3) 造 Step
    steps: list[Step] = []
    lead = actions[0]["t"]
    if lead > 0.3:
        steps.append(Step(
            name="准备（开始后等 %.1fs）" % lead, mode="always", region=[0, 0, 8, 8],
            action="wait", settle=min(30.0, lead), timeout=0, required=False,
            verify=False))
    for i, a in enumerate(actions):
        act = a["act"]
        label = {"click": "点击", "scroll": "滚动", "text": "输入文字",
                 "key": "按键", "move": "移动"}.get(act, act)
        detail = ""
        if act == "click":
            detail = f"({a['x']},{a['y']})"
            if a["clicks"] > 1:
                detail += f" ×{a['clicks']}"
        elif act in ("text",):
            detail = "「%s」" % a["text"][:18]
        elif act == "key":
            detail = a["keys"]
        elif act == "scroll":
            detail = "%+d" % a["scroll"]
        elif act == "move":
            detail = f"({a['x']},{a['y']})"
        step = Step(
            name=f"{i + 1} {label}{detail}",
            mode="always", region=[0, 0, 8, 8], threshold=0.0, stride=8,
            action=act, click_point=[a.get("x", 0), a.get("y", 0)],
            button=a.get("button", "left"),
            clicks=max(1, a.get("clicks", 1)),
            click_interval=(a["gap_sum"] / (a["clicks"] - 1)
                            if a.get("clicks", 1) > 1 else 0.02),
            keys=a.get("keys", ""),
            text=a.get("text", ""),
            scroll=a.get("scroll", -1),
            settle=round(float(a["settle"]), 3),
            timeout=0, required=False, verify=False, repeat=1,
        )
        if act == "key" and a.get("repeat", 1) > 1:
            step.clicks = a["repeat"]
        steps.append(step)
    return steps


def describe(events: list[Event]) -> str:
    """给界面写一行摘要。"""
    if not events:
        return "还没录到动作"
    span = events[-1].t - events[0].t
    clicks = sum(1 for e in events if e.kind == "click")
    keys = sum(1 for e in events if e.kind == "press")
    wheels = sum(1 for e in events if e.kind == "wheel")
    return (f"{len(events)} 个事件 / {span:.1f}s：点击 {clicks}、"
            f"按键 {keys}、滚轮 {wheels}")
