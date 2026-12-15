"""文本歌词模式：直接输入文字 → 音节级 Syllable 列表（不依赖乐谱 / 字幕）。

时间估算（文本模式不要求逐帧精确，够用即可）：

- **有音频**：在音频总长内按音节权重铺开，再用音频 RMS 包络的
  低能量低谷（换气 / 停顿）把「句与句」的边界吸过去；
- **没有音频**：按固定节奏模型估算（默认每个音节 ``DEFAULT_UNIT`` 秒，
  标点 / 句间留停顿）。

切分规则：

- 中文：一个字一个音节；
- 日文：假名一拍一个（拗音合在一起；促音、拨音、长音各占一拍），
  汉字一字一个音节（读音交给 pykakasi，一字多拍时在该字时长内均分）；
- 拉丁：空格分词；连写的罗马音（``amenonioini…``）按罗马音音节切开；
  英文词按整词（连字符可拆音节）；纯拉丁且带汉字/假名的行按所在行语言走；
- 标点 → 停顿；``ー - ～ ~`` → 延长前一个音节（不额外产生音节）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .g2p import _is_han, _is_hiragana, _is_katakana, _split_pinyin, _en_dict_morae
from .midi_parser import Syllable
from .romaji import _CONS, _KEYS

DEFAULT_UNIT = 0.28          # 没音频时：每个音节默认时长（秒）
PHRASE_GAP_UNITS = 0.9       # 句与句之间默认停顿（单位：音节时长）
BLANK_LINE_EXTRA = 0.6       # 空行额外停顿

# 标点 → 停顿（单位：音节时长）
_PAUSE_CHARS = {
    "，": 0.45, ",": 0.45, "、": 0.45, "；": 0.45, ";": 0.45,
    "：": 0.45, ":": 0.45, "。": 0.9, ".": 0.9,
    "！": 0.8, "!": 0.8, "？": 0.8, "?": 0.8,
    "…": 1.1, "‥": 0.8, "—": 0.45,
}
# 延长符：延长前一个音节
_EXT_CHARS = set("ー-－〜~～")
# 小假名：跟在前面假名后面拼成一个音节
_SMALL_KANA = set("ゃゅょぁぃぅぇぉゎャュョァィゥェォヮ")


@dataclass
class TextUnit:
    """一个音节（显示文本 + 拍数权重 + 后面跟的停顿）。"""

    text: str
    weight: float = 1.0
    pause_after: float = 0.0     # 单位：音节时长


@dataclass
class TextPhrase:
    """一行歌词（一句）。"""

    text: str
    units: list[TextUnit] = field(default_factory=list)
    gap_after: float = PHRASE_GAP_UNITS


# ---------------------------------------------------------------- 分词

def _split_romaji(run: str) -> list[str] | None:
    """连续罗马音 → 音节列表（保留原文大小写）；无法完整切分返回 None。

    例：``amenonioini`` → a / me / no / ni / o / i / ni；
    促音（kka）并到下一个音节（kka）；长音符（-）延到前一个音节。
    """
    t = run.lower()
    if not t or not re.fullmatch(r"[a-z'\-]+", t):
        return None
    out: list[str] = []
    i, n = 0, len(t)
    prefix = ""
    while i < n:
        ch = t[i]
        if ch in "-'":
            if out:
                out[-1] += run[i]
                i += 1
                continue
            return None
        if i + 1 < n and ch == t[i + 1] and ch in _CONS and ch != "n":
            prefix += run[i]
            i += 1
            continue
        if ch == "n" and i + 1 < n and t[i + 1] == "n":
            out.append(prefix + run[i:i + 2])
            prefix = ""
            i += 2
            continue
        matched = False
        for key in _KEYS:
            if t.startswith(key, i):
                out.append(prefix + run[i:i + len(key)])
                prefix = ""
                i += len(key)
                matched = True
                break
        if not matched:
            return None
    if prefix:
        return None
    return out or None


def _latin_units(run: str, line_lang: str) -> list[str]:
    """一串拉丁字母 → 音节文本列表。"""
    if "-" in run:
        parts = [p for p in run.split("-") if p]
        if len(parts) > 1:
            out: list[str] = []
            for p in parts:
                out.extend(_latin_units(p, line_lang))
            return out
    if line_lang == "en":
        return [run]
    if line_lang == "zh":
        parts = _split_pinyin(run)
        return parts or [run]
    if line_lang == "ja":
        return _split_romaji(run) or [run]
    # auto：纯拉丁行
    # 1) 英文词（词典收录，长度 >= 4）按整词
    if len(run) >= 4 and _en_dict_morae(run) is not None:
        return [run]
    # 2) 罗马音（术力口歌词常见）
    parts = _split_romaji(run)
    if parts:
        return parts
    # 3) 拼音连写
    parts = _split_pinyin(run)
    if parts:
        return parts
    return [run]


def _line_lang(line: str, language: str) -> str:
    """这一行该按什么语言切 / 读。"""
    if language in ("zh", "ja", "en"):
        return language
    has_kana = any(_is_hiragana(c) or _is_katakana(c) for c in line)
    has_han = any(_is_han(c) for c in line)
    if has_kana:
        return "ja"
    if has_han:
        return "zh"
    return "auto"


def split_units(line: str, language: str = "auto") -> list[TextUnit]:
    """一行歌词 → TextUnit 列表（音节级）。"""
    lang = _line_lang(line, language)
    units: list[TextUnit] = []
    n = len(line)
    i = 0
    while i < n:
        ch = line[i]
        if ch.isspace():
            i += 1
            continue
        if ch in _PAUSE_CHARS:
            if units:
                units[-1].pause_after += _PAUSE_CHARS[ch]
            i += 1
            continue
        if ch in _EXT_CHARS:
            if units:
                units[-1].weight += 1.0
                if units[-1].text[-1:] not in _EXT_CHARS:
                    units[-1].text += ch
            i += 1
            continue
        if _is_hiragana(ch) or _is_katakana(ch):
            nxt = line[i + 1] if i + 1 < n else ""
            if nxt and nxt in _SMALL_KANA and ch not in _SMALL_KANA:
                units.append(TextUnit(text=line[i:i + 2]))
                i += 2
            else:
                units.append(TextUnit(text=ch))
                i += 1
            continue
        if _is_han(ch):
            units.append(TextUnit(text=ch))
            i += 1
            continue
        if re.match(r"[A-Za-z0-9']", ch):
            j = i
            while j < n and re.match(r"[A-Za-z0-9'\-]", line[j]):
                j += 1
            run = line[i:j]
            i = j
            trail = 0
            while run and run[-1] in _EXT_CHARS:
                run = run[:-1]
                trail += 1
            toks = _latin_units(run, lang) if run else []
            for tok in toks:
                units.append(TextUnit(text=tok))
            if trail and units and toks:
                units[-1].weight += trail
                units[-1].text += ("-" * trail)
            continue
        # 其他符号（括号、引号、空白符号）：忽略
        i += 1
    return units


def parse_text(text: str, language: str = "auto") -> list[TextPhrase]:
    """整段文本 → 句列表（一行一句；空行只增加停顿）。"""
    raw_lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    phrases: list[TextPhrase] = []
    blanks = 0
    for raw in raw_lines:
        line = raw.strip()
        if not line:
            blanks += 1
            continue
        units = split_units(line, language)
        if not units:
            continue
        ph = TextPhrase(text=line, units=units)
        if phrases:
            phrases[-1].gap_after += blanks * BLANK_LINE_EXTRA
        blanks = 0
        phrases.append(ph)
    return phrases


# ---------------------------------------------------------------- 时间估算

def _active_span(env, hop: float, total: float) -> tuple[float, float]:
    """用包络找「有声音的区间」（去掉开头/结尾的静音）。失败退回全长。"""
    if not env:
        return 0.0, total
    thr = 0.06
    need = max(1, int(round(0.12 / max(hop, 1e-6))))
    n = len(env)
    first = last = None
    run_start = None
    for i, v in enumerate(env):
        if v > thr:
            if run_start is None:
                run_start = i
        else:
            if run_start is not None:
                if i - run_start >= need:
                    if first is None:
                        first = run_start
                    last = i
                run_start = None
    if run_start is not None and n - run_start >= need:
        if first is None:
            first = run_start
        last = n
    if first is None or last is None:
        return 0.0, total
    a = first * hop
    b = min(total, last * hop)
    if b - a < 0.3 * total or b - a < 0.5:
        return 0.0, total
    return a, b


def _load_env(audio_path):
    try:
        from .audio_env import load_envelope
        res = load_envelope(audio_path)
        if not res:
            return None, 0.01
        env, hop = res
        if not env:
            return None, 0.01
        return list(env), float(hop or 0.01)
    except Exception:
        return None, 0.01


def _distribute(phrase: TextPhrase, start: float, end: float, out: list[Syllable]) -> None:
    """把一句里的音节按权重铺在 [start, end] 内。"""
    total = sum(u.weight + u.pause_after for u in phrase.units)
    if total <= 0 or end <= start:
        return
    per = (end - start) / total
    t = start
    for u in phrase.units:
        dur = max(0.02, u.weight * per)
        if t + dur > end:
            dur = max(0.02, end - t)
        out.append(Syllable(text=u.text, kind="normal",
                            start=round(t, 4), end=round(t + dur, 4), note=0))
        t += dur + u.pause_after * per


def build_text_syllables(text: str, language: str = "auto",
                         audio_path: str | None = None):
    """文本 (+ 可选音频) → (syllables, phrases_meta, info)。

    返回的每个 Syllable 额外带 ``lang`` 属性（读法语言，供 G2P 用）。
    """
    phrases = parse_text(text, language)
    if not phrases:
        return [], [], {"aligned": False, "phrases": 0, "syllables": 0,
                        "unit": DEFAULT_UNIT, "duration": 0.0}

    syllables: list[Syllable] = []
    total_dur = 0.0

    if audio_path:
        from .renderer import get_media_duration
        try:
            total_dur = float(get_media_duration(audio_path))
        except Exception:
            total_dur = 0.0

    if audio_path and total_dur > 0.1:
        env, hop = _load_env(audio_path)
        a, b = _active_span(env, hop, total_dur) if env else (0.0, total_dur)
        n = len(phrases)
        phrase_units = [sum(u.weight + u.pause_after for u in ph.units) for ph in phrases]
        gap_units = [max(0.0, ph.gap_after) for ph in phrases]
        total_units = sum(phrase_units) + sum(gap_units[:-1])
        if total_units <= 0:
            total_units = max(1, n)
        scale = (b - a) / (total_units * DEFAULT_UNIT)
        # 按权重铺开各句
        spans: list[list[float]] = []
        cursor = a
        for i, pu in enumerate(phrase_units):
            s0 = cursor
            e0 = cursor + pu * DEFAULT_UNIT * scale
            spans.append([s0, e0])
            cursor = e0 + (gap_units[i] if i < n - 1 else 0.0) * DEFAULT_UNIT * scale

        # 用包络低谷把句边界吸到换气/停顿处
        if env and n > 1:
            win = max(0.35, min(1.2, 0.10 * (b - a) / n))
            prev = a
            for i in range(n - 1):
                ideal = spans[i][1]
                lo = max(prev + 0.15, ideal - win)
                hi = min(b - 0.15 * (n - 1 - i), ideal + win)
                if hi <= lo:
                    cur = ideal
                else:
                    j0 = max(0, int(lo / hop))
                    j1 = min(len(env) - 1, int(hi / hop))
                    if j1 < j0:
                        cur = ideal
                    else:
                        def score(j: int) -> float:
                            return env[j] + 0.04 * abs(j * hop - ideal) / max(win, 1e-6)
                        best = min(range(j0, j1 + 1), key=score)
                        cur = best * hop
                cur = max(prev + 0.05, min(cur, b - 0.05))
                spans[i][1] = cur
                spans[i + 1][0] = cur
                prev = cur
        # 按最终 span 铺音节
        for i, ph in enumerate(phrases):
            p0, p1 = spans[i]
            # 句尾留白缩短到最后一个音节结束（中间空隙就是停顿）
            _distribute(ph, p0, p1, syllables)
        aligned = True
        dur = total_dur
    else:
        aligned = False
        cursor = 0.0
        spans = []
        for i, ph in enumerate(phrases):
            p0 = cursor
            before = len(syllables)
            # 先按默认单位铺开
            total = sum(u.weight + u.pause_after for u in ph.units) or 1.0
            _distribute(ph, p0, p0 + total * DEFAULT_UNIT, syllables)
            cursor = p0 + total * DEFAULT_UNIT
            if i < len(phrases) - 1:
                cursor += ph.gap_after * DEFAULT_UNIT
            spans.append([p0, syllables[-1].end if len(syllables) > before else cursor])
        dur = max((s.end for s in syllables), default=0.0)

    # 记录读法语言 & 句表
    idx = 0
    phrases_meta = []
    for i, ph in enumerate(phrases):
        lang = _line_lang(ph.text, language)
        for _ in ph.units:
            if idx < len(syllables):
                syllables[idx].lang = lang
                idx += 1
        p0, p1 = spans[i]
        end = syllables[idx - 1].end if idx > 0 else p1
        phrases_meta.append({"index": i, "text": ph.text,
                             "start": round(p0, 3), "end": round(end, 3)})

    info = {"aligned": aligned, "phrases": len(phrases),
            "syllables": len(syllables), "unit": DEFAULT_UNIT,
            "duration": round(dur, 3)}
    return syllables, phrases_meta, info
