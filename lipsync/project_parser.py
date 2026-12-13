"""Vocaloid / Synthesizer V 工程解析：多轨道 + 力度信息。

只解析「音符 + 歌词 + 力度」，不做音频合成。时间单位是实测确认的：

- ``.svp``  Synthesizer V Studio：UTF-8 JSON，文件尾部带一个 ``\\x00``。
  时间单位 blick：**1 个四分音符 = 705,600,000 blick**（全音符 = 4 倍）。
  （早期误按「全音符 = 705,600,000」换算，导致 SVP 的时间轴整体慢 4 倍。）
  音符在 ``track.mainGroup.notes``（dict）或 ``track.groups[].notes``（list）。
  力度是 ``mainGroup.parameters.loudness``，点格式为扁平的 ``[x0, y0, x1, y1, ...]``。
- ``.vpr``  VOCALOID 5：ZIP 容器，内含 ``Project/sequence.json``。
  时间单位 tick，**480 tick / 四分音符**（工程文件里不写，按实测）。
  音符在 ``track.parts[].notes``（``pos`` / ``duration`` / ``lyric`` / ``number`` /
  ``velocity`` / ``exp.opening``）。
  力度曲线是 ``part.controllers`` 里 ``name == "dynamics"`` 的事件（0~127，64 为中值）。
- ``.vsqx`` VOCALOID 3/4：XML，``masterTrack/resolution`` 给出 tick / 四分音符。
  力度是 ``DYN`` 控制器；不同小版本的元素命名有差异，这里用宽松匹配。
- ``.vsq``  VOCALOID 2：本质是标准 SMF，直接交给 MIDI 解析器。
- ``.ust`` / ``.ustx``：UTAU，交给现有 ust_parser。

所有格式最终都产出同一种 :class:`ProjectTrack`，上层不需要关心来源格式。
"""

from __future__ import annotations

import json
import zipfile
from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path
import xml.etree.ElementTree as ET

from .curves import Curve, relative_mapper
from .midi_parser import Syllable, finalize_syllables, parse_midi

#: Synthesizer V 的时间单位：一个「四分音符」的 blick 数（705,600,000）
BLICK_PER_QUARTER = 705_600_000.0

#: VOCALOID 5 工程（vpr）里 tick 与四分音符的比例
VPR_TICKS_PER_QUARTER = 480.0

PROJECT_EXTS = (".svp", ".vpr", ".vsqx", ".vsq")
SCORE_EXTS = PROJECT_EXTS + (".mid", ".midi", ".ust", ".ustx")

#: 参数中文名（界面显示用；没收录的原样显示英文键）
PARAM_LABELS = {
    "loudness": "响度", "dynamics": "力度", "dyn": "力度",
    "tension": "张力", "breathiness": "气声", "voicing": "发声",
    "gender": "性别", "toneShift": "音色偏移", "pitchDelta": "音高偏差",
    "vibratoEnv": "颤音包络", "pitchBend": "弯音",
    "pitchBendSens": "弯音灵敏度", "pitch": "音高",
    "opening": "口型开合", "velocity": "音符力度",
    "accent": "重音", "decay": "衰减",
    "bendDepth": "弯音深度", "bendLength": "弯音长度",
    "pitd": "音高偏差",
}

#: 每个参数的"有意义的变化幅度"（低于它就当常量，不做映射）
#: 单位随引擎：SynthV 的 loudness 是 dB，参数曲线多为 -1~1，弯音是音分/14bit
PARAM_SPREAD = {
    "loudness": 3.0, "tension": 0.05, "breathiness": 0.05, "voicing": 0.05,
    "gender": 0.05, "toneShift": 0.05, "vibratoEnv": 0.05,
    "pitchDelta": 40.0, "pitchBend": 400.0, "pitchBendSens": 1.0,
    "pitch": 1.0,          # 半音：整轨跨度不足 1 个半音就当没变化
    "dynamics": 6.0, "dyn": 6.0, "pitd": 40.0,
    "velocity": 6.0, "opening": 6.0, "accent": 6.0, "decay": 6.0,
    "bendDepth": 1.0, "bendLength": 1.0,
}


#: 控制器小写写法 → 规范名（界面标签依赖规范名）
_CTRL_CANON = {
    "dynamics": "dynamics", "dyn": "dynamics",
    "pitchbend": "pitchBend", "pitchbendsens": "pitchBendSens",
}


def _canon_ctrl(name: str) -> str:
    key = name.strip().lower()
    return _CTRL_CANON.get(key, key)


def _is_flat(raw, name: str) -> bool:
    """参数几乎恒定 → 映射上去不会有任何效果。"""
    if not raw:
        return True
    lo, hi = float(raw[0]), float(raw[1])
    return (hi - lo) < PARAM_SPREAD.get(name, 0.05)


