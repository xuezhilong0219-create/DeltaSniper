# -*- coding: utf-8 -*-
"""向导冒烟：首页 → 选场景 → 分步导航 → 切回高级模式，全程不崩。"""
from _support import check, done

from dsniper import gui
from dsniper.config import validate


def main():
    gui.messagebox.askyesno = lambda *a, **k: True
    gui.messagebox.showinfo = lambda *a, **k: None
    gui.messagebox.showerror = lambda *a, **k: None
    app = gui.App()
    app.withdraw()
    app.update()

    print("[向导] 首屏进入向导视图")
    app.show_wizard()
    app.update()
    check("向导视图可见", bool(app.wizard_view.winfo_manager()))
    check("高级视图已收起", not bool(app.expert_view.winfo_manager()))

    print("[向导] 选「变绿就点」场景")
    app._wizard_pick_scene("green_click")
    app.update()
    check("场景预设已载入", app.cfg.steps and app.cfg.steps[0].mode == "green")
    check("从第 1 步开始", app._wiz_step == 0)
    check("分步页已渲染", len(app.wiz_body.winfo_children()) > 0)

    print("[向导] 逐步推进到完成")
    steps = app._wiz_steps()
    check("点击类场景 5 步", len(steps) == 5, str(steps))
    for _ in range(len(steps) - 1):
        app._wiz_next()
        app.update()
    check("到达完成步", app._wiz_step == len(steps) - 1)

    print("[向导] 不同场景步数不同")
    app._wizard_pick_scene("recorded_flow")
    app.update()
    check("录制场景 2 步", len(app._wiz_steps()) == 2, str(app._wiz_steps()))
    app._wizard_pick_scene("monitor_alert")
    app.update()
    check("提醒场景无落点步", len(app._wiz_steps()) == 4, str(app._wiz_steps()))

    print("[向导] 切回高级模式")
    app.show_expert()
    app.update()
    check("高级视图可见", bool(app.expert_view.winfo_manager()))
    check("向导视图已收起", not bool(app.wizard_view.winfo_manager()))

    print("[向导] 当前配置能通过体检")
    issues = validate(app.cfg)
    errors = [i for i in issues if i.level == "error"]
    check("无硬性错误", not errors, str([i.message for i in errors]))

    app.destroy()
    done("WIZARD_SMOKE")


if __name__ == "__main__":
    main()
