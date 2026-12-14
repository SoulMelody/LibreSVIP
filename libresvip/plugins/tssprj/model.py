from __future__ import annotations

import enum
from types import GenericAlias
from typing import Any, get_args

from pydantic import Field

from libresvip.model.base import BaseModel
from libresvip.utils.binary.value_tree import JUCEVarTypes


class VoiSonaSongEditorItem(BaseModel):
    editor_width: int = Field(360, alias="EditorWidth")
    editor_height: int = Field(720, alias="EditorHeight")


class VoiSonaControlPanelStatus(BaseModel):
    quantization: int | None = Field(8, alias="Quantization")
    edit_tool: int | None = Field(2, alias="EditTool")
    english_lyric_auto_split: bool | None = Field(True, alias="EnglishLyricAutoSplit")


class VoiSonaAdjustToolBarStatus(BaseModel):
    main_panel: int | None = Field(-1, alias="MainPanel")
    sub_panel: int | None = Field(65, alias="SubPanel")


class VoiSonaMainPanelStatus(BaseModel):
    scale_x_mobile: float | None = Field(1.0, alias="ScaleXMobile")
    scale_y_mobile: float | None = Field(0.5, alias="ScaleYMobile")
    scroll_x: float | None = Field(0.0, alias="ScrollX")
    scroll_y: float | None = Field(0.0, alias="ScrollY")


class VoiSonaPanelControllerStatus(BaseModel):
    tempo_panel: bool | None = Field(True, alias="TempoPanel")
    beat_panel: bool | None = Field(False, alias="BeatPanel")
    key_panel: bool | None = Field(True, alias="KeyPanel")
    dynamics_panel: bool | None = Field(True, alias="DynamicsPanel")
    property_panel: bool | None = Field(False, alias="PropertyPanel")


class VoiSonaEmotionItem(BaseModel):
    label: str = Field(alias="Label")
    ratio: float = Field(alias="Ratio")


class VoiSonaEmotionListItem(BaseModel):
    emotion: list[VoiSonaEmotionItem] = Field(default_factory=list, alias="Emotion")


class VoiSonaNeuralVocoderListItem(BaseModel):
    pass


class VoiSonaSpecialSymbolItem(BaseModel):
    special_symbol_raspy: list[str] = Field(default_factory=list, alias="SpecialSymbolRaspy")
    special_symbol_falsetto: list[str] = Field(default_factory=list, alias="SpecialSymbolFalsetto")
    special_symbol_head_fall: list[str] = Field(default_factory=list, alias="SpecialSymbolHeadFall")
    special_symbol_pitch_flip_up: list[str] = Field(
        default_factory=list, alias="SpecialSymbolPitchFlipUp"
    )
    special_symbol_exhale: list[str] = Field(default_factory=list, alias="SpecialSymbolExhale")
    special_symbol_whisper: list[str] = Field(default_factory=list, alias="SpecialSymbolWhisper")
    special_symbol_question: list[str] = Field(default_factory=list, alias="SpecialSymbolQuestion")
    special_symbol_weak: list[str] = Field(default_factory=list, alias="SpecialSymbolWeak")


class VoiSonaVoiceInformationItem(BaseModel):
    character_name: str | None = Field(None, alias="CharacterName")
    voice_file_name: str | None = Field(None, alias="VoiceFileName")
    language: str | None = Field(None, alias="Language")
    voice_version: str | None = Field(None, alias="VoiceVersion")
    active_after_this_version: str | None = Field("", alias="ActiveAfterThisVersion")
    trial_only: bool | None = Field(None, alias="TrialOnly")
    emotion_list: list[VoiSonaEmotionListItem] | None = Field(None, alias="EmotionList")
    neural_vocoder_list: list[VoiSonaNeuralVocoderListItem] | None = Field(
        None, alias="NeuralVocoderList"
    )
    special_symbol: list[VoiSonaSpecialSymbolItem] | None = Field(None, alias="SpecialSymbol")


class VoiSonaGlobalParameterItem(BaseModel):
    global_tune: float | None = Field(0.0, alias="GlobalTune")
    global_vib_amp: float = Field(1.0, alias="GlobalVibAmp")
    global_vib_frq: float = Field(1.0, alias="GlobalVibFrq")
    global_alpha: float = Field(0.0, alias="GlobalAlpha")
    global_husky: float = Field(0.0, alias="GlobalHusky")


