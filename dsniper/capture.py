"""超低延迟抓屏：GDI BitBlt + CreateDIBSection，零拷贝读像素。

两条抓图通路（本机 2560x1440 / 165Hz 实测）：

  屏幕 DC    GetDC(None) + BitBlt     6061 us/帧  —— 固定吃一个垂直同步周期
  窗口 DC    GetDC(hwnd) + BitBlt      324 us/帧  —— 快 18.7 倍，像素完全一致

为什么差这么多：屏幕 DC 要等桌面合成出下一帧（vsync），而窗口 DC 抓的是窗口
自己的重定向表面，DWM 已经把内容画好了，不需要等。窗口 DC 还有两个额外好处：

  * 不受遮挡影响 —— 被别的窗口盖住也能抓到；
  * 坐标按客户区算 —— 窗口被拖动/缩放后区域自动跟随，不用重新框选。

代价与兜底：GPU 直接呈现的独占全屏游戏、少数 Chromium 窗口，窗口 DC 可能返回
空白。所以上层用 probe_window() 与屏幕 DC 对比一次像素，不一致就回退屏幕抓图
—— 快只是加分项，抓对才是底线。

坐标约定（重要）：
  hwnd=0         region 是**屏幕绝对坐标**。
  hwnd!=0        region 是**客户区相对坐标**（相对窗口客户区左上角）。
这样绑定窗口之后窗口一动，区域自然跟着动，上层不用重算。
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

import numpy as np

from .winapi import gdi32, user32

SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
DIB_RGB_COLORS = 0
BI_RGB = 0
DIB_SECTION = 0

GA_ROOT = 2


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


# --- 显式声明签名，避免 64 位下句柄/指针被截断 ---
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.BitBlt.argtypes = [
    wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD,
]
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.GetAncestor.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, ctypes.c_uint]
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.IsWindow.argtypes = [wintypes.HWND]
gdi32.GdiFlush.argtypes = []


def root_window(hwnd: int) -> int:
    """把子窗口/控件句柄换算成顶层窗口句柄。"""
    if not hwnd:
        return 0
    try:
        top = user32.GetAncestor(int(hwnd), GA_ROOT)
        return int(top or hwnd)
    except Exception:
        return int(hwnd)


def client_origin(hwnd: int) -> tuple[int, int]:
    """客户区左上角在屏幕上的坐标。"""
    pt = wintypes.POINT(0, 0)
    try:
        if not user32.ClientToScreen(int(hwnd), ctypes.byref(pt)):
            return (0, 0)
    except Exception:
        return (0, 0)
    return (int(pt.x), int(pt.y))


def client_size(hwnd: int) -> tuple[int, int]:
    rc = wintypes.RECT()
    try:
        if not user32.GetClientRect(int(hwnd), ctypes.byref(rc)):
            return (0, 0)
    except Exception:
        return (0, 0)
    return (int(rc.right - rc.left), int(rc.bottom - rc.top))


class Grabber:
    """针对固定区域的可复用抓屏器（复用 DC / DIB / numpy 视图）。

    hwnd 非 0 时 region 按**客户区相对坐标**解释，优先走窗口 DC；
    该窗口抓不到内容时自动退回屏幕 DC（用客户区原点换算成绝对坐标）。
    """

    __slots__ = ("region", "w", "h", "hwnd", "mode", "follow", "_hdc_screen",
                 "_hdc_win", "_origin", "_client", "_hdc_mem", "_hbm", "_old",
                 "_ptr", "_array", "grab_count", "fallbacks")

    def __init__(self, region, hwnd: int = 0, follow: bool = True):
        x, y, w, h = (int(v) for v in region)
        if w <= 0 or h <= 0:
            raise ValueError("抓屏区域宽高必须为正")
        self.region = (x, y, w, h)
        self.w, self.h = w, h
        self.grab_count = 0
        self.fallbacks = 0
        self.hwnd = 0
        self.mode = "screen"
        self.follow = bool(follow)
        self._hdc_win = None
        self._origin = (0, 0)
        self._client = (0, 0)

        self._hdc_screen = user32.GetDC(None)
        self._hdc_mem = gdi32.CreateCompatibleDC(self._hdc_screen)

        bmi = BITMAPINFO()
        hdr = bmi.bmiHeader
        hdr.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        hdr.biWidth = w
        hdr.biHeight = -h          # 负数 = 自上而下存储，省一次翻转
        hdr.biPlanes = 1
        hdr.biBitCount = 32
        hdr.biCompression = BI_RGB

        ptr = ctypes.c_void_p()
        self._hbm = gdi32.CreateDIBSection(
            self._hdc_screen, ctypes.byref(bmi), DIB_SECTION,
            ctypes.byref(ptr), None, 0)
        if not self._hbm or not ptr:
            self.close()
            raise OSError("CreateDIBSection 失败")
        self._ptr = ptr
        self._old = gdi32.SelectObject(self._hdc_mem, self._hbm)

        buf = (ctypes.c_ubyte * (w * h * 4)).from_address(ptr.value)
        self._array = np.frombuffer(buf, dtype=np.uint8).reshape(h, w, 4)

        if hwnd:
            self.bind(hwnd)

    # ------------------------------------------------------------------ 绑定
    def bind(self, hwnd: int) -> bool:
        """切到指定窗口的 DC。成功返回 True。"""
        self._unbind()
        top = root_window(hwnd)
        if not top:
            return False
        try:
            hdc = user32.GetDC(top)
        except Exception:
            return False
        if not hdc:
            return False
        self._hdc_win = hdc
        self.hwnd = int(top)
        self._origin = client_origin(top)
        self._client = client_size(top)
        self.mode = "window"
        return True

    def _unbind(self) -> None:
        if self._hdc_win:
            try:
                user32.ReleaseDC(wintypes.HWND(self.hwnd), self._hdc_win)
            except Exception:
                pass
        self._hdc_win = None
        self.hwnd = 0
        self.mode = "screen"
        self._origin = (0, 0)
        self._client = (0, 0)

    def alive(self) -> bool:
        if not self.hwnd:
            return False
        try:
            return bool(user32.IsWindow(wintypes.HWND(self.hwnd)))
        except Exception:
            return False

    def refresh_bounds(self) -> None:
        """窗口被移动/缩放后刷新客户区原点与尺寸（不重建 DIB）。"""
        if not self.hwnd:
            return
        self._origin = client_origin(self.hwnd)
        self._client = client_size(self.hwnd)

    def inside_client(self) -> bool:
        if not self.hwnd:
            return False
        cw, ch = self._client
        if cw <= 0 or ch <= 0:
            return False
        x, y, w, h = self.region
        return x >= 0 and y >= 0 and x + w <= cw and y + h <= ch

    def absolute_region(self) -> tuple[int, int, int, int]:
        """region 换算成屏幕绝对坐标（屏幕兜底与取点用）。"""
        x, y, w, h = self.region
        if self.hwnd:
            ox, oy = self._origin
            return (x + ox, y + oy, w, h)
        return (x, y, w, h)

    # ------------------------------------------------------------------ 抓图
    def grab(self):
        """返回 HxWx3 的 **BGR** uint8 视图（与 cv2 一致，零拷贝，勿长期持有）。"""
        ok = 0
        if self._hdc_win:
            if self.follow:
                self.refresh_bounds()
            if self.inside_client():
                x, y, w, h = self.region
                ok = gdi32.BitBlt(self._hdc_mem, 0, 0, w, h,
                                  self._hdc_win, x, y, SRCCOPY)
            if not ok:
                self.fallbacks += 1
        if not ok:
            x, y, w, h = self.absolute_region()
            if not gdi32.BitBlt(self._hdc_mem, 0, 0, w, h,
                                self._hdc_screen, x, y, SRCCOPY):
                raise OSError("BitBlt 失败，可能无桌面访问权限 / 游戏为独占全屏")
        gdi32.GdiFlush()          # 确保 GDI 批处理落盘到 DIB 内存
        self.grab_count += 1
        return self._array[:, :, :3]

    def grab_copy(self):
        """抓一帧并复制出来（安全的、可长期持有的副本）。"""
        self.grab()
        return np.array(self._array[:, :, :3], copy=True)

    def retarget(self, region, hwnd: int | None = None):
        keep = self.hwnd if hwnd is None else hwnd
        self.close()
        self.__init__(region, keep)

    # ------------------------------------------------------------------ 释放
    def close(self):
        try:
            if getattr(self, "_old", None):
                gdi32.SelectObject(self._hdc_mem, self._old)
            if getattr(self, "_hbm", None):
                gdi32.DeleteObject(self._hbm)
            if getattr(self, "_hdc_win", None):
                self._unbind()
            if getattr(self, "_hdc_mem", None):
                gdi32.DeleteDC(self._hdc_mem)
            if getattr(self, "_hdc_screen", None):
                user32.ReleaseDC(None, self._hdc_screen)
        except Exception:
            pass
        finally:
            self._hdc_screen = self._hdc_mem = self._hbm = self._old = None
            self._hdc_win = None
            self._ptr = None

    def __del__(self):
        try:
            self.close()
        except Exception:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def grab_region(region, hwnd: int = 0):
    """一次性抓图（BGR），用于校准 / 预览 / 快照。"""
    with Grabber(region, hwnd) as g:
        return g.grab_copy()


def grab_region_with_point(region, hwnd: int = 0):
    """抓图并返回 (img, (x,y))，点坐标是区域在屏幕上的左上角。"""
    with Grabber(region, hwnd) as g:
        img = g.grab_copy()
        ax, ay, _, _ = g.absolute_region()
    return img, (ax, ay)


def screen_box(img, hwnd: int, region) -> tuple[int, int]:
    """客户区相对区域 → 屏幕绝对左上角。"""
    if not hwnd:
        x, y, _, _ = (int(v) for v in region)
        return x, y
    ox, oy = client_origin(root_window(hwnd))
    x, y, _, _ = (int(v) for v in region)
    return x + ox, y + oy


def probe_window(region, hwnd: int, tolerance: float = 12.0) -> tuple[bool, str]:
    """校验窗口 DC 是否可信：与屏幕 DC 抓同一块内容比像素。

    region 按客户区相对坐标解释（和 Grabber(hwnd) 一致）。
    返回 (可用, 说明)。差异大说明该窗口内容拿不到（独占全屏 / GPU 直呈）。
    """
    if not hwnd:
        return False, "没有目标窗口"
    try:
        top = root_window(hwnd)
        ox, oy = client_origin(top)
        cw, ch = client_size(top)
        x, y, w, h = (int(v) for v in region)
        if x < 0 or y < 0 or x + w > cw or y + h > ch:
            return False, "监视区域超出了窗口客户区"
        with Grabber((x + ox, y + oy, w, h)) as gs:
            screen = gs.grab_copy()
        with Grabber((x, y, w, h), top) as gw:
            if gw.mode != "window":
                return False, "这个窗口开不了 DC"
            win = gw.grab_copy()
            fallbacks = gw.fallbacks
    except Exception as ex:
        return False, f"校验失败：{ex}"
    if screen is None or win is None or screen.shape != win.shape:
        return False, "窗口 DC 抓不到内容"
    if fallbacks:
        return False, "这个窗口抓不到内容，已回退屏幕抓图"
    if float(screen.mean()) < 2.0 and float(win.mean()) < 2.0:
        return False, "抓到的是全黑画面（游戏可能独占全屏）"
    diff = float(np.abs(screen.astype(np.int16) - win.astype(np.int16)).mean())
    if diff > tolerance:
        return False, f"窗口内容与屏幕不一致（差 {diff:.1f}）"
    return True, f"窗口直抓可用（差 {diff:.2f}）"


def grab_screen_fallback():
    """PIL 全屏兜底（很慢，只在 GDI 失败时用）。"""
    from PIL import ImageGrab

    img = ImageGrab.grab(all_screens=True)
    return np.array(img.convert("RGB"))[:, :, ::-1].copy()
