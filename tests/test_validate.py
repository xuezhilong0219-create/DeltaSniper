# -*- coding: utf-8 -*-
"""启动体检 validate：坏配置报 error / warn，合法配置放行。"""
import os
import tempfile

from _support import check, done

from dsniper.config import Config, Step, validate

SCREEN = (2560, 1440)


def cfg_with(steps):
    return Config(name="体检", steps=steps, require_foreground=False)


def main():
    print("[体检] 空档案 / 全停用")
    issues = validate(cfg_with([]), screen=SCREEN)
    check("空档案报 error", any(i.level == "error" for i in issues), str(issues))

    disabled = [Step(name="停用", enabled=False)]
    issues = validate(cfg_with(disabled), screen=SCREEN)
    check("全停用报 error", any(i.level == "error" for i in issues), str(issues))

    print("[体检] 合法配置放行")
    ok = Step(name="绿点", region=[100, 100, 300, 120], mode="green",
              action="click", click_point=[250, 160], threshold=0.05)
    issues = validate(cfg_with([ok]), screen=SCREEN)
    check("合法配置无 issue", issues == [], str(issues))

    print("[体检] 模板 / 识字 / 按键 / 拖拽")
    tpl_empty = Step(name="无模板", mode="template", action="click")
    issues = validate(cfg_with([tpl_empty]), screen=SCREEN)
    check("模板为空报 error", any(i.level == "error" and "模板" in i.message
                                  for i in issues), str(issues))

    missing = os.path.join(tempfile.gettempdir(), "不存在的模板_xyz.png")
    tpl_missing = Step(name="模板丢失", mode="template", template=missing)
    issues = validate(cfg_with([tpl_missing]), screen=SCREEN)
    check("模板读不到报 error", any("读不到" in i.message for i in issues), str(issues))

    text_empty = Step(name="识字空规则", mode="text", text_pattern="")
    issues = validate(cfg_with([text_empty]), screen=SCREEN)
    check("识字空规则报 error", any("文字" in i.message for i in issues), str(issues))

    key_empty = Step(name="按键空", action="key", keys="")
    issues = validate(cfg_with([key_empty]), screen=SCREEN)
    check("按键空报 error", any("按键" in i.message for i in issues), str(issues))

    drag_no_end = Step(name="拖拽无终点", action="drag", drag_to=[])
    issues = validate(cfg_with([drag_no_end]), screen=SCREEN)
    check("拖拽无终点报 error", any("终点" in i.message for i in issues), str(issues))

    print("[体检] 坐标越界")
    off = Step(name="点在屏外", region=[100, 100, 200, 100], action="click",
               click_point=[9999, 9999])
    issues = validate(cfg_with([off]), screen=SCREEN)
    check("动作点屏外报 error", any("屏幕外" in i.message for i in issues), str(issues))

    region_off = Step(name="区域在屏外", region=[3000, 3000, 200, 100])
    issues = validate(cfg_with([region_off]), screen=SCREEN)
    check("区域屏外报 warn", any(i.level == "warn" and "屏幕外" in i.message
                                 for i in issues), str(issues))

    print("[体检] 热键")
    c = cfg_with([Step(name="a", region=[0, 0, 10, 10], mode="always",
                       action="click", click_point=[5, 5])])
    c.hotkey_start, c.hotkey_stop, c.hotkey_panic = "F9", "F8", "F12"
    check("合法热键放行",
          not [i for i in validate(c, screen=SCREEN) if i.level == "error"])
    c.hotkey_start = "CTRL+Q"
    errs = [i for i in validate(c, screen=SCREEN) if i.level == "error"]
    check("不支持的按键报 error", bool(errs), str(errs))
    c.hotkey_start, c.hotkey_stop = "F8", "F8"
    errs = [i for i in validate(c, screen=SCREEN) if i.level == "error"]
    check("重复热键报 error", any("同一个键" in i.message for i in errs), str(errs))
    c.hotkey_start = ""
    errs = [i for i in validate(c, screen=SCREEN) if i.level == "error"]
    check("空热键报 error", any("空的" in i.message for i in errs), str(errs))

    done("VALIDATE")


if __name__ == "__main__":
    main()
