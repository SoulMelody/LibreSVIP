from __future__ import annotations

from xsdata.models.datatype import XmlTime  # noqa: TC002
from xsdata_pydantic.fields import field

from libresvip.model.base import BaseModel


class CCSTAuthor(BaseModel):
    class Meta:
        name = "Author"

    version: str | None = field(
        default=None,
        metadata={
            "name": "Version",
            "type": "Attribute",
        },
    )


class CCSTSoundSetting(BaseModel):
    class Meta:
        name = "SoundSetting"

    rhythm: str | None = field(
        default="4/4",
        metadata={
            "name": "Rhythm",
            "type": "Attribute",
        },
    )
    master_volume: float | None = field(
        default=0.0,
        metadata={
            "name": "MasterVolume",
            "type": "Attribute",
        },
    )


class CCSTGroup(BaseModel):
    class Meta:
        name = "Group"

    cast_id: str | None = field(
        default=None,
        metadata={
            "name": "CastId",
            "type": "Attribute",
        },
    )
    category: str | None = field(
        default="SingerSong",
        metadata={
            "name": "Category",
            "type": "Attribute",
        },
    )
    group_id: str | None = field(
        default=None,
        metadata={
            "name": "Id",
            "type": "Attribute",
        },
    )
    is_muted: bool | None = field(
        default=False,
        metadata={
            "name": "IsMuted",
            "type": "Attribute",
        },
    )
    is_solo: bool | None = field(
        default=False,
        metadata={
            "name": "IsSolo",
            "type": "Attribute",
        },
    )
    language: str | None = field(
        default="Japanese",
        metadata={
            "name": "Language",
            "type": "Attribute",
        },
    )
    name: str | None = field(
        default="",
        metadata={
            "name": "Name",
            "type": "Attribute",
        },
    )
    pan: float | None = field(
        default=0.0,
        metadata={
            "name": "Pan",
            "type": "Attribute",
        },
    )
    volume: float | None = field(
        default=0.0,
        metadata={
            "name": "Volume",
            "type": "Attribute",
        },
    )


class CCSTGroups(BaseModel):
    class Meta:
        name = "Groups"

    group: list[CCSTGroup] = field(
        default_factory=list,
        metadata={
            "name": "Group",
            "type": "Element",
        },
    )


class CCSTSound(BaseModel):
    class Meta:
        name = "Sound"

    clock: int | None = field(
        default=None,
        metadata={
            "name": "Clock",
            "type": "Attribute",
        },
    )
    tempo: float | None = field(
        default=None,
        metadata={
            "name": "Tempo",
            "type": "Attribute",
        },
    )


class CCSTTempo(BaseModel):
    class Meta:
        name = "Tempo"

    sound: list[CCSTSound] = field(
        default_factory=list,
        metadata={
            "name": "Sound",
            "type": "Element",
        },
    )


class CCSTTime(BaseModel):
    class Meta:
        name = "Time"

    clock: int | None = field(
        default=None,
        metadata={
            "name": "Clock",
            "type": "Attribute",
        },
    )
    beats: int | None = field(
        default=None,
        metadata={
            "name": "Beats",
            "type": "Attribute",
        },
    )
    beat_type: int | None = field(
        default=None,
        metadata={
            "name": "BeatType",
            "type": "Attribute",
        },
    )


class CCSTBeat(BaseModel):
    class Meta:
        name = "Beat"

    time: list[CCSTTime] = field(
        default_factory=list,
        metadata={
            "name": "Time",
            "type": "Element",
        },
    )


class CCSTKey(BaseModel):
    class Meta:
        name = "Key"

    clock: int | None = field(
        default=None,
        metadata={
            "name": "Clock",
            "type": "Attribute",
        },
    )
    fifths: int | None = field(
        default=None,
        metadata={
            "name": "Fifths",
            "type": "Attribute",
        },
    )
    mode: int | None = field(
        default=None,
        metadata={
            "name": "Mode",
            "type": "Attribute",
        },
    )


