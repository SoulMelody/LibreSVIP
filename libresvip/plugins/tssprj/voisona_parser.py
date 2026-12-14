import dataclasses
import itertools
import operator

import more_itertools
from wanakana import PROLONGED_SOUND_MARK

from libresvip.core.tick_counter import (
    shift_beat_list,
    shift_tempo_list,
    skip_beat_list,
    skip_tempo_list,
)
from libresvip.core.time_sync import TimeSynchronizer
from libresvip.model.base import (
    Note,
    Project,
    SingingTrack,
    SongTempo,
    TimeSignature,
)

from .constants import OCTAVE_OFFSET, TICK_RATE
from .model import VoiSonaPointData, VoiSonaProject, VoiSonaStateInformation
from .options import InputOptions
from .voisona_pitch import (
    VoiSonaParamEvent,
    VoiSonaTrackPitchData,
    pitch_from_voisona_track,
)


@dataclasses.dataclass
class VoiSonaParser:
    options: InputOptions
    time_synchronizer: TimeSynchronizer = dataclasses.field(init=False)

    def parse_project(self, voisona_project: VoiSonaProject) -> Project:
        state_information = voisona_project.state_information
        parse_result = self.parse_singing_track(state_information)
        time_signatures: list[TimeSignature] = []
        tempos: list[SongTempo] = []
        tracks = []
        if parse_result is not None:
            singing_track, tempos, time_signatures = parse_result
            tracks.append(singing_track)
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
        self, state_information: VoiSonaStateInformation
    ) -> tuple[SingingTrack, list[SongTempo], list[TimeSignature]] | None:
        if state_information.song is None:
            return None
        time_signatures = [
            TimeSignature(bar_index=0, numerator=4, denominator=4),
        ]
        prev_tick = 0.0
        tempos = []
        notes = []
        tick_prefix = int(time_signatures[0].bar_length())
        for song in state_information.song:
            for beat in song.beat:
                for time_node in beat.time:
                    tick = int(time_node.clock / TICK_RATE)
                    numerator = time_node.beats
                    denominator = time_node.beat_type
                    if tick == prev_tick and len(time_signatures) > 1:
                        continue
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
            for tempo in song.tempo:
                tempos.extend(
                    SongTempo(
                        position=int(tempo_node.clock / TICK_RATE),
                        bpm=float(tempo_node.tempo),
                    )
                    for tempo_node in tempo.sound
                )
            for score in song.score:
                for note_node in score.note:
                    pitch_octave = note_node.pitch_octave - OCTAVE_OFFSET
                    phoneme = None
                    if note_node.phoneme:
                        phoneme = note_node.phoneme.replace(",", " ")
                    notes.append(
                        Note(
                            key_number=note_node.pitch_step + pitch_octave * 12,
                            lyric="-"
                            if note_node.lyric == chr(PROLONGED_SOUND_MARK)
                            else note_node.lyric,
                            start_pos=int(note_node.clock // TICK_RATE),
                            length=int(note_node.duration // TICK_RATE),
                            pronunciation=phoneme,
                        )
                    )
        tempos = shift_tempo_list(tempos, tick_prefix)
        voisona_track_pitch_data = None
        if self.options.import_pitch and state_information.parameter is not None:
            for parameter in state_information.parameter:
                if parameter.log_f0_c_tick is None:
                    continue
                pitch_data_nodes: itertools.chain[VoiSonaPointData] = itertools.chain.from_iterable(
                    curve.data for curve in parameter.log_f0_c_tick
                )
                vibrato_amplitude_nodes = itertools.chain.from_iterable(
                    curve.data for curve in parameter.vib_amp_c_tick or []
                )
                vibrato_frequency_nodes = itertools.chain.from_iterable(
                    curve.data for curve in parameter.vib_frq_c_tick or []
                )
                voisona_track_pitch_data = VoiSonaTrackPitchData(
                    events=[
                        event
                        for data_node in pitch_data_nodes
                        if (event := self.parse_param_data(data_node)) is not None
                    ],
                    tempos=tempos,
                    tick_prefix=tick_prefix,
                    vibrato_amplitude_events=[
                        event
                        for data_node in vibrato_amplitude_nodes
                        if (event := self.parse_param_data(data_node)) is not None
                    ],
                    vibrato_frequency_events=[
                        event
                        for data_node in vibrato_frequency_nodes
                        if (event := self.parse_param_data(data_node)) is not None
                    ],
                )
        time_signatures = shift_beat_list(time_signatures, 1)
        singing_track = SingingTrack(note_list=notes)
        if (
            voisona_track_pitch_data is not None
            and (pitch := pitch_from_voisona_track(voisona_track_pitch_data)) is not None
        ):
            singing_track.edited_params.pitch = pitch
        return singing_track, tempos, time_signatures

    @staticmethod
    def parse_param_data(data_element: VoiSonaPointData) -> VoiSonaParamEvent | None:
        if data_element.value is None:
            return None
        return VoiSonaParamEvent(
            idx=data_element.index,
            repeat=None,
            value=float(data_element.value),
        )
