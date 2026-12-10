"""Win32 基础封装：DPI 感知、屏幕尺寸、窗口/进程信息、定时器精度。"""
from __future__ import annotations

import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
try:
    winmm = ctypes.WinDLL("winmm")
except OSError:  # pragma: no cover
    winmm = None

IS_64 = ctypes.sizeof(ctypes.c_void_p) == 8
ULONG_PTR = ctypes.c_ulonglong if IS_64 else ctypes.c_ulong

# SM_* 常量
SM_CXSCREEN, SM_CYSCREEN = 0, 1
SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_NAME_WIN32 = 0

_dpi_mode = "unset"


def enable_dpi_awareness() -> str:
    """必须在创建任何窗口 / 抓屏之前调用，否则坐标会被系统缩放。"""
    global _dpi_mode
    if _dpi_mode != "unset":
        return _dpi_mode
    try:
        # PROCESS_PER_MONITOR_DPI_AWARE = 2
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
        _dpi_mode = "per-monitor-v2"
    except Exception:
        try:
            user32.SetProcessDPIAware()
            _dpi_mode = "system"
        except Exception:
            _dpi_mode = "none"
    return _dpi_mode


def enable_high_res_timer() -> bool:
    """把系统定时器精度提到 1ms，让 time.sleep 不再是 15.6ms 粒度。"""
    if winmm is None:
        return False
    try:
        winmm.timeBeginPeriod(1)
        return True
    except Exception:
        return False


def release_high_res_timer() -> None:
    if winmm is not None:
        try:
            winmm.timeEndPeriod(1)
        except Exception:
            pass


def screen_size() -> tuple[int, int]:
    return int(user32.GetSystemMetrics(SM_CXSCREEN)), int(user32.GetSystemMetrics(SM_CYSCREEN))


def virtual_screen() -> tuple[int, int, int, int]:
    """返回 (x, y, w, h)，多屏时是并集。"""
    x = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
    y = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
    w = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    h = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    if w <= 0 or h <= 0:
        w, h = screen_size()
        x = y = 0
    return x, y, w, h


# ------------------------------------------------------------------ 窗口信息
user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND,
                                            ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindow.argtypes = [wintypes.HWND]
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                wintypes.LPWSTR,
                                                ctypes.POINTER(wintypes.DWORD)]

