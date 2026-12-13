"""桌面版（粘土前端）的后端：状态 + 操作。

前端只调 /api/call 里的这些函数；解析、时间轴、渲染、编码全部沿用 lipsync / gui 里
已经验证过的实现，避免出现第二套逻辑。
"""

from __future__ import annotations

import copy
import io
import json
import queue
import threading
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = ROOT / ".lipsync_gui.json"
UPLOADS = ROOT / ".uploads"

STATE: dict = {
    "spec": {"mode": "overlay"},
    "advanced": {},
    "language": "auto",
    "format": "MP4 视频 (.mp4)",
    "keyframe": {"a": None, "b": None},
    "overrides": [],
    "output": "",
    "anchor": None,
}
PREVIEW: dict = {"cfg": None, "assets": None, "width": 0}
BUILT: dict = {"cfg": None, "timeline": None, "syllables": None,
               "duration": 0.0, "assets": None, "signature": None}
BASE: dict = {"sig": None, "cfg": None, "syllables": None,
              "base": None, "duration": 0.0}

# 拖动 / 滚轮这类连续操作先写在这里，不写进 STATE["advanced"]：
# advanced 参与 build 签名，写一次就要重跑整套解析（实测 85ms+重载素材 ≈ 200ms），
# 60fps 拖动会变成 5fps。松手时 commit_drag() 一次性落盘并只重建一次。
DRAG: dict = {"char_dx": None, "char_dy": None, "char_scale": None,
              "bg_dx": None, "bg_dy": None, "bg_scale": None,
              "mouth_scale": None, "mouth_rotation": None}


def _drag_base(key: str) -> float:
    v = DRAG.get(key)
    if v is not None:
        return float(v)
    try:
        return float(STATE["advanced"].get(key) or 0)
    except (TypeError, ValueError):
        return 0.0


def _adv_with_drag() -> dict:
    adv = dict(STATE["advanced"])
    for k, v in DRAG.items():
        if v is not None:
            adv[k] = v
    return adv


def commit_drag():
    """松手：把拖动中的值写进正式参数（只重建一次）。"""
    changed = False
    for k, v in DRAG.items():
        if v is None:
            continue
        STATE["advanced"][k] = (f"{float(v):.4f}" if k == "char_scale"
                               else f"{float(v):.1f}")
        DRAG[k] = None
        changed = True
    if changed:
        _invalidate()
    return {"ok": True, "advanced": {k: STATE["advanced"].get(k)
                                     for k in ("char_dx", "char_dy", "char_scale",
                                               "bg_dx", "bg_dy", "bg_scale",
                                               "mouth_scale", "mouth_rotation")}}
JOB: dict = {"running": False, "lines": [], "progress": 0.0, "error": "",
             "cancel": None, "output": ""}
DIALOG: "DialogBridge | None" = None
PING = {"last": 0.0}


def _schema():
    from desktop import schema
    return schema


# ---------------------------------------------------------------- 设置读写

def load_settings():
    if not SETTINGS.exists():
        return
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except Exception:
        return
    adv = dict(_schema().defaults())
    adv.update(data.get("advanced") or {})
    STATE["advanced"] = adv
    spec = data.get("spec") or {"mode": "overlay"}
    if spec.get("mouth") and Path(spec["mouth"]).is_file():
        spec["mouth"] = str(Path(spec["mouth"]).parent)
    STATE["spec"] = spec
    STATE["language"] = data.get("language") or "auto"
    STATE["format"] = data.get("format") or "MP4 视频 (.mp4)"
    STATE["keyframe"] = data.get("keyframe") or {"a": None, "b": None}
    STATE["overrides"] = data.get("overrides") or []
    STATE["anchor"] = data.get("anchor") or None


def save_settings():
    data = {
        "language": STATE["language"],
        "format": STATE["format"],
        "adv_collapsed": False,
        "advanced": STATE["advanced"],
        "spec": STATE["spec"],
        "keyframe": STATE["keyframe"],
        "overrides": STATE["overrides"],
        "anchor": STATE["anchor"],
    }
    try:
        SETTINGS.write_text(json.dumps(data, ensure_ascii=False, indent=2),
                            encoding="utf-8")
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- 素材

def _spec():
    return STATE["spec"]


def pick(kind: str):
    """调系统文件对话框。返回路径或空串。"""
    from tkinter import filedialog
    if DIALOG is None:
        return ""
    pairs = {
        "folder": (("选择项目文件夹", ""),),
        "character": (("立绘图片", "*.png *.jpg *.jpeg *.webp *.bmp"),),
        "mouth": (("口型图/文件夹", "*.png *.jpg *.jpeg *.webp *.bmp"),),
        "midi": (("乐谱 / 工程文件",
                  "*.mid *.midi *.svp *.vpr *.vsqx *.vsq *.ust *.ustx"),),
        "audio": (("音频", "*.wav *.mp3 *.flac *.ogg *.m4a"),),
        "subtitle": (("字幕 / 歌词", "*.srt *.vtt *.lrc"),),
        "output": (("输出文件", "*.mp4 *.mov *.webm *.gif"),),
        "project": (("沃の发工程 (*.wtf)", "*.wtf"),
                    ("旧版工程 (*.json)", "*.json"),
                    ("所有文件", "*.*")),
        "project_save": (("沃の发工程 (*.wtf)", "*.wtf"),
                         ("旧版工程 (*.json)", "*.json")),
        "bg": (("背景图片", "*.png *.jpg *.jpeg *.webp *.bmp"),
               ("所有文件", "*.*")),
        "preset": (("预设文件", "*.json"),),
    }
    types = pairs.get(kind, (("所有文件", "*.*"),))
    if kind == "folder":
        path = DIALOG.ask(lambda: filedialog.askdirectory(title="选择项目文件夹"))
    else:
        save = kind in ("output", "project_save")
        path = DIALOG.ask(lambda: (filedialog.asksaveasfilename if save
                                   else filedialog.askopenfilename)(
            title="选择文件", filetypes=list(types)))
    return {"ok": bool(path), "path": path or ""}


def scan(folder: str):
    from gui import scan_project_folder, detect_flex_groups
    from pathlib import Path as _P
    if not folder:
        return {"ok": False, "error": "没有选择文件夹"}
    folder = str(_P(folder))
    found = scan_project_folder(_P(folder))
    missing = [k for k in ("character", "mouth", "midi") if not found.get(k)]
    STATE["spec"].update(found)
    STATE["anchor"] = None
    STATE["output"] = ""
    _invalidate()
    groups = {}
    try:
        for key, g in detect_flex_groups(_P(folder)).items():
            if g.get("character") and len(g.get("full_shapes") or {}) > 0:
                groups[key] = g
    except Exception:
        groups = {}
    return {"ok": True, "spec": STATE["spec"], "groups": groups,
            "missing": missing, "folder": folder}


import re as _re

