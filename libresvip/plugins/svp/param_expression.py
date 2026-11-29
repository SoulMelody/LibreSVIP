# mypy: disable-error-code="arg-type"
from __future__ import annotations

import abc
import dataclasses
import enum
import operator
from typing import TYPE_CHECKING

from libresvip.model.point import Point
from libresvip.model.synthv_pitch import (
    NoteStruct,
    PitchControl,
    PitchControlLayerGenerator,
    PitchControlPoint,
    SynthVPitchSimulator,
)
from libresvip.utils.search import binary_find_last

from .constants import TICK_RATE
from .cubic import cubic_segment
from .interval_utils import position_to_ticks

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Sequence

    import portion

    from libresvip.core.time_sync import TimeSynchronizer

    from .model import SVNote, SVNoteAttributes, SVPitchControl


class ParamOperators(enum.Enum):
    ADD = operator.add
    SUB = operator.sub
    MUL = operator.mul
    DIV = operator.truediv


class ParamExpression(abc.ABC):
    @abc.abstractmethod
    def value_at_ticks(self, ticks: int) -> float:
        pass

    def __add__(self, other: int | ParamExpression) -> ParamExpression:
        if isinstance(other, int):
            return TranslationalParam(
                self,
                other,
            )
        else:
            return CompoundParam(
                self,
                ParamOperators.ADD,
                other,
            )

    def __sub__(self, other: int | ParamExpression) -> ParamExpression:
        if isinstance(other, int):
            return self + (-other)
        else:
            return CompoundParam(
                self,
                ParamOperators.SUB,
                other,
            )

    def __mul__(self, other: float | ParamExpression) -> ParamExpression:
        if isinstance(other, float):
            return ScaledParam(
                self,
                other,
            )
        else:
            return CompoundParam(
                self,
                ParamOperators.MUL,
                other,
            )

    def __truediv__(self, other: float | ParamExpression) -> ParamExpression:
        if isinstance(other, float):
            return self * (1 / other)
        else:
            return CompoundParam(
                self,
                ParamOperators.DIV,
                other,
            )


@dataclasses.dataclass
class ScaledParam(ParamExpression):
    expression: ParamExpression
    ratio: float

    def value_at_ticks(self, ticks: int) -> float:
        return self.ratio * self.expression.value_at_ticks(ticks)


@dataclasses.dataclass
class TranslationalParam(ParamExpression):
    expression: ParamExpression
    offset: int

    def value_at_ticks(self, ticks: int) -> float:
        return self.expression.value_at_ticks(ticks) + self.offset


