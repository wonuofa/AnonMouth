"""参数面板：逐条对齐原版 gui.py 的高级参数区（分组、顺序、文案、单位、提示）。"""


def _f(key, label, w=6):
    return {"key": key, "label": label, "w": w}


def _check(key, label):
    return {"t": "check", "key": key, "label": label}


def _row(*fields):
    return {"t": "row", "fields": list(fields)}


def _note(text):
    return {"t": "note", "text": text}


def _select(key, label, options, w=10):
    return {"t": "select", "key": key, "label": label, "options": options, "w": w}


GROUPS = [
    {"title": "动画 · 呼吸", "icon": "◡", "lines": [
        _check("breath_enabled", "启用呼吸（轻微缩放）"),
        _check("breath_ground", "呼吸时双脚固定（脚不动）"),
        _row(_f("breath", "呼吸缩放幅度"), _f("breath_period", "呼吸周期(秒)"),
             _f("breath_min_gap", "呼吸最短停顿(秒)")),
        {"t": "suggest", "kind": "breath_min_gap"},
    ]},
    {"title": "动画 · 说话弹跳", "icon": "↕", "lines": [
        _check("bounce_enabled", "启用说话弹跳（发音时立绘 Q 弹）"),
        {"t": "inline", "parts": [
            {"t": "label", "text": "模式："},
            _select("bounce_mode", "", [["有音符时弹跳", "有音符时弹跳"],
                                        ["持续弹跳", "持续弹跳"]], 10),
            _check("bounce_ground", "弹跳时双脚固定（转为拉伸）"),
        ]},
        _row(_f("bounce_amp", "弹跳幅度(像素)"), _f("bounce_freq", "弹跳频率(Hz)"),
             _f("bounce_decay", "长句收敛(0=全程弹)")),
        _row(_f("bounce_squash", "纵向挤压幅度"),
             _f("bounce_squash_h", "横向挤压幅度(0=不动,负值同相)")),
        _row(_f("bounce_lead", "预弹跳提前量(秒)"), _f("bounce_release", "弹跳余振(秒)")),
        _row(_f("bounce_bridge", "弹跳连贯间隙(秒)"), _f("bounce_attack", "弹跳渐入(秒)")),
        {"t": "suggest", "kind": "bounce_freq"},
    ]},
    {"title": "动画 · 陀螺转", "icon": "⟳", "lines": [
        _check("spin_enabled", "启用陀螺转（绕垂直轴持续旋转，背面自动镜像）"),
        _row(_f("spin_period", "陀螺转周期(秒)")),
    ]},
    {"title": "动画 · 双关键帧", "icon": "◆", "lines": [
        _check("kf_enabled", "启用双关键帧动画（在右侧预览画面上拖立绘调姿态）"),
        {"t": "inline", "parts": [
            {"t": "label", "text": "缓动："},
            _select("kf_ease", "", [["linear", "linear"], ["ease_in_out", "ease_in_out"],
                                    ["ease_out", "ease_out"]], 11),
            {"t": "kf"},
        ]},
        _row(_f("kf_period", "关键帧周期(秒)"), _f("kf_amp", "关键帧幅度(%)")),
    ]},
    {"title": "动画 · 音频响应", "icon": "♫", "lines": [
        _check("pulse_enabled", "启用音频响应（音量越大，目标动画越强；需选音频文件）"),
        {"t": "inline", "parts": [
            {"t": "label", "text": "驱动目标："},
            _select("pulse_target", "", [["弹跳幅度", "弹跳幅度"], ["旋转速度", "旋转速度"],
                                         ["整体缩放", "整体缩放"]], 10),
        ]},
        _row(_f("pulse_gain", "音频响应增益(%)"), _f("pulse_smooth", "平滑窗(毫秒)")),
    ]},
    {"title": "口型时序区", "icon": "⏱", "lines": [
        _row(_f("cons_lead", "声母短帧(秒)"), _f("glide_lead", "滑音短帧(秒)"),
             _f("coda_close", "韵尾收口(秒)"), _f("gap_thresh", "间隙闭口阈值(秒)")),
        _row(_f("min_seg", "最短口型片段(秒)"), _f("time_offset", "整体偏移(秒，负=提前)"),
             _f("time_scale", "速度倍率(%)")),
        _check("vowel_variant", "同元音变化（长音、相同元音连读时自动换口型）"),
        _row(_f("variant_min_dur", "长音阈值(秒)", 5), _f("variant_switch_at", "切换位置(%)", 4)),
        {"t": "variant_hint"},
    ]},
    {"title": "参数映射区（工程参数 → 动画）", "icon": "⇄", "lines": [
        _check("mod_enabled", "启用参数映射"),
        {"t": "modmap"},
        _row(_f("mod_smooth", "平滑(秒)", 5)),
        _row(_f("pitch_center", "音高基准(MIDI,60=C4)", 8),
             _f("pitch_span", "音高跨度(±半音)", 7)),
        {"t": "suggest", "kind": "pitch"},
        _note("音高基准 = 乘数为 1 的那个音：唱到它上面动画变强、下面变弱。"
              "留空=用整轨中位音；跨度决定多快到满格（越小越敏感）。"),
        _note("把工程里的响度 / 张力 / 气声 / 口型开合等参数，按幅度映射到"
              "嘴大小、弹跳、整体缩放、呼吸、旋转速度。"),
    ]},
    {"title": "眨眼设置区", "icon": "◉", "lines": [
        _row(_f("blink_min", "眨眼最小间隔(秒)"), _f("blink_max", "眨眼最大间隔(秒)"),
             _f("blink_dur", "眨眼时长(秒)")),
        _check("blink_random", "随机眨眼（开=每次渲染节奏都不同；"
                               "关=按固定间隔，取最小/最大间隔的中间值）"),
    ]},
    {"title": "发力闭眼（按音高）", "icon": "✧", "lines": [
        _check("fb_enabled", "启用发力闭眼（音高大幅上升、且高音唱得够久 → 闭眼）"),
        {"t": "suggest", "kind": "fb"},
        _row(_f("fb_rise", "至少上升(半音)"), _f("fb_hold", "高音持续(秒)")),
        _row(_f("fb_min_pitch", "高音下限(MIDI)"), _f("fb_lookback", "回看(秒)")),
        _row(_f("fb_lead", "提前(秒)"), _f("fb_release", "延后(秒)"), _f("fb_max", "最长(秒)")),
        _row(_f("fb_guard", "前后净空(秒)")),
        _check("fb_keep_random", "其它时间保留随机眨眼（关=只有发力段才闭眼）"),
        _note("高音下限：只对不低于此音的高音生效，0=不限；回看：往前找这段旋律起点的低音；"
              "前后净空：发力段前后这么多秒内不放随机眨眼（避免刚要发力先眨一下）。"
              "例：C4→C5 是 12 半音，把「至少上升」设 7、「高音持续」设 0.5 秒，"
              "从低音起唱到高音结束的整段都会闭眼（半音数越小越容易触发）。"),
    ]},
    {"title": "渲染高级区", "icon": "▣", "lines": [
        _row(_f("fps", "帧率 fps"), _f("mouth_scale", "口型缩放"),
             _f("char_scale", "立绘缩放"), _f("tail", "结尾留白(秒)")),
        _row(_f("char_dx", "立绘水平偏移(px)"), _f("char_dy", "立绘垂直偏移(px)")),
        _row(_f("canvas_w", "画幅宽 px（0=跟随立绘）", 8),
             _f("canvas_h", "画幅高 px（0=跟随立绘）", 8)),
        {"t": "inline", "parts": [
            {"t": "label", "text": "歌词语言："},
            _select("language", "", [["auto", "auto"], ["zh", "zh"], ["ja", "ja"],
                                     ["en", "en"]], 7),
            {"t": "label", "text": "输出格式："},
            {"t": "format"},
            {"t": "label", "text": "背景："},
            _select("bg_style", "", [["深色", "深色"], ["浅色", "浅色"], ["透明", "透明"],
                                     ["自定义颜色", "自定义颜色"],
                                     ["自定义图片", "自定义图片"]], 10),
            {"t": "label", "text": "渲染质量："},
            _select("render_quality", "", [["标准（快，推荐）", "标准（快，推荐）"],
                                           ["高质量（慢 3 倍以上）", "高质量（慢 3 倍以上）"]], 18),
        ]},
        {"t": "inline", "parts": [
            {"t": "bgcolor"},
            {"t": "bgimage"},
        ]},
        {"t": "inline", "parts": [
            {"t": "label", "text": "背景适配："},
            _select("bg_fit", "", [["铺满", "铺满（裁切）"], ["拉伸", "拉伸（变形）"]], 9),
            _f("bg_scale", "缩放%", 5),
            _f("bg_dx", "偏移X", 5),
            _f("bg_dy", "偏移Y", 5),
        ]},
        _check("gpu", "GPU 渲染（实验性，仅 MP4；失败自动回退 CPU）"),
        _check("ask_overwrite", "输出文件已存在时先询问（关=自动改名，不覆盖）"),
    ]},
]