def param_label(name: str) -> str:
    return PARAM_LABELS.get(name, name)


def _normalize_curve(points, name: str):
    """[(秒, 原始值)] → ([(秒, 0~1)], (最小, 最大))。"""
    pts = [(float(t), float(v)) for t, v in points]
    if not pts:
        return [], None
    ys = [v for _, v in pts]
    mapper = relative_mapper(ys, PARAM_SPREAD.get(name, 0.05))
    return [(t, mapper(v)) for t, v in pts], (min(ys), max(ys))


def _normalize_channel(values, spans, name: str):
    """音符级属性 → [(start, end, 0~1)]（整轨相对强弱）。"""
    if not values:
        return []
    mapper = relative_mapper(values, PARAM_SPREAD.get(name, 0.05))
    return [(a, b, mapper(v)) for (a, b), v in zip(spans, values)]


KIND_LABEL = {
    "svp": "Synthesizer V",
    "vpr": "VOCALOID 5",
    "vsqx": "VOCALOID 3/4",
    "vsq": "VOCALOID 2",
    "midi": "MIDI",
    "ust": "UTAU",
    "ustx": "OpenUtau",
}


class ProjectError(RuntimeError):
    """工程文件无法解析（消息直接给用户看）。"""


@dataclass
class ProjectTrack:
    """一条轨道（一个人声/乐器）解析后的结果。"""

    index: int
    name: str
    singer: str
    notes: list[Syllable]
    duration: float
    dynamics_points: int = 0                       # 力度曲线点数
    dynamics_range: tuple[float, float] | None = None  # 原始力度取值范围
    muted: bool = False
    # 工程里读到的所有参数（已归一化到 0~1，方便直接映射到动画）
    curves: dict[str, list[tuple[float, float]]] = field(default_factory=dict)
    channels: dict[str, list[tuple[float, float, float]]] = field(default_factory=dict)
    # name → {kind, points, raw(min,max), label}
    param_info: dict[str, dict] = field(default_factory=dict)

    @property
    def label(self) -> str:
        bits = [self.name or f"轨道 {self.index + 1}"]
        if self.singer:
            bits.append(self.singer)
        bits.append(f"{len(self.notes)} 音符")
        bits.append(f"{self.duration:.1f}s")
        if self.muted:
            bits.append("Render 关")
        if self.curves or self.channels:
            bits.append(f"参数 {len(self.curves) + len(self.channels)} 条")
        return " · ".join(bits)


@dataclass
class Project:
    path: str
    kind: str
    title: str
    tracks: list[ProjectTrack]
    warnings: list[str] = field(default_factory=list)
    bpm: float | None = None      # 首个 tempo（界面用来给弹跳频率建议）

    @property
    def kind_label(self) -> str:
        return KIND_LABEL.get(self.kind, self.kind.upper())


# ---------------------------------------------------------------- 时间换算


class _TempoMap:
    """beat → 秒。tempo 事件从它的位置开始生效。"""

    def __init__(self, events: list[tuple[float, float]]):
        ev = sorted((float(b), float(v)) for b, v in events if v and v > 0)
        if not ev:
            ev = [(0.0, 120.0)]
        if ev[0][0] > 0:
            ev.insert(0, (0.0, ev[0][1]))
        self.beats = [b for b, _ in ev]
        self.bpm = [v for _, v in ev]
        self.cum = [0.0]
        for i in range(1, len(ev)):
            self.cum.append(self.cum[-1]
                            + (self.beats[i] - self.beats[i - 1]) * 60.0 / self.bpm[i - 1])

    def sec(self, beat: float) -> float:
        i = max(0, bisect_right(self.beats, beat) - 1)
        return self.cum[i] + (beat - self.beats[i]) * 60.0 / self.bpm[i]

    @property
    def first_bpm(self) -> float:
        return self.bpm[0]


# ---------------------------------------------------------------- SVP


def _svp_params(track: dict) -> dict:
    """把 mainGroup / groups / mainRef 里的 parameters 合并（先出现优先）。"""
    merged: dict[str, list] = {}
    sources = [track.get("mainGroup"), *(track.get("groups") or []),
               track.get("mainRef")]
    for src in sources:
        if not isinstance(src, dict):
            continue
        for name, spec in (src.get("parameters") or {}).items():
            if name in merged:
                continue
            pts = (spec or {}).get("points") or []
            if pts:
                merged[name] = pts
    return merged


def _svp_note_objects(track: dict) -> list[dict]:
    """收集一条轨道里所有音符对象（去重，按 onset 排序）。"""
    seen: dict[tuple, dict] = {}

    def take(container):
        if not isinstance(container, dict):
            return
        for n in container.get("notes") or []:
            if not isinstance(n, dict):
                continue
            key = (n.get("onset"), n.get("duration"), n.get("lyrics"),
                   n.get("pitch"))
            seen.setdefault(key, n)

    take(track.get("mainGroup"))
    for g in track.get("groups") or []:
        take(g)
    take(track.get("mainRef"))
    return sorted(seen.values(), key=lambda n: n.get("onset") or 0)


