# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's controller_cleanup.exe against core.audio.data_cleanup (inventory, the automatic plan, the clean) and app.data_cleanup_service."""
import json
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_cleanup.exe", NATIVE / "build" / "controller_cleanup.exe",
                        NATIVE / "build" / "Release" / "controller_cleanup.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_cleanup.exe is not built")
sys.path.insert(0, str(APP))

NOW = 1_800_000_000.0   # a fixed "now" for the clean (2027-01-15)


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request).encode("utf-8"), capture_output=True, timeout=120)
    reply = json.loads(result.stdout.decode("utf-8"))
    assert reply["ok"], reply
    return reply["result"]


def build_tree(root, seed):
    rng = random.Random(seed)
    days = [f"2027-01-{d:02d}" for d in rng.sample(range(1, 15), rng.randrange(2, 8))]

    def write(path, size, age):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        stamp = NOW - age
        os.utime(path, (stamp, stamp))

    for day in days:
        compact = day.replace("-", "")
        recent = rng.random() < .25   # some of a day's files are still being written
        for i in range(rng.randrange(0, 4)):
            write(root / "raw" / day / f"c{i}.t98raw", rng.randrange(1, 5000), 60 if recent and i == 0 else rng.randrange(1000, 900000))
            write(root / "edu" / day / f"c{i}.jsonl", rng.randrange(1, 800), rng.randrange(1000, 900000))
            write(root / "rec" / day / f"c{i}.wav", rng.randrange(1, 9000), rng.randrange(1000, 900000))
        if rng.random() < .3:
            write(root / "raw" / f"{compact}_120000_old.t98raw", rng.randrange(1, 300), rng.randrange(1000, 900000))
        if rng.random() < .5:
            for i in range(rng.randrange(1, 3)):
                write(root / "dqpsk" / f"{compact}_1{i}0000" / "a.bin", rng.randrange(1, 4000), 30 if recent else rng.randrange(1000, 900000))
                write(root / "dqpsk" / f"{compact}_1{i}0000" / "sub" / "b.bin", rng.randrange(1, 4000), rng.randrange(1000, 900000))
        if rng.random() < .6:
            write(root / "monitor" / f"usage_{day}.csv", rng.randrange(1, 2000), rng.randrange(1000, 900000))
            write(root / "monitor" / f"sync_{day}.jsonl", rng.randrange(1, 2000), rng.randrange(1000, 900000))
        if rng.random() < .5:
            write(root / "iq_capture" / f"{compact}_093000.cf32", rng.randrange(1, 6000), rng.randrange(1000, 900000))
            write(root / "iq_capture" / f"{compact}_093000.json", 50, rng.randrange(1000, 900000))
        if rng.random() < .4:
            write(root / "gain_compare" / f"gain_compare_{compact}_100000.csv", rng.randrange(1, 900), rng.randrange(1000, 900000))
    (root / "monitor").mkdir(exist_ok=True)
    (root / "monitor" / "usage_other.txt").write_bytes(b"not a log")
    return days


def listing(root):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*"))


@pytest.mark.parametrize("seed", range(40))
def test_the_native_cleanup_follows_the_python(tmp_path, seed):
    from core.audio import data_cleanup as dc
    from app import data_cleanup_service as service
    rng = random.Random(seed * 7 + 1)
    python_root, native_root = tmp_path / "py", tmp_path / "cpp"
    build_tree(python_root, seed)
    build_tree(native_root, seed)
    keep = {kind: rng.choice([0, 0, 1, 2, 3, 7]) for kind in dc.KINDS}
    cap_gb = rng.choice([0.0, 0.0, 0.00001, 0.0001, 0.001])
    cap_kinds = [k for k in service.CAP_KINDS if rng.random() < .7]
    today = rng.choice(["2027-01-15", "2027-01-10", "2027-01-05"])
    policy = dc.CleanupPolicy(keep_days=keep, cap_bytes=int(cap_gb * (1 << 30)), cap_kinds=tuple(cap_kinds))
    reference = dc.ReferenceInventory(dc.DataLayout(python_root))
    plan = dc.plan_auto(reference, policy, today=today)
    selection = [(kind, day) for kind in dc.KINDS for day in reference.days() if reference.targets(kind, day) and rng.random() < .4]
    reply = native(dict(data_dir=str(native_root), now=NOW, today=today, selection=selection,
                        policy=dict(keep_days=keep, cap_gb=cap_gb, cap_kinds=cap_kinds)))
    assert reply["days"] == reference.days()
    for day in reference.days():
        for kind in dc.KINDS:
            usage = reference.usage(kind, day)
            assert reply["usage"][f"{kind}|{day}"] == [usage.count, usage.bytes], (kind, day)
    assert [list(item) for item in plan] == reply["plan"]
    assert reply["preview"] == service.plan_preview(reference, policy, plan)
    assert reply["lines"] == service.plan_lines(reference, plan)
    assert reply["total"] == service.total_text(reference)
    result = dc.clean(dc.DataLayout(python_root), selection,
                      recycle=lambda paths: [shutil.rmtree(p) if os.path.isdir(p) else os.remove(p) for p in paths if os.path.lexists(p)] and 0, now=NOW)
    cleaned = reply["clean"]
    relative = lambda root, paths: sorted(str(Path(p).relative_to(root)) for p in paths)
    assert relative(native_root, cleaned["moved"]) == relative(python_root, result["moved"])
    assert (cleaned["skipped"], cleaned["files"], cleaned["bytes"], cleaned["errors"]) == (result["skipped"], result["files"], result["bytes"], len(result["errors"]))
    assert cleaned["summary"] == service.summary_text(result)
    assert listing(native_root) == listing(python_root)