_MOUTH_STEM = _re.compile(r"^(a|i|u|e|o|closed|闭嘴|闭口)[0-9]*$", _re.IGNORECASE)


def _is_mouth_part(path) -> bool:
    """a1.png / E2.png / 闭嘴.png 这类是嘴零件，不该占立绘槽位。"""
    return bool(_MOUTH_STEM.match(Path(str(path)).stem))


def _is_preview_frame(path) -> bool:
    """浏览器把预览图拖出来会产生 frame.jpg（上传后变成 <时间戳>_frame.jpg）。"""
    p = Path(str(path))
    return bool(_re.match(r"^(\d{13}_)?frame$", p.stem, _re.IGNORECASE)) \
        and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def apply_group(path: str):
    """选了一张立绘 → 自动补齐整组（中文命名 / 标准命名都认）。"""
    from gui import group_from_file
    if _is_preview_frame(path):
        return {"ok": False, "error": "这是预览画面，不是素材文件"}
    if _is_mouth_part(path):
        # 单独拖进来一张嘴：只登记它所在的文件夹，绝不碰立绘
        STATE["spec"]["mouth"] = str(Path(path).parent)
        _invalidate()
        return {"ok": True, "spec": STATE["spec"], "grouped": False,
                "mouth_only": True}
    g = group_from_file(path)
    if not g:
        STATE["spec"]["character"] = path
        _invalidate()
        return {"ok": True, "spec": STATE["spec"], "grouped": False}
    STATE["spec"].update({
        "character": g["character"], "mode": "swap",
        "full_shapes": g["full_shapes"],
        "closed_eye_shapes": g.get("closed_eye_shapes") or None,
        "mouth": str(Path(g["character"]).parent),
    })
    _invalidate()
    return {"ok": True, "spec": STATE["spec"], "grouped": True}


def autopair(kind: str, path: str):
    """选了一张图 → 把它同目录的其它素材一起配齐（旧版「一张图补齐整组」）。"""
    from gui import scan_project_folder
    spec = STATE["spec"]
    src = Path(path)
    folder = src.parent if src.is_file() else src
    if not folder.is_dir():
        return {"ok": False, "error": "路径不对"}
    found = scan_project_folder(folder)

    if kind == "character" and src.is_file():
        spec["character"] = str(src)
    elif kind == "mouth":
        spec["mouth"] = str(folder)

    filled = []
    for key in ("character", "mouth", "midi", "audio", "subtitle", "blink", "eyes"):
        if not spec.get(key) and found.get(key):
            spec[key] = found[key]
            filled.append(key)
    # 整个工程是「整图切换」命名（character_a.png 那套），而当前口型认不出元音 → 跟着切模式
    if found.get("mode") == "swap" and found.get("full_shapes") \
            and not _folder_has_vowels(spec.get("mouth")):
        spec["mode"] = "swap"
        spec["full_shapes"] = found["full_shapes"]
        spec["closed_eye_shapes"] = found.get("closed_eye_shapes")
        filled.append("整图切换")
    _invalidate()
    return {"ok": True, "spec": spec, "filled": filled, "folder": str(folder)}


def set_spec(patch: dict):
    for k, v in (patch or {}).items():
        if k == "mouth" and v and Path(v).is_file():
            # 贴嘴模式要的是「口型文件夹」，传单张图的话自动换成它的目录
            v = str(Path(v).parent)
        STATE["spec"][k] = v
    _invalidate()
    return {"ok": True, "spec": STATE["spec"]}


def _check_files(spec: dict) -> tuple[list[str], list[str]]:
    """返回 (缺失的键, 缺了但不致命的键)。致命 = 立绘/口型/乐谱。"""
    missing, soft = [], []
    for key in ("character", "mouth", "midi", "audio", "subtitle",
                "blink", "eyes"):
        v = spec.get(key)
        if isinstance(v, str) and v and not Path(v).exists():
            (soft if key in ("audio", "subtitle", "blink", "eyes") else missing).append(key)
    return missing, soft


def set_adv(patch: dict):
    STATE["advanced"].update({k: v for k, v in (patch or {}).items()})
    return {"ok": True}


# ---------------------------------------------------------------- 构建

def _signature():
    return json.dumps({"spec": STATE["spec"], "adv": STATE["advanced"],
                       "lang": STATE["language"], "kf": STATE["keyframe"],
                       "ov": STATE["overrides"]}, sort_keys=True,
                      ensure_ascii=False)


def _invalidate(full: bool = True):
    """默认整条链路重来（换素材/参数）；帧覆盖、锚点变化不走这里。"""
    BUILT.update(cfg=None, timeline=None, syllables=None, duration=0.0,
                 assets=None, signature=None)
    if full:
        BASE["sig"] = None
        PREVIEW.update(cfg=None, assets=None, width=0)


def _base_signature() -> str:
    """不含帧覆盖的签名：只有素材/参数变了才需要重跑解析。"""
    d = json.loads(_signature())
    d.pop("ov", None)
    return json.dumps(d, sort_keys=True, ensure_ascii=False)


def build(force: bool = False):
    """解析素材 → (cfg, syllables, timeline, duration)。

    分两层缓存：素材/参数没变时只把帧覆盖重新拼进时间轴（毫秒级），
    点覆盖按钮不会卡一两秒。
    """
    from gui import prepare_timeline
    base_sig = _base_signature()
    if force or BASE["sig"] != base_sig or BASE["cfg"] is None:
        spec = copy.deepcopy(STATE["spec"])
        missing, soft = _check_files(spec)
        for key in soft:
            spec[key] = None
            STATE["spec"][key] = None
        if missing:
            names = {"character": "立绘", "mouth": "口型素材", "midi": "乐谱/工程"}
            return {"error": "文件找不到了：" + "、".join(names.get(k, k) for k in missing)
                             + "（可能被移动或删除了，重新选一次）"}
        if not spec.get("character"):
            return {"error": "还没有选立绘"}
        if not spec.get("mouth"):
            return {"error": "还没有口型素材"}
        if not spec.get("midi") and not spec.get("subtitle") and not spec.get("audio"):
            _build_demo()
            BUILT.update(cfg=BASE["cfg"], timeline=BASE["base"], syllables=[],
                         duration=BASE["duration"], signature=_signature())
            return BUILT
        if not _folder_has_vowels(spec.get("mouth")):
            _heal_mouth(spec)
        if spec.get("mouth") and Path(spec["mouth"]).exists() \
                and _mouth_looks_like_art(str(spec["mouth"]), spec.get("character") or ""):
            STATE["spec"]["mouth"] = None
            spec["mouth"] = None
            return {"error": "「" + Path(str(spec.get("character"))).name +
                             "」那一组里没有口型零件：贴嘴模式需要 a/i/u/e/o 小图，"
                             "整图切换需要 character_a.png 这类完整立绘"}
        _heal_mouth(spec)
        spec["advanced"] = _adv_with_drag()
        anchor = (STATE["anchor"] or STATE["keyframe"].get("anchor")
                  or _sidecar_anchor(spec))
        anchor, fixed = _clamp_anchor(anchor, spec)
        if fixed:
            BASE["anchor_fixed"] = True
        if anchor and not STATE["anchor"]:
            # sidecar / 关键帧里找回来的坐标也记下来，后面拖拽才有基准
            STATE["anchor"] = [float(anchor[0]), float(anchor[1])]
        if not fixed:
            BASE["anchor_fixed"] = False
        try:
            cfg, syl, timeline, duration = prepare_timeline(
                spec, anchor, STATE["language"])
        except Exception as exc:
            BASE["sig"] = None
            return {"error": f"{type(exc).__name__}: {exc}"}
        BASE.update(sig=base_sig, cfg=cfg, syllables=syl,
                    base=timeline, duration=duration)
        PREVIEW.update(cfg=None, assets=None, width=0)
    cfg = BASE["cfg"]
    timeline = _apply_overrides(BASE["base"], cfg)
    BUILT.update(cfg=cfg, timeline=timeline, syllables=BASE["syllables"],
                 duration=BASE["duration"], signature=_signature())
    return BUILT


