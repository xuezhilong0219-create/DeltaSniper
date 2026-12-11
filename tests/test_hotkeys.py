# -*- coding: utf-8 -*-
"""全局热键名字 -> 虚拟键值：白名单外的名字必须判为无效，
否则用户在界面里填了也用不上，而且不会有任何报错。"""
from _support import check, done

from dsniper import hotkeys


def main():
    print("[热键] 白名单")
    for name in ("F1", "F9", "F12", "ESC", "ENTER", "SPACE", "TAB", "A", "z"):
        check(f"{name} 有键值", hotkeys.vk_for(name) > 0, hotkeys.vk_for(name))
        check(f"{name} is_valid", hotkeys.is_valid(name))
    for bad in ("CTRL+Q", "Ctrl+S", "F13", "", "   "):
        check(f"「{bad}」判为无效", hotkeys.vk_for(bad) == 0, hotkeys.vk_for(bad))
        check(f"「{bad}」is_valid 为 False", not hotkeys.is_valid(bad))
    ch = hotkeys.choices()
    check("下拉项全部可用", all(hotkeys.is_valid(c) for c in ch))
    check("下拉含 F9 / F12", "F9" in ch and "F12" in ch)
    done("HOTKEYS")


if __name__ == "__main__":
    main()
