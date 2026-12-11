# -*- coding: utf-8 -*-
"""OCR 判定层测试：文字匹配、数值比较、Detector 接线、配置往返。"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from _support import check, done

from dsniper import ocr, vision, config


def render(text, size=40, w=300, h=80):
    img = Image.new("RGB", (w, h), (18, 20, 26))
    d = ImageDraw.Draw(img)
    try:
        f = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", size)
    except Exception:
        f = ImageFont.load_default()
    d.text((10, (h - size) // 2 - 4), text, font=f, fill=(235, 240, 250))
    return np.array(img)[:, :, ::-1].copy()


def main():
    # ---- 匹配层（不依赖 OCR 引擎，纯字符串）
    check("价格去千分位", ocr.match_text("¥ 1,280", "1280")[0])
    check("OCR 空格 + 全角逗号", ocr.match_text("1 ， 280", "1280")[0])
    check("数值 >=", ocr.match_text("2,300", ">=1000")[0])
    check("数值 >= 不成立", not ocr.match_text("1 ， 280", "<=5")[0])
    check("倒计时 <=5", ocr.match_text("0 ： 05", "<=5")[0])
    check("中文去空格匹配", ocr.match_text("立 即 购 买", "立即购买")[0])
    check("正则匹配", ocr.match_text("abc", "/^a.c$/")[0])
    check("易错字不算命中", not ocr.match_text("配 首", "配置")[0])

    check("parse regex", ocr.parse_pattern("/^a.c$/")[0] == "regex")
    check("parse number", ocr.parse_pattern(">=1000")[0] == "number")
    check("parse text", ocr.parse_pattern("立即购买")[0] == "text")

    err = ocr.available()
    check("系统 OCR 可用", err == "", err)
    check("语言含中文", any("zh" in x for x in ocr.languages()), ocr.languages())

    # ---- Detector 接线
    img = render("1,280")
    st = config.Step(mode="text", text_pattern="1280", region=[0, 0, 300, 80])
    det = vision.make_detector(st)
    check("text 探测器 ready", det.ready)
    hit, score = det.detect(img)
    check("命中价格", hit, f"score={score}")
    check("保留识别原文", "280" in (det.last_text or ""), det.last_text)

    miss = vision.make_detector(config.Step(mode="text", text_pattern=">=99999",
                                            region=[0, 0, 300, 80]))
    check("不满足条件不命中", not miss.detect(img)[0])

    empty = vision.make_detector(config.Step(mode="text", text_pattern=""))
    check("没填内容不 ready", not empty.ready)
    check("没填内容有提示", bool(empty.error), empty.error)

    # ---- 配置往返
    s = config.Step(name="看价格", mode="text", text_pattern=">=1000",
                    ocr_lang="zh")
    c = config.Config(name="t", steps=[s])
    back = config.Config.from_dict(c.to_dict())
    check("text 模式往返", back.steps[0].mode == "text", back.steps[0].mode)
    check("text_pattern 往返", back.steps[0].text_pattern == ">=1000")
    check("ocr_lang 往返", back.steps[0].ocr_lang == "zh")
    check("MODES 含 text", "text" in config.MODES)
    check("标签含 OCR", "OCR" in config.MODE_LABELS["text"])

    # ---- 6 个比较运算符真值表（v3.5：== / != 曾经恒真）
    print("[OCR] 比较运算符真值表")
    for op in ("<", "<=", ">", ">=", "==", "!="):
        for got in (5, 10, 15):
            ok, _, _ = ocr.match_text(str(got), f"{op}10")
            expect = {"<": got < 10, "<=": got <= 10, ">": got > 10,
                      ">=": got >= 10, "==": got == 10, "!=": got != 10}[op]
            check(f"{got} {op} 10 与 Python 一致", ok == expect,
                  f"返回 {ok}，期望 {expect}")

    done("OCR")


if __name__ == "__main__":
    main()
