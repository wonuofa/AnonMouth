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
    STATE["spec"] = data.get("spec") or {"mode": "overlay"}
    STATE["language"] = data.get("language") or "auto"
    STATE["format"] = data.get("format") or "MP4 视频 (.mp4)"
    STATE["keyframe"] = data.get("keyframe") or {"a": None, "b": None}
    STATE["overrides"] = data.get("overrides") or []


def save_settings():
    data = {
        "language": STATE["language"],
        "format": STATE["format"],
        "adv_collapsed": False,
        "advanced": STATE["advanced"],
        "spec": STATE["spec"],
        "keyframe": STATE["keyframe"],
        "overrides": STATE["overrides"],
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
        "project": (("工程文件", "*.json"),),
        "preset": (("预设文件", "*.json"),),
    }
    types = pairs.get(kind, (("所有文件", "*.*"),))
    if kind == "folder":
        path = DIALOG.ask(lambda: filedialog.askdirectory(title="选择项目文件夹"))
    else:
        save = kind == "output"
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


def apply_group(path: str):
    """选了一张立绘 → 自动补齐整组（中文命名 / 标准命名都认）。"""
    from gui import group_from_file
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


def set_spec(patch: dict):
    STATE["spec"].update({k: v for k, v in (patch or {}).items()})
    _invalidate()
    return {"ok": True, "spec": STATE["spec"]}


def set_adv(patch: dict):
    STATE["advanced"].update({k: v for k, v in (patch or {}).items()})
    return {"ok": True}


# ---------------------------------------------------------------- 构建

def _signature():
    return json.dumps({"spec": STATE["spec"], "adv": STATE["advanced"],
                       "lang": STATE["language"], "kf": STATE["keyframe"],
                       "ov": STATE["overrides"]}, sort_keys=True,
                      ensure_ascii=False)


def _invalidate():
    BUILT.update(cfg=None, timeline=None, syllables=None, duration=0.0,
                 assets=None, signature=None)
    PREVIEW.update(cfg=None, assets=None, width=0)


def build(force: bool = False):
    """解析素材 → (cfg, syllables, timeline, duration)。带签名缓存。"""
    from gui import prepare_timeline
    sig = _signature()
    if not force and BUILT["signature"] == sig and BUILT["timeline"] is not None:
        return BUILT
    spec = copy.deepcopy(STATE["spec"])
    if not spec.get("character"):
        return {"error": "还没有选立绘"}
    if not spec.get("mouth"):
        return {"error": "还没有口型素材"}
    if not spec.get("midi") and not spec.get("subtitle") and not spec.get("audio"):
        return {"error": "还没有乐谱 / 字幕"}
    spec["advanced"] = STATE["advanced"]
    anchor = STATE["anchor"] or STATE["keyframe"].get("anchor")
    try:
        cfg, syl, timeline, duration = prepare_timeline(
            spec, anchor, STATE["language"])
    except Exception as exc:
        BUILT.update(signature=None)
        return {"error": f"{type(exc).__name__}: {exc}"}
    timeline = _apply_overrides(timeline, cfg)
    BUILT.update(cfg=cfg, timeline=timeline, syllables=syl,
                 duration=duration, assets=None, signature=sig)
    PREVIEW.update(cfg=None, assets=None, width=0)
    return BUILT


def _apply_overrides(timeline, cfg):
    items = STATE.get("overrides") or []
    if not items or timeline is None:
        return timeline
    try:
        from lipsync.overrides import OverrideTable
        return OverrideTable.from_json(items).splice(timeline, cfg["fps"])
    except Exception:
        return timeline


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
    }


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


def frame(t: float, width: int = 900, quality: int = 82):
    from lipsync.renderer import compose_frame, _blink_windows
    b = build()
    if "error" in b:
        return None
    cfg, assets = preview_cfg(width)
    if not assets:
        return None
    blinks = _blink_windows(cfg, b["duration"])
    t = max(0.0, min(float(t), b["duration"]))
    img = compose_frame(assets, cfg, b["timeline"], t, blinks)
    if not cfg["canvas"].get("background"):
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


def start(quick: bool = False):
    """后台跑完整导出（复用 gui.run_pipeline，行为与原版一致）。"""
    if JOB["running"]:
        return {"ok": False, "error": "正在渲染"}
    b = build()
    if "error" in b:
        return {"ok": False, "error": b["error"]}
    out = auto_output()
    if not out:
        return {"ok": False, "error": "没有输出路径"}
    spec = copy.deepcopy(STATE["spec"])
    spec["advanced"] = dict(STATE["advanced"])
    if quick:
        spec["advanced"]["quick"] = True
        spec["advanced"]["render_quality"] = "标准（快，推荐）"
        p = Path(out)
        out = str(p.with_name(p.stem + "_预览" + p.suffix))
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


# ---------------------------------------------------------------- 汇总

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
        "title": "自动对口型 · 粘土版",
    }


def call(fn: str, args: dict | None = None):
    args = args or {}
    table = {"boot": boot, "pick": pick, "scan": scan, "apply_group": apply_group,
             "set_spec": set_spec, "set_adv": set_adv, "meta": meta,
             "start": start, "cancel": cancel, "poll": poll,
             "open_output": open_output, "set_output": set_output,
             "presets": presets, "apply_preset": apply_preset,
             "save_preset": save_preset, "save_settings": save_settings}
    fn_ = table.get(fn)
    if not fn_:
        return {"ok": False, "error": f"未知接口 {fn}"}
    return fn_(**args)
