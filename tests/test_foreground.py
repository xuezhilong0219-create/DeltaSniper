# -*- coding: utf-8 -*-
"""前台识别：只有前台是对的程序才允许动手。"""
from _support import check, done

from dsniper import winapi
from dsniper.config import Config
from dsniper.engine import SniperEngine

ORIG = (winapi.foreground_hwnd, winapi.window_title, winapi.process_name)


def fake(title="", proc=""):
    winapi.foreground_hwnd = staticmethod(lambda: 1234)
    winapi.window_title = staticmethod(lambda hwnd: title)
    winapi.process_name = staticmethod(lambda hwnd: proc)


def main():
    print("[前台] 标题关键词")
    fake("三角洲行动")
    check("命中单一关键词", SniperEngine.foreground_state(
        Config(window_keyword="三角洲"))[0] is True)
    fake("Delta Force")
    check("逗号分隔多关键词任一命中", SniperEngine.foreground_state(
        Config(window_keyword="三角洲,Delta Force"))[0] is True)
    check("不相关标题被拦", SniperEngine.foreground_state(
        Config(window_keyword="三角洲"))[0] is False)
    fake("记事本")
    check("关键词为空 = 不限", SniperEngine.foreground_state(
        Config(window_keyword=""))[0] is True)
    check("关闭前台校验时一律放行", SniperEngine.foreground_state(
        Config(window_keyword="三角洲", require_foreground=False))[0] is True)

    print("[前台] 进程名与自身窗口")
    fake("随便什么标题", "deltaforce.exe")
    check("进程名命中", SniperEngine.foreground_state(
        Config(process_keyword="deltaforce"))[0] is True)
    fake("DeltaSniper — 通用视觉自动化")
    check("自己的窗口永远不下手", SniperEngine.foreground_state(
        Config(window_keyword="DeltaSniper"))[0] is False)
    fake("Delta Force 窗口", "deltaforce.exe")
    ok, title, proc = SniperEngine.foreground_state(Config())
    check("返回值带标题和进程", title == "Delta Force 窗口" and "deltaforce" in proc,
          f"{title} / {proc}")

    winapi.foreground_hwnd, winapi.window_title, winapi.process_name = ORIG

    print("[前台] 目标窗口不处理消息时也不能阻塞")
    from _support import FakeWindow
    import threading
    import time
    win = FakeWindow(100, 500, 320, 90, color="#3a4150")
    try:
        win.root.title("测试窗口ABC")
        win.root.update()
        out = {}

        def worker():
            t = time.time()
            out["ok"] = SniperEngine.foreground_state(
                Config(window_keyword="测试窗口ABC"))[0]
            out["dt"] = time.time() - t

        th = threading.Thread(target=worker, daemon=True)
        th.start()
        time.sleep(0.6)          # 主线程故意不刷消息循环，模拟界面忙/卡帧
        th.join(2.0)
        check("查询在 0.5s 内返回", not th.is_alive() and out.get("dt", 9) < 0.5,
              f"{out.get('dt', -1) * 1000:.0f}ms")
    finally:
        win.close()

    done("FOREGROUND")


if __name__ == "__main__":
    main()