def _apply_overrides(timeline, cfg):
    items = STATE.get("overrides") or []
    if not items or timeline is None:
        return timeline
    try:
        from lipsync.overrides import OverrideTable
        spliced = OverrideTable.from_json(items).splice(timeline, cfg["fps"])
        # splice 只保留 intervals/levels，参数曲线要手动带回来，否则映射会失效
        spliced.params = timeline.params
        return spliced
    except Exception:
        return timeline


DEMO_SEQ = ["closed", "A", "I", "U", "E", "O", "A", "E",
            "closed", "closed", "O", "U", "I", "A", "closed"]
DEMO_STEP = 0.42


def _demo_ready():
    spec = STATE["spec"]
    return bool(spec.get("character") and spec.get("mouth"))


def _build_demo():
    from gui import build_config
    from lipsync.timeline import Timeline
    spec = copy.deepcopy(STATE["spec"])
    spec["advanced"] = STATE["advanced"]
    cfg = build_config(spec, STATE["anchor"], STATE["language"])
    shapes = (cfg.get("mouth") or {}).get("shapes") or {}
    script = [sh if sh in shapes else "closed" for sh in DEMO_SEQ]
    timeline = Timeline(
        intervals=[(i * DEMO_STEP, (i + 1) * DEMO_STEP, sh)
                   for i, sh in enumerate(script)],
        default_shape="closed")
    cfg["fps"] = int(float(STATE["advanced"].get("fps", 30) or 30))
    duration = len(script) * DEMO_STEP
    BASE.update(sig="__demo__", cfg=cfg, syllables=[], base=timeline,
                duration=duration)
    PREVIEW.update(cfg=None, assets=None, width=0)
    return cfg, timeline, duration


def suggest():
    """建议值：呼吸最短停顿（按间隙分布）+ 弹跳频率（按 BPM/120）。"""
    b = build()
    if "error" in b:
        return {"ok": False, "error": b["error"]}
    out = {"ok": True, "breath_min_gap": None, "bounce_freq": None, "bpm": None}
    try:
        from gui import suggest_breath_min_gap
        adv = STATE["advanced"]
        bridge = float(adv.get("bounce_bridge") or 0.4)
        lead = float(adv.get("bounce_lead") or 0.06)
        rel = float(adv.get("bounce_release") or 0.25)
        out["breath_min_gap"] = suggest_breath_min_gap(
            b["timeline"], bridge, lead, rel)
    except Exception:
        pass
    try:
        midi = STATE["spec"].get("midi")
        if midi and Path(midi).exists():
            from lipsync.ust_parser import read_sequence_tempo
            bpm = read_sequence_tempo(midi)
            if bpm:
                out["bpm"] = round(float(bpm), 1)
                out["bounce_freq"] = round(min(4.0, max(0.5, float(bpm) / 120.0)), 2)
    except Exception:
        pass
    # 音高基准建议：整轨中位音（MIDI 60 = C4）
    try:
        midi = STATE["spec"].get("midi")
        if midi and Path(midi).exists():
            from lipsync.project_parser import load_track, pitch_center_info
            tr = load_track(midi, int(STATE["spec"].get("midi_track") or 0))
            pc = pitch_center_info(tr)
            if pc:
                out["pitch_center"] = pc["center"]
                out["pitch_span"] = pc["span"]
                out["pitch_lo"] = pc["lo"]
                out["pitch_hi"] = pc["hi"]
                out["pitch_name"] = _note_name(pc["center"])
    except Exception:
        pass
    return out


def _note_name(v: float) -> str:
    """MIDI 音符号 → 音名（60 = C4）。"""
    names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]
    n = int(round(float(v)))
    octave = n // 12 - 1
    return f"{names[n % 12]}{octave}"


def meta():
    b = build()
    if "error" in b:
        return {"ok": False, "error": b["error"]}
    cfg, timeline, duration = b["cfg"], b["timeline"], b["duration"]
    syl = b["syllables"] or []
    segments = [[round(s, 3), round(e, 3), sh] for s, e, sh in timeline.intervals]
    lyrics = [[round(s.start, 3), round(s.end, 3), s.text or ""]
              for s in syl if getattr(s, "kind", "") != "breath"]
    mod = _mod_series(cfg, timeline, duration)
    return {
        "ok": True,
        "duration": duration,
        "fps": cfg["fps"],
        "canvas": [cfg["canvas"]["width"], cfg["canvas"]["height"]],
        "segments": segments,
        "lyrics": lyrics,
        "overrides": STATE["overrides"],
        "mod": mod,
        "track": _track_line(cfg),
        "layers": _layer_lines(cfg),
        "params": timeline.param_names,
        "has_audio": bool(STATE["spec"].get("audio")),
        "shapes": _shape_list(cfg),
        "warnings": _shape_warnings(cfg),
        "image": _image_size(),
        "anchor": list(STATE["anchor"]) if STATE["anchor"] else None,
        "anchor_fixed": bool(BASE.get("anchor_fixed")),
        "mouth": {"scale": cfg["mouth"].get("scale", 0.9),
                  "rotation": cfg["mouth"].get("rotation", 0.0)},
        "mode": STATE["spec"].get("mode", "overlay"),
        "demo": BASE["sig"] == "__demo__",
        "tracks": _track_list(),
        "track_index": int(STATE["spec"].get("midi_track") or 0),
    }