class VoiSonaSoundItem(BaseModel):
    clock: int = Field(alias="Clock")
    tempo: float = Field(alias="Tempo")


class VoiSonaTempoItem(BaseModel):
    sound: list[VoiSonaSoundItem] = Field(default_factory=list, alias="Sound")


class VoiSonaTimeItem(BaseModel):
    clock: int = Field(alias="Clock")
    beats: int = Field(alias="Beats")
    beat_type: int = Field(alias="BeatType")


class VoiSonaBeatItem(BaseModel):
    time: list[VoiSonaTimeItem] = Field(default_factory=list, alias="Time")


class VoiSonaKeyItem(BaseModel):
    clock: int = Field(alias="Clock")
    fifths: int = Field(alias="Fifths")
    mode: int = Field(alias="Mode")


class VoiSonaDynamicsItem(BaseModel):
    clock: int = Field(alias="Clock")
    value: int = Field(alias="Value")


class VoiSonaNoteItem(BaseModel):
    clock: int = Field(alias="Clock")
    duration: int = Field(alias="Duration")
    pitch_step: int = Field(alias="PitchStep")
    pitch_octave: int = Field(alias="PitchOctave")
    lyric: str = Field(alias="Lyric")
    syllabic: int | None = Field(None, alias="Syllabic")
    phoneme: str | None = Field(None, alias="Phoneme")
    do_re_mi: bool | None = Field(None, alias="DoReMi")
    accent: bool | None = Field(None, alias="Accent")
    breath: bool | None = Field(None, alias="Breath")
    staccato: bool | None = Field(None, alias="Staccato")
    slur_start: bool | None = Field(None, alias="SlurStart")
    slur_stop: bool | None = Field(None, alias="SlurStop")
    default_phoneme: str | None = Field(None, alias="DefaultPhoneme")
    past_analyzed_phoneme: str | None = Field(None, alias="PastAnalyzedPhoneme")
    special_symbol_raspy: bool | None = Field(None, alias="SpecialSymbolRaspy")
    special_symbol_falsetto: bool | None = Field(None, alias="SpecialSymbolFalsetto")
    note_language: int | None = Field(None, alias="NoteLanguage")
    analyzed_note_language: int | None = Field(None, alias="AnalyzedNoteLanguage")


class VoiSonaScoreItem(BaseModel):
    key: list[VoiSonaKeyItem] = Field(default_factory=list, alias="Key")
    dynamics: list[VoiSonaDynamicsItem] = Field(default_factory=list, alias="Dynamics")
    note: list[VoiSonaNoteItem] = Field(default_factory=list, alias="Note")
    phoneme_separated_by_syllable: bool | None = Field(True, alias="PhonemeSeparatedBySyllable")


class VoiSonaSongItem(BaseModel):
    tempo: list[VoiSonaTempoItem] = Field(default_factory=list, alias="Tempo")
    beat: list[VoiSonaBeatItem] = Field(default_factory=list, alias="Beat")
    score: list[VoiSonaScoreItem] = Field(default_factory=list, alias="Score")


class VoiSonaPointData(BaseModel):
    index: int | None = Field(None, alias="Index")
    value: float = Field(alias="Value")


class VoiSonaParamCurveItem(BaseModel):
    data: list[VoiSonaPointData] = Field(default_factory=list, alias="Data")
    index: int = Field(0, alias="Index")
    length: int = Field(alias="Length")


class VoiSonaParametersItem(BaseModel):
    c0_c_tick: list[VoiSonaParamCurveItem] | None = Field(None, alias="C0CTick")
    log_f0_c_tick: list[VoiSonaParamCurveItem] | None = Field(None, alias="LogF0CTick")
    vib_amp_c_tick: list[VoiSonaParamCurveItem] | None = Field(None, alias="VibAmpCTick")
    vib_frq_c_tick: list[VoiSonaParamCurveItem] | None = Field(None, alias="VibFrqCTick")
    alpha_c_tick: list[VoiSonaParamCurveItem] | None = Field(None, alias="AlphaCTick")
    husky_c_tick: list[VoiSonaParamCurveItem] | None = Field(None, alias="HuskyCTick")
    vocoder_log_f0: float | None = Field(None, alias="VocoderLogF0")


