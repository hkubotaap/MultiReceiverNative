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
"""Readable series-code entry backed by the shared integer key variable."""
import tkinter as tk
from tkinter import ttk

from core.crypto.secret_key import format_secret_key, parse_secret_key


def valid_key_text(text):
    if text == "":
        return True
    if not text.isascii():
        return False
    if text.endswith("-"):
        series = text[:-1]
        return series.isdecimal() and len(series) <= 2 and 1 <= int(series) <= 15
    try:
        parse_secret_key(text)
        return len(text) <= 8
    except ValueError:
        return False


class SecretKeyEntry(ttk.Entry):
    def __init__(self, master, key_variable, **kwargs):
        self.key_variable = key_variable
        self.text_variable = tk.StringVar(master)
        self._syncing = False
        super().__init__(master, textvariable=self.text_variable, validate="key",
                         validatecommand=(master.register(valid_key_text), "%P"), **kwargs)
        self._key_trace = key_variable.trace_add("write", self._from_key)
        self.text_variable.trace_add("write", self._from_text)
        self._from_key()
        self.bind("<Destroy>", self._cleanup, add="+")

    def _from_key(self, *_args):
        if self._syncing:
            return
        self._syncing = True
        try:
            key = parse_secret_key(self.key_variable.get(), allow_packed=True)
            self.text_variable.set(format_secret_key(key))
        except (ValueError, tk.TclError):
            self.text_variable.set("")
        finally:
            self._syncing = False

    def _from_text(self, *_args):
        if self._syncing:
            return
        self._syncing = True
        try:
            self.key_variable.set(parse_secret_key(self.text_variable.get()))
        except ValueError:
            self.key_variable.set("")
        finally:
            self._syncing = False

    def _cleanup(self, event):
        if event.widget is self:
            self.key_variable.trace_remove("write", self._key_trace)
