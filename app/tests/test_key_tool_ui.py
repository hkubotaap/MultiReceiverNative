# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Listening workflow: candidate identity, input safety, seek and stale results."""
import threading
from types import SimpleNamespace

import numpy as np
import pytest

key_tool = pytest.importorskip("key_tool")


@pytest.fixture
def tool(tk_root, tmp_path, monkeypatch):
    monkeypatch.setattr(key_tool, "load_config", lambda: {})
    monkeypatch.setattr(key_tool, "save_config", lambda cfg: None)
    monkeypatch.setattr(key_tool, "RECORDING_KEYS_JSON", str(tmp_path / "recording_keys.json"))
    monkeypatch.setattr(key_tool, "RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.setattr(key_tool.KeyTool, "_refresh_files", lambda self: None)
    monkeypatch.setattr(key_tool.KeyTool, "_prewarm", staticmethod(lambda: None))
    monkeypatch.setattr(key_tool.KeyTool, "_prewarm_vf", lambda self: None)
    # Reuse the session's Tcl interpreter (repeated Windows Tk creation is
    # unreliable); each workflow still gets an independent top-level window.
    monkeypatch.setattr(key_tool.tk.Tk, "__init__", lambda self: key_tool.tk.Toplevel.__init__(self, tk_root))
    monkeypatch.setattr(key_tool.KeyTool, "_setup", key_tool.tk.BaseWidget._setup, raising=False)
    window = key_tool.KeyTool()
    window.attributes("-alpha", 0.0)
    window.update()
    yield window
    window._search_gen += 1
    def descendants(widget):
        yield widget
        for child in widget.winfo_children():
            yield from descendants(child)
    owners = {command: widget for widget in descendants(window) for command in (widget._tclCommands or [])}
    for timer in window.tk.splitlist(window.tk.call("after", "info")):
        command = str(window.tk.call("after", "info", timer)[0])   # a ttk progressbar timer is a Tcl list
        if command in owners:
            owners[command].after_cancel(timer)
    key_tool.tk.BaseWidget.destroy(window)


def loaded(tool):
    tool.frames = [[bytes(9)] * 4]
    tool.freq, tool.csm, tool.curpath = 351200000, "200100002", "sample.t98raw"
    tool._loaded_uc = 0
    tool._update_key_target()


def test_candidate_numeric_sort_and_refresh_preserve_the_selected_key(tool):
    loaded(tool)
    rows = [(100, .4, 2.0, None), (9, .8, 10.0, .6), (20, .7, -1.0, .2)]
    tool.candlist.show(rows, checked=True, pending=True)
    tree = tool.candlist.tree
    tree.selection_set("9")
    tool.update()
    assert tool.keyvar.get() == 9
    tool.candlist.sort("key")
    assert tree.get_children() == ("9", "20", "100")
    tool.candlist.sort("score")
    assert tree.get_children() == ("9", "100", "20")
    tool.candlist.sort("speech")
    assert tree.get_children() == ("9", "20", "100")  # unknown values stay last
    tool.candlist.show([(100, .9, 3.0, .7), rows[1], rows[2]], checked=True)
    assert tool.candlist.selected_key() == 9
    calls = []
    tool._play_key = lambda key: calls.append(key)
    assert tool._on_cand() == "break"
    assert calls == [9]
    assert "9" in tool.key_target.cget("text")
    tool.keyvar.set(20)
    tool.candlist.show(rows, checked=True)
    tool._candidate_selected()
    tool.update()
    assert tool.keyvar.get() == 20  # background verification must not undo manual input


def test_key_input_rejects_invalid_pastes_and_empty_key_cannot_be_saved(tool, monkeypatch):
    loaded(tool)
    saved = []
    monkeypatch.setattr(key_tool, "set_manual_key", lambda *args: saved.append(args))
    tool._redecode = lambda: None
    for invalid in ("abc", "1.5", "-1", "32768", "１２３"):
        tool.key_input.delete(0, "end")
        tool.key_input.insert(0, invalid)
        assert tool.key_input.get() == ""
        tool._restore_with_csm()
    assert saved == []
    assert str(tool.restore_btn.cget("state")) == "disabled"
    tool.key_input.insert(0, "32767")
    tool._restore_with_csm()
    assert saved == [("200100002", 351200000, 32767)]
    assert str(tool.restore_btn.cget("state")) == "normal"
    assert "再デコード" in tool.key_target.cget("text")


def test_log_is_read_only_but_new_messages_remain_visible(tool):
    tool._msg("探索完了")
    tool.log.insert("end", "user edit")
    assert str(tool.log.cget("state")) == "disabled"
    assert tool.log.get("1.0", "end").strip() == "探索完了"
    assert tool.statusvar.get() == "探索完了"
    tool._show_log()
    tool.update()
    assert tool.workspace_tabs.select() == str(tool.details_page)
    assert tool.details_tabs.select() == str(tool.logs_page)
    assert tool.log.winfo_ismapped()


def test_live_mode_disables_all_inapplicable_options(tool):
    tool.livevar.set(False)
    tool._sync_live_widgets()
    assert all(str(check.cget("state")) == "disabled" for check in tool.live_opt_checks.values())
    assert str(tool.crccb.cget("state")) == "readonly"
    tool.livevar.set(True)
    tool._sync_live_widgets()
    assert all(str(check.cget("state")) == "normal" for check in tool.live_opt_checks.values())
    assert str(tool.crccb.cget("state")) == "disabled"


def test_filter_clear_labels_match_the_date_and_quality_behavior(tool):
    date = tool._filters["date"]
    tool._filters["freq"] = ("inc", {351275000})
    tool.hidelowvar.set(True)
    tool.clear_filters_btn.invoke()
    assert tool._filters == {"date": date}
    assert tool.hidelowvar.get()
    tool._clear_filters()
    assert tool._filters == {}
    assert not tool.hidelowvar.get()
    assert tool.datevar.get() == "全日"


def test_transport_uses_entered_key_and_only_pauses_matching_audio(tool):
    loaded(tool)
    tool._play_pcm = np.zeros(8000, np.int16)
    tool._last_key, tool._last_key_path = 9, tool.curpath
    calls = []
    tool._play = SimpleNamespace(playing=False, toggle=lambda: calls.append("toggle"))
    tool._ensure_player = lambda: True
    tool._play_key = lambda key: calls.append(key)
    tool.keyvar.set(20)
    tool._toggle_play()
    assert calls == [20]
    tool.keyvar.set(9)
    tool._toggle_play()
    assert calls == [20, "toggle"]


def test_playhead_updates_do_not_seek_or_restart_audio(tool):
    loaded(tool)
    tool._play_pcm = np.zeros(16000, np.int16)
    tool._play = SimpleNamespace(available=True, position_sec=lambda: 1.0, duration=lambda: 2.0)
    fractions = []
    tool._seek_fraction = fractions.append
    tool._update_time()
    assert tool.seekvar.get() == 50
    assert fractions == []
    tool._seek_scale("25")
    assert fractions == [.25]


def test_cancelled_search_cannot_apply_a_queued_result_to_another_recording(tool, monkeypatch):
    loaded(tool)
    tool.cracker = object()
    queued = []
    shown = []
    tool._post = queued.append
    tool._show_candidates = lambda *args: shown.append(args)
    monkeypatch.setattr(key_tool, "build_all_blocks", lambda frames: [1])
    monkeypatch.setattr(key_tool, "search_candidates", lambda *args, **kw: [(9, .8, 2.0)])
    tool._search_gen = 1
    tool._search_bg(False, False, False, False, 1, tool.frames, tool.freq, 0)
    assert len(queued) == 1
    tool._cancel_search()
    tool.curpath = "another.t98raw"
    for callback in queued:
        callback()
    assert shown == []
    assert not tool._search_busy


def test_switch_during_inflight_search_discards_its_candidates(tool, monkeypatch):
    loaded(tool)
    tool.cracker = object()
    entered, release = threading.Event(), threading.Event()
    queued, shown = [], []
    tool._post = queued.append
    tool._show_candidates = lambda *args: shown.append(args)
    monkeypatch.setattr(key_tool, "build_all_blocks", lambda frames: [1])
    def search(*args, **kwargs):
        entered.set()
        assert release.wait(3)
        return [(9, .8, 2.0)]
    monkeypatch.setattr(key_tool, "search_candidates", search)
    tool._search_gen = 1
    worker = threading.Thread(target=tool._search_bg, args=(False, False, False, False, 1, tool.frames, tool.freq, 0))
    worker.start()
    try:
        assert entered.wait(1)
        tool._search_gen += 1
        tool.curpath = "another.t98raw"
    finally:
        release.set()
        worker.join(3)
    assert not worker.is_alive()
    assert queued == shown == []


@pytest.mark.parametrize("geometry", ["1240x780", "1040x680"])
def test_workflow_tabs_fit_without_vertical_scrolling_and_keep_playback_visible(tool, geometry):
    loaded(tool)
    tool.info.configure(text="351.27500MHz  3R CH13  CSM: 200100002（サンプル局）\n125フレーム  10.00秒  CRC: 92%\nユーザコード(UC): 12  メーカ: 3")
    tool.geometry(geometry)
    tool.update()
    tool.pane.sashpos(0, 900)
    tool._clamp_sash()
    tool.update()
    assert tool.pane.winfo_width() - tool.pane.sashpos(0) >= 540
    panel = tool.right_panel
    for page in (tool.listen_page, tool.quality_page, tool.analysis_page, tool.details_page):
        tool.workspace_tabs.select(page)
        tool.update()
        assert panel.canvas.yview() == (0.0, 1.0)
        assert tool.playbtn.winfo_ismapped() and tool.seekbar.winfo_ismapped()
        assert tool.key_input.winfo_ismapped()
        assert bool(tool.seek.winfo_ismapped()) == (page == tool.listen_page)
        assert bool(tool.candlist.tree.winfo_ismapped()) == (page == tool.analysis_page)
        if page == tool.analysis_page:
            assert tool.restore_btn.winfo_width() >= tool.restore_btn.winfo_reqwidth()
            assert tool.restore_btn.winfo_rooty() + tool.restore_btn.winfo_height() <= panel.canvas.winfo_rooty() + panel.canvas.winfo_height()
    tool._show_log()
    tool.update()
    assert tool.log.winfo_ismapped()


def test_starting_search_opens_candidates_without_changing_audio_settings(tool, monkeypatch):
    loaded(tool)
    tool.workspace_tabs.select(tool.listen_page)
    tool.volvar.set(75)
    audio_settings = (tool.volvar.get(), tool.normvar.get(), tool.livevar.get())
    monkeypatch.setattr(key_tool.independent_ambe, "available", lambda: False)
    monkeypatch.setattr(key_tool.threading, "Thread", lambda **kw: SimpleNamespace(start=lambda: None))
    tool._search()
    tool.update()
    assert tool.workspace_tabs.select() == str(tool.analysis_page)
    assert tool._search_busy
    assert (tool.volvar.get(), tool.normvar.get(), tool.livevar.get()) == audio_settings
    tool._cancel_search()


@pytest.mark.parametrize("page", ["listen_page", "quality_page", "details_page"])
def test_autoplay_key_search_preserves_tab_and_plays_result(tool, monkeypatch, page):
    loaded(tool)
    tool.secret = True
    tool.keyvar.set(0)
    current_page = getattr(tool, page)
    tool.workspace_tabs.select(current_page)
    searches, played = [], []
    monkeypatch.setattr(key_tool.independent_ambe, "available", lambda: False)
    monkeypatch.setattr(key_tool.threading, "Thread",
                        lambda **kw: SimpleNamespace(start=lambda: searches.append(kw)))
    monkeypatch.setattr(tool, "_play_key", lambda key: played.append(key))

    tool._autoplay_loaded()
    tool.update()
    assert tool.workspace_tabs.select() == str(current_page)
    assert tool._search_busy
    assert searches[0]["args"][1] is True  # keep autoplay enabled for the search result

    tool._show_candidates("sample", 10, [(123, .8, 2.0, None)], False, False, True, False)
    tool.update()
    assert played == [123]
    assert tool.workspace_tabs.select() == str(current_page)
    assert not tool._search_busy


def test_progress_shows_stage_counts_without_switching_tabs_and_rejects_stale_events(tool):
    from core.secret.recording_search import SearchProgress
    loaded(tool)
    tool.workspace_tabs.select(tool.listen_page)
    tool._search_gen = 7
    tool._set_search_state(True, "確認中")
    tool._search_started = key_tool.time.perf_counter()
    tool._apply_search_progress(7, SearchProgress("quality", "正常な音声を確認中", 32, 72, .1))
    assert tool.workspace_tabs.select() == str(tool.listen_page)
    assert "32/72" in tool.search_stage.cget("text")
    assert "32/72" in tool.statusvar.get()
    assert str(tool.progress.cget("mode")) == "determinate"
    tool._update_time()
    assert "32/72" in tool.search_stage.cget("text")
    tool._cancel_search()
    before = tool.statusvar.get(), tool.search_stage.cget("text")
    tool._apply_search_progress(7, SearchProgress("pool", "古い要求", 1, 8, .2))
    assert (tool.statusvar.get(), tool.search_stage.cget("text")) == before


def test_stop_cancels_pending_automatic_search_result(tool):
    loaded(tool)
    tool._search_gen = 7
    tool._set_search_state(True, "探索中")
    tool._stop_play()
    assert tool._search_gen == 8 and not tool._search_busy


def test_support_recording_is_explicitly_selected_and_played_even_outside_current_list(tool, tmp_path, monkeypatch):
    from recording_test_helpers import write_recording
    from recording_test_helpers import speech
    record = write_recording(tmp_path, 12345, speech(10))
    opened = []
    monkeypatch.setattr(tool, "_on_file", lambda event, autoplay=False: opened.append((tool.files[tool.filelist.index(key_tool.tk.ACTIVE)], autoplay)))
    tool._preview_support_recording(str(record["path"]))
    assert opened == [(str(record["path"]), True)]
    assert tool.filelist.curselection() == (0,)


def test_codec_comparison_opens_selected_recording_with_current_key(tool, monkeypatch):
    import codec_compare_window
    opened = []
    monkeypatch.setattr(codec_compare_window, "CodecCompareWindow", lambda master, **kw: opened.append((master, kw)))
    monkeypatch.setattr(tool.filelist, "selected_paths", lambda _files: ["chosen.t98raw"])
    monkeypatch.setattr(key_tool, "_edu_path", lambda base: base + ".jsonl")
    tool.curpath = "playing.t98raw"
    tool.keyvar.set(123)
    tool._open_codec_comparison()
    assert opened[0][0] is tool
    assert opened[0][1] == {"raw_path": "chosen.t98raw", "edu_path": "chosen.jsonl", "key_var": tool.keyvar}


def test_four_burst_library_search_autoplays_the_decoded_key(tool, tmp_path, monkeypatch):
    from core.crypto.secret_key import pack_secret_key
    from post_decode import read_raw
    from recording_test_helpers import write_recording
    from recording_test_helpers import speech, cracker_for

    loaded(tool)
    plain, key = speech(4), pack_secret_key(10, 12345)
    record = write_recording(tmp_path, key, plain)
    tool.freq, tool.frames, tool.csm, tool.secret = read_raw(record["path"])
    tool.cracker = cracker_for(plain)
    tool._post = lambda fn: fn()
    played = []
    tool._play_key = played.append
    tool._search_gen = 1
    tool._search_bg(False, True, False, False, 1, tool.frames, tool.freq, 0)
    assert played == [key]
    assert tool.keyvar.get() == key
    assert str(key) in tool.candlist.tree.get_children()
    assert not tool.cracker.model_calls


@pytest.mark.parametrize("maker,secret,key,cached,search", [
    (34, True, 12345, False, True),
    (34, None, 12345, False, True),
    (34, None, 0, False, True),
    (None, None, 0, False, True),
    (34, False, 0, False, False),
    (34, True, 12345, True, False),
    (34, True, "10-12345", False, True),
    (3, True, 12345, False, True),
    (None, True, 12345, False, True),
])
def test_autoplay_prioritizes_registered_key_check_and_reuses_verified_cache(
        tool, monkeypatch, maker, secret, key, cached, search):
    loaded(tool)
    key = key_tool.parse_secret_key(key)
    tool.secret, tool._loaded_maker, tool._loaded_cached = secret, maker, cached
    tool.keyvar.set(key)
    searches, played = [], []
    monkeypatch.setattr(tool, "_search", lambda **kwargs: searches.append(kwargs))
    monkeypatch.setattr(tool, "_play_key", played.append)
    tool._autoplay_loaded()
    expected = dict(pool=False, autoplay=True)
    if key:
        expected["preferred_key"] = key
    assert searches == ([expected] if search else [])
    assert played == ([] if search else [key])


@pytest.mark.parametrize("binding", ["csm", "user", "freq_hz"])
@pytest.mark.parametrize("count,series,registered", [
    (4, 1, "12345"), (10, 10, "12345"), (4, 15, "12345"),
    (10, 0, "12345"), (10, 10, "10-12345"),
])
def test_maker34_double_click_checks_binding_then_searches_and_reuses_verified_key(
        tool, tmp_path, monkeypatch, binding, count, series, registered):
    import json
    import time
    from core.crypto.secret_key import pack_secret_key
    from core.secret.recording_keys import RecordingKeyCache
    from recording_test_helpers import write_recording
    from recording_test_helpers import speech, cracker_for

    plain, key = speech(count), pack_secret_key(series, 12345)
    record = write_recording(tmp_path, key, plain)
    path = str(record["path"])
    edu = tmp_path / "edu"
    edu.mkdir()
    row = dict(type="frame", F=1, rich=dict(parityOK=True, M=3),
               sacch=dict(crcOK=True, userCode=12, makerCode=34), missed=0)
    (edu / (record["base"] + ".jsonl")).write_text(
        (json.dumps(row) + "\n") * count, encoding="utf-8")
    monkeypatch.setattr(key_tool, "EDU_DIR", str(edu))
    manual = tmp_path / "manual_keys.csv"
    cells = dict(csm="", freq_hz="", key=registered, user="")
    cells[binding] = dict(csm=record["csm"], user=12, freq_hz=record["freq"])[binding]
    manual.write_text("csm,freq_hz,key,user\n" + ",".join(map(str, cells.values())) + "\n",
                      encoding="utf-8")
    original_manual = manual.read_bytes()
    monkeypatch.setattr(key_tool, "MANUAL_KEYS_CSV", str(manual))
    tool.cracker = cracker_for(plain)
    stages = []
    check, search = tool.cracker.check_recording_key, tool.cracker.search_all_series
    def check_key(*args, **kwargs):
        stages.append("registered")
        return check(*args, **kwargs)
    def search_all(*args, **kwargs):
        stages.append("blind")
        return search(*args, **kwargs)
    monkeypatch.setattr(tool.cracker, "check_recording_key", check_key)
    monkeypatch.setattr(tool.cracker, "search_all_series", search_all)
    monkeypatch.setattr(key_tool.independent_ambe, "available", lambda: True)
    monkeypatch.setattr(key_tool, "verify_candidates",
                        lambda frames, candidates: [(*candidate, .8) for candidate in candidates])
    tool.files = [path]
    tool.filelist.insert(key_tool.tk.END, key_tool.recording_row(path, record["seconds"]))
    monkeypatch.setattr(tool.filelist, "nearest", lambda y: 0)
    played = []
    monkeypatch.setattr(tool, "_play_key", played.append)

    def double_click(expected):
        tool._on_file_dclick(SimpleNamespace(y=30))
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            tool.update()
            if len(played) == expected and not tool._search_busy and not tool._loading_path:
                break
            time.sleep(.01)
        assert played == [key] * expected, tool.log.get("1.0", "end")

    double_click(1)
    assert stages == (["registered"] if key_tool.parse_secret_key(registered) == key
                      else ["registered", "blind"])
    assert tool._loaded_maker == 34
    assert tool.keyvar.get() == key
    assert tool._key_cache.lookup(path, record["freq"], 12, tool._loaded_stamp) == key
    assert manual.read_bytes() == original_manual

    monkeypatch.setattr(tool, "_search", lambda **kwargs: pytest.fail("verified recording searched again"))
    double_click(2)  # already loaded
    tool._key_cache = RecordingKeyCache(key_tool.RECORDING_KEYS_JSON)
    tool.curpath = None
    double_click(3)  # reload with the original standard binding still present
    assert tool._loaded_cached
    assert f"キャッシュ鍵={key_tool.format_secret_key(key)}" in tool.log.get("1.0", "end")


def test_registered_key_with_low_speech_score_falls_back_to_search(tool, monkeypatch):
    loaded(tool)
    tool._post = lambda fn: fn()
    tool._search_gen = 1
    tool.cracker = SimpleNamespace(check_recording_key=lambda *args: dict(
        accepted=True, key=42, candidates=[dict(key=42, match=1., score=20.)]))
    played, stages = [], []
    monkeypatch.setattr(tool, "_play_key", played.append)
    monkeypatch.setattr(key_tool, "build_all_blocks", lambda frames: frames)
    def search(cracker, blocks, **kwargs):
        stages.append("blind")
        cracker.last_series_result = dict(accepted=True, key=301)
        return [(301, 1., 20.)]
    def verify(frames, candidates):
        stages.append(candidates[0][0])
        return [(*candidate, .2 if candidate[0] == 42 else .8) for candidate in candidates]
    monkeypatch.setattr(key_tool, "search_candidates", search)
    monkeypatch.setattr(key_tool, "verify_candidates", lambda frames, candidates: verify(frames, candidates) if candidates else [])
    tool._search_bg(False, True, False, True, 1, tool.frames, tool.freq, 0, preferred_key=42)
    assert played == [301]
    assert stages == [42, "blind", 301]


def test_switch_during_registered_key_check_discards_result(tool, monkeypatch):
    loaded(tool)
    tool._post = lambda fn: fn()
    tool._search_gen = 1
    def check(*args):
        tool._search_gen += 1
        return dict(accepted=False)
    tool.cracker = SimpleNamespace(check_recording_key=check)
    monkeypatch.setattr(key_tool, "build_all_blocks", lambda frames: frames)
    monkeypatch.setattr(key_tool, "search_candidates", lambda *args, **kwargs: pytest.fail("stale search"))
    monkeypatch.setattr(tool, "_show_candidates", lambda *args: pytest.fail("stale result"))
    tool._search_bg(False, True, False, False, 1, tool.frames, tool.freq, 0, preferred_key=42)


def test_double_click_retries_same_ch_uc_after_insufficient_single_call(tool, monkeypatch):
    loaded(tool)
    selected, pooled = tool.frames, [[bytes([1]) * 9] * 4] * 10
    tool.cracker = SimpleNamespace()
    tool._post = lambda fn: fn()
    tool._search_gen = 1
    played, verified, scopes = [], [], []
    tool._play_key = played.append
    monkeypatch.setattr(key_tool, "build_all_blocks", lambda frames: frames)

    def search(cracker, blocks, **kwargs):
        accepted = blocks is pooled
        cracker.last_series_result = dict(accepted=accepted, key=301 if accepted else None)
        return [(301, 1., 12.)] if accepted else []

    def gather(freq, uc, budget, **kwargs):
        scopes.append((freq, uc, kwargs))
        return pooled, 2, 2

    def verify(frames, candidates):
        verified.append(frames)
        return [(*candidate, .8) for candidate in candidates]

    monkeypatch.setattr(key_tool, "search_candidates", search)
    monkeypatch.setattr(key_tool, "gather_pool_frames", gather)
    monkeypatch.setattr(key_tool, "verify_candidates", verify)
    tool._search_bg(False, True, False, True, 1, selected, tool.freq, 0)
    assert played == [301]
    assert tool.frames is selected and all(frames is selected for frames in verified)
    assert scopes == [(tool.freq, 0, {"secret_only": True, "summary_for": tool._edu_summary})]


@pytest.mark.parametrize("autoplay,uc,pool_accepted", [
    (False, 0, True), (True, None, True), (True, 0, False)])
def test_double_click_pool_keeps_manual_scope_and_rejects_ambiguous_keys(
        tool, monkeypatch, autoplay, uc, pool_accepted):
    loaded(tool)
    selected, pooled = tool.frames, [[bytes([1]) * 9] * 4] * 10
    tool.cracker = SimpleNamespace()
    tool._post = lambda fn: fn()
    tool._search_gen = 1
    played, gathered = [], []
    tool._play_key = played.append
    monkeypatch.setattr(key_tool, "build_all_blocks", lambda frames: frames)

    def search(cracker, blocks, **kwargs):
        accepted = blocks is pooled and pool_accepted
        cracker.last_series_result = dict(accepted=accepted, key=301 if accepted else None)
        return [(301, .5, 3.)]  # suggestions are not an accepted verdict

    def gather(*args, **kwargs):
        gathered.append(args)
        return pooled, 2, 2

    monkeypatch.setattr(key_tool, "search_candidates", search)
    monkeypatch.setattr(key_tool, "gather_pool_frames", gather)
    tool._search_bg(False, autoplay, False, False, 1, selected, tool.freq, uc)
    assert played == []
    assert bool(gathered) is (autoplay and uc is not None)


def test_switch_during_automatic_pool_search_discards_result(tool, monkeypatch):
    loaded(tool)
    tool.cracker = SimpleNamespace(last_series_result=dict(accepted=False))
    tool._post = lambda fn: fn()
    tool._search_gen = 1
    shown = []
    tool._show_candidates = lambda *args: shown.append(args)
    monkeypatch.setattr(key_tool, "build_all_blocks", lambda frames: frames)
    monkeypatch.setattr(key_tool, "search_candidates", lambda *args, **kwargs: [])

    def gather(*args, **kwargs):
        tool._search_gen += 1
        return tool.frames, 2, 2

    monkeypatch.setattr(key_tool, "gather_pool_frames", gather)
    tool._search_bg(False, True, False, False, 1, tool.frames, tool.freq, 0)
    assert shown == []


def test_manual_pool_uses_channel_and_uc_even_without_csm(tool, monkeypatch):
    loaded(tool)
    tool.csm = ""
    tool.cracker = object()
    tool._post = lambda fn: fn()
    tool._search_gen = 1
    scopes = []
    def gather(freq, uc, budget, **kwargs):
        scopes.append((freq, uc, kwargs))
        return tool.frames, 1, 1
    monkeypatch.setattr(key_tool, "gather_pool_frames", gather)
    monkeypatch.setattr(key_tool, "build_all_blocks", lambda frames: frames)
    monkeypatch.setattr(key_tool, "search_candidates", lambda *args, **kwargs: [])
    tool._search_bg(True, False, False, False, 1, tool.frames, tool.freq, 0)
    assert scopes == [(tool.freq, 0, {"secret_only": True, "summary_for": tool._edu_summary})]
    assert "UC 0" in tool.statusvar.get()
    assert "同じCH＋UC" in tool.pool_btn.cget("text")


def test_manual_pool_with_unknown_uc_does_not_expand_scope(tool, monkeypatch):
    loaded(tool)
    tool._post = lambda fn: fn()
    tool._search_gen = 1
    monkeypatch.setattr(key_tool, "gather_pool_frames", lambda *args, **kwargs: pytest.fail("unknown UC"))
    tool._search_bg(True, False, False, False, 1, tool.frames, tool.freq, None)
    assert "UCが不明" in tool.statusvar.get()
    assert not tool._search_busy


@pytest.mark.parametrize("accepted,speech", [(True, .8), (True, .2), (False, .8)])
def test_cache_requires_accepted_key_and_positive_selected_recording_verification(
        tool, tmp_path, monkeypatch, accepted, speech):
    loaded(tool)
    path = tmp_path / "record.t98raw"
    path.write_bytes(bytes(100))
    before = key_tool._file_stamp(path)
    tool.curpath = str(path)
    tool._post = lambda fn: fn()
    tool._search_gen = 1
    tool.cracker = SimpleNamespace(last_series_result=dict(accepted=accepted, key=301 if accepted else None))
    monkeypatch.setattr(key_tool, "build_all_blocks", lambda frames: frames)
    monkeypatch.setattr(key_tool, "search_candidates", lambda *args, **kwargs: [(301, 1., 10.)])
    monkeypatch.setattr(key_tool, "verify_candidates", lambda *args: [(301, 1., 10., speech)])
    tool._search_bg(False, False, False, True, 1, tool.frames, tool.freq, 0, str(path), before)
    assert tool._key_cache.lookup(path, tool.freq, 0, before) == (301 if accepted and speech >= .45 else 0)


@pytest.mark.parametrize("stamp", ["190146_179781", "191412_858032", "192737_398710"])
def test_reported_ch74_double_click_reaches_keyed_playback(tool, monkeypatch, stamp):
    """Real double-click, search and native decoding, with a silent speaker stream."""
    from pathlib import Path
    import time
    from core.secret.onnx_cracker import SecretCracker

    raw_dir = Path(__file__).resolve().parents[2] / "data/raw"
    paths = list((raw_dir / "2026-10-27").glob(f"20261027_{stamp}_ch04_*.t98raw"))
    if not paths:
        pytest.skip("Reported CH74 recording not present")
    monkeypatch.setattr(key_tool, "RAW_DIR", str(raw_dir))
    tool.cracker = SecretCracker(key_tool.FFNN_MODEL, key_tool.HYBRID_MODEL)
    tool.files = [str(paths[0])]
    tool.filelist.insert(key_tool.tk.END, key_tool.recording_row(str(paths[0]), 3.))
    monkeypatch.setattr(tool.filelist, "nearest", lambda y: 0)

    class Stream:
        samplerate = 8000
        starts = 0
        def start(self): self.starts += 1
        def stop(self): pass
        def close(self): pass

    player, stream = key_tool.SeekPlayer(), Stream()
    player.available = True
    monkeypatch.setattr(player, "_ensure_stream", lambda: setattr(player, "_stream", stream))
    tool._play = player
    played = []
    play = tool._play_key
    def play_key(key):
        played.append((tool.curpath, key))
        play(key)
    tool._play_key = play_key
    tool._on_file_dclick(SimpleNamespace(y=30))
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        tool.update()
        if played and not tool._search_busy and not tool._render_pending and tool._cur_play is not None:
            break
        time.sleep(.01)
    assert played == [(str(paths[0]), 301)], tool.log.get("1.0", "end")
    assert tool.keyvar.get() == 301
    assert not tool._search_busy
    assert not tool._render_pending and tool._cur_play is not None
    assert player.playing and stream.starts == 1
    samples = len(tool.frames) * key_tool.SAMPLES_PER_FRAME
    assert player._filled == samples
    output = np.empty((samples, 1), dtype=np.int16)
    player._callback(output, samples, None, None)
    assert np.count_nonzero(output) > samples // 4
    # Reload the persisted cache and the RAW, as after restarting the tool.
    # No solver/model path may run for the same unchanged recording.
    from core.secret.recording_keys import RecordingKeyCache
    assert tool._key_cache.lookup(paths[0], tool.freq, tool._loaded_uc, tool._loaded_stamp) == 301
    tool._key_cache = RecordingKeyCache(key_tool.RECORDING_KEYS_JSON)
    monkeypatch.setattr(tool, "_search", lambda **kwargs: pytest.fail("unchanged cached recording was searched again"))
    tool.curpath = None
    tool._on_file_dclick(SimpleNamespace(y=30))
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        tool.update()
        if len(played) == 2 and not tool._render_pending and tool._cur_play is not None:
            break
        time.sleep(.01)
    assert played == [(str(paths[0]), 301)] * 2
    assert "キャッシュ鍵=301" in tool.log.get("1.0", "end")
    assert stream.starts == 2


def test_tools_tab_names_what_each_analysis_reads(tool, tmp_path, monkeypatch):
    # データ解析は選んだ録音、π/4データ解析は std98_data\dqpsk のセッション、と画面で分かること。
    title = key_tool.KeyTool._recording_title("20261019_115430_935453_ch35_351243750_b7c8.t98raw")
    assert title.startswith("10/19 11:54:30 ") and "MHz" not in title
    assert key_tool.KeyTool._recording_title("other.t98raw") == "other.t98raw"
    tool._update_analysis_target()
    assert "録音が選ばれていません" in tool.analysis_target.cget("text")
    assert r"data\dqpsk" in tool.dqpsk_target.cget("text")


def test_tuning_is_the_tools_own_and_replays_when_changed(tool, monkeypatch):
    from core.audio import listening_enhance as le
    saved = []
    monkeypatch.setattr(key_tool, "save_config", lambda cfg: saved.append(dict(cfg.get("listen_tuning") or {})))
    assert tool._live_options().get("agc_target_db") is None     # untouched: the AGC keeps its built-in values
    replays = []
    monkeypatch.setattr(tool, "_replay", lambda: replays.append("replay"))
    monkeypatch.setattr(tool, "_play_key", lambda key: replays.append(("play", key)))
    tool._cur_pcm = np.zeros(800, dtype=np.int16)
    tool._tuning_changed("listen_gain_db", 6)
    assert saved[-1] == {"listen_gain_db": 6} and replays == ["replay"]
    tool.livevar.set(True)
    loaded(tool)
    tool._tuning_changed("agc_target_db", -12)
    assert replays[-1][0] == "play"                              # the AGC runs inside decoding: regenerate and play
    assert tool._live_options()["agc_target_db"] == -12
    assert "listen_gain_db" not in le.AGC_KEYS
    tool._tuning_changed("listen_low_cut_hz", 410)
    tool._tuning_reset()
    assert saved[-1] == {"listen_gain_db": 6, "agc_target_db": -12}   # only the tone group goes back
    assert key_tool._make_enhancer(48000, {}) is None
    shaped = key_tool._shape(key_tool._make_enhancer(8000, {"listen_gain_db": 6}), np.full(400, 1000, dtype=np.int16))
    assert shaped.dtype == np.int16 and len(shaped) == 400 and 1900 < int(shaped[-1]) < 2100


def test_tuning_window_shows_values_and_reports_released_changes(tool):
    from listen_tuning_window import ListenTuningWindow, value_text
    calls = []
    window = ListenTuningWindow(tool, {"listen_high_cut_hz": 4000, "agc_speed": "fast"}, lambda n, v: calls.append((n, v)),
                                lambda: calls.append("reset"))
    window.update()
    assert value_text("listen_high_cut_hz", 4000) == "オフ" and value_text("listen_gain_db", 8) == "+8 dB"
    assert value_text("listen_noise_percent", 0) == "オフ" and value_text("agc_target_db", -18) == "-18 dB"
    window._vars["listen_clarity_db"].set(6)
    window._commit("listen_clarity_db")
    window._speed.set("slow")
    window._reset()
    assert calls == [("listen_clarity_db", 6), "reset"]
    assert window._vars["listen_clarity_db"].get() == 0
    window.destroy()


def test_two_stations_in_one_recording_are_listed_and_marked(tool, monkeypatch):
    edu = [{"sync": [{"csm": "200600001", "errors": 0, "crcOK": True}]}] + [{}]*19 + [{"sync": [{"csm": "201240001", "errors": 9, "crcOK": True}]}] + [{}]*3
    monkeypatch.setattr(tool, "_current_edu_rows", lambda path=None: edu)
    tool.alias = {"201240001": "2号機"}
    loaded(tool)
    tool._csm_segments = tool._csm_segments_for("sample.t98raw")
    assert [s.csm for s in tool._csm_segments] == ["200600001", "201240001"]
    tool.update()
    tool._play_pcm = np.zeros(4000, dtype=np.int16)
    tool.seek.delete("all")
    tool._draw_playhead()
    texts = [tool.seek.itemcget(item, "text") for item in tool.seek.find_withtag("csm") if tool.seek.type(item) == "text"]
    assert "201240001  2号機" in texts and "200600001" in texts
    assert len(tool.seek.find_withtag("csm")) == 5                  # one divider, two labels each
    tool._csm_segments = []
    tool.seek.delete("all")
    tool._draw_playhead()
    assert not tool.seek.find_withtag("csm")


def test_csm_switch_marks_drawn_only_for_multi_station_recordings(tool):
    from core.analysis.call_csm import CsmSegment
    tool.frames = [object()] * 10
    tool.alias = {"201500001": "B局"}
    tool.seek.config(width=400, height=60)
    tool.update()

    tool._csm_segments = [CsmSegment("201500005", 0, 4), CsmSegment("201500001", 4, 10)]
    tool.seek.delete("all")
    tool._draw_csm_marks(400, 60)
    texts = [tool.seek.itemcget(i, "text") for i in tool.seek.find_withtag("csm") if tool.seek.type(i) == "text"]
    assert any("201500005" in t for t in texts)
    assert any("201500001" in t and "B局" in t for t in texts)
    assert sum(1 for i in tool.seek.find_withtag("csm") if tool.seek.type(i) == "line") == 1   # 切替位置の線は1本

    tool._csm_segments = [CsmSegment("201500005", 0, 10)]
    tool.seek.delete("all")
    tool._draw_csm_marks(400, 60)
    assert not tool.seek.find_withtag("csm")


def test_suspected_switch_marked_without_a_read_csm(tool):
    from core.analysis.call_csm import CsmSegment
    tool.frames = [object()] * 68
    tool.seek.config(width=400, height=60)
    tool.update()
    tool._csm_segments = [CsmSegment("201250001", 0, 68)]   # 1局しか読めていない
    tool._csm_suspects = [31, 44]
    tool.seek.delete("all")
    tool._draw_csm_marks(400, 60)
    items = tool.seek.find_withtag("csm")
    assert sum(1 for i in items if tool.seek.type(i) == "line") == 2
    assert sum(1 for i in items if tool.seek.type(i) == "text") == 2


def test_date_dropdown_lists_a_day_folder_created_after_startup(tool, tmp_path):
    raw = tmp_path / "raw"
    (raw / "2026-12-01").mkdir(parents=True)
    tool._filters["date"] = ("inc", {"20261201"})
    tool._refresh_date_list()
    assert "2026-12-02" not in tool.datecb["values"]
    (raw / "2026-12-02").mkdir()   # the day rolls over while the tool keeps running
    tool.tk.call(tool.datecb["postcommand"])   # opening the dropdown refreshes its choices
    assert "2026-12-02" in tool.datecb["values"] and tool.datevar.get() == "2026-12-01"
