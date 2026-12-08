"""判定层：把一小块 BGR 图变成一个 0~1 的分数，或直接给出命中/未命中。

八种判定方式（对应界面「判定方式」下拉框）：

  green     绿色亮块占比        —— 抢购按钮"由灰变绿"最省事的方式
  color     指定颜色占比        —— 任意颜色（蓝色按钮、红色血条、黄色高亮）
  point     采样点颜色          —— 只看一个小点的颜色，极快极准（进度条、指示灯）
  template  模板图片相似度      —— 图标、文字、按钮样式（办公里认"确定"按钮最好用）
  diff      画面变化            —— 参考帧差异，用来抓"弹窗出现了"
  bright    整体亮度            —— 页面变白/闪屏
  text      识别文字 / 数字      —— 系统自带 OCR，读价格、倒计时、血量
  always    立刻命中            —— 录制回放专用，不看画面只按顺序执行

为什么抢购不用 OCR：
  系统 OCR 一轮 2~30ms，而"解锁瞬间"的窗口只有几十毫秒；按钮从灰变绿是
  **颜色**事件，数像素（0.06ms）比认字快两个数量级，也更稳。OCR 留给
  「价格低于 1000 再买」「倒计时剩 5 秒再动手」这类低频判断。
"""
from __future__ import annotations

import os

import numpy as np

try:
    import cv2
except Exception:  # pragma: no cover - 没有 cv2 时只用 numpy 通路
    cv2 = None

MODES = ("green", "color", "point", "template", "diff", "bright", "text",
         "always")
MODE_LABELS = {
    "green": "绿色亮块占比",
    "color": "指定颜色占比",
    "point": "采样点颜色",
    "template": "模板图片",
    "diff": "画面变化",
    "bright": "整体亮度",
    "text": "识别文字 / 数字",
    "always": "立刻命中",
}


# ----------------------------------------------------------------- 颜色判定
def green_ratio(img: np.ndarray, min_g: int = 90, diff_r: int = 20,
                diff_b: int = 8, stride: int = 1) -> float:
    """返回"看起来是绿/青色亮块"的像素占比（BGR 输入）。

    纯整数运算，避免 float 临时数组；stride>1 时跳采样进一步提升速度。
    """
    sub = img[::stride, ::stride] if stride > 1 else img
    g = sub[:, :, 1].astype(np.int16)
    r = sub[:, :, 2].astype(np.int16)
    b = sub[:, :, 0].astype(np.int16)
    m = g >= min_g
    m &= (g - r) >= diff_r
    m &= (g - b) >= diff_b
    return float(np.count_nonzero(m)) / float(m.size)


def color_ratio(img: np.ndarray, rgb, tol: int = 32, stride: int = 1) -> float:
    """返回"接近目标颜色（RGB）"的像素占比。tol 是每个通道允许的最大偏差。"""
    sub = img[::stride, ::stride] if stride > 1 else img
    r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])
    t = max(1, int(tol))
    dr = np.abs(sub[:, :, 2].astype(np.int16) - r)
    dg = np.abs(sub[:, :, 1].astype(np.int16) - g)
    db = np.abs(sub[:, :, 0].astype(np.int16) - b)
    m = (dr <= t) & (dg <= t) & (db <= t)
    return float(np.count_nonzero(m)) / float(m.size)


def red_ratio(img: np.ndarray, min_r: int = 90, stride: int = 1) -> float:
    sub = img[::stride, ::stride] if stride > 1 else img
    r = sub[:, :, 2].astype(np.int16)
    g = sub[:, :, 1].astype(np.int16)
    b = sub[:, :, 0].astype(np.int16)
    m = r >= min_r
    m &= (r - g) >= 30
    m &= (r - b) >= 30
    return float(np.count_nonzero(m)) / float(m.size)


def mean_color(img: np.ndarray) -> tuple[float, float, float]:
    """返回 (b, g, r) 均值。"""
    flat = img.reshape(-1, 3).astype(np.float32).mean(axis=0)
    return float(flat[0]), float(flat[1]), float(flat[2])


def brightness(img: np.ndarray) -> float:
    """0~255 的平均亮度（用 G 通道近似，够快）。"""
    return float(img[:, :, 1].mean())


def patch_rgb(img: np.ndarray, x: int, y: int, radius: int = 1) -> tuple[int, int, int]:
    """取 (x,y) 附近 (2r+1)² 的 RGB 均值。取均值比取单点抗噪，也方便界面取色。"""
    h, w = img.shape[:2]
    x = max(0, min(w - 1, int(x)))
    y = max(0, min(h - 1, int(y)))
    r = max(0, int(radius))
    x0, x1 = max(0, x - r), min(w, x + r + 1)
    y0, y1 = max(0, y - r), min(h, y + r + 1)
    patch = img[y0:y1, x0:x1].reshape(-1, 3).astype(np.float32).mean(axis=0)
    return int(round(patch[2])), int(round(patch[1])), int(round(patch[0]))


