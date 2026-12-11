"""全局热键：轮询 GetAsyncKeyState，不抢焦点、不干扰游戏。"""
from __future__ import annotations

import threading
from typing import Callable

from .winapi import user32

VK_MAP = {
    **{f"F{i}": 0x6F + i for i in range(1, 13)},
    "ESC": 0x1B, "ENTER": 0x0D, "SPACE": 0x20, "TAB": 0x09,
    "HOME": 0x24, "END": 0x23, "INSERT": 0x2D, "DELETE": 0x2E,
    "PAUSE": 0x13,
}


def is_valid(name: str) -> bool:
    """这个按键名能不能真的绑上（界面校验用）。"""
    return vk_for(name) != 0


def choices() -> list[str]:
    """界面下拉里可选的按键：只给保证能用的。"""
    return list(VK_MAP) + [chr(c) for c in range(ord("A"), ord("Z") + 1)]


def vk_for(name: str) -> int:
    key = (name or "").strip().upper()
    if key in VK_MAP:
        return VK_MAP[key]
    if len(key) == 1:
        return ord(key)
    return 0


class HotkeyListener:
    """可注册多组 (按键, 回调)，按下沿触发一次。"""

    def __init__(self, poll: float = 0.015):
        self._poll = poll
        self._bindings: list[tuple[int, Callable[[], None]]] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def register(self, key_name: str, callback: Callable[[], None]) -> bool:
        vk = vk_for(key_name)
        if not vk:
            return False
        self._bindings.append((vk, callback))
        return True

    def set_bindings(self, bindings: list[tuple[str, Callable[[], None]]]) -> None:
        """清空旧绑定并按新列表重新注册；监听线程保持，不用重开软件。"""
        self._bindings = []
        for key_name, cb in bindings:
            self.register(key_name, cb)

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        prev = {}
        while not self._stop.is_set():
            for vk, cb in self._bindings:
                # 低字节的 0x0001 表示「上次查询后按过」，能抓住两次轮询之间的快速轻敲；
                # 0x8000 是当前是否按住。两个都要，否则快按会被漏掉。
                state = int(user32.GetAsyncKeyState(vk))
                down = bool(state & 0x8000)
                tapped = bool(state & 0x0001)
                if tapped or (down and not prev.get(vk, False)):
                    try:
                        cb()
                    except Exception:
                        pass
                prev[vk] = down
            self._stop.wait(self._poll)
