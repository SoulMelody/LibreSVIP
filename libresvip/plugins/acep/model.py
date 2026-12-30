from __future__ import annotations

import itertools
import math
import operator
import statistics
from itertools import chain
from typing import (
    TYPE_CHECKING,
    Annotated,
    Any,
    Literal,
    NamedTuple,
    Self,
)

from more_itertools import batched, minmax
from pydantic import (
    Field,
    FieldSerializationInfo,
    RootModel,
    SerializationInfo,
    ValidationInfo,
    field_serializer,
    field_validator,
    model_serializer,
    model_validator,
)

from libresvip.core.time_interval import RangeInterval
from libresvip.model.base import BaseModel
from libresvip.model.point import PointList
from libresvip.utils.audio import audio_path_validator
from libresvip.utils.music_math import HermiteInterpolator
from libresvip.utils.text import uuid_str

from .acep_io import f64_cbor_tag
from .enums import AcepLyricsLanguage
from .singers import DEFAULT_SEED, DEFAULT_SINGER, DEFAULT_SINGER_ID

if TYPE_CHECKING:
    from collections.abc import Callable


class AcepAnchorPoint(NamedTuple):
    pos: float
    value: float | None


class AcepAnchorPoints(PointList[AcepAnchorPoint], RootModel[list[AcepAnchorPoint]]):
    root: list[AcepAnchorPoint] = Field(default_factory=list)


def _to_optional_float(value: Any) -> float | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if math.isfinite(result) else None


def _fill_interpolated_values(
    group: list[tuple[float, float]],
    target: list[float | None],
    start_tick: int,
    end_tick: int,
) -> None:
    interpolator = HermiteInterpolator(group)
    first_tick = max(start_tick, math.ceil(group[0][0]))
    last_tick = min(end_tick - 1, math.floor(group[-1][0]))
    if first_tick > last_tick:
        return
    sampled = interpolator.interpolate(list(range(first_tick, last_tick + 1)))
    for tick, value in zip(range(first_tick, last_tick + 1), sampled):
        if math.isfinite(value):
            target[tick - start_tick] = value


class AcepParamCurve(BaseModel):
    curve_type: str = Field("data", alias="type")
    offset: int = 0
    values: list[float | None] = Field(default_factory=list)
    points: AcepAnchorPoints | None = None
    points_vuv: list[float] | None = Field(None, alias="pointsVUV")

    @field_validator("points", mode="before")
    @classmethod
    def validate_points(cls, points: Any, _info: ValidationInfo) -> AcepAnchorPoints | None:
        if points is None or isinstance(points, AcepAnchorPoints):
            return points
        if not points:
            return AcepAnchorPoints(root=[])
        raw_pairs = points if isinstance(points[0], (list, tuple)) else batched(points, 2)
        root = []
        for pair in raw_pairs:
            if len(pair) >= 2 and pair[0] is not None:
                pos = float(pair[0])
                value = _to_optional_float(pair[1])
                if math.isfinite(pos):
                    root.append(AcepAnchorPoint(pos, value))
        root.sort(key=operator.attrgetter("pos"))
        return AcepAnchorPoints(root=root)

    @field_validator("values", mode="before")
    @classmethod
    def validate_values(cls, values: Any) -> Any:
        if isinstance(values, list):
            return [_to_optional_float(value) for value in values]
        return values

    @field_serializer("points", when_used="json-unless-none")
    def serialize_points(
        self, points: AcepAnchorPoints, _info: FieldSerializationInfo
    ) -> list[float | None]:
        return list(chain.from_iterable(points.root))

    @model_validator(mode="after")
    def points2values(self) -> Self:
        if (
            self.curve_type in ("anchor", "curve", "sparse")
            and self.points is not None
            and len(self.points.root)
        ):
            start_tick = math.floor(self.points.root[0].pos)
            end_tick = math.ceil(self.points.root[-1].pos)
            self.offset = start_tick
            values: list[float | None] = [None] * max(0, end_tick - start_tick)
            group: list[tuple[float, float]] = []
            for point in self.points.root:
                if point.value is None:
                    if group:
                        _fill_interpolated_values(group, values, start_tick, end_tick)
                        group = []
                else:
                    group.append((point.pos, point.value))
            if group:
                _fill_interpolated_values(group, values, start_tick, end_tick)
            if self.points_vuv:
                vuv_anchors: list[tuple[float, float]] = []
                for pos_raw, flag_raw in zip(
                    self.points_vuv[0::2], self.points_vuv[1::2], strict=False
                ):
                    pos = _to_optional_float(pos_raw)
                    flag = _to_optional_float(flag_raw)
                    if pos is not None and flag is not None:
                        vuv_anchors.append((pos, flag))
                if vuv_anchors:
                    vuv_anchors.sort(key=operator.itemgetter(0))
                    vuv_interp = HermiteInterpolator(vuv_anchors)
                    for tick in range(start_tick, end_tick):
                        uv = vuv_interp.interpolate([tick])[0]
                        if uv < 0.5:
                            values[tick - start_tick] = None
            self.values = values
        return self

    def transform(self, value_transform: Callable[[float], float]) -> AcepParamCurve:
        return self.model_copy(
            update={"values": [value_transform(each) for each in self.values]},
            deep=True,
        )


def _decode_v3_list_param(value: Any) -> AcepParamCurveList:
    result = AcepParamCurveList()
    if not isinstance(value, list):
        return result
    for segment in value:
        if isinstance(segment, list):
            result = AcepParamCurveList(root=result.root + _pairs_to_curve_list(segment).root)
    return result


def _pairs_to_curve_list(pairs: list[float]) -> AcepParamCurveList:
    points = [
        (round(pos), value)
        for pos, value in zip(pairs[0::2], pairs[1::2], strict=False)
        if value is not None and not math.isnan(value)
    ]
    result = AcepParamCurveList()
    for pos, value in points:
        result.root.append(AcepParamCurve(offset=pos, values=[value]))
    # merge contiguous integer ticks into runs
    merged = AcepParamCurveList()
    for curve in result.root:
        if merged.root and merged.root[-1].offset + len(merged.root[-1].values) == curve.offset:
            merged.root[-1].values.extend(curve.values)
        else:
            merged.root.append(curve)
    return merged