def point_match(img: np.ndarray, x: int, y: int, rgb, tol: int = 32,
                radius: int = 1) -> tuple[bool, float, tuple[int, int, int]]:
    """采样点判定。返回 (是否命中, 分数, 实测 RGB)。分数只在命中时为 1。"""
    got = patch_rgb(img, x, y, radius)
    dist = max(abs(got[0] - int(rgb[0])), abs(got[1] - int(rgb[1])),
               abs(got[2] - int(rgb[2])))
    return dist <= max(1, int(tol)), (1.0 if dist <= max(1, int(tol)) else 0.0), got


# ----------------------------------------------------------------- 模板匹配
def load_template(path: str) -> np.ndarray:
    if not os.path.exists(path):
        raise FileNotFoundError(path)
    if cv2 is not None:
        img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is None:
            raise ValueError(f"无法读取图片：{path}")
        return img
    from PIL import Image

    return np.array(Image.open(path).convert("RGB"))[:, :, ::-1].copy()


def save_image(path: str, img_bgr: np.ndarray) -> str:
    """BGR 图存盘（支持中文路径）。"""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if cv2 is not None:
        ok, buf = cv2.imencode(os.path.splitext(path)[1] or ".png", img_bgr)
        if not ok:
            raise OSError("编码图片失败")
        buf.tofile(path)
        return path
    from PIL import Image

    Image.fromarray(img_bgr[:, :, ::-1]).save(path)
    return path


def match_template(img: np.ndarray, tpl: np.ndarray) -> tuple[float, tuple[int, int]]:
    """返回 (最高相关度, 中心点)。区域比模板小时返回 0。"""
    if tpl is None or img.shape[0] < tpl.shape[0] or img.shape[1] < tpl.shape[1]:
        return 0.0, (0, 0)
    if cv2 is not None:
        res = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
        _, mx, _, loc = cv2.minMaxLoc(res)
        cx = loc[0] + tpl.shape[1] // 2
        cy = loc[1] + tpl.shape[0] // 2
        return float(mx), (int(cx), int(cy))
    return 0.0, (0, 0)


def find_template_matches(img: np.ndarray, tpl: np.ndarray,
                          threshold: float = 0.7, top: int = 8) -> list[tuple]:
    """全图找模板，返回 [(x, y, w, h, score)]（x,y 为左上角）。"""
    if tpl is None or img is None:
        return []
    h, w = img.shape[:2]
    th, tw = tpl.shape[:2]
    if h < th or w < tw or cv2 is None:
        return []
    res = cv2.matchTemplate(img, tpl, cv2.TM_CCOEFF_NORMED)
    ys, xs = np.where(res >= float(threshold))   # np.where 返回 (行, 列)
    out = []
    for y, x in zip(ys.tolist(), xs.tolist()):
        out.append((int(x), int(y), int(tw), int(th), float(res[y, x])))
    out.sort(key=lambda t: -t[4])
    # 去掉互相重叠的（NMS，阈值 0.5）
    kept: list[tuple] = []
    for box in out:
        bx, by, bw, bh, _ = box
        cx, cy = bx + bw / 2, by + bh / 2
        if any(abs(cx - (k[0] + k[2] / 2)) < bw * 0.5 and
               abs(cy - (k[1] + k[3] / 2)) < bh * 0.5 for k in kept):
            continue
        kept.append(box)
        if len(kept) >= top:
            break
    return kept


# ----------------------------------------------------------------- 变化判定
class Signature:
    """把一张图压成 BLOCK×BLOCK 的均值描述子，用于"画面是否变了"。

    比逐像素差更抗锯齿/动画抖动，且比较只要 576 次乘加（微秒级）。
    """

    BLOCK = 24

    def __init__(self, img: np.ndarray):
        if cv2 is not None:
            small = cv2.resize(img, (self.BLOCK, self.BLOCK),
                               interpolation=cv2.INTER_AREA)
        else:
            h, w = img.shape[:2]
            ys = np.linspace(0, h, self.BLOCK + 1).astype(int)
            xs = np.linspace(0, w, self.BLOCK + 1).astype(int)
            small = np.zeros((self.BLOCK, self.BLOCK, 3), np.float32)
            for i in range(self.BLOCK):
                for j in range(self.BLOCK):
                    small[i, j] = img[ys[i]:ys[i + 1], xs[j]:xs[j + 1]].reshape(-1, 3).mean(0)
        vec = np.asarray(small, np.float32).reshape(-1)
        norm = float(np.linalg.norm(vec)) or 1.0
        self.vec = vec / norm

    def score(self, other: "Signature") -> float:
        """1.0 = 完全相同，0 = 无关。"""
        return float(np.clip(self.vec @ other.vec, 0.0, 1.0))


