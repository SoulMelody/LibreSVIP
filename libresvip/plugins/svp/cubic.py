from collections.abc import Sequence


def cubic_segment(points: Sequence[tuple[int, float]], i: int) -> tuple[float, float, float, float]:
    """SynthV automation coefficients in normalized segment time; positions are blicks."""
    x0, y0 = points[i]
    x1, y1 = points[i + 1]
    # SynthV extends each endpoint with a constant knot exactly one blick away.
    prev_x, prev_y = points[i - 1] if i else (x0 - 1, y0)
    next_x, next_y = points[i + 2] if i + 2 < len(points) else (x1 + 1, y1)
    width = x1 - x0
    m0 = (y1 - prev_y) * width / (x1 - prev_x)
    m1 = (next_y - y0) * width / (next_x - x0)
    delta = y1 - y0
    return m0 + m1 - 2 * delta, 3 * delta - 2 * m0 - m1, m0, y0
