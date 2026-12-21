/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_SETTINGS_STORE_H
#define T98_SETTINGS_STORE_H
/* Saving the settings and key files in one step, and the file stamps the key cache checks. Plain C (Win32).
 *
 * Retry policies, as the Python modules did them:
 *   T98S_RETRY_ALL (audio_settings.json, core.ui.audio_settings.save_atomically): up to `attempts` times
 *     write the temporary file and replace the target, sleeping `delay_ms` after every failure; when all
 *     fail, the temporary file is removed and the last error is returned.
 *   T98S_RETRY_REPLACE_DENIED (config/settings.json, Preferences.set): write the temporary file once (an
 *     error returns at once), then replace up to `attempts` times, retrying only errors Python reports as
 *     PermissionError and sleeping between attempts; the temporary file stays when it fails.
 *   T98S_RETRY_NONE: write and replace once.
 */
#include <stddef.h>
#include <stdint.h>
#include <wchar.h>

enum { T98S_RETRY_ALL = 0, T98S_RETRY_REPLACE_DENIED = 1, T98S_RETRY_NONE = 2 };
enum { T98S_STAGE_NONE = 0, T98S_STAGE_WRITE = 1, T98S_STAGE_REPLACE = 2 };

typedef struct {
    unsigned long error;   /* Win32 error code, 0 on success */
    int stage;             /* which step failed */
} T98sResult;

T98sResult t98s_save(const wchar_t* path, const wchar_t* temporary, const void* data, size_t size, int policy,
                     int attempts, int delay_ms);
/* Write data to a new file (replacing an existing one). */
unsigned long t98s_write_file(const wchar_t* path, const void* data, size_t size);
/* os.stat(path).st_size / st_mtime_ns (following links; falls back to the directory entry when the file
 * cannot be opened, as CPython does). */
unsigned long t98s_stamp(const wchar_t* path, int64_t* size, int64_t* mtime_ns);
/* The whole file into *data (malloc, NUL-terminated) and *size; 0 or the Win32 error. */
unsigned long t98s_read_file(const wchar_t* path, char** data, size_t* size);
/* Whether CPython maps this Win32 error to EACCES (PermissionError). */
int t98s_permission_error(unsigned long error);
#endif