class DiffTracker:
    """与上一帧比较；变化超过阈值说明画面动了（例如弹窗出现）。"""

    def __init__(self, threshold: float = 0.02):
        self.threshold = threshold
        self.prev: Signature | None = None

    def feed(self, img: np.ndarray) -> float:
        cur = Signature(img)
        if self.prev is None:
            self.prev = cur
            return 0.0
        delta = 1.0 - cur.score(self.prev)
        self.prev = cur
        return delta


# ----------------------------------------------------------------- 判定器
class Detector:
    """把一个 Step 的判定参数编译成可复用的判定器。

    detect(img) -> (hit, score)，score 用来画实时进度条。
    """

    def __init__(self, mode: str = "green", threshold: float = 0.05,
                 invert: bool = False, stride: int = 1,
                 min_g: int = 90, diff_r: int = 25, diff_b: int = 12,
                 color=(60, 220, 120), tol: int = 32,
                 point: tuple[int, int] | None = None,
                 template_path: str = "", reference_path: str = "",
                 text_pattern: str = "", ocr_lang: str = ""):
        self.mode = mode if mode in MODES else "green"
        self.threshold = float(threshold)
        self.invert = bool(invert)
        self.stride = max(1, int(stride))
        self.min_g = int(min_g)
        self.diff_r = int(diff_r)
        self.diff_b = int(diff_b)
        self.color = tuple(int(v) for v in (color or (60, 220, 120)))[:3]
        self.tol = int(tol)
        self.point = point
        self.template = None
        self.ref: Signature | None = None
        self.last_score = 0.0
        self.last_point = (0, 0)
        self.last_rgb = (0, 0, 0)
        self._tracker = DiffTracker()
        self.text_pattern = str(text_pattern or "")
        self.ocr_lang = str(ocr_lang or "")
        self.last_text = ""
        self.error = ""

        if self.mode == "template":
            if not template_path:
                self.error = "还没选模板图片"
            try:
                if template_path:
                    self.template = load_template(template_path)
            except Exception as exc:
                self.error = f"模板读不了：{exc}"
        if self.mode == "diff" and reference_path:
            try:
                self.ref = Signature(load_template(reference_path))
            except Exception:
                self.ref = None

    @property
    def ready(self) -> bool:
        if self.mode == "template":
            return self.template is not None
        if self.mode == "text":
            if not self.text_pattern.strip():
                self.error = "还没写要识别的文字"
                return False
            from . import ocr
            err = ocr.available()
            if err:
                self.error = err
                return False
        return True

    # ------------------------------------------------------------------
    def detect(self, img: np.ndarray) -> tuple[bool, float]:
        mode = self.mode
        if mode == "always":
            # 回放专用：不看不判断，第一帧就命中，靠 action=wait / settle 控制节奏
            self.last_score = 1.0
            return True, 1.0
        if mode == "green":
            s = green_ratio(img, self.min_g, self.diff_r, self.diff_b, self.stride)
            hit = s >= self.threshold
        elif mode == "color":
            s = color_ratio(img, self.color, self.tol, self.stride)
            hit = s >= self.threshold
        elif mode == "point":
            x, y = self.point or (img.shape[1] // 2, img.shape[0] // 2)
            hit, s, got = point_match(img, x, y, self.color, self.tol)
            self.last_rgb = got
        elif mode == "bright":
            s = brightness(img) / 255.0
            hit = s >= self.threshold
        elif mode == "template":
            s, pt = match_template(img, self.template)
            self.last_point = pt
            hit = s >= self.threshold
        elif mode == "diff":
            if self.ref is not None:
                s = 1.0 - Signature(img).score(self.ref)
            else:
                s = self._tracker.feed(img)
            hit = s >= self.threshold
        elif mode == "text":
            from . import ocr
            if not self.text_pattern.strip():
                s, hit = 0.0, False
                self.error = "还没写要识别的文字"
            else:
                try:
                    raw = ocr.recognize(img, self.ocr_lang)
                    self.last_text = raw
                    hit, s, _note = ocr.match_text(raw, self.text_pattern)
                except Exception as exc:
                    self.last_text = ""
                    s, hit = 0.0, False
                    self.error = f"识别失败：{exc}"
        else:
            raise ValueError(f"未知判定方式：{mode}")
        self.last_score = s
        if self.invert:
            hit = not hit
            s = 1.0 - s
        return hit, s

    def snapshot_reference(self, img: np.ndarray) -> None:
        self.ref = Signature(img)

    def describe(self) -> str:
        inv = "（取反）" if self.invert else ""
        if self.mode == "green":
            return f"绿色占比 ≥ {self.threshold:.2f}{inv}"
        if self.mode == "color":
            return f"颜色 {self.color} ±{self.tol} 占比 ≥ {self.threshold:.2f}{inv}"
        if self.mode == "point":
            return f"采样点颜色 {self.color} ±{self.tol}{inv}"
        if self.mode == "bright":
            return f"亮度 ≥ {self.threshold:.2f}{inv}"
        if self.mode == "template":
            return f"模板相关度 ≥ {self.threshold:.2f}{inv}"
        if self.error:
            return f"画面变化（模板异常：{self.error}）"
        return f"画面变化 ≥ {self.threshold:.3f}{inv}"


def make_detector(step) -> Detector:
    return Detector(
        mode=getattr(step, "mode", "green"),
        threshold=getattr(step, "threshold", 0.05),
        invert=getattr(step, "invert", False),
        stride=getattr(step, "stride", 1),
        min_g=getattr(step, "min_g", 90),
        diff_r=getattr(step, "diff_r", 25),
        diff_b=getattr(step, "diff_b", 12),
        color=getattr(step, "color", (60, 220, 120)),
        tol=getattr(step, "tol", 32),
        point=_point_of(step),
        template_path=getattr(step, "template", ""),
        reference_path=getattr(step, "reference", ""),
        text_pattern=getattr(step, "text_pattern", ""),
        ocr_lang=getattr(step, "ocr_lang", ""),
    )


def _point_of(step):
    """采样点：空 = 区域中心；否则是区域内的相对坐标。"""
    pt = getattr(step, "point", None) or []
    if len(pt) >= 2:
        return int(pt[0]), int(pt[1])
    return None


# ----------------------------------------------------------------- 自动定位
def green_mask(img: np.ndarray, min_g: int = 90, diff_r: int = 25,
               diff_b: int = 12) -> np.ndarray:
    """返回 uint8 掩码（255=绿/青色亮块）。"""
    g = img[:, :, 1].astype(np.int16)
    r = img[:, :, 2].astype(np.int16)
    b = img[:, :, 0].astype(np.int16)
    m = (g >= min_g) & ((g - r) >= diff_r) & ((g - b) >= diff_b)
    return (m.astype(np.uint8) * 255)


def color_mask(img: np.ndarray, rgb, tol: int = 32) -> np.ndarray:
    r, g, b = int(rgb[0]), int(rgb[1]), int(rgb[2])
    t = max(1, int(tol))
    m = ((np.abs(img[:, :, 2].astype(np.int16) - r) <= t) &
         (np.abs(img[:, :, 1].astype(np.int16) - g) <= t) &
         (np.abs(img[:, :, 0].astype(np.int16) - b) <= t))
    return (m.astype(np.uint8) * 255)


def find_blocks(mask: np.ndarray, min_area: int = 600, top: int = 8) -> list[tuple]:
    """在掩码里找"横条状色块"，返回 [(x,y,w,h,area,ratio)]，面积大的在前。"""
    h, w = mask.shape[:2]
    if cv2 is None:
        ys, xs = np.nonzero(mask)
        if xs.size < min_area:
            return []
        x0, x1 = int(xs.min()), int(xs.max())
        y0, y1 = int(ys.min()), int(ys.max())
        return [(x0, y0, x1 - x0 + 1, y1 - y0 + 1, int(xs.size),
                 float(xs.size) / float(max(1, (x1 - x0 + 1) * (y1 - y0 + 1))))]
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (17, 7))
    closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    n, _, stats, _ = cv2.connectedComponentsWithStats(closed, 8)
    out = []
    for i in range(1, n):
        x, y, bw, bh, area = (int(v) for v in stats[i])
        if area < min_area:
            continue
        if bw < 40 or bh < 14:          # 太细的当描边/装饰
            continue
        if bw / max(bh, 1) < 1.2:       # 按钮是横条，太方的多半是图标
            continue
        ratio = float(area) / float(bw * bh)
        out.append((x, y, bw, bh, area, ratio))
    out.sort(key=lambda t: -t[4])
    return out[:top]


def find_green_blocks(img: np.ndarray, min_area: int = 600,
                      min_g: int = 90, diff_r: int = 25, diff_b: int = 12,
                      top: int = 8):
    """在整屏图里找出所有"绿色按钮"矩形，按面积从大到小返回。"""
    return find_blocks(green_mask(img, min_g, diff_r, diff_b), min_area, top)


def find_color_blocks(img: np.ndarray, rgb, tol: int = 32, min_area: int = 600,
                      top: int = 8):
    return find_blocks(color_mask(img, rgb, tol), min_area, top)


def best_green_block(img: np.ndarray, min_area: int = 600):
    """最像"可点击绿色横条按钮"的那一块。"""
    blocks = find_green_blocks(img, min_area=min_area)
    if not blocks:
        return None
    return blocks[0]