def _decode_v3_pitch(value: Any) -> AcepParamCurveList:
    result = AcepParamCurveList()
    if not isinstance(value, list):
        return result
    for pairs in value:
        if not isinstance(pairs, list):
            continue
        anchors = [
            AcepAnchorPoint(
                float(pos), value if value is not None and not math.isnan(value) else None
            )
            for pos, value in zip(pairs[0::2], pairs[1::2], strict=False)
        ]
        if not anchors:
            continue
        anchors.sort(key=operator.attrgetter("pos"))
        result.root.append(
            AcepParamCurve(curve_type="anchor", points=AcepAnchorPoints(root=anchors))
        )
    return result


def _decode_v3_vuv(voicing: Any) -> AcepParamCurveList:
    result = AcepParamCurveList()
    if not isinstance(voicing, list):
        return result
    for interval in voicing:
        if not isinstance(interval, dict):
            continue
        start = math.floor(float(interval.get("start", 0)))
        end = math.ceil(float(interval.get("end", 0)))
        mode = interval.get("mode")
        value = 1.0 if mode == "voiced" else (0.0 if mode == "unvoiced" else None)
        if value is not None and end > start:
            result.root.append(AcepParamCurve(offset=start, values=[value] * (end - start)))
    return result


def _curve_list_to_v3_pairs(curves: AcepParamCurveList) -> Any:
    flat: list[float] = []
    for curve in sorted(curves.root, key=operator.attrgetter("offset")):
        for i, value in enumerate(curve.values):
            if value is not None and not math.isnan(value):
                flat.extend([float(curve.offset + i), float(value)])
    return f64_cbor_tag(flat)


class AcepParamCurveList(RootModel[list[AcepParamCurve]]):
    root: list[AcepParamCurve] = Field(default_factory=list)

    def plus(
        self,
        others: AcepParamCurveList | None,
        default_value: float,
        transform: Callable[[float], float],
    ) -> AcepParamCurveList:
        if not others:
            return self
        result_ranges = RangeInterval(
            [
                (curve.offset, curve.offset + len(curve.values))
                for curve in (self.root + others.root)
            ],
        ).sub_ranges()
        result_curve_list = type(self)()
        for start, end in result_ranges:
            result_curve = AcepParamCurve()
            result_curve.offset = start
            result_curve.values = [0.0] * (end - start)
            for self_curve in (curve for curve in self.root if start <= curve.offset < end):
                index = self_curve.offset - start
                for value in self_curve.values:
                    result_curve.values[index] = value
                    index += 1
            for other_curve in (curve for curve in others.root if start <= curve.offset < end):
                index = other_curve.offset - start
                for value in other_curve.values:
                    if value is None:
                        index += 1
                        continue
                    if result_curve.values[index] == 0.0:
                        result_curve.values[index] = default_value
                    result_curve.values[index] += transform(value)
                    index += 1
            result_curve_list.root.append(result_curve)
        return result_curve_list

    def exclude(self, predicate: Callable[[float], bool]) -> AcepParamCurveList:
        result = type(self)()
        for curve in self.root:
            buffer: list[float] = []
            pos = curve.offset
            for value in curve.values:
                pos += 1
                if value is None or predicate(value):
                    if buffer:
                        result.root.append(AcepParamCurve(offset=pos - len(buffer), values=buffer))
                        buffer.clear()
                else:
                    buffer.append(value)

            if buffer:
                result.root.append(AcepParamCurve(offset=pos - len(buffer), values=buffer))

        return result

    def z_score_normalize(self, d: float = 1, b: float = 0) -> AcepParamCurveList:
        if not self.root:
            return self
        points = [*itertools.chain.from_iterable(curve.values for curve in self.root)]
        miu = statistics.mean(points)
        sigma = statistics.stdev(points)
        return type(self)(
            root=[curve.transform(lambda x: (x - miu) / sigma * d + b) for curve in self.root]
        )

    def minmax_normalize(self, r: float = 1, b: float = 0) -> AcepParamCurveList:
        if not self.root:
            return self
        min_, max_ = minmax(
            itertools.chain.from_iterable(curve.values for curve in self.root),
            default=(0, 0),
        )
        return type(self)(
            root=[
                curve.transform(lambda x: r * (2 * (x - min_) / (max_ - min_) - 1) + b)
                for curve in self.root
            ]
            if abs(max_ - min_) > 1e-3
            else [curve.transform(lambda x: 0) for curve in self.root]
        )


class AcepTrackBase(BaseModel):
    gain: float = Field(default=0.0, le=6.0)


class AcepEffectTrackBase(AcepTrackBase):
    external_fx_chain: list[dict[str, Any]] = Field(default_factory=list, alias="externalFxChain")


class AcepMaster(AcepEffectTrackBase):
    pass


class AcepTempo(BaseModel):
    bpm: float = 0.0
    position: int = 0
    is_lerp: bool | None = Field(False, alias="isLerp")
    bend: float | None = None


