# -*- coding: utf-8 -*-
"""录制器测试：键名转换、连点合并、打字合并、时序还原、生成步骤可跑。"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from _support import check, done

from dsniper import recorder as rec


def ev(kind, t, **kw):
    e = rec.Event(kind=kind, t=t)
    for k, v in kw.items():
        setattr(e, k, v)
    return e


def main():
    print("[录制] 键名转换")
    class FakeKey:
        def __init__(self, name=None, char=None):
            self.name = name
            self.char = char
    check("功能键 F5", rec.key_name(FakeKey(name="f5")) == "f5")
    check("修饰键 ctrl_l", rec.key_name(FakeKey(name="ctrl_l")) == "ctrl")
    check("回车", rec.key_name(FakeKey(name="enter")) == "enter")
    check("方向键 page_up", rec.key_name(FakeKey(name="page_up")) == "pageup")
    check("字符 a", rec.key_name(FakeKey(char="a")) == "a")

    print("[录制] 连点合并")
    clicks = [ev("click", 1.00, x=100, y=200, button="left"),
              ev("click", 1.05, x=101, y=200, button="left"),
              ev("click", 1.10, x=100, y=201, button="left")]
    steps = rec.build_steps(clicks)
    real = [s for s in steps if s.action == "click"]
    check("三次连点合成一步", len(real) == 1, f"{len(real)} 步")
    check("点击次数 = 3", real and real[0].clicks == 3,
          real[0].clicks if real else None)
    check("落点取第一次", real and real[0].click_point == [100, 200])

    print("[录制] 距离远不合并")
    far = [ev("click", 1.0, x=100, y=200), ev("click", 1.05, x=400, y=200)]
    check("离得远算两次",
          len([s for s in rec.build_steps(far) if s.action == "click"]) == 2)

    print("[录制] 间隔大不合并")
    slow = [ev("click", 1.0, x=100, y=200), ev("click", 2.0, x=100, y=200)]
    check("间隔 1s 算两次",
          len([s for s in rec.build_steps(slow) if s.action == "click"]) == 2)

    print("[录制] 打字合并成一段")
    typing = [ev("press", 1.0, key="h", text="h", mods=()),
              ev("press", 1.1, key="i", text="i", mods=()),
              ev("press", 1.2, key="i", text="i", mods=())]
    ts = [s for s in rec.build_steps(typing) if s.action == "text"]
    check("连续字符合成一步", len(ts) == 1, f"{len(ts)} 步")
    check("文本拼对", ts and ts[0].text == "hii", ts[0].text if ts else None)

    print("[录制] 组合键")
    combo = [ev("press", 1.0, key="v", text=None, mods=("ctrl",))]
    ks = [s for s in rec.build_steps(combo) if s.action == "key"]
    check("ctrl+v 组合", ks and ks[0].keys == "ctrl+v", ks[0].keys if ks else None)

    print("[录制] 时序还原为 settle")
    seq = [ev("click", 1.0, x=10, y=10), ev("click", 3.0, x=500, y=500)]
    st = rec.build_steps(seq)
    real = [s for s in st if s.action == "click"]
    check("第一步 settle≈2s", real and abs(real[0].settle - 2.0) < 0.05,
          real[0].settle if real else None)

    print("[录制] 生成步骤可被判定层接受")
    from dsniper import vision
    import numpy as np
    blank = np.zeros((8, 8, 3), np.uint8)
    for s in st:
        det = vision.make_detector(s)
        ok, _ = det.detect(blank)
        check(f"「{s.name[:14]}」立刻命中", ok)

    print("[录制] 空输入")
    check("空事件返回空", rec.build_steps([]) == [])
    check("摘要可读", "还没录到" in rec.describe([]))

    done("RECORDER")


if __name__ == "__main__":
    main()
