from pydantic import BaseModel, Field

from libresvip.model.option_mixins import (
    EnableInstrumentalTrackImportationMixin,
    EnablePitchImportationMixin,
    SelectSingleTrackMixin,
)
from libresvip.utils.translation import gettext_lazy as _


class InputOptions(
    EnableInstrumentalTrackImportationMixin,
    EnablePitchImportationMixin,
    BaseModel,
):
    pass


class OutputOptions(SelectSingleTrackMixin, BaseModel):
    default_singer_name: str = Field("さとうささら", title=_("Default Singer Name"))
    default_singer_id: str = Field("A", title=_("Default Voicebank ID"))