def _parse_svp(path: Path) -> Project:
    raw = path.read_bytes().rstrip(b"\x00 \r\n\t")
    try:
        data = json.loads(raw.decode("utf-8-sig", errors="replace"))
    except Exception as exc:  # noqa: BLE001
        raise ProjectError(f"SVP 不是合法 JSON：{exc}") from exc

    warnings: list[str] = []
    tempo_ev = []
    for ev in (data.get("time") or {}).get("tempo") or []:
        pos = float(ev.get("position") or 0) / BLICK_PER_QUARTER
        tempo_ev.append((pos, float(ev.get("bpm") or 120.0)))
    tmap = _TempoMap(tempo_ev)

    tracks: list[ProjectTrack] = []
    for i, tr in enumerate(data.get("tracks") or []):
        name = str(tr.get("name") or f"轨道 {i + 1}")
        mr = tr.get("mainRef") or {}
        db = mr.get("database") or {}
        singer = str(db.get("name") or "")
        muted = bool((tr.get("mixer") or {}).get("mute")) or tr.get("renderEnabled") is False

        notes_raw = _svp_note_objects(tr)
        if not notes_raw:
            tracks.append(ProjectTrack(i, name, singer, [], 0.0, muted=muted))
            continue

        params = _svp_params(tr)
        curves: dict[str, list[tuple[float, float]]] = {}
        param_info: dict[str, dict] = {}
        for pname, pts in params.items():
            if len(pts) < 4:
                continue
            raw_pts = []
            for j in range(0, len(pts) - 1, 2):
                beat = float(pts[j]) / BLICK_PER_QUARTER
                raw_pts.append((tmap.sec(beat), float(pts[j + 1])))
            norm, rng = _normalize_curve(raw_pts, pname)
            if not norm:
                continue
            curves[pname] = norm
            param_info[pname] = {"kind": "curve", "points": len(norm), "raw": rng,
                                 "flat": _is_flat(rng, pname)}

        # 力度（loudness）已经归一化；采样每个音符中点作为 velocity
        loud_curve = Curve(curves.get("loudness") or [])
        sampled: list[float | None] = []
        spans = []
        for n in notes_raw:
            onset_b = float(n.get("onset") or 0) / BLICK_PER_QUARTER
            dur_b = float(n.get("duration") or 0) / BLICK_PER_QUARTER
            start = tmap.sec(onset_b)
            end = tmap.sec(onset_b + dur_b)
            if end <= start:
                end = start + 0.05
            spans.append((start, end))
            sampled.append(loud_curve.at((start + end) / 2.0, 0.5)
                           if loud_curve else None)

        syllables: list[Syllable] = []
        for n, (start, end), lv in zip(notes_raw, spans, sampled):
            syllables.append(Syllable(
                text=str(n.get("lyrics") or ""),
                kind="normal",
                start=start,
                end=end,
                note=int(n.get("pitch") or 0),
                velocity=float(lv) if lv is not None else 0.5,
                track=i,
            ))

        # 音符自带属性（SV 的 attributes，少数工程会写数值）
        channels: dict[str, list[tuple[float, float, float]]] = {}
        attr_keys = {k for n in notes_raw for k in (n.get("attributes") or {})}
        for key in attr_keys:
            vals = [(n.get("attributes") or {}).get(key) for n in notes_raw]
            if any(v is None for v in vals):
                continue
            if not all(isinstance(v, (int, float)) for v in vals):
                continue
            ch = _normalize_channel([float(v) for v in vals], spans, key)
            if ch:
                channels[key] = ch
                param_info[key] = {
                    "kind": "note", "points": len(ch),
                    "raw": (min(float(v) for v in vals), max(float(v) for v in vals)),
                    "flat": _is_flat((min(float(v) for v in vals),
                                      max(float(v) for v in vals)), key)}

        notes = finalize_syllables(syllables)
        if "loudness" not in curves:
            warnings.append(f"「{name}」没有画响度（loudness）曲线，力度按中等处理")
        tracks.append(ProjectTrack(
            i, name, singer, notes,
            duration=max((s.end for s in notes), default=0.0),
            dynamics_points=len(curves.get("loudness") or []),
            dynamics_range=(param_info.get("loudness") or {}).get("raw"),
            muted=muted, curves=curves, channels=channels, param_info=param_info))

    title = path.stem
    if not any(t.notes for t in tracks):
        raise ProjectError("这个 SVP 里没有找到任何音符（可能只有伴奏/音频轨）")
    return Project(path=str(path), kind="svp", title=title, tracks=tracks,
                   warnings=warnings, bpm=tmap.first_bpm)


