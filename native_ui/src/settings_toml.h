/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_SETTINGS_TOML_H
#define T98_SETTINGS_TOML_H
/* Editing one [section] key = value line of a device profile (formerly app.profile_store.set_toml_scalar),
 * keeping every other line and comment. Plain C over UTF-8. */
#include <stddef.h>
#include <wchar.h>
#include "settings_json.h"   /* SjBuffer */

typedef struct {
    const char* section;   /* NUL-terminated UTF-8 */
    const char* key;
    const char* value;     /* the formatted TOML scalar, or NULL to remove the key */
} T98TomlEdit;

/* set_toml_scalar on text (as a Python str: lines split as str.splitlines(), joined with "\n" plus a final
 * "\n"). Edits apply in order. SJ_OK or SJ_NOMEM. */
int t98_toml_set(const char* text, size_t length, const T98TomlEdit* edits, size_t count, SjBuffer* out);

/* Path.read_text(encoding="utf-8") + edits + Path.write_text(...): universal newlines when reading, "\r\n"
 * line ends when crlf. Returns 0, a Win32 error (*stage 1 read, 2 write), or -1 when the file is not strict
 * UTF-8 (the caller then raises Python's own UnicodeDecodeError). */
long t98_toml_edit_file(const wchar_t* path, const T98TomlEdit* edits, size_t count, int crlf, int* stage);
#endif