def _shape_warnings(cfg):
    out = []
    shapes = (cfg.get("mouth") or {}).get("shapes") or {}
    vowels = [k for k in shapes if k[:1] in "AIUEO"]
    if not shapes:
        out.append("口型素材没识别到：贴嘴模式需要 a/i/u/e/o.png，或整图切换的 character_a.png")
    elif not vowels:
        out.append(f"口型素材只有 {len(shapes)} 个（{'、'.join(list(shapes)[:4])}），"
                   "没有 a/i/u/e/o，嘴不会动")
    return out


def _image_dims(path) -> tuple[int, int]:
    from PIL import Image
    try:
        with Image.open(path) as im:
            return im.size
    except Exception:
        return (0, 0)


def _sidecar_anchor(spec: dict):
    """读旧版 Tk 留在立绘旁边的 .<名字>.lipsync.json（嘴巴标定）。

    换前端时最容易丢的就是这个坐标：丢了以后嘴巴落在默认中心，
    而新版又不会自己找回来，看起来就是"标定白做了"。
    """
    ch = spec.get("character")
    if not ch:
        return None
    side = Path(str(ch)).with_name("." + Path(str(ch)).stem + ".lipsync.json")
    if not side.exists():
        return None
    try:
        data = json.loads(side.read_text(encoding="utf-8"))
        ax, ay = float(data["anchor_x"]), float(data["anchor_y"])
    except Exception:
        return None
    iw, ih = _image_dims(ch)
    if not iw or not ih:
        return None
    size = data.get("image_size")
    if isinstance(size, list) and len(size) == 2 and int(size[0]) == iw:
        pass          # 尺寸对得上：直接用
    elif not (-0.2 * iw <= ax <= 1.2 * iw and -0.2 * ih <= ay <= 1.2 * ih):
        return None   # 明显不是这张图的坐标
    if -0.2 * iw <= ax <= 1.2 * iw and -0.2 * ih <= ay <= 1.2 * ih:
        return (ax, ay)
    return None


def _clamp_anchor(anchor, spec: dict):
    """锚点必须留在画面附近，否则嘴巴框会跑到画面外（用户看不见、也点不到）。

    返回 (锚点, 是否被修正过)。
    """
    if not anchor:
        return None, False
    ch = spec.get("character")
    iw, ih = _image_dims(ch) if ch else (0, 0)
    if not iw or not ih:
        return tuple(anchor), False
    try:
        ax, ay = float(anchor[0]), float(anchor[1])
    except (TypeError, IndexError):
        return None, True
    # 允许压到边缘外 12%，但不可能允许拖到图外一倍远
    cx = min(max(ax, -0.12 * iw), 1.12 * iw)
    cy = min(max(ay, -0.12 * ih), 1.12 * ih)
    if abs(cx - ax) > 1e-6 or abs(cy - ay) > 1e-6:
        return (cx, cy), True
    return (ax, ay), False


def _folder_has_vowels(folder) -> bool:
    if not folder or not Path(folder).is_dir():
        return False
    try:
        from gui import detect_mouth_folder
        shapes = detect_mouth_folder(Path(folder))
        return sum(1 for k in shapes if k[:1] in "AIUEO") >= 2
    except Exception:
        return False


def _mouth_looks_like_art(folder: str, character: str) -> bool:
    """口型目录里只有一张图、而且尺寸接近立绘 → 那是立绘，不是嘴零件。"""
    try:
        from gui import IMAGE_EXTS
        from PIL import Image
        files = [p for p in Path(folder).iterdir()
                 if p.is_file() and p.suffix.lower() in IMAGE_EXTS]
        if len(files) != 1 or not character or not Path(character).exists():
            return False
        with Image.open(files[0]) as im:
            a1 = im.width * im.height
        with Image.open(character) as im:
            a2 = im.width * im.height
        return a1 >= 0.5 * a2
    except Exception:
        return False


def _heal_mouth(spec: dict) -> bool:
    """口型素材认不出时，试着从立绘所在目录里再找一遍（常见：拖了单张立绘进来）。"""
    if spec.get("mode") != "overlay":
        return False
    try:
        from gui import detect_mouth_folder
        folder = Path(spec.get("character") or "").parent
        if not folder.is_dir():
            return False
        shapes = detect_mouth_folder(folder)
        if sum(1 for k in shapes if k[:1] in "AIUEO") >= 2:
            spec["mouth"] = str(folder)
            STATE["spec"]["mouth"] = str(folder)
            return True
    except Exception:
        return False
    return False


def _shape_list(cfg):
    shapes = (cfg.get("mouth") or {}).get("shapes") or {}
    order = {"closed": 0, "A": 1, "I": 2, "U": 3, "E": 4, "O": 5}
    return sorted(shapes, key=lambda k: (order.get(k, 9), k))


_IMG_CACHE: dict = {}


def _image_size():
    from PIL import Image
    path = STATE["spec"].get("character")
    if path and path in _IMG_CACHE:
        return _IMG_CACHE[path]
    if not path:
        return [0, 0]
    try:
        with Image.open(path) as im:
            _IMG_CACHE[path] = list(im.size)
            return _IMG_CACHE[path]
    except Exception:
        return [0, 0]


def _track_list():
    path = STATE["spec"].get("midi")
    if not path:
        return []
    try:
        from lipsync.project_parser import parse_project
        proj = parse_project(path)
    except Exception:
        return []
    out = []
    for i, tr in enumerate(proj.tracks):
        out.append({"index": i, "name": tr.name or f"轨道 {i + 1}",
                    "singer": getattr(tr, "singer", "") or "",
                    "notes": len(getattr(tr, "notes", []) or []),
                    "duration": round(float(getattr(tr, "duration", 0) or 0), 1),
                    "dynamics": int(getattr(tr, "dynamics_points", 0) or 0),
                    "muted": bool(getattr(tr, "muted", False))})
    return out


def set_track(index: int):
    STATE["spec"]["midi_track"] = int(index)
    _invalidate()
    return {"ok": True, "spec": STATE["spec"]}


def _track_line(cfg):
    spec = STATE["spec"]
    if not spec.get("midi"):
        return ""
    name = Path(spec["midi"]).name
    return f"{name} · 轨道 {int(spec.get('midi_track') or 0) + 1}"


def _layer_lines(cfg):
    mouth = cfg.get("mouth") or {}
    shapes = mouth.get("shapes") or {}
    mode = "整图切换" if mouth.get("mode") == "swap" else "贴嘴"
    return [f"{mode}", f"{len(shapes)} 个口型"]


def _mod_series(cfg, timeline, duration):
    """映射指示条用的采样（10Hz）：每条映射一段 (v, 乘数)。"""
    from lipsync.renderer import _param_smoothed
    mod = cfg.get("modulation") or {}
    if not mod.get("enabled", True):
        return []
    links = mod.get("links") or []
    smooth = float(mod.get("smooth", 0.06) or 0)
    out = []
    step = 0.1
    for link in links:
        src, tgt = link.get("src"), link.get("target")
        gain = float(link.get("gain") or 0)
        if not src or not gain:
            continue
        vs, fs = [], []
        t = 0.0
        while t <= duration + 0.001:
            v = _param_smoothed(timeline, src, t, smooth)
            if v is None:
                vs.append(None)
                fs.append(None)
            else:
                vs.append(round(float(v), 3))
                fs.append(round(max(0.05, min(4.0, 1 + gain * (float(v) - 0.5) * 2)), 3))
            t += step
        out.append({"src": src, "target": tgt, "gain": gain,
                    "step": step, "v": vs, "f": fs})
    return out


