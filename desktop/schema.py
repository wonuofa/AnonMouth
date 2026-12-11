"""参数 schema：前端按这张表生成全部控件。

新增参数时只改这里（标签/单位/默认值/范围/说明），
apply_advanced 仍然按老键名读取，保证渲染行为不变。
"""

# type: num / bool / select / text
# unit: 单位后缀（仅显示）；hint: 一行说明；span: 占几列（1/2）


def P(key, label, typ="num", default="", unit="", lo=None, hi=None,
      hint="", options=None, step=None, span=1):
    return {"key": key, "label": label, "type": typ, "default": default,
            "unit": unit, "min": lo, "max": hi, "hint": hint,
            "options": options or [], "step": step, "span": span}


GROUPS = [
    {
        "id": "asset-mode", "title": "口型合成方式", "icon": "◐",
        "note": "贴嘴 = 一张立绘 + 小嘴图；整图 = 每个口型一张完整立绘。可随时切。",
        "items": [
            P("mode", "合成方式", "select", "overlay",
              options=[["overlay", "① 贴嘴（最省素材）"],
                       ["swap", "② 整图切换（每口型一张）"]], span=2),
            P("mouth_scale", "嘴整体缩放", "num", "0.9", lo=0.1, hi=5, step=0.05),
            P("mouth_stretch_x", "嘴宽 %", "num", "100", "%", 10, 400, step=1),
            P("mouth_stretch_y", "嘴高 %", "num", "100", "%", 10, 400, step=1),
            P("mouth_rotation", "嘴旋转 °", "num", "0", "°", -180, 180, step=1),
            P("mouth_mirror", "嘴左右镜像", "bool", False,
              hint="嘴画在左脸、要贴到右脸时打开", span=2),
        ],
    },
    {
        "id": "breath", "title": "呼吸", "icon": "◡",
        "note": "轻微缩放，默认只在长停顿里出现（说话时让位给弹跳）。",
        "items": [
            P("breath_enabled", "启用呼吸", "bool", True, span=2),
            P("breath", "呼吸幅度", "num", "0.006", lo=0, hi=0.05, step=0.001,
              hint="0.006 ≈ 0.6% 缩放"),
            P("breath_period", "周期 秒", "num", "3.2", "s", 0.5, 20, step=0.1),
            P("breath_min_gap", "最短停顿 秒", "num", "1.0", "s", 0, 30, step=0.05,
              hint="停顿短于这个值就不呼吸"),
            P("breath_ground", "双脚固定", "bool", True, span=2),
        ],
    },
    {
        "id": "bounce", "title": "说话弹跳", "icon": "↕",
        "note": "发音时 Q 弹。幅度只决定抬升，挤压才是看得到的形变。",
        "items": [
            P("bounce_enabled", "启用弹跳", "bool", True, span=2),
            P("bounce_mode", "弹跳模式", "select", "有音符时弹跳",
              options=[["有音符时弹跳", "有音符时弹跳"], ["持续弹跳", "持续弹跳"]], span=2),
            P("bounce_amp", "幅度 像素", "num", "6", "px", 0, 2000, step=1),
            P("bounce_freq", "频率 Hz", "num", "1.25", "Hz", 0.1, 120, step=0.05,
              hint="约等于每秒弹几下"),
            P("bounce_decay", "长句收敛", "num", "0.01", lo=0, hi=200, step=0.01,
              hint="0 = 整个长句一直弹"),
            P("bounce_squash", "纵向挤压", "num", "0.02", lo=-2, hi=2, step=0.002),
            P("bounce_squash_h", "横向挤压", "num", "0.016", lo=-2, hi=2, step=0.002,
              hint="0 = 横向不动；负值 = 同相"),
            P("bounce_lead", "预弹提前 秒", "num", "0.06", "s", 0, 2, step=0.01),
            P("bounce_release", "余振 秒", "num", "0.25", "s", 0, 10, step=0.01),
            P("bounce_bridge", "连贯间隙 秒", "num", "0.4", "s", 0, 10, step=0.05),
            P("bounce_attack", "渐入 秒", "num", "0.05", "s", 0.005, 2, step=0.005),
            P("bounce_ground", "双脚固定（转拉伸）", "bool", True, span=2),
        ],
    },
    {
        "id": "spin", "title": "陀螺转", "icon": "⟳",
        "note": "绕垂直轴持续旋转，转到背面自动镜像。",
        "items": [
            P("spin_enabled", "启用陀螺转", "bool", False, span=2),
            P("spin_period", "周期 秒", "num", "3.0", "s", 0.01, 1000, step=0.1,
              hint="越小转得越快"),
        ],
    },
    {
        "id": "keyframe", "title": "双关键帧", "icon": "◆",
        "note": "在预览上拖立绘摆两个姿态，渲染时来回补间。",
        "items": [
            P("kf_enabled", "启用关键帧", "bool", False, span=2),
            P("kf_ease", "缓动", "select", "ease_in_out",
              options=[["linear", "linear"], ["ease_in_out", "ease_in_out"],
                       ["ease_out", "ease_out"]]),
            P("kf_period", "周期 秒", "num", "2.0", "s", 0.5, 10, step=0.1),
            P("kf_amp", "幅度 %", "num", "100", "%", 0, 200, step=1),
        ],
    },
    {
        "id": "pulse", "title": "音频响应", "icon": "♫",
        "note": "音量越大目标动画越强，需要选了音频文件。",
        "items": [
            P("pulse_enabled", "启用音频响应", "bool", False, span=2),
            P("pulse_target", "驱动目标", "select", "弹跳幅度",
              options=[["弹跳幅度", "弹跳幅度"], ["旋转速度", "旋转速度"],
                       ["整体缩放", "整体缩放"]]),
            P("pulse_gain", "增益 %", "num", "100", "%", 0, 300, step=1),
            P("pulse_smooth", "平滑窗 ms", "num", "150", "ms", 50, 500, step=10),
        ],
    },
    {
        "id": "timing", "title": "口型时序", "icon": "⏱",
        "note": "把口型卡在音头/音尾的位置上，错位时先调这里。",
        "items": [
            P("cons_lead", "声母短帧 秒", "num", "0.07", "s", 0, 0.5, step=0.005),
            P("glide_lead", "滑音短帧 秒", "num", "0.09", "s", 0, 0.5, step=0.005),
            P("coda_close", "韵尾收口 秒", "num", "0.10", "s", 0, 0.5, step=0.005),
            P("gap_thresh", "间隙闭口 秒", "num", "0.06", "s", 0, 1, step=0.005),
            P("min_seg", "最短片段 秒", "num", "0.025", "s", 0, 0.2, step=0.005),
            P("time_offset", "整体偏移 秒", "num", "0", "s", -600, 600, step=0.01,
              hint="负 = 口型提前"),
            P("time_scale", "速度倍率 %", "num", "100", "%", 25, 400, step=1),
            P("vowel_variant", "同元音变化", "bool", False, span=2,
              hint="长音/相同元音连读时换 a2 这类变体图"),
            P("variant_min_dur", "长音阈值 秒", "num", "0.8", "s", 0.2, 5, step=0.05),
            P("variant_switch_at", "切换位置 %", "num", "60", "%", 20, 90, step=1),
        ],
    },
    {
        "id": "blink", "title": "眨眼", "icon": "◉",
        "note": "有闭眼整图时用整图切换，没有时才贴眼睛。",
        "items": [
            P("blink_min", "最小间隔 秒", "num", "2.0", "s", 0.1, 30, step=0.1),
            P("blink_max", "最大间隔 秒", "num", "4.6", "s", 0.1, 60, step=0.1),
            P("blink_dur", "眨眼时长 秒", "num", "0.12", "s", 0.02, 1, step=0.01),
            P("blink_random", "随机节奏", "bool", True, span=2,
              hint="关 = 固定取中间值"),
        ],
    },
    {
        "id": "screen", "title": "画面与输出", "icon": "▣",
        "note": "画布尺寸跟随立绘原图，最大边 2560。",
        "items": [
            P("fps", "帧率", "num", "30", "fps", 1, 120, step=1),
            P("char_scale", "立绘缩放", "num", "0.9", lo=0.05, hi=5, step=0.01),
            P("char_dx", "水平偏移 像素", "num", "0", "px", -5000, 5000, step=1),
            P("char_dy", "垂直偏移 像素", "num", "0", "px", -5000, 5000, step=1),
            P("tail", "结尾留白 秒", "num", "0.3", "s", 0, 10, step=0.05),
            P("bg_style", "背景", "select", "深色",
              options=[["深色", "深色"], ["浅色", "浅色"], ["透明", "透明"]], span=2),
            P("language", "歌词语言", "select", "auto",
              options=[["auto", "自动"], ["zh", "中文"], ["ja", "日文"],
                       ["en", "英文"]]),
            P("render_quality", "渲染质量", "select", "标准（快，推荐）",
              options=[["标准（快，推荐）", "标准（快）"],
                       ["高质量（慢 3 倍以上）", "高质量（慢）"]], span=2),
            P("gpu", "GPU 渲染（实验，失败自动回退）", "bool", False, span=2),
            P("ask_overwrite", "输出已存在时先询问（关=自动改名）", "bool", True, span=2),
        ],
    },
    {
        "id": "mod", "title": "参数映射", "icon": "⇄",
        "note": "把工程里的响度/力度/开口度/张力/气声映射到动画通道。",
        "items": [
            P("mod_enabled", "启用参数映射", "bool", True, span=2),
            P("mod_smooth", "平滑 秒", "num", "0.06", "s", 0, 0.5, step=0.01),
        ],
    },
]


def all_items():
    out = []
    for g in GROUPS:
        for it in g["items"]:
            out.append(it)
    return out


def defaults() -> dict:
    d = {}
    for it in all_items():
        d[it["key"]] = it["default"]
    # 不在界面上的兼容键（渲染层仍会读）
    d.update({"dyn_enabled": True, "dyn_mouth": "0.35", "dyn_bounce": "0.5",
              "dyn_smooth": "0.06", "mouth_scales": "{}",
              "mod_links": '[{"src": "velocity", "target": "mouth", "gain": 0.35}, '
                           '{"src": "velocity", "target": "bounce", "gain": 0.5}]',
              "heat_enabled": False})
    return d
