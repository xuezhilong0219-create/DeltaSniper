"""鼠标 / 键盘注入：全部走 SendInput（硬件级），比软件层快一个量级。

为什么不用 pyautogui：
  * pyautogui.click() 一次 20~40ms；这里一次 down+up 约 20~60us。
  * 它的按键是 keybd_event 老接口，某些游戏/远程桌面会吞键。

为什么要 hold（按下到抬起留 6ms）：
  游戏按帧采样鼠标状态（本机 165Hz，一帧 6ms）。down 和 up 挤在同一次
  SendInput 里时，游戏可能两帧之间只看到"已经抬起"，这一下点击就被吞掉。
"""
from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from .winapi import ULONG_PTR, user32

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_SCANCODE = 0x0008

WHEEL_DELTA = 120


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT),
                ("padding", ctypes.c_ubyte * 32)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
user32.mouse_event.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                               wintypes.DWORD, ULONG_PTR]


# ------------------------------------------------------------------ 基础发送
def _mouse_input(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    item = INPUT()
    item.type = INPUT_MOUSE
    item.mi = MOUSEINPUT(dx, dy, data, flags, 0, 0)
    return item


def _key_input(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    item = INPUT()
    item.type = INPUT_KEYBOARD
    item.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return item


def _send(*items: INPUT) -> int:
    arr = (INPUT * len(items))(*items)
    return int(user32.SendInput(len(items), arr, ctypes.sizeof(INPUT)))


# ------------------------------------------------------------------ 鼠标
def move_to(x: int, y: int) -> None:
    user32.SetCursorPos(int(x), int(y))


def cursor_pos() -> tuple[int, int]:
    pt = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    return int(pt.x), int(pt.y)


def cursor_ok(x: int, y: int, tol: int = 3) -> bool:
    """光标是否真的到了目标点。游戏捕获鼠标时 SetCursorPos 会失效——
    那样后续点击会落到别处，必须先发现问题而不是瞎点。"""
    cx, cy = cursor_pos()
    return abs(cx - x) <= tol and abs(cy - y) <= tol


def left_down() -> None:
    _send(_mouse_input(MOUSEEVENTF_LEFTDOWN))


def left_up() -> None:
    _send(_mouse_input(MOUSEEVENTF_LEFTUP))


def right_down() -> None:
    _send(_mouse_input(MOUSEEVENTF_RIGHTDOWN))


def right_up() -> None:
    _send(_mouse_input(MOUSEEVENTF_RIGHTUP))


def middle_down() -> None:
    _send(_mouse_input(MOUSEEVENTF_MIDDLEDOWN))


def middle_up() -> None:
    _send(_mouse_input(MOUSEEVENTF_MIDDLEUP))


_BUTTONS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


def press(x: int, y: int, button: str = "left", hold: float = 0.006) -> None:
    down, up = _BUTTONS.get(button, _BUTTONS["left"])
    if x is not None and y is not None:
        move_to(x, y)
    _send(_mouse_input(down))
    if hold > 0:
        time.sleep(hold)
    _send(_mouse_input(up))


def click(x: int | None = None, y: int | None = None, hold: float = 0.006,
          button: str = "left") -> None:
    press(x, y, button, hold)


def double_click(x: int | None = None, y: int | None = None,
                 button: str = "left", gap: float = 0.04) -> None:
    press(x, y, button, 0.006)
    if gap > 0:
        time.sleep(gap)
    down, up = _BUTTONS.get(button, _BUTTONS["left"])
    _send(_mouse_input(down))
    time.sleep(0.006)
    _send(_mouse_input(up))


def burst_click(x: int, y: int, times: int = 5, interval: float = 0.004,
                hold: float = 0.006, button: str = "left") -> None:
    """原地连点：先定位一次，后续只发 down/up（省掉每次 Move）。"""
    down, up = _BUTTONS.get(button, _BUTTONS["left"])
    move_to(x, y)
    dn = _mouse_input(down)
    upi = _mouse_input(up)
    for _ in range(max(1, int(times))):
        _send(dn)
        if hold > 0:
            time.sleep(hold)
        _send(upi)
        if interval > 0:
            time.sleep(interval)


def scroll(x: int | None = None, y: int | None = None, notches: int = -3) -> None:
    """滚轮：notches>0 向上（远离自己），<0 向下。一个 notch = 120。"""
    if x is not None and y is not None:
        move_to(x, y)
    _send(_mouse_input(MOUSEEVENTF_WHEEL, data=int(notches) * WHEEL_DELTA))


def drag(x1: int, y1: int, x2: int, y2: int, duration: float = 0.25,
         hold: float = 0.0) -> None:
    """从 (x1,y1) 拖到 (x2,y2)。中途插值移动，很多程序只认真正的“拖动轨迹”。"""
    move_to(x1, y1)
    if hold > 0:
        time.sleep(hold)
    _send(_mouse_input(MOUSEEVENTF_LEFTDOWN))
    steps = max(2, int(duration / 0.012))
    for i in range(1, steps + 1):
        t = i / steps
        move_to(int(x1 + (x2 - x1) * t), int(y1 + (y2 - y1) * t))
        time.sleep(max(0.001, duration / steps))
    _send(_mouse_input(MOUSEEVENTF_LEFTUP))


# ------------------------------------------------------------------ 键盘
VK_CODES = {
    "backspace": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "shift": 0x10, "ctrl": 0x11, "control": 0x11, "alt": 0x12, "menu": 0x12,
    "pause": 0x13, "capslock": 0x14, "esc": 0x1B, "escape": 0x1B,
    "space": 0x20, "pageup": 0x21, "pgup": 0x21, "pagedown": 0x22, "pgdn": 0x22,
    "end": 0x23, "home": 0x24, "left": 0x25, "up": 0x26, "right": 0x27,
    "down": 0x28, "insert": 0x2D, "ins": 0x2D, "delete": 0x2E, "del": 0x2E,
    "win": 0x5B, "lwin": 0x5B, "rwin": 0x5C,
    "numlock": 0x90, "scrolllock": 0x91, "printscreen": 0x2C,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF,
    "\`": 0xC0, "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}
for _i in range(1, 25):
    VK_CODES[f"f{_i}"] = 0x6F + _i
for _c in "abcdefghijklmnopqrstuvwxyz":
    VK_CODES[_c] = ord(_c.upper())
for _d in "0123456789":
    VK_CODES[_d] = ord(_d)

_MODIFIERS = {"ctrl", "control", "shift", "alt", "win", "lwin", "rwin"}


def vk_for(name: str) -> int:
    key = (name or "").strip().lower()
    if key in VK_CODES:
        return VK_CODES[key]
    # 单字符（含大写）
    if len(key) == 1:
        ch = key.upper()
        vk = user32.VkKeyScanW(ord(ch)) & 0xFF if hasattr(user32, "VkKeyScanW") else 0
        if vk:
            return int(vk)
        return ord(ch)
    return 0


def key_down(vk: int) -> None:
    _send(_key_input(vk, 0, 0))


def key_up(vk: int) -> None:
    _send(_key_input(vk, 0, KEYEVENTF_KEYUP))


def send_combo(combo: str, hold: float = 0.012) -> bool:
    """发送按键组合，如 "enter"、"ctrl+v"、"alt+F4"、"shift+comma"。

    返回是否至少按了一个键。多个组合用逗号分隔（"enter,space"）。
    """
    if not combo:
        return False
    sent_any = False
    for part in combo.replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        names = [n.strip() for n in part.replace("＋", "+").split("+") if n.strip()]
        if not names:
            continue
        vks = [vk_for(n) for n in names]
        vks = [v for v in vks if v]
        if not vks:
            continue
        mods, main = vks[:-1], vks[-1]
        for vk in mods:
            key_down(vk)
        key_down(main)
        if hold > 0:
            time.sleep(hold)
        key_up(main)
        for vk in reversed(mods):
            key_up(vk)
        sent_any = True
    return sent_any


def send_text(text: str, per_char: float = 0.004) -> int:
    """用 KEYEVENTF_UNICODE 直接打 Unicode，绕过输入法/键盘布局，中文也能打。

    返回打出的字符数。
    """
    if not text:
        return 0
    data = text.encode("utf-16-le")
    units = [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]
    for u in units:
        _send(_key_input(0, u, KEYEVENTF_UNICODE))
        _send(_key_input(0, u, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        if per_char > 0:
            time.sleep(per_char)
    return len(units)


def click_at(x: int, y: int, times: int = 1, interval: float = 0.0,
             button: str = "left") -> int:
    """统一入口：真鼠标点击（SendInput）。返回点击次数。"""
    burst_click(x, y, times, interval, button=button)
    return max(1, int(times))


def bring_to_front(hwnd: int) -> bool:
    """把窗口提到前台（抢购前让游戏拿到焦点）。"""
    try:
        return bool(user32.SetForegroundWindow(hwnd))
    except Exception:
        return False


def release_all() -> None:
    """抬起所有鼠标键与常见修饰键。

    急停 / 收尾时调用：拖拽、长按组合键中途停止后，若不主动抬起，
    按键或鼠标可能卡在「按下」状态，回到桌面也一直生效。
    """
    for up in (left_up, right_up, middle_up):
        try:
            up()
        except Exception:
            pass
    for name in ("ctrl", "shift", "alt", "win"):
        vk = vk_for(name)
        if vk:
            try:
                key_up(vk)
            except Exception:
                pass
