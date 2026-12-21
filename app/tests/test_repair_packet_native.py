# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Differential quality packet construction and real repair compatibility."""
import copy
import json
import random
import tempfile
from pathlib import Path
from unittest.mock import patch
from core.audio import repair_packet as target
from core.audio.offline_render import _packet as reference
from test_repair_output_native import make_recording


def rows():
    rng=random.Random(9603)
    values=[None,False,True,0,1,3,"", "0", "2", [], {}, [1], {"x":1}]
    result=[None,{}, {"rich":None,"sacch":False}, {"missed":float("nan")}, {"missed":float("inf")},
            {"missed":"bad"}, {"rich":[1]}, {"sacch":[1]}, 1]
    for _ in range(5000):
        row={"unknown":{"retain":[1,True,None]},"rich":{"M":rng.choice(values),"parityOK":rng.choice(values)},
             "sacch":{"crcOK":rng.choice(values),"callStat":rng.choice(values)},
             "missed":rng.choice(values),"codec":rng.choice(values),"soft_fec":rng.choice(values),
             "soft_bits":rng.choice(values),"recovered":rng.choice(values)}
        for name in list(row):
            if rng.randrange(4)==0:del row[name]
        result.append(row)
    result += [{"codec":"ambe2","soft_fec":[{"bad":False}],"soft_bits":"", "recovered":True,"missed":2},
               {"codec":"ralcwi","soft_bits":"ab12","sacch":{"callStat":"2"}}, {"codec":"other"}]
    return result


def outcome(builder,index,payload,row,secret):
    try:packet=builder(index,payload,row,secret)
    except Exception as exc:return ("error",type(exc).__name__,str(exc))
    assert packet.payload is payload
    return ("packet",packet.sequence,packet.channel_id,packet.call_stat,packet.key_id,packet.burst_index,
            packet.payload_format,packet.payload,json.dumps(packet.quality,ensure_ascii=True))


def test_packet_fields_errors_and_input_preservation():
    native=target.builder();payload=bytes(range(36))
    assert hasattr(target.metadata_json.library(),"repair_packet_v2")
    for i,row in enumerate(rows()):
        before=copy.deepcopy(row)
        for secret in (True,False,None,0,1,""):
            assert outcome(native,i,payload,row,secret)==outcome(reference,i,payload,row,secret),(i,row,secret)
        # NaN needs serialized comparison, not equality.
        assert json.dumps(row,sort_keys=True)==json.dumps(before,sort_keys=True)


def test_old_extension_fallback_selected_before_work():
    for old in (None,object()):
        with patch.object(target.metadata_json,"library",return_value=old):
            assert target.builder() is reference
    assert target.builder(native=False) is reference


def test_real_repair_packet_path_matches_both_engines():
    from core.audio.recording_repair import repair_key_waiting_wav
    native=target.builder()
    with tempfile.TemporaryDirectory() as folder:
        for engine in ("auto","koeori-c"):
            outputs=[]
            for use_native in (False,True):
                root=Path(folder)/(engine+str(use_native));root.mkdir();paths=make_recording(root)
                before=paths[0].read_bytes()
                with patch.object(target,"builder",return_value=native if use_native else reference):
                    assert repair_key_waiting_wav(*paths,12345,{"playback_engine":engine,"speaker_agc":False,"noise_suppression":False})
                assert paths[0].read_bytes()==before and not list(root.glob("*.tmp"))
                outputs.append((paths[1].read_bytes(),paths[2].read_bytes()))
            assert outputs[0]==outputs[1],engine


def test_packet_builder_releases_input_references():
    import sys
    native=target.builder();payload=bytes(range(36));row={"soft_fec":[{"bad":False}],"soft_bits":"xyz"}
    bad={"missed":"invalid"}
    watched=(payload,row,row["soft_fec"],row["soft_bits"],bad)
    before=[sys.getrefcount(x) for x in watched]
    for i in range(10000):
        native(i,payload,row,True)
        try:native(i,payload,bad,True)
        except ValueError:pass
        else:raise AssertionError("invalid missed accepted")
    assert [sys.getrefcount(x) for x in watched]==before


if __name__=="__main__":
    test_packet_fields_errors_and_input_preservation()
    test_old_extension_fallback_selected_before_work()
    test_real_repair_packet_path_matches_both_engines()
    test_packet_builder_releases_input_references()
    print("repair packet: quality/error parity, metadata preservation, real default/Koeori repair and references passed")
