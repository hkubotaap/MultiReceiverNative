# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
#
# Based in part on std-t98-tools (https://github.com/tallcat4/std-t98-tools, GPL-3.0, Copyright (C) the std-t98-tools authors).
# Modified in 2026 for MultiReceiverNative (ported to the native C/C++ version, with changes).
# Upstream version: 2026-09-14 (commit 4d2ab5e). Details: compliance/NOTICE_AND_MODIFICATIONS.ja.md
"""交信一覧からの許可の追加・編集・削除と、まとめて許可に追加（画面なし）。

Qt の CallListDialog / RuleEditDialog / BulkRuleDialog（app/usage_monitor_window.py）とネイティブ版の
管理サービスが、同じ初期値・統合・提案・ファイル更新を使う。ファイルは保存されている内容に対して
変更するので、別のツールでの変更を失わない。
"""
from dataclasses import dataclass

from app.usage_monitor import OK, PermitRule, channel_key, evaluate, load_rules, save_rules
from core.crypto.secret_key import format_secret_key, parse_secret_key

RULE_COLUMNS = ("CSM", "UC", "秘話番号", "ch", "秘話", "備考")
RULE_LIST_COLUMNS = RULE_COLUMNS + ("この交信との照合",)
FIELDS = (("CSM", "無線機のCSM"), ("UC", "0〜511。空欄は任意、複数は 12,13"),
          ("秘話番号", "1〜32767。秘話の交信だけ照合。空欄は任意"),
          ("ch", "3R15 などのch名か MHz。空欄は任意、複数は 3R15,3R16"))
SECRET_CHOICES = ("任意", "ON", "OFF")
MERGE_TIP = "UC・秘話番号・chにこの交信の値を追加し、秘話の指定が合わなければ「任意」にします。\n空欄（任意）の項目はそのままです。"
BULK_COLUMNS = ("扱い", "CSM", "既存", "UC", "秘話番号", "ch", "秘話", "備考", "交信数")
BULK_FIELDS = (("UC", 1), ("秘話番号", 2), ("ch", 3), ("秘話ON/OFF", 4))   # name, index into the rule cells
BULK_TIP = ("選んだ交信をCSMごとに1行の許可にまとめ、確認してから一度に追加します。\n"
            "UC・ch・秘話番号は選んだ交信の値をすべて並べ、秘話ON/OFFはそろっていれば指定します。")
ADD, SKIP = "add", "skip"   # bulk actions; an int is "merge into existing rule #n"


def call_rule_cells(call, alias=""):
    """Rule cells that would admit ``call`` exactly (the editor's starting point)."""
    return (call.csm or "", "" if call.user_code is None else str(call.user_code),
            format_secret_key(call.key) if call.encrypted and call.key else "",
            call.channel_label.replace(" CH", ""),
            "" if call.encrypted is None else "ON" if call.encrypted else "OFF", alias)


def merge_call_into_cells(cells, call):
    """Widen a rule's cells so ``call`` also passes; blank (= any) fields stay blank."""
    csm, uc, key, ch, secret, note = cells

    def add(text, value, normalise=str):
        values = [token.strip() for token in str(text).replace("、", ",").split(",") if token.strip()]
        if not values or value is None or normalise(value) in {normalise(v) for v in values}:
            return text
        return ",".join(values + [str(value)])

    uc = add(uc, call.user_code, lambda v: int(v) if str(v).isdigit() else v)
    if call.encrypted and call.key:
        key = add(key, format_secret_key(call.key), parse_secret_key)
    ch = add(ch, call.channel_label.replace(" CH", ""), channel_key)
    if secret not in ("", "任意") and call.encrypted is not None and (secret == "ON") != call.encrypted:
        secret = ""
    return csm, uc, key, ch, secret, note


