import pathlib
from importlib.resources import files

from xsdata.formats.dataclass.parsers.config import ParserConfig
from xsdata.formats.dataclass.serializers.config import SerializerConfig
from xsdata_pydantic.bindings import XmlParser, XmlSerializer

from libresvip.extension import base as plugin_base
from libresvip.model.base import Project

from .ccst_generator import CCSTGenerator
from .ccst_parser import CCSTParser
from .model import CCSTProject
from .options import InputOptions, OutputOptions


class CCSTConverter(plugin_base.SVSConverter):
    input_option_cls = InputOptions
    output_option_cls = OutputOptions
    info = plugin_base.FormatProviderPluginInfo.load_from_string(
        content=(files(__package__) / "ccst.yapsy-plugin").read_text(encoding="utf-8"),
    )
    _alias_ = "ccst"
    _version_ = "1.0.0"

    @classmethod
    def load(cls, path: pathlib.Path, options: plugin_base.OptionsDict) -> Project:
        options_obj = cls.input_option_cls.model_validate(options)
        ccst_project = XmlParser(
            config=ParserConfig(fail_on_unknown_properties=False, recover=True)
        ).from_bytes(path.read_bytes(), CCSTProject)
        return CCSTParser(options_obj).parse_project(ccst_project)

    @classmethod
    def dump(cls, path: pathlib.Path, project: Project, options: plugin_base.OptionsDict) -> None:
        options_obj = cls.output_option_cls.model_validate(options)
        ccst_project = CCSTGenerator(options_obj).generate_project(project)
        serializer = XmlSerializer(config=SerializerConfig(indent="  "))
        path.write_bytes(serializer.render(ccst_project).encode("utf-8"))