class VoiSonaSignerConfigItem(BaseModel):
    romaji_mode: bool | None = Field(False, alias="RomajiMode")
    default_note_language: int | None = Field(1, alias="DefaultNoteLanguage")


class VoiSonaStateInformation(BaseModel):
    tempo_sync: bool | None = Field(False, alias="TempoSync")
    version_of_app_file_saved: str | None = Field("1.10.0", alias="VersionOfAppFileSaved")
    song_editor: list[VoiSonaSongEditorItem] | None = Field(None, alias="SongEditor")
    control_panel_status: list[VoiSonaControlPanelStatus] | None = Field(
        None, alias="ControlPanelStatus"
    )
    adjust_tool_bar_status: list[VoiSonaAdjustToolBarStatus] | None = Field(
        None, alias="AdjustToolBarStatus"
    )
    main_panel_status: list[VoiSonaMainPanelStatus] | None = Field(None, alias="MainPanelStatus")
    panel_controller_status: list[VoiSonaPanelControllerStatus] | None = Field(
        None, alias="PanelControllerStatus"
    )
    voice_information: list[VoiSonaVoiceInformationItem] | None = Field(
        None, alias="VoiceInformation"
    )
    global_parameters: list[VoiSonaGlobalParameterItem] | None = Field(
        None, alias="GlobalParameters"
    )
    song: list[VoiSonaSongItem] | None = Field(None, alias="Song")
    parameter: list[VoiSonaParametersItem] | None = Field(None, alias="Parameter")
    signer_config: list[VoiSonaSignerConfigItem] | None = Field(None, alias="SignerConfig")


class VoiSonaSaveType(enum.IntEnum):
    SINGING = 0


class VoiSonaProject(BaseModel):
    state_information: VoiSonaStateInformation = Field(
        default_factory=VoiSonaStateInformation, alias="StateInformation"
    )


def value_to_dict(field_value: Any, field_type: type) -> dict[str, Any]:
    if issubclass(field_type, bool):
        variant_type = JUCEVarTypes.BOOL_TRUE if field_value is True else JUCEVarTypes.BOOL_FALSE
    elif issubclass(field_type, enum.IntEnum | int):
        variant_type = JUCEVarTypes.INT
    elif issubclass(field_type, float):
        variant_type = JUCEVarTypes.DOUBLE
    elif issubclass(field_type, str):
        variant_type = JUCEVarTypes.STRING
    elif issubclass(field_type, bytes):
        variant_type = JUCEVarTypes.BINARY
    elif issubclass(field_type, list):
        variant_type = JUCEVarTypes.ARRAY
        field_value = [value_to_dict(item, type(item)) for item in field_value]
    else:
        msg = f"Unknown field type {field_type}"
        raise TypeError(msg)
    return {
        "type": variant_type,
        "value": field_value,
    }


def model_to_value_tree(model: BaseModel, name: str = "StateInformation") -> dict[str, Any]:
    model_class = type(model)
    value_tree = {
        "name": name,
        "attrs": [],
        "children": [],
    }
    for field_name, field_info in model_class.model_fields.items():
        field_value = getattr(model, field_name)
        alias_field_name = field_info.alias or field_name
        if field_value is None:
            continue
        if isinstance(field_info.annotation, type):
            field_type = field_info.annotation
        elif field_info.default is None or field_info.default_factory is list:
            field_type = field_info.annotation
            while not isinstance(field_type, (type, GenericAlias)):
                field_type = get_args(field_type)[0]
        else:
            field_type = type(field_info.default)
        if isinstance(field_type, GenericAlias):
            inner_type = get_args(field_type)[0]
            if not isinstance(inner_type, type) or issubclass(inner_type, BaseModel):
                value_tree["children"].extend(
                    model_to_value_tree(item, alias_field_name) for item in field_value
                )
            else:
                value_tree["attrs"].append(
                    {
                        "name": alias_field_name,
                        "data": {
                            "type": JUCEVarTypes.ARRAY,
                            "value": [value_to_dict(item, inner_type) for item in field_value],
                        },
                    }
                )
        elif issubclass(field_type, BaseModel):
            value_tree["children"].append(model_to_value_tree(field_value, alias_field_name))
        else:
            value_tree["attrs"].append(
                {"name": alias_field_name, "data": value_to_dict(field_value, field_type)}
            )
    return value_tree
