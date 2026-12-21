# This file is part of MultiReceiverNative.
# Copyright (C) 2026 MultiReceiverNative authors.
#
# This program is free software: you can redistribute it and/or modify it under the terms of the
# GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
# WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
# PARTICULAR PURPOSE.
"""Data folders for the data-cleanup tests (test_data_cleanup, test_data_cleanup_window, test_native_controller)."""
import os
import time

OLD = time.time() - 3600


def touch(path, size=10, mtime=OLD):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    os.utime(path, (mtime, mtime))
    return str(path)


def make_data(root):
    """``data(day, n)`` writes one call's raw/edu(/wav); ``data.dqpsk``, ``data.log`` and ``data.root`` as well."""
    def call(day, n, size=100, wav=True, mtime=OLD):
        stamp = day.replace("-", "")
        base = f"{stamp}_0000{n:02d}_000000_ch28_351200000_{n:012d}"
        files = [touch(root / "raw" / day / f"{base}.t98raw", size, mtime),
                 touch(root / "edu" / day / f"{base}.jsonl", size, mtime)]
        if wav:
            files.append(touch(root / "rec" / day / f"{base}_live.wav", size, mtime))
        return files

    def dqpsk(day, n, size=1000, mtime=OLD):
        folder = root / "dqpsk" / f"{day.replace('-', '')}_09000{n}_000000_351.200000MHz"
        touch(folder / "metadata.json", 10, mtime)
        touch(folder / "channel.cf32", size, mtime)
        return str(folder)

    def log(day, size=50, mtime=OLD):
        return touch(root / "monitor" / f"usage_{day}.csv", size, mtime)

    call.dqpsk, call.log, call.root = dqpsk, log, root
    return call