# ---------------------------------------------------------------- 预览帧

def preview_cfg(width: int):
    b = build()
    if "error" in b:
        return None, None
    from gui import _scale_cfg_inplace
    from lipsync.renderer import Assets
    if PREVIEW["cfg"] and PREVIEW["width"] == width:
        return PREVIEW["cfg"], PREVIEW["assets"]
    cfg = copy.deepcopy(b["cfg"])
    p = min(1.0, width / cfg["canvas"]["width"])
    if p < 1.0:
        _scale_cfg_inplace(cfg, p)
    PREVIEW.update(cfg=cfg, assets=Assets(cfg), width=width)
    return cfg, PREVIEW["assets"]


# 眨眼时间表缓存：随机模式下每次调用都会摇出不同结果，
# 预览如果每帧都重摇，眼睛就会变成"单帧随机闪"，看起来像眨眼特别频繁。
_BLINK = {"key": None, "windows": []}


def _blinks_for(cfg: dict, duration: float):
    """按配置缓存一张眨眼表：同一套参数下，预览的每一次取帧都用同一张表。"""
    from lipsync.renderer import _blink_windows
    e = cfg.get("eyes") or {}
    m = cfg.get("mouth") or {}
    key = (round(float(duration), 3),
           float(e.get("blink_min_interval", 2.0)),
           float(e.get("blink_max_interval", 4.6)),
           float(e.get("blink_duration", 0.12)),
           bool(e.get("blink_random", True)),
           bool(e.get("closed_path")) or bool((cfg.get("character") or {}).get("blink_path")),
           str(m.get("mode", "overlay")),
           bool(m.get("closed_eye_shapes")))
    if _BLINK["key"] != key:
        _BLINK.update(key=key, windows=_blink_windows(cfg, duration))
    return _BLINK["windows"]


def frame(t: float, width: int = 900, quality: int = 82):
    from lipsync.renderer import compose_frame
    b = build()
    if "error" in b:
        return None
    cfg, assets = preview_cfg(width)
    if not assets:
        return None
    blinks = _blinks_for(cfg, b["duration"])
    t = max(0.0, min(float(t), b["duration"]))
    img = compose_frame(assets, cfg, b["timeline"], t, blinks)
    if not cfg["canvas"].get("background") and not cfg["canvas"].get("background_path"):
        base = Image.new("RGBA", img.size, (233, 235, 238, 255))
        base.alpha_composite(img)
        img = base
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


# ---------------------------------------------------------------- 渲染导出

FORMATS = {
    "MP4 视频 (.mp4)": (".mp4", None),
    "透明 MOV·RLE 体积小推荐 (.mov)": (".mov", "qtrle"),
    "透明 MOV·ProRes 高质量大体积 (.mov)": (".mov", "prores"),
    "WebM (.webm，内置ffmpeg不支持其透明)": (".webm", None),
    "GIF 动图 (.gif)": (".gif", None),
}


def auto_output() -> str:
    if STATE.get("output"):
        return STATE["output"]
    ext = FORMATS.get(STATE["format"], (".mp4", None))[0]
    base = STATE["spec"].get("audio") or STATE["spec"].get("midi") \
        or STATE["spec"].get("character") or str(ROOT)
    p = Path(base)
    return str(p.with_name(p.stem + "_对口型" + ext))


def set_output(path: str):
    STATE["output"] = path
    return {"ok": True, "output": auto_output()}


def start(force: bool = False):
    """后台跑完整导出（复用 gui.run_pipeline，行为与原版一致）。"""
    if JOB["running"]:
        return {"ok": False, "error": "正在渲染"}
    b = build()
    if "error" in b:
        return {"ok": False, "error": b["error"]}
    out = auto_output()
    if not out:
        return {"ok": False, "error": "没有输出路径"}
    if Path(out).exists() and not force:
        if STATE["advanced"].get("ask_overwrite", True):
            return {"ok": False, "conflict": True, "output": out,
                    "error": "输出文件已存在"}
    if Path(out).exists() and not STATE["advanced"].get("ask_overwrite", True):
        # 不问覆盖：自动改名，不破坏已有文件
        p_out = Path(out)
        for i in range(1, 100):
            cand = p_out.with_name(f"{p_out.stem}_{i}{p_out.suffix}")
            if not cand.exists():
                out = str(cand)
                break
    spec = copy.deepcopy(STATE["spec"])
    spec["advanced"] = dict(STATE["advanced"])
    JOB.update(running=True, lines=[], progress=0.0, error="", output=out,
               cancel=threading.Event())
    q: queue.Queue = queue.Queue()
    cancel = JOB["cancel"]

    def work():
        from gui import run_pipeline
        try:
            run_pipeline(spec, STATE["anchor"], STATE["language"], out, q, cancel)
        except Exception as exc:
            q.put(("error", f"{type(exc).__name__}: {exc}"))
        finally:
            q.put(("__done__", ""))

    threading.Thread(target=work, daemon=True).start()

    def pump():
        while True:
            try:
                kind, text = q.get_nowait()
            except queue.Empty:
                break
            if kind == "__done__":
                JOB["running"] = False
                continue
            if kind == "log":
                JOB["lines"].append(text)
                JOB["lines"] = JOB["lines"][-400:]
            elif kind == "progress":
                try:
                    JOB["progress"] = float(text)
                except Exception:
                    pass
            elif kind == "error":
                JOB["error"] = text
                JOB["lines"].append("错误：" + text)
            elif kind == "status":
                JOB["lines"].append(text)
            elif kind == "done":
                JOB["progress"] = 1.0
                JOB["lines"].append("完成：" + str(text))
            elif kind == "cancelled":
                JOB["lines"].append("已取消")
        if JOB["running"]:
            threading.Timer(0.15, pump).start()

    threading.Timer(0.1, pump).start()
    return {"ok": True, "output": out}


def cancel():
    if JOB["running"] and JOB.get("cancel"):
        JOB["cancel"].set()
        return {"ok": True}
    return {"ok": False}


def poll(since: int = 0):
    lines = JOB["lines"][since:]
    return {"lines": lines, "next": len(JOB["lines"]),
            "running": JOB["running"], "progress": JOB["progress"],
            "error": JOB["error"], "output": JOB["output"]}


def play_output():
    import os
    import subprocess
    out = JOB.get("output") or auto_output()
    if not out or not Path(out).exists():
        return {"ok": False, "error": "还没有生成文件"}
    try:
        os.startfile(out)
    except Exception:
        subprocess.Popen(["explorer", out])
    return {"ok": True}


