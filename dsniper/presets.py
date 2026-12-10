"""内置预设：开箱即用的场景模板。

用户第一次打开软件时，"从预设新建"里列的就是这些。每个预设都会把
「判定方式 / 动作 / 时序」配到能直接跑的程度，用户只需要补一次坐标
（框选区域 + 屏幕取点），或者用「自动定位」让程序自己找。
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Callable

from .config import PRESET_DIR, Config, Step, safe_filename


@dataclass
class Preset:
    key: str
    name: str
    category: str
    summary: str
    build: Callable[[], Config]

    @property
    def user(self) -> bool:
        """用户自己存的预设（可以删除），内置的不能删。"""
        return self.key.startswith("user:")


def _delta_buy() -> Config:
    return Config(
        name="三角洲 · 皮肤抢购", category="游戏",
        description="盯住市场里「购买」按钮：由灰变绿立刻连点，"
                    "并在同一帧里把弹窗中的金额按钮也点掉。",
        steps=[
            Step(name="① 等「购买」变绿 → 连点",
                 region=[1940, 1188, 460, 108], mode="green", threshold=0.05,
                 stride=2, click_point=[2163, 1235], clicks=3,
                 click_interval=0.004, settle=0.06, timeout=0, verify=True,
                 max_retries=8, spam=True),
            Step(name="② 弹窗「金额」→ 成交",
                 region=[1440, 870, 400, 120], mode="green", threshold=0.05,
                 stride=2, click_point=[1627, 930], clicks=3,
                 click_interval=0.004, settle=0.08, timeout=4.0,
                 required=False, verify=False, max_retries=4),
        ])


def _delta_multi() -> Config:
    return Config(
        name="三角洲 · 多件同时抢", category="游戏",
        description="把多个商品各自框成一步，并行监控，谁先解锁就先抢谁。"
                    "适合一次挂多个皮肤/多个刷新点的场合。",
        run_mode="parallel",
        steps=[
            Step(name="目标 A", region=[300, 400, 400, 120], mode="green",
                 threshold=0.05, clicks=3, click_interval=0.004, timeout=0,
                 cooldown=0.2, repeat=1),
            Step(name="目标 B", region=[300, 700, 400, 120], mode="green",
                 threshold=0.05, clicks=3, click_interval=0.004, timeout=0,
                 cooldown=0.2, repeat=1),
        ])


def _green_click() -> Config:
    return Config(
        name="通用 · 变绿就点", category="通用",
        description="最基础的模板：区域里出现绿色按钮就点它。"
                    "游戏里的确认、软件里的「可用」按钮都适用。",
        steps=[Step(name="① 等变绿 → 点击", region=[0, 0, 400, 120],
                    mode="green", threshold=0.05, clicks=2, settle=0.05,
                    timeout=0)])


def _color_click() -> Config:
    return Config(
        name="通用 · 指定颜色就点", category="通用",
        description="按钮不是绿色（蓝色高亮 / 黄色可点 / 红色警告）时用这个："
                    "先「取色」拿到按钮颜色，再框选区域。",
        steps=[Step(name="① 等目标颜色 → 点击", region=[0, 0, 400, 120],
                    mode="color", color=[70, 140, 255], tol=28,
                    threshold=0.15, clicks=2, settle=0.05, timeout=0)])


def _office_confirm() -> Config:
    return Config(
        name="办公 · 弹窗自动确认", category="办公",
        description="盯住弹窗里那个「确定 / 是 / 保存」按钮：按钮一亮（默认按 Windows "
                    "蓝色高亮按钮配色）就点它。适合批量导出、批量打印、升级弹窗。"
                    "按钮不是蓝色时，点「取色」重新取一次颜色即可。",
        require_foreground=False, window_keyword="",
        steps=[
            Step(name="① 弹窗按钮亮起 → 点确定",
                 region=[660, 480, 600, 240], mode="color", color=[0, 103, 192],
                 tol=48, threshold=0.10, stride=2, action="click", clicks=1,
                 settle=0.2, timeout=0, verify=False, max_retries=4,
                 note="把区域框到弹窗里那个按钮上；按钮不是蓝色就点「取色」重新取，"
                      "或把判定换成「找图」再截一张按钮小图。"),
        ])


def _office_key() -> Config:
    return Config(
        name="办公 · 回车一路确认", category="办公",
        description="画面一出现变化就按一次回车，对付一连串「是/下一步/确定」对话框。",
        require_foreground=False,
        steps=[Step(name="① 画面变化 → 回车", region=[0, 0, 900, 500],
                    mode="diff", threshold=0.02, invert=False, action="key",
                    keys="enter", settle=0.3, timeout=0, verify=False,
                    clicks=0, repeat=0)])


def _monitor_alert() -> Config:
    return Config(
        name="监控 · 出现就提醒", category="监控",
        description="只盯不动手：区域出现指定颜色/模板时响铃 + 记日志。"
                    "适合盯库存、盯排队、盯报表跑完。",
        run_mode="parallel", require_foreground=False, loop=False,
        steps=[
            Step(name="① 盯提示", region=[0, 0, 500, 200], mode="color",
                 color=[60, 220, 120], tol=40, threshold=0.05,
                 action="alert", settle=0.5, timeout=0, repeat=0),
        ])


def _idle_click() -> Config:
    return Config(
        name="游戏 · 挂机连点", category="游戏",
        description="不判定、纯定时连点：用于挂机点技能/收菜。"
                    "把动作设成点击，超时设 0，重复设 0 就会一直点下去。",
        steps=[Step(name="① 定时连点", region=[0, 0, 100, 100], mode="bright",
                    threshold=0.99, invert=True, action="click",
                    clicks=1, click_interval=0.05, settle=0.05, timeout=0,
                    verify=False, spam=False, repeat=0,
                    note="把「点击坐标」设到技能/按钮上，开始后就会一直点。")])


def _price_alert() -> Config:
    return Config(
        name="监控 · 数字到线就提醒", category="监控",
        description="盯住屏幕上一小块数字（价格 / 库存 / 倒计时），到线就响铃。"
                    "写「<5」= 小于 5 提醒，「>=1000」= 大于等于 1000 提醒，"
                    "写「1280」= 等于 1280，写「无货」= 出现这两个字。",
        run_mode="parallel", require_foreground=False,
        steps=[
            Step(name="① 盯价格/库存", region=[0, 0, 260, 70], mode="text",
                 text_pattern="<5", ocr_lang="", threshold=0.0,
                 action="alert", settle=0.8, timeout=0, repeat=0, verify=False,
                 note="把区域框到数字上（越紧越准），要用英文数字就选「语言=英文」。"),
        ])


def _recorded_flow() -> Config:
    return Config(
        name="通用 · 按顺序点一遍（录制回放）", category="通用",
        description="不判断画面，按时间顺序执行一遍动作——「录制回放」生成的步骤就是这种。"
                    "下面的等待秒数就是动作之间的间隔，按需改。",
        require_foreground=False,
        steps=[
            Step(name="① 开始后先等 1 秒", region=[0, 0, 8, 8], mode="always",
                 threshold=0.0, stride=8, action="wait", settle=1.0,
                 timeout=0, verify=False, required=False, repeat=1),
            Step(name="② 点第一处", region=[0, 0, 8, 8], mode="always",
                 threshold=0.0, stride=8, action="click", clicks=1,
                 settle=0.5, timeout=0, verify=False, required=False, repeat=1,
                 note="把「点击坐标」改成你要点的位置；要多个动作就再复制一步。"),
            Step(name="③ 输入文字", region=[0, 0, 8, 8], mode="always",
                 threshold=0.0, stride=8, action="text", text="",
                 settle=0.3, timeout=0, verify=False, required=False, repeat=1),
        ])


PRESETS: list[Preset] = [
    Preset("delta_buy", "三角洲 · 皮肤抢购", "游戏",
           "两步连点：购买变绿 → 点购买 → 弹窗金额自动点掉", _delta_buy),
    Preset("delta_multi", "三角洲 · 多件同时抢", "游戏",
           "多个目标并行监控，谁先解锁抢谁", _delta_multi),
    Preset("green_click", "通用 · 变绿就点", "通用",
           "区域出现绿色按钮就点一下", _green_click),
    Preset("color_click", "通用 · 指定颜色就点", "通用",
           "蓝色/黄色/红色按钮也能认", _color_click),
    Preset("office_confirm", "办公 · 弹窗自动确认", "办公",
           "模板匹配「确定」按钮，弹窗一出现就点", _office_confirm),
    Preset("office_key", "办公 · 回车一路确认", "办公",
           "画面变化就按回车，连过一串对话框", _office_key),
    Preset("monitor_alert", "监控 · 出现就提醒", "监控",
           "盯库存/排队/报表，出现就响铃", _monitor_alert),
    Preset("idle_click", "游戏 · 挂机连点", "游戏",
           "不判定，纯定时连点", _idle_click),
    Preset("price_alert", "监控 · 数字到线就提醒", "监控",
           "识别价格/库存/倒计时，到阈值响铃", _price_alert),
    Preset("recorded_flow", "通用 · 按顺序点一遍（录制回放）", "通用",
           "不判断画面，按时间轴执行动作", _recorded_flow),
]


def _dir(directory: str | None = None) -> str:
    return directory or PRESET_DIR


def _load_user_file(path: str) -> Config:
    """用户预设文件有两种写法：{preset:1,...,config:{...}} 或裸 Config。"""
    with open(path, "r", encoding="utf-8") as f:
        raw = json.load(f)
    if isinstance(raw, dict) and isinstance(raw.get("config"), dict):
        return Config.from_dict(raw["config"])
    return Config.load(path)


def user_presets(directory: str | None = None) -> list[Preset]:
    """读出用户自己存的预设（%USERPROFILE%\\.delta_sniper\\presets）。"""
    out: list[Preset] = []
    d = _dir(directory)
    try:
        names = sorted(os.listdir(d))
    except OSError:
        return out
    for fn in names:
        if not fn.lower().endswith(".json"):
            continue
        path = os.path.join(d, fn)
        stem = os.path.splitext(fn)[0]
        try:
            with open(path, "r", encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            continue
        if not isinstance(raw, dict):
            continue
        if isinstance(raw.get("config"), dict):
            data, meta = raw["config"], raw
        else:
            data, meta = raw, {}
        try:
            cfg = Config.from_dict(data)
        except Exception:
            continue
        name = (meta.get("name") or cfg.name or stem).strip() or stem
        cat = (meta.get("category") or cfg.category or "通用").strip() or "通用"
        summ = (meta.get("summary") or cfg.description or "我的预设").strip()
        out.append(Preset("user:" + stem, name, cat, summ,
                          (lambda p=path: _load_user_file(p))))
    return out


def all_presets(directory: str | None = None) -> list[Preset]:
    """内置 + 用户预设。用户预设排在后面，界面里带 ★ 标记。"""
    rows = list(PRESETS)
    keys = {r.key for r in rows}
    names = {r.name.casefold() for r in rows}
    for r in user_presets(directory):
        if r.key in keys or r.name.casefold() in names:
            continue
        rows.append(r)
    return rows


def is_user(key: str) -> bool:
    return (key or "").startswith("user:")


def save_user(cfg: Config, name: str, directory: str | None = None) -> str:
    """把一份配置存成「我的预设」，返回它的 key。重名会抛 ValueError。"""
    name = (name or "").strip()
    if not name:
        raise ValueError("预设名不能为空")
    if name.casefold() in {r.name.casefold() for r in all_presets(directory)}:
        raise ValueError(f"已经有一个叫「{name}」的预设了")
    d = _dir(directory)
    os.makedirs(d, exist_ok=True)
    stem = safe_filename(name)
    path = os.path.join(d, stem + ".json")
    n = 2
    while os.path.exists(path):
        path = os.path.join(d, f"{stem} {n}.json")
        stem = f"{stem} {n}"
        n += 1
    data = cfg.copy()
    data.name = name
    payload = {
        "preset": 1,
        "name": name,
        "category": data.category or "通用",
        "summary": (data.description or "").strip()[:200],
        "config": data.to_dict(),
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return "user:" + stem


def delete_user(key: str, directory: str | None = None) -> bool:
    """删掉一个用户预设。内置预设永远返回 False。"""
    if not is_user(key):
        return False
    stem = key[5:]
    if not stem or os.path.basename(stem) != stem:
        return False
    path = os.path.join(_dir(directory), stem + ".json")
    try:
        os.remove(path)
        return True
    except OSError:
        return False


def get(key: str, directory: str | None = None) -> Preset | None:
    for p in PRESETS:
        if p.key == key:
            return p
    for p in user_presets(directory):
        if p.key == key:
            return p
    return None


def build(key: str, directory: str | None = None) -> Config | None:
    p = get(key, directory)
    return p.build() if p else None
