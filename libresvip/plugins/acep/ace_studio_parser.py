import dataclasses
import math
import operator
import re
from collections.abc import Callable

from libresvip.core.lyric_phoneme.chinese import get_pinyin_series
from libresvip.core.tick_counter import shift_tempo_list
from libresvip.core.time_interval import RangeInterval
from libresvip.core.time_sync import TimeSynchronizer
from libresvip.core.warning_types import show_warning
from libresvip.model.base import (
    InstrumentalTrack,
    Note,
    ParamCurve,
    Params,
    Phones,
    Project,
    SingingTrack,
    SongTempo,
    TimeSignature,
    Track,
)
from libresvip.model.point import Point
from libresvip.utils.music_math import clamp

from .base_pitch_curve import BasePitchCurve
from .enums import AcepLyricsLanguage
from .model import (
    AcepAudioTrack,
    AcepNote,
    AcepParamCurveList,
    AcepParams,
    AcepProject,
    AcepTempo,
    AcepTimeSignature,
    AcepTrack,
    AcepVocalTrack,
)
from .options import InputOptions, NormalizationMethod
from .singers import id2singer

ACEP_LATIN_SPAN_RE = re.compile(r"#(\d+)$")


@dataclasses.dataclass
class AceParser:
    options: InputOptions
    content_version: int = dataclasses.field(init=False)
    synchronizer: TimeSynchronizer = dataclasses.field(init=False)
    first_bar_ticks: int = dataclasses.field(init=False)

    def parse_project(self, ace_project: AcepProject) -> Project:
        project = Project()
        self.content_version = ace_project.version
        project.time_signature_list = self.parse_time_signatures(ace_project.time_signatures)
        self.first_bar_ticks = int(project.time_signature_list[0].bar_length())
        project.song_tempo_list = shift_tempo_list(
            self.parse_tempos(ace_project.tempos),
            self.first_bar_ticks,
        )
        self.synchronizer = TimeSynchronizer(project.song_tempo_list)
        for ace_track in ace_project.tracks:
            if hasattr(ace_track, "gain"):
                ace_track.gain += ace_project.master.gain
        for ace_track in ace_project.tracks:
            if (track := self.parse_track(ace_track)) is not None:
                project.track_list.append(track)
        return project

    @staticmethod
    def parse_time_signatures(ace_time_sigs: list[AcepTimeSignature]) -> list[TimeSignature]:
        return [
            TimeSignature(
                bar_index=ace_time_sig.bar_pos,
                numerator=ace_time_sig.numerator,
                denominator=ace_time_sig.denominator,
            )
            for ace_time_sig in ace_time_sigs
        ]

    @staticmethod
    def parse_tempos(ace_tempos: list[AcepTempo]) -> list[SongTempo]:
        return [
            SongTempo(position=ace_tempo.position, bpm=ace_tempo.bpm) for ace_tempo in ace_tempos
        ]

    def parse_track(self, ace_track: AcepTrack) -> Track | None:
        if (
            self.options.import_instrumental_track
            and isinstance(ace_track, AcepAudioTrack)
            and len(ace_track.patterns)
        ):
            track = InstrumentalTrack(
                audio_file_path=ace_track.patterns[0].path,
                offset=int(
                    ace_track.patterns[0].pos
                    if self.content_version < 7
                    else self.synchronizer.get_actual_ticks_from_secs(ace_track.patterns[0].pos)
                ),
            )
        elif isinstance(ace_track, AcepVocalTrack):
            singer_id = ace_track.singers[0].singer.singer_id if ace_track.singers else None
            track = SingingTrack(ai_singer_name=(id2singer.get(singer_id, None) or ""))
            ace_note_list = []
            ace_params = AcepParams()
            for pattern in sorted(ace_track.patterns, key=operator.attrgetter("clip_pos")):
                if pattern.enabled is False:
                    continue
                pattern_pos = int(pattern.pos)
                clip_pos = int(pattern.clip_pos)
                clip_end = int(pattern.clip_pos + pattern.clip_dur)
                ace_notes = []
                for note in pattern.notes:
                    note_start = note.pos
                    note_end = note.pos + note.dur
                    clipped_start = max(note_start, clip_pos)
                    clipped_end = min(note_end, clip_end)
                    if clipped_start >= clipped_end:
                        continue
                    visible_pos = clipped_start + pattern_pos
                    if visible_pos < 0:
                        clipped_start -= visible_pos
                        visible_pos = 0
                        if clipped_start >= clipped_end:
                            continue
                    ace_notes.append(
                        note.model_copy(
                            deep=True,
                            update={
                                "pos": visible_pos,
                                "dur": clipped_end - clipped_start,
                            },
                        )
                    )
                if not ace_notes:
                    continue
                prev_ace_note = None
                for ace_note in ace_notes:
                    if (
                        prev_ace_note is not None
                        and prev_ace_note.pos + prev_ace_note.dur > ace_note.pos
                    ):
                        prev_ace_note.dur = ace_note.pos - prev_ace_note.pos
                    prev_ace_note = ace_note
                ace_note_list.extend(ace_notes)

                def merge_curves(src: AcepParamCurveList, dst: AcepParamCurveList) -> None:
                    for ace_curve in src.root:
                        curve_start = ace_curve.offset
                        curve_end = ace_curve.offset + len(ace_curve.values)
                        clipped_start = max(curve_start, clip_pos)
                        clipped_end = min(curve_end, clip_end)
                        if clipped_start >= clipped_end:
                            continue
                        dst_offset = clipped_start + pattern_pos
                        if dst_offset < -self.first_bar_ticks:
                            clipped_start += -self.first_bar_ticks - dst_offset
                            dst_offset = -self.first_bar_ticks
                        if clipped_start >= clipped_end:
                            continue
                        start_index = clipped_start - curve_start
                        end_index = clipped_end - curve_start
                        dst.root.append(
                            ace_curve.model_copy(
                                deep=True,
                                update={
                                    "offset": dst_offset,
                                    "values": ace_curve.values[start_index:end_index],
                                },
                            )
                        )

                pitch_curves = self.apply_vuv_mask(
                    pattern.parameters.pitch_delta,
                    pattern.parameters.vuv,
                    clip_pos,
                    clip_end,
                )
                merge_curves(pitch_curves, ace_params.pitch_delta)
                merge_curves(pattern.parameters.breathiness, ace_params.breathiness)
                merge_curves(pattern.parameters.gender, ace_params.gender)
                merge_curves(pattern.parameters.energy, ace_params.energy)
                merge_curves(pattern.parameters.tension, ace_params.tension)
                if self.options.breath_normalization.enabled:
                    merge_curves(
                        pattern.parameters.real_breathiness,
                        ace_params.real_breathiness,
                    )
                if self.options.tension_normalization.enabled:
                    merge_curves(
                        pattern.parameters.real_tension,
                        ace_params.real_tension,
                    )
                if self.options.energy_normalization.enabled:
                    merge_curves(pattern.parameters.real_energy, ace_params.real_energy)
            ace_note_list.sort(key=operator.attrgetter("pos"))
            ace_params.pitch_delta.root.sort(key=operator.attrgetter("offset"))
            ace_params.breathiness.root.sort(key=operator.attrgetter("offset"))
            ace_params.gender.root.sort(key=operator.attrgetter("offset"))
            ace_params.energy.root.sort(key=operator.attrgetter("offset"))
            ace_params.tension.root.sort(key=operator.attrgetter("offset"))
            if self.options.breath_normalization.enabled:
                ace_params.real_breathiness.root.sort(key=operator.attrgetter("offset"))
            if self.options.tension_normalization.enabled:
                ace_params.real_tension.root.sort(key=operator.attrgetter("offset"))
            if self.options.energy_normalization.enabled:
                ace_params.real_energy.root.sort(key=operator.attrgetter("offset"))
            track.note_list = [self.parse_note(ace_note) for ace_note in ace_note_list]
            track.edited_params = self.parse_params(ace_params, ace_note_list)
        else:
            return None
        track.title = ace_track.name
        track.mute = ace_track.mute
        track.solo = ace_track.solo
        track.volume = 10 ** (ace_track.gain / 20)
        return track

    def parse_note(self, ace_note: AcepNote) -> Note:
        if (
            not self.options.keep_all_pronunciation
            and ace_note.language == AcepLyricsLanguage.CHINESE
        ):
            pronunciation = next(iter(get_pinyin_series(ace_note.lyric)), None)
        else:
            pronunciation = None
        note = Note(
            key_number=ace_note.pitch,
            start_pos=ace_note.pos,
            length=ace_note.dur,
            lyric=ace_note.lyric,
        )
        if (
            ace_note.language
            in [
                AcepLyricsLanguage.ENGLISH,
                AcepLyricsLanguage.SPANISH,
                AcepLyricsLanguage.PORTUGUESE,
                AcepLyricsLanguage.FRENCH,
                AcepLyricsLanguage.ITALIAN,
            ]
            and (latin_span := ACEP_LATIN_SPAN_RE.search(note.lyric)) is not None
        ):
            span_index = int(latin_span.group(1))
            note.lyric = ACEP_LATIN_SPAN_RE.sub("", note.lyric) if span_index == 1 else "+"
        if ace_note.syllable and ace_note.syllable != ace_note.freezed_default_syllable:
            note.pronunciation = ace_note.syllable
        elif pronunciation is None or (
            "-" not in ace_note.lyric and ace_note.pronunciation != pronunciation
        ):
            note.pronunciation = ace_note.pronunciation
        if ace_note.br_len > 0:
            note.head_tag = "V"
        if ace_note.head_consonants:
            note.edited_phones = Phones(
                head_length_in_secs=self.synchronizer.get_duration_secs_from_ticks(
                    note.start_pos - int(ace_note.head_consonants[0]),
                    note.start_pos,
                )
                if self.content_version < 7
                else ace_note.head_consonants[0]
            )
        return note

    def parse_params(self, ace_params: AcepParams, ace_note_list: list[AcepNote]) -> Params:
        def linear_transform(
            lower_bound: float, middle_value: float, upper_bound: float
        ) -> Callable[[float], int]:
            return lambda x: round(
                clamp(
                    (x - middle_value) / (upper_bound - middle_value) * 1000
                    if x >= middle_value
                    else (x - middle_value) / (middle_value - lower_bound) * 1000,
                    -1000,
                    1000,
                )
            )

        if self.options.breath_normalization.enabled:
            normalized = ace_params.real_breathiness.exclude(
                lambda x: (
                    x + 1e-3 < self.options.breath_normalization.lower_threshold
                    or x - 1e-3 > self.options.breath_normalization.upper_threshold
                )
            )
            if self.options.breath_normalization.normalize_method == NormalizationMethod.ZSCORE:
                normalized = normalized.z_score_normalize(
                    self.options.breath_normalization.scale,
                    self.options.breath_normalization.bias,
                )
            elif self.options.breath_normalization.normalize_method == NormalizationMethod.MINMAX:
                normalized = normalized.minmax_normalize(
                    self.options.breath_normalization.scale,
                    self.options.breath_normalization.bias,
                )
            else:
                msg = f"Unknown normalization method: {self.options.breath_normalization.normalize_method}"
                show_warning(msg)

            ace_params.breathiness = ace_params.breathiness.plus(
                normalized, 1.0, lambda x: x * 1.5 if x >= 0 else x * 0.8
            )

        if self.options.tension_normalization.enabled:
            normalized = ace_params.real_tension.exclude(
                lambda x: (
                    x + 1e-3 < self.options.tension_normalization.lower_threshold
                    or x - 1e-3 > self.options.tension_normalization.upper_threshold
                )
            )
            if self.options.tension_normalization.normalize_method == NormalizationMethod.ZSCORE:
                normalized = normalized.z_score_normalize(
                    self.options.tension_normalization.scale,
                    self.options.tension_normalization.bias,
                )
            elif self.options.tension_normalization.normalize_method == NormalizationMethod.MINMAX:
                normalized = normalized.minmax_normalize(
                    self.options.tension_normalization.scale,
                    self.options.tension_normalization.bias,
                )
            else:
                msg = f"Unknown normalization method: {self.options.tension_normalization.normalize_method}"
                show_warning(msg)

            ace_params.tension = ace_params.tension.plus(
                normalized, 1.0, lambda x: x * 0.5 if x >= 0 else x * 0.3
            )

        if self.options.energy_normalization.enabled:
            normalized = ace_params.real_energy.exclude(
                lambda x: (
                    x + 1e-3 < self.options.energy_normalization.lower_threshold
                    or x - 1e-3 > self.options.energy_normalization.upper_threshold
                )
            )
            if self.options.energy_normalization.normalize_method == NormalizationMethod.ZSCORE:
                normalized = normalized.z_score_normalize(
                    self.options.energy_normalization.scale,
                    self.options.energy_normalization.bias,
                )
            elif self.options.energy_normalization.normalize_method == NormalizationMethod.MINMAX:
                normalized = normalized.minmax_normalize(
                    self.options.energy_normalization.scale,
                    self.options.energy_normalization.bias,
                )
            else:
                msg = f"Unknown normalization method: {self.options.energy_normalization.normalize_method}"
                show_warning(msg)

            ace_params.energy = ace_params.energy.plus(normalized, 1.0, lambda x: x)

        parameters = Params()
        if self.options.import_pitch:
            parameters.pitch = self.parse_pitch_curve(ace_params.pitch_delta, ace_note_list)
        if self.options.import_breath:
            parameters.breath = self.parse_param_curve(
                ace_params.breathiness, linear_transform(0.2, 1, 2.5)
            )
        if self.options.import_gender:
            parameters.gender = self.parse_param_curve(
                ace_params.gender, linear_transform(-1, 0, 1)
            )
        if self.options.import_tension and self.options.import_energy:
            transform = linear_transform(0, 1, 2)
            parameters.volume = self.parse_param_curve(
                ace_params.energy,
                lambda x: round(self.options.energy_coefficient * transform(x)),
            )
            remaining_energy = ace_params.energy.model_copy(
                deep=True,
                update={
                    "root": [
                        part.model_copy(
                            deep=True,
                            update={
                                "values": [
                                    (value - 1) * (1 - self.options.energy_coefficient) + 1
                                    for value in part.values
                                ]
                            },
                        )
                        for part in ace_params.energy.root
                    ]
                },
            )
            energy_plus_tension = remaining_energy.plus(
                ace_params.tension,
                1.0,
                lambda x: (x - 1) * 0.5 if x >= 1 else (x - 1) * 0.3,
            )
            parameters.strength = self.parse_param_curve(
                energy_plus_tension,
                lambda x: round(self.options.energy_coefficient * transform(x)),
            )
        elif self.options.import_tension:
            parameters.strength = self.parse_param_curve(
                ace_params.tension, linear_transform(0.7, 1, 1.5)
            )
        elif self.options.import_energy:
            transform = linear_transform(0, 1, 2)
            parameters.volume = self.parse_param_curve(
                ace_params.energy,
                lambda x: round(self.options.energy_coefficient * transform(x)),
            )
            parameters.strength = self.parse_param_curve(
                ace_params.energy,
                lambda x: round((1 - self.options.energy_coefficient) * transform(x)),
            )
        return parameters

    @staticmethod
    def apply_vuv_mask(
        pitch_delta: AcepParamCurveList,
        vuv: AcepParamCurveList | None,
        clip_pos: int,
        clip_end: int,
    ) -> AcepParamCurveList:
        if vuv is None or not vuv.root or not pitch_delta.root:
            return pitch_delta
        unvoiced_ranges: list[tuple[int, int]] = []
        for vrow in vuv.root:
            pos = vrow.offset
            for value in vrow.values:
                if value is not None and not math.isnan(value) and value < 0.5:
                    unvoiced_ranges.append((pos, pos + 1))
                pos += 1
        if not unvoiced_ranges:
            return pitch_delta
        unvoiced = RangeInterval(unvoiced_ranges)
        masked = AcepParamCurveList()
        for ace_curve in pitch_delta.root:
            curve_start = ace_curve.offset
            values = list(ace_curve.values)
            for start, end in unvoiced.sub_ranges():
                a = max(curve_start, max(clip_pos, start))
                b = min(curve_start + len(values), min(clip_end, end))
                for tick in range(a, b):
                    values[tick - curve_start] = None
            masked.root.append(ace_curve.model_copy(deep=True, update={"values": values}))
        return masked

    def parse_pitch_curve(
        self, ace_curves: AcepParamCurveList, ace_note_list: list[AcepNote]
    ) -> ParamCurve:
        curve = ParamCurve()
        curve.points.append(Point.start_point())
        if len(ace_curves.root) > 0 and ace_note_list:
            base_pitch = BasePitchCurve(ace_note_list, self.synchronizer)
            is_relative = [ace_curve.curve_type in ("data", "") for ace_curve in ace_curves.root]
            for ace_curve, relative in zip(ace_curves.root, is_relative, strict=False):
                pos = ace_curve.offset
                in_segment = False
                for value in ace_curve.values:
                    x = pos + self.first_bar_ticks
                    if value is None or math.isnan(value):
                        if in_segment:
                            curve.points.append(Point(x, -100))
                            in_segment = False
                    else:
                        if relative:
                            abs_semitone = (
                                base_pitch.semitone_value_at(
                                    self.synchronizer.get_actual_secs_from_ticks(pos)
                                )
                                + value
                            )
                        else:
                            abs_semitone = value
                        if not in_segment:
                            curve.points.append(Point(x, -100))
                            in_segment = True
                        curve.points.append(Point(x, round(abs_semitone * 100)))
                    pos += 1
                if in_segment:
                    curve.points.append(Point(pos - 1 + self.first_bar_ticks, -100))
        curve.points.append(Point.end_point())
        if self.options.curve_sample_interval > 0:
            curve = curve.reduce_sample_rate(self.options.curve_sample_interval, -100)
        return curve

    def parse_param_curve(
        self,
        ace_curves: AcepParamCurveList,
        mapping_func: Callable[[float], int],
    ) -> ParamCurve:
        curve = ParamCurve()
        curve.points.append(Point.start_point(0))
        for ace_curve in ace_curves.root:
            pos = ace_curve.offset
            curve.points.append(Point(x=pos + self.first_bar_ticks, y=0))
            for value in ace_curve.values:
                if value is not None:
                    curve.points.append(Point(x=pos + self.first_bar_ticks, y=mapping_func(value)))
                pos += 1
            curve.points.append(Point(x=pos - 1 + self.first_bar_ticks, y=0))
        curve.points.append(Point.end_point(0))
        if self.options.curve_sample_interval > 0:
            curve = curve.reduce_sample_rate(self.options.curve_sample_interval)
        return curve