class AcepParams(BaseModel):
    pitch_delta: AcepParamCurveList = Field(default_factory=AcepParamCurveList, alias="pitchDelta")
    energy: AcepParamCurveList = Field(default_factory=AcepParamCurveList)
    breathiness: AcepParamCurveList = Field(default_factory=AcepParamCurveList)
    tension: AcepParamCurveList = Field(default_factory=AcepParamCurveList)
    falsetto: AcepParamCurveList = Field(default_factory=AcepParamCurveList)
    gender: AcepParamCurveList = Field(default_factory=AcepParamCurveList)
    real_energy: AcepParamCurveList = Field(default_factory=AcepParamCurveList, alias="realEnergy")
    real_breathiness: AcepParamCurveList = Field(
        default_factory=AcepParamCurveList, alias="realBreathiness"
    )
    real_tension: AcepParamCurveList = Field(
        default_factory=AcepParamCurveList, alias="realTension"
    )
    real_falsetto: AcepParamCurveList = Field(
        default_factory=AcepParamCurveList, alias="realFalsetto"
    )
    mamba_energy: AcepParamCurveList = Field(
        default_factory=AcepParamCurveList, alias="mambaEnergy"
    )
    mamba_tension: AcepParamCurveList = Field(
        default_factory=AcepParamCurveList, alias="mambaTension"
    )
    mamba_breathiness: AcepParamCurveList = Field(
        default_factory=AcepParamCurveList, alias="mambaBreathiness"
    )
    mamba_falsetto: AcepParamCurveList = Field(
        default_factory=AcepParamCurveList, alias="mambaFalsetto"
    )
    vuv: AcepParamCurveList | None = Field(default_factory=AcepParamCurveList)

    @model_validator(mode="before")
    @classmethod
    def migrate_v3_params(cls, data: Any) -> Any:
        if isinstance(data, dict) and "pitch" in data and "pitchDelta" not in data:
            data = dict(data)
            pitch = _decode_v3_pitch(data.get("pitch"))
            vuv = _decode_v3_vuv(data.get("voicing"))
            # apply voicing mask to pitch anchors if intervals explicitly mark unvoiced spans
            unvoiced: list[tuple[float, float]] = []
            if isinstance(data.get("voicing"), list):
                unvoiced.extend(
                    (float(iv["start"]), float(iv["end"]))
                    for iv in data["voicing"]
                    if isinstance(iv, dict)
                    and iv.get("mode") == "unvoiced"
                    and "start" in iv
                    and "end" in iv
                )
            if unvoiced:
                for curve in pitch.root:
                    values = curve.values
                    for start, end in unvoiced:
                        for tick in range(
                            max(curve.offset, math.ceil(start)),
                            min(curve.offset + len(values), math.ceil(end)),
                        ):
                            values[tick - curve.offset] = None
            data["pitchDelta"] = pitch.model_dump()
            data["vuv"] = vuv.model_dump()
            for src_key, dst_key in (
                ("energy", "energy"),
                ("tension", "tension"),
                ("breathiness", "breathiness"),
                ("falsetto", "falsetto"),
                ("gender", "gender"),
            ):
                raw_curve = data.get(src_key)
                if isinstance(raw_curve, list):
                    data[dst_key] = _pairs_to_curve_list(raw_curve).model_dump()
            data["realEnergy"] = _decode_v3_list_param(data.get("analyzedEnergy")).model_dump()
            data["realTension"] = _decode_v3_list_param(data.get("analyzedTension")).model_dump()
            data["realBreathiness"] = _decode_v3_list_param(
                data.get("analyzedBreathiness")
            ).model_dump()
            data["realFalsetto"] = _decode_v3_list_param(data.get("analyzedFalsetto")).model_dump()
        return data

    @model_serializer(mode="wrap")
    def serialize_model(self, handler: Any, info: SerializationInfo) -> Any:
        result: dict[str, Any] = handler(self)
        if not (isinstance(info.context, dict) and info.context.get("acep3")):
            return result
        pitch_segments: list[Any] = []
        for curve in self.pitch_delta.root:
            flat: list[float] = []
            # use anchor points if present (lossless), else sample values
            if curve.curve_type == "anchor" and curve.points is not None and len(curve.points.root):
                for pt in curve.points.root:
                    flat.extend([float(pt.pos), pt.value if pt.value is not None else float("nan")])
            else:
                for i, value in enumerate(curve.values):
                    flat.extend(
                        [float(curve.offset + i), value if value is not None else float("nan")]
                    )
            if flat:
                pitch_segments.append(f64_cbor_tag(flat))
        return {
            "pitch": pitch_segments,
            "energy": _curve_list_to_v3_pairs(self.energy),
            "tension": _curve_list_to_v3_pairs(self.tension),
            "breathiness": _curve_list_to_v3_pairs(self.breathiness),
            "falsetto": _curve_list_to_v3_pairs(self.falsetto),
            "gender": _curve_list_to_v3_pairs(self.gender),
            "directEnergy": [],
            "directTension": [],
            "directBreathiness": [],
            "directFalsetto": [],
            "analyzedEnergy": [],
            "analyzedTension": [],
            "analyzedBreathiness": [],
            "analyzedFalsetto": [],
            "voicing": [],
        }


class AcepVibrato(BaseModel):
    start: float = 0.0
    amplitude: float = 0.0
    frequency: float = 0.0
    attack_len: float = Field(0.0, alias="attackLen")
    release_len: float = Field(0.0, alias="releaseLen")
    release_vol: float = Field(0.0, alias="releaseVol")
    phase: float = 0.0
    start_pos: float = Field(0.0, alias="startPos")
    release_level: float = Field(0.0, alias="releaseLevel")
    release_ratio: float = Field(0.0, alias="releaseRatio")
    attack_level: float = Field(0.0, alias="attackLevel")
    attack_ratio: float = Field(0.0, alias="attackRatio")


class AcepNote(BaseModel):
    pos: int = 0
    dur: int = 0
    pitch: int = 0
    uuid: str | None = None
    velocity: int | None = None
    articulation: str | None = None
    language: AcepLyricsLanguage = AcepLyricsLanguage.CHINESE
    lyric: str = ""
    pronunciation: str | None = None
    freezed_default_syllable: str | None = Field(None, alias="freezedDefaultSyllable")
    new_line: bool = Field(False, alias="newLine")
    consonant_len: int | None = Field(None, alias="consonantLen")
    head_consonants: list[float] | None = Field(default_factory=list, alias="headConsonants")
    tail_consonants: list[float] | None = Field(default_factory=list, alias="tailConsonants")
    syllable: str = ""
    br_len: float = Field(0.0, alias="brLen")
    vibrato: AcepVibrato | None = None
    extra_info: dict[str, Any] = Field(default_factory=dict, alias="extraInfo")

    @model_validator(mode="before")
    @classmethod
    def migrate_v3_note(cls, data: Any) -> Any:
        if isinstance(data, dict) and "frozenDefaultSyllable" in data:
            data = dict(data)
            if "freezedDefaultSyllable" not in data:
                data["freezedDefaultSyllable"] = data["frozenDefaultSyllable"]
            if "brLen" not in data and data.get("breath") is not None:
                data["brLen"] = data["breath"]
            if data.get("syllable") is None:
                data["syllable"] = ""
        return data


