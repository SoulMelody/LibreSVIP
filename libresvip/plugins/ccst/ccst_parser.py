import dataclasses
import operator

import more_itertools
from wanakana import PROLONGED_SOUND_MARK

from libresvip.core.tick_counter import skip_beat_list, skip_tempo_list
from libresvip.core.time_sync import TimeSynchronizer
from libresvip.model.base import (
    Note,
    Project,
    SingingTrack,
    SongTempo,
    TimeSignature,
)

from .ccst_pitch import (
    CCSTParamEvent,
    CCSTTrackPitchData,
    pitch_from_ccst_track,
)
from .constants import OCTAVE_OFFSET, TICK_RATE
from .model import CCSTData, CCSTGroup, CCSTProject, CCSTUnit
from .options import InputOptions


@dataclasses.dataclass
class CCSTParser:
    options: InputOptions
    time_synchronizer: TimeSynchronizer = dataclasses.field(init=False)

    def parse_project(self, ccst_project: CCSTProject) -> Project:
        id2group = {group.group_id: group for group in ccst_project.groups.group}
        tracks = []
        tempos = []
        time_signatures = []
        for index, unit_node in enumerate(ccst_project.units.unit):
            if unit_node.category != "SingerSong":
                continue
            group_node = id2group.get(unit_node.group)
            if group_node is None:
                group_node = CCSTGroup()
            track, tempo_part, time_signature_part = self.parse_singing_track(
                index, unit_node, group_node
            )
            tracks.append(track)
            tempos.extend(tempo_part)
            time_signatures.extend(time_signature_part)
        tempos = self.merge_tempos(tempos) or [SongTempo()]
        time_signatures = self.merge_time_signatures(time_signatures) or [TimeSignature()]

        self.time_synchronizer = TimeSynchronizer(tempos)
        return Project(
            time_signature_list=skip_beat_list(time_signatures, 0),
            song_tempo_list=skip_tempo_list(tempos, 0),
            track_list=tracks,
        )

    def merge_tempos(self, tempos: list[SongTempo]) -> list[SongTempo]:
        buckets = more_itertools.bucket(tempos, key=operator.attrgetter("position"))
        return [next(buckets[key]) for key in buckets]

    def merge_time_signatures(self, time_signatures: list[TimeSignature]) -> list[TimeSignature]:
        buckets = more_itertools.bucket(time_signatures, key=operator.attrgetter("bar_index"))
        return [next(buckets[key]) for key in buckets]

    def parse_singing_track(
        self,
        index: int,
        unit_node: CCSTUnit,
        group_node: CCSTGroup,
    ) -> tuple[SingingTrack, list[SongTempo], list[TimeSignature]]:
        time_nodes = unit_node.song.beat.time if unit_node.song.beat is not None else []
        prev_tick = 0.0
        time_signatures = [
            TimeSignature(bar_index=0, numerator=4, denominator=4),
        ]
        for time_node in time_nodes:
            if time_node.clock is None:
                continue
            tick = time_node.clock // TICK_RATE
            numerator = time_node.beats
            denominator = time_node.beat_type
            if numerator is not None and denominator is not None:
                ticks_in_measure = time_signatures[-1].bar_length()
                tick_diff = tick - prev_tick
                measure_diff = tick_diff / ticks_in_measure
                time_signatures.append(
                    TimeSignature(
                        bar_index=int(
                            time_signatures[-1].bar_index + measure_diff,
                        ),
                        numerator=numerator,
                        denominator=denominator,
                    )
                )
                prev_tick = tick

        time_signatures = [
            time_signature.model_copy(update={"bar_index": time_signature.bar_index - 4})
            for time_signature in time_signatures
        ]
        tick_prefix = int(time_signatures[0].bar_length())

        tempo_nodes = unit_node.song.tempo.sound if unit_node.song.tempo is not None else []
        tempos = [
            SongTempo(
                position=int(tempo_node.clock // TICK_RATE),
                bpm=float(tempo_node.tempo),
            )
            for tempo_node in tempo_nodes
            if tempo_node.clock is not None and tempo_node.tempo is not None
        ]

        notes = []
        for note_node in unit_node.song.score.note:
            tick_on = int(note_node.clock // TICK_RATE) if note_node.clock is not None else None
            duration = (
                int(note_node.duration // TICK_RATE) if note_node.duration is not None else None
            )
            pitch_step = note_node.pitch_step
            pitch_octave = (
                note_node.pitch_octave - OCTAVE_OFFSET
                if note_node.pitch_octave is not None
                else None
            )
            key = (
                pitch_step + pitch_octave * 12
                if pitch_step is not None and pitch_octave is not None
                else None
            )
            lyric = note_node.lyric
            if tick_on is not None and duration is not None and key is not None and lyric:
                if lyric == chr(PROLONGED_SOUND_MARK):
                    lyric = "-"
                phoneme = None
                if note_node.phonetic is not None:
                    phoneme = note_node.phonetic.replace(",", " ")
                notes.append(
                    Note(
                        key_number=key,
                        lyric=lyric,
                        start_pos=tick_on,
                        length=duration,
                        pronunciation=phoneme,
                    )
                )

        track_pitch_data = None
        if self.options.import_pitch and unit_node.song.parameter.log_f0 is not None:
            pitch_data_nodes = unit_node.song.parameter.log_f0.data
            vibrato_amplitude_nodes = (
                unit_node.song.parameter.vib_amp.data
                if unit_node.song.parameter.vib_amp is not None
                else []
            )
            vibrato_frequency_nodes = (
                unit_node.song.parameter.vib_frq.data
                if unit_node.song.parameter.vib_frq is not None
                else []
            )
            track_pitch_data = CCSTTrackPitchData(
                events=[
                    event
                    for pitch_data_node in pitch_data_nodes
                    if (event := self.parse_param_data(pitch_data_node)) is not None
                ],
                tempos=tempos,
                tick_prefix=tick_prefix,
                vibrato_amplitude_events=[
                    event
                    for vibrato_amplitude_node in vibrato_amplitude_nodes
                    if (event := self.parse_param_data(vibrato_amplitude_node)) is not None
                ],
                vibrato_frequency_events=[
                    event
                    for vibrato_frequency_node in vibrato_frequency_nodes
                    if (event := self.parse_param_data(vibrato_frequency_node)) is not None
                ],
            )

        track = SingingTrack(
            title=group_node.name or f"Track {index + 1}",
            note_list=notes,
            mute=group_node.is_muted,
            solo=group_node.is_solo,
        )
        if track_pitch_data is not None and (pitch := pitch_from_ccst_track(track_pitch_data)):
            track.edited_params.pitch = pitch
        return track, tempos, time_signatures

    @staticmethod
    def parse_param_data(data_element: CCSTData) -> CCSTParamEvent | None:
        value = data_element.value
        if value is None:
            return None
        return CCSTParamEvent(
            idx=data_element.index,
            repeat=data_element.repeat,
            value=float(value),
        )
