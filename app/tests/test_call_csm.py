# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
from core.analysis.call_csm import CsmSegment, csm_segments, describe, describe_suspected, distinct_stations, suspected_switches


def sync(csm, errors=0, crc=True):
    return {'csm': csm, 'errors': errors, 'crcOK': crc}


def rows(count, at):
    """``count`` frame rows; ``at`` maps a frame index to the sync notes received before it."""
    return [{'type': 'frame', 'F': 1, **({'sync': at[i]} if i in at else {})} for i in range(count)]


def test_a_second_call_in_the_same_recording_is_a_second_segment():
    # data/edu 20261113_152240: the second station's burst arrives at frame 20
    found = csm_segments(rows(24, {0: [sync('200600001')], 20: [sync('201240001', 9)]}))
    assert found == [CsmSegment('200600001', 0, 20), CsmSegment('201240001', 20, 24)]
    assert distinct_stations(found) == ['200600001', '201240001']


def test_misread_csms_with_many_errors_do_not_split_the_recording():
    # data/edu 20261116_022955: the last read differs by a digit and had 17 errors
    found = csm_segments(rows(19, {1: [sync('201100001', 5)], 12: [sync('201100001', 5)], 17: [sync('201100006', 17)]}))
    assert found == [CsmSegment('201100001', 0, 19)]
    assert describe(found) == ''


def test_one_burst_read_twice_takes_the_cleaner_read_and_unreadable_frames_stay_with_the_station():
    # data/edu 20261113_135915: the same frame notes 201000002 (7 errors) and 201000001 (20 errors)
    found = csm_segments(rows(51, {3: [sync('201000002', 7), sync('201000001', 20)]}))
    assert found == [CsmSegment('201000002', 0, 51)]


def test_a_station_that_comes_back_is_shown_again_and_crc_failed_bursts_are_ignored():
    found = csm_segments(rows(59, {0: [sync('201490001')], 13: [sync('201490003', 2)], 30: [sync('999999999', 0, False)], 40: [sync('201490001')]}))
    assert [(s.csm, s.start, s.end) for s in found] == [('201490001', 0, 13), ('201490003', 13, 40), ('201490001', 40, 59)]
    line = describe(found, {'201490003': '2号機'})
    assert line.startswith('CSM切替: 201490001 0.0〜1.0秒 → 201490003（2号機） 1.0〜3.2秒 → 201490001 3.2〜4.7秒')


def test_no_trustworthy_csm_gives_no_segments():
    assert csm_segments(None) == [] and csm_segments([]) == []
    assert csm_segments(rows(5, {1: [sync('200000001', 30)]})) == []
    assert csm_segments([{'sync': 'bad'}, None, {'sync': [None, {'csm': 5}]}]) == []


def with_marks(count, marked):
    """frame rows whose RICH M is 5 (end of a transmission) at the ``marked`` indexes, else 3"""
    return [{'type': 'frame', 'rich': {'F': 1, 'M': 5 if i in marked else 3}} for i in range(count)]


def test_end_marks_inside_a_recording_point_at_a_possible_station_change():
    # data/edu 20261116_111513: runs at 29-30 and 43, the last one ends the recording; no CSM read at the changes
    found = suspected_switches(with_marks(68, {29, 30, 43, 66, 67}))
    assert found == [31, 44]
    assert describe_suspected(found) == '送信終了の印の後(局切替の疑い・CSM未取得): 2.5秒、3.5秒'


def test_a_single_end_mark_at_the_end_is_not_a_switch():
    assert suspected_switches(with_marks(20, {18, 19})) == []
    assert describe_suspected([]) == ''


def test_end_marks_next_to_a_read_csm_switch_are_not_repeated():
    # data/edu 20261116_104534: marks at 12 and 39, the CSM changes were read at 13 and 40
    segments = [CsmSegment('A', 0, 13), CsmSegment('B', 13, 40), CsmSegment('A', 40, 59)]
    assert suspected_switches(with_marks(59, {12, 39}), segments) == []