# ---------------------------------------------------------------- VPR


def _vpr_json(path: Path) -> dict:
    try:
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            target = next((n for n in names if n.lower().endswith("sequence.json")),
                          None)
            if target is None:
                jsons = [n for n in names if n.lower().endswith(".json")]
                if not jsons:
                    raise ProjectError("VPR 里没有 sequence.json")
                target = jsons[0]
            raw = z.read(target)
    except zipfile.BadZipFile as exc:
        raise ProjectError("VPR 不是有效的 ZIP（可能是别的格式改了扩展名）") from exc

    text = raw.decode("utf-8-sig", errors="replace").rstrip("\x00 \r\n\t")
    try:
        return json.loads(text)
    except Exception as exc:  # noqa: BLE001
        raise ProjectError(f"VPR 内的 sequence.json 解析失败：{exc}") from exc


def _parse_vpr(path: Path) -> Project:
    data = _vpr_json(path)
    warnings: list[str] = []
    res = float(data.get("resolution") or VPR_TICKS_PER_QUARTER)

    tempo_ev = []
    for ev in ((data.get("masterTrack") or {}).get("tempo") or {}).get("events") or []:
        tempo_ev.append((float(ev.get("pos") or 0) / res,
                         float(ev.get("value") or 12000) / 100.0))
    tmap = _TempoMap(tempo_ev)

    voices = {}
    for v in data.get("voices") or []:
        if isinstance(v, dict) and v.get("compID"):
            voices[str(v["compID"])] = str(v.get("name") or "")

    tracks: list[ProjectTrack] = []
    for i, tr in enumerate(data.get("tracks") or []):
        name = str(tr.get("name") or f"轨道 {i + 1}")
        muted = bool(tr.get("isMuted"))
        parts = tr.get("parts") or []
        if not parts and tr.get("notes"):
            parts = [{"pos": 0, "notes": tr["notes"],
                      "controllers": tr.get("controllers") or []}]

        singer = ""
        raw_notes: list[tuple[float, float, dict]] = []   # (start_tick, end_tick, note)
        ctrl_events: dict[str, list[tuple[float, float]]] = {}  # 控制器名 → (tick, 原始值)
        for p in parts:
            base = float(p.get("pos") or 0)
            voice = p.get("voice") or {}
            if not singer and voice.get("compID"):
                singer = voices.get(str(voice["compID"]), "")
            for n in p.get("notes") or []:
                if not isinstance(n, dict):
                    continue
                st = base + float(n.get("pos") or 0)
                du = float(n.get("duration") or 0)
                raw_notes.append((st, st + du, n))
            for c in p.get("controllers") or []:
                cname = str(c.get("name") or "").strip().lower()
                if not cname:
                    continue
                key = _canon_ctrl(cname)
                for ev in c.get("events") or []:
                    pos = base + float(ev.get("pos") or 0)
                    ctrl_events.setdefault(key, []).append(
                        (pos, float(ev.get("value") or 0)))

        if not raw_notes:
            tracks.append(ProjectTrack(i, name, singer, [], 0.0, muted=muted))
            continue

        raw_notes.sort(key=lambda x: x[0])
        spans = [(tmap.sec(st / res), tmap.sec(en / res)) for st, en, _ in raw_notes]

        # 所有控制器曲线（dynamics / pitchBend / pitchBendSens …）
        curves: dict[str, list[tuple[float, float]]] = {}
        param_info: dict[str, dict] = {}
        for key, evs in ctrl_events.items():
            raw_pts = [(tmap.sec(pos / res), val) for pos, val in evs]
            norm, rng = _normalize_curve(raw_pts, key)
            if len(norm) < 2:
                continue
            curves[key] = norm
            param_info[key] = {"kind": "curve", "points": len(norm), "raw": rng,
                               "flat": _is_flat(rng, key)}

        dyn_curve = Curve(curves.get("dynamics") or [])
        sampled = [dyn_curve.at((a + b) / 2.0, None) if dyn_curve else None
                   for a, b in spans]

        # 力度：优先 dynamics 曲线，没有就用音符 velocity
        note_velocity = [float(n.get("velocity") or 64) for _, _, n in raw_notes]
        if dyn_curve:
            def level_of(k):
                return sampled[k] if sampled[k] is not None else 0.5
        else:
            _vel_map = relative_mapper([v / 127.0 for v in note_velocity], 0.05)
            def level_of(k):
                return _vel_map(note_velocity[k] / 127.0)

        # 音符级通道：velocity（用实际力度，即 dynamics）+ exp.*
        channels: dict[str, list[tuple[float, float, float]]] = {}
        levels = [level_of(k) for k in range(len(spans))]
        channels["velocity"] = [(spans[k][0], spans[k][1], levels[k])
                                for k in range(len(spans))]
        vel_raw = (param_info.get("dynamics") or {}).get("raw") or (
            min(note_velocity), max(note_velocity))
        param_info["velocity"] = {
            "kind": "note", "points": len(levels), "raw": vel_raw,
            "flat": _is_flat(vel_raw, "dynamics" if dyn_curve else "velocity")}

        exp_keys = set()
        for _, _, n in raw_notes:
            exp_keys |= set((n.get("exp") or {}).keys())
        for key in sorted(exp_keys):
            vals = [(n.get("exp") or {}).get(key) for _, _, n in raw_notes]
            if any(v is None for v in vals):
                continue
            if not all(isinstance(v, (int, float)) for v in vals):
                continue
            ch = _normalize_channel([float(v) for v in vals], spans, key)
            if not ch:
                continue
            channels[key] = ch
            param_info[key] = {
                "kind": "note", "points": len(ch),
                "raw": (min(float(v) for v in vals), max(float(v) for v in vals))}

        syllables: list[Syllable] = []
        for k, ((st, en, n), (start, end)) in enumerate(zip(raw_notes, spans)):
            if end <= start:
                end = start + 0.05
            exp = n.get("exp") or {}
            opening = None
            if exp.get("opening") is not None:
                opening = max(0.0, min(1.0, float(exp["opening"]) / 127.0))
            syllables.append(Syllable(
                text=str(n.get("lyric") or ""),
                kind="normal",
                start=start,
                end=end,
                note=int(n.get("number") or 0),
                velocity=level_of(k),
                opening=opening,
                track=i,
            ))

        notes = finalize_syllables(syllables)
        rng = (param_info.get("dynamics") or param_info.get("velocity") or {}).get("raw")
        if not dyn_curve:
            warnings.append(f"「{name}」没有 dynamics 曲线，力度改用音符 velocity")
        tracks.append(ProjectTrack(
            i, name, singer, notes,
            duration=max((s.end for s in notes), default=0.0),
            dynamics_points=len(curves.get("dynamics") or []),
            dynamics_range=rng, muted=muted,
            curves=curves, channels=channels, param_info=param_info))

    if not any(t.notes for t in tracks):
        raise ProjectError("这个 VPR 里没有找到任何音符")
    return Project(path=str(path), kind="vpr", title=path.stem, tracks=tracks,
                   warnings=warnings, bpm=tmap.first_bpm)