@dataclass(frozen=True)
class BulkProposal:
    """What the bulk dialog offers for one CSM."""
    cells: tuple            # a new rule admitting all of ``calls``
    calls: tuple
    existing: tuple = ()    # the CSM's current rules

    @property
    def covered(self):
        """Every selected call already passes the existing rules."""
        return bool(self.existing) and all(
            evaluate(call, {call.csm: list(self.existing)}, call.channel_keys)[0] == OK for call in self.calls)

    @property
    def default_action(self):
        if not self.existing:
            return ADD
        if self.covered:
            return SKIP
        return 0 if len(self.existing) == 1 else ADD

    def merged_cells(self, index):
        """Existing rule ``index`` widened so all of ``calls`` pass it."""
        cells = self.existing[index].cells()
        for call in self.calls:
            cells = merge_call_into_cells(cells, call)
        return cells

    def actions(self):
        """[(label, action)] for the 扱い choice, in the dialog's order."""
        merges = [(f"既存の行に統合: {rule_summary(rule)}" if len(self.existing) > 1 else "既存の行に統合", index)
                  for index, rule in enumerate(self.existing)]
        return merges + [("新しい行として追加", ADD), ("追加しない", SKIP)]

    def existing_text(self):
        """(既存 column text, tooltip)."""
        if not self.existing:
            return "なし", "このCSMの許可はまだありません"
        return (f"既存の許可 {len(self.existing)}件" + ("（全件適合）" if self.covered else ""),
                "\n".join(rule_summary(rule) for rule in self.existing))


def bulk_proposals(calls, aliases=None, rules_for=lambda csm: ()):
    """One BulkProposal per CSM, first-seen order."""
    groups = {}
    for call in calls:
        if call.csm:
            groups.setdefault(call.csm, []).append(call)
    proposals = []
    for csm, group in groups.items():
        user_codes = sorted({call.user_code for call in group if call.user_code is not None})
        keys = sorted({call.key for call in group if call.encrypted and call.key})
        channels = []
        for call in group:
            label = call.channel_label.replace(" CH", "")
            if channel_key(label) not in {channel_key(seen) for seen in channels}:
                channels.append(label)
        secrets = {call.encrypted for call in group if call.encrypted is not None}
        secret = "" if len(secrets) != 1 else "ON" if secrets.pop() else "OFF"
        cells = (csm, ",".join(map(str, user_codes)), ",".join(map(format_secret_key, keys)), ",".join(sorted(channels)),
                 secret, (aliases or {}).get(csm, ""))
        proposals.append(BulkProposal(cells, tuple(group), tuple(rules_for(csm))))
    return proposals


def bulk_rule_cells(calls, aliases=None):
    """One proposed rule per CSM admitting all of its ``calls``: [(cells, call count)], first-seen order.

    UC, ch and secret number list every value seen; 秘話 ON/OFF is set only when the calls agree.
    """
    return [(proposal.cells, len(proposal.calls)) for proposal in bulk_proposals(calls, aliases)]


def bulk_intro(proposals, skipped=0):
    calls = sum(len(proposal.calls) for proposal in proposals)
    existing = sum(1 for proposal in proposals if proposal.existing)
    return (f"選んだ交信 {calls}件を、CSMごとに {len(proposals)}行にまとめました。"
            "「扱い」と内容を確認・修正して「実行」を押してください。空欄の項目は照合しません（任意）。"
            + (f"\nすでに許可がある無線機が {existing}台あります。「既存の行に統合」はその行のUC・ch・秘話番号に"
               "今回の値を追記し、「追加しない」は登録しません。" if existing else "")
            + (f"\nCSMが受信できていない交信 {skipped}件は対象外です。" if skipped else ""))


def bulk_operations(proposals, rows, fields):
    """The dialog's edits → [(old, new)] or ValueError with the reasons.

    rows: per proposal (action, (uc, key, ch, secret, note)); fields: {cell index: checked} for BULK_FIELDS
    (an unchecked field is left blank, i.e. any)."""
    operations, errors = [], []
    for row, (proposal, (action, edits)) in enumerate(zip(proposals, rows)):
        if action == SKIP:
            continue
        uc, key, ch, secret, note = edits
        values = {1: uc, 2: key, 3: ch, 4: "" if secret == "任意" else secret}
        try:
            rule = PermitRule.parse(proposal.cells[0], *(values[i] if fields.get(i, True) else "" for i in (1, 2, 3, 4)),
                                    note)
        except ValueError as exc:
            errors.append(f"{row + 1}行目（CSM {proposal.cells[0]}）: {exc}")
            continue
        operations.append((proposal.existing[action] if isinstance(action, int) else None, rule))
    if errors:
        raise ValueError("実行していません。\n" + "\n".join(errors))
    if not operations:
        raise ValueError("すべて「追加しない」になっています。")
    return operations


