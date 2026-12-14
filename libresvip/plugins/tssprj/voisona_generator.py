import dataclasses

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
from libresvip.utils.translation import gettext_lazy as _

from .constants import DEFAULT_PHONEME, OCTAVE_OFFSET, TICK_RATE
from .model import (
    VoiSonaAdjustToolBarStatus,
    VoiSonaBeatItem,
    VoiSonaControlPanelStatus,
    VoiSonaDynamicsItem,
    VoiSonaEmotionItem,
    VoiSonaEmotionListItem,
    VoiSonaGlobalParameterItem,
    VoiSonaKeyItem,
    VoiSonaMainPanelStatus,
    VoiSonaNoteItem,
    VoiSonaPanelControllerStatus,
    VoiSonaParamCurveItem,
    VoiSonaParametersItem,
    VoiSonaPointData,
    VoiSonaProject,
    VoiSonaScoreItem,
    VoiSonaSignerConfigItem,
    VoiSonaSongEditorItem,
    VoiSonaSongItem,
    VoiSonaSoundItem,
    VoiSonaSpecialSymbolItem,
    VoiSonaTempoItem,
    VoiSonaTimeItem,
    VoiSonaVoiceInformationItem,
)
from .options import OutputOptions
from .voisona_pitch import generate_for_voisona


@dataclasses.dataclass
class VoiSonaGenerator:
    options: OutputOptions
    first_bar_length: int = dataclasses.field(init=False)
    time_synchronizer: TimeSynchronizer = dataclasses.field(init=False)

    def generate_project(self, project: Project) -> VoiSonaProject:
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
        self.time_synchronizer = TimeSynchronizer(project.song_tempo_list)
        self.first_bar_length = int(project.time_signature_list[0].bar_length())
        voisona_project = VoiSonaProject()
        state_information = voisona_project.state_information
        state_information.song_editor = [VoiSonaSongEditorItem()]
        state_information.control_panel_status = [VoiSonaControlPanelStatus()]
        state_information.adjust_tool_bar_status = [VoiSonaAdjustToolBarStatus()]
        state_information.main_panel_status = [VoiSonaMainPanelStatus()]
        state_information.panel_controller_status = [VoiSonaPanelControllerStatus()]
        state_information.global_parameters = [VoiSonaGlobalParameterItem()]
        state_information.signer_config = [VoiSonaSignerConfigItem()]
        state_information.voice_information = [self.generate_voice_information()]
        if singing_track is not None:
            state_information.song = [
                VoiSonaSongItem(
                    tempo=[self.generate_tempos(project.song_tempo_list)],
                    beat=[self.generate_time_signatures(project.time_signature_list)],
                    score=[
                        VoiSonaScoreItem(
                            key=[VoiSonaKeyItem(clock=0, fifths=0, mode=0)],
                            dynamics=[VoiSonaDynamicsItem(clock=0, value=5)],
                            note=self.generate_notes(singing_track.note_list),
                        )
                    ],
                )
            ]
            if log_f0 := self.generate_pitch(
                singing_track.edited_params.pitch, project.song_tempo_list
            ):
                state_information.parameter = [
                    VoiSonaParametersItem(log_f0_c_tick=[log_f0], vocoder_log_f0=0.0)
                ]
        return voisona_project

    def generate_voice_information(self) -> VoiSonaVoiceInformationItem:
        return VoiSonaVoiceInformationItem(
            character_name=self.options.default_singer_name,
            voice_file_name=self.options.default_voice_file,
            language=self.options.default_language,
            voice_version=self.options.default_voice_version,
            trial_only=False,
            emotion_list=[
                VoiSonaEmotionListItem(emotion=[VoiSonaEmotionItem(label="Normal", ratio=1.0)])
            ],
            special_symbol=[
                VoiSonaSpecialSymbolItem(
                    special_symbol_raspy=["@", "＠"],
                    special_symbol_falsetto=["$", "＄", "※"],
                )
            ],
        )

    def generate_tempos(self, tempos: list[SongTempo]) -> VoiSonaTempoItem:
        return VoiSonaTempoItem(
            sound=[
                VoiSonaSoundItem(
                    clock=round(tempo.position * TICK_RATE) if i else 0,
                    tempo=tempo.bpm,
                )
                for i, tempo in enumerate(tempos)
            ]
        )

    def generate_time_signatures(self, time_signatures: list[TimeSignature]) -> VoiSonaBeatItem:
        beat = VoiSonaBeatItem(
            time=[
                VoiSonaTimeItem(
                    clock=0,
                    beats=time_signatures[0].numerator,
                    beat_type=time_signatures[0].denominator,
                )
            ]
        )
        tick = 0.0
        prev_time_signature = time_signatures[0]
        for time_signature in time_signatures[1:]:
            if time_signature.bar_index <= prev_time_signature.bar_index:
                continue
            tick += (
                time_signature.bar_index - prev_time_signature.bar_index
            ) * prev_time_signature.bar_length()
            beat.time.append(
                VoiSonaTimeItem(
                    clock=int(tick * TICK_RATE),
                    beats=time_signature.numerator,
                    beat_type=time_signature.denominator,
                )
            )
            prev_time_signature = time_signature
        return beat

    def generate_notes(self, notes: list[Note]) -> list[VoiSonaNoteItem]:
        voisona_notes = []
        for note in notes:
            lyric = note.lyric
            phoneme = ""
            if note.pronunciation:
                phoneme = note.pronunciation
            elif not is_kana(lyric) and not is_romaji(lyric):
                phoneme = DEFAULT_PHONEME
                show_warning(f"{_('Unsupported lyric: ')} {lyric}")
            voisona_notes.append(
                VoiSonaNoteItem(
                    clock=int(note.start_pos * TICK_RATE),
                    duration=int(note.length * TICK_RATE),
                    lyric=lyric,
                    pitch_octave=note.key_number // KEY_IN_OCTAVE + OCTAVE_OFFSET,
                    pitch_step=note.key_number % KEY_IN_OCTAVE,
                    syllabic=3,
                    phoneme=phoneme.replace(" ", ","),
                    note_language=1,
                    analyzed_note_language=1,
                    do_re_mi=True,
                    default_phoneme=phoneme.replace(" ", ","),
                    past_analyzed_phoneme=phoneme.replace(" ", ","),
                )
            )
        return voisona_notes

    def generate_pitch(
        self, pitch: ParamCurve, tempo_list: list[SongTempo]
    ) -> VoiSonaParamCurveItem | None:
        if (data := generate_for_voisona(pitch, tempo_list, self.first_bar_length)) is not None:
            return VoiSonaParamCurveItem(
                length=data.length,
                data=[
                    VoiSonaPointData(
                        value=each.value,
                        **({"index": each.idx} if each.idx is not None else {}),
                    )
                    for each in data.events
                ],
            )
        return None