# ---------------------------------------------------------------- VSQX


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _children(el, name: str):
    return [c for c in el if _local(c.tag) == name]


def _text(el, name: str, default: str = "") -> str:
    for c in el:
        if _local(c.tag) == name:
            return (c.text or "").strip()
    return default


def _num_text(el, name: str, default: float = 0.0) -> float:
    raw = _text(el, name, "")
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _ctrl_points(el) -> list[tuple[float, float]]:
    """从一个 controller 元素里取 (tick, value) 点，兼容两种写法。"""
    pts = []
    # 写法 A：controller 本身就是单个点（VSQX 常见）
    t = None
    v = None
    for c in el:
        n = _local(c.tag)
        if n in ("t", "postick", "pos"):
            try:
                t = float((c.text or "0").strip())
            except ValueError:
                t = None
        elif n in ("v", "value"):
            try:
                v = float((c.text or "0").strip())
            except ValueError:
                v = None
    if t is not None and v is not None:
        pts.append((t, v))
    # 写法 B：内部还嵌了 <p><t/><v/></p> 之类
    for c in el.iter():
        n = _local(c.tag)
        if n in ("p", "point", "pointlist"):
            pt = _num_text(c, "t", None) if _text(c, "t", "") else None
            pv = _num_text(c, "v", None) if _text(c, "v", "") else None
            if pt is not None and pv is not None:
                pts.append((float(pt), float(pv)))
    return pts