def rule_summary(rule):
    """Short one-line description of a rule for menus and tooltips."""
    csm, uc, key, ch, secret, note = rule.cells()
    parts = [f"UC{uc}" if uc else "UC任意", f"ch {ch}" if ch else "ch任意",
             f"秘話{secret}" if secret else "秘話任意"] + ([f"鍵{key}"] if key else []) + ([note] if note else [])
    return " / ".join(parts)


def rule_delete_text(rule):
    return " / ".join(f"{name} {value}" for name, value in zip(RULE_COLUMNS, rule.cells()) if value)


def change_rule_file(path, old=None, new=None):
    """Add (old None), replace, or delete (new None) one rule in the rules file → (ok, message)."""
    rules, errors = load_rules(path)
    if errors:
        return False, "許可リストに読み込めない行があるため変更しません: " + " / ".join(errors)
    if old is not None and old not in rules:
        return False, "その許可は見つかりません（ほかで変更された可能性があります）。一覧を更新してください。"
    if new is not None and new in rules and new != old:
        return False, "同じ内容の許可がすでにあります。"
    if old is None:
        rules.append(new.registered_from())
    elif new is None:
        rules.remove(old)
    else:
        index = rules.index(old)
        rules[index] = new.registered_from(rules[index])   # keeps the row's own date
    try:
        save_rules(path, rules)
    except OSError as exc:
        return False, f"保存できませんでした: {exc}"
    verb = "追加" if old is None else "削除" if new is None else "更新"
    return True, f"許可を{verb}しました（CSM {(new or old).csm}）"


def apply_bulk_file(path, operations):
    """Apply [(old, new)] in one save: old None = add ``new``; otherwise replace ``old`` (merge).

    Adds whose rule already exists are skipped. Returns (ok, message)."""
    rules, errors = load_rules(path)
    if errors:
        return False, "許可リストに読み込めない行があるため変更しません: " + " / ".join(errors)
    missing = [old for old, _new in operations if old is not None and old not in rules]
    if missing:
        return False, ("統合先の許可が見つかりません（ほかで変更された可能性があります）: CSM "
                       + "、".join(sorted({old.csm for old in missing})) + "。一覧を更新してやり直してください。")
    added = merged = skipped = 0
    for old, new in operations:
        if old is not None:
            index = rules.index(old)
            if new in rules and new != old:
                del rules[index]          # the merge result already exists: drop the old row
            else:
                rules[index] = new.registered_from(rules[index])
            merged += 1
        elif new in rules:
            skipped += 1
        else:
            rules.append(new.registered_from())
            added += 1
    if not (added or merged):
        return False, "追加する許可はありません（同じ内容がすでにあります）。"
    try:
        save_rules(path, rules)
    except OSError as exc:
        return False, f"保存できませんでした: {exc}"
    parts = [f"{added}件追加" if added else "", f"{merged}件を既存の行に統合" if merged else ""]
    return True, ("許可を" + "・".join(part for part in parts if part) + "しました"
                  + (f"（同じ内容の{skipped}件は省きました）" if skipped else ""))


def report_text(ok, message, changed, verdict_labels):
    """The status line after a change: which verdicts the re-judged calls moved to."""
    if ok and changed:
        moves = {}
        for call in changed:
            moves[verdict_labels[call.verdict]] = moves.get(verdict_labels[call.verdict], 0) + 1
        message += "。判定が変わった交信: " + "、".join(f"{label} {n}件" for label, n in moves.items())
    return message
