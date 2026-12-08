"""系统自带 OCR（Windows.Media.Ocr）：把监视区域里的文字读出来。

为什么用它：
  * 免费、离线、不装第三方包，中文/英文都走系统语言包；
  * 小区域实测 2~30ms（260×70），比 pytesseract 快一个数量级；
  * 抢购场景里"价格 1280 → 我只要 1200 以下"这种判断，靠颜色做不出来，
    靠模板要穷举所有数字，只有认字能解决。

什么时候不要用它：
  * 热路径（"灰变绿就点"那种几十毫秒的窗口）——OCR 单帧 2~30ms 且
    对压缩/描边/半透明敏感，颜色判定 0.06ms 且更稳；
  * 靠它认中文按钮文字——实测系统 OCR 会把"配置"读成"配 首"，
    按文字点按钮不如截模板图（template）可靠。

模式（写进「判定文字」里）：
    1280           文本包含
    /^1\d{3}$/     正则
    >=1000         数值比较（取识别结果里第一个数字）
    <=5            倒计时守候
"""
from __future__ import annotations

import asyncio
import re
import threading

import numpy as np

_engine_lock = threading.Lock()
_engines: dict[str, object] = {}
_probe: str | None = None          # None = 还没探测；"" = 可用；其它 = 原因
_langs: list[str] = []


def _imports():
    from winsdk.windows.graphics.imaging import (BitmapAlphaMode,
                                                 BitmapPixelFormat,
                                                 SoftwareBitmap)
    from winsdk.windows.globalization import Language
    from winsdk.windows.media.ocr import OcrEngine
    from winsdk.windows.security.cryptography import CryptographicBuffer
    return (OcrEngine, Language, SoftwareBitmap, BitmapPixelFormat,
            BitmapAlphaMode, CryptographicBuffer)


async def _await_op(op):
    return await op


def available() -> str:
    """空串表示可用；否则返回不可用的原因（给界面提示用）。"""
    global _probe, _langs
    if _probe is not None:
        return _probe
    try:
        OcrEngine, *_ = _imports()
        names = []
        for lang in OcrEngine.available_recognizer_languages:
            tag = getattr(lang, "language_tag", "") or ""
            if tag:
                names.append(tag)
        _langs = names
        if not names:
            _probe = "系统没装任何 OCR 语言包（设置 → 时间和语言 → 语言里加一个）"
        else:
            _probe = ""
    except Exception as exc:
        _probe = f"系统 OCR 不可用：{exc}"
    return _probe


def languages() -> list[str]:
    available()
    return list(_langs)


def pick_language(want: str = "") -> str:
    """选语言：指定的优先，其次中文，再其次系统第一个。"""
    names = languages()
    if want and want in names:
        return want
    for name in names:
        if name.lower().startswith("zh"):
            return name
    return names[0] if names else ""


def _engine(lang: str):
    key = lang or ""
    with _engine_lock:
        got = _engines.get(key)
        if got is not None:
            return got
        OcrEngine, Language, *_ = _imports()
        eng = None
        if key:
            try:
                eng = OcrEngine.try_create_from_language(Language(key))
            except Exception:
                eng = None
        if eng is None:
            eng = OcrEngine.try_create_from_user_profile_languages()
        if eng is None:
            raise RuntimeError("创建 OCR 引擎失败（语言包缺失？）")
        _engines[key] = eng
        return eng


def recognize(img_bgr: np.ndarray, lang: str = "") -> str:
    """识别 BGR 图里的文字，返回按行拼好的字符串（失败返回空串）。"""
    if img_bgr is None or img_bgr.size == 0:
        return ""
    err = available()
    if err:
        raise RuntimeError(err)
    _, _, SoftwareBitmap, BitmapPixelFormat, BitmapAlphaMode, CryptoBuffer = _imports()
    h, w = img_bgr.shape[:2]
    if h < 8 or w < 8:
        return ""
    bgra = np.dstack([img_bgr, np.full((h, w), 255, np.uint8)]).copy()
    buf = CryptoBuffer.create_from_byte_array(bytes(bgra.tobytes()))
    sb = SoftwareBitmap.create_copy_from_buffer(
        buf, BitmapPixelFormat.BGRA8, w, h, BitmapAlphaMode.PREMULTIPLIED)
    eng = _engine(pick_language(lang))
    res = asyncio.run(_await_op(eng.recognize_async(sb)))
    lines = [line.text for line in res.lines]
    return "\n".join(lines)


