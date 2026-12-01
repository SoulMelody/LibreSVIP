from __future__ import annotations

import os
import sys
from typing import Any

if hasattr(sys, "getandroidapilevel") or (
    os.environ.get("ANDROID_DATA") == "/data" and os.environ.get("ANDROID_ROOT") == "/system"
):
    # platformdirs probes pyjnius for the Kivy-only `org.kivy.android.PythonActivity`
    # while being imported. Flet builds don't ship that class, and pyjnius calls a
    # method on the NULL class returned by FindClass, which aborts the whole process
    # (SIGABRT) instead of raising. Fail such lookups with a regular JavaException so
    # platformdirs falls back to its sys.path based detection.
    import jnius

    _real_autoclass = jnius.autoclass
    _kivy_only_classes = frozenset(
        {"org.kivy.android.PythonActivity", "org.kivy.android.PythonService"}
    )

    def _safe_autoclass(class_name: str) -> Any:
        if class_name in _kivy_only_classes:
            msg = f"{class_name} is not available outside a Kivy app"
            raise jnius.JavaException(msg)
        return _real_autoclass(class_name)

    jnius.autoclass = _safe_autoclass