def _parse_vsqx(path: Path) -> Project:
    try:
        root = ET.parse(path).getroot()
    except Exception as exc:  # noqa: BLE001
        raise ProjectError(f"VSQX 不是合法 XML：{exc}") from exc

    warnings: list[str] = []
    res = 480.0
    for el in root.iter():
        if _local(el.tag) == "resolution" and (el.text or "").strip():
            try:
                res = float(el.text.strip()) or 480.0
            except ValueError:
                pass
            break

    tempo_ev = []
    for el in root.iter():
        if _local(el.tag) != "tempo":
            continue
        pos = _num_text(el, "postick", None) if _text(el, "postick", "") else None
        bpm = _num_text(el, "bpm", None) if _text(el, "bpm", "") else None
        if pos is not None and bpm is not None:
            tempo_ev.append((pos / res, bpm / 100.0))
    tmap = _TempoMap(tempo_ev)

    # 歌手名：vVoiceTable 里的 vName
    voice_names = []
    for el in root.iter():
        if _local(el.tag) == "vvoice":
            nm = _text(el, "vname", "")
            if nm:
                voice_names.append(nm)

    tracks_el = [el for el in root.iter() if _local(el.tag) == "vstrack"]
    tracks: list[ProjectTrack] = []
    for i, tr in enumerate(tracks_el):
        name = _text(tr, "trackname", "") or f"轨道 {i + 1}"
        singer = voice_names[i] if i < len(voice_names) else ""
        muted = _text(tr, "isrenderingenabled", "1") in ("0", "false", "False")

        raw_notes: list[tuple[float, float, dict]] = []
        ctrl_pts: dict[str, list[tuple[float, float]]] = {}   # 控制器 → (tick, 原始值)
        for part in [c for c in tr if _local(c.tag) == "vspart"]:
            base = _num_text(part, "t", 0.0)
            for n in [c for c in part if _local(c.tag) == "note"]:
                st = base + _num_text(n, "postick", 0.0)
                du = _num_text(n, "durtick", 0.0)
                raw_notes.append((st, st + du, n))
            for ctrl in [c for c in part if _local(c.tag) == "controller"]:
                pid = ""
                for c in ctrl:
                    if _local(c.tag) in ("pid", "id", "name"):
                        pid = (c.text or "").strip().lower()
                        break
                if not pid:
                    continue
                key = "dynamics" if pid in ("dyn", "dynamics") else pid
                for t, v in _ctrl_points(ctrl):
                    ctrl_pts.setdefault(key, []).append((base + t, v))

        if not raw_notes:
            tracks.append(ProjectTrack(i, name, singer, [], 0.0, muted=muted))
            continue

        raw_notes.sort(key=lambda x: x[0])
        spans = [(tmap.sec(st / res), tmap.sec(en / res)) for st, en, _ in raw_notes]

        curves: dict[str, list[tuple[float, float]]] = {}
        param_info: dict[str, dict] = {}
        for key, pts in ctrl_pts.items():
            norm, rng = _normalize_curve([(tmap.sec(t / res), v) for t, v in pts], key)
            if len(norm) < 2:
                continue
            curves[key] = norm
            param_info[key] = {"kind": "curve", "points": len(norm), "raw": rng,
                               "flat": _is_flat(rng, key)}

        dyn_curve = Curve(curves.get("dynamics") or [])
        sampled = [dyn_curve.at((a + b) / 2.0, None) if dyn_curve else None
                   for a, b in spans]

        note_vel = [_num_text(n, "velocity", 64.0) for _, _, n in raw_notes]
        if dyn_curve:
            def level_of(k):
                return sampled[k] if sampled[k] is not None else 0.5
        else:
            _vel_map = relative_mapper([v / 127.0 for v in note_vel], 0.05)
            def level_of(k):
                return _vel_map(note_vel[k] / 127.0)

        channels: dict[str, list[tuple[float, float, float]]] = {}
        levels = [level_of(k) for k in range(len(spans))]
        channels["velocity"] = [(spans[k][0], spans[k][1], levels[k])
                                for k in range(len(spans))]
        vel_raw = (param_info.get("dynamics") or {}).get("raw") or (
            min(note_vel), max(note_vel))
        param_info["velocity"] = {"kind": "note", "points": len(levels),
                                  "raw": vel_raw,
                                  "flat": _is_flat(vel_raw, "dynamics" if dyn_curve else "velocity")}

        syllables = []
        for k, ((st, en, n), (start, end)) in enumerate(zip(raw_notes, spans)):
            if end <= start:
                end = start + 0.05
            syllables.append(Syllable(
                text=_text(n, "lyric", ""),
                kind="normal", start=start, end=end,
                note=int(_num_text(n, "notenum", 0.0)),
                velocity=level_of(k), track=i,
            ))

        notes = finalize_syllables(syllables)
        rng = (param_info.get("dynamics") or param_info.get("velocity") or {}).get("raw")
        if not dyn_curve:
            warnings.append(f"「{name}」没有 DYN 曲线，力度改用 note velocity")
        tracks.append(ProjectTrack(
            i, name, singer, notes,
            duration=max((s.end for s in notes), default=0.0),
            dynamics_points=len(curves.get("dynamics") or []),
            dynamics_range=rng, muted=muted,
            curves=curves, channels=channels, param_info=param_info))

    if not any(t.notes for t in tracks):
        raise ProjectError("这个 VSQX 里没有找到任何音符")
    return Project(path=str(path), kind="vsqx", title=path.stem, tracks=tracks,
                   warnings=warnings, bpm=tmap.first_bpm)


# ---------------------------------------------------------------- 其它格式


