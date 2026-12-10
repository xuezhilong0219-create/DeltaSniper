"""依赖探测：给界面和命令行一个统一的「环境是否就绪」结论。

必需包缺失时程序无法判定；可选包缺失时只关闭对应功能（OCR / 录制），
其余判定与动作照常工作。
"""
from __future__ import annotations

REQUIRED = [
    ("numpy", "numpy", "数值计算"),
    ("cv2", "opencv-python", "图像判定"),
    ("PIL", "Pillow", "图片处理"),
]

OPTIONAL = [
    ("winsdk", "winsdk", "OCR 识字判定（缺了识字不可用，其余判定不受影响）"),
    ("pynput", "pynput", "录制回放（缺了不能录操作，其余功能不受影响）"),
]


def _probe(module: str) -> bool:
    try:
        __import__(module)
        return True
    except Exception:
        return False


def status() -> list[dict]:
    out: list[dict] = []
    for mod, pkg, desc in REQUIRED:
        ok = _probe(mod)
        out.append({"module": mod, "package": pkg, "kind": "必需", "ok": ok,
                    "desc": desc, "install": f"pip install {pkg}"})
    for mod, pkg, desc in OPTIONAL:
        ok = _probe(mod)
        out.append({"module": mod, "package": pkg, "kind": "可选", "ok": ok,
                    "desc": desc, "install": f"pip install {pkg}"})
    return out


def missing_required() -> list[dict]:
    return [s for s in status() if s["kind"] == "必需" and not s["ok"]]


def missing_optional() -> list[dict]:
    return [s for s in status() if s["kind"] == "可选" and not s["ok"]]


def summary() -> str:
    """一行人话：给启动日志 / 界面状态用。"""
    miss_opt = missing_optional()
    if missing_required():
        return "缺少必需组件，请先按 requirements.txt 安装依赖"
    if miss_opt:
        names = "、".join(s["package"] for s in miss_opt)
        return f"可选组件缺失（{names}）：相关功能不可用，其余正常"
    return "依赖齐全"