class CCSTDynamics(BaseModel):
    class Meta:
        name = "Dynamics"

    clock: int | None = field(
        default=None,
        metadata={
            "name": "Clock",
            "type": "Attribute",
        },
    )
    value: int | None = field(
        default=None,
        metadata={
            "name": "Value",
            "type": "Attribute",
        },
    )


class CCSTNote(BaseModel):
    class Meta:
        name = "Note"

    clock: int | None = field(
        default=None,
        metadata={
            "name": "Clock",
            "type": "Attribute",
        },
    )
    duration: int | None = field(
        default=None,
        metadata={
            "name": "Duration",
            "type": "Attribute",
        },
    )
    language: str | None = field(
        default=None,
        metadata={
            "name": "Language",
            "type": "Attribute",
        },
    )
    lyric: str | None = field(
        default=None,
        metadata={
            "name": "Lyric",
            "type": "Attribute",
        },
    )
    pitch_octave: int | None = field(
        default=None,
        metadata={
            "name": "PitchOctave",
            "type": "Attribute",
        },
    )
    pitch_step: int | None = field(
        default=None,
        metadata={
            "name": "PitchStep",
            "type": "Attribute",
        },
    )
    phonetic: str | None = field(
        default=None,
        metadata={
            "name": "Phonetic",
            "type": "Attribute",
        },
    )
    do_re_mi: bool | None = field(
        default=None,
        metadata={
            "name": "DoReMi",
            "type": "Attribute",
        },
    )
    staccato: bool | None = field(
        default=None,
        metadata={
            "name": "Staccato",
            "type": "Attribute",
        },
    )
    slur_start: bool | None = field(
        default=None,
        metadata={
            "name": "SlurStart",
            "type": "Attribute",
        },
    )
    slur_stop: bool | None = field(
        default=None,
        metadata={
            "name": "SlurStop",
            "type": "Attribute",
        },
    )
    syllabic: int | None = field(
        default=None,
        metadata={
            "name": "Syllabic",
            "type": "Attribute",
        },
    )
    accent: bool | None = field(
        default=None,
        metadata={
            "name": "Accent",
            "type": "Attribute",
        },
    )
    breath: bool | None = field(
        default=None,
        metadata={
            "name": "Breath",
            "type": "Attribute",
        },
    )


class CCSTScore(BaseModel):
    class Meta:
        name = "Score"

    alpha: float | None = field(
        default=None,
        metadata={
            "name": "Alpha",
            "type": "Attribute",
        },
    )
    husky: float | None = field(
        default=None,
        metadata={
            "name": "Husky",
            "type": "Attribute",
        },
    )
    pitch_shift: float | None = field(
        default=None,
        metadata={
            "name": "PitchShift",
            "type": "Attribute",
        },
    )
    pitch_tune: float | None = field(
        default=None,
        metadata={
            "name": "PitchTune",
            "type": "Attribute",
        },
    )
    vib_amp: float | None = field(
        default=None,
        metadata={
            "name": "VibAmp",
            "type": "Attribute",
        },
    )
    vib_frq: float | None = field(
        default=None,
        metadata={
            "name": "VibFrq",
            "type": "Attribute",
        },
    )
    key: list[CCSTKey] = field(
        default_factory=list,
        metadata={
            "name": "Key",
            "type": "Element",
            "sequential": True,
        },
    )
    dynamics: list[CCSTDynamics] = field(
        default_factory=list,
        metadata={
            "name": "Dynamics",
            "type": "Element",
            "sequential": True,
        },
    )
    note: list[CCSTNote] = field(
        default_factory=list,
        metadata={
            "name": "Note",
            "type": "Element",
            "sequential": True,
        },
    )


class CCSTNoData(BaseModel):
    class Meta:
        name = "NoData"

    index: int | None = field(
        default=None,
        metadata={
            "name": "Index",
            "type": "Attribute",
        },
    )
    repeat: int | None = field(
        default=None,
        metadata={
            "name": "Repeat",
            "type": "Attribute",
        },
    )


class CCSTData(CCSTNoData):
    class Meta:
        name = "Data"

    value: float | None = field(default=None)


