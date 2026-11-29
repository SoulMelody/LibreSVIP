import bisect
import dataclasses
import itertools
import math
from collections.abc import Callable
from typing import NamedTuple

import portion

from libresvip.core.time_sync import TimeSynchronizer
from libresvip.utils.music_math import HermiteInterpolator

MAX_BREAK = 0.01
PORTAMENTO_HALFWIDTH_RATIO = 0.3
HALFWIDTH_FLOOR_SECS = 1.0 / 256
SIGMOID_EDGE_RESIDUAL_CENTS = 1.0


class NoteStruct(NamedTuple):
    key: int
    start: float
    end: float
    portamento_offset: float
    portamento_left: float
    portamento_right: float
    depth_left: float
    depth_right: float
    vibrato_start: float
    vibrato_left: float
    vibrato_right: float
    vibrato_depth: float
    vibrato_frequency: float
    vibrato_phase: float


class PitchControlPoint(NamedTuple):
    offset: int
    value: float


@dataclasses.dataclass
class PitchControl:
    pos: int
    pitch: float
    type_: str = "curve"
    points: list[PitchControlPoint] = dataclasses.field(default_factory=list)


@dataclasses.dataclass(frozen=True)
class PitchControlCurve:
    ticks: list[int]
    values: list[float]

    def value_at_ticks(self, ticks: int) -> float | None:
        index = bisect.bisect_right(self.ticks, ticks) - 1
        if index < 0:
            return None
        current_tick = self.ticks[index]
        current_value = self.values[index]
        if current_tick == ticks:
            return current_value
        next_index = index + 1
        if next_index >= len(self.ticks):
            return None
        return self._interpolate(index, ticks)

    def _interpolate(self, index: int, ticks: int) -> float:
        t = (ticks - self.ticks[index]) / (self.ticks[index + 1] - self.ticks[index])
        return self.values[index] + (self.values[index + 1] - self.values[index]) * t

    def domain(self) -> portion.Interval:
        if not self.ticks:
            return portion.empty()
        return portion.closed(self.ticks[0], self.ticks[-1])


@dataclasses.dataclass
class PitchControlIntervalMap:
    curves: list[PitchControlCurve] = dataclasses.field(default_factory=list)
    _domain: portion.Interval = dataclasses.field(default_factory=portion.empty)
    _curve_starts: list[int] = dataclasses.field(default_factory=list)
    _curve_ends: list[int] = dataclasses.field(default_factory=list)
    _last_curve_index: int | None = None

    def append_curve(self, curve: PitchControlCurve) -> None:
        if not curve.ticks:
            return
        self.curves.append(curve)
        self._domain |= curve.domain()
        self._curve_starts.append(curve.ticks[0])
        self._curve_ends.append(curve.ticks[-1])
        self._last_curve_index = None

    def get(self, ticks: int) -> float | None:
        if (cached_index := self._last_curve_index) is not None:
            cached_curve = self.curves[cached_index]
            if (
                cached_curve.ticks[0] <= ticks <= cached_curve.ticks[-1]
                and (cached_value := cached_curve.value_at_ticks(ticks)) is not None
            ):
                return cached_value
        candidate_indexes = self._candidate_curve_indexes(ticks)
        for index in reversed(candidate_indexes):
            curve = self.curves[index]
            if (value := curve.value_at_ticks(ticks)) is not None:
                self._last_curve_index = index
                return value
        self._last_curve_index = None
        return None

    def _candidate_curve_indexes(self, ticks: int) -> range:
        right = bisect.bisect_right(self._curve_starts, ticks)
        left = bisect.bisect_left(self._curve_ends, ticks)
        if left >= right:
            return range(0)
        return range(left, right)

    def domain(self) -> portion.Interval:
        return self._domain