def _parse_midi_like(path: Path) -> Project:
    try:
        syllables = parse_midi(path)
    except Exception as exc:  # noqa: BLE001
        raise ProjectError(f"MIDI 解析失败：{exc}") from exc
    kind = "vsq" if path.suffix.lower() == ".vsq" else "midi"
    tr = ProjectTrack(0, "全部音符", "", syllables,
                      duration=max((s.end for s in syllables), default=0.0))
    try:
        from .midi_parser import read_midi_tempo
        bpm = read_midi_tempo(path)
    except Exception:
        bpm = None
    return Project(path=str(path), kind=kind, title=path.stem, tracks=[tr],
                   bpm=bpm)


def _parse_ust(path: Path) -> Project:
    ext = path.suffix.lower()
    raw_curves: dict[str, list[tuple[float, float]]] = {}
    if ext == ".ustx":
        from .ust_parser import parse_ustx, parse_ustx_curves
        syllables = parse_ustx(path)
        raw_curves = parse_ustx_curves(path)
    else:
        from .ust_parser import parse_sequence
        syllables = parse_sequence(path)

    curves: dict[str, list[tuple[float, float]]] = {}
    param_info: dict[str, dict] = {}
    for name, pts in raw_curves.items():
        norm, rng = _normalize_curve(pts, name)
        if len(norm) < 2:
            continue
        key = "dynamics" if name in ("dyn", "dynamics") else name
        curves[key] = norm
        param_info[key] = {"kind": "curve", "points": len(norm), "raw": rng}

    # 音符级力度（USTX 的 dyn 已折算进 Syllable.velocity）
    channels: dict[str, list[tuple[float, float, float]]] = {}
    spans = [(sy.start, sy.end) for sy in syllables]
    vals = [float(sy.velocity) for sy in syllables]
    if vals and len({round(v, 6) for v in vals}) > 1:
        channels["velocity"] = [(a, b, v) for (a, b), v in zip(spans, vals)]
        param_info["velocity"] = {"kind": "note", "points": len(vals),
                                  "raw": (0.0, 1.0), "flat": True}

    kind = "ustx" if ext == ".ustx" else "ust"
    tr = ProjectTrack(0, "UTAU", "", syllables,
                      duration=max((s.end for s in syllables), default=0.0),
                      dynamics_points=len(curves.get("dynamics") or []),
                      curves=curves, channels=channels, param_info=param_info)
    try:
        from .ust_parser import read_sequence_tempo
        bpm = read_sequence_tempo(path)
    except Exception:
        bpm = None
    return Project(path=str(path), kind=kind, title=path.stem, tracks=[tr],
                   bpm=bpm)


# ---------------------------------------------------------------- 对外接口

_CACHE: dict[tuple[str, float], Project] = {}
_CACHE_LIMIT = 4