def _is_acep3_context(info: SerializationInfo) -> bool:
    return isinstance(info.context, dict) and bool(info.context.get("acep3"))


def _fade_dict(length: float = 0.0) -> dict[str, Any]:
    return {"length": length, "shapeX": 0.0, "shapeY": 0.0, "crossfade": False}


class AcepPattern(BaseModel):
    name: str = ""
    pos: float = 0.0
    dur: float = 0.0
    uuid: str | None = None
    clip_pos: float = Field(0.0, alias="clipPos")
    clip_dur: float = Field(0.0, alias="clipDur")
    enabled: bool | None = True
    color: str | None = None
    extra_info: dict[str, Any] = Field(default_factory=dict, alias="extraInfo")

    def _clip_base(self, unit: Literal["tick", "sec"]) -> dict[str, Any]:
        span = {
            "pos": float(self.pos),
            "dur": float(self.dur),
            "clipPos": float(self.clip_pos),
            "clipDur": float(self.clip_dur),
        }
        return {
            "id": self.uuid or uuid_str(),
            "name": self.name,
            "color": self.color,
            "enabled": True if self.enabled is None else self.enabled,
            "ticks": span if unit == "tick" else None,
            "seconds": span if unit == "sec" else None,
            "fadeIn": _fade_dict(),
            "fadeOut": _fade_dict(),
        }


def _migrate_v3_clip(clip: Any) -> Any:
    if not isinstance(clip, dict) or not isinstance(clip.get("base"), dict):
        return clip
    clip = dict(clip)
    base = dict(clip.pop("base"))
    rng = base.get("ticks") or base.get("seconds") or {}
    unit = "tick" if base.get("ticks") is not None else "sec"
    for k in ("pos", "dur", "clipPos", "clipDur"):
        if k in rng:
            clip[k] = rng[k]
    clip.setdefault("timeUnit", unit)
    for src, dst in (("name", "name"), ("color", "color"), ("enabled", "enabled"), ("id", "uuid")):
        if src in base and dst not in clip:
            clip[dst] = base[src]
    if "fadeIn" in base and base["fadeIn"] is not None and "fadeIn" not in clip:
        fi = base["fadeIn"]
        clip["fadeIn"] = (
            {
                "length": fi.get("length", 0.0),
                "shape": {"offsetX": fi.get("shapeX", 0.0), "offsetY": fi.get("shapeY", 0.0)},
                "crossfade": fi.get("crossfade", False),
            }
            if isinstance(fi, dict)
            else None
        )
    if "fadeOut" in base and base["fadeOut"] is not None and "fadeOut" not in clip:
        fo = base["fadeOut"]
        clip["fadeOut"] = (
            {
                "length": fo.get("length", 0.0),
                "shape": {"offsetX": fo.get("shapeX", 0.0), "offsetY": fo.get("shapeY", 0.0)},
                "crossfade": fo.get("crossfade", False),
            }
            if isinstance(fo, dict)
            else None
        )
    if "analyzedBpm" in clip and "analyzedBpm" not in clip:
        clip["analyzedBpm"] = clip["analyzedBpm"]
    return clip


class AcepAnalysedBeat(BaseModel):
    beat_times: list[float] = Field(default_factory=list, alias="beatTimes")
    down_beat_times: list[float] = Field(default_factory=list, alias="downBeatTimes")
    length: float = 0
    offset: int = 0
    scales: list[int] = Field(default_factory=list)


class AcepBeatAnalysisStatus(BaseModel):
    state: str = ""
    hash: str | None = None
    size_bytes: int | None = Field(None, alias="sizeBytes")
    mtime_ms: float | None = Field(None, alias="mtimeMs")


class AcepAudioFadeShape(BaseModel):
    offset_x: float = Field(0.0, alias="offsetX")
    offset_y: float = Field(0.0, alias="offsetY")


class AcepAudioFadeEffect(BaseModel):
    length: float = 0.0
    crossfade: bool | None = False
    shape: AcepAudioFadeShape = Field(default_factory=AcepAudioFadeShape)


class AcepAudioPattern(AcepPattern):
    path: str = ""
    gain: float | None = None
    analyzed_beat: AcepAnalysedBeat | None = Field(None, alias="analyzedBeat")
    analyzed_bpm: float | None = Field(None, alias="analyzedBpm")
    beat_analysis_status: AcepBeatAnalysisStatus | None = Field(None, alias="beatAnalysisStatus")
    is_streaming: bool | None = Field(None, alias="isStreaming")
    time_unit: str | None = Field("sec", alias="timeUnit")
    fade_in: AcepAudioFadeEffect | None = Field(None, alias="fadeIn")
    fade_out: AcepAudioFadeEffect | None = Field(None, alias="fadeOut")
    validate_path = field_validator("path", mode="before")(audio_path_validator)

    @model_serializer(mode="wrap")
    def serialize_model(self, handler: Any, info: SerializationInfo) -> Any:
        result: dict[str, Any] = handler(self)
        if not _is_acep3_context(info):
            return result
        return {
            "base": self._clip_base("sec"),
            "path": self.path,
            "gain": self.gain if self.gain is not None else 0.0,
            "reversed": False,
            "pitch": 0.0,
            "formant": 0.0,
            "warp": None,
            "beatGrid": {
                "offset": 0.0,
                "length": 0.0,
                "beats": f64_cbor_tag([]),
                "downbeats": f64_cbor_tag([]),
                "adoptIfWholeSource": False,
            },
            "beatAnalysis": None,
            "analyzedBpm": self.analyzed_bpm,
            "analyzedBpmCleared": False,
        }


