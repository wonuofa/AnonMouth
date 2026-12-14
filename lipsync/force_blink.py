"""发力闭眼：按工程音高自动找「低音起 → 大幅上升 → 高音唱得够久」的段落。

用户想要的效果：唱到高音、而且这个高音撑住了，就把从起音到高音结束的整段闭眼
（像真人在用力时的表情）。这里只做时间分析，闭眼本身仍由渲染器的 blink 窗口机制完成。
"""

from __future__ import annotations


def merge_windows(windows, gap: float = 0.15):
    """把重叠/相邻的 (start, end) 窗口合并成一个，按时间排序。"""
    items = sorted((float(a), float(b)) for a, b in (windows or []) if float(b) > float(a))
    out = []
    for a, b in items:
        if out and a <= out[-1][1] + gap:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def detect_windows(notes, rise: float = 7.0, hold: float = 0.5,
                   lookback: float = 1.5, lead: float = 0.04,
                   release: float = 0.15, max_len: float = 4.0,
                   min_pitch: int = 0):
    """返回 [(start, end)] 闭眼区间。

    Args:
        notes: Syllable 列表（需要 start / end / note 三个属性）。
        rise: 至少上升多少半音才算「发力」（C4→C5 = 12）。
        hold: 高音（含同音延续）至少唱多久，秒。
        lookback: 往前看多久找「这段旋律的起点低音」，秒。
        lead / release: 区间两端各留一点余量，秒。
        max_len: 单段最长闭眼，秒（持续高音不至于一直闭着）。
        min_pitch: 只对 MIDI 音高 ≥ 该值的音生效；0 = 不限。
    """
    pts = []
    for n in notes or []:
        try:
            p = float(getattr(n, "note", 0) or 0)
            a = float(getattr(n, "start", 0.0) or 0.0)
            b = float(getattr(n, "end", a) or a)
        except (TypeError, ValueError):
            continue
        if p <= 0 or b <= a:
            continue
        pts.append((a, b, p))
    if len(pts) < 2:
        return []
    pts.sort(key=lambda x: x[0])

    rise = max(0.5, float(rise))
    hold = max(0.01, float(hold))
    look = max(0.05, float(lookback))
    min_pitch = int(min_pitch or 0)

    raw = []
    for j, (js, je, jp) in enumerate(pts):
        if jp < min_pitch:
            continue
        # 回看窗口里的最低音：这条旋律是从哪儿起唱的
        low_p, low_t = None, None
        for k in range(j - 1, -1, -1):
            ks, _ke, kp = pts[k]
            if js - ks > look:
                break
            if low_p is None or kp < low_p:
                low_p, low_t = kp, ks
        if low_p is None or jp - low_p < rise:
            continue
        # 高音段：同音 / 更高 / 只掉 2 个半音以内，中间允许 0.15 秒小缝
        seg_end = je
        seg_units = je - js
        for k in range(j + 1, len(pts)):
            ks, ke, kp = pts[k]
            if ks - seg_end > 0.15 or kp < jp - 2:
                break
            seg_units += max(0.0, ke - max(ks, seg_end))
            seg_end = max(seg_end, ke)
        if seg_units < hold:
            continue
        start = max(0.0, (low_t if low_t is not None else js) - lead)
        end = seg_end + release
        if end - start > max_len:
            start = max(0.0, end - max_len)
        raw.append((round(start, 3), round(end, 3)))
    return merge_windows(raw, gap=0.2)
