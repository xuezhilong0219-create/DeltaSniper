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
    print(f"配置档案      : {len(rows)} 个  ({os.path.dirname(os.path.abspath(__file__))})")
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


def main() -> int:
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

    from dsniper.gui import main as gui_main
    gui_main()
    return 0


if __name__ == "__main__":
    sys.exit(main())
