"""配置模型 + JSON 持久化（v2：通用视觉自动化）。

一个「配置档案（profile）」= 一串「步骤」。每步 = 盯住某块屏幕区域，
看到某个状态就执行某个动作（点击 / 按键 / 输入 / 滚轮 / 拖拽 / 提醒）。

v2 相比 v1 的扩展：
  * 动作不再只有左键连点：按键、输入文本、滚轮、拖拽、移动、纯等待、响铃提醒
  * 判定不再只有"绿色"：指定颜色、采样点、模板图片、画面变化、亮度
  * 抢购/办公两种节奏：顺序执行（sequence）与多目标并行监控（parallel）
  * 安全阀：演练模式、点击总数上限、最长运行时间、完成后再循环
  * 档案制：一份 JSON 一个场景，可导出/导入/复制，内置预设库

旧配置（v1 的 config.json）在载入时自动迁移：mode="color" → "green"，
其余字段一一对应，不会丢参数。
"""
from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass, field
from typing import Any

HOME_DIR = os.path.join(os.path.expanduser("~"), ".delta_sniper")
CONFIG_PATH = os.path.join(HOME_DIR, "config.json")   # 兼容 v1
PROFILE_DIR = os.path.join(HOME_DIR, "profiles")
TEMPLATE_DIR = os.path.join(HOME_DIR, "templates")
PRESET_DIR = os.path.join(HOME_DIR, "presets")   # 用户自己存的预设
VERSION = 2

MODES = ("green", "color", "point", "template", "diff", "bright", "text", "always")
ACTIONS = ("click", "double", "right", "key", "text", "scroll", "move",
           "drag", "wait", "alert", "none")

MODE_LABELS = {
    "green": "绿色亮块占比（按钮由灰变绿）",
    "color": "指定颜色占比（任意颜色按钮）",
    "point": "采样点颜色（只看一个小点）",
    "template": "模板图片（图标 / 文字 / 按钮样式）",
    "diff": "画面变化（弹窗出现了）",
    "bright": "整体亮度（闪白 / 变暗）",
    "text": "识别文字 / 数字（OCR）",
    "always": "立刻命中（回放 / 定时）",
}
ACTION_LABELS = {
    "click": "左键单击",
    "double": "左键双击",
    "right": "右键单击",
    "key": "发送按键",
    "text": "输入文本",
    "scroll": "滚轮滚动",
    "move": "移动鼠标",
    "drag": "按住拖拽",
    "wait": "只等待，不动鼠标",
    "alert": "响铃 + 日志提醒",
    "none": "仅监控，不做动作",
}
CATEGORIES = ("游戏", "办公", "通用", "监控")


def _int_list(value: Any, default: list[int]) -> list[int]:
    """把 JSON 里的坐标转成整数列表；坏数据整段回落到默认值。

    手改过的配置文件里出现 "a"、null、嵌套数组都不该让整个程序起不来，
    所以这里宁可丢掉这一项，也不 raise。
    """
    try:
        out = [int(v) for v in value]
    except (TypeError, ValueError):
        return list(default)
    if default:
        out = (out + list(default))[:len(default)]
    return out


