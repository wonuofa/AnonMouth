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

def _app_dir() -> Path:
    """应用目录（设置/上传/日志放这里）。

    源码运行 = 项目根目录；PyInstaller 单文件 exe = **exe 所在目录**。
    否则冻结后 `__file__` 指向 _MEIPASS 临时目录，退出即删：设置、拖进来的素材、
    日志全都会丢。
    """
    import sys as _sys
    if getattr(_sys, "frozen", False):
        try:
            return Path(_sys.executable).resolve().parent
        except Exception:
            pass
    return Path(__file__).resolve().parent.parent


ROOT = _app_dir()
SETTINGS = ROOT / ".lipsync_gui.json"
UPLOADS = ROOT / ".uploads"

STATE: dict = {
    "spec": {"mode": "overlay"},
    "advanced": {},
    "language": "auto",
    "format": "MP4 视频 (.mp4)",
    "keyframe": {"a": None, "b": None},
    "overrides": [],
    "eye_overrides": [],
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

def _merge_advanced(raw: dict | None) -> dict:
    """默认值 + 已保存值。

    旧版本（<=v3.17 候选）在全新环境里保存过不少空字符串（数字参数没默认值），
    这些 "" 不能盖掉真实默认值——只有当默认本身就是空（如 pitch_center/span、
    bg_image）时才保留空。用户主动填的非空值一律保留。
    """
    base = dict(_schema().defaults())
    # 已移除功能（双关键帧）的旧键：直接丢弃，别让旧值再进构建/界面
    for k in ("kf_enabled", "kf_period", "kf_ease", "kf_amp", "kf_a", "kf_b"):
        base.pop(k, None)
    for k, v in (raw or {}).items():
        if k in ("kf_enabled", "kf_period", "kf_ease", "kf_amp", "kf_a", "kf_b"):
            continue
        if isinstance(v, str) and not v.strip() and str(base.get(k, "")).strip():
            continue
        if v is None and isinstance(base.get(k), (str, int, float, bool)):
            continue
        base[k] = v
    return base


def load_settings():
    if not SETTINGS.exists():
        # 首次启动也要有完整默认值：否则参数面板输入框全是空白
        STATE["advanced"] = _schema().defaults()
        return
    try:
        data = json.loads(SETTINGS.read_text(encoding="utf-8"))
    except Exception:
        STATE["advanced"] = _schema().defaults()
        return
    STATE["advanced"] = _merge_advanced(data.get("advanced"))
    spec = data.get("spec") or {"mode": "overlay"}
    if spec.get("mouth") and Path(spec["mouth"]).is_file():
        spec["mouth"] = str(Path(spec["mouth"]).parent)
    STATE["spec"] = spec
    STATE["language"] = data.get("language") or "auto"
    raw_adv = data.get("advanced") or {}
    if str(raw_adv.get("language") or "") in ("auto", "zh", "ja", "en"):
        STATE["language"] = str(raw_adv["language"])
    STATE["format"] = data.get("format") or "MP4 视频 (.mp4)"
    STATE["keyframe"] = data.get("keyframe") or {"a": None, "b": None}
    STATE["overrides"] = data.get("overrides") or []
    STATE["eye_overrides"] = data.get("eye_overrides") or []
    STATE["anchor"] = data.get("anchor") or None
    _sync_mov_codec()   # 老设置里 mov_codec 可能停在 prores，按当前格式对齐


def save_settings():
    data = {
        "language": STATE["language"],
        "format": STATE["format"],
        "adv_collapsed": False,
        "advanced": STATE["advanced"],
        "spec": STATE["spec"],
        "keyframe": STATE["keyframe"],
        "overrides": STATE["overrides"],
        "eye_overrides": STATE["eye_overrides"],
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


def _text_active() -> bool:
    """文本模式是否正在驱动时间轴（开关打开 + 有文字）。"""
    spec = STATE["spec"]
    return bool(spec.get("text_mode") and str(spec.get("lyrics_text") or "").strip())


def _source_kind() -> str:
    spec = STATE["spec"]
    if _text_active():
        return "text"
    if spec.get("midi"):
        return "midi"
    if spec.get("subtitle"):
        return "subtitle"
    if spec.get("audio"):
        return "audio"
    return "demo"


def _sync_language() -> None:
    """歌词语言选择在渲染高级区里（advanced.language），STATE.language 才是真正用的那个。"""
    lang = str((STATE.get("advanced") or {}).get("language") or "").strip()
    if lang in ("auto", "zh", "ja", "en"):
        STATE["language"] = lang


def set_text(text: str = "", enabled=None):
    """保存台词文本；enabled=True 启用文本模式（清空文字时自动关闭）。"""
    STATE["spec"]["lyrics_text"] = str(text or "")
    if enabled is not None:
        STATE["spec"]["text_mode"] = bool(enabled)
    if not str(text or "").strip():
        STATE["spec"]["text_mode"] = False
    _invalidate()
    return {"ok": True, "spec": STATE["spec"], "active": _text_active()}


def text_preview(text: str = "", language: str | None = None):
    """文本编辑弹窗里的实时预览：几句、几个音节、大约多长。"""
    try:
        from lipsync.text_lyrics import build_text_syllables
        syl, phrases, info = build_text_syllables(
            str(text or ""), language or STATE["language"], audio_path=None)
        return {"ok": True, "phrases": info["phrases"],
                "syllables": info["syllables"],
                "seconds": round(info["duration"], 1),
                "sample": [s.text for s in syl[:12]]}
    except Exception as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


def pick(kind: str):
    """调系统文件对话框。返回路径或空串。"""
    from tkinter import filedialog
    if DIALOG is None:
        return {"ok": False, "path": "",
                "error": "对话框没准备好（Tk 主循环没起来），先用「① 项目文件夹」试试"}
    pairs = {
        "folder": (("选择项目文件夹", ""),),
        "character": (("立绘图片", "*.png *.jpg *.jpeg *.webp *.bmp"),),
        "image": (("图片", "*.png *.jpg *.jpeg *.webp *.bmp"),),
        "mouth": (("口型图/文件夹", "*.png *.jpg *.jpeg *.webp *.bmp"),),
        "midi": (("乐谱 / 工程文件",
                  "*.mid *.midi *.svp *.vpr *.vsqx *.vsq *.ust *.ustx"),),
        "audio": (("音频", "*.wav *.mp3 *.flac *.ogg *.m4a"),),
        "subtitle": (("字幕 / 歌词", "*.srt *.vtt *.lrc"),),
        "subtitle_out": (("SRT 字幕", "*.srt"),),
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
    # 对话框要挂到 Tk 根窗口上：Edge 的 --app 窗口会把无父窗口的对话框压在后面
    par = getattr(DIALOG, "parent", None)
    common = {"parent": par} if par is not None else {}
    if kind == "folder":
        path = DIALOG.ask(lambda: filedialog.askdirectory(
            title="选择项目文件夹", **common))
    elif kind in ("output", "project_save", "subtitle_out"):
        kw = _save_dialog_args(kind, types)
        kw.update(common)
        path = DIALOG.ask(lambda kw=kw: filedialog.asksaveasfilename(**kw))
    else:
        path = DIALOG.ask(lambda: filedialog.askopenfilename(
            title="选择文件", filetypes=list(types), **common))
    return {"ok": bool(path), "path": path or ""}


def _save_dialog_args(kind: str, types) -> dict:
    """「另存为」对话框的默认值：文件名预填、后缀自动补。

    以前对话框是空的：文件名要自己敲，忘了写后缀又会被当成"目录"去导 PNG 序列帧。
    现在打开时文件名框里就是 `<音频名>_对口型.mov`，用户只要挑个文件夹点保存；
    就算他把名字改成不带后缀，Tk 的 defaultextension 和后端 _fix_output_ext 也会补上。
    """
    if kind == "output":
        cur = Path(auto_output())
        ext = cur.suffix or _fmt_ext()
    elif kind == "subtitle_out":
        cur = Path(auto_output()).with_suffix(".srt")
        ext = ".srt"
    else:
        base = STATE["spec"].get("audio") or STATE["spec"].get("midi") \
            or STATE["spec"].get("character") or str(ROOT)
        cur = Path(str(base)).with_name((_output_stem() or "成片") + PROJECT_EXT)
        ext = PROJECT_EXT
    kw = {"title": "另存为", "filetypes": list(types),
          "initialfile": cur.name, "defaultextension": ext}
    parent = cur.parent
    # 默认输出在 .uploads（拖进来的素材会被复制到那儿）——另存为不该默认钻进去，
    # 手动指定过路径就用那次的目录，否则落到桌面。
    if parent == UPLOADS or UPLOADS in parent.parents:
        desk = Path.home() / "Desktop"
        if desk.is_dir():
            parent = desk
    if parent.is_dir():
        kw["initialdir"] = str(parent)
    return kw


def scan(folder: str):
    from gui import scan_project_folder, detect_flex_groups
    from pathlib import Path as _P
    if not folder:
        return {"ok": False, "error": "没有选择文件夹"}
    folder = str(_P(folder))
    STATE["spec"].pop("manual", None)   # 重新扫文件夹 = 回到自动识别，清掉旧的手动指定
    found = scan_project_folder(_P(folder))
    # 模式/口型组是这次扫描的结论，永远以新文件夹为准（否则旧的整图素材会残留）
    for k in ("mode", "full_shapes", "closed_eye_shapes"):
        if k in found:
            STATE["spec"][k] = found[k]
    # 素材路径：扫到才覆盖，没扫到就保留原来的。
    # 以前这里是整份 update(found)：拿一个只有立绘的文件夹去试整图切换，
    # 会把已经配好的乐谱/音频清成 None → 掉进演示模式、开始生成变灰，
    # 看起来就是「整图切换不能用」。
    for k in ("character", "mouth", "midi", "audio", "subtitle", "blink", "eyes"):
        v = found.get(k)
        if v:
            STATE["spec"][k] = v
    missing = [k for k in ("character", "mouth", "midi") if not STATE["spec"].get(k)]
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
    """a1.png / E2.png / 闭嘴.png 这类是嘴零件，不该占立绘槽位。

    拖进来的文件带 13 位上传时间戳前缀，认之前先去掉。
    """
    stem = _re.sub(r"^\d{13}_", "", Path(str(path)).stem)
    return bool(_MOUTH_STEM.match(stem))


def _is_preview_frame(path) -> bool:
    """浏览器把预览图拖出来会产生 frame.jpg（上传后变成 <时间戳>_frame.jpg）。"""
    p = Path(str(path))
    return bool(_re.match(r"^(\d{13}_)?frame$", p.stem, _re.IGNORECASE)) \
        and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".bmp")


def _mouth_pool() -> Path:
    """拖进来的每张嘴都收进这个固定子目录。

    浏览器上传是把文件复制进 .uploads 的（带时间戳），如果每张都直接落在
    .uploads 根目录，就会和立绘、别的角色的整套整图混在一起 —— 口型只会
    认出零散两三张。统一收进 .uploads/口型/ 之后，拖一张认一张，互不干扰。
    """
    pool = UPLOADS / "口型"
    pool.mkdir(parents=True, exist_ok=True)
    return pool


def _is_mouth_stem(stem: str) -> bool:
    from gui import strip_upload_prefix
    import re as _re
    s = strip_upload_prefix(str(stem)).strip()
    return bool(_re.match(r"^(a|i|u|e|o|closed)(\d*)$", s, _re.IGNORECASE)) \
        or s in ("闭嘴", "闭口", "闭")


def _consolidate_mouth_part(path) -> Path:
    """把一张嘴零件挪进 .uploads/口型/；顺便把根目录里漏下的同类型文件也收进去。"""
    from gui import strip_upload_prefix
    pool = _mouth_pool()
    src = Path(str(path))
    name = strip_upload_prefix(src.stem).strip()
    dest = (pool / name).with_suffix(src.suffix.lower())
    # 先处理这一张（它自己也在 .uploads 根目录里，别在批量整理时被当成"别人的"）
    if src.exists() and src.parent != pool:
        try:
            src.replace(dest)
        except OSError:
            dest = src
    elif not dest.exists():
        dest = src
    # 把以前散落在根目录的嘴零件一起收进来，免得下次又混进立绘堆里
    try:
        for p in UPLOADS.iterdir():
            if not p.is_file() or p.parent == pool or not _is_mouth_stem(p.stem):
                continue
            d = (pool / strip_upload_prefix(p.stem).strip()).with_suffix(p.suffix.lower())
            if p == dest:
                continue
            try:
                p.replace(d)
            except OSError:
                pass
    except OSError:
        pass
    return dest


def _mouth_for_folder(folder) -> str | None:
    """给「刚换上的立绘」找一个能用的口型目录：先看它自己那层，再看口型池。"""
    try:
        from gui import detect_mouth_folder
        f = Path(str(folder))
        mouths = detect_mouth_folder(f)
        if sum(1 for k in mouths if k[:1] in "AIUEO") >= 3:
            return str(f)
        pool = UPLOADS / "口型"
        if pool.is_dir():
            pm = detect_mouth_folder(pool)
            if sum(1 for k in pm if k[:1] in "AIUEO") >= 2:
                return str(pool)
    except Exception:
        pass
    return None


def apply_group(path: str):
    """选了一张立绘 → 自动补齐整组（中文命名 / 标准命名都认）。"""
    from gui import group_from_file
    if _is_preview_frame(path):
        return {"ok": False, "error": "这是预览画面，不是素材文件"}
    STATE["spec"].pop("manual", None)   # 走自动识别导入 → 清掉手动指定，避免旧槽位盖回新素材
    if _is_mouth_part(path):
        # 单独拖进来一张嘴：收进固定口型目录，模式顺手切回贴嘴
        dest = _consolidate_mouth_part(path)
        patch = {"mouth": str(dest.parent)}
        if STATE["spec"].get("mode") == "swap":
            patch.update({"mode": "overlay", "full_shapes": None,
                          "closed_eye_shapes": None})
        STATE["spec"].update(patch)
        _invalidate()
        shapes = len(_mouth_shapes_in(dest.parent))
        return {"ok": True, "spec": STATE["spec"], "grouped": False,
                "mouth_only": True, "mouth_count": shapes}

    g = group_from_file(path)
    if g and not g.get("character"):
        # 只凑到同组的「张嘴」图、还没有基础立绘（如一次拖多张时先处理到睁眼张嘴X）：
        # 不算完整组，按普通单张处理；等整组齐了后面对 apply_group 会认成 swap
        g = None
    if not g:
        # 没有配成套的整图：这就是一张普通立绘，必须退回贴嘴模式。
        # 以前只改 character、没清 full_shapes，整图切换的旧角色会继续生效，
        # 表现就是「立绘锁死，换不了」。
        folder = Path(path).parent
        patch = {"character": path, "mode": "overlay",
                 "full_shapes": None, "closed_eye_shapes": None}
        # 同目录有口型就一起配上；没有就看之前攒下来的「口型」池
        m = _mouth_for_folder(folder)
        if m:
            patch["mouth"] = m
        STATE["spec"].update(patch)
        _invalidate()
        return {"ok": True, "spec": STATE["spec"], "grouped": False,
                "single": True}
    STATE["spec"].update({
        "character": g["character"], "mode": "swap",
        "full_shapes": g["full_shapes"],
        "closed_eye_shapes": g.get("closed_eye_shapes") or None,
        "mouth": str(Path(g["character"]).parent),
    })
    _invalidate()
    return {"ok": True, "spec": STATE["spec"], "grouped": True}


def _mouth_shapes_in(folder) -> dict:
    try:
        from gui import detect_mouth_folder
        return detect_mouth_folder(Path(str(folder)))
    except Exception:
        return {}


# ---------------------------------------------------------------- 逐个手动导入
# 自动识别（scan / apply_group / detect_mouth_folder）完全不动；手动槽位单独存在
# spec["manual"] 里，只有打开「逐个手动导入」并确定后才生效；之后用普通按钮
# 重新选立绘/口型/模式会自动清掉 manual，回到自动识别。

_MANUAL_BASE = ("A", "I", "U", "E", "O")


def _manual_active(spec: dict) -> bool:
    m = spec.get("manual")
    return bool(isinstance(m, dict) and m.get("mode") == (spec.get("mode") or "overlay")
                and (m.get("mouths") or {}) and m.get("character"))


def _norm_manual_key(key) -> str:
    s = str(key or "").strip()
    if not s:
        return ""
    low = s.lower()
    if low in ("closed", "闭嘴", "闭口", "闭"):
        return "closed"
    m = _re.match(r"^([aiueo])(\d*)$", low)
    if not m:
        return ""
    num = m.group(2)
    if num in ("", "1"):
        return m.group(1).upper()
    return m.group(1).upper() + num


def _manual_draft(spec: dict, mode: str) -> dict:
    """弹窗里某个模式的初始槽位：已有手动指定优先，否则填自动识别的结果。"""
    manual = spec.get("manual") if isinstance(spec.get("manual"), dict) else {}
    if manual.get("mode") == mode and manual.get("character"):
        return {
            "character": manual.get("character") or "",
            "blink": manual.get("blink") or "",
            "mouths": dict(manual.get("mouths") or {}),
        }
    character = spec.get("character") or ""
    if mode == "swap":
        if spec.get("mode") == "swap":
            blink = (spec.get("closed_eye_shapes") or {}).get("closed") or ""
            mouths = {}
            for k, v in (spec.get("full_shapes") or {}).items():
                nk = _norm_manual_key(k)
                if nk and nk != "closed":
                    mouths[nk] = v
            return {"character": character, "blink": blink, "mouths": mouths}
        return {"character": character, "blink": spec.get("blink") or "", "mouths": {}}
    folder = spec.get("mouth")
    mouths = _mouth_shapes_in(folder) if folder and Path(str(folder)).is_dir() else {}
    return {"character": character, "blink": spec.get("blink") or "", "mouths": mouths}


def manual_info():
    """给「逐个手动导入」弹窗：当前模式 + 两种模式各自已经识别的槽位。"""
    spec = STATE["spec"]
    mode = spec.get("mode") if spec.get("mode") in ("overlay", "swap") else "overlay"
    return {"ok": True, "mode": mode,
            "drafts": {"overlay": _manual_draft(spec, "overlay"),
                       "swap": _manual_draft(spec, "swap")}}


def set_manual_slots(mode: str = "overlay", character: str = "",
                     blink: str = "", mouths: dict | None = None):
    """保存「逐个手动导入」的槽位；对应模式/立绘/口型以这里为准。"""
    from gui import IMAGE_EXTS
    mode = "swap" if str(mode) == "swap" else "overlay"

    def _img(path, label, required=False):
        p = str(path or "").strip()
        if not p:
            return ("", f"请先指定{label}") if required else ("", "")
        q = Path(p)
        if not q.is_file():
            return None, f"找不到{label}：{p}"
        if q.suffix.lower() not in IMAGE_EXTS:
            return None, f"{label}不是图片：{q.name}"
        return str(q), ""

    ch, err = _img(character, "睁眼立绘", required=True)
    if err:
        return {"ok": False, "error": err}
    bl, err = _img(blink, "闭眼立绘")
    if err:
        return {"ok": False, "error": err}
    clean = {}
    for k, v in (mouths or {}).items():
        nk = _norm_manual_key(k)
        if not nk or not str(v or "").strip():
            continue
        path, err = _img(v, f"口型 {nk}")
        if err:
            return {"ok": False, "error": err}
        clean[nk] = path
    if not any(k in clean for k in _MANUAL_BASE):
        return {"ok": False, "error": "至少指定 a / i / u / e / o 中的一个元音口型"}
    spec = STATE["spec"]
    old_char = spec.get("character")
    spec["manual"] = {"mode": mode, "character": ch,
                      "blink": bl or "", "mouths": clean}
    spec["character"] = ch
    spec["mode"] = mode
    if mode == "swap":
        # 整图切换：睁眼立绘 = 闭嘴基础立绘；各口型 = 张嘴整图；闭眼立绘给所有口型兜底
        spec["full_shapes"] = {k: v for k, v in clean.items() if k != "closed"}
        spec["closed_eye_shapes"] = {"closed": bl} if bl else None
        spec["blink"] = None
        spec["mouth"] = str(Path(ch).parent)
    else:
        spec["full_shapes"] = None
        spec["closed_eye_shapes"] = None
        spec["blink"] = bl or None
        cur_mouth = spec.get("mouth")
        if not (cur_mouth and Path(str(cur_mouth)).is_dir()):
            spec["mouth"] = str(Path(ch).parent)
    if str(old_char) != str(ch):
        STATE["anchor"] = None
        STATE["output"] = ""
    _invalidate()
    save_settings()
    return {"ok": True, "spec": spec}


def autopair(kind: str, path: str):
    """选了一张图 → 把它同目录的其它素材一起配齐（旧版「一张图补齐整组」）。"""
    from gui import scan_project_folder
    spec = STATE["spec"]
    spec.pop("manual", None)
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
    if spec.get("text_mode") and any(k in filled for k in ("midi", "subtitle")):
        spec["text_mode"] = False       # 扫到了乐谱/字幕：按它们走
        filled.append("切回乐谱/字幕")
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
    patch = dict(patch or {})
    if any(k in patch for k in ("character", "mouth", "mode")):
        # 用普通素材按钮改了立绘/口型/模式 → 以自动识别为准，清掉旧的手动槽位
        STATE["spec"].pop("manual", None)
    if "text_mode" not in patch and (patch.get("midi") or patch.get("subtitle")):
        # 明确选了乐谱/字幕：自动退出文本模式，免得"选完没反应"
        patch["text_mode"] = False
    if "character" in patch and "mode" not in patch:
        new, old = patch.get("character"), STATE["spec"].get("character")
        if new and str(new) != str(old):
            # 换立绘 = 换角色：整套整图切换素材属于上一个角色，必须一起清掉
            patch["mode"] = "overlay"
            patch["full_shapes"] = None
            patch["closed_eye_shapes"] = None
            # 新角色同目录如果有 a/i/u/e/o 小图，口型一起换过来（旧的多半对不上）；
            # 没有就用之前攒下来的「口型」池，避免换完立绘掉进"没有口型素材"
            if "mouth" not in patch:
                m = _mouth_for_folder(Path(str(new)).parent)
                if m:
                    patch["mouth"] = m
    for k, v in patch.items():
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
    man = spec.get("manual")
    if isinstance(man, dict) and man.get("mode") == spec.get("mode"):
        if man.get("character") and not Path(str(man["character"])).exists():
            if "character" not in missing:
                missing.append("character")
        if man.get("blink") and not Path(str(man["blink"])).exists():
            if "blink" not in soft:
                soft.append("blink")
        for v in (man.get("mouths") or {}).values():
            if v and not Path(str(v)).exists():
                if "mouth" not in missing:
                    missing.append("mouth")
                break
    return missing, soft


def set_adv(patch: dict):
    STATE["advanced"].update({k: v for k, v in (patch or {}).items()})
    _sync_language()
    # 回传合并后的完整参数：前端拿它刷新自己的副本，避免一直用旧快照覆盖后端
    return {"ok": True, "advanced": STATE["advanced"]}


# ---------------------------------------------------------------- 构建

def _signature():
    return json.dumps({"spec": STATE["spec"], "adv": STATE["advanced"],
                       "lang": STATE["language"], "kf": STATE["keyframe"],
                       "ov": STATE["overrides"], "eov": STATE["eye_overrides"]}, sort_keys=True,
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
    d.pop("eov", None)
    return json.dumps(d, sort_keys=True, ensure_ascii=False)


def _fix_stale_swap(spec: dict) -> bool:
    """整图切换的素材和当前立绘不是同一个角色时，退回贴嘴模式。

    典型坏状态：先导入一整套 xxx（swap），再拖一张单张立绘进来 ——
    旧代码只换了 character 没清 full_shapes，渲染继续用旧角色的整图，
    用户看到的就是「立绘锁死，换了新图也不变」。
    """
    if spec.get("mode") != "swap":
        return False
    man = spec.get("manual")
    if isinstance(man, dict) and man.get("mode") == "swap":
        return False      # 手动逐项指定过的整图素材：不要按文件名推导去回退模式
    shapes = spec.get("full_shapes") or {}
    ch = spec.get("character")
    if not shapes or not ch:
        return False
    # 立绘本身就是这套整图里的一张 → 肯定没坏，别动
    vals = {str(v) for v in shapes.values() if v}
    vals |= {str(v) for v in (spec.get("closed_eye_shapes") or {}).values() if v}
    if str(ch) in vals:
        return False
    try:
        from gui import parse_image_tags
        key_ch = parse_image_tags(Path(str(ch)).stem)[2]
        sample = next((v for v in shapes.values() if v), None)
        key_g = parse_image_tags(Path(str(sample)).stem)[2] if sample else None
    except Exception:
        return False
    if not key_ch or not key_g or key_ch == key_g:
        return False
    patch = {"mode": "overlay", "full_shapes": None, "closed_eye_shapes": None}
    spec.update(patch)
    STATE["spec"].update(patch)
    return True


def build(force: bool = False):
    """解析素材 → (cfg, syllables, timeline, duration)。

    分两层缓存：素材/参数没变时只把帧覆盖重新拼进时间轴（毫秒级），
    点覆盖按钮不会卡一两秒。
    """
    from gui import prepare_timeline
    _fix_stale_swap(STATE["spec"])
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
        manual_on = _manual_active(spec)
        if not spec.get("character"):
            return {"error": "还没有选立绘"}
        if not spec.get("mouth") and not manual_on:
            return {"error": "还没有口型素材"}
        text_on = bool(spec.get("text_mode") and str(spec.get("lyrics_text") or "").strip())
        if (not spec.get("midi") and not spec.get("subtitle")
                and not spec.get("audio") and not text_on):
            _build_demo()
            BUILT.update(cfg=BASE["cfg"], timeline=BASE["base"], syllables=[],
                         duration=BASE["duration"], signature=_signature())
            return BUILT
        if not manual_on and not _folder_has_vowels(spec.get("mouth")):
            _heal_mouth(spec)
        if not manual_on and spec.get("mouth") and Path(spec["mouth"]).exists() \
                and _mouth_looks_like_art(str(spec["mouth"]), spec.get("character") or ""):
            STATE["spec"]["mouth"] = None
            spec["mouth"] = None
            return {"error": "「" + Path(str(spec.get("character"))).name +
                             "」那一组里没有口型零件：贴嘴模式需要 a/i/u/e/o 小图，"
                             "整图切换需要 character_a.png 这类完整立绘"}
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
    cfg.setdefault("character", {})["eye_overrides"] = _norm_eye_overrides()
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
    # 发力闭眼建议：按这首歌的音高跳进分布，挑一组「段数不太多、总时长占比合适」的参数
    try:
        syl = b.get("syllables") or []
        dur = float(b.get("duration") or 0)
        if syl and dur > 5:
            from lipsync.force_blink import detect_windows
            best = None
            for rise in (6, 7, 8, 9, 10, 11, 12):
                for hold in (0.35, 0.45, 0.6, 0.8, 1.0):
                    w = detect_windows(syl, rise=rise, hold=hold)
                    n = len(w)
                    if n == 0:
                        continue
                    sec = sum(e - s for s, e in w)
                    ratio = sec / dur
                    # 目标：全曲约 6~10 段、闭眼总时长占 8%~14%；阈值太低要罚分
                    score = (abs(n - 8) / 8.0) + abs(ratio - 0.11) * 8.0 \
                        + max(0, 7 - rise) * 0.8
                    if best is None or score < best[0]:
                        best = (score, rise, hold, n, sec)
            if best:
                out["fb_rise"] = best[1]
                out["fb_hold"] = best[2]
                out["fb_count"] = best[3]
                out["fb_seconds"] = round(best[4], 1)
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
    src = _source_kind()
    text_on = src == "text"
    text_like = src in ("text", "subtitle")   # 字幕模式也用「文本时间轴」可视化
    return {
        "ok": True,
        "duration": duration,
        "source": src,
        "text_phrases": list(cfg.get("text_phrases") or []) if text_like else [],
        "text_info": dict(cfg.get("text_info") or {}) if text_like else None,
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
        # 后端可能自愈过素材（贴嘴→整图切换），把最新 spec 带回去给前端对齐
        "spec": STATE["spec"],
        "force_blink": _force_blink_info(cfg),
        "notes": _note_list(b.get("syllables")),
        "eye_overrides": _norm_eye_overrides(),
        "demo": BASE["sig"] == "__demo__",
        "tracks": [] if text_like else _track_list(),
        "track_index": 0 if text_on else int(STATE["spec"].get("midi_track") or 0),
    }


def _note_list(syl) -> list:
    """钢琴卷帘用的音符表：[[start, end, MIDI 音高, 歌词], ...]。"""
    out = []
    for s in syl or []:
        try:
            a = float(getattr(s, "start", 0.0) or 0.0)
            b_ = float(getattr(s, "end", a) or a)
            p = int(getattr(s, "note", 0) or 0)
        except (TypeError, ValueError):
            continue
        if b_ <= a:
            continue
        out.append([round(a, 3), round(b_, 3), p, getattr(s, "text", "") or ""])
    return out


def _force_blink_info(cfg) -> dict:
    """发力闭眼的摘要，给前端显示「找到几段」用。"""
    fb = (cfg.get("character") or {}).get("force_blink") or {}
    wins = [(float(a), float(b)) for a, b in (fb.get("windows") or [])]
    return {"enabled": bool(fb.get("enabled")),
            "count": len(wins),
            "seconds": round(sum(b - a for a, b in wins), 1),
            "first": round(wins[0][0], 1) if wins else None,
            # 卷帘上要把发力段画出来，给到精确区间
            "windows": [[round(a, 2), round(b, 2)] for a, b in wins]}


def _shape_warnings(cfg):
    out = []
    shapes = (cfg.get("mouth") or {}).get("shapes") or {}
    vowels = [k for k in shapes if k[:1] in "AIUEO"]
    if not shapes:
        out.append("口型素材没识别到：贴嘴模式需要 a/i/u/e/o.png，或整图切换的 character_a.png")
    elif not vowels:
        out.append(f"口型素材只有 {len(shapes)} 个（{'、'.join(list(shapes)[:4])}），"
                   "没有 a/i/u/e/o，嘴不会动")
    elif len(vowels) < 3:
        out.append(f"口型只认出 {len(vowels)} 个（{'、'.join(vowels)}），嘴基本不动："
                   "点「口型」那一行的「文件夹…」直接选装 a/i/u/e/o 的那个文件夹")
    fb = (cfg.get("character") or {}).get("force_blink") or {}
    if fb.get("enabled"):
        has_closed = (bool((cfg.get("mouth") or {}).get("closed_eye_shapes"))
                      or bool((cfg.get("character") or {}).get("blink_path"))
                      or bool((cfg.get("eyes") or {}).get("closed_path")))
        if not has_closed:
            out.append("发力闭眼：没有闭眼素材，这段不会真的闭眼"
                       "（整图切换要有闭眼组，贴嘴模式要有闭眼立绘）")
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
    # 当前口型文件夹已经有一套像样的（≥2 个元音）就绝不再动 ——
    # 以前这里会把用户明确选好的「口型」目录顶回立绘所在目录
    if _folder_has_vowels(spec.get("mouth")):
        return False
    folder = Path(str(spec.get("character") or "")).parent
    if not folder.is_dir():
        return False
    # 先试「整图切换」：目录里其实有一整套 xxx睁眼闭嘴 + xxx睁眼张嘴A/E/I/O/U，
    # 只是当前停在贴嘴模式（拖进来时被上传时间戳拆散过组）。
    try:
        from gui import detect_flex_groups
        from gui import parse_image_tags
        key_cur = parse_image_tags(Path(str(spec.get("character") or "")).stem)[2] \
            if spec.get("character") else None
        best = None
        for key, g in detect_flex_groups(folder).items():
            shapes = g.get("full_shapes") or {}
            # 只认「当前立绘这一家」的整图：同目录里别的角色（比如之前在
            # .uploads 里留下的旧角色）绝不能把立绘顶替掉
            same = (not key_cur) or key == key_cur \
                or key_cur.startswith(key) or key.startswith(key_cur)
            if not same:
                continue
            score = sum(1 for k in ("A", "I", "U", "E", "O") if k in shapes)
            if score >= 4 and g.get("character"):
                if best is None or score > best[0]:
                    best = (score, g)
        if best:
            g = best[1]
            patch = {"mode": "swap", "character": g["character"],
                     "full_shapes": g["full_shapes"],
                     "closed_eye_shapes": g.get("closed_eye_shapes"),
                     "mouth": str(folder)}
            spec.update(patch)
            STATE["spec"].update(patch)
            return True
    except Exception:
        pass
    try:
        from gui import detect_mouth_folder
        shapes = detect_mouth_folder(folder)
        cand = sum(1 for k in shapes if k[:1] in "AIUEO")
        # 只换到"比现在更全"的目录：用户已经选好/拖好的那一套不能被顶回旧的
        cur = 0
        cur_dir = spec.get("mouth")
        if cur_dir and str(cur_dir) != str(folder) and Path(str(cur_dir)).is_dir():
            cur = sum(1 for k in detect_mouth_folder(Path(str(cur_dir)))
                      if k[:1] in "AIUEO")
        if cand >= 2 and cand > cur:
            spec["mouth"] = str(folder)
            STATE["spec"]["mouth"] = str(folder)
            return True
    except Exception:
        return False
    return False


def _shape_list(cfg):
    shapes = (cfg.get("mouth") or {}).get("shapes") or {}
    order = {"closed": 0, "A": 1, "I": 2, "U": 3, "E": 4, "O": 5}
    # 只有变体没有主口型（a2/E2…）时，界面上仍显示成主口型（A/E…），
    # 点击覆盖存 A，渲染时 resolve_shape 会落到 A2 —— 别让用户看到一堆 A2/E2。
    shown = []
    for k in shapes:
        base = k.rstrip("0123456789")
        if base != k and base not in shapes:
            k = base
        if k not in shown:
            shown.append(k)
    return sorted(shown, key=lambda k: (order.get(k, 9), k))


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
    # 换轨道 = 换歌手/换歌：输出名跟着新轨道走（手动指定的路径也就作废了）
    STATE["output"] = ""
    _invalidate()
    name = _track_name()
    save_settings()          # 记住这次选择，否则重开又回到旧轨道
    return {"ok": True, "spec": STATE["spec"], "track": name,
            "output": auto_output()}


def _track_line(cfg):
    spec = STATE["spec"]
    if _text_active() or _source_kind() == "subtitle":
        info = cfg.get("text_info") or {}
        ph = cfg.get("text_phrases") or []
        if _text_active():
            how = "音频包络对齐" if info.get("aligned") else "节奏估算"
            return f"台词文本 · {len(ph)} 句 · {info.get('syllables', 0)} 音节 · {how}"
        return f"字幕 · {len(ph)} 句 · {info.get('syllables', 0)} 音节 · 按字幕时间"
    if not spec.get("midi"):
        return ""
    name = Path(spec["midi"]).name
    tname = _track_name()
    owner = f" · {tname}" if tname else ""
    return f"{name} · 轨道 {int(spec.get('midi_track') or 0) + 1}{owner}"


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
    from lipsync.renderer import _blink_windows, apply_eye_overrides
    e = cfg.get("eyes") or {}
    m = cfg.get("mouth") or {}
    fb = (cfg.get("character") or {}).get("force_blink") or {}
    eov = (cfg.get("character") or {}).get("eye_overrides") or []
    key = (round(float(duration), 3),
           float(e.get("blink_min_interval", 2.0)),
           float(e.get("blink_max_interval", 4.6)),
           float(e.get("blink_duration", 0.12)),
           bool(e.get("blink_random", True)),
           bool(e.get("closed_path")) or bool((cfg.get("character") or {}).get("blink_path")),
           str(m.get("mode", "overlay")),
           bool(m.get("closed_eye_shapes")),
           # 发力闭眼的开关/窗口/净空也要进 key，否则改完参数预览还是旧眨眼表
           bool(fb.get("enabled")), bool(fb.get("keep_random", True)),
           float(fb.get("guard") or 0),
           hash(tuple((round(float(a), 2), round(float(b), 2))
                      for a, b in (fb.get("windows") or []))),
           # 手动眼睛覆盖同理
           hash(tuple((round(float(o["start"]), 2), round(float(o["end"]), 2),
                       str(o.get("state")))
                      for o in eov if isinstance(o, dict))))
    if _BLINK["key"] != key:
        _BLINK.update(key=key,
                      windows=apply_eye_overrides(_blink_windows(cfg, duration), cfg))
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


def _fmt_ext() -> str:
    """当前输出格式对应的扩展名。"""
    return FORMATS.get(STATE["format"], (".mp4", None))[0]


def _clean_stem(base) -> str:
    """素材名 → 输出名：去掉拖入时加的 13 位时间戳前缀（1797158835052_）。

    不然自动成片叫 `1797158835052_希区柯克_主唱_对口型.mov`，又长又难认。
    可能返回空串（没有素材时），调用方自己兜底。
    """
    stem = Path(str(base or "")).stem
    stem = _re.sub(r"^\d{13}_", "", stem)
    stem = _re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", stem)   # Windows 文件名非法字符
    stem = _re.sub(r"\s+", "_", stem.strip())
    return stem[:60]


def _track_name() -> str:
    """当前选用轨道的名字（SVP/VPR/MIDI 里的轨道名，如「主唱」）。"""
    spec = STATE["spec"]
    if _text_active() or not spec.get("midi"):
        return ""
    idx = int(spec.get("midi_track") or 0)
    try:
        for t in _track_list():
            if int(t.get("index", -1)) == idx:
                return str(t.get("name") or "").strip()
    except Exception:
        pass
    return ""


def _output_stem() -> str:
    """成片主名：优先「工程名 + 轨道名」，没有轨道信息时退回音频名。"""
    spec = STATE["spec"]
    if _text_active():
        a = _clean_stem(spec.get("audio")) if spec.get("audio") else ""
        return (a + "_台词") if a else "台词文本"
    midi_stem = _clean_stem(spec.get("midi")) if spec.get("midi") else ""
    name = _track_name()
    track = _clean_stem(name) if name else ""
    if midi_stem and track:
        if track in midi_stem:
            return midi_stem
        if midi_stem in track:
            return track
        return f"{midi_stem}_{track}"
    if midi_stem:
        return midi_stem
    if track:
        return track
    return _clean_stem(spec.get("audio")) if spec.get("audio") else ""


def _sync_mov_codec():
    """让导出编码器跟着「输出格式」走（原版 Tk 在生成前做这一步）。

    不做的话 build_config 里 mov_codec 永远是 prores —— 选了
    「透明 MOV·RLE 体积小推荐」也照样按 ProRes 4444 编码，体积大十几倍。
    """
    codec = FORMATS.get(STATE["format"], (".mp4", None))[1]
    STATE["advanced"]["mov_codec"] = codec or "prores"


def _fix_output_ext(path: str) -> tuple[str, str]:
    """把输出路径规整成「带当前格式扩展名的文件」，返回 (路径, 提示)。

    为什么需要：`render()` 用「路径没有扩展名或是目录」来判断导出 PNG 序列帧，
    而文件对话框在文件名留空/给的是目录时会直接返回目录路径 —— 于是选了 MOV
    却导出一堆 frame_000001.png。这里统一兜住三种情况：
      · 目录 → 目录里放 <素材名>_对口型<ext>
      · 无扩展名 → 补当前格式的扩展名
      · 扩展名与当前格式不符 → 换成当前格式的扩展名（格式只在高级区改）
    """
    p = Path(str(path))
    ext = _fmt_ext()
    if p.is_dir():
        fixed = p / ((_output_stem() or "成片") + "_对口型" + ext)
        return str(fixed), f"「{p.name}」是文件夹，改成导出到里面的 {fixed.name}"
    if not p.suffix:
        return str(p.with_name(p.name + ext)), f"补上扩展名 → {p.name + ext}"
    if p.suffix.lower() != ext:
        fixed = p.with_suffix(ext)
        return str(fixed), f"扩展名按当前格式改为 {fixed.suffix}"
    return str(p), ""


def _srt_time(t: float) -> str:
    """秒 → SRT 时间戳 HH:MM:SS,mmm。"""
    t = max(0.0, float(t))
    ms_total = int(round(t * 1000.0))
    ms = ms_total % 1000
    total_s = ms_total // 1000
    return "%02d:%02d:%02d,%03d" % (total_s // 3600, (total_s % 3600) // 60,
                                    total_s % 60, ms)


def _srt_rows():
    """当前工程的歌词行：[(start, end, 原文)]，时间用与渲染同一套校准结果。"""
    rows = []
    for ph in (BASE.get("syllables") or []):
        sy = getattr(ph, "syllable", ph)
        text = str(getattr(sy, "text", "") or "").strip()
        if not text:
            continue
        if str(getattr(sy, "kind", "normal")) in ("breath", "continuation"):
            continue            # 换气/延音不是歌词，别写进字幕
        try:
            a, b = float(sy.start), float(sy.end)
        except (TypeError, ValueError):
            continue
        if b <= a:
            b = a + 0.05
        rows.append([a, b, text])
    rows.sort(key=lambda r: r[0])
    return rows


def _srt_items(mode: str = "line", gap: float = 0.3, space: bool = False):
    """把当前 BASE 的音节合并成字幕条目 [[start, end, 文本], ...]。"""
    if (_text_active() or _source_kind() == "subtitle") and str(mode) != "syllable":
        ph = (BASE.get("cfg") or {}).get("text_phrases") or []
        if ph:
            # 文本/字幕模式按句导出：原文整行，不是拼起来的音节
            return [[float(p["start"]), float(p["end"]), str(p["text"])] for p in ph]
    rows = _srt_rows()
    if not rows:
        return []
    try:
        gap = max(0.0, min(10.0, float(gap)))
    except (TypeError, ValueError):
        gap = 0.3

    if str(mode) == "syllable":
        items = [[a, bnd, text] for a, bnd, text in rows]
    else:
        items = []
        cur = None
        for a, bnd, text in rows:
            joined = (" " if space else "") + text
            if cur and (a - cur[1]) <= gap and (bnd - cur[0]) <= 12.0:
                cur[1] = max(cur[1], bnd)
                cur[2] += joined
            else:
                if cur:
                    items.append(cur)
                cur = [a, bnd, text]
        if cur:
            items.append(cur)

    # 太短的字幕看不清：补到 0.6 秒，但别盖住下一条
    for i, it in enumerate(items):
        if it[1] - it[0] >= 0.6:
            continue
        limit = items[i + 1][0] - 0.02 if i + 1 < len(items) else it[0] + 0.6
        if limit > it[0]:
            it[1] = max(it[1], min(it[0] + 0.6, limit))
    return items


def _with_track(track, fn):
    """临时切到指定轨道执行 fn，完后恢复用户原来的轨道设置。"""
    try:
        want = int(track)
    except (TypeError, ValueError):
        want = -1
    if want < 0:
        return fn()
    old = STATE["spec"].get("midi_track")
    try:
        STATE["spec"]["midi_track"] = want
        _invalidate()
        return fn()
    finally:
        if old is None:
            STATE["spec"].pop("midi_track", None)
        else:
            STATE["spec"]["midi_track"] = old
        _invalidate()


def srt_preview(track: int = -1, mode: str = "line", gap: float = 0.3,
                space: bool = False) -> dict:
    """导出前的预览：这条轨道会出多少条、时间段、开头几句。"""
    def run():
        b = build()
        if "error" in b:
            return {"ok": False, "error": b["error"]}
        items = _srt_items(mode, gap, space)
        if not items:
            return {"ok": False, "error": "这条轨道里没有歌词（音符文本是空的）",
                    "track": int(STATE["spec"].get("midi_track") or 0)}
        return {"ok": True, "count": len(items),
                "track": int(STATE["spec"].get("midi_track") or 0),
                "first": round(items[0][0], 2), "last": round(items[-1][1], 2),
                "sample": [it[2][:60] for it in items[:3]]}
    return _with_track(track, run)


def export_srt(path: str = "", mode: str = "line", gap: float = 0.3,
               space: bool = False, track: int = -1) -> dict:
    """把工程里的歌词「原样」导出成 SRT（罗马音就是罗马音，不做任何转换）。

    mode="line"     ：按停顿合并成句（默认，一句一条字幕）
    mode="syllable" ：一个音符一条（做逐字对齐 / 交给 AI 再匹配用）
    gap             ：合并时允许的最大停顿（秒），超过就断句
    space           ：合并时用空格分隔音节（默认直接连写）
    track           ：要导出哪条轨道（-1 = 当前轨道；只影响这次导出，不改设置）
    """
    def run():
        b = build()
        if "error" in b:
            return {"ok": False, "error": b["error"]}
        items = _srt_items(mode, gap, space)
        if not items:
            return {"ok": False, "error": "这条轨道里没有歌词（音符文本是空的）"}

        out = Path(str(path)) if path else Path(auto_output()).with_suffix(".srt")
        if out.suffix.lower() != ".srt":
            out = out.with_suffix(".srt")
        try:
            out.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

        parts = []
        for i, (a, bnd, text) in enumerate(items, 1):
            parts.append("%d\r\n%s --> %s\r\n%s\r\n" %
                         (i, _srt_time(a), _srt_time(bnd), text))
        try:
            # 用二进制写：文本模式在 Windows 上会把 \r\n 再转成 \r\r\n（字幕软件会认不出来）
            out.write_bytes(("\r\n".join(parts) + "\r\n").encode("utf-8"))
        except OSError as exc:
            return {"ok": False, "error": f"写入失败：{exc}"}

        return {"ok": True, "path": str(out), "count": len(items),
                "mode": "syllable" if str(mode) == "syllable" else "line",
                "gap": gap, "space": bool(space),
                "track": int(STATE["spec"].get("midi_track") or 0),
                "first": round(items[0][0], 2), "last": round(items[-1][1], 2)}
    return _with_track(track, run)


def auto_output() -> str:
    if STATE.get("output"):
        # 打开工程 / 切换格式后，手动路径也要跟着当前格式走
        fixed, _note = _fix_output_ext(STATE["output"])
        return fixed
    ext = _fmt_ext()
    base = STATE["spec"].get("audio") or STATE["spec"].get("midi") \
        or STATE["spec"].get("character") or str(ROOT)
    p = Path(base)
    return str(p.with_name((_output_stem() or "成片") + "_对口型" + ext))


def set_output(path: str):
    if path:
        STATE["output"], note = _fix_output_ext(path)
    else:
        STATE["output"], note = "", ""
    return {"ok": True, "output": auto_output(), "note": note}


def set_format(fmt: str):
    """切换输出格式（只在渲染高级区改）。会按新扩展名重算输出路径。"""
    fmt = str(fmt or "")
    if fmt not in FORMATS:
        return {"ok": False, "error": f"不支持的输出格式：{fmt}"}
    STATE["format"] = fmt
    STATE["output"] = ""
    _sync_mov_codec()
    return {"ok": True, "format": fmt, "output": auto_output()}



# ---------------------------------------------------------------- 只导出嘴
def _flag(v, default: bool = True) -> bool:
    if v is None or v == "":
        return default
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() not in ("0", "false", "off", "no")


def _adv_num(adv: dict, key: str, default: float) -> float:
    try:
        return float(str(adv.get(key)).strip())
    except (TypeError, ValueError):
        return float(default)


def mouth_export_info(disable=None):
    """导出面板要显示的效果清单：每一项当前是开是关、关键数值多少。

    disable 传面板里已关掉的效果 → 裁切尺寸按「关掉之后」算，和实际导出一致。
    """
    adv = dict(STATE.get("advanced") or {})
    spec = STATE.get("spec") or {}
    mode = str(spec.get("mode") or "overlay")
    if mode == "swap":
        return {"ok": True, "available": False, "has_mouth": False,
                "reason": "当前是整图切换：嘴和身体在同一张图里，导不出单独的嘴。"
                          "需要先在素材卡切回「① 贴嘴模式」。"}
    # 只有真的有口型素材（贴嘴模式的 a/i/u/e/o 小嘴图）才允许只导出嘴
    mouth_dir = spec.get("mouth")
    mouth_shapes = _mouth_shapes_in(mouth_dir) if mouth_dir else {}
    if not mouth_dir or not mouth_shapes:
        return {"ok": True, "available": False, "has_mouth": False,
                "reason": "还没有口型素材：只导出嘴需要贴嘴模式的 a/i/u/e/o 小嘴图，"
                          "先在素材卡导入口型素材（或切回「① 贴嘴模式」）。"}
    try:
        links = json.loads(adv.get("mod_links") or "[]")
        links = links if isinstance(links, list) else []
    except Exception:
        links = []
    ov = STATE.get("overrides") or []
    fx = [
        {"key": "breath", "label": "呼吸缩放",
         "on": _flag(adv.get("breath_enabled"), True),
         "detail": "幅度 %s%% · 周期 %ss" % (
             round(_adv_num(adv, "breath", 0.6) * 100, 2),
             _adv_num(adv, "breath_period", 3.2))},
        {"key": "bounce", "label": "说话弹跳（含挤压）",
         "on": _flag(adv.get("bounce_enabled"), True),
         "detail": "%s px · %s Hz" % (
             _adv_num(adv, "bounce_amp", 6), _adv_num(adv, "bounce_freq", 1.0))},
        {"key": "spin", "label": "陀螺转 / 转身",
         "on": _flag(adv.get("spin_enabled"), False),
         "detail": "周期 %ss" % _adv_num(adv, "spin_period", 3.0)},
        {"key": "pulse", "label": "音频响应",
         "on": _flag(adv.get("pulse_enabled"), False),
         "detail": "增益 %s%% · 目标 %s" % (
             _adv_num(adv, "pulse_gain", 100), adv.get("pulse_target") or "弹跳幅度")},
        {"key": "mod", "label": "参数映射（力度/张力→动画）",
         "on": _flag(adv.get("mod_enabled"), True) and bool(links),
         "detail": "%d 条映射" % len(links)},
        {"key": "vowel", "label": "同元音变体（长音换口型）",
         "on": _flag(adv.get("vowel_variant"), False),
         "detail": "长音阈值 %ss" % _adv_num(adv, "variant_min_dur", 0.8)},
        {"key": "mouth_base", "label": "嘴部微调（大小/拉伸/旋转/镜像）",
         "on": True,
         "detail": "%s%% · 宽 %s%% · 高 %s%% · 转 %s°%s" % (
             round(_adv_num(adv, "mouth_scale", 0.9) * 100),
             _adv_num(adv, "mouth_stretch_x", 100),
             _adv_num(adv, "mouth_stretch_y", 100),
             _adv_num(adv, "mouth_rotation", 0),
             " · 镜像" if _flag(adv.get("mouth_mirror"), False) else "")},
        {"key": "overrides", "label": "音符级口型覆盖",
         "on": True, "detail": "%d 处" % len(ov)},
    ]
    crop = None
    try:
        cfg = BASE.get("cfg")
        if cfg:
            from lipsync.renderer import mouth_crop_rect, apply_export_effects
            if disable:
                cfg = apply_export_effects(cfg, disable)
            crop = mouth_crop_rect(cfg, BASE.get("base"), BASE.get("duration") or 0.0)
    except Exception:
        crop = None
    return {"ok": True, "available": True, "has_mouth": True,
            "mouth_count": len(mouth_shapes), "mode": mode,
            "formats": [
                {"key": "mov", "label": "MOV（透明底，AE/PR 最稳）"},
                {"key": "mp4", "label": "MP4（绿幕底，剪辑里抠像）"},
            ],
            "fps": (BASE.get("cfg") or {}).get("fps") or 24,
            "canvas": (BASE.get("cfg") or {}).get("canvas", {}) and [
                (BASE["cfg"]["canvas"]).get("width"),
                (BASE["cfg"]["canvas"]).get("height")],
            "crop": list(crop) if crop else None,
            "effects": fx}


def _norm_mouth_fmt(fmt) -> str:
    """只导出嘴的输出容器：mov（真透明）/ mp4（绿幕底，H.264 无 alpha）。"""
    return "mp4" if str(fmt or "").strip().lower().lstrip(".") == "mp4" else "mov"


def _mouth_output(crop_rect=None, codec: str = "prores", fmt: str = "mov") -> str:
    """只导出嘴时的输出路径：…_嘴.mov / …_嘴.mp4（裁切时把窗口尺寸写进文件名）。"""
    base = Path(auto_output())
    stem = str(base.stem)
    for tail in ("_对口型",):
        if stem.endswith(tail):
            stem = stem[:-len(tail)]
    name = stem + "_嘴"
    if crop_rect:
        w = crop_rect[2] - crop_rect[0]
        h = crop_rect[3] - crop_rect[1]
        name += f"_{w}x{h}_x{crop_rect[0]}_y{crop_rect[1]}"
    ext = ".mp4" if _norm_mouth_fmt(fmt) == "mp4" else ".mov"
    return str(base.with_name(name + ext))


def start(force: bool = False, mouth_only: bool = False,
          disable=None, crop: bool = False, codec: str = "prores",
          fmt: str = "mov"):
    """后台跑完整导出（复用 gui.run_pipeline，行为与原版一致）。"""
    if JOB["running"]:
        return {"ok": False, "error": "正在渲染"}
    mouth_only = bool(mouth_only)
    fmt = _norm_mouth_fmt(fmt)
    info = {"disable": [str(x) for x in (disable or [])],
            "mouth_only": mouth_only, "crop": bool(crop),
            "codec": "qtrle" if str(codec) == "qtrle" else "prores",
            "fmt": fmt}
    if mouth_only:
        _info = mouth_export_info()
        if not _info.get("available", True):
            return {"ok": False, "error": _info.get("reason") or "当前模式导不出单独的嘴"}
    else:
        _sync_mov_codec()   # 编码器跟当前格式走（RLE / ProRes）
    b = build()
    if "error" in b:
        return {"ok": False, "error": b["error"]}
    if mouth_only:
        rect = None
        if info["crop"]:
            try:
                from lipsync.renderer import mouth_crop_rect, apply_export_effects
                _cfg = apply_export_effects(b["cfg"], info["disable"])
                rect = mouth_crop_rect(_cfg, BASE.get("base"),
                                       b.get("duration") or 0.0)
            except Exception:
                rect = None
        out = _mouth_output(rect, info["codec"], info["fmt"])
    else:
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
            run_pipeline(spec, STATE["anchor"], STATE["language"], out, q, cancel,
                         export=info)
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

def set_override(t: float, shape: str, hold: bool = False, end: float | None = None):
    from lipsync.overrides import OverrideTable
    fps = BUILT["cfg"]["fps"] if BUILT.get("cfg") else 30
    t = round(round(float(t) * fps) / fps, 4)
    # 同一位置（半帧以内）的旧覆盖先清掉：帧率不同时同一音符会算出 118.125 / 118.1333
    # 两个点，只靠 1e-3 的容差认不出是同一处，结果两条叠在一起。
    near = [o for o in STATE["overrides"] if abs(float(o["t"]) - t) <= 0.5 / fps]
    far = [o for o in STATE["overrides"] if abs(float(o["t"]) - t) > 0.5 / fps]
    table = OverrideTable.from_json(far)
    old = table.set(t, shape, bool(hold),
                    end=(round(float(end), 4) if end is not None else None))
    STATE["overrides"] = table.to_json()
    _invalidate(full=False)
    replaced = old or (near[0] if near else None)
    return {"ok": True, "overrides": STATE["overrides"],
            "replaced": ({"t": replaced.get("t"), "shape": replaced.get("shape"),
                          "hold": replaced.get("hold"), "end": replaced.get("end")}
                         if replaced else None)}


# ---------------------------------------------------------------- 眼睛覆盖
# 钢琴卷帘里「这一句闭眼 / 睁眼」：按区间覆盖，优先级高于发力闭眼与随机眨眼。

_EYE_STATES = ("closed", "open")


def _norm_eye_overrides() -> list:
    out = []
    for it in STATE.get("eye_overrides") or []:
        if not isinstance(it, dict):
            continue
        try:
            a = float(it.get("start"))
            b = float(it.get("end"))
            st = str(it.get("state") or "")
        except (TypeError, ValueError):
            continue
        if st not in _EYE_STATES or b <= a:
            continue
        out.append({"start": round(a, 4), "end": round(b, 4), "state": st})
    return sorted(out, key=lambda x: x["start"])


def eye_overrides():
    return {"ok": True, "eye_overrides": _norm_eye_overrides()}


def set_eye_override(start: float, end: float, state: str = "closed"):
    """在 [start, end) 强制闭眼/睁眼；同起点已有覆盖会替换。"""
    st = str(state or "")
    if st not in _EYE_STATES:
        return {"ok": False, "error": "state 只能是 closed / open"}
    try:
        a, b = float(start), float(end)
    except (TypeError, ValueError):
        return {"ok": False, "error": "时间不对"}
    if b <= a:
        b = a + 1.0 / max(1, int((BUILT.get("cfg") or {}).get("fps") or 30))
    items = [x for x in _norm_eye_overrides() if abs(x["start"] - a) > 0.05]
    items.append({"start": round(a, 4), "end": round(b, 4), "state": st})
    STATE["eye_overrides"] = sorted(items, key=lambda x: x["start"])
    _invalidate(full=False)
    PREVIEW.update(cfg=None, assets=None, width=0)
    return {"ok": True, "eye_overrides": STATE["eye_overrides"]}


def remove_eye_override(start: float):
    try:
        a = float(start)
    except (TypeError, ValueError):
        return {"ok": False, "error": "时间不对"}
    items = [x for x in _norm_eye_overrides() if abs(x["start"] - a) > 0.05]
    STATE["eye_overrides"] = items
    _invalidate(full=False)
    PREVIEW.update(cfg=None, assets=None, width=0)
    return {"ok": True, "eye_overrides": items}


def clear_eye_overrides():
    STATE["eye_overrides"] = []
    _invalidate(full=False)
    PREVIEW.update(cfg=None, assets=None, width=0)
    return {"ok": True, "eye_overrides": []}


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
            "eye_overrides": STATE["eye_overrides"],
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
    STATE["advanced"] = _merge_advanced(data.get("advanced"))
    STATE["spec"] = data.get("spec") or STATE["spec"]
    STATE["language"] = data.get("language") or "auto"
    STATE["format"] = data.get("format") or STATE["format"]
    STATE["keyframe"] = data.get("keyframe") or STATE["keyframe"]
    STATE["overrides"] = data.get("overrides") or []
    STATE["eye_overrides"] = data.get("eye_overrides") or []
    STATE["anchor"] = data.get("anchor") or None
    _sync_mov_codec()   # 工程里存的 format 优先，编码器跟着它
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
        "title": "AnonMouth",
    }


def call(fn: str, args: dict | None = None):
    args = args or {}
    table = {"boot": boot, "pick": pick, "scan": scan, "apply_group": apply_group,
             "set_spec": set_spec, "set_adv": set_adv, "meta": meta,
             "set_text": set_text, "text_preview": text_preview,
             "start": start, "cancel": cancel, "poll": poll,
             "open_output": open_output, "play_output": play_output, "set_output": set_output,
             "set_format": set_format, "export_srt": export_srt,
             "mouth_export_info": mouth_export_info,
             "srt_preview": srt_preview,
             "presets": presets, "apply_preset": apply_preset,
             "save_preset": save_preset, "save_settings": save_settings,
             "set_override": set_override, "set_overrides": set_overrides,
             "remove_override": remove_override,
             "clear_overrides": clear_overrides, "save_project": save_project,
             "eye_overrides": eye_overrides, "set_eye_override": set_eye_override,
             "remove_eye_override": remove_eye_override,
             "clear_eye_overrides": clear_eye_overrides,
             "open_project": open_project, "mouthbox": mouthbox,
             "nudge_anchor": nudge_anchor, "nudge_mouth": nudge_mouth,
             "charbox": charbox, "nudge_char": nudge_char,
             "scale_char": scale_char, "nudge_bg": nudge_bg,
             "scale_bg": scale_bg, "reset_bg": reset_bg,
             "commit_drag": commit_drag,
             "tracks": _track_list, "set_track": set_track, "autopair": autopair,
             "manual_info": manual_info, "set_manual_slots": set_manual_slots,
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