@dataclasses.dataclass
class SigmoidNode:
    start: float = dataclasses.field(init=False)
    end: float = dataclasses.field(init=False)
    center: float = dataclasses.field(init=False)
    key_left: int = dataclasses.field(init=False)
    key_right: int = dataclasses.field(init=False)
    sigmoid: Callable[[float], float] = dataclasses.field(init=False)
    d_sigmoid: Callable[[float], float] = dataclasses.field(init=False)
    _center: dataclasses.InitVar[float]
    _half_left: dataclasses.InitVar[float]
    _half_right: dataclasses.InitVar[float]
    _key_left: dataclasses.InitVar[int]
    _key_right: dataclasses.InitVar[int]

    def __post_init__(
        self,
        _center: float,
        _half_left: float,
        _half_right: float,
        _key_left: int,
        _key_right: int,
    ) -> None:
        self.center = _center
        self.key_left = _key_left
        self.key_right = _key_right
        h = (_key_right - _key_left) * 100
        base = _key_left * 100
        k = 3.0 / (_half_left + _half_right)
        margin = math.log(max(abs(h) / SIGMOID_EDGE_RESIDUAL_CENTS - 1.0, 1.0)) / k
        self.start = _center - margin
        self.end = _center + margin

        def _logistic(x: float) -> float:
            arg = k * (x - self.center)
            if arg >= 10.0:
                return base + h
            if arg <= -10.0:
                return base
            return base + h / (1.0 + math.exp(-arg))

        def _d_logistic(x: float) -> float:
            arg = k * (x - self.center)
            if arg >= 10.0 or arg <= -10.0:
                return 0.0
            e = math.exp(-arg)
            return h * k * e / (1.0 + e) ** 2

        self.sigmoid = _logistic
        self.d_sigmoid = _d_logistic

    def value_at_secs(self, secs: float) -> float:
        return self.sigmoid(secs)

    def slope_at_secs(self, secs: float) -> float:
        return self.d_sigmoid(secs)


@dataclasses.dataclass
class BaseLayerGenerator:
    _note_list: dataclasses.InitVar[list[NoteStruct]]
    note_list: list[NoteStruct] = dataclasses.field(init=False)
    sigmoid_nodes: list[SigmoidNode] = dataclasses.field(default_factory=list)
    _starts: list[float] = dataclasses.field(init=False, default_factory=list)
    _ends: list[float] = dataclasses.field(init=False, default_factory=list)
    _note_starts: list[float] = dataclasses.field(init=False, default_factory=list)
    _note_ends: list[float] = dataclasses.field(init=False, default_factory=list)
    _last_note_index: int | None = dataclasses.field(init=False, default=None)

    def __post_init__(self, _note_list: list[NoteStruct]) -> None:
        self.note_list = _note_list
        if not _note_list:
            return
        for current_note, next_note in itertools.pairwise(self.note_list):
            if current_note.key == next_note.key:
                continue
            if next_note.start - current_note.end > MAX_BREAK:
                continue
            half_left = max(
                next_note.portamento_left * PORTAMENTO_HALFWIDTH_RATIO,
                HALFWIDTH_FLOOR_SECS,
            )
            half_right = max(
                current_note.portamento_right * PORTAMENTO_HALFWIDTH_RATIO,
                HALFWIDTH_FLOOR_SECS,
            )
            mid = (current_note.end + next_note.start) / 2 + next_note.portamento_offset
            self.sigmoid_nodes.append(
                SigmoidNode(
                    _center=mid,
                    _half_left=half_left,
                    _half_right=half_right,
                    _key_left=current_note.key,
                    _key_right=next_note.key,
                )
            )
        self._starts = [node.start for node in self.sigmoid_nodes]
        self._ends = [node.end for node in self.sigmoid_nodes]
        self._note_starts = [note.start for note in self.note_list]
        self._note_ends = [note.end for note in self.note_list]

    def pitch_at_secs(self, secs: float) -> float:
        if not self.note_list:
            return 0.0
        left_index = bisect.bisect_right(self._ends, secs)
        right_index = bisect.bisect_right(self._starts, secs)
        query_count = right_index - left_index
        if query_count <= 0:
            note_index = self._find_note_index(secs)
            if note_index is not None:
                return self.note_list[note_index].key * 100
            return self.note_list[self._nearest_note_index(secs)].key * 100
        if query_count == 1:
            return self.sigmoid_nodes[left_index].value_at_secs(secs)
        first = self.sigmoid_nodes[left_index]
        last = self.sigmoid_nodes[right_index - 1]
        width = first.end - last.start
        bottom = first.value_at_secs(last.start)
        top = last.value_at_secs(first.end)
        diff1 = first.slope_at_secs(last.start)
        diff2 = last.slope_at_secs(first.end)
        x = secs - last.start
        a = (2 * (bottom - top) + (diff1 + diff2) * width) / width**3
        b = (3 * (top - bottom) - 2 * diff1 * width - diff2 * width) / width**2
        return a * x**3 + b * x**2 + diff1 * x + bottom

    def _find_note_index(self, secs: float) -> int | None:
        if (last_index := self._last_note_index) is not None:
            note = self.note_list[last_index]
            if note.start <= secs < note.end:
                return last_index
            next_index = last_index + 1
            if next_index < len(self.note_list):
                next_note = self.note_list[next_index]
                if next_note.start <= secs < next_note.end:
                    self._last_note_index = next_index
                    return next_index
            prev_index = last_index - 1
            if prev_index >= 0:
                prev_note = self.note_list[prev_index]
                if prev_note.start <= secs < prev_note.end:
                    self._last_note_index = prev_index
                    return prev_index
        index = bisect.bisect_right(self._note_starts, secs) - 1
        if index >= 0 and secs < self._note_ends[index]:
            self._last_note_index = index
            return index
        self._last_note_index = None
        return None

    def _nearest_note_index(self, secs: float) -> int:
        insert_index = bisect.bisect_left(self._note_starts, secs)
        candidates: list[int] = []
        if insert_index < len(self.note_list):
            candidates.append(insert_index)
        if insert_index > 0:
            candidates.append(insert_index - 1)
        if not candidates:
            return 0
        return min(
            candidates,
            key=lambda index: min(
                abs(self.note_list[index].start - secs),
                abs(secs - self.note_list[index].end),
            ),
        )


