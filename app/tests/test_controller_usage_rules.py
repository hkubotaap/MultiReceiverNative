# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""native_ui's controller_usage_rules.exe against app/usage_rule_edit.py: rule cells, merging, the bulk dialog and the rules file changes."""
import json
from pathlib import Path
import random
import shutil
import subprocess
import sys

import pytest

APP = Path(__file__).resolve().parents[1]
NATIVE = APP.parent / "native_ui"
EXE = next((p for p in (NATIVE / "bin" / "controller_usage_rules.exe", NATIVE / "build" / "controller_usage_rules.exe",
                        NATIVE / "build" / "Release" / "controller_usage_rules.exe") if p.is_file()), None)
pytestmark = pytest.mark.skipif(EXE is None, reason="controller_usage_rules.exe is not built")
sys.path.insert(0, str(APP))

CSMS = ["A1", "B2", "C3", "日本局"]
LABELS = ["CH 01", "CH 02", "3R CH15", "3T CH03", "CH 12"]


def native(request):
    result = subprocess.run([str(EXE)], input=json.dumps(request, ensure_ascii=False).encode("utf-8"), capture_output=True, timeout=60)
    return json.loads(result.stdout.decode("utf-8"))


def random_call(rng):
    from app.usage_monitor import CallRecord, channel_key
    label = rng.choice(LABELS)
    frequency = rng.choice([None, 351293750.0, 351306250.0])
    keys = {channel_key(label.replace(" CH", ""))} | ({int(round(frequency))} if frequency else set())
    return CallRecord(rng.randrange(8), label, frequency, 1000.0, 1010.0, rng.choice(CSMS + [None]), rng.choice([None, 1, 2, 3, 5, 100]),
                      rng.choice([None, True, False]), rng.choice([None, 5, 12345, 10 * 32768 + 7]), ended=True,
                      channel_keys=frozenset(keys), key_estimated=rng.random() < .3, data=False)


def call_json(call):
    return dict(label=call.channel_label, csm=call.csm, user_code=call.user_code, encrypted=call.encrypted, key=call.key,
                key_estimated=call.key_estimated, data=call.data, channel_keys=sorted(call.channel_keys, key=str))


def random_cells(rng):
    return [rng.choice(CSMS), rng.choice(["", "1,2", "3", "5,6,7", "100"]), rng.choice(["", "5", "12345", "5,12345", "10-00007"]),
            rng.choice(["", "1", "2,3", "3R15", "12", "351.29375", "3T3"]), rng.choice(["", "ON", "OFF"]), rng.choice(["", "メモ", "a,b"])]


def parse(cells):
    from app.usage_monitor import PermitRule
    return PermitRule.parse(*cells[:4], "" if cells[4] == "任意" else cells[4], cells[5])


def write_rules(path, rng, count):
    from app.usage_monitor import save_rules
    rules = []
    for _ in range(count):
        rule = parse(random_cells(rng))
        if rule not in rules:
            rules.append(rule.registered_from(None, "2026-11-0%d" % rng.randint(1, 9)) if rng.random() < .5 else rule)
    save_rules(path, rules)


def test_cells_merge_summary_and_report():
    from app import usage_rule_edit as ure
    from app.usage_monitor import VERDICT_LABELS
    rng = random.Random(1)
    ops, expected = [], []
    for _ in range(400):
        call, alias, cells = random_call(rng), rng.choice(["", "受付"]), random_cells(rng)
        ops.append(dict(op="call_cells", call=call_json(call), alias=alias))
        expected.append(dict(op="call_cells", cells=list(ure.call_rule_cells(call, alias))))
        ops.append(dict(op="merge", call=call_json(call), cells=cells))
        expected.append(dict(op="merge", cells=list(ure.merge_call_into_cells(cells, call))))
        rule = parse(cells)
        ops.append(dict(op="summary", cells=cells))
        expected.append(dict(op="summary", text=ure.rule_summary(rule), **{"delete": ure.rule_delete_text(rule)}))
    verdicts = [rng.choice(["OK", "VIOLATION", "UNREGISTERED", "UNVERIFIED", "NO_CSM"]) for _ in range(6)]
    from app.usage_monitor import VERDICT_LABELS as labels
    index = ["PENDING", "OK", "VIOLATION", "UNREGISTERED", "UNVERIFIED", "NO_CSM"]
    changed = [type("C", (), dict(verdict=v))() for v in verdicts]
    ops.append(dict(op="report", ok=True, message="許可を更新しました", verdicts=[index.index(v) for v in verdicts]))
    expected.append(dict(op="report", text=ure.report_text(True, "許可を更新しました", changed, labels)))
    ops.append(dict(op="report", ok=False, message="失敗", verdicts=[1]))
    expected.append(dict(op="report", text=ure.report_text(False, "失敗", [], labels)))
    result = native(dict(ops=ops))
    assert result["ok"], result
    assert result["results"] == expected