def _pitch_normalize(points, center=None, span=None):
    """原始音高（半音） → 0~1：center 处为 0.5，±span 处为 0.15/0.85。"""
    if not points:
        return []
    ys = sorted(v for _, v in points)
    lo = ys[max(0, int(len(ys) * 0.10) - 1)]
    hi = ys[min(len(ys) - 1, int(len(ys) * 0.90))]
    med = ys[len(ys) // 2]
    c = float(center) if center else float(med)
    sp = float(span) if span else max(0.5, (hi - lo) / 2.0)
    sp = max(0.5, sp)
    return [(t, max(0.0, min(1.0, 0.5 + 0.7 * (float(v) - c) / (2.0 * sp))))
            for t, v in points]


def _attach_pitch_curve(track) -> None:
    """用「音符音高」合成音高数据（所有工程格式通用）。

    存两份：
    - ``curves["pitch"]``：0~1 曲线（默认以整轨中位音为 0.5），兼容旧逻辑；
    - ``param_info["pitch"]["points_raw"]``：原始半音值，用户改「基准/跨度」时按它重算，
      这样不会被 p10/p90 的截断吃掉极端高/低音。
    """
    if "pitch" in (track.curves or {}) or not track.notes:
        return
    pts: list[tuple[float, float]] = []
    for n in track.notes:
        try:
            p = float(getattr(n, "note", None))
        except (TypeError, ValueError):
            continue
        if p <= 0:
            continue
        a = float(getattr(n, "start", 0.0))
        b = a + float(getattr(n, "duration", 0.0) or 0.0)
        pts.append((a, p))
        # 结尾点往前挪 1ms：否则和下一个音符的起点同时刻，去重时会被覆盖，
        # 整个音符变成从本音滑到下一个音的斜坡（听起来像一直在滑音）。
        pts.append((max(a, b - 0.001), p))
    if len(pts) < 4:
        return
    # 同一时刻会有「上一音符结束 + 下一音符开始」两个点：后者优先
    dedup: dict[float, float] = {}
    for t, v in pts:
        dedup[t] = v
    pts = sorted(dedup.items())
    ys = [v for _, v in pts]
    if max(ys) - min(ys) < 1.0:       # 整轨同一个音，映射了也没意义
        return
    if track.curves is None:
        track.curves = {}
    if track.param_info is None:
        track.param_info = {}
    track.curves["pitch"] = _pitch_normalize(pts)
    ys_sorted = sorted(ys)
    lo = ys_sorted[max(0, int(len(ys_sorted) * 0.10) - 1)]
    hi = ys_sorted[min(len(ys_sorted) - 1, int(len(ys_sorted) * 0.90))]
    median = ys_sorted[len(ys_sorted) // 2]
    track.param_info["pitch"] = {"kind": "curve", "points": len(pts),
                                 "raw": (min(ys), max(ys)), "flat": False,
                                 "lo": round(lo, 2), "hi": round(hi, 2),
                                 "center": round(median, 2),
                                 "points_raw": pts}


def pitch_center_info(track) -> dict | None:
    """返回该轨音高的建议基准：{"center": 中位音, "span": 建议跨度, "lo", "hi"}。"""
    info = (getattr(track, "param_info", {}) or {}).get("pitch") or {}
    if not info or info.get("flat"):
        return None
    lo, hi = info.get("lo"), info.get("hi")
    if lo is None or hi is None or float(hi) - float(lo) < 1.0:
        return None
    return {"center": float(info.get("center", (lo + hi) / 2)),
            "span": round((float(hi) - float(lo)) / 2.0, 2),
            "lo": float(lo), "hi": float(hi)}


def recenter_pitch_curve(points, info: dict, center=None, span=None):
    """按用户给的「基准音高」重算 0~1 曲线（优先用原始半音点）。"""
    raw = (info or {}).get("points_raw")
    if raw:
        return _pitch_normalize(raw, center, span)
    if not points:
        return points
    lo = float((info or {}).get("lo") or 0.0)
    hi = float((info or {}).get("hi") or 0.0)
    if hi - lo < 1e-6:
        return points
    c = float(center) if center else (lo + hi) / 2.0
    sp = max(0.5, float(span) if span else (hi - lo) / 2.0)
    out = []
    for t, v in points:      # 旧数据没有原始点：只能按 p10/p90 反算（会截断两端）
        raw_v = lo + (float(v) - 0.15) / 0.7 * (hi - lo)
        out.append((t, max(0.0, min(1.0, 0.5 + 0.7 * (raw_v - c) / (2.0 * sp)))))
    return out


def parse_project(path: str | Path) -> Project:
    """解析任意受支持的乐谱/工程文件，返回多轨道结果。"""
    p = Path(path)
    if not p.exists():
        raise ProjectError(f"文件不存在：{p}")
    key = (str(p.resolve()), p.stat().st_mtime)
    hit = _CACHE.get(key)
    if hit is not None:
        return hit

    ext = p.suffix.lower()
    if ext == ".svp":
        proj = _parse_svp(p)
    elif ext == ".vpr":
        proj = _parse_vpr(p)
    elif ext == ".vsqx":
        proj = _parse_vsqx(p)
    elif ext in (".vsq", ".mid", ".midi"):
        proj = _parse_midi_like(p)
    elif ext in (".ust", ".ustx"):
        proj = _parse_ust(p)
    else:
        raise ProjectError(f"不支持的工程格式：{ext or '(无扩展名)'}")

    for tr in proj.tracks:
        _attach_pitch_curve(tr)

    if len(_CACHE) >= _CACHE_LIMIT:
        _CACHE.pop(next(iter(_CACHE)))
    _CACHE[key] = proj
    return proj


def load_track(path: str | Path, track_index: int = 0) -> ProjectTrack:
    """取指定轨道的音符（越界自动夹到有效范围）。"""
    proj = parse_project(path)
    if not proj.tracks:
        raise ProjectError("工程里没有轨道")
    idx = max(0, min(int(track_index or 0), len(proj.tracks) - 1))
    return proj.tracks[idx]


def project_tempo(path: str | Path) -> float | None:
    """任意受支持格式的首个 BPM（工程文件也能取到）。"""
    try:
        proj = parse_project(path)
    except Exception:
        return None
    if proj.bpm and proj.bpm > 0:
        return round(float(proj.bpm), 2)
    return None


def describe(proj: Project, track_index: int = 0) -> str:
    """给界面日志用的一行摘要。"""
    tr = proj.tracks[max(0, min(track_index, len(proj.tracks) - 1))]
    bits = [f"{proj.kind_label} · {tr.name or '轨道'}", f"{len(tr.notes)} 音符",
            f"{tr.duration:.1f} 秒"]
    if tr.dynamics_points:
        bits.append(f"力度点 {tr.dynamics_points}")
    if tr.dynamics_range:
        lo, hi = tr.dynamics_range
        bits.append(f"力度 {lo:.0f}~{hi:.0f}")
    return " · ".join(bits)
