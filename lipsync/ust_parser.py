"""UST / USTX（UTAU / OpenUtau 工程文件）解析。

输出与 midi_parser.parse_midi 相同的 Syllable 列表，下游完全复用。

- .ust：纯文本 ini 结构，[#xxxx] 一节一个音符；编码多为 Shift-JIS，兼容 UTF-8/GBK；
- .ustx：OpenUtau 的 JSON 工程文件，支持变速（tempos 列表）；
- 语义对齐 MIDI 路径：R=休止（只推进时间）、-/+=延音（延长上一音节）、br=换气；
- UST 里的罗马音歌词（a/ka/kyo）自动转平假名，避免被误判成中文拼音/英文。
"""

from __future__ import annotations

import json
from bisect import bisect_right
from pathlib import Path

from .curves import Curve, relative_mapper
from .midi_parser import Syllable

# ============================================================================
# 罗马音 → 平假名：统一实现放在 romaji.py（MIDI / UST / 字幕共用同一套字库）

from .romaji import romaji_to_kana as _romaji_to_kana


def romaji_to_kana(text: str) -> str:
    """整段罗马音 → 平假名；无法完整转换时原样返回（保持 UST 旧的宽松语义）。"""
    return _romaji_to_kana(text) or text


def _norm_lyric(text: str) -> str:
    """UST 歌词规范化：罗马音转平假名，转不了就原样返回。

    （v36 重构时这个函数被误删，导致 .ust 路径 NameError；
    这里补回，并保持与 USTX 一致。）
    """
    s = text.strip()
    if not s:
        return ""
    return romaji_to_kana(s)


# ============================================================================
# .ust（UTAU 经典文本格式）
# ============================================================================

