# -*- coding: utf-8 -*-
"""引擎顺序模式：变绿即点、两步连点、stop 后是中止而不是失败。"""

from _support import (FakeWindow, INPUT_BLOCKED, check, check_click, done,
                      note_input_state, pump)

from dsniper.config import Config, Step
from dsniper.engine import SniperEngine, StopReason


def base_cfg(*steps):
    cfg = Config(name="t", steps=list(steps), auto_locate=False,
                 require_foreground=False, confirm_clicks=0)
    return cfg


def main():
    note_input_state()
    print("[引擎] 单步：按钮变绿后点击")
    win = FakeWindow(140, 140, 400, 120, color="#3a4150")
    try:
        st = Step(name="等变绿", region=win.region, mode="green",
                  threshold=0.05, action="click", click_point=list(win.center()),
                  clicks=1, settle=0.03, timeout=5.0, stride=2, verify=False)
        eng = SniperEngine()
        eng.start(base_cfg(st))
        state = win.schedule(0.35, "#3ddc97")
        pump(win.root, 3.0)
        eng.stop()
        eng.wait(2)
        s = eng.stats
        check("reason=success", s.get("reason") == StopReason.SUCCESS, str(s))
        check("步骤统计为命中", bool(s["steps"]) and s["steps"][0].ok)
        check_click("真的点到了窗口", len(win.clicks) >= 1, str(win.clicks))
        if state["t"] and win.clicks:
            react = (win.clicks[0][0] - state["t"]) * 1000
            check("变绿→点击 < 200ms", 0 <= react < 200, f"{react:.1f}ms")
        check("抓屏帧率 > 50", s["fps"] > 50, f"{s['fps']:.0f}/s")
        print(f"    实测：守候 {s['steps'][0].waited:.2f}s 响应 "
              f"{s['steps'][0].react * 1000:.1f}ms 抓屏 {s['fps']:.0f} 帧/秒")
    finally:
        win.close()

    print("[引擎] 两步连点：点完购买 → 弹窗变色 → 自动点金额")
    win = FakeWindow(160, 160, 420, 130, color="#3a4150")
    try:
        a = Step(name="购买", region=win.region, mode="green", threshold=0.05,
                 action="click", click_point=list(win.center()), clicks=2,
                 click_interval=0.004, settle=0.02, timeout=5.0, stride=2, verify=False,
                 spam=True)
        b = Step(name="金额", region=win.region, mode="color", threshold=0.05,
                 color=[74, 140, 240], action="key", keys="enter",
                 clicks=1, settle=0.01, timeout=5.0, stride=2, verify=False)
        win.canvas.bind("<Button-1>", lambda e: win.fill("#4a8cf0"), add="+")
        if INPUT_BLOCKED:
            # 锁屏时点击到不了窗口，用定时变色代替"被点到就变蓝"，
            # 这样两步连点的判定链路仍然能被验证到。
            win.root.after(650, lambda: win.fill("#4a8cf0"))
        eng = SniperEngine()
        eng.start(base_cfg(a, b))
        win.schedule(0.30, "#3ddc97")
        pump(win.root, 3.0)
        eng.wait(3)
        s = eng.stats
        check("reason=success", s.get("reason") == StopReason.SUCCESS, str(s))
        check("两步都命中", len(s["steps"]) == 2 and all(x.ok for x in s["steps"]),
              str([(x.name, x.ok) for x in s["steps"]]))
        check("A 的注入次数 >0", s["steps"][0].clicks > 0, str(s["steps"][0].clicks))
        print(f"    实测：两步共 {s['elapsed'] * 1000:.0f}ms，"
              f"抓屏 {s['fps']:.0f} 帧/秒，点击 {len(win.clicks)} 次")
    finally:
        win.close()

    print("[引擎] 中止：stop() 后是 aborted 不是 failed")
    win = FakeWindow(180, 180, 300, 100, color="#3a4150")
    try:
        st = Step(name="永不变绿", region=win.region, mode="green",
                  threshold=0.9, action="click", click_point=list(win.center()),
                  timeout=10.0, stride=2, verify=False)
        eng = SniperEngine()
        eng.start(base_cfg(st))
        pump(win.root, 0.4)
        eng.stop()
        eng.wait(2)
        check("reason=aborted", eng.stats.get("reason") == StopReason.ABORTED,
              str(eng.stats.get("reason")))
        check("没点过", not win.clicks)
    finally:
        win.close()

    print("[引擎] 必填步骤失败 = 流程失败")
    win = FakeWindow(200, 200, 300, 100, color="#3a4150")
    try:
        st = Step(name="等不到", region=win.region, mode="green",
                  threshold=0.9, action="click", click_point=list(win.center()),
                  timeout=0.3, stride=2, verify=False, required=True)
        eng = SniperEngine()
        eng.start(base_cfg(st))
        eng.wait(4)
        check("reason=failed", eng.stats.get("reason") == StopReason.FAILED,
              str(eng.stats.get("reason")))
        check("超时后没点", not win.clicks)
    finally:
        win.close()

    print("[引擎] 连点刹车：按钮又变回灰就停手")
    win = FakeWindow(220, 220, 360, 110, color="#3a4150")
    try:
        a = Step(name="连点中", region=win.region, mode="green", threshold=0.05,
                 action="click", click_point=list(win.center()), clicks=2,
                 click_interval=0.004, settle=0.02, timeout=5.0,
                 stride=2, verify=False, spam=True)
        b = Step(name="永不出现", region=win.region, mode="color",
                 threshold=0.9, color=[255, 0, 255], action="key", keys="enter",
                 timeout=0.5, stride=2, verify=False, required=False)
        eng = SniperEngine()
        eng.start(base_cfg(a, b))
        win.schedule(0.20, "#3ddc97")
        win.schedule(0.55, "#3a4150")
        pump(win.root, 3.0)
        eng.wait(3)
        s = eng.stats
        check("A 被判定为完成而不是失败", s["steps"] and s["steps"][0].ok,
              str([(x.name, x.ok) for x in s["steps"]]))
        check("刹车后没点爆", 2 <= s["steps"][0].clicks <= 60,
              str(s["steps"][0].clicks))
        print(f"    实测：变灰后仍注入 {s['steps'][0].clicks} 次即停")
    finally:
        win.close()

    done("ENGINE_SEQ")


if __name__ == "__main__":
    main()
