#!/usr/bin/env python3
# -*- coding: utf-8 -*-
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

from core.rf.sync_word_correlator import SyncWordCorrelator


class sync_word_correlator(SyncWordCorrelator):
    def __init__(
        self,
        num_channels,
        sync_word=None,
        error_threshold_ratio=0.2,
        packet_len=192,
        socket_path=None,
        input_gain=1.0,
        batch_symbols=1,
        transport=None,
        status_publisher=None,
    ):
        super().__init__(
            channel_count=num_channels,
            sync_word=sync_word,
            packet_len=packet_len,
            socket_path=socket_path,
            error_threshold_ratio=error_threshold_ratio,
            input_gain=input_gain,
            batch_symbols=batch_symbols,
            transport=transport,
            status_publisher=status_publisher,
        )
