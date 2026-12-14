import dataclasses

from xsdata.models.datatype import XmlTime

from libresvip.core.constants import KEY_IN_OCTAVE
from libresvip.core.lyric_phoneme.japanese import is_kana, is_romaji
from libresvip.core.time_sync import TimeSynchronizer
from libresvip.core.warning_types import show_warning
from libresvip.model.base import (
    Note,
    ParamCurve,
    Project,
    SingingTrack,
    SongTempo,
    TimeSignature,
)
from libresvip.utils.text import uuid_str
from libresvip.utils.translation import gettext_lazy as _

from .ccst_pitch import generate_for_ccst
from .constants import DEFAULT_PHONEME, OCTAVE_OFFSET, TICK_RATE
from .model import (
    CCSTBeat,
    CCSTData,
    CCSTGroup,
    CCSTNote,
    CCSTParameter,
    CCSTProject,
    CCSTSong,
    CCSTSound,
    CCSTTempo,
    CCSTTime,
    CCSTUnit,
)
from .options import OutputOptions


@dataclasses.dataclass
class CCSTGenerator:
    options: OutputOptions
    first_bar_length: int = dataclasses.field(init=False)
    time_synchronizer: TimeSynchronizer = dataclasses.field(init=False)

    def generate_project(self, project: Project) -> CCSTProject:
        self.time_synchronizer = TimeSynchronizer(project.song_tempo_list)
        self.first_bar_length = int(project.time_signature_list[0].bar_length())
        ccst_project = CCSTProject()
        if self.options.track_index < 0:
            singing_track = next(
                (
                    track
                    for track in project.track_list
                    if isinstance(track, SingingTrack) and track.note_list
                ),
                None,
            )
        else:
            selected_track = project.track_list[self.options.track_index]
            assert isinstance(selected_track, SingingTrack)
            singing_track = selected_track
        tempos = self.generate_tempos(project.song_tempo_list)
        beats = self.generate_time_signatures(project.time_signature_list)
        if singing_track is not None:
            new_group = CCSTGroup(
                group_id=uuid_str(),
                name=singing_track.title,
                is_muted=singing_track.mute,
                is_solo=singing_track.solo,
                cast_id="",
                pan=0.0,
                volume=0.0,
            )
            new_unit = CCSTUnit(
                cast_id="",
                group=new_group.group_id,
                start_time=XmlTime(0, 0, 0),
                song=CCSTSong(tempo=tempos, beat=beats),
            )
            new_unit.song.score.note = self.generate_notes(singing_track.note_list)
            if pitch_node := self.generate_pitch(
                singing_track.edited_params.pitch, project.song_tempo_list
            ):
                new_unit.song.parameter.timing = CCSTParameter(length=50)
                new_unit.song.parameter.log_f0 = pitch_node
            ccst_project.units.unit.append(new_unit)
            ccst_project.groups.group.append(new_group)
        ccst_project.sound_setting.master_volume = 0.0
        return ccst_project

    def generate_tempos(self, tempos: list[SongTempo]) -> CCSTTempo:
        tempo_node = CCSTTempo(
            sound=[CCSTSound(clock=0, tempo=tempos[0].bpm)],
        )
        tempo_node.sound.extend(
            CCSTSound(
                clock=int(model.position * TICK_RATE),
                tempo=model.bpm,
            )
            for model in tempos[1:]
        )
        return tempo_node

    def generate_time_signatures(self, time_signatures: list[TimeSignature]) -> CCSTBeat:
        beat_node = CCSTBeat(
            time=[
                CCSTTime(
                    clock=0,
                    beats=time_signatures[0].numerator,
                    beat_type=time_signatures[0].denominator,
                )
            ]
        )
        tick = 0.0
        prev_time_signature = time_signatures[0]
        for time_signature in time_signatures[1:]:
            if time_signature.bar_index > prev_time_signature.bar_index:
                tick += (
                    time_signature.bar_index - prev_time_signature.bar_index
                ) * prev_time_signature.bar_length()
            beat_node.time.append(
                CCSTTime(
                    clock=int(tick * TICK_RATE),
                    beats=time_signature.numerator,
                    beat_type=time_signature.denominator,
                )
            )
            prev_time_signature = time_signature
        return beat_node

    def generate_notes(self, notes: list[Note]) -> list[CCSTNote]:
        new_notes = []
        for note in notes:
            lyric = "\u30fc" if note.lyric == "-" else note.lyric
            phonetic = note.pronunciation
            if not phonetic and not is_kana(lyric) and not is_romaji(lyric):
                phonetic = DEFAULT_PHONEME
                show_warning(f"{_('Unsupported lyric: ')} {lyric}")
            new_notes.append(
                CCSTNote(
                    clock=int(note.start_pos * TICK_RATE),
                    duration=int(note.length * TICK_RATE),
                    lyric=lyric,
                    phonetic=phonetic.replace(" ", ",") if phonetic else None,
                    pitch_octave=note.key_number // KEY_IN_OCTAVE + OCTAVE_OFFSET,
                    pitch_step=note.key_number % KEY_IN_OCTAVE,
                )
            )
        return new_notes

    def generate_pitch(
        self, pitch: ParamCurve, tempo_list: list[SongTempo]
    ) -> CCSTParameter | None:
        data = generate_for_ccst(pitch, tempo_list, self.first_bar_length)
        if data is None:
            return None
        pitch_node = CCSTParameter(length=data.length)
        pitch_node.data.extend(
            CCSTData(index=each.idx, repeat=each.repeat, value=each.value) for each in data.events
        )
        return pitch_node