@dataclasses.dataclass
class CurveGenerator(ParamExpression):
    base_value: int = dataclasses.field(init=False)
    interpolation: Callable[[float, tuple[float, float], tuple[float, float]], float] = (
        dataclasses.field(init=False)
    )
    point_list: list[Point] = dataclasses.field(init=False)
    pos_indexes: list[tuple[int, int]] = dataclasses.field(init=False)
    _point_list: dataclasses.InitVar[Iterable[Point]]
    _interpolation: dataclasses.InitVar[
        Callable[[float, tuple[float, float], tuple[float, float]], float]
    ]
    _base_value: dataclasses.InitVar[int]
    interval: portion.Interval | None = None
    cubic_points: Sequence[tuple[int, float]] | None = None
    cubic_offset: int = 0
    cubic_mapping: Callable[[float], float] = float

    def __post_init__(
        self,
        _point_list: Iterable[Point],
        _interpolation: Callable[[float, tuple[float, float], tuple[float, float]], float],
        _base_value: int,
    ) -> None:
        self.point_list = []
        current_pos = -1
        current_sum = 0
        overlap_count = 0
        for pos, value in _point_list:
            if pos != current_pos and current_pos >= 0:
                self.point_list.append(Point(current_pos, round(current_sum / overlap_count)))
                current_sum = 0
                overlap_count = 0
            current_sum += value
            overlap_count += 1
            current_pos = pos
        if current_pos != -1:
            self.point_list.append(Point(current_pos, round(current_sum / overlap_count)))
        self.interpolation = _interpolation
        self.base_value = _base_value
        self.pos_indexes = [(p.x, i) for i, p in enumerate(self.point_list)]
        if self.cubic_points is not None:
            points: list[tuple[int, float]] = []
            count = 0
            for pos, value in self.cubic_points:
                if points and points[-1][0] == pos:
                    count += 1
                    points[-1] = (pos, points[-1][1] + (value - points[-1][1]) / count)
                else:
                    points.append((pos, value))
                    count = 1
            self.cubic_points = points
            self.point_list = [
                Point(position_to_ticks(pos) + self.cubic_offset, round(self.cubic_mapping(value)))
                for pos, value in points
            ]
            self.pos_indexes = [(p[0], i) for i, p in enumerate(points)]

    def value_at_ticks(self, ticks: int) -> float:
        if len(self.point_list) == 0 or (self.interval is not None and ticks not in self.interval):
            return self.base_value
        if self.cubic_points is not None:
            pos = (ticks - self.cubic_offset) * TICK_RATE
            index_item = binary_find_last(self.pos_indexes, lambda item: item[0] <= pos)
            if index_item is None:
                return self.cubic_mapping(self.cubic_points[0][1])
            _, index = index_item
            x0, y0 = self.cubic_points[index]
            if index == len(self.cubic_points) - 1:
                return self.cubic_mapping(y0)
            x1 = self.cubic_points[index + 1][0]
            t = (pos - x0) / (x1 - x0)
            a, b, c, d = cubic_segment(self.cubic_points, index)
            return self.cubic_mapping(((a * t + b) * t + c) * t + d)
        index_item = binary_find_last(self.pos_indexes, lambda item: item[0] <= ticks)
        if index_item is None:
            return self.point_list[0].y
        _, index = index_item
        if index == len(self.point_list) - 1:
            return self.point_list[-1].y
        return self.interpolation(ticks, self.point_list[index], self.point_list[index + 1])

    def get_converted_curve(self, step: int) -> list[Point]:
        result: list[Point] = []
        if len(self.point_list) == 0:
            result.extend(
                (
                    Point.start_point(self.base_value),
                    Point.end_point(self.base_value),
                )
            )
            return result
        if self.cubic_points is not None:
            first = self.point_list[0]
            result.append(Point.start_point(first.y))
            previous = first.x
            for point in self.point_list[1:]:
                result.extend(
                    Point(tick, round(self.value_at_ticks(tick)))
                    for tick in range(previous, point.x, step)
                )
                previous = point.x
            result.append(Point(previous, round(self.value_at_ticks(previous))))
            result.append(Point.end_point(self.point_list[-1].y))
            return result
        prev_point = self.point_list[0]
        result.extend(
            (
                Point.start_point(prev_point.y),
                prev_point,
            )
        )
        for current_point in self.point_list[1:]:
            if prev_point.y == self.base_value and current_point.y == self.base_value:
                result.extend(
                    (
                        Point(prev_point.x, self.base_value),
                        Point(current_point.x, self.base_value),
                    )
                )
            else:
                for p in range(prev_point.x + step, current_point.x, step):
                    v = round(self.interpolation(p, prev_point, current_point))
                    result.append(Point(p, v))
            prev_point = current_point
        result.extend((prev_point, Point.end_point(prev_point.y)))
        return result


@dataclasses.dataclass
class CompoundParam(ParamExpression):
    expr1: ParamExpression
    op: ParamOperators
    expr2: ParamExpression

    def value_at_ticks(self, ticks: int) -> float:
        ticks1 = self.expr1.value_at_ticks(ticks)
        ticks2 = self.expr2.value_at_ticks(ticks)
        if self.op == ParamOperators.ADD:
            return ticks1 + ticks2
        elif self.op == ParamOperators.SUB:
            return ticks1 - ticks2
        elif self.op == ParamOperators.MUL:
            return ticks1 * ticks2
        elif self.op == ParamOperators.DIV:
            return ticks1 / ticks2
        raise NotImplementedError


