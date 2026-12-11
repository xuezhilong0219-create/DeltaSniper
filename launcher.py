"""双击「启动.bat」时先做一遍体检，再打开界面。

为什么需要这一层：.bat 里只要出现中文，换个控制台代码页就会乱码，
甚至被 cmd 当成命令执行（本项目真实踩过的坑）。所以 .bat 只负责
调用本文件，所有中文提示、缺库安装、崩溃报告都由 Python 侧给出。
"""
from __future__ import annotations

import importlib
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

# 必需依赖以 dsniper/deps.py 为唯一出处，这里只取 (模块名, pip 包名)。
# 可选依赖（winsdk / pynput）缺了不影响启动，由界面自己在功能处提示。
try:
    from dsniper.deps import REQUIRED as _DEPS_REQUIRED

    REQUIRED = tuple((mod, pkg) for mod, pkg, _desc in _DEPS_REQUIRED)
except Exception:  # 极早期导入失败（比如工作目录不对）时的兜底
    REQUIRED = (
        ("numpy", "numpy"),
        ("cv2", "opencv-python"),
        ("PIL", "Pillow"),
    )

MANUAL = (
    "python -m pip install -r requirements.txt",
    "（要看完整报错：在本目录打开命令行执行 python launcher.py --console）",
)


def missing_packages() -> list[str]:
    out = []
    for module, package in REQUIRED:
        try:
            importlib.import_module(module)
        except Exception:
            out.append(package)
    return out


def _say(title: str, text: str, error: bool = True) -> None:
    """弹窗；弹不出来（无显示环境）就打印到控制台。"""
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        show = messagebox.showerror if error else messagebox.showinfo
        show(title, text)
        root.destroy()
    except Exception:
        print(f"[{title}] {text}")


def _python_console() -> str:
    """pip 需要真正的 python.exe：pythonw.exe 没有标准输出，装了也看不见。"""
    exe = sys.executable or "python.exe"
    if os.path.basename(exe).lower().startswith("pythonw"):
        alt = os.path.join(os.path.dirname(exe), "python.exe")
        if os.path.exists(alt):
            return alt
    return exe


def install_missing(packages: list[str]) -> bool:
    """在单独的可见窗口里跑 pip，装完返回是否真的装上了。"""
    exe = _python_console()
    cmd = [exe, "-m", "pip", "install", "-r", os.path.join(HERE, "requirements.txt")]
    flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0)
    try:
        proc = subprocess.Popen(cmd, cwd=HERE, creationflags=flags)
    except Exception:
        proc = subprocess.Popen(
            [exe, "-m", "pip", "install", *packages], cwd=HERE, creationflags=flags
        )
    proc.wait()
    return not missing_packages()


def main() -> int:
    console = "--console" in sys.argv[1:]

    missing = missing_packages()
    if missing:
        names = "、".join(missing)
        if console:
            print(f"缺少必需的库：{names}，开始安装……")
        elif not _ask_install(names):
            return 2
        if not install_missing(missing):
            _say(
                "还差几个库没装上",
                "自动安装没有成功（多半是网络不通）。\n\n"
                "请在项目目录里手动执行：\n    " + MANUAL[0] + "\n\n" + MANUAL[1],
            )
            return 3
        if not console:
            _say("装好了", "必需的库已经装好，马上打开界面。", error=False)

    try:
        import main as entry
    except ImportError as exc:  # 依赖仍在缺失
        _say(
            "启动失败",
            f"缺少模块：{exc}\n\n请执行：\n    " + MANUAL[0] + "\n\n" + MANUAL[1],
        )
        return 3

    entry.main()
    return 0


def _ask_install(names: str) -> bool:
    try:
        import tkinter as tk
        from tkinter import messagebox

        root = tk.Tk()
        root.withdraw()
        ok = messagebox.askyesno(
            "第一次运行，需要装几个库",
            f"还缺：{names}\n\n"
            "现在自动安装吗？（只装这一次，之后双击就直接打开界面）\n"
            "安装窗口会弹出来，看到进度条走完就好。",
        )
        root.destroy()
        return bool(ok)
    except Exception:
        return True


if __name__ == "__main__":
    sys.exit(main())
