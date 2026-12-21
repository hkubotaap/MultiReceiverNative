# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
import os
import socket

import pytest

from ipc.transport import _tcp


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


@pytest.mark.skipif(os.name != "nt", reason="SO_EXCLUSIVEADDRUSE is Windows-only")
def test_second_listener_on_a_held_port_fails_loudly():
    # A stale service holding the port must make the new one fail, not share it.
    endpoint = f"127.0.0.1:{_free_port()}"
    first = _tcp._listen(endpoint, 1)
    try:
        with pytest.raises(OSError, match="already in use"):
            _tcp._listen(endpoint, 1)
    finally:
        first.close()


def test_port_is_reusable_after_the_holder_closes():
    endpoint = f"127.0.0.1:{_free_port()}"
    _tcp._listen(endpoint, 1).close()
    _tcp._listen(endpoint, 1).close()