# GetWindowTextW 是同步消息：对方窗口所在线程卡住（游戏卡帧、驱动忙）时，
# 它会一直阻塞。抓进程名/标题是每秒几十次的热路径，必须带超时。
WM_GETTEXT = 0x000D
SMTO_ABORTIFHUNG = 0x0002
SMTO_BLOCK = 0x0001
user32.SendMessageTimeoutW.argtypes = [
    wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
    wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
user32.SendMessageTimeoutW.restype = ctypes.c_size_t


def _window_text_timeout(hwnd: int, size: int = 512, timeout_ms: int = 60) -> str:
    """取窗口标题，最多等 timeout_ms；对方没响应就放弃（返回空串）。"""
    buf = ctypes.create_unicode_buffer(size)
    res = ctypes.c_size_t(0)
    # LPARAM 是整型，不能 ctypes.cast（会抛 TypeError）；传缓冲区地址即可。
    ok = user32.SendMessageTimeoutW(
        hwnd, WM_GETTEXT, size, ctypes.addressof(buf),
        SMTO_ABORTIFHUNG | SMTO_BLOCK, timeout_ms, ctypes.byref(res))
    return buf.value if ok else ""


def foreground_hwnd() -> int:
    return int(user32.GetForegroundWindow() or 0)


def input_blocked() -> str:
    """检测"当前注入一定不会生效"的情况，返回原因（空串 = 正常）。

    最常见的两种：
      * 锁屏 / 安全桌面（LockApp 在前面）——所有注入都被丢弃；
      * 会话被切走（远程桌面断开、快速用户切换）。
    判定方式：把光标挪到屏幕中央再读回来，位置不对就说明输入被拦了。
    只挪 +/-1 像素的探测不需要，直接用 (w/2, h/2)，失败也无害。
    """
    try:
        w, h = screen_size()
        pt = ctypes.wintypes.POINT()
        if not user32.GetCursorPos(ctypes.byref(pt)):
            return "读不到光标位置"
        orig = (pt.x, pt.y)
        if not user32.SetCursorPos(w // 2, h // 2):
            return "锁屏或安全桌面：无法移动光标"
        user32.GetCursorPos(ctypes.byref(pt))
        moved = abs(pt.x - w // 2) <= 1 and abs(pt.y - h // 2) <= 1
        user32.SetCursorPos(orig[0], orig[1])
        if not moved:
            return "锁屏或安全桌面：光标动不了，注入不会生效"
        return ""
    except Exception as exc:            # 探测失败不影响主流程
        return f"输入状态未知：{exc}"


def window_title(hwnd: int) -> str:
    """窗口标题。带 60ms 超时——对方线程卡死时不会把引擎一起拖住。

    不能用 GetWindowTextW 兜底：它是不带超时的同步消息，对方窗口没在
    处理消息（游戏卡住、或本进程主线程正忙）时会一直阻塞。这里宁可
    拿到空标题也不阻塞。
    """
    if not hwnd:
        return ""
    try:
        return _window_text_timeout(hwnd)
    except Exception:
        return ""


def window_class(hwnd: int) -> str:
    if not hwnd:
        return ""
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


# 桌面 / 任务栏 / 开始菜单这类"不是应用"的窗口：抓它们的窗口 DC 没有意义，
# 而且它们会挡在监视区域上面，必须排除掉再找真正的目标窗口。
_DESKTOP_CLASSES = {
    "progman", "workerw", "shell_traywnd", "shell_secondarytraywnd",
    "windows.ui.core.corewindow", "sysshadow", "tasklistthumbnailwnd",
    "foregroundstaging", "multitaskingviewframe", "xaml_diagnostics",
    "#32769", "#32768", "desktopwindow",
}


def is_desktop_window(hwnd: int) -> bool:
    """是不是桌面/任务栏这种"不是应用"的窗口。"""
    if not hwnd:
        return True
    return window_class(hwnd).strip().lower() in _DESKTOP_CLASSES


def window_from_point(x: int, y: int) -> int:
    """屏幕上 (x, y) 那个位置最上层的窗口句柄（0 = 没有）。

    这是"这个区域到底属于哪个窗口"的唯一可靠答案：比"当前前台窗口"准，
    因为用户框选的位置很可能在别的窗口上（或者自己的界面就是前台）。
    """
    try:
        pt = wintypes.POINT(int(x), int(y))
        return int(user32.WindowFromPoint(pt) or 0)
    except Exception:
        return 0


def window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """(left, top, right, bottom)，失败返回全 0。"""
    r = wintypes.RECT()
    if hwnd and user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return int(r.left), int(r.top), int(r.right), int(r.bottom)
    return 0, 0, 0, 0


def process_name(hwnd: int) -> str:
    """窗口所属进程的可执行文件名（如 DeltaForceClient-Win64-Shipping.exe）。"""
    if not hwnd:
        return ""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return ""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(handle, PROCESS_NAME_WIN32, buf,
                                               ctypes.byref(size)):
            full = buf.value
            return full.rsplit("\\", 1)[-1] if full else ""
        return ""
    finally:
        kernel32.CloseHandle(handle)


def foreground_title() -> str:
    return window_title(foreground_hwnd())


def foreground_process() -> str:
    return process_name(foreground_hwnd())


def is_visible(hwnd: int) -> bool:
    return bool(hwnd and user32.IsWindow(hwnd) and user32.IsWindowVisible(hwnd))


def list_windows(min_size: int = 0) -> list[dict]:
    """枚举可见的顶层窗口（给界面列的“当前窗口”选择器用）。"""
    out: list[dict] = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        title = window_title(hwnd)
        if not title:
            return True
        l, t, r, b = window_rect(hwnd)
        w, h = r - l, b - t
        if w < min_size or h < min_size:
            return True
        out.append({"hwnd": int(hwnd), "title": title, "class": window_class(hwnd),
                    "process": process_name(hwnd), "rect": [l, t, w, h]})
        return True

    cb = WNDENUMPROC(_cb)
    user32.EnumWindows(cb, 0)
    return out


def find_window(keyword: str, exclude: str = "") -> int:
    """按标题模糊匹配找顶层窗口，返回最像的那个 hwnd（0 = 没找到）。

    匹配规则（越靠前越优先）：标题完全相同 > 标题以关键词开头 > 标题包含关键词
    > 关键词各字按顺序出现（容忍中间夹字符）。同分时取窗口面积最大的，
    这样「游戏主窗口」不会被同名的日志/提示小窗抢走。
    """
    want = (keyword or "").strip().lower()
    if not want:
        return 0
    best, best_rank = 0, -1
    parts = [p for p in want.split() if p]
    for item in list_windows(min_size=60):
        title = (item.get("title") or "").strip()
        low = title.lower()
        if exclude and exclude.lower() in low:
            continue
        if not low:
            continue
        if low == want:
            rank = 4
        elif low.startswith(want):
            rank = 3
        elif want in low:
            rank = 2
        elif parts and all(p in low for p in parts):
            rank = 1
        else:
            # 按顺序依次出现（「三角洲市场」能匹配「三角洲行动 - 市场」）
            pos, ok = 0, True
            for ch in want:
                if ch.strip() == "":
                    continue
                pos = low.find(ch, pos)
                if pos < 0:
                    ok = False
                    break
                pos += 1
            if not ok:
                continue
            rank = 0
        rect = item.get("rect") or [0, 0, 0, 0]
        area = int(rect[2]) * int(rect[3])
        score = rank * 10_000_000 + min(area, 9_999_999)
        if score > best_rank:
            best, best_rank = int(item["hwnd"]), score
    return best


def set_high_priority() -> bool:
    """把当前进程提到 HIGH_PRIORITY_CLASS，减少被系统调度打断的概率。"""
    try:
        handle = kernel32.GetCurrentProcess()
        # HIGH_PRIORITY_CLASS = 0x80
        return bool(kernel32.SetPriorityClass(handle, 0x80))
    except Exception:
        return False