def test_single_rule_changes_match(tmp_path):
    from app import usage_rule_edit as ure
    rng = random.Random(2)
    left, right = tmp_path / "py.csv", tmp_path / "cpp.csv"
    write_rules(left, rng, 6)
    shutil.copy(left, right)
    seen = {"ok": 0, "no": 0}
    for _ in range(120):
        from app.usage_monitor import load_rules
        rules, _errors = load_rules(left)
        kind = rng.choice(["add", "edit", "delete", "edit_missing"])
        old_cells = list(rules[rng.randrange(len(rules))].cells()) if rules and kind != "add" else None
        new_cells = None if kind == "delete" else random_cells(rng)
        if rng.random() < .15 and rules and kind == "edit":
            new_cells = list(rules[rng.randrange(len(rules))].cells())   # a duplicate
        if kind == "edit_missing":
            old_cells = random_cells(rng)
        old = parse(old_cells) if old_cells else None
        new = parse(new_cells) if new_cells else None
        want = ure.change_rule_file(left, old, new)
        got = native(dict(ops=[dict(op="change", path=str(right), old=old_cells, new=new_cells)]))["results"][0]
        assert (got["ok"], got["message"]) == want, (kind, old_cells, new_cells)
        assert left.read_bytes() == right.read_bytes()
        seen["ok" if want[0] else "no"] += 1
    assert seen["ok"] and seen["no"], seen


def bulk_rows(rng, proposals):
    rows = []
    for proposal in proposals:
        choices = [str(action) for _label, action in proposal.actions()]
        rows.append(dict(action=rng.choice(choices), edits=[rng.choice(["", "1,2", "9", "3", "5,6", "1,2", "abc" if rng.random() < .1 else ""]),
                                                               rng.choice(["", "5", "12345", "5,12345", "99999" if rng.random() < .1 else ""]),
                                                               rng.choice(["", "3R15", "1,2", "12"]), rng.choice(["任意", "ON", "OFF"]), rng.choice(["", "備考"])]))
    return rows


@pytest.mark.parametrize("seed", range(24))
def test_bulk_dialog_matches(seed, tmp_path):
    from app import usage_rule_edit as ure
    from app.usage_monitor import load_rules
    rng = random.Random(100 + seed)
    left, right = tmp_path / "py.csv", tmp_path / "cpp.csv"
    write_rules(left, rng, rng.randint(0, 7))
    shutil.copy(left, right)
    calls = [random_call(rng) for _ in range(rng.randint(2, 12))]
    aliases = {"A1": "受付", "日本局": "倉庫"}
    rules, _ = load_rules(left)
    proposals = ure.bulk_proposals(calls, aliases, lambda csm: [r for r in rules if r.csm == csm])
    shown = []
    for p in proposals:
        text, tip = p.existing_text()
        actions = p.actions()
        shown.append(dict(cells=list(p.cells), existing=text, tip=tip, actions=[[label, str(action)] for label, action in actions],
                          default=str(p.default_action),
                          merged={str(action): list(p.merged_cells(action) if isinstance(action, int) else p.cells) for _l, action in actions},
                          calls=len(p.calls)))
    skipped = sum(1 for c in calls if not c.csm)
    rows = bulk_rows(rng, proposals)
    fields = {1: rng.random() < .8, 2: rng.random() < .8, 3: rng.random() < .8, 4: rng.random() < .8}
    got = native(dict(ops=[dict(op="bulk", path=str(right), calls=[call_json(c) for c in calls], aliases=aliases, skipped=skipped, rows=rows,
                                fields={str(k): v for k, v in fields.items()})]))["results"][0]
    assert got["proposals"] == shown
    assert got["intro"] == ure.bulk_intro(proposals, skipped)
    parsed = []
    for proposal, row in zip(proposals, rows):
        choices = {str(action): action for _l, action in proposal.actions()}
        parsed.append((choices[row["action"]], tuple(row["edits"])))
    try:
        operations = ure.bulk_operations(proposals, parsed, fields)
        want = ure.apply_bulk_file(left, operations)
    except ValueError as error:
        want = (False, str(error))
    assert (got["ok"], got["message"]) == want
    assert left.read_bytes() == right.read_bytes()
