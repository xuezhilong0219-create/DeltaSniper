"""动作层：判定命中之后，到底对电脑做什么。

和 engine 分开的原因：
  * engine 只管"什么时候动手"，动作的组合（连点几次、按什么键、拖到哪）
    在这里集中，加新动作类型不用动状态机。
  * 演练（dry-run）在这里统一拦下，保证一条注入都不会发出去。

速度：一次 click 约 20~60us，一次按键约 15us；真正的开销是 hold（6ms，
等游戏采到"按下"这一帧）。
"""
from __future__ import annotations

from . import inputs


# 上一次 perform 没做成的原因（注入异常 / 参数不合法），给界面显示用。
last_error = ""


def is_click_like(action: str) -> bool:
    return action in ("click", "double", "right", "move", "drag")


def cost_note(action: str) -> str:
    """给界面写提示用的一句话。"""
    return {
        "click": "左键点击目标点，clicks 次连发",
        "double": "左键双击（系统双击间隔内两次）",
        "right": "右键点击目标点",
        "key": "发送按键组合，如 enter / ctrl+v / alt+F4",
        "text": "用 Unicode 直接输入文本，中文也能打",
        "scroll": "在目标点滚动滚轮（负数向下）",
        "move": "只把光标移过去，不点击",
        "drag": "从目标点按住拖到 drag_to",
        "wait": "只等 settle 秒，不做任何输入",
        "alert": "响铃 + 日志提醒（监控场景）",
        "none": "什么都不做，只记录命中",
    }.get(action, "")


def target_point(step) -> tuple[int, int]:
    """动作落点：模板命中时用命中位置，否则用配置的点击点 / 区域中心。"""
    return step.point_xy()


def perform(step, x: int, y: int, times: int | None = None,
            cfg=None) -> int:
    """执行一次动作，返回"注入了几次"（点击次数 / 按键次数 / 字符数）。

    times=None 时用 step.clicks；连点模式里 engine 会传 1。
    dry_run 由 cfg 决定：开了就只返回应做的次数，不真发。
    """
    act = step.action
    n = max(1, int(step.clicks if times is None else times))
    dry = bool(getattr(cfg, "dry_run", False))

    if act in ("none", "wait"):
        return 0
    if act == "alert":
        if not dry:
            try:
                import winsound
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            except Exception:
                pass
        return 1
    if dry:
        # 演练：把"本来要做什么"告诉调用方，一个字节都不发
        return n if act != "text" else len(step.text or "")

    try:
        if act == "click":
            return inputs.click_at(x, y, n, step.click_interval, step.button)
        if act == "double":
            inputs.double_click(x, y, step.button)
            return 1
        if act == "right":
            return inputs.click_at(x, y, n, step.click_interval, "right")
        if act == "move":
            inputs.move_to(x, y)
            return 1
        if act == "key":
            return n if inputs.send_combo(step.keys) else 0
        if act == "text":
            return inputs.send_text(step.text)
        if act == "scroll":
            inputs.scroll(x, y, step.scroll)
            return abs(int(step.scroll))
        if act == "drag":
            d = list(step.drag_to) + [x, y]
            inputs.drag(x, y, int(d[0]), int(d[1]))
            return 1
    except Exception as exc:  # 权限不足 / UIPI / 窗口不接受输入
        global last_error
        last_error = f"{type(exc).__name__}: {exc}"
        return 0
    last_error = ""
    return 0


def describe_dry(step, x: int, y: int, n: int | None = None) -> str:
    """演练时写进日志的人话。"""
    act = step.action
    n = step.clicks if n is None else n
    if act in ("click", "right", "double"):
        return f"本该{step.action_label()} ({x},{y}) ×{1 if act == 'double' else n}"
    if act == "key":
        return f"本该按键 {step.keys}"
    if act == "text":
        return f"本该输入「{(step.text or '')[:24]}」"
    if act == "scroll":
        return f"本该在 ({x},{y}) 滚动 {step.scroll:+d}"
    if act == "drag":
        d = list(step.drag_to) + [x, y]
        return f"本该拖拽 ({x},{y}) → ({d[0]},{d[1]})"
    if act == "move":
        return f"本该移动光标到 ({x},{y})"
    if act == "alert":
        return "本该响铃提醒"
    if act == "wait":
        return "本该等待"
    return "本该什么都不做"
