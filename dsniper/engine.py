"""执行引擎：盯屏幕 → 判定命中 → 执行动作 → 推进流程。

两种运行方式：

  sequence  按顺序走。每一步守候到命中、动手、再走下一步。抢购就用这个。
            第一步开「连点」时，动手的同时还会盯第二步，弹窗一出现立刻点掉
            —— 实测「点中购买 → 点中金额」只要 39~41ms。

  parallel  所有步骤同时盯，谁先命中就动谁。适合多个商品/多个按钮的监控。

速度的实测结论（本机 2560x1440 / 165Hz）：
  * GDI BitBlt 单次固定吃 **一个垂直同步周期**（165Hz → 6.06ms），与区域大小无关：
    1x1 和 400x220 都是 6ms，CPU 时间只占 0.4ms —— 那是显示管线在等下一帧，
    不是拷贝慢。DXGI 桌面复制同样是 6.1ms，换 API 没有意义。
  * 屏幕本身就只按 165Hz 刷新，**画面每 6.06ms 才可能变一次**。抓得更快也不会
    更早看到按钮变绿。实测端到端「变绿 → 点击发出」中位数 12~16ms（约 2.7 帧）。
  * 真正能优化的是看过之后：判定 0.05ms + SendInput 0.06ms。相比之下人眼
    反应约 250ms，主流连点器 50~100ms。

循环里只做三件事：抓一小块 → 判定 → 命中就动手。其余全部挪到循环外。
"""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Callable

from . import actions, capture, inputs, vision, winapi
from .capture import Grabber
from .config import Config, Step
from .logger import get_logger

APP_TITLE = "DeltaSniper"


class StopReason:
    SUCCESS = "success"
    ABORTED = "aborted"
    FAILED = "failed"
    LIMITED = "limited"      # 触到安全上限


@dataclass
class Event:
    level: str      # info / ok / warn / error
    message: str
    ts: float


@dataclass
class StepStat:
    index: int
    name: str
    action: str = ""
    ok: bool = False
    grabbed: int = 0
    clicks: int = 0          # 实际注入次数（点击/按键/字符）
    waited: float = 0.0
    best: float = 0.0
    react: float = 0.0       # 从抓帧到动作发出
    hits: int = 0


