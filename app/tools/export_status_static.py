# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Writes native_ui/controller/status_static.inc: the parts of the controller status that never change (role_menu, audio_schema), as the
bytes of a JSON document for the C++ controller. test_controller_status.py fails when the checked-in file is stale."""
import json
from pathlib import Path
import sys

APP = Path(__file__).resolve().parents[1]
OUTPUT = APP.parent / "native_ui" / "controller" / "status_static.inc"


def python_actions():
    """Every request name Controller._apply handles (read from its source): the native controller names the ones it does not have yet."""
    import re
    source = (APP / "core" / "ui" / "controller.py").read_text(encoding="utf-8")
    body = source[source.index("    def _apply(self, request):"):source.index("class ControllerServer")]
    names = set(re.findall(r"action == '([a-z_0-9]+)'", body))
    for group in re.findall(r"action in \(([^)]*)\)", body):
        names.update(re.findall(r"'([a-z_0-9]+)'", group))
    return sorted(names)


def table():
    from core.audio.channel_roles import ROLE_ACTIONS
    from core.ui.controller import AUDIO_SCHEMA
    return dict(role_menu=[list(action) for action in ROLE_ACTIONS], audio_schema=AUDIO_SCHEMA, python_actions=python_actions())


def render():
    data = json.dumps(table(), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    rows = [", ".join(str(b) for b in data[i:i + 24]) for i in range(0, len(data), 24)]
    return ",\n".join(rows) + "\n"


if __name__ == "__main__":
    sys.path.insert(0, str(APP))
    OUTPUT.write_text(render(), encoding="utf-8", newline="\n")
    print(OUTPUT)
