"""启动链路回归：.bat 必须纯 ASCII + CRLF，否则换代码页就会闪退。

历史事故：启动.bat 存成 UTF-8 + LF，里面写了中文注释，cmd 解析时把
中文行切碎当命令执行（'quirements.txt' is not recognized），依赖检查误判，
pythonw 根本没起来，用户只看到窗口一闪而过。
"""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import launcher  # noqa: E402

BATS = ["启动.bat"]


def test_bats_are_ascii_and_crlf() -> None:
    for name in BATS:
        path = os.path.join(HERE, name)
        assert os.path.exists(path), f"缺少 {name}"
        raw = open(path, "rb").read()
        assert b"\r\n" in raw, f"{name} 没有 CRLF 换行"
        lone = raw.replace(b"\r\n", b"").count(b"\n")
        assert lone == 0, f"{name} 里有 {lone} 个裸 LF（cmd 会解析错）"
        bad = [(i, b) for i, b in enumerate(raw) if b > 127]
        assert not bad, f"{name} 含非 ASCII 字节（第 {bad[0][0]} 字节是 {bad[0][1]}）"


def test_bat_starts_launcher() -> None:
    text = open(os.path.join(HERE, "启动.bat"), encoding="ascii").read()
    assert "launcher.py" in text
    assert "pythonw.exe" in text
    assert "pause" in text, "找不到 Python 时要停住窗口，不能一闪而过"
    # 调试入口从第二个 .bat 收进 Python 参数：能力没丢，文件少一个
    src = open(os.path.join(HERE, "launcher.py"), encoding="utf-8").read()
    assert "--console" in src, "launcher.py 必须保留 --console 调试入口"


def test_launcher_matches_deps_required() -> None:
    """启动检查必须和 deps.py 的「必需」清单完全一致，不能各写一份。"""
    from dsniper import deps

    expect = tuple((mod, pkg) for mod, pkg, _d in deps.REQUIRED)
    assert launcher.REQUIRED == expect, f"launcher.REQUIRED={launcher.REQUIRED} 与 deps.REQUIRED={expect} 不一致"


def test_requirements_lists_every_required() -> None:
    from dsniper import deps

    text = open(os.path.join(HERE, "requirements.txt"), encoding="utf-8").read().lower()
    for _mod, pkg, _d in deps.REQUIRED:
        assert pkg.lower() in text, f"requirements.txt 缺少必需的 {pkg}"


def test_deps_present_in_this_env() -> None:
    assert launcher.missing_packages() == [], "测试环境本身应该已装齐依赖"


def test_console_python_prefers_python_exe() -> None:
    exe = launcher._python_console()
    assert os.path.basename(exe).lower() == "python.exe", f"pip 要用 python.exe，拿到 {exe}"


def test_crash_report_writes_log_and_never_raises() -> None:
    """pythonw 没有控制台：启动崩溃必须落盘 + 弹窗，而不是静默退出。"""
    import sys as _sys
    import tkinter.messagebox as mb

    import main as entry

    shown = []
    original = mb.showerror
    mb.showerror = lambda *a, **k: shown.append(a)
    try:
        try:
            raise RuntimeError("boom-for-test")
        except RuntimeError:
            path = entry._report(*_sys.exc_info(), "测试崩溃")
    finally:
        mb.showerror = original

    assert path and os.path.exists(path), "崩溃日志没有落盘"
    try:
        text = open(path, encoding="utf-8").read()
        assert "boom-for-test" in text
        assert "测试崩溃" in text
        assert shown, "没有弹窗告诉用户"
    finally:
        os.remove(path)


if __name__ == "__main__":
    test_bats_are_ascii_and_crlf()
    test_bat_starts_launcher()
    test_launcher_matches_deps_required()
    test_requirements_lists_every_required()
    test_deps_present_in_this_env()
    test_console_python_prefers_python_exe()
    test_crash_report_writes_log_and_never_raises()
    print("LAUNCHER_OK")