def open_output():
    import subprocess
    out = JOB.get("output") or auto_output()
    folder = Path(out).parent
    if folder.exists():
        subprocess.Popen(["explorer", str(folder)])
        return {"ok": True}
    return {"ok": False}


# ---------------------------------------------------------------- 预设

def presets():
    from gui import load_user_presets, BUILTIN_PRESETS
    data = dict(BUILTIN_PRESETS)
    data.update(load_user_presets())
    return {"ok": True, "names": list(data), "values": data}


def apply_preset(name: str):
    from gui import load_user_presets, BUILTIN_PRESETS
    data = dict(BUILTIN_PRESETS)
    data.update(load_user_presets())
    vals = data.get(name)
    if not vals:
        return {"ok": False, "error": "没有这个预设"}
    for k, v in vals.items():
        if k in STATE["advanced"]:
            STATE["advanced"][k] = v
    _invalidate()
    return {"ok": True, "advanced": STATE["advanced"]}


def save_preset(name: str):
    from gui import load_user_presets, save_user_presets, PRESET_KEYS
    data = load_user_presets()
    data[name] = {k: STATE["advanced"][k] for k in PRESET_KEYS
                  if k in STATE["advanced"]}
    save_user_presets(data)
    return {"ok": True}


# ---------------------------------------------------------------- 参数映射表

def mod_links() -> str:
    return STATE["advanced"].get("mod_links") or "[]"


def set_mod_links(links: list):
    clean = []
    for it in links or []:
        try:
            src = str(it.get("src") or "")
            tgt = str(it.get("target") or "")
            gain = float(it.get("gain") or 0)
        except (TypeError, ValueError):
            continue
        if src and tgt and abs(gain) > 1e-6:
            clean.append({"src": src, "target": tgt, "gain": gain})
    STATE["advanced"]["mod_links"] = json.dumps(clean, ensure_ascii=False)
    _invalidate()
    return {"ok": True, "links": clean}


# ---------------------------------------------------------------- 自定义口型

def custom_shapes():
    return {"ok": True, "shapes": STATE["spec"].get("custom_shapes") or {},
            "scales": json.loads(STATE["advanced"].get("mouth_scales", "{}") or "{}"),
            "auto": _shape_list(BASE["cfg"]) if BASE.get("cfg") else []}


def add_custom_shape(name: str, path: str):
    if not name or not path:
        return {"ok": False, "error": "名称和图片都要有"}
    cs = STATE["spec"].setdefault("custom_shapes", {}) or {}
    cs[str(name).strip()] = path
    STATE["spec"]["custom_shapes"] = cs
    _invalidate()
    return {"ok": True, "shapes": cs}


def remove_custom_shape(name: str):
    cs = STATE["spec"].get("custom_shapes") or {}
    cs.pop(str(name), None)
    STATE["spec"]["custom_shapes"] = cs or None
    _invalidate()
    return {"ok": True, "shapes": cs}


def set_mouth_scales(scales: dict):
    clean = {}
    for k, v in (scales or {}).items():
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if abs(f - 1.0) > 1e-6:
            clean[str(k)] = round(f, 3)
    STATE["advanced"]["mouth_scales"] = json.dumps(clean, ensure_ascii=False)
    _invalidate()
    return {"ok": True, "scales": clean}


# ---------------------------------------------------------------- 上传（拖拽/粘贴文件）

def upload(name: str, data_b64: str):
    import base64
    import time as _t
    UPLOADS.mkdir(exist_ok=True)
    safe = Path(str(name or "file")).name
    if not safe:
        safe = "file"
    ext = Path(safe).suffix.lower()
    target = UPLOADS / f"{int(_t.time() * 1000)}_{safe}"
    try:
        target.write_bytes(base64.b64decode(data_b64.split(",")[-1]))
    except Exception as exc:
        return {"ok": False, "error": f"存不下这个文件：{exc}"}
    return {"ok": True, "path": str(target), "ext": ext}


# ---------------------------------------------------------------- 帧覆盖

def set_override(t: float, shape: str, hold: bool = False):
    from lipsync.overrides import OverrideTable
    table = OverrideTable.from_json(STATE["overrides"])
    fps = BUILT["cfg"]["fps"] if BUILT.get("cfg") else 30
    t = round(round(float(t) * fps) / fps, 4)
    old = table.set(t, shape, bool(hold))
    STATE["overrides"] = table.to_json()
    _invalidate(full=False)
    return {"ok": True, "overrides": STATE["overrides"],
            "replaced": ({"t": old.t, "shape": old.shape, "hold": old.hold}
                         if old else None)}


def remove_override(t: float):
    """删掉当前生效的那条覆盖（点覆盖或 hold 区间都算）。"""
    fps = BUILT["cfg"]["fps"] if BUILT.get("cfg") else 30
    t = round(round(float(t) * fps) / fps, 4)
    items = sorted(STATE["overrides"], key=lambda o: o["t"])
    target = None
    for ov in items:
        if ov["t"] > t + 1e-6:
            continue
        if ov.get("hold") or abs(ov["t"] - t) <= 0.5 / fps + 1e-6:
            target = ov            # 后设置的优先
    if target is None:
        return {"ok": False, "overrides": STATE["overrides"]}
    STATE["overrides"] = [o for o in items if o is not target]
    _invalidate(full=False)
    return {"ok": True, "overrides": STATE["overrides"],
            "removed": target}


def set_overrides(items: list):
    """整体替换覆盖表（撤销/重做、打开工程用）。"""
    from lipsync.overrides import OverrideTable
    table = OverrideTable.from_json(items or [])
    STATE["overrides"] = table.to_json()
    _invalidate(full=False)
    return {"ok": True, "overrides": STATE["overrides"]}


def clear_overrides():
    STATE["overrides"] = []
    _invalidate(full=False)
    return {"ok": True, "overrides": []}


# ---------------------------------------------------------------- 立绘交互

def _preview_ratio(cfg) -> float:
    """预览画布 / 完整画布 的比例；拖动换算是按「完整画布像素」存。"""
    full = (BASE.get("cfg") or {}).get("canvas", {}).get("width") or 0
    if not full:
        return 1.0
    return max(1e-6, float(cfg["canvas"]["width"]) / float(full))


