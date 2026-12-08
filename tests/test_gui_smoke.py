# -*- coding: utf-8 -*-
"""界面冒烟：预设、六种判定、十一种动作、增删复制移动、保存、启停。

不依赖真实游戏：启动引擎时用演练模式 + 不可能命中的阈值。
"""
import os
import shutil
import time

from _support import TMP, check, done

from dsniper import gui, presets
from dsniper.config import (ACTION_LABELS, Config, MODE_LABELS)

SAVE = os.path.join(TMP, "gui_saved.json")


def main():
    gui.messagebox.askyesno = lambda *a, **k: True
    gui.messagebox.showinfo = lambda *a, **k: None
    app = gui.App()
    app.withdraw()
    app.update()

    print("[界面] 预设全部载入")
    bad = []
    for p in presets.PRESETS:
        cfg = p.build()
        app._install_cfg(cfg)
        app.update()
        if len(app.cfg.steps) != len(cfg.steps):
            bad.append(p.key + ":steps")
        if app.cfg.name != cfg.name:
            bad.append(p.key + ":name")
        for s in app.cfg.steps:
            if s.mode not in MODE_LABELS or s.action not in ACTION_LABELS:
                bad.append(p.key + ":enum")
    check(f"{len(presets.PRESETS)} 个预设都能进界面", not bad, str(bad))

    print("[界面] 判定方式切换")
    app._install_cfg(Config.default())
    app._select_row(0)
    app.update()
    bad = []
    for key, label in MODE_LABELS.items():
        app.v_mode.set(label)
        app._on_mode_change()
        app.update()
        attr = {"text": "f_ocr", "always": "f_always"}.get(key, "f_" + key)
        frame = getattr(app, attr, None)
        if frame is None or frame.winfo_manager() != "pack":
            bad.append(key)
    n_modes = len(MODE_LABELS)
    check(f"{n_modes} 种判定各有参数面板", not bad, str(bad))
    app.v_mode.set(MODE_LABELS["green"])
    app._on_mode_change()

    print("[界面] 动作切换")
    bad = []
    for key, label in ACTION_LABELS.items():
        app.v_action.set(label)
        app._on_action_change()
        app.update()
        app._apply_all()
        if app.cfg.steps[0].action != key:
            bad.append(f"{key}->{app.cfg.steps[0].action}")
    check("十一种动作都能选中并写回", not bad, str(bad))

    print("[界面] 编辑字段写回")
    app._select_row(0)
    app.update()
    app.v_name.set("改过的名字")
    app.v_threshold.set("0.12")
    app.v_clicks.set("7")
    app.v_region_x if False else None
    app.v_rx.set("111"); app.v_ry.set("222")
    app.v_rw.set("333"); app.v_rh.set("444")
    app._apply_all()
    s = app.cfg.steps[0]
    check("名称写回", s.name == "改过的名字", s.name)
    check("阈值写回", abs(s.threshold - 0.12) < 1e-9, str(s.threshold))
    check("连发次数写回", s.clicks == 7, str(s.clicks))
    check("区域写回", s.region == [111, 222, 333, 444], str(s.region))
    app.v_threshold.set("不是数字")
    app._apply_all()
    check("坏数字回落默认不崩", app.cfg.steps[0].threshold == 0.05,
          str(app.cfg.steps[0].threshold))

    print("[界面] 增删复制移动")
    n0 = len(app.cfg.steps)
    app.step_add()
    check("新增 +1", len(app.cfg.steps) == n0 + 1, str(len(app.cfg.steps)))
    last = len(app.cfg.steps) - 1
    app._select_row(last)
    app.step_dup()
    check("复制 +1", len(app.cfg.steps) == n0 + 2, str(len(app.cfg.steps)))
    name_dup = app.cfg.steps[last + 1].name
    check("复制带副本后缀", name_dup.endswith("副本"), name_dup)
    app.step_move(-1)
    check("上移生效", app.cfg.steps[last].name == name_dup,
          app.cfg.steps[last].name)
    app.step_del()
    check("删除 -1", len(app.cfg.steps) == n0 + 1, str(len(app.cfg.steps)))
    check("树与数据一致", len(app.tree.get_children()) == len(app.cfg.steps))

    print("[界面] 保存到文件")
    app.path = SAVE
    app.save_cfg()
    check("文件已写", os.path.exists(SAVE))
    back = Config.load(SAVE)
    check("保存内容一致", len(back.steps) == len(app.cfg.steps), str(len(back.steps)))

    print("[界面] 演练模式启动/停止")
    app._install_cfg(Config.default())
    c = app.cfg
    c.dry_run = True
    c.require_foreground = False
    c.auto_locate = False
    c.steps[0].threshold = 0.99
    c.steps[0].timeout = 0
    app._install_cfg(c)
    app.start_run()
    for _ in range(10):
        app.update()
        time.sleep(0.03)
    check("引擎已启动", app.engine.running)
    app.stop_run()
    for _ in range(20):
        app.update()
        time.sleep(0.03)
        if not app.engine.running:
            break
    check("停止后引擎已收工", not app.engine.running)
    for _ in range(6):          # 状态栏由 _tick 每 120ms 刷新，多转两圈再断言
        app.update()
        time.sleep(0.05)
    check("状态回到待机", "运行" not in app.lbl_state.cget("text"),
          app.lbl_state.cget("text"))

    # 录制回放页
    print("[界面] 录制回放")
    tabs = [app.nb.tab(i, "text").strip() for i in range(app.nb.index("end"))]
    check("有录制回放页", any("录制" in t for t in tabs), tabs)
    from dsniper import recorder as recmod
    evs = [recmod.Event("click", 0.0, 100, 200),
           recmod.Event("click", 0.10, 101, 201),
           recmod.Event("press", 1.20, key="enter")]
    app._show_events(evs)
    shown = app.txt_rec.get("1.0", "end")
    check("动作列表能显示", "点击" in shown and "ctrl" not in shown and "按键" in shown,
          shown.strip().splitlines()[:2])
    app._rec_events = list(evs)
    app.v_rec_merge.set(True)
    saved = gui.messagebox.askyesnocancel
    gui.messagebox.askyesnocancel = lambda *a, **k: False   # 追加
    before = len(app.cfg.steps)
    app.apply_recorded()
    gui.messagebox.askyesnocancel = saved
    added = len(app.cfg.steps) - before
    check("生成步骤能追加", added == 2, added)
    check("连点合成一步", app.cfg.steps[-2].action == "click"
          and app.cfg.steps[-2].clicks == 2, app.cfg.steps[-2].summary())
    check("末尾是回车键", app.cfg.steps[-1].action == "key"
          and "enter" in app.cfg.steps[-1].keys, app.cfg.steps[-1].summary())

    # 预设：自绘下拉 + 我的预设
    print("[界面] 预设：我的预设 / 删除")
    udir = os.path.join(TMP, "presets")
    shutil.rmtree(udir, ignore_errors=True)
    old_dir = presets.PRESET_DIR
    presets.PRESET_DIR = udir
    app._refresh_presets()
    before = len(app._preset_rows)
    check("预设数量与后端一致", before == len(presets.all_presets(udir)), before)
    check("内置预设删除按钮是灰的",
          str(app.btn_preset_del.cget("state")) == "disabled",
          str(app.btn_preset_del.cget("state")))
    gui.simpledialog.askstring = lambda *a, **k: "界面测试预设"
    app.preset_save_as()
    app.update()
    check("另存为预设后列表变长", len(app._preset_rows) == before + 1,
          len(app._preset_rows))
    check("用户预设带星标", app.lbl_preset_name.cget("text").startswith("★"),
          app.lbl_preset_name.cget("text"))
    check("用户预设可删除",
          str(app.btn_preset_del.cget("state")) == "normal",
          str(app.btn_preset_del.cget("state")))
    app.toggle_preset_popup()
    app.update()
    pop = app._preset_pop
    check("点开下拉弹层", pop is not None)
    if pop is not None:
        lb = [w for w in pop.winfo_children()[0].winfo_children()
              if isinstance(w, gui.tk.Listbox)][0]
        items = list(lb.get(0, "end"))
        check("弹层宽度够长", pop.winfo_width() >= 270, pop.winfo_width())
        check("长名字没被截断", items and not any(x.endswith("…") for x in items),
              [x for x in items if x.endswith("…")])
        check("弹层条数与预设一致", len(items) == len(app._preset_rows), len(items))
    app.nb.select(1)
    app.update()
    check("切标签收起弹层", app._preset_pop is None)
    app.preset_delete()
    app.update()
    check("删除用户预设后列表恢复", len(app._preset_rows) == before,
          len(app._preset_rows))
    check("预设文件已删", not os.listdir(udir) if os.path.isdir(udir) else True,
          os.listdir(udir) if os.path.isdir(udir) else "-")
    presets.PRESET_DIR = old_dir
    app._refresh_presets()

    app.destroy()
    shutil.rmtree(os.path.join(TMP, "profiles"), ignore_errors=True)
    done("GUI")


if __name__ == "__main__":
    main()
