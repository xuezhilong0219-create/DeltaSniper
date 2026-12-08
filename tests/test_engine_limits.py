# -*- coding: utf-8 -*-
"""安全阀：演练不发注入、点击上限、前台不匹配就拦下。"""
import time

from _support import FakeWindow, check, check_click, done, note_input_state, pump

from dsniper import inputs
from dsniper.config import Config, Step
from dsniper.engine import SniperEngine, StopReason

CALLS = []
NAMES = ("click_at", "double_click", "send_combo", "send_text", "scroll", "drag")
ORIG = {n: getattr(inputs, n) for n in NAMES}


def spy():
    """装记录器：只要真发注入就记下来。"""
    CALLS.clear()
    for n in NAMES:
        setattr(inputs, n, lambda *a, **k: (CALLS.append(a), 1)[1])


def unspy():
    """换回真实现，后面要验证"窗口真的收到了点击"。"""
    for n in NAMES:
        setattr(inputs, n, ORIG[n])


def main():
    spy()
    note_input_state()
    print("[安全阀] 演练模式：判定照跑，一条注入都不发")
    win = FakeWindow(140, 260, 360, 110, color="#3ddc97")
    try:
        st = Step(name="已经是绿的", region=win.region, mode="green",
                  threshold=0.05, action="click", click_point=list(win.center()),
                  clicks=2, timeout=3.0, verify=False, stride=2)
        cfg = Config(name="dry", steps=[st], dry_run=True, auto_locate=False,
                     require_foreground=False)
        eng = SniperEngine()
        eng.start(cfg)
        eng.wait(5)
        check("reason=success", eng.stats.get("reason") == StopReason.SUCCESS,
              str(eng.stats.get("reason")))
        check("演练时注入计数为 0", eng.stats.get("clicks") == 0,
              str(eng.stats.get("clicks")))
        check("没有调用任何注入 API", not CALLS, str(CALLS))
        check("没有真的点到窗口", not win.clicks)
        check("步骤仍判命中", eng.stats["steps"][0].ok)
    finally:
        win.close()

    unspy()
    print("[安全阀] 点击上限：到达 max_clicks 就 LIMITED")
    win = FakeWindow(160, 280, 360, 110, color="#3ddc97")
    try:
        st = Step(name="一直命中", region=win.region, mode="green",
                  threshold=0.05, action="click", click_point=list(win.center()),
                  clicks=1, timeout=0, verify=False, stride=2,
                  repeat=0, cooldown=0.01)
        cfg = Config(name="lim", steps=[st], run_mode="parallel",
                     max_clicks=5, auto_locate=False, require_foreground=False)
        eng = SniperEngine()
        eng.start(cfg)
        # 必须一边等一边刷事件循环，否则 tk 收不到鼠标事件，窗口的 clicks 永远是空的
        end = time.time() + 6
        while eng.running and time.time() < end:
            pump(win.root, 0.05)
        pump(win.root, 0.4)      # 多刷一会儿，避免机器忙时点击事件还没派发完
        s = eng.stats
        check("reason=limited", s.get("reason") == StopReason.LIMITED,
              str(s.get("reason")))
        check("注入次数不超过上限", 0 < s.get("clicks", 0) <= 5, str(s.get("clicks")))
        check_click("窗口实收 <= 上限", 0 < len(win.clicks) <= 5, str(len(win.clicks)))
    finally:
        win.close()

    print("[安全阀] 前台窗口不匹配：动作被拦，窗口收不到点击")
    win = FakeWindow(180, 300, 360, 110, color="#3ddc97")
    try:
        st = Step(name="绿的", region=win.region, mode="green", threshold=0.05,
                  action="click", click_point=list(win.center()), clicks=1,
                  timeout=3.0, verify=False, stride=2)
        cfg = Config(name="fg", steps=[st], auto_locate=False,
                     require_foreground=True,
                     window_keyword="绝对不会出现的标题ZZZ")
        eng = SniperEngine()
        eng.start(cfg)
        eng.wait(5)
        check("判定命中但动作被拦", eng.stats["steps"][0].ok and win.clicks == [],
              str(win.clicks))
        check("注入计数为 0", eng.stats.get("clicks") == 0)
    finally:
        win.close()

    print("[安全阀] 运行时长上限")
    win = FakeWindow(200, 320, 300, 100, color="#3a4150")
    try:
        st = Step(name="等不到", region=win.region, mode="green", threshold=0.95,
                  action="click", click_point=list(win.center()), timeout=0,
                  verify=False, stride=2)
        cfg = Config(name="rt", steps=[st], max_runtime=0.4, auto_locate=False,
                     require_foreground=False)
        eng = SniperEngine()
        eng.start(cfg)
        eng.wait(5)
        check("reason=limited", eng.stats.get("reason") == StopReason.LIMITED,
              str(eng.stats.get("reason")))
        check("耗时接近上限", eng.stats["elapsed"] < 2.0,
              f"{eng.stats['elapsed']:.2f}s")
    finally:
        win.close()

    done("ENGINE_LIMITS")


if __name__ == "__main__":
    main()