# ------------------------------------------------------------------ 比对
_RE_RX = re.compile(r"^/(.*)/([imsu]*)$")
_RE_NUM = re.compile(r"^\s*(<=|>=|!=|==|<|>)\s*(-?\d+(?:\.\d+)?)\s*$")
_RE_FIRST_NUM = re.compile(r"-?\d+(?:[.,]\d+)?")


_RE_THOUSANDS = re.compile(r"(?<=\d),(?=\d{3}(?!\d))")


def _flat(text: str) -> str:
    """全角转半角 + 去全部空白 + 去千分位逗号。

    顺序很重要：OCR 常把「1,280」读成「1 ， 280」（数字和逗号之间带空格），
    **必须先去掉空格再删千分位逗号**，否则 \d,\d 这种模式永远匹配不上。
    """
    t = (text or "").replace("\u3000", " ")
    t = t.replace("，", ",").replace("：", ":").replace("。", ".")
    t = re.sub(r"\s+", "", t)
    return _RE_THOUSANDS.sub("", t)


def _norm(text: str, ignore_case: bool = True) -> str:
    """把 OCR 文本压平：去空白、全角标点转半角、去千分位逗号。

    系统 OCR 给中文经常带空格（「立 即 购 买」），不去空格就永远匹配不上；
    价格会读成「1,280」，不把逗号去掉就搜不到「1280」。
    """
    t = _flat(text)
    return t.lower() if ignore_case else t


def parse_pattern(pattern: str) -> tuple[str, str]:
    """返回 (种类, 内容)，种类 ∈ ('regex', 'number', 'text')。"""
    p = (pattern or "").strip()
    m = _RE_RX.match(p)
    if m and p.startswith("/") and p.count("/") >= 2:
        return "regex", m.group(1)
    if _RE_NUM.match(p):
        return "number", p
    return "text", p


def match_text(text: str, pattern: str, ignore_case: bool = True) -> tuple[bool, float, str]:
    """返回 (是否命中, 相似度 0~1, 说明)。"""
    import difflib

    kind, body = parse_pattern(pattern)
    raw = (text or "").replace("\n", " ")
    if kind == "regex":
        if not body:
            return False, 0.0, "没写正则"
        try:
            hit = re.search(body, raw, re.I if ignore_case else 0) is not None
        except re.error as exc:
            return False, 0.0, f"正则写错了：{exc}"
        return hit, (1.0 if hit else 0.0), ("匹配" if hit else "不匹配")
    if kind == "number":
        m = _RE_NUM.match((pattern or "").strip())
        op, want = m.group(1), float(m.group(2))
        flat = _flat(raw or "")
        nums: list[float] = []
        for token in _RE_FIRST_NUM.findall(flat):
            try:
                nums.append(float(token))
            except ValueError:
                pass
        if not nums:
            return False, 0.0, "没读出数字"
        # 「0:05」这种倒计时会读出 0 和 5 两个数：<= 取最小、>= 取最大，
        # 让语义符合人的直觉（"还剩不到 5 秒"）。
        if op in ("<", "<="):
            got = min(nums)
        elif op in (">", ">="):
            got = max(nums)
        else:
            got = nums[0]
        cmp = {"<": got < want, "<=": got <= want, ">": got > want,
               ">=": got >= want, "==": got == want, "!=": got != want}
        ok = any(cmp.values()) if op in ("==", "!=") else cmp[op]
        shown = "/".join(f"{n:g}" for n in nums[:4])
        return ok, (1.0 if ok else 0.0), f"读到 {shown}，要求 {op}{want:g}"
    want = _norm(body, ignore_case)
    got = _norm(raw, ignore_case)
    if not want:
        return False, 0.0, "没写要匹配的文字"
    if want in got:
        return True, 1.0, f"命中「{body}」"
    # 纯数字内容按「数字串」比：OCR 常把 1280 读成「乁 280」「128O」之类，
    # 只要读出来的任一数字与目标相等就算命中，比整体相似度靠谱得多。
    if want.isdigit():
        for token in _RE_FIRST_NUM.findall(_flat(raw)):
            if token == want:
                return True, 1.0, f"命中数字「{body}」"
    ratio = float(difflib.SequenceMatcher(None, want, got).ratio())
    return False, ratio, f"没找到「{body}」"