@dataclasses.dataclass
class GaussianNode:
    origin: float
    sigma: float
    depth: float
    start: float = dataclasses.field(init=False)
    end: float = dataclasses.field(init=False)

    def __post_init__(self) -> None:
        self.start = self.origin - 5.0 * self.sigma
        self.end = self.origin + 5.0 * self.sigma

    def value_at_secs(self, secs: float) -> float:
        return self.depth * math.exp(-0.5 * ((secs - self.origin) / self.sigma) ** 2)


def _portamento_sigma(portamento: float) -> float:
    return max(portamento * PORTAMENTO_HALFWIDTH_RATIO, HALFWIDTH_FLOOR_SECS)


@dataclasses.dataclass
class _ActiveRangeMixin:
    _starts: list[float] = dataclasses.field(init=False, default_factory=list)
    _ends: list[float] = dataclasses.field(init=False, default_factory=list)
    _last_range: tuple[int, int] | None = dataclasses.field(init=False, default=None)

    def _active_range(self, secs: float) -> tuple[int, int]:
        if (last_range := self._last_range) is not None:
            left_index, right_index = last_range
            if self._range_matches(secs, left_index, right_index):
                return last_range
        left_index = bisect.bisect_right(self._ends, secs)
        right_index = bisect.bisect_right(self._starts, secs)
        self._last_range = (left_index, right_index)
        return left_index, right_index

    def _range_matches(self, secs: float, left_index: int, right_index: int) -> bool:
        left_boundary = self._ends[left_index - 1] if left_index > 0 else float("-inf")
        if right_index > left_index:
            right_boundary = (
                self._ends[left_index] if left_index < len(self._ends) else float("inf")
            )
        else:
            right_boundary = (
                self._starts[right_index] if right_index < len(self._starts) else float("inf")
            )
        return left_boundary < secs < right_boundary


@dataclasses.dataclass
class GaussianLayerGenerator(_ActiveRangeMixin):
    _note_list: dataclasses.InitVar[list[NoteStruct]]
    gaussian_nodes: list[GaussianNode] = dataclasses.field(default_factory=list)

    def __post_init__(self, _note_list: list[NoteStruct]) -> None:
        if not _note_list:
            return
        first_note = _note_list[0]
        sigma_first = _portamento_sigma(first_note.portamento_left)
        self.gaussian_nodes.append(
            GaussianNode(
                origin=first_note.start + 1.5 * sigma_first,
                sigma=sigma_first,
                depth=-first_note.depth_left * 100,
            )
        )
        for current_note, next_note in itertools.pairwise(_note_list):
            sigma_l = _portamento_sigma(current_note.portamento_right)
            sigma_r = _portamento_sigma(next_note.portamento_left)
            if next_note.start - current_note.end > MAX_BREAK:
                self.gaussian_nodes.append(
                    GaussianNode(
                        origin=current_note.end - 1.5 * sigma_l,
                        sigma=sigma_l,
                        depth=-current_note.depth_right * 100,
                    )
                )
                self.gaussian_nodes.append(
                    GaussianNode(
                        origin=next_note.start + 1.5 * sigma_r,
                        sigma=sigma_r,
                        depth=-next_note.depth_left * 100,
                    )
                )
                continue
            center = (current_note.end + next_note.start) / 2 + next_note.portamento_offset
            depth_left = current_note.depth_right * 100
            depth_right = next_note.depth_left * 100
            if next_note.key <= current_note.key:
                depth_right = -depth_right
            else:
                depth_left = -depth_left
            self.gaussian_nodes.append(
                GaussianNode(
                    origin=center - 1.5 * sigma_l,
                    sigma=sigma_l,
                    depth=depth_left,
                )
            )
            self.gaussian_nodes.append(
                GaussianNode(
                    origin=center + 1.5 * sigma_r,
                    sigma=sigma_r,
                    depth=depth_right,
                )
            )
        last_note = _note_list[-1]
        sigma_last = _portamento_sigma(last_note.portamento_right)
        self.gaussian_nodes.append(
            GaussianNode(
                origin=last_note.end - 1.5 * sigma_last,
                sigma=sigma_last,
                depth=-last_note.depth_right * 100,
            )
        )
        self._starts = [node.start for node in self.gaussian_nodes]
        self._ends = [node.end for node in self.gaussian_nodes]

    def pitch_diff_at_secs(self, secs: float) -> float:
        left_index, right_index = self._active_range(secs)
        return sum(
            self.gaussian_nodes[index].value_at_secs(secs)
            for index in range(left_index, right_index)
        )