class AcepVocalPattern(AcepPattern):
    language: AcepLyricsLanguage = AcepLyricsLanguage.CHINESE
    extend_lyrics: str = Field("", alias="extendLyrics")
    notes: list[AcepNote] = Field(default_factory=list)
    time_unit: str | None = Field("tick", alias="timeUnit")
    parameters: AcepParams = Field(default_factory=AcepParams)
    fade_in: dict[str, Any] | None = Field(None, alias="fadeIn")
    fade_out: dict[str, Any] | None = Field(None, alias="fadeOut")
    vocal_controls: dict[str, Any] | None = Field(None, alias="vocalControls")

    @model_serializer(mode="wrap")
    def serialize_model(self, handler: Any, info: SerializationInfo) -> Any:
        result: dict[str, Any] = handler(self)
        if not _is_acep3_context(info):
            return result
        notes = [
            {
                "id": note.uuid or uuid_str(),
                "pos": note.pos,
                "dur": note.dur,
                "pitch": note.pitch,
                "lyric": note.lyric,
                "language": note.language.value,
                "syllable": note.syllable or None,
                "frozenDefaultSyllable": note.freezed_default_syllable,
                "headConsonants": note.head_consonants or [],
                "tailConsonants": note.tail_consonants or [],
                "phonemeTimings": [],
                "vibrato": note.vibrato.model_dump(mode="python", by_alias=True)
                if note.vibrato
                else None,
                "breath": float(note.br_len or 0.0),
            }
            for note in self.notes
        ]
        return {
            "base": self._clip_base("tick"),
            "notes": notes,
            "parameters": self.parameters.model_dump(
                mode="python", by_alias=True, context={"acep3": True}
            ),
            "vocalControls": self.vocal_controls or {},
        }


class AcepInstrumentPattern(AcepPattern):
    notes: list[AcepNote] = Field(default_factory=list)
    time_unit: str | None = Field("tick", alias="timeUnit")
    fade_in: AcepAudioFadeEffect | None = Field(None, alias="fadeIn")
    fade_out: AcepAudioFadeEffect | None = Field(None, alias="fadeOut")
    notation_controls: dict[str, Any] | None = Field(None, alias="notationControls")


class AcepSoundSourceMetadata(BaseModel):
    group: str = ""
    source_id: int | None = Field(-1, alias="id")
    name: str = ""
    state: str = "Unmixed"


class AcepEnsembleConfig(BaseModel):
    enabled: bool = False
    offset: float = 0.08
    spread: float = 3.0


class AcepTrackProperties(AcepEffectTrackBase):
    name: str = ""
    color: str = "#91bcdc"
    pan: float = Field(0.0, le=10.0, ge=-10.0)
    mute: bool = False
    solo: bool = False
    record: bool = False
    channel: int | None = 0
    listen: bool | None = False
    uuid: str | None = None
    extra_info: dict[str, Any] = Field(default_factory=dict, alias="extraInfo")
    built_in_fx: dict[str, Any] = Field(default_factory=dict, alias="builtInFx")
    input_source: dict[str, Any] | None = Field(None, alias="inputSource")

    @model_validator(mode="before")
    @classmethod
    def migrate_v3_track(cls, data: Any) -> Any:
        if isinstance(data, dict) and isinstance(data.get("base"), dict):
            data = dict(data)
            base = data.pop("base")
            for src, dst in (
                ("name", "name"),
                ("color", "color"),
                ("gain", "gain"),
                ("pan", "pan"),
                ("mute", "mute"),
                ("solo", "solo"),
                ("listen", "listen"),
            ):
                if base.get(src) is not None and dst not in data:
                    data[dst] = base[src]
            if "id" in base and "uuid" not in data:
                data["uuid"] = base["id"]
            if "clips" in data and "patterns" not in data:
                data["patterns"] = [_migrate_v3_clip(c) for c in data.pop("clips")]
            elif "clips" in data:
                data.pop("clips")
            if "inputChannel" in data and "inputChannelIndex" not in data:
                data["inputChannelIndex"] = data.pop("inputChannel")
            elif "inputChannel" in data:
                data.pop("inputChannel")
            if "ensemble" in data and "ensembleConfig" not in data:
                data["ensembleConfig"] = data.pop("ensemble")
            elif "ensemble" in data:
                data.pop("ensemble")
            if isinstance(data.get("noteBase"), dict):
                note_base = data.pop("noteBase")
                if "soundSource" in note_base and "soundSourceMetadata" not in data:
                    data["soundSourceMetadata"] = note_base["soundSource"]
        return data

    def _track_base(
        self, row: int, region: str = "arrangement", color: str | None = None
    ) -> dict[str, Any]:
        return {
            "id": self.uuid or uuid_str(),
            "name": self.name,
            "color": color if color is not None else self.color,
            "region": region,
            "row": row,
            "parentGroup": None,
            "height": None,
            "gain": self.gain,
            "pan": self.pan,
            "mute": self.mute,
            "solo": self.solo,
            "armed": False,
            "listen": bool(self.listen),
            "fxChain": [],
            "automation": {"lanes": [], "hungRows": []},
        }

    @model_serializer(mode="wrap")
    def serialize_model(self, handler: Any, info: SerializationInfo) -> Any:
        result: dict[str, Any] = handler(self)
        if not _is_acep3_context(info):
            return result
        ctx: dict[str, Any] = info.context
        row = ctx.get("row", 0)
        if isinstance(self, AcepAudioTrack):
            return {
                "type": self.type_,
                "base": self._track_base(row),
                "inputChannel": self.input_channel_index,
                "clips": [
                    p.model_dump(mode="python", by_alias=True, context={"acep3": True})
                    for p in self.patterns
                ],
            }
        if isinstance(self, AcepVocalTrack):
            singers = []
            for s in self.singers:
                sd = s.model_dump(mode="python", by_alias=True)
                singer = sd.get("singer", {})
                singers.append(
                    {
                        "singer": {
                            "id": singer.get("id", DEFAULT_SINGER_ID),
                            "group": singer.get("group") or "",
                            "name": singer.get("name", DEFAULT_SINGER),
                            "head": singer.get("head"),
                            "router": singer.get("router")
                            if singer.get("router") is not None
                            else 1,
                            "state": singer.get("state", "Unmixed"),
                            "composition": [
                                {
                                    "code": c.get("code", DEFAULT_SEED),
                                    "timbre": c.get("timbre", 1.0),
                                    "style": c.get("style", 1.0),
                                    "lock": c.get("lock", True),
                                }
                                for c in singer.get("composition", [])
                            ],
                        },
                        "gain": s.gain,
                        "mute": s.mute,
                        "randomSeed": s.random_seed,
                    }
                )
            room_effect = self.room_effect or {
                "enabled": False,
                "type": "Studio Room",
                "x": 0.0,
                "y": 0.0,
            }
            if "type" not in room_effect:
                room_effect = {
                    **room_effect,
                    "type": "Studio Room",
                    "x": room_effect.get("x", 0.0),
                    "y": room_effect.get("y", 0.0),
                }
            choir = (
                self.choir_config
                if self.choir_config.get("enabled") is not None
                else {"enabled": False, "offset": 0.08, "spread": 3.0}
            )
            if "offset" not in choir or "spread" not in choir:
                choir = {"enabled": False, "offset": 0.08, "spread": 3.0}
            return {
                "type": self.type_,
                "base": self._track_base(row),
                "noteBase": {
                    "midiInput": {"type": "all", "device": None, "channel": None},
                    "soundSource": self.sound_source_metadata
                    or {
                        "group": "",
                        "id": None,
                        "name": "",
                        "state": "unmixed",
                        "unisonPreset": False,
                    },
                    "sourceCard": {"collapsed": False, "sideAreaOpen": False},
                },
                "singers": singers,
                "choir": choir,
                "roomEffect": room_effect,
                "language": self.language.value,
                "recordMode": self.record_mode or "monophonic",
                "clips": [
                    p.model_dump(mode="python", by_alias=True, context={"acep3": True})
                    for p in self.patterns
                ],
            }
        if isinstance(self, AcepChordTrack):
            return {
                "type": self.type_,
                "base": self._track_base(0, region="chord", color=self.color or "#91bcdc"),
                "clips": [
                    p.model_dump(mode="python", by_alias=True, context={"acep3": True})
                    for p in self.patterns
                ],
            }
        return result


