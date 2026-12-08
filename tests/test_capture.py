# -*- coding: utf-8 -*-
"""抓屏层：屏幕 DC / 窗口 DC、客户端坐标、窗口绑定与回退。

窗口直抓是「快 18 倍」的来源，也是最容易悄悄退化成全黑的地方，
所以这里既比对像素，也验证探测函数会不会把坏窗口认成好窗口。
"""
import time

from _support import check, done, pump

from dsniper import capture
from dsniper.config import Config, Step
from dsniper.engine import SniperEngine


def main():
    import tkinter as tk
    root = tk.Tk()
    root.title("DeltaSniper测试-绑定目标")
    root.geometry("320x200+120+120")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    c = tk.Canvas(root, width=320, height=200, bg="#203040", highlightthickness=0)
    c.pack()
    c.create_rectangle(10, 10, 300, 180, fill="#3ddc97", outline="")
    root.update()
    pump(root, 0.25)

    hwnd = capture.root_window(root.winfo_id())
    check("拿到顶层窗口句柄", hwnd > 0, hex(hwnd))

    ox, oy = capture.client_origin(hwnd)
    cw, ch = capture.client_size(hwnd)
    check("客户区能取到", cw >= 300 and ch >= 180, f"{cw}x{ch} @({ox},{oy})")

    # 客户区相对坐标抓图 == 屏幕绝对坐标抓同一块
    region = [20, 20, 160, 100]
    with capture.Grabber(region, hwnd) as gw:
        img_w = gw.grab_copy()
        check("窗口抓图尺寸对", img_w.shape[1] == 160 and img_w.shape[0] == 100,
              str(img_w.shape))
    screen_region = [ox + region[0], oy + region[1], region[2], region[3]]
    with capture.Grabber(screen_region) as gs:
        img_s = gs.grab_copy()

    diff = float(abs(img_w.astype("int16") - img_s.astype("int16")).mean())
    check("窗口抓图与屏幕抓图一致", diff <= 12.0, f"diff={diff:.1f}")

    # 画面里有绿色（不是全黑）
    check("窗口抓图不是全黑", int(img_w.max()) > 20, f"max={int(img_w.max())}")

    ok, why = capture.probe_window(region, hwnd)
    check("探测函数认可这个窗口", ok, why)

    # 拿一块窗口外的客户区：探测应当拒绝（回退屏幕抓图）
    out_region = [-500, -500, 40, 40]
    ok2, why2 = capture.probe_window(out_region, hwnd)
    check("区域在客户区外时探测不通过", not ok2, why2)

    # 速度：窗口 DC 应该明显快于屏幕 DC
    with capture.Grabber(region, hwnd) as gw:
        for _ in range(20):
            gw.grab()
        t0 = time.perf_counter()
        n = 60
        for _ in range(n):
            gw.grab()
        us_win = (time.perf_counter() - t0) / n * 1e6
    with capture.Grabber(screen_region) as gs:
        for _ in range(10):
            gs.grab()
        t0 = time.perf_counter()
        n = 30
        for _ in range(n):
            gs.grab()
        us_scr = (time.perf_counter() - t0) / n * 1e6
    check("窗口抓图比屏幕抓图快（至少 3 倍）", us_win * 3 < us_scr,
          f"窗口 {us_win:.0f}us / 屏幕 {us_scr:.0f}us")

    # 绑定 / 失效 / 回退
    with capture.Grabber(region) as g:
        check("默认是屏幕模式", g.hwnd == 0)
        check("可以绑定窗口", g.bind(hwnd) and g.hwnd == hwnd)
        check("绑定后 alive 为真", g.alive())
        g._unbind()
        check("解绑回到屏幕模式", g.hwnd == 0)

    # 无效句柄：抓图自动回退屏幕，不抛异常
    with capture.Grabber([ox + 20, oy + 20, 80, 60], 0x7FFFFFF0) as gbad:
        img_bad = gbad.grab_copy()
        check("坏句柄回退后仍有图", img_bad.shape[1] == 80 and int(img_bad.max()) > 10,
              f"fallbacks={gbad.fallbacks}")

    # 模块级快捷函数
    img2, absxy = capture.grab_region_with_point(region, hwnd)
    check("grab_region_with_point 返回绝对坐标",
          absxy == (ox + region[0], oy + region[1]), str(absxy))
    check("grab_region_with_point 有内容", int(img2.max()) > 20)

    box = capture.screen_box(img2, hwnd, region)
    check("screen_box 能算回屏幕坐标", box == (ox + 20, oy + 20), str(box))


    # 引擎按「目标窗口标题」绑定
    root.update()
    eng = SniperEngine()
    st = Step(name="绑定", region=[ox + 20, oy + 20, 120, 60], stride=4)
    cfg = Config(name="bind", steps=[st],
                 target_title="DeltaSniper测试-绑定目标")
    h = eng._bind_window(cfg, st)
    check("按标题找到并绑定窗口", h == hwnd, hex(h) + " / " + hex(hwnd))
    check("说明写明窗口直抓", "窗口直抓" in eng.capture_note, eng.capture_note)
    cfg.capture_mode = "screen"
    check("指定屏幕抓图就不绑定", eng._bind_window(cfg, st) == 0, eng.capture_note)
    cfg.capture_mode = "auto"
    cfg.target_title = "绝对不存在的窗口标题zzz"
    check("找不到目标窗口就回退屏幕", eng._bind_window(cfg, st) == 0, eng.capture_note)
    check("说明了找不到", "找不到" in eng.capture_note, eng.capture_note)
    eng.close()

    root.destroy()
    done("CAPTURE")


if __name__ == "__main__":
    main()
