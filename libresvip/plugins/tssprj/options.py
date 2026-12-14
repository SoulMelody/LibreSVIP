from pydantic import BaseModel, Field

from libresvip.model.option_mixins import (
    EnablePitchImportationMixin,
    SelectSingleTrackMixin,
)
from libresvip.utils.translation import gettext_lazy as _


class InputOptions(
    EnablePitchImportationMixin,
    BaseModel,
):
    pass


class OutputOptions(SelectSingleTrackMixin, BaseModel):
    default_singer_name: str = Field("", title=_("Default Singer Name"))
    default_voice_file: str = Field(
        "",
        title=_("Default Voicebank File Name"),
        description=_("e.g. nitech-jp_ja_JP_f008_svss.tsnvoice"),
    )
    default_voice_version: str = Field("2.0.0", title=_("Default Voicebank Version"))
    default_language: str = Field("ja_JP", title=_("Default Language"))