class SniperEngine:
    def __init__(self, log: Callable[[Event], None] | None = None):
        self._log_sink = log
        self.events: list[Event] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._running = False
        self.reason: str | None = None
        self.stats: dict = {}
        self.dry_run = False

        self.live_score: float = 0.0
        self.live_step: int = -1
        self.live_fps: float = 0.0
        self.live_hint: str = ""
        self.live_score_by_step: dict[int, float] = {}

        self._local = threading.local()      # 每个线程自己一套抓屏器
        self._all_grabbers: list[Grabber] = []
        self._grab_lock = threading.Lock()
        self._act_lock = threading.Lock()    # 并行模式下动作串行，避免 down/up 交错
        self._ops = 0                        # 本轮累计注入次数
        self._dry_noted: set[int] = set()
        self._fg_blocked: set[int] = set()
        self._limit_hit: str = ""
        self._hwnd = 0
        self._win_origin = (0, 0)
        self.capture_note = "屏幕抓图"
        self._start_at = 0.0
        self._start_at_txt = ""
        self.input_ok = True

    # ------------------------------------------------------------------ 日志
    def log(self, level: str, message: str, limit: int = 600) -> None:
        ev = Event(level, message, time.time())
        self.events.append(ev)
        if len(self.events) > limit:
            del self.events[: len(self.events) - limit]
        get_logger().write(level, message)
        if self._log_sink:
            try:
                self._log_sink(ev)
            except Exception:
                pass

    # ------------------------------------------------------------------ 状态
    @property
    def running(self) -> bool:
        return self._running

    @property
    def ops(self) -> int:
        return self._ops

    def start(self, cfg: Config) -> bool:
        if self._running:
            self.log("warn", "已经在运行了")
            return False
        if not [s for s in cfg.steps if s.enabled]:
            self.log("warn", "没有启用的步骤")
            return False
        self._start_at = 0.0
        self._start_at_txt = ""
        want = (getattr(cfg, "start_at", "") or "").strip()
        if want:
            ts, txt, late = _parse_clock(want)
            if ts is None:
                self.log("error", f"开始时间「{want}」看不懂，请写成 HH:MM 或 HH:MM:SS")
                return False
            self._start_at, self._start_at_txt = ts, txt
            if late:
                self.log("warn", f"今天的 {txt} 已经过了，改到明天同一时间")
        self._stop.clear()
        self.reason = None
        self.live_step = -1
        self.live_score = 0.0
        self.live_score_by_step.clear()
        self._ops = 0
        self._dry_noted.clear()
        self._fg_blocked.clear()
        self._limit_hit = ""
        self.dry_run = bool(cfg.dry_run)
        self._running = True
        # 锁屏 / 安全桌面下注入一定不生效。早点说出来，别让用户对着
        # "命中了很多次却一次没点动"的日志发懵。只提醒、不阻止启动：
        # 纯监控（响铃/记日志）的配置在锁屏时跑是有意义的。
        self.input_ok = True
        if not self.dry_run:
            reason = winapi.input_blocked()
            if reason:
                self.input_ok = False
                self.log("error", f"{reason}　—— 点击不会生效，请解锁后重开")
                self.log("warn", "监控类动作（响铃 / 记日志）仍会照常工作。")
        self._thread = threading.Thread(target=self._run, args=(cfg,),
                                        daemon=True, name="sniper")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()

    def wait(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    # ------------------------------------------------------------------ 抓屏器
    def _bind_window(self, cfg: Config, step: Step | None = None) -> int:
        """决定抓图绑哪个窗口。返回 hwnd（0 = 走屏幕抓图）。

        三种来源，越靠前越可信：
          1. 设置里写了目标标题 —— 用户点名了，按标题找；
          2. 监视区域中心点下面那个窗口（WindowFromPoint）—— 最准的默认；
          3. 前台窗口 —— 只在上面两条都拿不到时兜底。
        后两种属于「猜」，所以猜完还要复核一次：区域中心点必须真的落在这个
        窗口上，否则说明它被别的窗口盖着（最常见：用户点完「开始」没切走，
        前台还是本程序），这时宁可退回屏幕抓图，也不去抓别人的画面。
        """
        mode = (getattr(cfg, "capture_mode", "auto") or "auto").lower()
        if mode == "screen":
            self.capture_note = "屏幕抓图（已在设置里指定）"
            return 0
        probe_region = step.rect() if step is not None else (0, 0, 200, 80)
        want = (getattr(cfg, "target_title", "") or "").strip()
        explicit = bool(want)
        if explicit:
            hwnd, tier = (winapi.find_window(want) or 0), "title"
            if not hwnd:
                self.log("warn", f"没找到标题含「{want}」的窗口，改用屏幕抓图")
                self.capture_note = "屏幕抓图（找不到目标窗口）"
                return 0
        else:
            hwnd, tier = self._guess_window(probe_region)
            if not hwnd:
                self.capture_note = "屏幕抓图（没有可用窗口）"
                return 0
        ok, note = capture.probe_window(self._to_client(probe_region, hwnd), hwnd)
        if not ok:
            self.log("info", f"窗口直抓不可用（{note}），用屏幕抓图")
            self.capture_note = f"屏幕抓图（{note}）"
            return 0
        # 猜来的窗口要复核归属：点名的窗口不用（用户可能故意让它在别的窗口后面）
        if not explicit and tier != "scan" and not self._owns_region(hwnd, probe_region):
            self.log("info", "监视区域其实不在猜到的窗口上（被别的窗口盖住了），"
                             "改用屏幕抓图；想强制走窗口直抓就在「设置」里填目标窗口标题")
            self.capture_note = "屏幕抓图（监视区域被别的窗口盖住）"
            return 0
        self.capture_note = f"窗口直抓 · {note}"
        self._win_origin = capture.client_origin(hwnd)
        self.log("info", f"抓图走窗口 DC：{note}（比屏幕抓图快约 18 倍）")
        return int(hwnd)

    def _guess_window(self, region) -> tuple[int, str]:
        """不填目标标题时，猜一个最可能是"要盯的那个程序"的窗口。

        返回 (hwnd, 来源)，来源用于决定要不要复核归属：
          "point" —— 监视区域中心点下面的窗口（最可信）
          "fg"    —— 前台窗口
          "scan"  —— 遍历可见窗口里面积最大、且把监视区域整个盖住的那个
        """
        x, y, w, h = (int(v) for v in region)
        cx, cy = x + w // 2, y + h // 2
        for src, cand in (("point", winapi.window_from_point(cx, cy)),
                          ("fg", winapi.foreground_hwnd())):
            top = capture.root_window(cand) if cand else 0
            if not top or not winapi.is_visible(top):
                continue
            if winapi.is_desktop_window(top):
                continue
            if APP_TITLE.lower() in (winapi.window_title(top) or "").lower():
                continue
            return top, src
        # 兜底：找那个把监视区域整个包住的大窗口（例如游戏被本程序盖住了）
        best, best_area = 0, 0
        for item in winapi.list_windows(min_size=80):
            top = int(item.get("hwnd") or 0)
            if not top or winapi.is_desktop_window(top):
                continue
            if APP_TITLE.lower() in (item.get("title") or "").lower():
                continue
            l, t, r, b = (item.get("rect") or [0, 0, 0, 0])[:4]
            if l <= x and t <= y and r >= x + w and b >= y + h:
                area = int(r - l) * int(b - t)
                if area > best_area:
                    best, best_area = top, area
        return best, "scan"

    @staticmethod
    def _owns_region(hwnd: int, region) -> bool:
        """监视区域中心点是不是真的落在这个窗口上（而不是被别的窗口盖着）。"""
        x, y, w, h = (int(v) for v in region)
        cx, cy = x + w // 2, y + h // 2
        hit = winapi.window_from_point(cx, cy)
        if not hit:
            return True                      # 读不到就不推翻已有判断
        return capture.root_window(hit) == capture.root_window(int(hwnd))

    @staticmethod
    def _to_client(region, hwnd: int) -> tuple[int, int, int, int]:
        """屏幕坐标 → 客户区相对坐标（用绑定时刻的原点）。"""
        ox, oy = capture.client_origin(hwnd)
        x, y, w, h = (int(v) for v in region)
        return (x - ox, y - oy, w, h)

    def _window_shift(self) -> tuple[int, int]:
        """窗口相对绑定时刻移动了多少像素（抓图跟着窗口走，动作点要跟着补）。"""
        if not self._hwnd:
            return (0, 0)
        ox, oy = capture.client_origin(self._hwnd)
        return (ox - self._win_origin[0], oy - self._win_origin[1])

    def _grabber(self, region) -> Grabber:
        hwnd = int(getattr(self, "_hwnd", 0) or 0)
        if hwnd:
            # 用绑定时刻的原点换算一次就固定下来：窗口之后怎么动，
            # 抓图都跟着窗口走（这正是窗口直抓的好处）。
            cregion = self._to_client(region, hwnd)
        else:
            cregion = tuple(int(v) for v in region)
        key = (hwnd,) + tuple(cregion)
        holders = getattr(self._local, "grabbers", None)
        if holders is None:
            holders = {}
            self._local.grabbers = holders
        g = holders.get(key)
        if g is None:
            g = Grabber(cregion, hwnd)
            holders[key] = g
            with self._grab_lock:
                self._all_grabbers.append(g)
        return g

    def close(self) -> None:
        with self._grab_lock:
            for g in self._all_grabbers:
                try:
                    g.close()
                except Exception:
                    pass
            self._all_grabbers.clear()
        try:
            self._local = threading.local()
        except Exception:
            pass

    # ------------------------------------------------------------------ 前台
    @staticmethod
    def foreground_state(cfg: Config) -> tuple[bool, str, str]:
        """返回 (是否可以动手, 窗口标题, 进程名)。"""
        hwnd = winapi.foreground_hwnd()
        title = winapi.window_title(hwnd) or ""
        proc = winapi.process_name(hwnd) or ""
        if not cfg.require_foreground:
            return True, title, proc
        low_t, low_p = title.lower(), proc.lower()
        if APP_TITLE.lower() in low_t:      # 自己的窗口，一定不动手
            return False, title, proc
        keys_t = _split(cfg.window_keyword)
        keys_p = _split(cfg.process_keyword)
        if not keys_t and not keys_p:
            return True, title, proc
        if any(k in low_t for k in keys_t) or any(k in low_p for k in keys_p):
            return True, title, proc
        return False, title, proc

    # 兼容 v1 名字
    @staticmethod
    def _foreground_ok(cfg: Config) -> tuple[bool, str]:
        ok, title, _ = SniperEngine.foreground_state(cfg)
        return ok, title

    # ------------------------------------------------------------------ 安全
    def _check_limits(self, cfg: Config, started: float) -> bool:
        """触到安全阀就停。返回 True 表示还能继续。"""
        if cfg.max_clicks and self._ops >= cfg.max_clicks:
            self._limit_hit = f"注入次数达到上限 {cfg.max_clicks}，已自动停止"
            return False
        if cfg.max_runtime and time.perf_counter() - started >= cfg.max_runtime:
            self._limit_hit = f"运行时间达到上限 {cfg.max_runtime:g}s，已自动停止"
            return False
        return True

    def _perform(self, step: Step, cfg: Config, x: int, y: int,
                 times: int | None = None, idx: int = -1) -> int:
        """带安全栅栏的动作执行。返回实际注入次数。"""
        if self._stop.is_set():
            return 0
        shift = self._window_shift()
        if shift != (0, 0):
            x += shift[0]
            y += shift[1]
        if cfg.dry_run:
            if idx not in self._dry_noted:
                self._dry_noted.add(idx)
                self.log("info", "[演练] " + actions.describe_dry(step, x, y, times))
            return 0
        ok, title, _ = self.foreground_state(cfg)
        if not ok:
            if idx not in self._fg_blocked:
                self._fg_blocked.add(idx)
                self.log("warn", f"前台不是目标程序（当前：{title[:40] or '无窗口'}），"
                                 f"动作已拦下；切回目标窗口会自动继续")
            return 0
        with self._act_lock:
            if self._stop.is_set():
                return 0
            if not self._check_limits(cfg, self._t0):
                self._stop.set()
                return 0
            n = actions.perform(step, x, y, times, cfg)
            self._ops += n
            return n

    # ------------------------------------------------------------------ 入口
    def _run(self, cfg: Config) -> None:
        winapi.enable_dpi_awareness()
        winapi.enable_high_res_timer()
        winapi.set_high_priority()
        self._t0 = time.perf_counter()
        self._ops = 0
        if self._start_at and not self._wait_until_start():
            self.reason = StopReason.ABORTED
            self._finish()
            return
        self._t0 = time.perf_counter()
        try:
            steps = [s for s in cfg.steps if s.enabled]
            if not steps:
                self.log("warn", "没有启用的步骤")
                self.reason = StopReason.FAILED
                return
            sw, sh = winapi.screen_size()
            ok, title, proc = self.foreground_state(cfg)
            mode_txt = "并行监控" if cfg.run_mode == "parallel" else "顺序执行"
            self.log("info", f"开始：{len(steps)} 步｜{mode_txt}｜DPI={winapi._dpi_mode}"
                             f"｜屏幕 {sw}×{sh}"
                             + ("｜演练模式（不会真的点击）" if cfg.dry_run else ""))
            if not cfg.dry_run:
                if cfg.require_foreground:
                    short = (title or "无窗口")[:42]
                    if ok:
                        self.log("info", f"前台校验通过：{short}"
                                         + (f" [{proc}]" if proc else ""))
                    else:
                        self.log("warn", f"前台不是目标程序（当前：{short}）——"
                                         f"动作会被拦下，切过去才放行。"
                                         f"关键词可在「设置」里改")
                self._hwnd = self._bind_window(cfg, steps[0])
                self._self_check(steps[0])
                if cfg.auto_locate:
                    self._calibrate(steps[0], cfg)
            else:
                self._hwnd = self._bind_window(cfg, steps[0])

            if cfg.run_mode == "parallel":
                self._run_parallel(cfg, steps)
            else:
                self._run_sequence(cfg, steps)

        except Exception as exc:  # pragma: no cover
            self.reason = StopReason.FAILED
            self.log("error", f"异常中止：{type(exc).__name__}: {exc}")
        finally:
            self._finish()

    def _wait_until_start(self) -> bool:
        """按「定时开抢」等到目标时刻；中途按停止则返回 False。"""
        self.log("info", f"定时启动：等到 {self._start_at_txt} 再开始（F8 可取消）")
        while not self._stop.is_set():
            left = self._start_at - time.time()
            if left <= 0:
                self.log("ok", "时间到，开始抢")
                self.live_hint = ""
                return True
            m, sec = divmod(int(left), 60)
            self.live_hint = f"定时等待 {self._start_at_txt}（还剩 {m:02d}:{sec:02d}）"
            time.sleep(min(0.05, left))
        self.log("warn", "等待期间被取消，没有执行")
        return False

    def _finish(self) -> None:
        elapsed = time.perf_counter() - self._t0
        self._running = False
        self.live_step = -1
        self.live_fps = 0.0
        self.live_hint = ""
        if self.reason is None:
            self.reason = StopReason.ABORTED if self._stop.is_set() else StopReason.SUCCESS
        if self._limit_hit:
            self.reason = StopReason.LIMITED
            self.log("warn", self._limit_hit)
        stats = getattr(self, "_stats", [])
        grabs = sum(s.grabbed for s in stats)
        self.stats = {"elapsed": elapsed, "grabs": grabs, "clicks": self._ops,
                      "fps": grabs / elapsed if elapsed > 0 else 0.0,
                      "steps": stats, "reason": self.reason,
                      "dry_run": self.dry_run}
        name = {StopReason.SUCCESS: "完成", StopReason.ABORTED: "已中止",
                StopReason.FAILED: "失败", StopReason.LIMITED: "触到安全上限"}.get(
            self.reason, self.reason)
        self.log("ok" if self.reason == StopReason.SUCCESS else "warn",
                 f"{name}｜{elapsed:.3f}s｜抓屏 {grabs} 次"
                 f"（{grabs / max(elapsed, 1e-6):.0f} 帧/秒）｜注入 {self._ops} 次")
        for st in stats:
            self.log("info", f"  · 步骤{st.index + 1} {st.name}｜"
                             f"{'命中' if st.ok else '未命中'}｜守候 {st.waited:.3f}s｜"
                             f"抓屏 {st.grabbed}｜注入 {st.clicks}｜峰值 {st.best:.3f}｜"
                             f"响应 {st.react * 1000:.1f}ms")
        # 收尾：抬起可能按住的鼠标键与修饰键，避免急停后卡键
        try:
            inputs.release_all()
        except Exception:
            pass
        self.close()
        winapi.release_high_res_timer()

    # ------------------------------------------------------------------ 顺序
    def _run_sequence(self, cfg: Config, steps: list[Step]) -> None:
        self._stats = []
        stats = self._stats
        ok_all = True
        rounds = 0
        while True:
            rounds += 1
            if rounds > 1:
                self.log("info", f"第 {rounds} 轮")
            i = 0
            while i < len(steps):
                if self._stop.is_set():
                    self.reason = StopReason.ABORTED
                    return
                if not self._check_limits(cfg, self._t0):
                    self._stop.set()
                    self.reason = StopReason.LIMITED
                    return
                step = steps[i]
                nxt = steps[i + 1] if i + 1 < len(steps) else None
                self.live_step = i
                st, nxt_stat = self._exec_step(i, step, cfg, nxt)
                if self._stop.is_set():
                    self.reason = StopReason.ABORTED
                    if not self._limit_hit:
                        self.log("warn", f"已在步骤{i + 1} 中止")
                    stats.append(st)
                    return
                stats.append(st)
                if not st.ok:
                    ok_all = False
                    if step.required:
                        self.reason = StopReason.FAILED
                        self.log("error", f"步骤{i + 1} 未命中，流程中止")
                        return
                    i += 1
                    continue
                if nxt_stat is not None:      # 连点模式顺带把下一步也做完了
                    stats.append(nxt_stat)
                    i += 2
                else:
                    i += 1

            if ok_all and cfg.confirm_clicks > 0:
                x, y = steps[-1].point_xy()
                self._perform(steps[-1], cfg, x, y, cfg.confirm_clicks, -1)
            if cfg.loop and not self._stop.is_set():
                self.log("info", f"完成一轮，{cfg.loop_interval:g}s 后重新开始")
                t_end = time.perf_counter() + max(0.1, cfg.loop_interval)
                while time.perf_counter() < t_end and not self._stop.is_set():
                    time.sleep(0.02)
                ok_all = True
                continue
            self.reason = StopReason.SUCCESS if ok_all else StopReason.FAILED
            return

    # ------------------------------------------------------------------ 并行
    def _run_parallel(self, cfg: Config, steps: list[Step]) -> None:
        """每一步一个线程，各自抓各自的小块。多核机器上 4 个区域仍然 ~6ms 一轮。"""
        self._stats = [StepStat(index=i, name=s.name, action=s.action)
                       for i, s in enumerate(steps)]
        stats = self._stats
        threads = []
        finite = [i for i, s in enumerate(steps) if s.repeat > 0]
        ignored = [s.name for s in steps if s.spam or s.pre_click]
        if ignored:
            self.log("warn", "并行模式下「连点 / 预热」不生效（每步各跑各的线程）；"
                             f"需要连点请改用顺序执行。已忽略：{'、'.join(ignored)}")
        self.log("info", f"并行监控启动：{'全部常驻（手动停止）' if not finite else '有完成条件'}")
        for i, step in enumerate(steps):
            t = threading.Thread(target=self._watch_step, name=f"watch-{i}",
                                 args=(i, step, cfg, stats[i]), daemon=True)
            t.start()
            threads.append(t)
        try:
            if not finite:
                while not self._stop.is_set():
                    time.sleep(0.05)
                self.reason = StopReason.ABORTED
                return
            while any(t.is_alive() for idx, t in enumerate(threads) if idx in finite):
                if self._stop.is_set():
                    self.reason = StopReason.ABORTED
                    return
                time.sleep(0.02)
            self._stop.set()      # 有限步骤都完成了，常驻的也收工
            for t in threads:
                t.join(1.0)
            self.reason = StopReason.SUCCESS
        finally:
            for t in threads:
                if t.is_alive():
                    t.join(0.2)

    def _watch_step(self, idx: int, step: Step, cfg: Config,
                    st: StepStat) -> None:
        try:
            det = vision.make_detector(step)
            region = step.rect()
            g = self._grabber(region)
            self.log("info", f"步骤{idx + 1}「{step.name}」监控中 · 区域{region} · "
                             f"{det.describe()}")
            started = time.perf_counter()
            want = int(step.repeat)
            while not self._stop.is_set():
                if not self._check_limits(cfg, self._t0):
                    self._stop.set()
                    return
                t_grab = time.perf_counter()
                img = g.grab()
                st.grabbed += 1
                hit, score = det.detect(img)
                st.best = max(st.best, score)
                self.live_score_by_step[idx] = score
                self.live_score = max(self.live_score_by_step.values() or [score])
                if hit:
                    x, y = self._resolve_point(step, det, region)
                    now = time.perf_counter()
                    n = self._perform(step, cfg, x, y, None, idx)
                    st.react = st.react or (time.perf_counter() - t_grab)
                    st.clicks += n
                    st.hits += 1
                    st.ok = True
                    st.waited = st.waited or (now - started)
                    self.live_hint = f"步骤{idx + 1} 命中"
                    what = "命中" if n or cfg.dry_run else "命中（动作被拦）"
                    self.log("ok", f"步骤{idx + 1} {what} · {det.mode} {score:.3f} → "
                                   f"{step.summary()}")
                    if want and st.hits >= want:
                        return
                    time.sleep(max(0.01, step.cooldown))
                    continue
                if step.timeout > 0 and time.perf_counter() - started > step.timeout:
                    self.log("warn", f"步骤{idx + 1} 超时 {step.timeout:g}s")
                    return
                if cfg.poll_interval > 0:
                    time.sleep(cfg.poll_interval)
        except Exception as exc:
            self.log("error", f"步骤{idx + 1} 线程异常：{type(exc).__name__}: {exc}")

    # ------------------------------------------------------------------ 单步
    def _resolve_point(self, step: Step, det, region) -> tuple[int, int]:
        if (step.mode == "template" and det is not None
                and det.last_point != (0, 0)):
            return region[0] + det.last_point[0], region[1] + det.last_point[1]
        return step.point_xy()

    def _exec_step(self, idx: int, step: Step, cfg: Config,
                   nxt: Step | None) -> tuple[StepStat, StepStat | None]:
        """守候并执行一步。sniper 的连点模式会同时盯下一步，命中就一并做掉。"""
        st = StepStat(index=idx, name=step.name, action=step.action)
        region = step.rect()
        det = vision.make_detector(step)
        g = self._grabber(region)
        if det.mode == "template" and not det.ready:
            self.log("error", f"步骤{idx + 1} 模板图缺失或读不了：{det.error or step.template}")
        self.log("info", f"步骤{idx + 1}「{step.name}」就位 · 区域{region} · "
                         f"{det.describe()} · 动作={step.action_label()}"
                         + ("｜连点（同时盯下一步）" if step.spam and nxt else ""))

        det2 = st2 = g2 = None
        if step.spam and nxt is not None:
            det2 = vision.make_detector(nxt)
            g2 = self._grabber(nxt.rect())
            st2 = StepStat(index=idx + 1, name=nxt.name, action=nxt.action)

        started = time.perf_counter()
        px, py = step.point_xy()
        last_act = 0.0
        last_pre = 0.0
        hits = 0
        want = int(step.repeat)
        acting = False
        quiet_frames = 0
        max_ops = 240
        try:
            while not self._stop.is_set():
                if not self._check_limits(cfg, self._t0):
                    self._stop.set()
                    return st, None
                t_grab = time.perf_counter()
                img = g.grab()
                st.grabbed += 1
                hit, score = det.detect(img)
                st.best = max(st.best, score)
                self.live_score = score
                self.live_score_by_step[idx] = score
                if st.grabbed % 16 == 1:
                    el = time.perf_counter() - started
                    self.live_fps = st.grabbed / el if el > 0 else 0.0

                fg_ok = (cfg.dry_run or self.foreground_state(cfg)[0])

                if hit and not acting:
                    acting = True
                    if st.waited == 0.0:
                        st.waited = time.perf_counter() - started
                        self.live_hint = "命中，执行动作"
                        self.log("ok", f"步骤{idx + 1} 命中 · {det.mode} {score:.3f} · "
                                       f"守候 {st.waited:.3f}s")

                # 预热：按钮不换色也能靠"反复戳"抢（默认关，丑但有效）
                if (step.pre_click and not acting and fg_ok
                        and time.perf_counter() - last_pre >= step.pre_click_interval):
                    last_pre = time.perf_counter()
                    st.clicks += self._perform(step, cfg, px, py, 1, idx)

                # 连点刹车：命中后按钮又变回"不达标"，说明界面已经变了
                if acting and not hit:
                    quiet_frames += 1
                    if (det2 is not None and quiet_frames >= 12
                            and st.clicks >= max(2, step.clicks)):
                        st.ok = True
                        st.hits = max(1, hits)
                        self.log("info", f"步骤{idx + 1} 按钮已恢复原色，停止连点"
                                         f"（已注入 {st.clicks} 次）")
                        return st, None
                else:
                    quiet_frames = 0
                if st.clicks >= max_ops and det2 is not None:
                    self.log("warn", f"步骤{idx + 1} 已达单步上限 {max_ops} 次，停止")
                    st.ok = True
                    return st, None

                if hit:
                    # ---------- 命中：动手 ----------
                    x, y = self._resolve_point(step, det, region)
                    if fg_ok and time.perf_counter() - last_act >= max(
                            0.0, step.click_interval if step.spam else 0.0):
                        last_act = time.perf_counter()
                        n = 1 if (acting and st.hits > 0) else max(1, step.clicks)
                        if step.spam and nxt is not None:
                            n = max(1, step.clicks) if st.clicks == 0 else 1
                        st.clicks += self._perform(step, cfg, x, y, n, idx)
                        st.react = st.react or (time.perf_counter() - t_grab)
                    hits += 1
                    st.hits = hits
                    st.ok = True

                    if want and hits >= want and not (step.spam and det2 is not None):
                        if step.action in ("wait",):
                            time.sleep(max(0.0, step.settle))
                        return st, None

                    if step.spam and det2 is not None:
                        # 连点同时盯下一步
                        if step.action not in ("click", "right", "double"):
                            # 非点击类动作没法"连点等待"，直接按普通节奏
                            pass
                        img2 = g2.grab()
                        st2.grabbed += 1
                        hit2, score2 = det2.detect(img2)
                        st2.best = max(st2.best, score2)
                        self.live_score_by_step[idx + 1] = score2
                        if hit2:
                            cx, cy = self._resolve_point(nxt, det2, nxt.rect())
                            t1 = time.perf_counter()
                            m = max(1, nxt.clicks)
                            st2.clicks += self._perform(nxt, cfg, cx, cy, m, idx + 1)
                            st2.react = time.perf_counter() - t1
                            st2.ok = True
                            st2.hits = 1
                            st2.waited = time.perf_counter() - started
                            self.log("ok", f"步骤{idx + 2} 命中 · {det2.mode} {score2:.3f} → "
                                           f"{nxt.summary()}")
                            if nxt.settle > 0:
                                time.sleep(nxt.settle)
                            return st, st2
                        if step.timeout > 0 and time.perf_counter() - started > step.timeout:
                            self.log("warn", f"步骤{idx + 1} 连点超时 {step.timeout:g}s，"
                                             f"下一步没出现")
                            return st, None
                        if step.cooldown > 0:
                            time.sleep(step.cooldown)
                        continue

                    if step.verify:
                        self._verify(idx, step, det, g, st, cfg)
                    if step.settle > 0:
                        time.sleep(step.settle)
                    if want == 0:
                        # 常驻：命中后继续守候（挂机连点 / 持续监控）
                        time.sleep(max(0.0, step.cooldown))
                        continue
                    return st, None

                if step.timeout > 0 and time.perf_counter() - started > step.timeout:
                    st.waited = time.perf_counter() - started
                    self.log("warn", f"步骤{idx + 1} 超时 {step.timeout:g}s · "
                                     f"峰值 {st.best:.3f}（阈值 {det.threshold:.3f}）")
                    return st, None

                if cfg.poll_interval > 0:
                    time.sleep(cfg.poll_interval)

            self.log("warn", f"步骤{idx + 1} 被手动中止")
            return st, None
        finally:
            st.waited = st.waited or (time.perf_counter() - started)
            if not st.ok and st.grabbed == 0:
                st.ok = False

    # ------------------------------------------------------------------ 校验
    def _verify(self, idx: int, step: Step, det, g: Grabber, st: StepStat,
                cfg: Config) -> None:
        # 校验补做只对点击类动作：按键 / 打字 / 滚轮重复补做会造成重复输入
        if step.action not in ("click", "double", "right"):
            return
        x, y = step.point_xy()
        for i in range(max(0, step.max_retries)):
            time.sleep(max(0.03, step.settle))
            try:
                still, score = det.detect(g.grab())
            except Exception:
                return
            if not still:
                self.log("info", f"步骤{idx + 1} 校验通过（得分归零 {score:.3f}）")
                return
            n = max(1, step.clicks)
            st.clicks += self._perform(step, cfg, x, y, n, idx)
            self.log("warn", f"步骤{idx + 1} 校验未过（仍 {score:.3f}），补做第 {i + 1} 次")
        self.log("warn", f"步骤{idx + 1} 补做次数用尽")

    # ------------------------------------------------------------------ 自检
    def _self_check(self, step: Step) -> None:
        try:
            img = self._grabber(step.rect()).grab()
            m = float(img.mean())
            if m < 0.5:
                self.log("warn", "监视区域抓到全黑：请把游戏改成「无边框窗口 / 窗口化」，"
                                 "独占全屏抓不到画面")
            else:
                self.log("info", f"抓屏自检通过（区域平均亮度 {m:.0f}）")
        except Exception as exc:
            self.log("warn", f"抓屏自检失败：{exc}")
        if not actions.is_click_like(step.action):
            return
        try:
            px, py = step.point_xy()
            inputs.move_to(px, py)
            if not inputs.cursor_ok(px, py):
                cx, cy = inputs.cursor_pos()
                self.log("error", f"光标到不了动作点 ({px},{py})，实际停在 ({cx},{cy})。"
                                  f"多半是游戏在捕获鼠标——把游戏切窗口化/无边框再试")
            else:
                self.log("info", f"光标可到动作点 ({px},{py})")
        except Exception as exc:
            self.log("info", f"光标自检跳过（{type(exc).__name__}）")

    def _calibrate(self, step: Step, cfg: Config) -> None:
        """开局校准：此刻目标已经出现（说明开晚了），把动作点对到它中心。"""
        if not self.foreground_state(cfg)[0]:
            self.log("info", "自动定位跳过：前台不是目标程序")
            return
        label = {"bright": "亮度判定", "always": "始终命中", "text": "识字判定"}.get(
            step.mode, step.mode)
        if step.mode in ("bright", "always", "text"):
            self.log("info", f"自动定位跳过：{label}不找目标块，沿用配置坐标")
            return
        try:
            blocks = self.scan_targets(step, min_area=400)
        except Exception as exc:
            self.log("info", f"自动定位跳过（{type(exc).__name__}）")
            return
        if not blocks:
            self.log("info", "自动定位：当前屏幕上没找到目标（还没出现是正常现象），"
                             "沿用配置坐标")
            return
        px, py = step.point_xy()
        best = min(blocks, key=lambda b: (b[0] + b[2] / 2 - px) ** 2 +
                                      (b[1] + b[3] / 2 - py) ** 2)
        bx, by, bw, bh = best[0], best[1], best[2], best[3]
        cx, cy = bx + bw // 2, by + bh // 2
        dist = ((cx - px) ** 2 + (cy - py) ** 2) ** 0.5
        if dist > 700:
            self.log("info", f"自动定位：最近的候选在 ({cx},{cy})，离配置点 "
                             f"{dist:.0f}px 太远，忽略")
            return
        step.click_point = [cx, cy]
        self.log("ok", f"自动定位：({bx},{by}) {bw}×{bh} → 动作点改为 ({cx},{cy})")

    # ------------------------------------------------------------------ 采集
    def probe(self, step: Step, times: int = 12, interval: float = 0.03) -> dict:
        det = vision.make_detector(step)
        scores = []
        with Grabber(step.rect()) as g:
            for _ in range(max(1, times)):
                img = g.grab()
                try:
                    _, s = det.detect(img)
                except Exception:
                    s = 0.0
                scores.append(float(s))
                time.sleep(interval)
            last = g.grab_copy()
        mc = vision.mean_color(last)
        lo, hi = min(scores), max(scores)
        mode = step.mode
        if mode in ("green", "color", "point"):
            suggest = max(0.002, lo * 0.6) if hi - lo < 0.02 else (lo + hi) / 2
            if mode == "point":
                suggest = 0.5
        elif mode == "bright":
            suggest = max(0.05, min(0.98, (lo + hi) / 2))
        elif mode == "template":
            suggest = max(0.5, min(0.95, lo * 0.92)) if hi > 0 else 0.7
        elif mode == "text":
            suggest = 1.0
        else:
            suggest = max(0.005, lo * 0.6) if hi - lo < 0.02 else (lo + hi) / 2
        sx, sy = step.sample_xy()
        rel = (max(0, min(last.shape[1] - 1, sx - step.rect()[0])),
               max(0, min(last.shape[0] - 1, sy - step.rect()[1])))
        return {
            "scores": scores, "min": lo, "max": hi,
            "avg": sum(scores) / len(scores),
            "brightness": vision.brightness(last),
            "bgr": {"b": mc[0], "g": mc[1], "r": mc[2]},
            "rgb": vision.patch_rgb(last, rel[0], rel[1], 2),
            "sample_rgb": vision.patch_rgb(last, rel[0], rel[1], 2),
            "suggest": suggest,
            "image": last,
            "text": getattr(det, "last_text", "") or "",
            "ready": bool(det.ready),
            "error": getattr(det, "error", "") or "",
        }

    # ------------------------------------------------------------------ 自动定位
    @staticmethod
    def scan_buttons(min_area: int = 600):
        """全屏扫绿色横条按钮（兼容 v1）。返回屏幕坐标 [(x,y,w,h,area,ratio)]。"""
        from .capture import grab_region
        vx, vy, vw, vh = winapi.virtual_screen()
        img = grab_region((vx, vy, vw, vh))
        blocks = vision.find_green_blocks(img, min_area=min_area)
        return [(x + vx, y + vy, w, h, area, ratio)
                for (x, y, w, h, area, ratio) in blocks]

    @staticmethod
    def scan_targets(step: Step, min_area: int = 400):
        """按步骤自己的判定方式全屏找目标，返回屏幕坐标 [(x,y,w,h,area,ratio)]。"""
        from .capture import grab_region
        vx, vy, vw, vh = winapi.virtual_screen()
        img = grab_region((vx, vy, vw, vh))
        mode = step.mode
        if mode == "template":
            try:
                tpl = vision.load_template(step.template)
            except Exception:
                return []
            hits = vision.find_template_matches(img, tpl, max(0.5, step.threshold), top=8)
            return [(x + vx, y + vy, w, h, w * h, 1.0) for (x, y, w, h, s) in hits]
        if mode in ("color", "point"):
            blocks = vision.find_color_blocks(img, step.color_rgb(), step.tol,
                                              min_area=min_area)
        elif mode == "bright":
            return []
        else:
            blocks = vision.find_green_blocks(img, min_area=min_area,
                                              min_g=step.min_g, diff_r=step.diff_r,
                                              diff_b=step.diff_b)
        return [(x + vx, y + vy, w, h, area, ratio)
                for (x, y, w, h, area, ratio) in blocks]


def _parse_clock(text: str) -> tuple[float | None, str, bool]:
    """把 "HH:MM[:SS[.mmm]]" 解析成下一个该时刻的时间戳。

    返回 (时间戳, 规范化文本, 是否顺延到了明天)；看不懂返回 (None, "", False)。
    """
    raw = (text or "").strip().replace("：", ":").replace(".", ":")
    parts = [p for p in raw.split(":") if p != ""]
    if len(parts) < 2 or len(parts) > 3:
        return None, "", False
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None, "", False
    hour, minute = nums[0], nums[1]
    sec = nums[2] if len(nums) == 3 else 0
    if not (0 <= hour < 24 and 0 <= minute < 60 and 0 <= sec < 60):
        return None, "", False
    now = time.localtime()
    target = time.mktime((now.tm_year, now.tm_mon, now.tm_mday,
                          hour, minute, sec, 0, 0, -1))
    late = target <= time.time() + 0.02
    if late:
        target += 86400
    label = f"{hour:02d}:{minute:02d}" + (f":{sec:02d}" if len(nums) == 3 else "")
    return target, label, late


def _split(raw: str) -> list[str]:
    if not raw:
        return []
    text = raw.replace("，", ",").replace("|", ",").replace(";", ",")
    return [k.strip().lower() for k in text.split(",") if k.strip()]