def charbox(t: float = 0.0, w: int = 900):
    """立绘在预览帧里的包围盒，给前端画拖拽框。"""
    from lipsync.renderer import plan_frame
    b = build()
    if "error" in b:
        return {"ok": False, "error": b["error"]}
    cfg, assets = preview_cfg(w)
    if not cfg:
        return {"ok": False}
    blinks = _blinks_for(cfg, b["duration"])
    _bg, sprites = plan_frame(assets, cfg, b["timeline"], float(t), blinks)
    body = None
    for key, _img, px, py, sw, sh, *_rest in sprites:
        if key in ("char", "charblink") or key.startswith("swap"):
            body = [px, py, sw, sh]
            break
    adv = STATE["advanced"]
    return {"ok": True, "rect": body,
            "canvas": [cfg["canvas"]["width"], cfg["canvas"]["height"]],
            "dx": float(adv.get("char_dx") or 0),
            "dy": float(adv.get("char_dy") or 0),
            "scale": float(adv.get("char_scale") or 0.9)}


def nudge_char(dx: float, dy: float):
    """拖动立绘：dx/dy 是「预览画布像素」，存成完整画布像素。"""
    cfg = PREVIEW.get("cfg")
    if not cfg:
        cfg, _a = preview_cfg(PREVIEW.get("width") or 900)
    if not cfg:
        return {"ok": False, "error": "预览还没准备好"}
    cfg["character"]["x"] = float(cfg["character"].get("x", 0)) + float(dx)
    cfg["character"]["y"] = float(cfg["character"].get("y", 0)) + float(dy)
    p = _preview_ratio(cfg)
    DRAG["char_dx"] = _drag_base("char_dx") + float(dx) / p
    DRAG["char_dy"] = _drag_base("char_dy") + float(dy) / p
    return {"ok": True, "dx": DRAG["char_dx"], "dy": DRAG["char_dy"]}


def nudge_bg(dx: float, dy: float):
    """拖动背景：dx/dy 是预览画布像素，存成完整画布像素（成片一致）。"""
    cfg = PREVIEW.get("cfg")
    if not cfg:
        cfg, _a = preview_cfg(PREVIEW.get("width") or 900)
    if not cfg:
        return {"ok": False, "error": "预览还没准备好"}
    cv = cfg["canvas"]
    cv["bg_dx"] = float(cv.get("bg_dx", 0) or 0) + float(dx)
    cv["bg_dy"] = float(cv.get("bg_dy", 0) or 0) + float(dy)
    p_ratio = _preview_ratio(cfg)
    DRAG["bg_dx"] = _drag_base("bg_dx") + float(dx) / p_ratio
    DRAG["bg_dy"] = _drag_base("bg_dy") + float(dy) / p_ratio
    return {"ok": True, "dx": DRAG["bg_dx"], "dy": DRAG["bg_dy"]}


def scale_bg(mul: float = 1.0):
    """滚轮缩放背景：改 bg_scale(%)，20~600。"""
    cfg = PREVIEW.get("cfg")
    if not cfg:
        cfg, _a = preview_cfg(PREVIEW.get("width") or 900)
    if not cfg:
        return {"ok": False, "error": "预览还没准备好"}
    cur = _drag_base("bg_scale") or 100.0
    pct = max(20.0, min(600.0, cur * max(0.5, min(2.0, float(mul or 1.0)))))
    DRAG["bg_scale"] = pct
    cfg["canvas"]["bg_scale"] = pct / 100.0
    return {"ok": True, "scale": pct}


def reset_bg():
    """背景回到居中 + 铺满 100%。"""
    cfg = PREVIEW.get("cfg")
    STATE["advanced"]["bg_fit"] = "铺满"
    DRAG.update({"bg_dx": 0.0, "bg_dy": 0.0, "bg_scale": 100.0})
    if cfg:
        cfg["canvas"].update({"bg_dx": 0.0, "bg_dy": 0.0,
                              "bg_scale": 1.0, "bg_fit": "铺满"})
    return {"ok": True}


def scale_char(mul: float = 1.0):
    """四角拖拉立绘缩放：按倍数调整，存成 char_scale。"""
    cfg = PREVIEW.get("cfg")
    if not cfg:
        cfg, _a = preview_cfg(PREVIEW.get("width") or 900)
    if not cfg:
        return {"ok": False, "error": "预览还没准备好"}
    mul = max(0.5, min(2.0, float(mul or 1.0)))
    cur = float(cfg["character"].get("scale", 1.0) or 1.0)
    new = max(0.02, min(12.0, cur * mul))
    cfg["character"]["scale"] = new
    ratio = new / max(cur, 1e-6)          # 被夹紧时用真实比例，别用请求值
    DRAG["char_scale"] = max(0.02, min(8.0, _drag_base("char_scale") * ratio))
    return {"ok": True, "scale": DRAG["char_scale"]}


# ---------------------------------------------------------------- 工程文件

PROJECT_EXT = ".wtf"      # 自家工程的“皮”，内容仍是 JSON（按 JSON 解析）


def save_project(path: str):
    if not path:
        return {"ok": False, "error": "没有路径"}
    path = str(path)
    if not Path(path).suffix:
        path += PROJECT_EXT
    data = {"app": "lipsync-clay", "version": 1,
            "spec": STATE["spec"], "advanced": STATE["advanced"],
            "language": STATE["language"], "format": STATE["format"],
            "keyframe": STATE["keyframe"], "overrides": STATE["overrides"],
            # 嘴巴标定：以前漏了它，换个工程打开嘴就跑到默认位置
            "anchor": STATE["anchor"]}
    try:
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2),
                              encoding="utf-8")
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    return {"ok": True, "path": path}


def open_project(path: str):
    if not path:
        return {"ok": False, "error": "没有路径"}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except Exception as exc:
        return {"ok": False, "error": f"读不了这个工程：{exc}"}
    try:
        data = json.loads(text)
    except Exception:
        return {"ok": False,
                "error": "这个文件不是工程文件（工程内容按 JSON 解析，"
                         "只换扩展名不影响读取）"}
    if not isinstance(data, dict) or "spec" not in data:
        return {"ok": False, "error": "这不像本工具的工程文件（缺少 spec 字段）"}
    adv = dict(_schema().defaults())
    adv.update(data.get("advanced") or {})
    STATE["advanced"] = adv
    STATE["spec"] = data.get("spec") or STATE["spec"]
    STATE["language"] = data.get("language") or "auto"
    STATE["format"] = data.get("format") or STATE["format"]
    STATE["keyframe"] = data.get("keyframe") or STATE["keyframe"]
    STATE["overrides"] = data.get("overrides") or []
    STATE["anchor"] = data.get("anchor") or None
    _invalidate()
    return {"ok": True, "boot": boot()}


# ---------------------------------------------------------------- 嘴巴交互