@dataclasses.dataclass
class VibratoNode:
    start: float
    end: float
    fade_left: float
    fade_right: float
    amplitude: float
    frequency: float
    phase: float

    def value_at_secs(self, secs: float) -> float:
        if self.end - self.start >= self.fade_left + self.fade_right:
            if self.fade_left > 0 and secs < self.start + self.fade_left:
                zoom = (secs - self.start) / self.fade_left
            elif self.fade_right > 0 and secs > self.end - self.fade_right:
                zoom = (self.end - secs) / self.fade_right
            else:
                zoom = 1.0
        else:
            fade_sum = self.fade_left + self.fade_right
            if fade_sum <= 0:
                mid = self.start
            else:
                mid = (self.start * self.fade_right + self.end * self.fade_left) / fade_sum
            if self.fade_left > 0 and secs < mid:
                zoom = (secs - self.start) / self.fade_left
            elif self.fade_right > 0:
                zoom = (self.end - secs) / self.fade_right
            else:
                zoom = 1.0
        return (
            self.amplitude
            * zoom
            * 100.0
            * math.sin(math.tau * self.frequency * (secs - self.start) + self.phase)
        )


@dataclasses.dataclass
class VibratoLayerGenerator(_ActiveRangeMixin):
    _note_list: dataclasses.InitVar[list[NoteStruct]]
    vibrato_nodes: list[VibratoNode] = dataclasses.field(default_factory=list)

    def __post_init__(self, _note_list: list[NoteStruct]) -> None:
        for i in range(len(_note_list)):
            start, end = _note_list[i].start, _note_list[i].end
            if end - start <= _note_list[i].vibrato_start:
                continue
            if i < len(_note_list) - 1 and _note_list[i + 1].start - end < MAX_BREAK:
                end += min(
                    max(0.0, _note_list[i + 1].portamento_offset),
                    min(
                        _note_list[i + 1].vibrato_start,
                        _note_list[i + 1].end - _note_list[i + 1].start,
                    ),
                )
            if start >= end:
                continue
            self.vibrato_nodes.append(
                VibratoNode(
                    start=start + _note_list[i].vibrato_start,
                    end=end,
                    fade_left=_note_list[i].vibrato_left,
                    fade_right=_note_list[i].vibrato_right,
                    amplitude=_note_list[i].vibrato_depth / 2,
                    frequency=_note_list[i].vibrato_frequency,
                    phase=_note_list[i].vibrato_phase,
                )
            )
        self._starts = [node.start for node in self.vibrato_nodes]
        self._ends = [node.end for node in self.vibrato_nodes]

    def pitch_diff_at_secs(self, secs: float) -> float:
        left_index, right_index = self._active_range(secs)
        return sum(
            self.vibrato_nodes[index].value_at_secs(secs)
            for index in range(left_index, right_index)
        )


def _hermite_interpolate(t: float, p0: float, p1: float, m0: float, m1: float) -> float:
    t2 = t * t
    t3 = t2 * t
    return (
        (2 * t3 - 3 * t2 + 1) * p0
        + (-2 * t3 + 3 * t2) * p1
        + (t3 - 2 * t2 + t) * m0
        + (t3 - t2) * m1
    )


