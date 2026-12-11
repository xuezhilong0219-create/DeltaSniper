# -*- coding: utf-8 -*-
"""配置模型：默认值、序列化往返、v1 迁移、落盘。"""
import os

from _support import TMP, check, done

from dsniper.config import (ACTIONS, MODE_LABELS, MODES, Config, Step,
                            active_steps, safe_filename)


def main():
    print("[配置] 步骤默认值")
    s = Step(name="x", region=[10, 20, 30, 40])
    check("默认判定=green", s.mode == "green", s.mode)
    check("默认动作=click", s.action == "click", s.action)
    check("rect", s.rect() == (10, 20, 30, 40), str(s.rect()))
    check("center", s.center() == (25, 40), str(s.center()))
    check("point_xy 回落到中心", s.point_xy() == (25, 40), str(s.point_xy()))
    s.click_point = [100, 200]
    check("point_xy 用配置点", s.point_xy() == (100, 200))
    check("sample_xy 回落中心", s.sample_xy() == (25, 40))
    check("color_rgb", s.color_rgb() == (60, 220, 120), str(s.color_rgb()))
    check("region 非法值被夹住", Step(region=[0, 0, 0, -5]).rect()[2:] == (1, 1))

    print("[配置] 全局默认与序列化")
    cfg = Config.default()
    check("default 有步骤", len(cfg.steps) == 1)
    d = cfg.to_dict()
    check("to_dict 版本=2", d["version"] == 2)
    check("to_dict 含全部全局键", all(k in d for k in Config._GLOBAL_KEYS))
    cfg2 = Config.from_dict(d)
    check("往返 steps", len(cfg2.steps) == len(cfg.steps))
    check("往返 name", cfg2.name == cfg.name)
    check("往返 require_foreground", cfg2.require_foreground is True)
    check("往返 dry_run 为 False", cfg2.dry_run is False)

    print("[配置] v1 迁移")
    v1 = {"version": 1, "steps": [{"name": "旧步骤", "mode": "color",
                                   "threshold": 0.2, "region": [1, 2, 3, 4],
                                   "click_point": [5, 6], "clicks": 2}],
          "confirm_clicks": 2}
    m = Config.from_dict(v1)
    check("mode color→green", m.steps[0].mode == "green", m.steps[0].mode)
    check("旧字段保留", m.steps[0].threshold == 0.2 and m.steps[0].clicks == 2)
    check("旧全局字段保留", m.confirm_clicks == 2)

    print("[配置] 非法值兜底")
    bad = Config.from_dict({"steps": [{"mode": "不存在的模式",
                                      "action": "飞起来",
                                      "region": ["a", "b"]}]})
    check("未知 mode→green", bad.steps[0].mode == "green")
    check("未知 action→click", bad.steps[0].action == "click")
    check("modes/actions 常量齐全", len(MODES) == len(MODE_LABELS) and
          len(ACTIONS) == 11, f"{len(MODES)} 种判定 / {len(ACTIONS)} 种动作")

    print("[配置] 落盘与读回")
    p = os.path.join(TMP, "roundtrip.json")
    cfg.name = "测试场景"
    cfg.dry_run = True
    cfg.max_clicks = 42
    path = cfg.save(p)
    check("保存返回路径", os.path.exists(path))
    back = Config.load(path)
    check("name 读回", back.name == "测试场景")
    check("dry_run 读回", back.dry_run is True)
    check("max_clicks 读回", back.max_clicks == 42)
    check("step 字段读回", back.steps[0].click_point == cfg.steps[0].click_point)

    print("[配置] 启用过滤 / 文件名安全")
    c = Config(steps=[Step(name="a", enabled=True), Step(name="b", enabled=False),
                      Step(name="c", enabled=True)])
    check("active_steps 只取启用的", [s.name for s in active_steps(c)] == ["a", "c"])
    check("文件名去非法字符", safe_filename('a/b:c*?"<>|') == "a_b_c",
          safe_filename('a/b:c*?"<>|'))
    check("空名兜底", safe_filename("   ") != "")
    print("[配置] 坏档案不静默降级")
    import tempfile
    from dsniper.config import ConfigCorrupt
    bad = os.path.join(tempfile.mkdtemp(), "bad.json")
    with open(bad, "w", encoding="utf-8") as f:
        f.write('{"name": "坏的", "steps": [')
    try:
        Config.load(bad)
        check("坏档案必须抛 ConfigCorrupt", False, "却静默返回了默认配置")
    except ConfigCorrupt as exc:
        check("坏档案抛 ConfigCorrupt", True)
        check("原文件已备份", bool(exc.backup) and os.path.exists(exc.backup),
              exc.backup)
        check("原文件已被移走", not os.path.exists(bad))

    done("CONFIG")


if __name__ == "__main__":
    main()
