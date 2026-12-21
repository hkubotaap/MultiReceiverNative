/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_KEY_STORE_CACHE_H
#define T98_KEY_STORE_CACHE_H
/* The recording key cache (recording_keys.json, formerly core.secret.recording_keys.RecordingKeyCache):
 * a verified key is reused only for the same unchanged recording (size + mtime), the same CH / UC and, when
 * given, the same analysis context whose companion .edu stamp is still current. The records live here;
 * saving writes a uniquely named temporary file next to the cache, checks the recording again and replaces
 * the cache in one step. Plain C (Win32) over settings_json.h. */
#include <stdint.h>
#include <wchar.h>
#include "settings_json.h"

typedef struct T98KeyCache T98KeyCache;

/* records: the cache file's "records" object (taken over), or an empty object. directory: the folder the
 * recording identities are relative to (the cache file's parent as given). NULL when out of memory. */
T98KeyCache* t98_keycache_open(const wchar_t* path, const wchar_t* directory, SjValue records);
/* Read and check the cache file here (version 1/2 with a records object, else empty; an unreadable file is
 * empty). SJ_REFERENCE when json.loads must read it (then open with the records the caller loaded). */
int t98_keycache_open_file(const wchar_t* path, const wchar_t* directory, T98KeyCache** out);
void t98_keycache_close(T98KeyCache* cache);

/* os.path.normcase(os.path.relpath(os.path.abspath(recording), directory)), or of the absolute path when
 * the recording is on another drive. UTF-8 in *out (free()), 0 on success. */
int t98_keycache_identity(const T98KeyCache* cache, const wchar_t* recording, char** out, size_t* length);

/* The cached key or 0. stamp: the caller's (size, mtime_ns) as a JSON array; frequency / user_code / context
 * as JSON values (context NULL: none). metadata: the companion file or NULL. */
int32_t t98_keycache_lookup(T98KeyCache* cache, const wchar_t* recording, const SjValue* frequency,
                            const SjValue* user_code, const SjValue* stamp, const SjValue* context,
                            const wchar_t* metadata);
/* Store a verified key (already validated non-zero; frequency > 0; user_code null or 0..511). 1 when saved. */
int t98_keycache_remember(T98KeyCache* cache, const wchar_t* recording, int64_t frequency, const SjValue* user_code,
                          int32_t key, const SjValue* stamp, const SjValue* context, const wchar_t* metadata);
#endif
