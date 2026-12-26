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
    ValidationInfo,
    field_serializer,
    field_validator,
    model_validator,
)

from libresvip.core.time_interval import RangeInterval
from libresvip.model.base import BaseModel
from libresvip.model.point import PointList
from libresvip.utils.audio import audio_path_validator
from libresvip.utils.music_math import HermiteInterpolator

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


class AcepVocalPattern(AcepPattern):
    language: AcepLyricsLanguage = AcepLyricsLanguage.CHINESE
    extend_lyrics: str = Field("", alias="extendLyrics")
    notes: list[AcepNote] = Field(default_factory=list)
    time_unit: str | None = Field("tick", alias="timeUnit")
    parameters: AcepParams = Field(default_factory=AcepParams)
    fade_in: dict[str, Any] | None = Field(None, alias="fadeIn")
    fade_out: dict[str, Any] | None = Field(None, alias="fadeOut")
    vocal_controls: dict[str, Any] | None = Field(None, alias="vocalControls")


class AcepInstrumentPattern(AcepPattern):
    notes: list[AcepNote] = Field(default_factory=list)
    time_unit: str | None = Field("tick", alias="timeUnit")
    fade_in: AcepAudioFadeEffect | None = Field(None, alias="fadeIn")
    fade_out: AcepAudioFadeEffect | None = Field(None, alias="fadeOut")
    notation_controls: dict[str, Any] | None = Field(None, alias="notationControls")


class AcepSoundSourceMetadata(BaseModel):
    group: str = ""
    source_id: int = Field(-1, alias="id")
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


class AcepChordTrack(AcepTrackProperties, BaseModel):
    type_: Literal["chord"] = Field(default="chord", alias="type")
    patterns: list[AcepChordPattern] = Field(default_factory=list)


AcepTrack = Annotated[
    AcepAudioTrack
    | AcepEmptyTrack
    | AcepVocalTrack
    | AcepChordTrack
    | AcepInstrumentTrack
    | AcepGenericMidiTrack,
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
