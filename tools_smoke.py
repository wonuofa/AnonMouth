"""素材链路冒烟测试：立绘导入 / 切换 / 口型 / 构建 / 取帧。

用法（项目根目录）：
    .venv\\Scripts\\python.exe tools_smoke.py
    .venv\\Scripts\\python.exe tools_smoke.py "C:\\Users\\wonuofa\\Desktop\\测试"

会在临时目录里跑一份副本（不改你的 .lipsync_gui.json、不动 .uploads），
全部通过退出码 0，任何一项不过退出码 1 并指出是哪一项。
"""

from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_FOLDER = Path.home() / "Desktop" / "测试"

ok_count = 0
fail: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    global ok_count
    if cond:
        ok_count += 1
        print(f"  [OK]   {name}" + (f" — {detail}" if detail else ""))
    else:
        fail.append(name)
        print(f"  [FAIL] {name}" + (f" — {detail}" if detail else ""))


def find_char(folder: Path, prefer: str = "睁眼") -> Path | None:
    imgs = [p for p in folder.glob("*.png") if p.is_file()]
    for p in imgs:
        if "无嘴" in p.stem and prefer in p.stem:
            return p
    for p in imgs:
        if "无嘴" in p.stem:
            return p
    return imgs[0] if imgs else None


def main() -> int:
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_FOLDER
    if not folder.is_dir():
        print(f"素材文件夹不存在：{folder}")
        return 2

    tmp = Path(tempfile.mkdtemp(prefix="lipsync_smoke_"))
    try:
        for name in ("desktop", "lipsync"):
            shutil.copytree(ROOT / name, tmp / name,
                            ignore=shutil.ignore_patterns("__pycache__"))
        for name in ("gui.py", ".lipsync_gui.json"):
            if (ROOT / name).is_file():
                shutil.copy2(ROOT / name, tmp / name)
        if (ROOT / ".uploads").is_dir():
            shutil.copytree(ROOT / ".uploads", tmp / ".uploads")

        cfg = tmp / ".lipsync_gui.json"
        if cfg.is_file():
            txt = cfg.read_text(encoding="utf-8").replace(str(ROOT), str(tmp))
            cfg.write_text(txt, encoding="utf-8")

        os.chdir(tmp)
        sys.path.insert(0, str(tmp))
        from desktop import api

        api.load_settings()

        a = find_char(folder, "睁眼")
        b = find_char(folder, "闭眼")
        print(f"用素材：{folder}")
        print(f"  A={a.name if a else None}  B={b.name if b else None}")
        if not a:
            print("文件夹里没有可用立绘")
            return 2

        # ① 导入立绘（等同拖入）：必须返回结构，且真的换了 character
        r1 = api.apply_group(str(a))
        check("apply_group 返回结果", isinstance(r1, dict) and r1.get("ok") is True,
              repr(r1)[:80])
        check("导入后 character 指向 A",
              isinstance(r1, dict) and Path(r1["spec"]["character"]).name == a.name)

        bld = api.build(force=True)
        check("导入后可构建", "error" not in bld, bld.get("error", ""))
        f1 = api.frame(5.0, 240, 80) if "error" not in bld else b""
        check("导入后可取帧", bool(f1) and len(f1) > 1000, f"{len(f1)} 字节")

        # ② 切换到另一个立绘：必须真的换过去（画面也要变）
        if b and b != a:
            r2 = api.apply_group(str(b))
            check("切换后 character 指向 B",
                  isinstance(r2, dict) and Path(r2["spec"]["character"]).name == b.name,
                  repr(r2)[:80] if isinstance(r2, dict) else repr(r2))
            bld = api.build(force=True)
            f2 = api.frame(5.0, 240, 80) if "error" not in bld else b""
            check("切换后画面变化", bool(f2) and f1 != f2)

            # ③ 再切回来（反复切换）
            r3 = api.apply_group(str(a))
            check("再切回 A 生效",
                  isinstance(r3, dict) and Path(r3["spec"]["character"]).name == a.name)
            api.build(force=True)
            f3 = api.frame(5.0, 240, 80)
            check("切回 A 画面可复现", f3 == f1)

        # ④ 「选择…」走 set_spec（另一条入口）
        rs = api.set_spec({"character": str(a)})
        check("set_spec 换立绘返回 spec",
              isinstance(rs, dict) and Path(rs["spec"]["character"]).name == a.name)
        check("set_spec 会把模式切回贴嘴",
              rs["spec"].get("mode") == "overlay" and not rs["spec"].get("full_shapes"))

        # ⑤ 拖一张嘴：收进口型目录
        mouths = [p for p in folder.glob("*.png")
                  if p.stem.lower() in ("a1", "a", "e1", "i1", "o1", "u1")]
        if mouths:
            rm = api.apply_group(str(mouths[0]))
            check("拖嘴零件：返回口型数量",
                  isinstance(rm, dict) and rm.get("mouth_only") is True
                  and isinstance(rm.get("mouth_count"), int),
                  repr(rm)[:80])
            check("口型目录被指向统一文件夹",
                  isinstance(rm, dict) and Path(rm["spec"]["mouth"]).name == "口型",
                  str(rm.get("spec", {}).get("mouth")) if isinstance(rm, dict) else "")


        # ⑦ 导出 SRT（歌词原样）
        import tempfile as _tf
        out_srt = Path(_tf.gettempdir()) / "lipsync_smoke.srt"
        rs = api.export_srt(path=str(out_srt), mode="line", gap=0.3)
        check("导出 SRT 成功", bool(rs.get("ok")), str(rs.get("error", ""))[:60])
        if rs.get("ok"):
            raw = Path(out_srt).read_bytes()
            check("SRT 是 CRLF 且无多余 \\r", b"\r\r\n" not in raw and b"\r\n" in raw)
            txt = raw.decode("utf-8")
            blocks = [b for b in txt.split("\r\n\r\n") if b.strip()]
            check("SRT 条数与返回一致", len(blocks) == rs["count"],
                  f"{len(blocks)} vs {rs['count']}")
            check("SRT 时间戳格式正确",
                  len(blocks) > 0 and "-->" in blocks[0] and "," in blocks[0].split("\n")[1])
            from lipsync.srt_parser import parse_subtitles
            back = parse_subtitles(str(out_srt))
            check("导出的 SRT 能回读", len(back) == len(blocks), f"{len(back)} 条")
            # 文字必须是工程里的原文（不翻译、不加空格）
            first_text = blocks[0].split("\r\n")[2] if blocks else ""
            check("第一条文字非空且无空格", bool(first_text) and " " not in first_text,
                  first_text[:30])
            # 预览接口（导出弹窗里显示的那行）必须和实际导出条数一致
            pv = api.srt_preview(mode="line", gap=0.3)
            check("srt_preview 与导出条数一致",
                  bool(pv.get("ok")) and pv.get("count") == rs.get("count"),
                  f"{pv.get('count')} vs {rs.get('count')}")
            try:
                out_srt.unlink()
            except OSError:
                pass

        # ⑧ 只导出嘴（给 AE/剪映合成）：效果清单、逐项关闭、纯嘴透明
        from lipsync import renderer as _rd
        mi = api.mouth_export_info()
        check("只导出嘴可用", mi.get("available") is True, str(mi.get("reason") or "")[:60])
        _fx_keys = [e.get("key") for e in (mi.get("effects") or [])]
        check("效果清单 8 项（双关键帧已移除）",
              len(_fx_keys) == 8 and "keyframe" not in _fx_keys,
              str(_fx_keys))
        crop = mi.get("crop")
        check("裁切窗口在画布内",
              bool(crop) and crop[0] >= 0 and crop[1] >= 0
              and crop[2] <= mi["canvas"][0] and crop[3] <= mi["canvas"][1],
              str(crop))
        cfg0 = api.BASE["cfg"]
        cfg1 = _rd.apply_export_effects(cfg0, ["bounce", "breath", "mouth_base"])
        check("逐项关闭生效",
              cfg1["character"]["speech_bounce"]["enabled"] is False
              and cfg1["character"]["breath"]["enabled"] is False
              and abs(cfg1["mouth"]["scale"] - 1.0) < 1e-9)
        fr = _rd.compose_frame(_rd.Assets(cfg1), cfg1, api.BASE["base"],
                               1.0, [], only_mouth=True)
        corners = [fr.getpixel(xy)[3] for xy in
                   [(0, 0), (fr.width - 1, 0), (0, fr.height - 1),
                    (fr.width - 1, fr.height - 1)]]
        check("纯嘴帧四角透明", corners == [0, 0, 0, 0], str(corners))
        nz = sum(1 for v in fr.getchannel("A").getdata() if v > 8)
        check("纯嘴帧里有嘴像素", nz > 0, f"{nz} px")
        check("只导出嘴支持 MOV 与 MP4",
              [f.get("key") for f in (mi.get("formats") or [])] == ["mov", "mp4"],
              str([f.get("key") for f in (mi.get("formats") or [])]))
        check("只导出嘴路径按格式给 .mov / .mp4",
              api._mouth_output(None, "prores", "mov").endswith(".mov")
              and api._mouth_output(None, "prores", "mp4").endswith(".mp4"))
        _old_mouth = api.STATE["spec"].get("mouth")
        _old_mode = api.STATE["spec"].get("mode")
        api.STATE["spec"]["mouth"] = None
        _mi_no = api.mouth_export_info()
        check("没有口型素材时只导出嘴不可用",
              _mi_no.get("available") is False and bool(_mi_no.get("reason")),
              str(_mi_no.get("reason") or "")[:40])
        api.STATE["spec"]["mouth"] = _old_mouth
        api.STATE["spec"]["mode"] = "swap"
        _mi_sw = api.mouth_export_info()
        check("整图切换时只导出嘴不可用",
              _mi_sw.get("available") is False)
        api.STATE["spec"]["mode"] = _old_mode
        # 只有第二套变体（a2/E2/...）没有主口型（a/E/...）时，也要当主口型用；
        # 以前 resolve_shape 找不到 A/E/I/O/U 会全部回退 closed，嘴整首不动。
        from lipsync.config import resolve_shape
        _cfg_v = {
            "mouth": {"shapes": {"A2": "a2.png", "E2": "e2.png", "I2": "i2.png",
                                 "O2": "o2.png", "U2": "u2.png", "closed": "c.png"},
                      "aliases": {}},
            "timing": {"default_shape": "closed"},
        }
        check("缺主口型时同元音变体当主口型用",
              [resolve_shape(x, _cfg_v) for x in ("A", "I", "U", "E", "O")]
              == ["A2", "I2", "U2", "E2", "O2"],
              str({x: resolve_shape(x, _cfg_v) for x in ("A", "I", "U", "E", "O")}))
        check("界面口型名归一成主口型",
              api._shape_list(_cfg_v) == ["closed", "A", "I", "U", "E", "O"],
              str(api._shape_list(_cfg_v)))

        # ⑥ 整图切换（如果有完整一组）
        from gui import detect_flex_groups
        groups = {}
        try:
            groups = detect_flex_groups(folder)
            groups = {k: g for k, g in groups.items()
                      if len(g.get("full_shapes") or {}) >= 4}
        except Exception:
            groups = {}
        if groups:
            key, g = next(iter(groups.items()))
            rg = api.apply_group(str(g["character"]))
            check("整图切换：识别成一组",
                  isinstance(rg, dict) and rg.get("grouped") is True, key)
            check("整图切换：模式变成 swap",
                  isinstance(rg, dict) and rg["spec"].get("mode") == "swap")
            bld = api.build(force=True)
            check("整图切换可构建", "error" not in bld, bld.get("error", ""))

        # ⑨ 文本歌词模式：无音频按节奏估算；有音频按包络对齐
        api.set_spec({"character": str(a), "mode": "overlay",
                      "full_shapes": None, "closed_eye_shapes": None})
        rt = api.set_text("a me no ni o i\n看过很多次的天空", True)
        check("文本模式启用", rt.get("active") is True
              and rt["spec"].get("text_mode") is True)
        bld = api.build(force=True)
        mt = api.meta()
        check("文本模式成为时间轴来源", mt.get("source") == "text",
              str(mt.get("source")))
        check("文本分句 / 音节数正确",
              len(mt.get("text_phrases") or []) == 2
              and len(mt.get("notes") or []) == 14,
              f"{len(mt.get('text_phrases') or [])} 句 / {len(mt.get('notes') or [])} 音节")
        check("文本模式不依赖音高（音符 pitch=0）",
              all(n[2] == 0 for n in (mt.get("notes") or [])))
        frm = api.frame(0.5, 220, 80)
        check("文本模式可生成预览帧", len(frm) > 1000, f"{len(frm)} 字节")

        import math as _math
        import wave as _wave
        wav = tmp / "tone_gap.wav"
        sr = 16000

        def _tone(sec, f=440.0):
            return [int(12000 * _math.sin(2 * _math.pi * f * i / sr))
                    for i in range(int(sec * sr))]

        def _sil(sec):
            return [0] * int(sec * sr)

        data = _sil(0.5) + _tone(2.0) + _sil(1.5) + _tone(2.5) + _sil(1.0)
        with _wave.open(str(wav), "w") as wf:
            wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(sr)
            wf.writeframes(b"".join(int(x).to_bytes(2, "little", signed=True)
                                    for x in data))
        api.STATE["spec"]["audio"] = str(wav)
        api._invalidate()
        bld = api.build(force=True)
        check("文本 + 音频可构建", "error" not in bld, bld.get("error", ""))
        ma = api.meta()
        check("文本模式按音频包络对齐",
              bool((ma.get("text_info") or {}).get("aligned"))
              and ma.get("source") == "text",
              str((ma.get("text_info") or {}).get("aligned")))
        ph = ma.get("text_phrases") or []
        check("句时间落在音频有效区间内",
              bool(ph) and ph[0]["start"] >= 0.2 and ph[-1]["end"] <= 7.0,
              f"{ph[0]['start'] if ph else '-'} ~ {ph[-1]['end'] if ph else '-'}")
        check("句时间递增且不重叠",
              len(ph) == 2 and ph[1]["start"] >= ph[0]["end"] - 0.01
              and ph[0]["end"] > ph[0]["start"] and ph[1]["end"] > ph[1]["start"],
              f"{ph[1]['start']:.2f} vs {ph[0]['end']:.2f}" if len(ph) == 2 else "?")
        srt_txt = tmp / "text_out.srt"
        rs = api.export_srt(path=str(srt_txt), mode="line")
        check("文本模式 SRT 按行导出原文",
              bool(rs.get("ok")) and rs.get("count") == 2,
              f"{rs.get('count')} 条")
        if rs.get("ok"):
            body = srt_txt.read_text(encoding="utf-8")
            check("SRT 行文本是原文",
                  "a me no ni o i" in body and "看过很多次的天空" in body)

        # ⑩ 直接输入日语 / 英语（不靠罗马音）
        from lipsync.text_lyrics import build_text_syllables

        def _vv(sy):
            ms = getattr(sy, "morae", None) or []
            return [list(m.vowels) for m in ms]

        ja_syl, _, _ = build_text_syllables("君の名前を呼んだ、空を見上げた。", "auto")
        ja_texts = [s.text for s in ja_syl]
        k = ja_texts.index("見")
        check("日文汉字按词级读音（見上げ → みあげ）",
              _vv(ja_syl[k]) == [["I"]] and _vv(ja_syl[k + 1]) == [["A"]]
              and _vv(ja_syl[k + 2]) == [["E"]],
              str([_vv(s) for s in ja_syl[k:k + 3]]))
        name_sy = ja_syl[ja_texts.index("名前")]
        no_sy = ja_syl[ja_texts.index("の")]
        check("日文多拍汉字占更长时间",
              (name_sy.end - name_sy.start) > (no_sy.end - no_sy.start) * 1.5,
              f"{name_sy.end - name_sy.start:.2f}s vs {no_sy.end - no_sy.start:.2f}s")
        en_syl, _, _ = build_text_syllables("Never gonna give you up", "auto")
        check("英文按单词切分", [s.text for s in en_syl] == ["Never", "gonna", "give", "you", "up"],
              str([s.text for s in en_syl]))
        check("英文多音节词占更多时间",
              (en_syl[1].end - en_syl[1].start) > (en_syl[4].end - en_syl[4].start) * 1.5,
              f"{en_syl[1].end - en_syl[1].start:.2f}s vs {en_syl[4].end - en_syl[4].start:.2f}s")

        api.STATE["spec"]["audio"] = None
        api._invalidate()
        api.set_text("君の名前を呼んだ\nNever gonna give you up", True)
        bld = api.build(force=True)
        mj = api.meta()
        check("日英混合文本模式可构建",
              mj.get("source") == "text" and len(mj.get("text_phrases") or []) == 2
              and len(mj.get("notes") or []) > 10,
              f"{len(mj.get('text_phrases') or [])} 句 / {len(mj.get('notes') or [])} 块")
        check("日英混合可生成预览帧", len(api.frame(0.8, 220, 80)) > 1000)

        # ⑪ 粘贴自动按句末标点断句 / 解说预设 / 竖屏画幅
        from lipsync.text_lyrics import parse_text
        _s1 = parse_text("今天天气很好。我们出去走走吧！你觉得呢？", "auto")
        check("整段中文自动按句末标点断句", [p.text for p in _s1] ==
              ["今天天气很好。", "我们出去走走吧！", "你觉得呢？"],
              str([p.text for p in _s1]))
        _s2 = parse_text("Hello world. Never gonna give you up! Really?", "auto")
        check("整段英文自动断句", len(_s2) == 3, str([p.text for p in _s2]))
        _s3 = parse_text("Mr. Smith said hi. Bye.", "auto")
        check("英文缩写不误拆（Mr.）", len(_s3) == 2, str([p.text for p in _s3]))

        api.set_text("第一句。第二句！第三句？", True)
        api.STATE["spec"]["audio"] = None
        api._invalidate()
        bld = api.build(force=True)
        m_sent = api.meta()
        check("整段台词粘进接口后按 3 句构建",
              m_sent.get("source") == "text"
              and len(m_sent.get("text_phrases") or []) == 3, str(len(m_sent.get("text_phrases") or [])))

        from gui import BUILTIN_PRESETS
        check("内置「解说 / 手书（说话感）」预设存在",
              "解说 / 手书（说话感）" in BUILTIN_PRESETS)
        rp = api.apply_preset("解说 / 手书（说话感）")
        check("解说预设可套用且关掉唱歌专属项",
              bool(rp.get("ok"))
              and api.STATE["advanced"].get("vowel_variant") is False
              and api.STATE["advanced"].get("mod_enabled") is False
              and api.STATE["advanced"].get("fb_enabled") is False
              and str(api.STATE["advanced"].get("bounce_amp")) == "2.5",
              str(rp.get("ok")))

        api.STATE["advanced"]["canvas_w"] = "1080"
        api.STATE["advanced"]["canvas_h"] = "1920"
        api._invalidate()
        bld = api.build(force=True)
        m_v = api.meta()
        check("竖屏画幅 1080×1920 生效",
              m_v.get("canvas") == [1080, 1920], str(m_v.get("canvas")))

        # 选乐谱/字幕 → 自动退出文本模式（免得拖进去没反应）
        sub = tmp / "cue.srt"
        sub.write_text("1\n00:00:00,000 --> 00:00:01,000\nka\n", encoding="utf-8")
        api.set_spec({"subtitle": str(sub)})
        check("选字幕后自动退出文本模式",
              not api.STATE["spec"].get("text_mode"))
        api.set_text("", False)

        # ⑫ 逐个手动导入（spec["manual"]，不改自动识别）
        # 优先用 .uploads/口型；空目录时回退到根目录（临时副本会带上空的 口型/ 目录）
        found = api._mouth_shapes_in(folder / "口型") if (folder / "口型").is_dir() else {}
        if not found:
            found = api._mouth_shapes_in(folder)
        pick = {}
        for k, v in found.items():
            base = k.rstrip("0123456789")
            if base in ("A", "I", "U", "E", "O") and base not in pick:
                pick[base] = v
            elif k == "closed":
                pick["closed"] = v
        if pick:
            r_man = api.call("set_manual_slots", {
                "mode": "overlay", "character": str(a),
                "blink": str(b) if b else "", "mouths": pick})
            check("手动槽位保存成功（贴嘴）",
                  bool(r_man.get("ok")) and api.STATE["spec"].get("manual", {}).get("mode") == "overlay",
                  str(r_man.get("error") or "")[:60])
            bld = api.build(force=True)
            cfg_m = api.BASE.get("cfg") or {}
            check("手动槽位可构建且口型用指定文件",
                  "error" not in bld
                  and Path(cfg_m["character"]["path"]).name == a.name
                  and all(Path(cfg_m["mouth"]["shapes"].get(k, "")).resolve() == Path(v).resolve()
                          for k, v in pick.items()),
                  str(bld.get("error") or ""))
            if b:
                check("手动闭眼立绘生效（贴嘴）",
                      Path(cfg_m["character"].get("blink_path") or "").name == b.name)
            check("手动槽位可出预览帧", len(api.frame(0.5, 220, 80)) > 1000)
            minfo = api.manual_info()
            check("手动槽位可回读到弹窗",
                  Path((minfo["drafts"]["overlay"].get("character") or "")).name == a.name)
            r_sw = api.call("set_manual_slots", {
                "mode": "swap", "character": str(a),
                "blink": str(b) if b else "", "mouths": pick})
            bld2 = api.build(force=True)
            cfg_s = api.BASE.get("cfg") or {}
            check("手动槽位保存成功（整图切换）",
                  bool(r_sw.get("ok")) and "error" not in bld2
                  and cfg_s.get("mouth", {}).get("mode") == "swap"
                  and cfg_s.get("mouth", {}).get("shapes", {}).get("A") == pick.get("A"),
                  str(r_sw.get("error") or bld2.get("error") or ""))
            if b:
                check("手动闭眼立绘生效（整图切换）",
                      "closed" in (cfg_s.get("mouth", {}).get("closed_eye_shapes") or {}))
            check("手动槽位缺睁眼立绘会报错",
                  not api.call("set_manual_slots", {"mode": "overlay", "character": "", "mouths": pick}).get("ok"))
            check("手动槽位没有元音会报错",
                  not api.call("set_manual_slots", {"mode": "overlay", "character": str(a),
                                                    "mouths": {"closed": pick.get("closed")}}).get("ok"))
            api.set_spec({"character": str(a)})
            check("普通方式重选素材后清掉手动槽位", "manual" not in api.STATE["spec"])

        # ⑬ 参数默认值（首次打开/旧设置缺键时输入框不能空白）
        from desktop import schema as _schema
        dfl = _schema.defaults()
        need = ("breath", "breath_period", "breath_min_gap", "bounce_amp", "bounce_freq",
                "bounce_decay", "bounce_squash", "bounce_squash_h", "bounce_lead",
                "bounce_release", "bounce_bridge", "bounce_attack", "spin_period",
                "pulse_gain", "pulse_smooth", "cons_lead",
                "glide_lead", "coda_close", "gap_thresh", "min_seg", "time_offset",
                "time_scale", "variant_min_dur", "variant_switch_at", "mod_smooth",
                "blink_min", "blink_max", "blink_dur", "fps", "mouth_scale",
                "char_scale", "tail", "char_dx", "char_dy")
        check("参数默认值齐全（数字框有默认值）",
              all(str(dfl.get(k, "")).strip() for k in need)
              and dfl.get("bounce_enabled") is True and dfl.get("mod_enabled") is True
              and dfl.get("ask_overwrite") is True and dfl.get("breath_enabled") is True
              and dfl.get("language") == "auto" and dfl.get("bg_style") == "深色",
              f"缺: {[k for k in need if not str(dfl.get(k, '')).strip()][:5]}")
        mg = api._merge_advanced({"cons_lead": "", "pitch_center": "", "fps": "24",
                                  "mod_enabled": False, "bg_image": ""})
        check("旧设置里的空串不覆盖默认值（用户改动仍保留）",
              mg.get("cons_lead") == "0.07" and mg.get("pitch_center") == ""
              and mg.get("fps") == "24" and mg.get("mod_enabled") is False
              and mg.get("breath") == "0.006")

        mg2 = api._merge_advanced({"kf_enabled": True, "kf_a": "[0,0,0.9,0.9]",
                                   "fps": "24"})
        check("旧双关键帧键读取时被丢弃",
              all(k not in mg2 for k in ("kf_enabled", "kf_period", "kf_ease",
                                         "kf_amp", "kf_a", "kf_b"))
              and mg2.get("fps") == "24")
        api.STATE["advanced"]["kf_enabled"] = True
        api.STATE["advanced"]["kf_a"] = "[0,0,0.9,0.9]"
        bld_kf = api.build(force=True)
        check("旧双关键帧设置不会再让构建报错", "error" not in bld_kf,
              str(bld_kf.get("error") or ""))

        # ⑭ SRT 字幕：逐字拆音节 + 文本时间轴可视化数据（汉字原文）
        srt = tmp / "smoke_sub.srt"
        srt.write_text("1\n00:00:00,500 --> 00:00:02,500\n今天天气很好\n\n"
                       "2\n00:00:02,800 --> 00:00:05,200\n我们出去走走吧！\n",
                       encoding="utf-8")
        api.set_spec({"subtitle": str(srt), "text_mode": False, "midi": None})
        m_srt = api.meta()
        ph_srt = m_srt.get("text_phrases") or []
        nt_srt = m_srt.get("notes") or []
        check("SRT 模式识别为 subtitle 且带文本时间轴句表",
              bool(m_srt.get("ok")) and m_srt.get("source") == "subtitle"
              and len(ph_srt) == 2 and ph_srt[0].get("text") == "今天天气很好"
              and abs(ph_srt[1].get("end", 0) - 5.2) < 1e-3
              and (m_srt.get("text_info") or {}).get("syllables") == len(nt_srt),
              str(m_srt.get("error") or ph_srt)[:100])
        check("SRT 每条按汉字拆成音节（汉字原文进 notes）",
              [n[3] for n in nt_srt] == list("今天天气很好我们出去走走吧"),
              "".join(str(n[3]) for n in nt_srt)[:30])
        check("SRT 音节时间落在各自字幕时间段内",
              all(0.5 - 1e-3 <= n[0] < n[1] <= 2.5 + 1e-3 for n in nt_srt[:6])
              and all(2.8 - 1e-3 <= n[0] < n[1] <= 5.2 + 1e-3 for n in nt_srt[6:])
              and nt_srt[0][0] >= 0.5 - 1e-3 and nt_srt[-1][1] <= 5.2 + 1e-3)
        check("SRT 模式可出预览帧", len(api.frame(1.2, 220, 80)) > 1000)
        api.set_override(0.5, "A", False, end=0.833)
        m_ov = api.meta()
        check("SRT 模式可逐字改口型（覆盖生效）",
              len(m_ov.get("overrides") or []) == 1
              and any(abs(s[0] - 0.5) < 1e-3 and s[2] == "A"
                      for s in (m_ov.get("segments") or [])))
        api.clear_overrides()

        # ⑮ 整图切换眨眼对齐：所有整图保留原始画布（不能只裁张嘴图、不裁闭眼图）
        from PIL import Image, ImageDraw
        sw_dir = tmp / "swap_assets"
        sw_dir.mkdir(exist_ok=True)

        def _swap_img(name, eye_closed):
            im = Image.new("RGBA", (200, 200), (0, 0, 0, 0))
            d = ImageDraw.Draw(im)
            d.rectangle([20, 20, 180, 180], fill=(220, 220, 230, 255))       # 身体（同位置）
            d.rectangle([80, 100, 120, 140], fill=(230, 90, 110, 255))       # 嘴（同位置）
            if eye_closed:
                d.rectangle([60, 60, 100, 80], fill=(40, 40, 80, 255))       # 闭眼区域
            else:
                d.rectangle([60, 60, 100, 80], fill=(245, 245, 245, 255))    # 睁眼区域
            fp = sw_dir / name
            im.save(fp)
            return str(fp)

        open_base = _swap_img("base_open.png", False)
        closed_base = _swap_img("base_closed.png", True)
        open_a = _swap_img("open_a.png", False)
        closed_a = _swap_img("closed_a.png", True)
        api.set_spec({"subtitle": str(srt), "midi": None, "text_mode": False,
                      "mode": "swap", "character": open_base,
                      "full_shapes": {"closed": open_base, "A": open_a},
                      "closed_eye_shapes": {"closed": closed_base, "A": closed_a},
                      "mouth": str(sw_dir)})
        b_sw = api.build(force=True)
        cfg_sw = api.BASE.get("cfg") or {}
        check("整图切换构建成功", "error" not in b_sw and cfg_sw.get("mouth", {}).get("mode") == "swap",
              str(b_sw.get("error") or ""))
        from lipsync.renderer import Assets, plan_frame
        from lipsync.timeline import Timeline
        if "error" not in b_sw:
            asw = Assets(cfg_sw)
            check("整图切换保留原始画布（张嘴图不被裁透明边）",
                  asw.mouths.get("A").size == (200, 200)
                  and asw.closed_eye.get("A").size == (200, 200),
                  f"open={asw.mouths.get('A').size} closed_eye={asw.closed_eye.get('A').size}")
            tl_sw = Timeline(intervals=[(0.0, 10.0, "A")], default_shape="closed")
            _bg1, sp_open = plan_frame(asw, cfg_sw, tl_sw, 1.0, [])
            _bg2, sp_bl = plan_frame(asw, cfg_sw, tl_sw, 1.0, [(0.0, 20.0)])
            s_open = next(x for x in sp_open if str(x[0]).startswith("swap:"))
            s_bl = next(x for x in sp_bl if str(x[0]).startswith("swapce:"))
            check("整图切换眨眼帧与原立绘位置/尺寸完全一致",
                  tuple(s_open[2:6]) == tuple(s_bl[2:6]),
                  f"open={s_open[2:6]} blink={s_bl[2:6]}")
        # ⑯ 单独拖一张「睁眼张嘴X」整图（同组基础立绘还没到）不能 500 / 崩识别
        lone_dir = tmp / "lone_drop"
        lone_dir.mkdir(exist_ok=True)
        lone = lone_dir / "teto睁眼张嘴U2.png"
        Image.open(open_a).save(lone)
        try:
            r_lone = api.apply_group(str(lone))
            check("单独拖一张张嘴整图按普通立绘处理（不当不完整组）",
                  bool(r_lone.get("ok")) and r_lone.get("grouped") is False
                  and r_lone.get("single") is True,
                  str(r_lone.get("error") or r_lone)[:100])
        except Exception as exc:
            check("单独拖一张张嘴整图按普通立绘处理（不当不完整组）", False,
                  f"抛异常：{type(exc).__name__}: {exc}")
        api.set_spec({"subtitle": None, "mode": "overlay"})
    finally:
        try:
            os.chdir(str(ROOT))
        except Exception:
            pass
        shutil.rmtree(tmp, ignore_errors=True)

    print()
    if fail:
        print(f"失败 {len(fail)} 项：" + "、".join(fail))
        return 1
    print(f"全部通过（{ok_count} 项）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