class AcepEmptyTrack(AcepTrackProperties, BaseModel):
    type_: Literal["empty"] = Field(default="empty", alias="type")


class AcepAudioTrack(AcepTrackProperties, BaseModel):
    type_: Literal["audio"] = Field(default="audio", alias="type")
    patterns: list[AcepAudioPattern] = Field(default_factory=list)
    input_channel_index: int | None = Field(None, alias="inputChannelIndex")


class AcepInstrumentTrack(AcepTrackProperties, BaseModel):
    type_: Literal["instrument"] = Field(default="instrument", alias="type")
    patterns: list[AcepInstrumentPattern] = Field(default_factory=list)
    instruments: list[dict[str, Any]] = Field(default_factory=list)
    ensemble_info: dict[str, Any] = Field(default_factory=dict, alias="ensembleInfo")
    articulation: str | None = None
    ensemble_config: AcepEnsembleConfig | None = Field(None, alias="ensembleConfig")
    sound_source_metadata: AcepSoundSourceMetadata | None = Field(None, alias="soundSourceMetadata")


class AcepGenericMidiTrack(AcepTrackProperties, BaseModel):
    type_: Literal["genericMidi"] = Field(default="genericMidi", alias="type")
    patterns: list[AcepInstrumentPattern] = Field(default_factory=list)
    sound_source_metadata: AcepSoundSourceMetadata | None = Field(None, alias="soundSourceMetadata")


class AcepSeedComposition(BaseModel):
    code: int = DEFAULT_SEED
    lock: bool = True
    style: float = 1.0
    timbre: float = 1.0


class AcepCustomSinger(BaseModel):
    composition: list[AcepSeedComposition] = Field(default_factory=list)
    state: str = "Unmixed"
    name: str = DEFAULT_SINGER
    singer_id: int | None = Field(DEFAULT_SINGER_ID, alias="id")
    head: int | None = -1
    router: int | None = 1
    group: str | None = ""


class AcepSingerConfig(BaseModel):
    singer: AcepCustomSinger = Field(default_factory=AcepCustomSinger)
    gain: float = 0.0
    mute: bool = False
    random_seed: int = Field(0, alias="randomSeed")


class AcepVocalTrack(AcepTrackProperties, BaseModel):
    type_: Literal["sing"] = Field(default="sing", alias="type")
    singer: int | AcepCustomSinger | None = None
    language: AcepLyricsLanguage = AcepLyricsLanguage.CHINESE
    patterns: list[AcepVocalPattern] = Field(default_factory=list)
    choir_info: dict[str, Any] = Field(default_factory=dict, alias="choirInfo")
    choir_config: dict[str, Any] = Field(default_factory=dict, alias="choirConfig")
    room_effect: dict[str, Any] | None = Field(None, alias="roomEffect")
    singers: list[AcepSingerConfig] = Field(default_factory=list)
    record_mode: str | None = Field(None, alias="recordMode")
    sound_source_metadata: dict[str, Any] | None = Field(None, alias="soundSourceMetadata")

    @model_validator(mode="after")
    def migrate_singer_attr(self) -> Self:
        if self.singer is not None:
            if isinstance(self.singer, int):
                self.singers.append(
                    AcepSingerConfig(singer=AcepCustomSinger(singer_id=self.singer))
                )
            else:
                self.singers.append(AcepSingerConfig(singer=self.singer))
        return self

    def __len__(self) -> int:
        if not len(self.patterns):
            return 0
        last_pattern = self.patterns[-1]
        return int(last_pattern.pos + last_pattern.clip_dur - last_pattern.clip_pos)