def to_note_struct(
    note: SVNote, synchronizer: TimeSynchronizer, attributes: SVNoteAttributes
) -> NoteStruct:
    return NoteStruct(
        key=note.pitch,
        start=synchronizer.get_actual_secs_from_ticks(position_to_ticks(note.onset)),
        end=synchronizer.get_actual_secs_from_ticks(position_to_ticks(note.onset + note.duration)),
        portamento_offset=attributes.transition_offset,
        portamento_left=attributes.portamento_left,
        portamento_right=attributes.portamento_right,
        depth_left=attributes.depth_left,
        depth_right=attributes.depth_right,
        vibrato_start=attributes.vibrato_start,
        vibrato_left=attributes.vibrato_left,
        vibrato_right=attributes.vibrato_right,
        vibrato_depth=attributes.vibrato_depth,
        vibrato_frequency=attributes.vibrato_frequency,
        vibrato_phase=attributes.vibrato_phase,
    )


@dataclasses.dataclass
class PitchGenerator(ParamExpression):
    synchronizer: TimeSynchronizer = dataclasses.field(init=False)
    pitch_diff: ParamExpression = dataclasses.field(init=False)
    vibrato_env: ParamExpression = dataclasses.field(init=False)
    pitch_simulator: SynthVPitchSimulator = dataclasses.field(init=False)
    _synchronizer: dataclasses.InitVar[TimeSynchronizer]
    _pitch_diff: dataclasses.InitVar[ParamExpression]
    _vibrato_env: dataclasses.InitVar[ParamExpression]
    _note_list: dataclasses.InitVar[list[SVNote]]
    _pitch_controls: dataclasses.InitVar[list[SVPitchControl] | None]
    pitch_control_layer: PitchControlLayerGenerator | None = None

    def __post_init__(
        self,
        _synchronizer: TimeSynchronizer,
        _pitch_diff: ParamExpression,
        _vibrato_env: ParamExpression,
        _note_list: list[SVNote],
        _pitch_controls: list[SVPitchControl] | None,
    ) -> None:
        self.synchronizer = _synchronizer
        self.pitch_diff = _pitch_diff
        self.vibrato_env = _vibrato_env
        note_structs = [to_note_struct(note, _synchronizer, note.attributes) for note in _note_list]
        pitch_controls = None
        if _pitch_controls:
            pitch_controls = [
                PitchControl(
                    pos=position_to_ticks(pitch_control.pos),
                    pitch=pitch_control.pitch,
                    type_=pitch_control.type_,
                    points=[
                        PitchControlPoint(
                            offset=position_to_ticks(point.offset),
                            value=point.value,
                        )
                        for point in pitch_control.points.root
                    ]
                    if pitch_control.type_ == "curve"
                    else [],
                )
                for pitch_control in _pitch_controls
            ]
        self.pitch_simulator = SynthVPitchSimulator(
            synchronizer=_synchronizer,
            _note_list=note_structs,
            _pitch_controls=pitch_controls,
        )
        self.pitch_control_layer = self.pitch_simulator.pitch_control_layer

    def value_at_ticks(self, ticks: int) -> float:
        return self.value_at_secs(self.synchronizer.get_actual_secs_from_ticks(ticks))

    def value_at_secs(self, secs: float) -> float:
        ticks = round(self.synchronizer.get_actual_ticks_from_secs(secs))
        return (
            self.pitch_simulator.pitch_at_secs(secs, ticks)
            + self.pitch_diff.value_at_ticks(ticks) * self.vibrato_env.value_at_ticks(ticks) / 1000
        )
