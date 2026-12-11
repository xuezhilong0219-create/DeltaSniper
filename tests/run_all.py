# -*- coding: utf-8 -*-
"""跑全部测试。会弹出几个窗口，别在抢购/玩游戏时跑。

    python tests\run_all.py          # 全跑
    python tests\run_all.py vision   # 只跑名字含 vision 的
"""
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TESTS = [
    "test_config.py",
    "test_profiles.py",
    "test_validate.py",
    "test_packaging.py",
    "test_vision.py",
    "test_capture.py",
    "test_actions.py",
    "test_foreground.py",
    "test_ocr.py",
    "test_hotkeys.py",
    "test_recorder.py",
    "test_timing.py",
    "test_engine_sequence.py",
    "test_engine_limits.py",
    "test_engine_parallel.py",
    "test_engine_release.py",
    "test_gui_smoke.py",
    "test_wizard_smoke.py",
    "test_presets_ready.py",
    "test_launcher.py",
]

only = sys.argv[1].lower() if len(sys.argv) > 1 else ""
picked = [t for t in TESTS if not only or only in t.lower()]
fails = []
for name in picked:
    print("=" * 62)
    print("[跑]", name)
    try:
        r = subprocess.run([sys.executable, os.path.join(HERE, name)],
                           capture_output=True, text=True, timeout=240,
                           cwd=HERE)
    except subprocess.TimeoutExpired:
        print("   -> 超时（240s）")
        fails.append(name + "（超时）")
        continue
    out = (r.stdout or "") + (r.stderr or "")
    lines = out.strip().splitlines()
    for line in (lines if len(lines) <= 16 else lines[-16:]):
        print("  ", line)
    ok = r.returncode == 0 and "FAIL" not in out and "Traceback" not in out
    print("   ->", "通过" if ok else "失败")
    if not ok:
        fails.append(name)

print("=" * 62)
if fails:
    print(f"{len(fails)} 个失败：{', '.join(fails)}")
    sys.exit(1)
print(f"全部通过（{len(picked)} 个测试文件）")
sys.exit(0)
