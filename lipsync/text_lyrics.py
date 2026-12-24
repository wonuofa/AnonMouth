"""文本歌词模式：直接输入文字 → 音节级 Syllable 列表（不依赖乐谱 / 字幕）。

时间估算（文本模式不要求逐帧精确，够用即可）：

- **有音频**：在音频总长内按音节权重铺开，再用音频 RMS 包络的
  低能量低谷（换气 / 停顿）把「句与句」的边界吸过去；
- **没有音频**：按固定节奏模型估算（默认每个音节 ``DEFAULT_UNIT`` 秒，
  标点 / 句间留停顿）。

切分规则：

- 中文：一个字一个音节；
- 日文：假名一拍一个（拗音合在一起；促音、拨音、长音各占一拍）；
  汉字按 **pykakasi 词级读音**（「見上げ」→ みあげ）取 Mora，再按字对齐：
  字数=拍数的词逐字拆、字数不等的词整词一块；假名/汉字混排按整词读；
- 拉丁：空格分词；连写的罗马音（``amenonioini…``）按罗马音音节切开；
  英文词按整词（连字符可拆音节）；纯拉丁且带汉字/假名的行按所在行语言走；
- 每个音节都提前算好 Mora 并写进 Syllable，权重 = 拍数（英文多音节词、
  日文多一拍汉字自动占更长时间）；
- 标点 → 停顿；``ー - ～ ~`` → 延长前一个音节（不额外产生音节）。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .g2p import (_is_han, _is_hiragana, _is_katakana, _split_pinyin,
                  _en_dict_morae, _to_hiragana, _ja_parse_morae, text_to_morae)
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
    """一个音节（显示文本 + 拍数权重 + 后面跟的停顿 + 预计算的 Mora）。"""

    text: str
    weight: float = 1.0
    pause_after: float = 0.0     # 单位：音节时长
    morae: list | None = None    # 预计算的 Mora（None = 到时再算）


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


_CMU = None


def _en_known(word: str) -> bool:
    """词是否在 cmudict 英文词典里（含短词；仅用于判断「这一行像不像英文」）。"""
    global _CMU
    try:
        import cmudict
        if _CMU is None:
            _CMU = cmudict.dict()
    except Exception:
        return False
    w = str(word or "").strip().lower()
    if not w:
        return False
    return bool(_CMU.get(w) or _CMU.get(w.upper()))


def _looks_english_line(line: str) -> bool:
    """纯拉丁行像不像英文句子（而不是罗马音/拼音）。"""
    words = re.findall(r"[A-Za-z][A-Za-z'\-]*", line or "")
    if len(words) < 2:
        return False
    known = [w for w in words if _en_known(w)]
    return (len(known) >= 0.6 * len(words)
            and any(len(w) >= 4 for w in known))


def _latin_units(run: str, line_lang: str) -> list[tuple[str, str]]:
    """一串拉丁字母 → [(音节文本, G2P 语言), ...]。"""
    if "-" in run:
        parts = [p for p in run.split("-") if p]
        if len(parts) > 1:
            out: list[tuple[str, str]] = []
            for p in parts:
                out.extend(_latin_units(p, line_lang))
            return out
    if line_lang == "en":
        return [(run, "en")]
    if line_lang == "zh":
        parts = _split_pinyin(run)
        return [(p, "zh") for p in parts] if parts else [(run, "zh")]
    if line_lang == "ja":
        if len(run) >= 4 and _en_dict_morae(run) is not None:
            return [(run, "en")]
        parts = _split_romaji(run)
        return [(p, "auto") for p in parts] if parts else [(run, "auto")]
    # auto：纯拉丁行
    # 1) 英文词（词典收录，长度 >= 4）按整词、按英文读
    if len(run) >= 4 and _en_dict_morae(run) is not None:
        return [(run, "en")]
    # 2) 罗马音（术力口歌词常见）
    parts = _split_romaji(run)
    if parts:
        return [(p, "auto") for p in parts]
    # 3) 拼音连写
    parts = _split_pinyin(run)
    if parts:
        return [(p, "zh") for p in parts]
    return [(run, "en")]


_KKS = None

# pykakasi 在歌词里常见的误读（按整词精确命中才替换）
_JA_HIRA_OVERRIDE = {
    "君": "きみ",          # pykakasi 默认给 くん（敬称）
}


def _kks():
    """惰性建 pykakasi 实例（和 g2p 里那个互不影响，仅文本模式用）。"""
    global _KKS
    if _KKS is None:
        try:
            import pykakasi
            try:
                _KKS = pykakasi.kakasi()
            except AttributeError:          # 极旧版本
                _KKS = pykakasi()
        except Exception:
            return None
    return _KKS


def _ja_morae(text: str):
    """日文假名/汉字混合（词级）→ Mora；失败返回 []。"""
    try:
        return _ja_parse_morae(_to_hiragana(text))
    except Exception:
        return []


def _refresh_unit_morae(unit: TextUnit, lang: str = "ja") -> None:
    if lang == "ja":
        m = _ja_morae(unit.text)
        if not m:
            try:
                m = text_to_morae(unit.text, "ja")
            except Exception:
                m = []
    else:
        try:
            m = text_to_morae(unit.text, lang)
        except Exception:
            m = []
    if m:
        unit.morae = m
        unit.weight = max(float(unit.weight), float(len(m)))


def _kana_units(text: str) -> list[TextUnit]:
    """一段纯假名 → 一拍一个 TextUnit（拗音合并，长音延到前一个）。"""
    out: list[TextUnit] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in _EXT_CHARS:
            if out:
                out[-1].text += ch
            i += 1
            continue
        nxt = text[i + 1] if i + 1 < n else ""
        if nxt and nxt in _SMALL_KANA and ch not in _SMALL_KANA:
            tok = text[i:i + 2]
            i += 2
        else:
            tok = ch
            i += 1
        out.append(TextUnit(text=tok))
    for u in out:
        _refresh_unit_morae(u, "ja")
    return out


def _ja_units(line: str) -> list[TextUnit]:
    """日文行（含假名/汉字）→ TextUnit（pykakasi 词级读音）。"""
    kks = _kks()
    if kks is None:
        return []
    try:
        items = kks.convert(line)
    except Exception:
        return []
    units: list[TextUnit] = []
    for it in items:
        orig = str(it.get("orig") or "").strip()
        hira = str(it.get("hira") or orig).strip()
        if not orig:
            continue
        hira = _JA_HIRA_OVERRIDE.get(orig, hira)
        # 纯标点/符号：停顿或长音
        if all(c.isspace() or c in _PAUSE_CHARS or c in _EXT_CHARS or not c.isalnum()
               for c in orig):
            for c in orig:
                if c in _PAUSE_CHARS:
                    if units:
                        units[-1].pause_after += _PAUSE_CHARS[c]
                elif c in _EXT_CHARS:
                    if units:
                        units[-1].text += c
                        _refresh_unit_morae(units[-1], "ja")
            continue
        # 纯假名：按拍拆
        if all(_is_hiragana(c) or _is_katakana(c) or c in _EXT_CHARS for c in orig):
            for u in _kana_units(orig):
                units.append(u)
            continue
        # 含汉字（或汉字+假名/拉丁）：用词级读音
        morae = _ja_morae(hira)
        if not morae:
            try:
                morae = text_to_morae(orig, "ja")
            except Exception:
                morae = []
        chars = list(orig)
        if len(chars) == 1:
            units.append(TextUnit(text=orig, weight=max(1, len(morae)) if morae else 1.0,
                                  morae=morae or None))
        elif (len(chars) == len(morae)
              and all(_is_han(c) or _is_hiragana(c) or _is_katakana(c)
                      or c in _EXT_CHARS for c in chars)):
            for c, m in zip(chars, morae):
                units.append(TextUnit(text=c, weight=1.0, morae=[m]))
        else:
            units.append(TextUnit(text=orig, weight=max(1, len(morae)) if morae else 1.0,
                                  morae=morae or None))
    return units


def _line_lang(line: str, language: str) -> str:
    """这一行该按什么语言切 / 读。"""
    has_kana = any(_is_hiragana(c) or _is_katakana(c) for c in line)
    has_han = any(_is_han(c) for c in line)
    if language == "zh":
        return "zh"
    if language == "en":
        return "en"
    if language == "ja":
        # 明确 ja，但整行没有假名/汉字、看起来是英文句子 → 按英文读（别把 you 拆成 yo+u）
        if not has_kana and not has_han and re.search(r"[A-Za-z]", line) \
                and _looks_english_line(line):
            return "en"
        return "ja"
    if has_kana:
        return "ja"
    if has_han:
        return "zh"
    if re.search(r"[A-Za-z]", line) and _looks_english_line(line):
        return "en"
    return "auto"


def split_units(line: str, language: str = "auto") -> list[TextUnit]:
    """一行歌词 → TextUnit 列表（音节级）。"""
    lang = _line_lang(line, language)
    has_kana = any(_is_hiragana(c) or _is_katakana(c) for c in line)
    has_han = any(_is_han(c) for c in line)
    # 日文行（有假名，或明确 ja 且含汉字）走词级读音
    if language != "zh" and (has_kana or (lang == "ja" and has_han)):
        ju = _ja_units(line)
        if ju:
            return ju

    units: list[TextUnit] = []
    n = len(line)
    i = 0

    def _push(text: str, token_lang: str, extra_weight: float = 0.0) -> None:
        try:
            m = text_to_morae(text, token_lang)
        except Exception:
            m = []
        w = max(1.0, float(len(m))) if m else 1.0
        units.append(TextUnit(text=text, weight=w + extra_weight,
                              morae=m or None))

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
                tok = line[i:i + 2]
                i += 2
            else:
                tok = ch
                i += 1
            _push(tok, "ja")
            continue
        if _is_han(ch):
            _push(ch, "zh")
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
            for k, (tok, tlang) in enumerate(toks):
                extra = trail if k == len(toks) - 1 else 0.0
                _push(tok, tlang, extra)
                if extra and units:
                    units[-1].text += ("-" * int(extra))
            continue
        # 其他符号（括号、引号、空白符号）：忽略
        i += 1
    return units


_SENT_END = re.compile(
    r"(?:[。！？!?…]+[」』”’\"'）)\]】》]*|[.]+(?=\s|$)[」』”’\"'）)\]】》]*)"
)
_ABBR = {"mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc",
         "no", "fig", "vol"}


def _split_sentences(line: str) -> list[str]:
    """一行里如果有多句（句末标点后还有内容），自动拆成多句。

    中文/日文：`。！？!?…`；英文：`.!?` 后面跟空白或行尾才断（小数点/缩写不乱拆）。
    引号/括号跟着前一句走；没有句末标点就保持整行不变。
    """
    line = str(line or "").strip()
    if not line:
        return []
    out: list[str] = []
    start = 0
    for m in _SENT_END.finditer(line):
        matched = m.group(0)
        if matched.startswith("."):
            # 英文缩写（Mr. / Dr. / e.g. 的单字母）不当句末
            w = re.search(r"([A-Za-z]+)$", line[:m.start()])
            if w and (w.group(1).lower() in _ABBR or len(w.group(1)) == 1):
                continue
        end = m.end()
        chunk = line[start:end].strip()
        if chunk:
            out.append(chunk)
        start = end
    tail = line[start:].strip()
    if tail:
        out.append(tail)
    return out or [line]


def parse_text(text: str, language: str = "auto") -> list[TextPhrase]:
    """整段文本 → 句列表。

    - 一行一句；一行里有多句（句号/问号/感叹号隔开）会自动断成多句；
    - 空行只增加停顿。
    """
    raw_lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    phrases: list[TextPhrase] = []
    blanks = 0
    for raw in raw_lines:
        line = raw.strip()
        if not line:
            blanks += 1
            continue
        for sent in _split_sentences(line):
            units = split_units(sent, language)
            if not units:
                continue
            ph = TextPhrase(text=sent, units=units)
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
        sy = Syllable(text=u.text, kind="normal",
                      start=round(t, 4), end=round(t + dur, 4), note=0)
        if u.morae:
            sy.morae = list(u.morae)
        out.append(sy)
        t += dur + u.pause_after * per


def build_subtitle_syllables(cues, language: str = "auto"):
    """字幕 cue（每条一个 Syllable）→ 逐字/逐词音节 + 句表。

    SRT 只给整句的时间，口型要逐字动、时间轴也要能逐字显示原文：
    每条字幕保持自己的起止时间，内部复用文本模式的切分与读音（中文一字一音节、
    日文词级读音、英文整词），按权重把时长铺到每个字/词上；整句原文保留进
    ``text_phrases``，前端用「字幕时间轴」（和文本时间轴同一套可视化）显示。
    """
    out: list[Syllable] = []
    phrases: list[dict] = []
    for cue in cues or []:
        txt = str(getattr(cue, "text", "") or "").strip()
        kind = str(getattr(cue, "kind", "normal") or "normal")
        try:
            start = float(getattr(cue, "start", 0.0) or 0.0)
            end = float(getattr(cue, "end", start) or start)
        except (TypeError, ValueError):
            continue
        if not txt or end <= start or kind in ("breath", "continuation"):
            continue
        lang = _line_lang(txt, language)
        units = split_units(txt, language)
        before = len(out)
        if units:
            total = sum(max(0.01, float(u.weight)) + max(0.0, float(u.pause_after))
                        for u in units)
            per = (end - start) / total if total > 0 else 0.0
            t = start
            for u in units:
                if t >= end - 0.004 and len(out) > before:
                    break
                dur = max(0.02, float(u.weight) * per)
                if t + dur > end:
                    dur = max(0.02, end - t)
                sy = Syllable(text=u.text, kind="normal",
                              start=round(t, 4), end=round(t + dur, 4), note=0)
                if u.morae:
                    sy.morae = list(u.morae)
                sy.lang = lang
                out.append(sy)
                t += dur + max(0.0, float(u.pause_after)) * per
        if len(out) == before:
            # 切不出音节（纯符号等）：整句当一个音节，至少别丢
            sy = Syllable(text=txt, kind="normal",
                          start=round(start, 4), end=round(end, 4), note=0)
            sy.lang = lang
            out.append(sy)
        phrases.append({"index": len(phrases), "text": txt,
                        "start": round(start, 3), "end": round(end, 3)})

    info = {"aligned": True, "phrases": len(phrases), "syllables": len(out),
            "unit": DEFAULT_UNIT,
            "duration": round(max((s.end for s in out), default=0.0), 3)}
    return out, phrases, info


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