class CCSTParameter(BaseModel):
    class Meta:
        name = "Parameter"

    length: int | None = field(
        default=None,
        metadata={
            "name": "Length",
            "type": "Attribute",
        },
    )
    data: list[CCSTData] = field(
        default_factory=list,
        metadata={
            "name": "Data",
            "type": "Element",
        },
    )
    no_data: list[CCSTNoData] = field(
        default_factory=list,
        metadata={
            "name": "NoData",
            "type": "Element",
        },
    )


class CCSTParameters(BaseModel):
    class Meta:
        name = "Parameter"

    timing: CCSTParameter | None = field(
        default=None,
        metadata={
            "name": "Timing",
            "type": "Element",
        },
    )
    log_f0: CCSTParameter | None = field(
        default=None,
        metadata={
            "name": "LogF0",
            "type": "Element",
        },
    )
    c0: CCSTParameter | None = field(
        default=None,
        metadata={
            "name": "C0",
            "type": "Element",
        },
    )
    vib_amp: CCSTParameter | None = field(
        default=None,
        metadata={
            "name": "VibAmp",
            "type": "Element",
        },
    )
    vib_frq: CCSTParameter | None = field(
        default=None,
        metadata={
            "name": "VibFrq",
            "type": "Element",
        },
    )
    alpha: CCSTParameter | None = field(
        default=None,
        metadata={
            "name": "Alpha",
            "type": "Element",
        },
    )
    husky: CCSTParameter | None = field(
        default=None,
        metadata={
            "name": "Husky",
            "type": "Element",
        },
    )


class CCSTSong(BaseModel):
    class Meta:
        name = "Song"

    tempo: CCSTTempo | None = field(
        default=None,
        metadata={
            "name": "Tempo",
            "type": "Element",
        },
    )
    beat: CCSTBeat | None = field(
        default=None,
        metadata={
            "name": "Beat",
            "type": "Element",
        },
    )
    score: CCSTScore = field(
        default_factory=CCSTScore,
        metadata={
            "name": "Score",
            "type": "Element",
        },
    )
    parameter: CCSTParameters = field(
        default_factory=CCSTParameters,
        metadata={
            "name": "Parameter",
            "type": "Element",
        },
    )


class CCSTUnit(BaseModel):
    class Meta:
        name = "Unit"

    cast_id: str | None = field(
        default=None,
        metadata={
            "name": "CastId",
            "type": "Attribute",
        },
    )
    category: str | None = field(
        default="SingerSong",
        metadata={
            "name": "Category",
            "type": "Attribute",
        },
    )
    group: str | None = field(
        default=None,
        metadata={
            "name": "Group",
            "type": "Attribute",
        },
    )
    language: str | None = field(
        default="Japanese",
        metadata={
            "name": "Language",
            "type": "Attribute",
        },
    )
    start_time: XmlTime | None = field(
        default=None,
        metadata={
            "name": "StartTime",
            "type": "Attribute",
        },
    )
    song: CCSTSong = field(
        default_factory=CCSTSong,
        metadata={
            "name": "Song",
            "type": "Element",
        },
    )


class CCSTUnits(BaseModel):
    class Meta:
        name = "Units"

    unit: list[CCSTUnit] = field(
        default_factory=list,
        metadata={
            "name": "Unit",
            "type": "Element",
        },
    )


class CCSTDefinition(BaseModel):
    class Meta:
        name = "Definition"

    definition_id: str | None = field(
        default="",
        metadata={
            "name": "Id",
            "type": "Attribute",
        },
    )
    units: CCSTUnits = field(
        default_factory=CCSTUnits,
        metadata={
            "name": "Units",
            "type": "Element",
        },
    )
    groups: CCSTGroups = field(
        default_factory=CCSTGroups,
        metadata={
            "name": "Groups",
            "type": "Element",
        },
    )
    sound_setting: CCSTSoundSetting = field(
        default_factory=CCSTSoundSetting,
        metadata={
            "name": "SoundSetting",
            "type": "Element",
        },
    )


CCSTProject = CCSTDefinition
