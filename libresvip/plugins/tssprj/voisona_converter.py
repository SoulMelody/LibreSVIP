import pathlib
from importlib.resources import files

from libresvip.extension import base as plugin_base
from libresvip.model.base import Project
from libresvip.utils.binary.value_tree import JUCENode, build_tree_dict

from .model import VoiSonaProject, model_to_value_tree
from .options import InputOptions, OutputOptions
from .voisona_generator import VoiSonaGenerator
from .voisona_parser import VoiSonaParser


class VoiSonaConverter(plugin_base.SVSConverter):
    input_option_cls = InputOptions
    output_option_cls = OutputOptions
    info = plugin_base.FormatProviderPluginInfo.load_from_string(
        content=(files(__package__) / "tssprj.yapsy-plugin").read_text(encoding="utf-8"),
    )
    _alias_ = "tssprj"
    _version_ = "1.0.0"

    @classmethod
    def load(cls, path: pathlib.Path, options: plugin_base.OptionsDict) -> Project:
        options_obj = cls.input_option_cls.model_validate(options)
        value_tree = JUCENode.parse(path.read_bytes())
        tree_dict = build_tree_dict(value_tree)
        voisona_project = VoiSonaProject.model_validate(tree_dict)
        return VoiSonaParser(options_obj).parse_project(voisona_project)

    @classmethod
    def dump(cls, path: pathlib.Path, project: Project, options: plugin_base.OptionsDict) -> None:
        options_obj = cls.output_option_cls.model_validate(options)
        voisona_project = VoiSonaGenerator(options_obj).generate_project(project)
        value_tree = model_to_value_tree(voisona_project.state_information)
        path.write_bytes(JUCENode.build(value_tree))
