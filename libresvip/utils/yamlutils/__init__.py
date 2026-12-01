from typing import Any

try:
    from yaml12 import format_yaml as dump_yaml_1_2
    from yaml12 import parse_yaml as load_yaml_1_2
except ImportError:
    try:
        from yaml_rs import dumps as dump_yaml_1_2
        from yaml_rs import loads as load_yaml_1_2
    except ImportError:
        try:
            import yaml

            try:
                from yamlcore import CCoreDumper as CoreDumper
                from yamlcore import CCoreLoader as CoreLoader
            except ImportError:
                from yamlcore import CoreDumper, CoreLoader

            def load_yaml_1_2(text: str) -> dict[str, Any]:
                return yaml.load(text, CoreLoader)

            def dump_yaml_1_2(data: dict[str, Any]) -> str:
                return yaml.dump(
                    data,
                    None,
                    CoreDumper,
                    allow_unicode=True,
                    sort_keys=False,
                )

        except ImportError:
            import io

            from ruamel.yaml import YAML

            def load_yaml_1_2(text: str) -> dict[str, Any]:
                with YAML(typ="safe") as yml:
                    return yml.load(text)

            def dump_yaml_1_2(data: dict[str, Any]) -> str:
                stream = io.StringIO()
                with YAML(output=stream) as yml:
                    yml.dump(data)
                    return stream.getvalue()


__all__ = [
    "dump_yaml_1_2",
    "load_yaml_1_2",
]
