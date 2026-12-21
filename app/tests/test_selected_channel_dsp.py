# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import numpy as np
import pytest

from core.rf.selected_channel_dsp import SelectedChannelDsp, frequency_indices


class Bank:
    def __init__(self, count, offset=0):
        self.channels, self.sps, self.interp, self.threads = count, 26., 10, 1
        self.enabled = [True]*count
        self.offset, self.closed = offset, False
        self.lb = self.iq_lb = 0
        self.threshold = None

    def process(self, values, n=None):
        return [v+self.offset if on else np.array([]) for v,on in zip(values,self.enabled)]
    def set_enabled(self,i,on): self.enabled[i] = on
    def set_threshold(self,x): self.threshold = x
    def powers(self): return np.arange(self.channels,dtype=float)+self.offset
    def set_lookback(self,n): self.lb = n
    def set_iq_lookback(self,n): self.iq_lb = n
    def lookback(self,i): return self.offset+i
    def iq_lookback(self,i): return self.offset+i+.5
    def close(self): self.closed = True


def test_only_selected_frequency_uses_the_alternate_and_band_remap_preserves_controls():
    primary = Bank(4)
    created = []
    def factory(n):
        bank = Bank(n,100)
        created.append(bank)
        return bank
    bank = SelectedChannelDsp(primary,factory,[100.],102.,4,1.)
    values = [np.array([i]) for i in range(4)]
    assert [a.tolist() for a in bank.process(values)] == [[100],[1],[2],[3]]
    assert primary.enabled == [False,True,True,True]
    assert bank.powers().tolist() == [100.,1.,2.,3.]
    bank.set_threshold(-70)
    bank.set_lookback(500)
    bank.set_iq_lookback(50)
    bank.set_enabled(1,False)
    bank.remap(101.,4)
    assert created[0].closed and bank.indices == (1,)
    assert not bank.alternate.enabled[0] and primary.enabled == [True,False,True,True]
    assert bank.alternate.threshold == -70 and bank.alternate.lb == 500 and bank.alternate.iq_lb == 50
    bank.set_enabled(1,True)
    assert bank.lookback(1) == 100 and bank.iq_lookback(1) == 100.5 and bank.lookback(2) == 2
    bank.remap(200.,4)
    assert bank.alternate is None and created[-1].closed and all(primary.enabled)
    bank.close()
    assert primary.closed


def test_frequency_selection_is_exact_and_does_not_round_an_off_raster_frequency():
    assert frequency_indices([351287500,351287500,351287501,1],351331250,97,6250) == (41,)


def test_native_partition_preserves_ordinary_channel_and_matches_standard_path():
    from test_channel_bank import _signal, _dsp
    from core.rf.channel_bank import available
    if not available(): pytest.skip("Native channel bank unavailable")
    inputs = [_signal(2.,seed=18),_signal(2.,seed=19)]
    selected = SelectedChannelDsp(_dsp(2,-100,weak=True),
                                 lambda n:_dsp(n,-100,weak=False),[100],101,2,1)
    ordinary, standard = _dsp(2,-100,weak=True), _dsp(1,-100,weak=False)
    try:
        actual, normal, expected = [[],[]], [[],[]], []
        for i in range(0,len(inputs[0]),257):
            chunk = [x[i:i+257] for x in inputs]
            a, n, e = selected.process(chunk), ordinary.process(chunk), standard.process([chunk[0]])
            for j in range(2):
                actual[j].append(a[j]); normal[j].append(n[j])
            expected.append(e[0])
        assert np.array_equal(np.concatenate(actual[1]),np.concatenate(normal[1]))
        assert np.array_equal(np.concatenate(actual[0]),np.concatenate(expected))
    finally:
        selected.close(); ordinary.close(); standard.close()
