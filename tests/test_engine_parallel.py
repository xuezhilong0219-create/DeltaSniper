# -*- coding: utf-8 -*-
"""并行监控：多个区域各盯各的，谁命中谁动手。"""
import time

from _support import FakeWindow, check, check_click, done, note_input_state, pump

from dsniper.config import Config, Step
from dsniper.engine import SniperEngine, StopReason


def wait_engine(win, eng, seconds):
    end = time.time() + seconds
    while eng.running and time.time() < end:
        pump(win.root, 0.05)
    pump(win.root, 0.15)


def main():
    note_input_state()
    print("[并行] 两个目标各自命中一次")
    w1 = FakeWindow(140, 380, 320, 90, color="#3a4150")
    w2 = FakeWindow(520, 380, 320, 90, color="#3a4150")
    try:
        s1 = Step(name="目标A", region=w1.region, mode="green", threshold=0.05,
                  action="click", click_point=list(w1.center()), clicks=1,
                  timeout=0, verify=False, repeat=1, stride=2)
        s2 = Step(name="目标B", region=w2.region, mode="green", threshold=0.05,
                  action="click", click_point=list(w2.center()), clicks=1,
                  timeout=0, verify=False, repeat=1, stride=2)
        cfg = Config(name="par", steps=[s1, s2], run_mode="parallel",
                     auto_locate=False, require_foreground=False)
        eng = SniperEngine()
        eng.start(cfg)
        w1.schedule(0.20, "#3ddc97")
        w2.schedule(0.45, "#3ddc97")
        # 一边跑一边刷两个窗口的事件循环
        end = time.time() + 5
        while eng.running and time.time() < end:
            pump(w1.root, 0.03)
            pump(w2.root, 0.03)
        pump(w1.root, 0.1)
        pump(w2.root, 0.1)
        s = eng.stats
        check("reason=success", s.get("reason") == StopReason.SUCCESS,
              str(s.get("reason")))
        check("两个步骤都命中", len(s["steps"]) == 2 and all(x.ok for x in s["steps"]),
              str([(x.name, x.ok) for x in s["steps"]]))
        check_click("A 窗口收到点击", len(w1.clicks) >= 1, str(len(w1.clicks)))
        check_click("B 窗口收到点击", len(w2.clicks) >= 1, str(len(w2.clicks)))
        check("两线程各自抓屏", all(x.grabbed > 0 for x in s["steps"]),
              str([x.grabbed for x in s["steps"]]))
        print(f"    实测：并行完成 {s['elapsed'] * 1000:.0f}ms，"
              f"抓屏 {s['fps']:.0f} 帧/秒")
    finally:
        w1.close()
        w2.close()

    print("[并行] 常驻监控：不设完成条件时就一直盯，手动停止是 aborted")
    w = FakeWindow(300, 400, 260, 80, color="#3a4150")
    try:
        s = Step(name="常驻", region=w.region, mode="green", threshold=0.05,
                 action="alert", timeout=0, verify=False, repeat=0, stride=2)
        cfg = Config(name="par2", steps=[s], run_mode="parallel",
                     auto_locate=False, require_foreground=False)
        eng = SniperEngine()
        eng.start(cfg)
        pump(w.root, 0.5)
        check("0.5s 后仍在跑", eng.running)
        eng.stop()
        wait_engine(w, eng, 3)
        check("reason=aborted", eng.stats.get("reason") == StopReason.ABORTED,
              str(eng.stats.get("reason")))
    finally:
        w.close()

    done("ENGINE_PAR")


if __name__ == "__main__":
    main()
