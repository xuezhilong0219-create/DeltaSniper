# -*- coding: utf-8 -*-
"""动作层：每种动作调对了 API、演练模式一条注入都不发。

做法：把 dsniper.inputs 里的注入函数换成记录器，跑完再还原。
"""
from _support import check, done

from dsniper import actions, inputs
from dsniper.config import Config, Step

CALLS = []


def _rec(name, ret=None):
    def fn(*a, **kw):
        CALLS.append((name, a, kw))
        return ret
    return fn


def install():
    """装上记录器，返回值模仿真实实现（点击次数 / 字符数 / 成功与否）。"""
    CALLS.clear()
    inputs.click_at = _rec("click_at", None)
    inputs.click_at = (lambda x, y, n=1, *a, **k:
                       (CALLS.append(("click_at", (x, y, n) + a, k)), n)[1])
    inputs.double_click = _rec("double_click", None)
    inputs.send_combo = _rec("send_combo", True)
    inputs.send_text = (lambda text, *a, **k:
                        (CALLS.append(("send_text", (text,) + a, k)),
                         len(text or ""))[1])
    inputs.scroll = _rec("scroll", None)
    inputs.drag = _rec("drag", None)
    inputs.move_to = _rec("move_to", None)


def main():
    install()
    cfg = Config(dry_run=False)
    step = Step(action="click", clicks=4, click_interval=0.004)

    print("[动作] 点击类")
    n = actions.perform(step, 100, 200, cfg=cfg)
    check("click 返回注入次数", n == 4, str(n))
    check("click_at 只调一次", len(CALLS) == 1, str(CALLS))
    check("click_at 参数", CALLS[0][1][:3] == (100, 200, 4), str(CALLS[0][1]))
    check("click_at 传了间隔", CALLS[0][1][3] == 0.004, str(CALLS[0][1]))
    CALLS.clear()
    actions.perform(step, 1, 2, times=1, cfg=cfg)
    check("times 覆写次数", CALLS[0][1][2] == 1, str(CALLS[0][1]))

    CALLS.clear()
    check("double 返回 1", actions.perform(Step(action="double"), 5, 6, cfg=cfg) == 1)
    check("double_click 被调用", CALLS and CALLS[0][0] == "double_click")
    CALLS.clear()
    check("right 返回点击次数", actions.perform(Step(action="right", clicks=2),
                                          5, 6, cfg=cfg) == 2)
    check("right 走左键同函数且 button=right",
          CALLS[0][0] == "click_at" and CALLS[0][1][-1] == "right", str(CALLS[0][1]))
    CALLS.clear()
    check("move 返回 1", actions.perform(Step(action="move"), 7, 8, cfg=cfg) == 1)
    check("move_to 被调用", CALLS[0][0] == "move_to")

    print("[动作] 输入类")
    CALLS.clear()
    check("key 成功返回次数", actions.perform(Step(action="key", keys="ctrl+v",
                                                 clicks=2), 0, 0, cfg=cfg) == 2)
    check("send_combo 收到按键", CALLS[0][0] == "send_combo" and CALLS[0][1][0] == "ctrl+v")
    CALLS.clear()
    check("text 返回字符数", actions.perform(Step(action="text", text="你好abcd"),
                                         0, 0, cfg=cfg) == 6)
    check("send_text 收到文本", CALLS[0][1][0] == "你好abcd")
    CALLS.clear()
    check("scroll 返回滚动量", actions.perform(Step(action="scroll", scroll=-3),
                                           10, 10, cfg=cfg) == 3)
    check("scroll 传了坐标", CALLS[0][1][:2] == (10, 10), str(CALLS[0][1]))
    CALLS.clear()
    check("drag 返回 1", actions.perform(Step(action="drag", drag_to=[300, 400]),
                                     1, 2, cfg=cfg) == 1)
    check("drag 起点终点", CALLS[0][1] == (1, 2, 300, 400), str(CALLS[0][1]))

    print("[动作] 无注入类")
    CALLS.clear()
    check("wait 不注入", actions.perform(Step(action="wait"), 0, 0, cfg=cfg) == 0)
    check("none 不注入", actions.perform(Step(action="none"), 0, 0, cfg=cfg) == 0)
    check("两者都没调 API", not CALLS, str(CALLS))
    check("alert 返回 1", actions.perform(Step(action="alert"), 0, 0,
                                        cfg=Config(dry_run=True)) == 1)

    print("[动作] 演练模式")
    CALLS.clear()
    dry = Config(dry_run=True)
    check("dry click 报应点次数", actions.perform(step, 9, 9, cfg=dry) == 4)
    check("dry key 报次数", actions.perform(Step(action="key", clicks=3),
                                          0, 0, cfg=dry) == 3)
    check("dry text 报字符数", actions.perform(Step(action="text", text="abc"),
                                            0, 0, cfg=dry) == 3)
    check("dry 下一条注入都没发", not CALLS, str(CALLS))

    print("[动作] 发送失败时返回 0")
    install()
    inputs.send_combo = lambda *a, **k: False
    check("send_combo False → 0", actions.perform(Step(action="key", keys="x"),
                                               0, 0, cfg=cfg) == 0)

    print("[动作] 描述文案")
    s = Step(action="click", clicks=3)
    check("describe_dry 点击含次数", "×3" in actions.describe_dry(s, 1, 2))
    check("describe_dry 文本截断",
          "abc" in actions.describe_dry(Step(action="text", text="abcdef"), 0, 0))
    check("cost_note 每种动作都有话", all(actions.cost_note(a) for a in
                                         ("click", "double", "right", "key", "text",
                                          "scroll", "move", "drag", "wait", "alert")))
    check("is_click_like", actions.is_click_like("click") and
          not actions.is_click_like("key"))
    print("[动作] 注入失败要留原因")
    from dsniper import inputs as _inputs
    from dsniper.config import Config as _Config
    orig = _inputs.click_at
    try:
        def boom(*a, **kw):
            raise PermissionError("denied")
        _inputs.click_at = boom
        n = actions.perform(Step(action="click", clicks=1), 10, 20, 1, _Config())
        check("注入异常返回 0", n == 0, n)
        check("注入异常写了 last_error", "PermissionError" in actions.last_error,
              actions.last_error)
    finally:
        _inputs.click_at = orig
    check("拖拽算点击类", actions.is_click_like("drag"))

    done("ACTIONS")


if __name__ == "__main__":
    main()
