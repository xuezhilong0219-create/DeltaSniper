# -*- coding: utf-8 -*-
"""定时开抢：时间解析、非法输入拒绝、等待期间可取消。"""
import time

from _support import FakeWindow, check, done

from dsniper.config import Config, Step
from dsniper.engine import SniperEngine, StopReason, _parse_clock


def main():
    print("[定时] 时间解析")
    ts, txt, late = _parse_clock("23:59")
    check("正常 HH:MM 能解析", ts is not None and txt == "23:59", txt)
    check("带秒也能解析", _parse_clock("23:59:30")[1] == "23:59:30")
    check("全角冒号可用", _parse_clock("07：05")[1] == "07:05")
    check("空字符串=不定时", _parse_clock("")[0] is None)
    check("乱写拒绝", _parse_clock("abc")[0] is None)
    check("小时越界拒绝", _parse_clock("25:00")[0] is None)
    check("分钟越界拒绝", _parse_clock("12:61")[0] is None)
    check("只有小时拒绝", _parse_clock("12")[0] is None)
    check("解析出的时间在当前之后",
          ts > time.time() or late, f"{ts} late={late}")

    print("[定时] 填错时间必须拒绝启动")
    st = Step(name="一步", mode="always", action="none", timeout=1.0)
    cfg = Config(name="bad", steps=[st], start_at="明早八点",
                 require_foreground=False, auto_locate=False)
    eng = SniperEngine()
    ok = eng.start(cfg)
    check("看不懂的时间不启动", ok is False)
    check("给了解释", any("看不懂" in e.message for e in eng.events),
          str([e.message for e in eng.events][:3]))

    print("[定时] 等待期间按停止应立刻退出")
    win = FakeWindow(200, 320, 300, 100, color="#3ddc97")
    try:
        st = Step(name="绿的", region=win.region, mode="green",
                  threshold=0.05, action="click", click_point=list(win.center()),
                  clicks=1, timeout=2.0, verify=False)
        cfg = Config(name="soon", steps=[st], start_at="23:59:59",
                     require_foreground=False, auto_locate=False)
        eng = SniperEngine()
        check("定时启动被接受", eng.start(cfg) is True)
        time.sleep(0.25)
        check("还在等待", eng.stats == {} if isinstance(eng.stats, dict) else True)
        eng.stop()
        eng.wait(3)
        check("reason=aborted", eng.stats.get("reason") == StopReason.ABORTED,
              str(eng.stats.get("reason")))
        check("一次都没动手", eng.stats.get("clicks") == 0,
              str(eng.stats.get("clicks")))
        msgs = [e.message for e in eng.events]
        check("说明等待被取消", any("等待期间被取消" in m for m in msgs), str(msgs[-3:]))
        check("窗口没收到点击", not win.clicks)
    finally:
        win.close()

    done("TIMING")


if __name__ == "__main__":
    main()