def defaults() -> dict:
    """所有高级参数的默认值（与旧 Tk 原版 / gui.build_config 的回退值一致）。

    注意：以前这里只给「布尔/下拉」放了空值，数字参数大量留空，只有部分
    键写在下面的 update 里。结果新环境首次启动（没有 .lipsync_gui.json）或
    旧设置里缺键时，界面输入框一片空白（实际渲染靠 gui.py 的 _num 回退，
    但用户看不到数字，也不知道预设覆盖之外参数是多少）。这里补齐。
    """
    d = {}
    # 先把 schema 里出现的键全部置成安全默认（数值字段后面用具体默认覆盖）
    for g in GROUPS:
        for ln in g["lines"]:
            if ln["t"] in ("check", "select"):
                d[ln["key"]] = False if ln["t"] == "check" else ""
            elif ln["t"] == "row":
                for f in ln["fields"]:
                    d[f["key"]] = ""
            elif ln["t"] == "inline":
                for pt in ln["parts"]:
                    if pt.get("t") == "select" and pt.get("key"):
                        d[pt["key"]] = ""
                    elif pt.get("key") and pt.get("label") and pt.get("t") not in (
                            "label", "kf", "format", "bgcolor", "bgimage"):
                        d[pt["key"]] = ""
    d.update({
        # ---- 动画 · 呼吸 ----
        "breath_enabled": True, "breath_ground": True,
        "breath": "0.006", "breath_period": "3.2", "breath_min_gap": "1.0",
        # ---- 动画 · 说话弹跳 ----
        "bounce_enabled": True, "bounce_ground": True,
        "bounce_mode": "有音符时弹跳",
        "bounce_amp": "6", "bounce_freq": "1", "bounce_decay": "0.01",
        "bounce_squash": "0.02", "bounce_squash_h": "0.016",
        "bounce_lead": "0.06", "bounce_release": "0.25",
        "bounce_bridge": "0.4", "bounce_attack": "0.05",
        # ---- 动画 · 陀螺转 ----
        "spin_enabled": False, "spin_period": "3.0",
        # ---- 动画 · 双关键帧 ----
        "kf_enabled": False, "kf_ease": "ease_in_out",
        "kf_period": "2.0", "kf_amp": "100",
        # ---- 动画 · 音频响应 ----
        "pulse_enabled": False, "pulse_target": "弹跳幅度",
        "pulse_gain": "100", "pulse_smooth": "150",
        # ---- 口型时序区 ----
        "cons_lead": "0.07", "glide_lead": "0.09", "coda_close": "0.10",
        "gap_thresh": "0.06", "min_seg": "0.025",
        "time_offset": "0", "time_scale": "100",
        "vowel_variant": False,
        "variant_min_dur": "0.8", "variant_switch_at": "60",
        # ---- 参数映射区 ----
        "mod_enabled": True, "mod_smooth": "0.06",
        "pitch_center": "", "pitch_span": "",
        "mod_links": '[{"src": "velocity", "target": "mouth", "gain": 0.35}, '
                     '{"src": "velocity", "target": "bounce", "gain": 0.5}]',
        # ---- 动态响应（兼容旧参数，schema 面板里没有独立分组）----
        "dyn_enabled": True, "dyn_mouth": "0.35", "dyn_bounce": "0.5",
        "dyn_smooth": "0.06", "mouth_scales": "{}",
        # ---- 眨眼设置区 ----
        "blink_min": "2.0", "blink_max": "4.6", "blink_dur": "0.12",
        "blink_random": True,
        # ---- 发力闭眼（按音高）----
        "fb_enabled": False, "fb_keep_random": True,
        "fb_rise": "7", "fb_hold": "0.5", "fb_min_pitch": "0",
        "fb_lookback": "1.5", "fb_lead": "0.04", "fb_release": "0.15",
        "fb_max": "4", "fb_guard": "1",
        # ---- 渲染高级区 ----
        "fps": "30", "mouth_scale": "0.9", "char_scale": "0.9", "tail": "0.3",
        "char_dx": "0", "char_dy": "0", "canvas_w": "0", "canvas_h": "0",
        "mouth_stretch_x": "100", "mouth_stretch_y": "100",
        "mouth_rotation": "0", "mouth_mirror": False,
        "language": "auto", "bg_style": "深色",
        "render_quality": "标准（快，推荐）",
        "bg_color": "#18181c", "bg_image": "",
        "bg_fit": "铺满", "bg_scale": "100", "bg_dx": "0", "bg_dy": "0",
        "gpu": False, "ask_overwrite": True,
        # ---- 热区/旧版本兼容键（不在当前面板，保留默认防止旧逻辑读空）----
        "heat_enabled": False, "heat_min_dur": "6.0", "heat_gap": "0.5",
        "heat_lead": "2.0", "heat_hold": "0.2", "heat_stretch": "25",
        "heat_color_max": "70", "heat_release": "0.6", "heat_overshoot": "35",
        "heat_stack_breath": False, "heat_stack_bounce": True,
        "heat_stack_spin": True, "heat_stack_kf": True, "heat_stack_pulse": True,
    })
    return d