class AcepChord(BaseModel):
    addeds: list[Literal["7", "j7", "b9", "9", "#9", "11", "#11", "b13", "13"]] = Field(
        default_factory=list
    )
    bass: int
    dur: int = 0
    root: int = -1
    type_: Literal["", "maj", "min", "dim", "sus2", "sus4", "aug"] = Field(default="", alias="type")


class AcepChordPattern(AcepPattern):
    chords: list[AcepChord] = Field(default_factory=list)
    time_unit: str | None = Field("tick", alias="timeUnit")

    @model_serializer(mode="wrap")
    def serialize_model(self, handler: Any, info: SerializationInfo) -> Any:
        result: dict[str, Any] = handler(self)
        if not _is_acep3_context(info):
            return result
        chords = []
        for chord in self.chords:
            cd = chord.model_dump(mode="python", by_alias=True)
            cd["id"] = uuid_str()
            chords.append(cd)
        return {"base": self._clip_base("tick"), "chords": chords}


class AcepChordTrack(AcepTrackProperties, BaseModel):
    type_: Literal["chord"] = Field(default="chord", alias="type")
    patterns: list[AcepChordPattern] = Field(default_factory=list)


class AcepClipTimeRange(BaseModel):
    pos: float = 0.0
    dur: float = 0.0
    clip_pos: float = Field(0.0, alias="clipPos")
    clip_dur: float = Field(0.0, alias="clipDur")


class AcepClipFade(BaseModel):
    length: float = 0.0
    shape_x: float = Field(0.0, alias="shapeX")
    shape_y: float = Field(0.0, alias="shapeY")
    crossfade: bool | None = False


class AcepClipBase(BaseModel):
    id: str = ""
    name: str = ""
    color: str | None = None
    enabled: bool = True
    ticks: AcepClipTimeRange | None = None
    seconds: AcepClipTimeRange | None = None
    fade_in: AcepClipFade | None = Field(None, alias="fadeIn")
    fade_out: AcepClipFade | None = Field(None, alias="fadeOut")


class AcepCanvasTrackProperties(BaseModel):
    id: str = ""
    name: str = ""
    color: str | None = None
    region: str = "arrangement"
    row: int = 0
    parent_group: str | None = Field(None, alias="parentGroup")
    height: float | None = None
    gain: float = 0.0
    pan: float = 0.0
    mute: bool = False
    solo: bool = False
    armed: bool = False
    listen: bool = False
    fx_chain: list[dict[str, Any]] = Field(default_factory=list, alias="fxChain")
    automation: dict[str, Any] = Field(default_factory=dict)


class AcepGroupTrack(BaseModel):
    type_: Literal["group"] = Field(default="group", alias="type")
    base: AcepCanvasTrackProperties = Field(default_factory=AcepCanvasTrackProperties)
    row_count: int = Field(0, alias="rowCount")
    folded: bool = False
    empty_row_heights: dict[str, float] = Field(default_factory=dict, alias="emptyRowHeights")


class AcepVideoClip(BaseModel):
    base: AcepClipBase = Field(default_factory=AcepClipBase)
    path: str = ""
    library_asset: dict[str, Any] | None = Field(None, alias="libraryAsset")
    gain: float | None = None
    detached: bool = False
    validate_path = field_validator("path", mode="before")(audio_path_validator)


class AcepVideoTrack(BaseModel):
    type_: Literal["video"] = Field(default="video", alias="type")
    base: AcepCanvasTrackProperties = Field(default_factory=AcepCanvasTrackProperties)
    clips: list[AcepVideoClip] = Field(default_factory=list)


class AcepMarkerClip(BaseModel):
    base: AcepClipBase = Field(default_factory=AcepClipBase)


class AcepMarkerTrack(BaseModel):
    type_: Literal["marker"] = Field(default="marker", alias="type")
    base: AcepCanvasTrackProperties = Field(default_factory=AcepCanvasTrackProperties)
    protected: bool = False
    protected_role: str | None = Field(None, alias="protectedRole")
    clips: list[AcepMarkerClip] = Field(default_factory=list)


class AcepMasterTrack(BaseModel):
    type_: Literal["master"] = Field(default="master", alias="type")
    base: AcepCanvasTrackProperties = Field(default_factory=AcepCanvasTrackProperties)


AcepTrack = Annotated[
    AcepAudioTrack
    | AcepEmptyTrack
    | AcepVocalTrack
    | AcepChordTrack
    | AcepInstrumentTrack
    | AcepGenericMidiTrack
    | AcepGroupTrack
    | AcepVideoTrack
    | AcepMarkerTrack
    | AcepMasterTrack,
    Field(discriminator="type_"),
]


class AcepTimeSignature(BaseModel):
    bar_pos: int = Field(0, alias="barPos")
    numerator: int = 4
    denominator: int = 4


class AcepLoop(BaseModel):
    active: bool = False
    end: int = 0
    start: int = 0
    valid: bool = False


