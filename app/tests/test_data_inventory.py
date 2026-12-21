"""core.ui.watch_logic's data-folder scan (C) against core/audio/data_cleanup.Inventory (Python)."""
import os
import random
import time
from pathlib import Path

import pytest

from core.audio import data_cleanup as dc
from core.ui import watch_logic as native

pytestmark = pytest.mark.skipif(not native.inventory_available(), reason="protocol_core has no inventory scan")


def touch(path, size, age_days, rng):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    moment = time.time() - age_days * 86400 - rng.random() * 3600
    os.utime(path, (moment, moment))


def build_tree(root, rng):
    layout = dc.DataLayout(root)
    days = [time.strftime("%Y-%m-%d", time.localtime(time.time() - n * 86400)) for n in range(9)]
    stamps = [d.replace("-", "") for d in days]
    for index, day in enumerate(days):
        for k in range(rng.randrange(0, 6)):
            touch(Path(layout.raw) / day / f"{stamps[index]}_{k:02d}_351.2_000001.t98raw", rng.randrange(1, 500), index, rng)
            touch(Path(layout.edu) / day / f"{stamps[index]}_{k:02d}.JSONL", rng.randrange(1, 300), index, rng)   # case-insensitive ext
            touch(Path(layout.rec) / day / f"{stamps[index]}_{k:02d}.wav", rng.randrange(1, 900), index, rng)
            touch(Path(layout.rec) / day / "notes.txt", 5, index, rng)                              # not counted, still summed
        touch(Path(layout.raw) / day / "sub" / "deep" / f"{stamps[index]}_x.t98raw", 7, index, rng)
        if rng.random() < .5:
            touch(Path(layout.raw) / f"{stamps[index]}_000000_loose.t98raw", 11, index, rng)        # an old flat layout
        touch(Path(layout.monitor) / f"usage_{day}.csv", rng.randrange(1, 90), index, rng)
        touch(Path(layout.monitor) / f"sync_{day}.jsonl", rng.randrange(1, 90), index, rng)
        touch(Path(layout.monitor) / f"usage_{day}.csv.bak", 3, index, rng)                          # not a log
        touch(Path(layout.iq_capture) / f"{stamps[index]}_101010_trig.cf32", rng.randrange(1, 400), index, rng)
        touch(Path(layout.iq_capture) / f"{stamps[index]}_101010_trig.cf32.json", 4, index, rng)
        touch(Path(layout.iq_capture) / f"{stamps[index]}_101010_trig.cf32.JSON", 4, index, rng)
        touch(Path(layout.gain_compare) / f"gain_compare_{stamps[index]}_101010.csv", rng.randrange(1, 50), index, rng)
        session = Path(layout.dqpsk) / f"{stamps[index]}_101010_351.1MHz"
        touch(session / "metadata.json", 20, index, rng)
        touch(session / "channel.cf32", rng.randrange(1, 600), index, rng)
    (Path(layout.raw) / "not-a-day").mkdir(parents=True)
    touch(Path(layout.raw) / "not-a-day" / "x.t98raw", 1, 1, rng)
    touch(Path(layout.iq_capture) / "readme.txt", 1, 1, rng)
    return layout


def describe(inventory):
    out = {}
    for key, entries in inventory.entries.items():
        out[key] = [(e.path, e.bytes, e.count, e.newest, sorted(e.files)) for e in entries]
    return out, dict(inventory.audio_counts)


def test_inventory_matches_the_reference(tmp_path):
    layout = build_tree(tmp_path / "data", random.Random(81))
    reference, mine = dc.ReferenceInventory(layout), dc.Inventory(layout)
    assert type(mine).__name__ == "NativeInventory"
    assert describe(mine) == describe(reference)
    assert list(mine.entries) == list(reference.entries)        # the same order of units
    assert mine.days() == reference.days()
    for kind in dc.KINDS:
        for day in reference.days():
            assert mine.usage(kind, day) == reference.usage(kind, day)
    assert mine.total_bytes() == reference.total_bytes()


def test_selection_plan_and_clean_match(tmp_path):
    rng = random.Random(83)
    layout = build_tree(tmp_path / "data", rng)
    reference, mine = dc.ReferenceInventory(layout), dc.Inventory(layout)
    days = reference.days()
    selection = [(kind, day) for kind in dc.KINDS for day in days if rng.random() < .5]
    assert dc.selection_paths(mine, selection) == dc.selection_paths(reference, selection)
    policy = dc.CleanupPolicy(keep_days={"recordings": 3, "dqpsk": 2, "monitor": 0, "wav": 0, "iq": 5}, cap_bytes=2000)
    assert dc.plan_auto(mine, policy) == dc.plan_auto(reference, policy)
    import shutil

    def remove(paths):   # stands in for the recycle bin: really removes, so the units count as moved
        for path in paths:
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        return 0

    result = dc.clean(layout, selection, recycle=remove)
    assert result["errors"] == [] and result["files"] > 0
    assert describe(dc.Inventory(layout)) == describe(dc.ReferenceInventory(layout))   # and the scans agree afterwards too


@pytest.mark.skipif(not os.path.isdir(r"D:\ai\DCR_Receiver\data"), reason="no real data folder here")
def test_real_data_matches():
    layout = dc.DataLayout(r"D:\ai\DCR_Receiver\data")
    reference, mine = dc.ReferenceInventory(layout), dc.Inventory(layout)
    cutoff = time.time() - 900   # the receiver is writing: judge the units that are not being appended to
    quiet = lambda inventory: {key: [(e.path, e.bytes, e.count, e.newest) for e in entries if e.newest < cutoff]
                               for key, entries in inventory.entries.items()}
    assert quiet(mine) == quiet(reference)
