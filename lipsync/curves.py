"""曲线工具：折线插值 + 力度归一化。

工程文件里的力度/包络都是「一串点」，这里提供两件事：
- :class:`Curve` 按时间取插值（二分查找，O(log n)）；
- :func:`relative_mapper` 把原始量纲映射到 0~1（各引擎单位不同，
  但"这一句比那句重"是共通的，所以按整轨分位归一化）。
"""

from __future__ import annotations

from bisect import bisect_right


class Curve:
    """折线插值。points 是 (x, y)；x 必须能排序（时间或刻度）。"""

    def __init__(self, points):
        pts = [(float(x), float(y)) for x, y in points]
        pts.sort(key=lambda p: p[0])
        # 同一个 x 只保留最后一个（工程里偶尔有重复点）
        dedup: list[tuple[float, float]] = []
        for p in pts:
            if dedup and abs(p[0] - dedup[-1][0]) < 1e-9:
                dedup[-1] = p
            else:
                dedup.append(p)
        self.x = [p[0] for p in dedup]
        self.y = [p[1] for p in dedup]

    def __bool__(self) -> bool:
        return bool(self.x)

    def __len__(self) -> int:
        return len(self.x)

    def at(self, t: float, default: float | None = None):
        if not self.x:
            return default
        i = bisect_right(self.x, t) - 1
        if i < 0:
            return self.y[0]
        if i >= len(self.x) - 1:
            return self.y[-1]
        x0, x1 = self.x[i], self.x[i + 1]
        y0, y1 = self.y[i], self.y[i + 1]
        if x1 <= x0:
            return y1
        return y0 + (y1 - y0) * (t - x0) / (x1 - x0)


def relative_mapper(values: list[float | None], spread_min: float = 1.0):
    """把原始力度映射到 0~1：以 10%~90% 分位当强弱两端。

    取值分布太窄（几乎恒定）时返回恒定 0.5，避免把 ±0.1 dB 的抖动
    放大成明显的嘴型变化。
    """
    vals = [float(v) for v in values if v is not None]
    if not vals:
        return lambda _v: 0.5
    s = sorted(vals)
    lo = s[max(0, int(len(s) * 0.10) - 1)]
    hi = s[min(len(s) - 1, int(len(s) * 0.90))]
    if hi - lo < spread_min:
        return lambda _v: 0.5

    def f(v):
        return max(0.0, min(1.0, 0.15 + 0.7 * (float(v) - lo) / (hi - lo)))

    return f


class Steps:
    """阶梯参数：每个音符一段常数（如音符力度、口型开合、重音）。

    ``segments`` 为 (start, end, value)，按 start 升序；区间外返回 default。
    与 :class:`Curve` 共用 ``at(t)`` 接口，渲染层不用区分两种形态。
    """

    def __init__(self, segments, default: float = 0.5):
        self.segments = sorted((float(a), float(b), float(v))
                               for a, b, v in segments)
        self.starts = [s[0] for s in self.segments]
        self.default = default

    def __bool__(self) -> bool:
        return bool(self.segments)

    def __len__(self) -> int:
        return len(self.segments)

    def at(self, t: float, default: float | None = None):
        if not self.starts:
            return self.default if default is None else default
        i = bisect_right(self.starts, t) - 1
        if i < 0:
            return self.default if default is None else default
        start, end, val = self.segments[i]
        if t >= end:
            return self.default if default is None else default
        return val
