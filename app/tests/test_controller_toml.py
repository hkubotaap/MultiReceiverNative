# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's C++ TOML reader (controller_toml.exe) against tomllib: the repository's profiles and presets, hand-written
documents (strings, numbers, arrays, inline tables, the errors tomllib raises) and generated ones."""
import json
import os
import math
from pathlib import Path
import random
import subprocess
import tomllib

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_toml.exe", NATIVE / "build" / "controller_toml.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_toml.exe is not built")


def native(text):
    result = subprocess.run([str(EXE)], input=text.encode("utf-8"), capture_output=True, timeout=30)
    reply = json.loads(result.stdout.decode("utf-8"))
    return decode(reply["value"]) if reply["ok"] else None


def decode(value):
    """The tool writes inf / nan as {"__float__": ...}."""
    if isinstance(value, dict):
        if list(value) == ["__float__"]:
            return float(value["__float__"])
        return {k: decode(v) for k, v in value.items()}
    if isinstance(value, list):
        return [decode(v) for v in value]
    return value


def reference(text):
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError:
        return None


def same(a, b):
    """JSON equality that keeps int / float apart (1 == 1.0 in Python) and compares nan and inf."""
    if isinstance(a, float) or isinstance(b, float):
        return isinstance(a, float) and isinstance(b, float) and (a == b or (math.isnan(a) and math.isnan(b)))
    if isinstance(a, dict):
        return isinstance(b, dict) and a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    return type(a) is type(b) and a == b


def compare(text):
    want, got = reference(text), native(text)
    assert (want is None) == (got is None), (text, want, got)
    if want is not None:
        assert same(got, want), (text, got, want)


def repository_documents():
    names = [p for root in (APP.parent, Path(os.environ.get("STD_T98_MAIN_ROOT", r"D:/ai/DCR_Receiver"))) for p in (root / "config" / "profiles").glob("*.toml")]
    root = APP.parent
    names += [] + list((APP / "devices").glob("*.toml")) + list(root.glob("**/*.toml"))[:0]
    return [p for p in names if p.is_file()]


@pytest.mark.parametrize("path", repository_documents(), ids=lambda p: p.name)
def test_repository_documents(path):
    compare(path.read_text(encoding="utf-8"))


CASES = [
    "", "# only a comment\n", "a = 1", "a = 1\nb = 2\n", "a = 1\na = 2\n", 'a = "x"\n', "a = 'x'\n", 'a = "ta\\tb\\u00e9\\U0001F600"\n',
    "a = 'C:\\path'\n", 'a = """\nline1\nline2\\\n   joined"""\n', "a = '''\nraw \\n text\n'''\n", "a = 1_000\n", "a = 1__0\n", "a = _1\n",
    "a = 0x1F\nb = 0o17\nc = 0b101\n", "a = +5\nb = -5\n", "a = 01\n", "a = 1.5\nb = -2.5e3\nc = 1e-2\nd = 3.0\n", "a = .5\n", "a = 5.\n",
    "a = inf\nb = -inf\nc = nan\n", "a = true\nb = false\n", "a = True\n", "a = [1, 2, 3]\n", "a = [1, 2,]\n", "a = [\n  1, # one\n  2,\n]\n",
    'a = ["x", \'y\']\n', "a = [[1, 2], [3]]\n", "a = {x = 1, y = 'z'}\n", "a = {x = 1,}\n", "a = {x.y = 1}\n", "[t]\na = 1\n", "[t]\n[t]\n",
    "[a.b]\nx = 1\n[a]\ny = 2\n", "[a]\ny = 2\n[a.b]\nx = 1\n", "a = 1\n[a]\n", "[a]\nb.c = 1\n[a.b]\n", "[a]\nb = {x = 1}\n[a.b.y]\n", "x.y = 1\n[x]\n",
    '["quoted key"]\nk = 1\n', '[a."b c"]\nk = 1\n', '"key with space" = 1\n', "a-b_c = 1\n", "a = 1 # trailing\n", "a = 1 b = 2\n", "a =\n", "= 1\n", "[a\nb = 1\n",
    "[sdr]\nfreq_auto = true\ndevice_args = 'serial=00000001'\nfreq_err_offset = 1536\ntuner_gain = 55\n\n[reception.351]\ndqpsk = true\n",
    "\ufeffa = 1\n", "a = 1\r\nb = 2\r\n", "a = 9223372036854775807\n", "a = '\n'\n", 'a = "\n"\n', 'a = "\\x"\n',
]


@pytest.mark.parametrize("text", CASES)
def test_hand_written_documents(text):
    compare(text)


def random_document(rng):
    keys = ["a", "b", "sdr", "reception", "t99_142", "351", "x-y", "k_1"]
    values = [lambda: rng.randrange(-10 ** 6, 10 ** 6), lambda: rng.choice([0.5, -2.25, 1e10, 3.0, 1e-7]), lambda: rng.choice([True, False]),
              lambda: rng.choice(["", "text", "with \"quote\"", "日本語", "tab\there", "back\\slash"]),
              lambda: [rng.randrange(0, 9) for _ in range(rng.randrange(0, 4))]]

    def fmt(value):
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, str):
            return json.dumps(value, ensure_ascii=False)
        if isinstance(value, list):
            return "[" + ", ".join(fmt(v) for v in value) + "]"
        return repr(value)

    lines = []
    for _ in range(rng.randrange(1, 4)):
        lines.append(f"{rng.choice(keys)} = {fmt(rng.choice(values)())}")
    for _ in range(rng.randrange(0, 4)):
        lines.append(f"[{'.'.join(rng.choice(keys) for _ in range(rng.randrange(1, 3)))}]")
        for _ in range(rng.randrange(0, 4)):
            lines.append(f"{rng.choice(keys)} = {fmt(rng.choice(values)())}")
    return "\n".join(lines) + "\n"


def test_generated_documents():
    rng = random.Random(97)
    for _ in range(600):
        compare(random_document(rng))