@dataclass
class Step:
    """一个自动化步骤。"""


    name: str = "新步骤"
    enabled: bool = True
    required: bool = True
    note: str = ""

    # ------------------------------ 观察（什么时候动手）
    region: list[int] = field(default_factory=lambda: [2000, 1180, 480, 180])
    mode: str = "green"              # green / color / point / template / diff / bright
    threshold: float = 0.05          # 占比 / 相似度 / 亮度
    invert: bool = False             # 判定取反（找"消失""变灰"）
    stride: int = 2                  # 判定跳采样步长（2 = 提速 4 倍，几乎无损）

    # 绿色模式
    min_g: int = 90
    diff_r: int = 25
    diff_b: int = 12
    # 颜色 / 采样点模式
    color: list[int] = field(default_factory=lambda: [60, 220, 120])   # RGB
    tol: int = 32
    point: list[int] = field(default_factory=list)    # 区域内相对坐标，空 = 中心
    # 模板 / 画面变化模式
    template: str = ""
    reference: str = ""
    # 文字识别模式
    text_pattern: str = ""           # 要匹配的文字 / 正则 / 数值条件
    ocr_lang: str = ""               # 空 = 自动（优先中文）

    # ------------------------------ 动作（动手做什么）
    action: str = "click"
    click_point: list[int] = field(default_factory=list)   # 空 = 区域中心
    drag_to: list[int] = field(default_factory=list)       # 拖拽终点
    button: str = "left"
    clicks: int = 3
    click_interval: float = 0.005
    keys: str = "enter"              # "enter" / "ctrl+v" / "enter,space"
    text: str = ""
    scroll: int = -3                 # 负数向下，正数向上

    # ------------------------------ 时序
    settle: float = 0.05             # 动作后等待，再进下一步
    timeout: float = 300.0           # 本步最长守候（秒），0 = 不限
    verify: bool = True              # 动作后再抓一帧，确认状态真的变了
    max_retries: int = 6             # 校验没过时补做几次

    # ------------------------------ 抢购 / 监控节奏
    spam: bool = False               # 命中后持续动手，同时盯下一步（一键连过两屏）
    pre_click: bool = False          # 守候期间就按节奏一直动手（应对"不换颜色"的按钮）
    pre_click_interval: float = 0.05
    cooldown: float = 0.0            # 命中后的冷却，避免狂点
    repeat: int = 1                  # 并行监控模式下"命中几次算完成"，0 = 一直盯

    # ------------------------------------------------------------------
    def rect(self) -> tuple[int, int, int, int]:
        r = list(self.region) + [0, 0, 0, 0]
        return (int(r[0]), int(r[1]), max(1, int(r[2])), max(1, int(r[3])))

    def center(self) -> tuple[int, int]:
        x, y, w, h = self.rect()
        return x + w // 2, y + h // 2

    def point_xy(self) -> tuple[int, int]:
        if len(self.click_point) >= 2:
            return int(self.click_point[0]), int(self.click_point[1])
        return self.center()

    # 旧名字，兼容 v1 代码/测试
    def point_pos(self) -> tuple[int, int]:
        return self.point_xy()

    def sample_xy(self) -> tuple[int, int]:
        x, y, w, h = self.rect()
        if len(self.point) >= 2:
            return x + int(self.point[0]), y + int(self.point[1])
        return x + w // 2, y + h // 2

    def color_rgb(self) -> tuple[int, int, int]:
        c = list(self.color) + [0, 0, 0]
        return int(c[0]), int(c[1]), int(c[2])

    def action_label(self) -> str:
        return ACTION_LABELS.get(self.action, self.action)

    def mode_label(self) -> str:
        return MODE_LABELS.get(self.mode, self.mode)

    def summary(self) -> str:
        """一行给人看：动作 + 目标。"""
        a = self.action
        if a in ("click", "double", "right", "move"):
            x, y = self.point_xy()
            return f"{self.action_label()} @({x},{y})"
        if a == "drag":
            x, y = self.point_xy()
            d = list(self.drag_to) + [0, 0]
            return f"拖拽 ({x},{y}) → ({d[0]},{d[1]})"
        if a == "key":
            return f"按键 {self.keys}"
        if a == "text":
            t = (self.text or "")[:16]
            return f"输入「{t}」"
        if a == "scroll":
            return f"滚轮 {self.scroll:+d}"
        if a == "wait":
            return f"等待 {self.settle:g}s"
        if a == "alert":
            return "响铃提醒"
        return "仅监控"