@dataclasses.dataclass(frozen=True)
class PitchControlAnchorCurve(PitchControlCurve):
    slopes: list[float] = dataclasses.field(init=False)

    def __post_init__(self) -> None:
        curve = HermiteInterpolator(list(zip(self.ticks, self.values)))
        object.__setattr__(self, "slopes", [curve.slope_at(i) for i in range(len(self.ticks))])

    def _interpolate(self, index: int, ticks: int) -> float:
        if len(self.ticks) == 2:
            return super()._interpolate(index, ticks)
        span = self.ticks[index + 1] - self.ticks[index]
        return _hermite_interpolate(
            (ticks - self.ticks[index]) / span,
            self.values[index],
            self.values[index + 1],
            self.slopes[index] * span,
            self.slopes[index + 1] * span,
        )


@dataclasses.dataclass
class PitchControlLayerGenerator:
    _pitch_controls: dataclasses.InitVar[list[PitchControl]]
    _note_ranges: dataclasses.InitVar[list[tuple[int, int]]]
    _base_pitch_at_tick: dataclasses.InitVar[Callable[[int], float]]
    _individual_notes: dataclasses.InitVar[list[tuple[int, int]]]
    interval_dict: PitchControlIntervalMap = dataclasses.field(
        default_factory=PitchControlIntervalMap
    )
    anchor_offsets: PitchControlIntervalMap = dataclasses.field(
        default_factory=PitchControlIntervalMap
    )
    anchor_absolute: PitchControlIntervalMap = dataclasses.field(
        default_factory=PitchControlIntervalMap
    )

    def __post_init__(
        self,
        _pitch_controls: list[PitchControl],
        _note_ranges: list[tuple[int, int]],
        _base_pitch_at_tick: Callable[[int], float],
        _individual_notes: list[tuple[int, int]],
    ) -> None:
        anchors: list[tuple[int, float]] = []
        for pitch_control in _pitch_controls:
            if pitch_control.type_ == "curve" and len(pitch_control.points):
                ticks: list[int] = []
                values: list[float] = []
                for point in pitch_control.points:
                    point_ticks = point.offset + pitch_control.pos
                    point_value = (pitch_control.pitch + point.value) * 100
                    if ticks and ticks[-1] == point_ticks:
                        values[-1] = point_value
                    else:
                        ticks.append(point_ticks)
                        values.append(point_value)
                self.interval_dict.append_curve(PitchControlCurve(ticks=ticks, values=values))
            elif pitch_control.type_ == "point":
                anchors.append((pitch_control.pos, pitch_control.pitch * 100))
        if anchors:
            values_by_tick = dict(sorted(anchors))
            ticks = list(values_by_tick)
            assigned: set[int] = set()
            # shortcut: anchors over half a beat from a phrase stay isolated; refine with timing data.
            for index, (start, end) in enumerate(_note_ranges):
                left_bound = start - 240
                right_bound = end + 240
                if index:
                    left_bound = max(left_bound, (_note_ranges[index - 1][1] + start) // 2 + 1)
                if index + 1 < len(_note_ranges):
                    right_bound = min(right_bound, (end + _note_ranges[index + 1][0]) // 2)
                left = bisect.bisect_left(ticks, left_bound)
                right = bisect.bisect_right(ticks, right_bound)
                section = ticks[left:right]
                if not section:
                    continue
                assigned.update(section)
                values = [values_by_tick[tick] - _base_pitch_at_tick(tick) for tick in section]
                if right < len(ticks) and section[-1] < end:
                    section.append(end)
                    values.append(values[-1])
                self.anchor_offsets.append_curve(PitchControlAnchorCurve(section, values))
            for tick in ticks:
                if tick not in assigned:
                    self.anchor_offsets.append_curve(
                        PitchControlAnchorCurve(
                            [tick], [values_by_tick[tick] - _base_pitch_at_tick(tick)]
                        )
                    )
            self.anchor_offsets.curves.sort(key=lambda curve: curve.ticks[0])
            self.anchor_offsets._curve_starts = [
                curve.ticks[0] for curve in self.anchor_offsets.curves
            ]
            self.anchor_offsets._curve_ends = [
                curve.ticks[-1] for curve in self.anchor_offsets.curves
            ]
            for start, end in _individual_notes:
                left = bisect.bisect_left(ticks, start)
                right = bisect.bisect_right(ticks, end)
                section = ticks[left:right]
                if len(section) >= 2:
                    self.anchor_absolute.append_curve(
                        PitchControlAnchorCurve(section, [values_by_tick[tick] for tick in section])
                    )
            for (start, end), (next_start, next_end) in itertools.pairwise(_individual_notes):
                if end >= next_start:
                    continue
                if not any(
                    phrase_start <= end < next_start <= phrase_end
                    for phrase_start, phrase_end in _note_ranges
                ):
                    continue
                left = bisect.bisect_right(ticks, end) - 1
                right = bisect.bisect_left(ticks, next_start)
                if (
                    left >= 0
                    and right < len(ticks)
                    and right == left + 1
                    and start <= ticks[left]
                    and ticks[right] <= next_end
                ):
                    section = ticks[left : right + 1]
                    self.anchor_absolute.append_curve(
                        PitchControlAnchorCurve(section, [values_by_tick[tick] for tick in section])
                    )
            self.anchor_absolute.curves.sort(key=lambda curve: curve.ticks[0])
            self.anchor_absolute._curve_starts = [
                curve.ticks[0] for curve in self.anchor_absolute.curves
            ]
            self.anchor_absolute._curve_ends = [
                curve.ticks[-1] for curve in self.anchor_absolute.curves
            ]

    def domain(self) -> portion.Interval:
        return (
            self.interval_dict.domain()
            | self.anchor_offsets.domain()
            | self.anchor_absolute.domain()
        )


@dataclasses.dataclass
class SynthVPitchSimulator:
    synchronizer: TimeSynchronizer
    _note_list: dataclasses.InitVar[list[NoteStruct]]
    _pitch_controls: dataclasses.InitVar[list[PitchControl] | None] = None
    base_layer: BaseLayerGenerator = dataclasses.field(init=False)
    gaussian_layer: GaussianLayerGenerator = dataclasses.field(init=False)
    vibrato_layer: VibratoLayerGenerator = dataclasses.field(init=False)
    pitch_control_layer: PitchControlLayerGenerator | None = dataclasses.field(
        init=False, default=None
    )

    def __post_init__(
        self, _note_list: list[NoteStruct], _pitch_controls: list[PitchControl] | None
    ) -> None:
        self.base_layer = BaseLayerGenerator(_note_list)
        self.gaussian_layer = GaussianLayerGenerator(_note_list)
        self.vibrato_layer = VibratoLayerGenerator(_note_list)
        if _pitch_controls:
            note_ranges: list[tuple[int, int]] = []
            individual_notes: list[tuple[int, int]] = []
            for i, note in enumerate(_note_list):
                start = round(self.synchronizer.get_actual_ticks_from_secs(note.start))
                end = round(self.synchronizer.get_actual_ticks_from_secs(note.end))
                individual_notes.append((start, end))
                if i and note.start - _note_list[i - 1].end <= 0.1:
                    note_ranges[-1] = (note_ranges[-1][0], end)
                else:
                    note_ranges.append((start, end))
            self.pitch_control_layer = PitchControlLayerGenerator(
                _pitch_controls,
                note_ranges,
                lambda tick: self.base_layer.pitch_at_secs(
                    self.synchronizer.get_actual_secs_from_ticks(tick)
                ),
                individual_notes,
            )

    def pitch_at_ticks(self, ticks: int) -> float:
        return self.pitch_at_secs(self.synchronizer.get_actual_secs_from_ticks(ticks), ticks)

    def pitch_at_secs(self, secs: float, ticks: int | None = None) -> float:
        if ticks is None:
            ticks = round(self.synchronizer.get_actual_ticks_from_secs(secs))
        return self._pitch_from_aligned_secs_and_ticks(secs, ticks)

    def _pitch_from_aligned_secs_and_ticks(self, secs: float, ticks: int) -> float:
        if self.pitch_control_layer is not None:
            if (drawn_pitch := self.pitch_control_layer.interval_dict.get(ticks)) is not None:
                return drawn_pitch
            if (absolute := self.pitch_control_layer.anchor_absolute.get(ticks)) is not None:
                return absolute
            if (offset := self.pitch_control_layer.anchor_offsets.get(ticks)) is not None:
                return self.base_layer.pitch_at_secs(secs) + offset
        if not self.base_layer.note_list:
            return 0.0
        return (
            self.base_layer.pitch_at_secs(secs)
            + self.vibrato_layer.pitch_diff_at_secs(secs)
            + self.gaussian_layer.pitch_diff_at_secs(secs)
        )
