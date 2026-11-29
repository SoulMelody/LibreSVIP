from bisect import bisect_right
from collections import deque
from itertools import pairwise
from math import copysign, sqrt

from .cubic import cubic_segment
from .model import SVPoint


def fit_pitch_curve(points: list[SVPoint], protected: set[int]) -> list[SVPoint] | None:
    """Fit the entire piecewise-linear curve, including its guard points, within 5 cents."""
    if len(points) < 2:
        return points
    if any(a.offset >= b.offset for a, b in pairwise(points)):
        return None
    xs = [point.offset for point in points]
    selected = sorted(
        {0, len(points) - 1, *range(0, len(points), 64)}
        | {i for i, point in enumerate(points) if point.offset in protected}
    )
    values = {points[i].offset: points[i].value for i in selected}
    following = {points[a].offset: points[b].offset for a, b in pairwise(selected)}
    previous = {b: a for a, b in following.items()}
    pending = deque(following)

    while pending:
        left = pending.popleft()
        right = following[left]
        local = []
        if left in previous:
            x = previous[left]
            local.append((x, values[x]))
        index = len(local)
        local.extend(((left, values[left]), (right, values[right])))
        if right in following:
            x = following[right]
            local.append((x, values[x]))
        a, b, c, d = cubic_segment(local, index)
        width = right - left
        worst_error = 5.0
        worst_x = None
        start = max(0, bisect_right(xs, left) - 1)
        end = min(len(points) - 1, bisect_right(xs, right))
        for i in range(start, end):
            p, q = points[i], points[i + 1]
            lo = max(left, p.offset)
            hi = min(right, q.offset)
            if lo >= hi:
                continue
            slope = (q.value - p.value) / (q.offset - p.offset)
            candidates = [(lo - left) / width, (hi - left) / width]
            # The difference from each source line is cubic; check its stationary points.
            aa, bb, cc = 3 * a, 2 * b, c - slope * width
            if aa == 0:
                if bb != 0:
                    candidates.append(-cc / bb)
            else:
                disc = bb * bb - 4 * aa * cc
                if disc >= 0:
                    # Use the product of the roots for the root prone to cancellation.
                    qroot = -(bb + copysign(sqrt(disc), bb)) / 2
                    if qroot:
                        candidates.extend((qroot / aa, cc / qroot))
            for t in candidates:
                x = left + t * width
                if lo <= x <= hi:
                    actual = p.value + slope * (x - p.offset)
                    error = abs(((a * t + b) * t + c) * t + d - actual)
                    if error > worst_error:
                        worst_error, worst_x = error, x
        if worst_x is None:
            continue
        if right - left <= 1:
            return None
        x = min(right - 1, max(left + 1, round(worst_x)))
        i = min(len(points) - 2, bisect_right(xs, x) - 1)
        p, q = points[i], points[i + 1]
        values[x] = p.value + (q.value - p.value) * (x - p.offset) / (q.offset - p.offset)
        following[left] = x
        previous[x] = left
        following[x] = right
        previous[right] = x
        if left in previous:
            pending.append(previous[left])
        pending.extend((left, x))
        if right in following:
            pending.append(right)

    result = []
    x = points[0].offset
    while True:
        result.append(SVPoint(x, values[x]))
        if x not in following:
            return result
        x = following[x]
