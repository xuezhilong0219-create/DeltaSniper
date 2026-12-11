"""DeltaSniper 启动入口。

    python main.py                     打开界面（第一次用先看「使用说明」页）
    python main.py --list              列出所有档案与预设
    python main.py --run 三角洲抢购     不开界面，直接按档案跑（Ctrl+C 停）
    python main.py --preset green_click --run
    python main.py --doctor            环境自检：DPI / 前台 / 抓屏与判定耗时
"""
from __future__ import annotations

import argparse
import os
import sys
import time


# ---------------------------------------------------------------------- 自检
def doctor() -> int:
    from dsniper import profiles, winapi, vision
    from dsniper.config import PROFILE_DIR
    from dsniper.capture import Grabber
    from dsniper.config import Config
    from dsniper.engine import SniperEngine

    mode = winapi.enable_dpi_awareness()
    winapi.enable_high_res_timer()
    sw, sh = winapi.screen_size()
    vx, vy, vw, vh = winapi.virtual_screen()
    print("── 环境 ─────────────────────────────────────────")
    print(f"DPI 感知      : {mode}")
    print(f"屏幕          : {sw}×{sh}    虚拟桌面 {vw}×{vh} @ ({vx},{vy})")
    print("高精度定时器  : 已开启")
    ok, title, proc = SniperEngine.foreground_state(Config())
    print(f"前台窗口      : {title or '（无）'}")
    print(f"前台进程      : {proc or '（未知）'}")

    rows = profiles.list_profiles()
    print(f"配置档案      : {len(rows)} 个  ({PROFILE_DIR})")
    for r in rows[:6]:
        print(f"   · {r['name']}　{r['steps']} 步　{r['category']}")
    if not rows:
        print("   （空：启动界面会自动生成）")

    print()
    print("── 依赖 ─────────────────────────────────────────")
    from dsniper import deps
    for s in deps.status():
        if s["ok"]:
            flag = "✓ 就绪"
        elif s["kind"] == "必需":
            flag = "✗ 缺失（必需）"
        else:
            flag = "· 缺失（可选）"
        print(f"{s['kind']} {s['package']:<18} {flag}  {s['desc']}")

    print()
    print("── 计时 ─────────────────────────────────────────")
    cfg = Config.default()
    for i, s in enumerate(cfg.steps[:2]):
        r = s.rect()
        with Grabber(r) as g:
            n = 120
            t0 = time.perf_counter()
            for _ in range(n):
                img = g.grab()
            t1 = time.perf_counter()
            for _ in range(n):
                vision.green_ratio(img)
            t2 = time.perf_counter()
            bright = vision.brightness(img)
        grab_ms = (t1 - t0) / n * 1000
        judge_us = (t2 - t1) / n * 1e6
        print(f"步骤{i + 1} 区域{r}  抓屏 {grab_ms:.2f}ms/帧  "
              f"判定 {judge_us:.0f}us/帧  亮度 {bright:.0f}")
        if bright < 1:
            print("   ⚠ 区域全黑：独占全屏抓不到，把游戏改成「无边框窗口」")
    print("提示：6ms 是本机 165Hz 的一个刷新周期，不是拷贝慢——抓得更快也不会更早看到变化。")

    print()
    print("── 动作 ─────────────────────────────────────────")
    cx, cy = winapi.screen_size()[0] // 2, winapi.screen_size()[1] // 2
    from dsniper import inputs
    t0 = time.perf_counter()
    inputs.move_to(cx, cy)
    print(f"光标移动      : {(time.perf_counter() - t0) * 1e3:.2f}ms → {inputs.cursor_pos()}")
    print(f"光标可达      : {inputs.cursor_ok(cx, cy)}")
    return 0


# ---------------------------------------------------------------------- 列表
def show_list() -> int:
    from dsniper import presets, profiles
    print("档案：")
    for r in profiles.list_profiles():
        print(f"  {r['name']:<20} {r['steps']} 步  [{r['category']}]  {r['path']}")
    if not profiles.list_profiles():
        print("  （空）")
    print("\n预设：")
    for p in presets.all_presets():
        star = "★ " if p.user else "  "
        print(f"  {p.key:<16} {star}{p.name:<16} [{p.category}]  {p.summary[:40]}")
    return 0


# ---------------------------------------------------------------------- 运行
def _resolve_profile(name: str):
    from dsniper import presets, profiles
    if os.path.exists(name):
        return profiles.load(name)
    key = name.strip()
    if presets.get(key):
        return presets.build(key)
    for r in profiles.list_profiles():
        if r["name"] == key or os.path.splitext(os.path.basename(r["path"]))[0] == key:
            return profiles.load(r["path"])
    return None


