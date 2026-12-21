# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Exact default-separator Unicode metadata serialization contract."""
import json
import random
import struct
from unittest.mock import patch
from core.audio import metadata_json as target
from test_metadata_json_native import corpus, test_repair_preserves_all_metadata_and_pcm


def values():
    result = [json.loads(row) for row in corpus()]
    result += [chr(i) for i in range(128)]
    result += ['\ud800','\udfff','\ud800\udc00','\u2028\u2029','\uffff\U0010ffff',{},[],(),[1,(2,3)],
               {None:1,True:2,False:3,2:4,1.2:5,float('inf'):6,float('nan'):7},float('-nan')]
    rng=random.Random(681)
    result += [struct.unpack('d',rng.getrandbits(64).to_bytes(8,'little'))[0] for _ in range(10000)]
    return result


def test_native_writer_exact_without_reference():
    rows=values()
    expected=[json.dumps(row,ensure_ascii=False) for row in rows]
    assert hasattr(target.library(),'dumps')
    with patch.object(target.json,'dumps',side_effect=AssertionError('reference writer fast path')):
        actual=[target.dumps(row) for row in rows]
    assert actual==expected


def test_writer_reference_cases_and_old_module():
    class CustomInt(int):
        def __repr__(self): return 'custom'
    class CustomList(list): pass
    rows=[CustomInt(5),CustomList([1,2]),'\ud800',[[0]]]
    deep=0
    for _ in range(300):deep=[deep]
    rows.append(deep)
    for row in rows:
        assert target.dumps(row)==json.dumps(row,ensure_ascii=False)
    cycle=[];cycle.append(cycle)
    cycle_dict={};cycle_dict["self"]=cycle_dict
    badkey={object():1}
    excessive=0
    for _ in range(1500):excessive=[excessive]
    for row in [cycle,cycle_dict,badkey,object(),10**4500,excessive]:
        try:json.dumps(row,ensure_ascii=False)
        except (TypeError,ValueError,RecursionError) as expected:
            try:target.dumps(row)
            except (TypeError,ValueError,RecursionError) as actual:
                assert type(actual) is type(expected) and str(actual)==str(expected)
            else:raise AssertionError('missing error')
    for module in [None,object()]:
        with patch.object(target,'library',return_value=module):
            assert target.dumps({'unknown':[True,None]})=='{"unknown": [true, null]}'


if __name__=='__main__':
    test_native_writer_exact_without_reference()
    test_writer_reference_cases_and_old_module()
    test_repair_preserves_all_metadata_and_pcm()
    print('native metadata writer: exact values/errors/reference cases and repair passed')
