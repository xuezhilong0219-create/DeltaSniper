# -*- coding: utf-8 -*-
"""判定方式：六种模式在合成图上的行为。"""
import os
import tempfile

import numpy as np

from _support import check, done

from dsniper import vision
from dsniper.config import Step
from dsniper.vision import Detector, make_detector

GRAY = (60, 60, 60)      # BGR
GREEN = (60, 220, 120)   # B 60 / G 220 / R 120


def canvas(w=200, h=120, color=GRAY):
    return np.zeros((h, w, 3), np.uint8) + np.array(color, np.uint8)


def half(w=200, h=120, color=GREEN):
    """左半绿、右半灰。"""
    img = canvas(w, h)
    img[:, : w // 2] = np.array(color, np.uint8)
    return img


def button(img_w=400, img_h=100, x0=20, x1=320, y0=20, y1=70):
    """一张灰底 + 中间一条绿色横条"按钮"的图（find_blocks 只认横条）。"""
    img = canvas(img_w, img_h)
    img[y0:y1, x0:x1] = np.array(GREEN, np.uint8)
    return img


def main():
    print("[判定] 绿色占比")
    check("纯灰不命中", vision.green_ratio(canvas()) < 0.01,
          f"{vision.green_ratio(canvas()):.3f}")
    check("半屏绿≈0.5", abs(vision.green_ratio(half()) - 0.5) < 0.03,
          f"{vision.green_ratio(half()):.3f}")
    check("跳采样不失真", abs(vision.green_ratio(half(), stride=2) - 0.5) < 0.05)

    print("[判定] 颜色 / 采样点")
    check("颜色占比", abs(vision.color_ratio(half(), (120, 220, 60)) - 0.5) < 0.05)
    check("颜色不匹配", vision.color_ratio(half(), (10, 10, 10)) < 0.01)
    hit, score, rgb = vision.point_match(half(), 20, 60, (120, 220, 60), tol=12)
    check("采样点命中", hit and rgb == (120, 220, 60), str(rgb))
    hit2, _, _ = vision.point_match(half(), 180, 60, (120, 220, 60), tol=12)
    check("采样点不命中", not hit2)

    print("[判定] 亮度 / 画面变化")
    check("亮度≈60", abs(vision.brightness(canvas()) - 60) < 1)
    tracker = vision.DiffTracker()
    a = canvas()
    tracker.feed(a)
    same = tracker.feed(a.copy())
    other = tracker.feed(half())
    check("同帧 diff≈0", same < 0.01, f"{same:.4f}")
    check("变帧 diff>0", other > 0.05, f"{other:.4f}")

    print("[判定] 模板匹配")
    tpl = np.zeros((30, 30, 3), np.uint8)
    tpl[:, :] = (30, 200, 240)
    tpl[10:20, 10:20] = (240, 40, 40)
    big = np.zeros((120, 200, 3), np.uint8) + 60
    big[40:70, 90:120] = tpl
    score, (cx, cy) = vision.match_template(big, tpl)
    check("相关度≈1", score > 0.98, f"{score:.3f}")
    check("中心点正确", (cx, cy) == (105, 55), f"{(cx, cy)}")
    found = vision.find_template_matches(big, tpl, 0.8)
    check("find 返回 1 个", len(found) == 1, str(found[:1]))

    print("[判定] make_detector 六种模式")
    tmp = os.path.join(tempfile.gettempdir(), "dsniper_tests", "tpl.png")
    vision.save_image(tmp, tpl)
    cases = [
        (Step(mode="green", threshold=0.3), half(), True),
        (Step(mode="green", threshold=0.9), half(), False),
        (Step(mode="color", color=[120, 220, 60], threshold=0.3), half(), True),
        (Step(mode="point", point=[20, 60], color=[120, 220, 60], tol=12),
         half(), True),
        (Step(mode="point", point=[20, 60], color=[120, 220, 60], tol=12,
              invert=True), half(), False),
        (Step(mode="bright", threshold=0.5), canvas(200, 120, (200, 200, 200)), True),
        (Step(mode="template", template=tmp, threshold=0.8), big, True),
        (Step(mode="diff", threshold=0.01), half(), False),
    ]
    for i, (step, img, want) in enumerate(cases):
        det = make_detector(step)
        got, sc = det.detect(img)
        check(f"case{i} {step.mode} hit={got}", got == want, f"score={sc:.3f}")

    det = Detector(mode="template", template_path="")
    check("模板缺失 ready=False", not det.ready and det.error)

    print("[判定] 绿块定位")
    blocks = vision.find_green_blocks(button(), min_area=500)
    check("找到一块", len(blocks) >= 1, str(blocks[:1]))
    if blocks:
        bx, by, bw, bh, area, ratio = blocks[0]
        check("位置正确", (bx, by) == (20, 20) and bw >= 290 and bh >= 45,
              f"{(bx, by, bw, bh)}")
    done("VISION")


if __name__ == "__main__":
    main()