def _decode_ust(raw: bytes) -> str:
    for enc in ("utf-8-sig", "cp932", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def parse_ust(path: str | Path) -> list[Syllable]:
    text = _decode_ust(Path(path).read_bytes())

    tempo = 120.0
    notes: list[dict] = []
    cur: dict | None = None
    in_setting = False

    for line in text.splitlines():
        line = line.strip("\ufeff").strip()
        if not line:
            continue
        if line.startswith("[#") and line.endswith("]"):
            if cur is not None:
                notes.append(cur)
                cur = None
            name = line[2:-1].upper()
            in_setting = (name == "SETTING")
            if name in ("SETTING", "PREV", "NEXT", "TRACKEND"):
                continue
            cur = {"Length": None, "Lyric": ""}
            continue
        if "=" not in line:
            continue
        key, _, val = line.partition("=")
        if in_setting:
            if key == "Tempo":
                try:
                    tempo = float(val)
                except ValueError:
                    pass
        elif cur is not None and key in ("Length", "Lyric"):
            cur[key] = val
    if cur is not None:
        notes.append(cur)

    tick_sec = 60.0 / tempo / 480.0  # UTAU 固定 480 tick = 1 拍
    return _notes_to_syllables(
        [(n.get("Lyric") or "", int(float(n.get("Length") or 0))) for n in notes],
        tick_sec)


def _notes_to_syllables(notes: list[tuple[str, int]], tick_sec: float) -> list[Syllable]:
    """(歌词, 时长tick) 序列 → Syllable 列表。语义与 MIDI 路径对齐。"""
    out: list[Syllable] = []
    t = 0.0
    for lyric, ln in notes:
        dur = ln * tick_sec
        token = lyric.strip()
        low = token.lower()
        if ln <= 0 or low == "r" or token == "":
            t += dur
            continue
        if low in ("br", "breath", "cl") or (low.startswith("br") and low[2:].isdigit()):
            out.append(Syllable(text="", kind="breath", start=t, end=t + dur, note=0))
        elif token in ("-", "－", "–", "+"):
            if out:
                out[-1].end = t + dur   # 延音：延长上一音节
            # 列表为空时的延音：按换气处理，避免丢时间
            else:
                out.append(Syllable(text="", kind="breath", start=t, end=t + dur, note=0))
        else:
            out.append(Syllable(text=_norm_lyric(token), kind="normal",
                                start=t, end=t + dur, note=0))
        t += dur
    return out


# ============================================================================
# .ustx（OpenUtau JSON 工程）
# ============================================================================

def _load_ustx(path: str | Path) -> dict:
    """读 USTX：先用 JSON，失败再按 YAML（OpenUtau 的正式格式就是 YAML）。"""
    text = Path(path).read_text(encoding="utf-8-sig")
    try:
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except Exception:  # noqa: BLE001
        pass
    try:
        import yaml
    except ImportError as exc:  # pragma: no cover - 环境缺依赖时给出可执行提示
        raise ValueError(
            "USTX 是 YAML 格式，需要先安装 pyyaml：pip install pyyaml") from exc
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise ValueError("USTX 内容不是有效的工程文件")
    return data


def _parse_ustx_full(path: str | Path) -> tuple[list[Syllable], dict]:
    """返回 (音节列表, 原始参数曲线 {abbr: [(秒, 原始值)]})。"""
    data = _load_ustx(path)
    resolution = float(data.get("resolution") or 480) or 480.0

    tempos = data.get("tempos") or [{"position": 0, "bpm": 120.0}]
    events = sorted((float(t.get("position", 0)), float(t.get("bpm", 120.0)))
                    for t in tempos)
    if events[0][0] > 0:
        events.insert(0, (0.0, events[0][1]))

    ticks = [p for p, _ in events]
    bpms = [b for _, b in events]
    cum = [0.0]
    for i in range(1, len(events)):
        cum.append(cum[-1] + (ticks[i] - ticks[i - 1]) * (60.0 / bpms[i - 1]) / resolution)

    def conv(tick: float) -> float:
        i = bisect_right(ticks, tick) - 1
        if i < 0:
            return tick * (60.0 / bpms[0]) / resolution
        return cum[i] + (tick - ticks[i]) * (60.0 / bpms[i]) / resolution

    parts = data.get("voice_parts") or data.get("voiceParts") or []
    notes: list[dict] = []
    for part in parts:
        notes.extend(part.get("notes") or [])
    notes.sort(key=lambda n: float(n.get("position", 0)))

    # 参数曲线：OpenUtau 里是 part.curves，abbr 是参数缩写（dyn / pitd / …）
    raw_curves: dict[str, list[tuple[float, float]]] = {}
    for part in parts:
        for c in part.get("curves") or []:
            abbr = str(c.get("abbr", "")).strip().lower()
            if not abbr:
                continue
            xs = c.get("xs") or []
            ys = c.get("ys") or []
            raw_curves.setdefault(abbr, []).extend(
                (conv(float(x)), float(y)) for x, y in zip(xs, ys))
    dyn_pts = raw_curves.get("dyn") or raw_curves.get("dynamics") or []
    dyn = Curve(dyn_pts) if dyn_pts else Curve([])

    rows: list[tuple[float, float, dict]] = []
    for n in notes:
        pos = float(n.get("position", 0))
        start = conv(pos)
        end = conv(pos + float(n.get("duration", 0)))
        if end <= start:
            continue
        rows.append((start, end, n))

    sampled = [dyn.at((a + b) / 2.0, None) if dyn else None for a, b, _ in rows]
    mapper = relative_mapper(sampled, spread_min=10.0) if dyn else (lambda _v: 0.5)

    out: list[Syllable] = []
    for k, (start, end, n) in enumerate(rows):
        lyric = str(n.get("lyric") or "").strip()
        low = lyric.lower()
        if low == "r" or lyric == "":
            continue  # ustx 里休止通常只是空隙；R 记法兼容
        vel = mapper(sampled[k]) if sampled[k] is not None else 0.5
        if low in ("br", "breath"):
            out.append(Syllable(text="", kind="breath", start=start, end=end,
                                note=0, velocity=vel))
        elif lyric in ("-", "－", "–", "+"):
            if out:
                out[-1].end = end
            else:
                out.append(Syllable(text="", kind="breath", start=start, end=end,
                                    note=0, velocity=vel))
        else:
            out.append(Syllable(text=_norm_lyric(lyric), kind="normal",
                                start=start, end=end,
                                note=int(n.get("tone", 0)), velocity=vel))
    return out, raw_curves


def parse_ustx(path: str | Path) -> list[Syllable]:
    return _parse_ustx_full(path)[0]


def parse_ustx_curves(path: str | Path) -> dict[str, list[tuple[float, float]]]:
    """USTX 里的所有参数曲线（原始值，时间已换成秒）。"""
    return _parse_ustx_full(path)[1]


def read_sequence_tempo(path: str | Path) -> float | None:
    """读取乐谱文件的 BPM（MIDI tempo 事件 / UST Tempo / USTX tempos 首项）。"""
    ext = Path(path).suffix.lower()
    try:
        # 工程文件（SVP / VPR / VSQX）：BPM 藏在各自的 tempo 表里
        if ext in (".svp", ".vpr", ".vsqx"):
            from .project_parser import project_tempo
            return project_tempo(path)
        if ext == ".ust":
            for line in _decode_ust(Path(path).read_bytes()).splitlines():
                line = line.strip()
                if line.startswith("Tempo="):
                    return float(line.partition("=")[2])
            return None
        if ext == ".ustx":
            data = _load_ustx(path)
            tempos = data.get("tempos") or []
            return float(tempos[0].get("bpm")) if tempos else None
        from .midi_parser import read_midi_tempo
        return read_midi_tempo(path)
    except Exception:
        return None


def parse_sequence(path: str | Path) -> list[Syllable]:
    """按扩展名分发：.ust / .ustx → UTAU 解析；其余 → MIDI。"""
    ext = Path(path).suffix.lower()
    if ext == ".ust":
        return parse_ust(path)
    if ext == ".ustx":
        return parse_ustx(path)
    from .midi_parser import parse_midi
    return parse_midi(path)
