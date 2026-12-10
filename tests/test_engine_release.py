# -*- coding: utf-8 -*-
"""引擎收尾：急停/结束时释放按住的键和鼠标；校验补做只对点击类动作。"""

from _support import FakeWindow, check, done, pump

from dsniper import inputs
from dsniper.config import Config, Step
from dsniper.engine import SniperEngine, StopReason

RELEASED = []
COMBO_CALLS = []


def main():
    print("[收尾] 停止后会抬起鼠标键与修饰键")
    orig_release = inputs.release_all
    inputs.release_all = lambda: RELEASED.append(1)
    win = FakeWindow(240, 240, 300, 100, color="#3a4150")
    try:
        st = Step(name="永不变绿", region=win.region, mode="green",
                  threshold=0.9, action="click", click_point=list(win.center()),
                  timeout=2.0, stride=2, verify=False)
        cfg = Config(name="rel", steps=[st], auto_locate=False,
                     require_foreground=False)
        eng = SniperEngine()
        eng.start(cfg)
        pump(win.root, 0.3)
        eng.stop()
        eng.wait(2)
        check("结束后调用了释放", len(RELEASED) >= 1, str(len(RELEASED)))
        check("reason=aborted", eng.stats.get("reason") == StopReason.ABORTED,
              str(eng.stats.get("reason")))
    finally:
        inputs.release_all = orig_release
        win.close()

    print("[收尾] 非点击动作不做校验补做（不会重复按键/打字）")
    orig_combo = inputs.send_combo
    inputs.send_combo = lambda combo, *a, **k: (COMBO_CALLS.append(combo), True)[1]
    win = FakeWindow(260, 260, 300, 100, color="#3ddc97")
    try:
        # 一直达标：若是点击类，校验没过会反复补做；按键类应只发一次。
        st = Step(name="按回车", region=win.region, mode="green", threshold=0.05,
                  action="key", keys="enter", clicks=1, settle=0.02,
                  timeout=2.0, stride=2, verify=True, max_retries=5)
        cfg = Config(name="verify", steps=[st], auto_locate=False,
                     require_foreground=False)
        eng = SniperEngine()
        eng.start(cfg)
        pump(win.root, 1.5)
        eng.stop()
        eng.wait(2)
        check("按键只发一次（没被补做）", len(COMBO_CALLS) == 1, str(COMBO_CALLS))
        check("步骤命中", eng.stats["steps"][0].ok)
    finally:
        inputs.send_combo = orig_combo
        win.close()

    done("ENGINE_RELEASE")


if __name__ == "__main__":
    main()