@dataclass
class Config:
    name: str = "未命名场景"
    category: str = "通用"
    description: str = ""
    steps: list[Step] = field(default_factory=list)

    # 运行方式
    run_mode: str = "sequence"        # sequence=按顺序抢 / parallel=多目标并行监控
    poll_interval: float = 0.0        # 每轮额外 sleep，0 = 全速
    confirm_clicks: int = 0           # 流程走完后再补几刀
    auto_locate: bool = True          # 开始前自动找目标色块
    loop: bool = False                # 完成后重新开始（办公定时监控）
    loop_interval: float = 2.0

    # 安全
    dry_run: bool = False             # 演练：只判定不点击
    max_clicks: int = 600             # 单轮点击上限
    max_runtime: float = 0.0          # 单轮最长运行秒数，0 = 不限
    require_foreground: bool = True   # 只在前台是目标程序时才动手
    window_keyword: str = ""          # 前台标题需含其一（逗号分隔，空 = 不限）
    process_keyword: str = ""         # 前台进程名需含其一（逗号分隔，空 = 不限）
    start_at: str = ""                # 定时开抢：HH:MM(:SS)，空 = 立即
    capture_mode: str = "auto"        # auto / screen / window（窗口直抓快 18 倍）
    target_title: str = ""            # 目标窗口标题（模糊匹配，空 = 用前台窗口）

    # 快捷键
    hotkey_start: str = "F9"
    hotkey_stop: str = "F8"
    hotkey_panic: str = "F12"
    hotkey_record: str = "F10"

    log_limit: int = 600

    # ------------------------------------------------------------------
    @staticmethod
    def blank(name: str = "未命名场景") -> "Config":
        return Config(name=name, steps=[])

    @staticmethod
    def default() -> "Config":
        """通用示例：等一块 400×120 的区域出现绿色按钮，然后点它。"""
        return Config(name="通用示例", category="通用",
                      description="等区域变绿后点一下。先用「框选区域」「屏幕取点」标定。",
                      steps=[Step(name="① 等按钮变绿 → 点击",
                                  region=[0, 0, 400, 120], mode="green",
                                  threshold=0.05, click_point=[200, 60],
                                  clicks=2, settle=0.06, timeout=0, spam=False)])

    # ------------------------------------------------------------------
    _GLOBAL_KEYS = (
        "name", "category", "description", "run_mode", "poll_interval",
        "confirm_clicks", "auto_locate", "loop", "loop_interval", "dry_run",
        "max_clicks", "max_runtime", "require_foreground", "window_keyword",
        "process_keyword", "capture_mode", "target_title", "start_at",
        "hotkey_start", "hotkey_stop",
        "hotkey_panic", "hotkey_record", "log_limit",
    )

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {"version": VERSION,
                             "steps": [asdict(s) for s in self.steps]}
        for k in self._GLOBAL_KEYS:
            d[k] = getattr(self, k)
        return d

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Config":
        data = data or {}
        old = int(data.get("version", 1) or 1) < 2
        steps = []
        for raw in data.get("steps", []):
            known = {k: v for k, v in raw.items() if k in Step.__dataclass_fields__}
            # v1 的 "color" 是"绿色占比"，v2 的 "color" 是"指定颜色"，必须转换
            if old and known.get("mode") == "color":
                known["mode"] = "green"
            if known.get("mode") not in MODES:
                known["mode"] = "green"
            if known.get("action") not in ACTIONS:
                known["action"] = "click"
            known["region"] = _int_list(known.get("region"), [0, 0, 100, 100])
            known["click_point"] = _int_list(known.get("click_point"), [])
            known["drag_to"] = _int_list(known.get("drag_to"), [])
            known["point"] = _int_list(known.get("point"), [])
            known["color"] = _int_list(known.get("color"), [60, 220, 120])
            steps.append(Step(**known))
        cfg = cls(steps=steps)
        for k in cls._GLOBAL_KEYS:
            if k in data and k not in ("name", "category", "description"):
                setattr(cfg, k, data[k])
        cfg.name = str(data.get("name") or cfg.name)
        cfg.category = str(data.get("category") or cfg.category)
        cfg.description = str(data.get("description") or "")
        return cfg

    # ------------------------------------------------------------------
    def save(self, path: str | None = None) -> str:
        path = path or os.path.join(PROFILE_DIR, safe_filename(self.name) + ".json")
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, ensure_ascii=False, indent=2)
        return path

    @classmethod
    def load(cls, path: str | None = None) -> "Config":
        path = path or CONFIG_PATH
        try:
            with open(path, "r", encoding="utf-8") as f:
                return cls.from_dict(json.load(f))
        except Exception:
            return cls.default()

    def copy(self) -> "Config":
        import copy as _copy
        return _copy.deepcopy(self)


def safe_filename(name: str) -> str:
    """把用户输入的档案名变成 Windows 能用的文件名。

    非法字符换成下划线，连续的空白/下划线合并成一个，去掉首尾的点和空格
    （Windows 不允许文件名以点或空格结尾），超长截断，空名兜底。
    """
    bad = '<>:"/\\|?*\n\r\t'
    out = "".join("_" if c in bad else c for c in (name or "")).strip(" .")
    while "__" in out:
        out = out.replace("__", "_")
    out = out.strip(" ._") or "profile"
    while out[-1:] in (".", " "):
        out = out[:-1]
    return out[:60]


def active_steps(cfg: Config) -> list[Step]:
    return [s for s in cfg.steps if s.enabled]


def now_stamp() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def ensure_dirs() -> None:
    for d in (HOME_DIR, PROFILE_DIR, TEMPLATE_DIR, PRESET_DIR):
        try:
            os.makedirs(d, exist_ok=True)
        except Exception:
            pass
