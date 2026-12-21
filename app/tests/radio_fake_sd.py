# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""A stand-in for sounddevice (the PC's audio devices) for the radio bench tests."""


def query_hostapis(index):
    return {"name": ["MME", "Windows WASAPI"][index]}


def query_devices():
    return [dict(name="Mic Array", hostapi=0, max_input_channels=2, max_output_channels=0),
            dict(name="Line In", hostapi=1, max_input_channels=1, max_output_channels=0),
            dict(name="USB Audio", hostapi=1, max_input_channels=0, max_output_channels=2),
            dict(name="Sound Mapper", hostapi=0, max_input_channels=0, max_output_channels=2)]