def mouthbox(t: float, w: int = 900):
    """嘴巴在预览帧里的包围盒（帧像素坐标），给前端画变换框。"""
    from lipsync.renderer import plan_frame
    b = build()
    if "error" in b:
        return {"ok": False, "error": b["error"]}
    cfg, assets = preview_cfg(w)
    if not cfg:
        return {"ok": False}
    blinks = _blinks_for(cfg, b["duration"])
    _bg, sprites = plan_frame(assets, cfg, b["timeline"], float(t), blinks)
    mouth = None
    body = None
    for key, _img, px, py, sw, sh, *_rest in sprites:
        if key.startswith("mouth"):
            mouth = [px, py, sw, sh]
            break
        if body is None and (key.startswith("swap") or key in ("char", "character")):
            body = [px, py, sw, sh]
    cw, ch = cfg["canvas"]["width"], cfg["canvas"]["height"]
    if mouth:
        rect, kind = mouth, "mouth"
    else:
        # 当前口型没有独立嘴图（如 closed 且没有 closed.png）：用锚点兜个方框，
        # 否则前端拿不到坐标就不画框，用户以为"选中嘴巴没反应"。
        ax = float(cfg["mouth"].get("anchor_x", cw / 2))
        ay = float(cfg["mouth"].get("anchor_y", ch / 2))
        side = max(10.0, ch * 0.06)
        rect, kind = [ax, ay, side, side], "anchor"
    cx, cy = float(rect[0]), float(rect[1])
    inside = (-0.02 * cw <= cx <= 1.02 * cw) and (-0.02 * ch <= cy <= 1.02 * ch)
    return {"ok": True, "rect": rect, "kind": kind, "inside": inside,
            "canvas": [cw, ch]}


def nudge_anchor(dx: float, dy: float):
    """拖动嘴巴：dx/dy 是「预览画面上的像素」，内部换算成图片坐标。

    嘴巴锚点是图片坐标（0~图片宽/高），渲染时乘立绘缩放得到画布位置，
    所以这里只需要除掉立绘缩放这一层：拖多少画布像素，就换算成多少图片像素。
    """
    cfg = PREVIEW.get("cfg")
    if not cfg:
        cfg, _a = preview_cfg(PREVIEW.get("width") or 900)
    if not cfg:
        return {"ok": False, "error": "预览还没准备好"}
    s_char = float(cfg["character"].get("scale", 1.0) or 1.0)
    d_img_x = float(dx) / max(s_char, 1e-6)
    d_img_y = float(dy) / max(s_char, 1e-6)
    mouth = cfg["mouth"]
    mouth["anchor_x"] = float(mouth.get("anchor_x", 0)) + d_img_x
    mouth["anchor_y"] = float(mouth.get("anchor_y", 0)) + d_img_y

    cur = STATE["anchor"] or (float(mouth["anchor_x"]), float(mouth["anchor_y"]))
    drifted = (float(cur[0]) + d_img_x, float(cur[1]) + d_img_y)
    clamped, fixed = _clamp_anchor(drifted, STATE["spec"])
    STATE["anchor"] = [clamped[0], clamped[1]] if clamped else None
    if clamped:
        mouth["anchor_x"] = float(clamped[0])
        mouth["anchor_y"] = float(clamped[1])
    return {"ok": True, "anchor": STATE["anchor"], "clamped": bool(fixed)}


def nudge_mouth(scale_mul: float = 1.0, rot_delta: float = 0.0,
                keep_canvas: bool = True):
    """滚轮缩放 / 右键旋转：同样只改预览配置。"""
    cfg = PREVIEW.get("cfg")
    if not cfg:
        cfg, _a = preview_cfg(PREVIEW.get("width") or 900)
    if not cfg:
        return {"ok": False, "error": "预览还没准备好"}
    mouth = cfg["mouth"]
    if scale_mul and scale_mul != 1.0:
        mouth["scale"] = max(0.05, min(6.0,
            float(mouth.get("scale", 0.9)) * float(scale_mul)))
    if rot_delta:
        mouth["rotation"] = (float(mouth.get("rotation", 0)) + float(rot_delta))
    DRAG["mouth_scale"] = float(mouth.get("scale", 0.9))
    DRAG["mouth_rotation"] = float(mouth.get("rotation", 0))
    return {"ok": True, "scale": mouth.get("scale"),
            "rotation": mouth.get("rotation")}


# ---------------------------------------------------------------- 汇总

def delete_preset(name: str):
    from gui import load_user_presets, save_user_presets
    data = load_user_presets()
    if name not in data:
        return {"ok": False, "error": "内置预设不能删"}
    data.pop(name)
    save_user_presets(data)
    return {"ok": True}


def import_preset(path: str):
    from gui import load_user_presets, save_user_presets
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception as exc:
        return {"ok": False, "error": f"读不了：{exc}"}
    if not isinstance(data, dict):
        return {"ok": False, "error": "预设文件格式不对"}
    cur = load_user_presets()
    cur.update(data)
    save_user_presets(cur)
    return {"ok": True, "names": list(cur)}


def boot():
    from gui import BUILTIN_PRESETS, load_user_presets
    names = list(dict(BUILTIN_PRESETS)) + [n for n in load_user_presets()
                                           if n not in BUILTIN_PRESETS]
    return {
        "ok": True,
        "schema": _schema().GROUPS,
        "spec": STATE["spec"],
        "advanced": STATE["advanced"],
        "language": STATE["language"],
        "format": STATE["format"],
        "formats": list(FORMATS),
        "presets": names,
        "output": auto_output(),
        "mod_links": json.loads(STATE["advanced"].get("mod_links") or "[]"),
        "custom_shapes": STATE["spec"].get("custom_shapes") or {},
        "title": "自动对口型 · 粘土版",
    }


def call(fn: str, args: dict | None = None):
    args = args or {}
    table = {"boot": boot, "pick": pick, "scan": scan, "apply_group": apply_group,
             "set_spec": set_spec, "set_adv": set_adv, "meta": meta,
             "start": start, "cancel": cancel, "poll": poll,
             "open_output": open_output, "play_output": play_output, "set_output": set_output,
             "presets": presets, "apply_preset": apply_preset,
             "save_preset": save_preset, "save_settings": save_settings,
             "set_override": set_override, "set_overrides": set_overrides,
             "remove_override": remove_override,
             "clear_overrides": clear_overrides, "save_project": save_project,
             "open_project": open_project, "mouthbox": mouthbox,
             "nudge_anchor": nudge_anchor, "nudge_mouth": nudge_mouth,
             "charbox": charbox, "nudge_char": nudge_char,
             "scale_char": scale_char, "nudge_bg": nudge_bg,
             "scale_bg": scale_bg, "reset_bg": reset_bg,
             "commit_drag": commit_drag,
             "tracks": _track_list, "set_track": set_track, "autopair": autopair,
             "suggest": suggest,
             "mod_links": mod_links, "set_mod_links": set_mod_links,
             "custom_shapes": custom_shapes, "add_custom_shape": add_custom_shape,
             "remove_custom_shape": remove_custom_shape,
             "set_mouth_scales": set_mouth_scales, "upload": upload,
             "delete_preset": delete_preset, "import_preset": import_preset}
    fn_ = table.get(fn)
    if not fn_:
        return {"ok": False, "error": f"未知接口 {fn}"}
    return fn_(**args)