def run_headless(name: str | None, dry: bool) -> int:
    from dsniper.engine import SniperEngine, StopReason

    cfg = _resolve_profile(name) if name else None
    if cfg is None:
        print(f"找不到档案或预设「{name}」。可用 --list 查看现有档案与预设。")
        return 2
    # 启动前体检：硬性问题直接拒绝启动并写明怎么改
    from dsniper.config import validate
    errors = [i for i in validate(cfg) if i.level == "error"]
    if errors:
        for i in errors:
            where = "全局" if i.step < 0 else f"步骤 {i.step + 1}"
            print(f"[错误] {where}：{i.message}（{i.hint}）")
        return 2
    if dry:
        cfg.dry_run = True

    def printer(ev):
        print(f"[{ev.level:5}] {ev.message}")

    eng = SniperEngine(log=printer)
    eng.start(cfg)
    try:
        while eng.running:
            time.sleep(0.15)
    except KeyboardInterrupt:
        eng.stop()
        eng.wait(2.0)
    print(f"\n结果：{eng.reason}　注入 {eng.ops} 次")
    return 0 if eng.reason == StopReason.SUCCESS else 1


def _report(exc_type, exc, tb, kind: str = "程序崩溃") -> str:
    """把未捕获异常写进崩溃日志，并尽量弹窗告诉用户 —— pythonw 没有控制台，
    否则双击启动失败时用户只会看到窗口一闪而过。"""
    import traceback

    from dsniper.logger import LOG_DIR, get_logger

    text = "".join(traceback.format_exception(exc_type, exc, tb))
    path = ""
    try:
        os.makedirs(LOG_DIR, exist_ok=True)
        path = os.path.join(LOG_DIR, "crash-" + time.strftime("%Y%m%d-%H%M%S") + ".log")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"[{kind}] {time.strftime('%Y-%m-%d %H:%M:%S')}\n\n")
            f.write(text)
    except Exception:
        path = ""
    try:
        get_logger().write("ERROR", kind + "：" + str(exc))
    except Exception:
        pass
    last = (text.strip().splitlines() or ["（无信息）"])[-1]
    try:
        import tkinter as tk
        from tkinter import messagebox
        win = tk.Tk()
        win.withdraw()
        messagebox.showerror(
            "DeltaSniper 出错了",
            f"{kind}：\n\n{last}\n\n"
            f"完整信息已写入：\n{path or LOG_DIR}\n\n"
            "把这个文件发给作者，就能定位问题。",
        )
        win.destroy()
    except Exception:
        pass
    return path


def _install_crash_guard() -> None:
    def hook(exc_type, exc, tb):
        _report(exc_type, exc, tb)

    sys.excepthook = hook
    try:
        import threading

        def thook(args):
            if args.exc_type is SystemExit:
                return
            _report(args.exc_type, args.exc_value, args.exc_traceback, "后台线程出错")

        threading.excepthook = thook
    except Exception:
        pass


def _friendly_import_error(exc) -> int:
    """缺库时不要甩 traceback：告诉用户双击「启动.bat」会自动装。"""
    from dsniper import deps

    missing = [s for s in deps.status() if s["kind"] == "必需" and not s["ok"]]
    print("启动失败：缺少必需的库 —— " + (", ".join(s["package"] for s in missing) or str(exc)))
    print("双击「启动.bat」会自动帮你安装；也可以手动执行：")
    print("    python -m pip install -r requirements.txt")
    _report(type(exc), exc, exc.__traceback__, "缺少必需的库")
    return 3


def main() -> int:
    _install_crash_guard()
    ap = argparse.ArgumentParser(prog="DeltaSniper")
    ap.add_argument("--run", nargs="?", const="", metavar="档案",
                    help="不开界面直接跑（可跟档案名或预设 key）")
    ap.add_argument("--preset", metavar="KEY", help="直接跑某个预设")
    ap.add_argument("--dry", action="store_true", help="配合 --run：演练，不真点")
    ap.add_argument("--doctor", action="store_true", help="环境自检")
    ap.add_argument("--list", action="store_true", help="列出档案与预设")
    args = ap.parse_args()

    if args.doctor:
        return doctor()
    if args.list:
        return show_list()
    if args.preset:
        return run_headless(args.preset, args.dry)
    if args.run is not None:
        return run_headless(args.run or None, args.dry)

    try:
        from dsniper.gui import main as gui_main
        gui_main()
    except ImportError as exc:
        return _friendly_import_error(exc)
    return 0


if __name__ == "__main__":
    sys.exit(main())