class AcepProject(BaseModel):
    beats_per_bar: int = Field(4, alias="beatsPerBar")
    chors_track: dict[str, Any] | None = Field(None, alias="chordTrack")
    color_index: int = Field(0, alias="colorIndex")
    pattern_individual_color_index: int | None = Field(0, alias="patternIndividualColorIndex")
    debug_info: dict[str, Any] = Field(default_factory=dict, alias="debugInfo")
    duration: int = 0
    extra_info: dict[str, Any] = Field(default_factory=dict, alias="extraInfo")
    master: AcepMaster = Field(default_factory=AcepMaster)
    piano_cells: int = Field(2147483646, alias="pianoCells")
    tempo_brush_on: bool | None = Field(False, alias="tempoBrushOn")
    tempos: list[AcepTempo] = Field(default_factory=list)
    max_bpm: float | None = Field(None, alias="maxBpm")
    min_bpm: float | None = Field(None, alias="minBpm")
    track_cells: int = Field(2147483646, alias="trackCells")
    tracks: list[AcepTrack] = Field(default_factory=list)
    loop: bool | AcepLoop | None = False
    loop_start: int | None = Field(0, alias="loopStart")
    loop_end: int | None = Field(7680, alias="loopEnd")
    version: int = 9
    version_revision: int | None = Field(0, alias="versionRevision")
    merged_pattern_index: int = Field(0, alias="mergedPatternIndex")
    record_pattern_index: int = Field(0, alias="recordPatternIndex")
    singer_library_id: str | None = "1200593006"
    time_signatures: list[AcepTimeSignature] = Field(default_factory=list, alias="timeSignatures")
    track_control_panel_w: int | None = Field(0, alias="trackControlPanelW")
    svc_results: list[dict[str, Any]] = Field(default_factory=list, alias="svcResults")
    piano_display_config: dict[str, Any] | None = Field(None, alias="pianoDisplayConfig")
    tempo_track_height: int | None = Field(0, alias="tempoTrackHeight")
    video_track: dict[str, Any] | None = Field(None, alias="videoTrack")
    video_tracks: list[dict[str, Any]] = Field(default_factory=list, alias="videoTracks")
    marker_tracks: list[dict[str, Any]] = Field(default_factory=list, alias="markerTracks")
    vocal_control_route: int | None = Field(None, alias="vocalControlRoute")
    canvas: dict[str, Any] | None = None

    @model_serializer(mode="wrap")
    def serialize_model(self, handler: Any, info: SerializationInfo) -> Any:
        result: dict[str, Any] = handler(self)
        if not _is_acep3_context(info):
            return result
        tempos = [
            {"position": float(t.position), "bpm": t.bpm, "bend": float(t.bend or 0.0)}
            for t in self.tempos
        ] or [{"position": 0.0, "bpm": 120.0, "bend": 0.0}]
        section = {
            "canvas": self.canvas
            or {"adaptive": True, "frameRate": 30.0, "height": 480, "width": 1400},
            "clipColorIndex": self.color_index,
            "duration": int(self.duration),
            "loop": {
                "active": self.loop.active if isinstance(self.loop, AcepLoop) else bool(self.loop),
                "end": self.loop.end
                if isinstance(self.loop, AcepLoop)
                else (self.loop_end or 7680),
                "start": self.loop.start
                if isinstance(self.loop, AcepLoop)
                else (self.loop_start or 0),
                "valid": self.loop.valid if isinstance(self.loop, AcepLoop) else False,
            },
            "mergedClipIndex": self.merged_pattern_index,
            "mvLibraryLkg": [],
            "recordedClipIndex": self.record_pattern_index,
            "singerLibraryId": self.singer_library_id or "1200593006",
            "tempos": tempos,
            "timeSignatures": [
                {"barPos": ts.bar_pos, "numerator": ts.numerator, "denominator": ts.denominator}
                for ts in self.time_signatures
            ]
            or [{"barPos": 0, "numerator": 4, "denominator": 4}],
            "trackColorIndex": self.color_index,
            "trackPaletteStart": 0,
            "vocalControlRoute": self.vocal_control_route
            if self.vocal_control_route is not None
            else 2,
            "view": {
                "arrangementGrid": {
                    "density": 0,
                    "fixed": 1,
                    "mode": 0,
                    "snap": True,
                    "triplet": False,
                },
                "arrangementZoom": 1.0,
                "bottomRegion": {"editorOpen": False, "expanded": False, "view": "editor"},
                "clipEditorGrid": {
                    "density": 0,
                    "fixed": 1,
                    "mode": 0,
                    "snap": True,
                    "triplet": False,
                },
                "emptyRowHeights": {},
                "pianoDisplay": {
                    "fold": False,
                    "isOn": False,
                    "keySignature": "C",
                    "keySnap": False,
                    "mode": "scale",
                    "scale": "Major",
                },
                "tempoLane": {
                    "brushOn": bool(self.tempo_brush_on),
                    "height": float(self.tempo_track_height or 120),
                    "maxBpm": self.max_bpm or 180.0,
                    "minBpm": self.min_bpm or 60.0,
                },
                "timeSignatureLane": {"height": 48.0},
            },
        }

        arrangement_tracks = [
            t for t in self.tracks if isinstance(t, (AcepVocalTrack, AcepAudioTrack))
        ]
        serialized_tracks = [
            t.model_dump(mode="python", by_alias=True, context={"acep3": True, "row": row})
            for row, t in enumerate(arrangement_tracks)
        ]
        chord_tracks = [
            t.model_dump(mode="python", by_alias=True, context={"acep3": True, "row": 0})
            for t in self.tracks
            if isinstance(t, AcepChordTrack)
        ]
        section["tracks"] = [*serialized_tracks, *chord_tracks]
        return section

    @model_validator(mode="before")
    @classmethod
    def migrate_v3_project(cls, data: Any) -> Any:
        if isinstance(data, dict) and "trackPaletteStart" in data and "colorIndex" not in data:
            data = dict(data)
            data["colorIndex"] = data.get("trackColorIndex", 0)
            data["mergedPatternIndex"] = data.get("mergedClipIndex", 0)
            data["recordPatternIndex"] = data.get("recordedClipIndex", 0)
            for t in data.get("tracks") or []:
                if (
                    isinstance(t, dict)
                    and t.get("type") == "master"
                    and isinstance(t.get("base"), dict)
                ):
                    data["master"] = {"gain": t["base"].get("gain", 0.0)}
                    break
            if isinstance(data.get("view"), dict):
                lane = data["view"].get("tempoLane", {})
                if isinstance(lane, dict):
                    data["tempoBrushOn"] = lane.get("brushOn", False)
                    data["maxBpm"] = lane.get("maxBpm")
                    data["minBpm"] = lane.get("minBpm")
                    data["tempoTrackHeight"] = lane.get("height")
        return data

    @model_validator(mode="after")
    def migrate_time_signatures(self) -> Self:
        if not self.time_signatures:
            self.time_signatures.append(
                AcepTimeSignature(
                    bar_pos=0,
                    numerator=self.beats_per_bar,
                    denominator=4,
                )
            )
        if self.video_track is not None:
            self.video_tracks.append(self.video_track)
            self.video_track = None
        return self
