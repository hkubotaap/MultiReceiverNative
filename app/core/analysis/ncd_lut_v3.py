# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""NCD-LUT v3: same frozen v2 tables, whole INFO49 -> PCM frame in native C.

ambe_ai NCD_LUT_CPU.md: table lookup, FP32 prediction, FFT noise shaping and the
harmonic oscillator run in one C call (ABI 2). CPU only, no neural inference.
"""
from core.analysis import ncd_lut as base

ACTIONS = base.ACTIONS
to_pcm16 = base.to_pcm16
NATIVE_LIBRARY = "tmp/ncd_lut_v3_build_20261111/ncd_lut_cpu.dll"
NATIVE_LIBRARY_SHA256 = "e409cce7f3be24c5049066f671b7028badfaadd43eac57a6ac2b75bdff6b7812"
# Separate from v2's NCD_LUT_NATIVE_LIBRARY: the two DLL ABIs are incompatible.
LIBRARY_ENV = "NCD_LUT_V3_NATIVE_LIBRARY"
PACKAGE_NAME = 'ambe_ai'


def bundle_files():
    return base.bundle_files(profile())


def profile():
    return base.Profile("NCD-LUT-v3", "声織 (NCD-LUT v3)", NATIVE_LIBRARY, NATIVE_LIBRARY_SHA256,
                        LIBRARY_ENV, base.RESEARCH_DIR)


def project_root():
    return base.project_root()


def native_library_path(root=None):
    return base.native_library_path(root, profile())


def read_native_library(root, path=None):
    return base.read_native_library(root, path, profile())


def status():
    return base.profile_status(profile())


class Worker(base.ProfileWorker):
    def __init__(self, command=None, root=None, script=None, selection=None, library=None):
        super().__init__(profile(), command, root, script, selection, library)


_shared = base.SharedWorker(lambda: Worker())


def shared_worker():
    return _shared.get()


def close_shared():
    _shared.close()
