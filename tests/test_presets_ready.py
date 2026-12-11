# -*- coding: utf-8 -*-
"""开箱可用性：每个内置预设都得能直接开跑（体检无 error），
向导首屏必须覆盖全部预设，顶栏模式按钮能来回切，急停会松开按住的键。"""
from _support import check, done

from dsniper import gui, inputs, presets
from dsniper.config import validate


def main():
    gui.messagebox.askyesno = lambda *a, **k: True
    gui.messagebox.showinfo = lambda *a, **k: None
    gui.messagebox.showerror = lambda *a, **k: None

    print("[开箱] 每个内置预设都能直接开跑")
    bad = []
    for p in presets.PRESETS:
        cfg = p.build()
        errs = [i for i in validate(cfg) if i.level == "error"]
        if errs:
            bad.append(f"{p.key}: {errs[0].message}")
    check(f"{len(presets.PRESETS)} 个预设都无硬性错误", not bad, str(bad))

    print("[开箱] 每个内置预设都有步骤且至少一步启用")
    bad2 = []
    for p in presets.PRESETS:
        cfg = p.build()
        if not cfg.steps:
            bad2.append(p.key + ":无步骤")
        elif not any(s.enabled for s in cfg.steps):
            bad2.append(p.key + ":全停用")
    check("预设都有可跑步骤", not bad2, str(bad2))

    print("[开箱] 向导首屏覆盖全部预设")
    keys = [row[0] for row in gui.App.WIZARD_SCENES]
    missing = [p.key for p in presets.PRESETS if p.key not in keys]
    check("向导场景数 >= 预设数", len(keys) >= len(presets.PRESETS),
          f"{len(keys)} vs {len(presets.PRESETS)}")
    check("没有预设漏在向导外", not missing, str(missing))
    dup = [k for k in keys if keys.count(k) > 1]
    check("向导场景不重复", not dup, str(dup))
    check("每个场景都有分组", all(len(row) == 4 and row[3] for row in gui.App.WIZARD_SCENES))

    app = gui.App()
    app.withdraw()
    app.update()

    print("[开箱] 顶栏模式按钮")
    check("有模式切换按钮", hasattr(app, "btn_mode"))
    app.show_wizard()
    app.update()
    check("向导模式下按钮显示「高级模式」", "高级" in app.btn_mode.cget("text"),
          app.btn_mode.cget("text"))
    app._toggle_mode()
    app.update()
    check("点了之后回到高级视图", bool(app.expert_view.winfo_manager()))
    check("高级模式下按钮显示「新手向导」", "向导" in app.btn_mode.cget("text"),
          app.btn_mode.cget("text"))
    app._toggle_mode()
    app.update()
    check("再点一次回到向导", bool(app.wizard_view.winfo_manager()))

    print("[开箱] 向导首页渲染不崩且带滚动")
    app._wiz_render_home()
    app.update()
    kids = app.wiz_body.winfo_children()
    check("首页有内容", len(kids) >= 2, str(len(kids)))

    print("[开箱] 急停会松开按住的键")
    calls = []
    orig = inputs.release_all
    inputs.release_all = lambda: calls.append(1)
    try:
        app.panic()
        app.update()
    finally:
        inputs.release_all = orig
    check("急停调用了 release_all", len(calls) == 1, str(calls))

    print("[开箱] 向导完成步带闭环提示")
    app._wizard_pick_scene("green_click")
    app.update()
    steps = app._wiz_steps()
    app._wiz_step = steps.index(4)
    app._wiz_render_steps()
    app.update()
    check("完成步渲染成功", len(app._wiz_step_body.winfo_children()) > 0)

    app.destroy()
    print("[开箱] 内置预设与实现一致")
    idle = presets.build("idle_click")
    check("挂机连点用 always（不再靠亮度伪造）",
          idle.steps[0].mode == "always", idle.steps[0].mode)
    p = presets.get("office_confirm")
    check("办公确认文案不写模板匹配", "模板" not in (p.summary or ""), p.summary)

    done("PRESETS_READY")


if __name__ == "__main__":
    main()
