/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* One-step saving and file stamps (see settings_store.h). */
#include "settings_store.h"
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <windows.h>

int t98s_permission_error(unsigned long error) {   /* CPython PC/errmap.h: the errors it turns into EACCES */
    switch (error) {
    case ERROR_ACCESS_DENIED: case ERROR_CURRENT_DIRECTORY: case ERROR_NETWORK_ACCESS_DENIED:
    case ERROR_CANNOT_MAKE: case ERROR_FAIL_I24: case ERROR_DRIVE_LOCKED: case ERROR_SEEK_ON_DEVICE:
    case ERROR_NOT_LOCKED: case ERROR_LOCK_FAILED:
        return 1;
    default:
        return error >= ERROR_WRITE_PROTECT && error <= ERROR_SHARING_BUFFER_EXCEEDED;
    }
}

unsigned long t98s_write_file(const wchar_t* path, const void* data, size_t size) {
    /* As Python's open(path, "wb"): shared read/write, created or truncated. */
    HANDLE file = CreateFileW(path, GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, NULL, CREATE_ALWAYS,
                              FILE_ATTRIBUTE_NORMAL, NULL);
    const char* at = (const char*)data;
    unsigned long error = 0;
    if (file == INVALID_HANDLE_VALUE) return GetLastError();
    while (size && !error) {
        DWORD chunk = size > 0x40000000 ? 0x40000000 : (DWORD)size, written = 0;
        if (!WriteFile(file, at, chunk, &written, NULL)) error = GetLastError();
        at += written;
        size -= written;
    }
    if (!CloseHandle(file) && !error) error = GetLastError();
    return error;
}

unsigned long t98s_read_file(const wchar_t* path, char** data, size_t* size) {
    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL,
                              OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    LARGE_INTEGER length;
    unsigned long error = 0;
    size_t n = 0;
    *data = NULL;
    *size = 0;
    if (file == INVALID_HANDLE_VALUE) return GetLastError();
    if (!GetFileSizeEx(file, &length)) error = GetLastError();
    else if (length.QuadPart > 0x7fffffff) error = ERROR_NOT_ENOUGH_MEMORY;
    else if (!(*data = (char*)malloc((size_t)length.QuadPart + 1))) error = ERROR_NOT_ENOUGH_MEMORY;
    while (!error && n < (size_t)length.QuadPart) {
        DWORD got = 0;
        if (!ReadFile(file, *data + n, (DWORD)((size_t)length.QuadPart - n), &got, NULL)) error = GetLastError();
        else if (!got) break;   /* the file shrank: what is there */
        n += got;
    }
    CloseHandle(file);
    if (error) {
        free(*data);
        *data = NULL;
        return error;
    }
    (*data)[n] = 0;
    *size = n;
    return 0;
}

static unsigned long replace(const wchar_t* temporary, const wchar_t* path) {
    return MoveFileExW(temporary, path, MOVEFILE_REPLACE_EXISTING) ? 0 : GetLastError();
}

T98sResult t98s_save(const wchar_t* path, const wchar_t* temporary, const void* data, size_t size, int policy,
                     int attempts, int delay_ms) {
    T98sResult result = {0, T98S_STAGE_NONE};
    int attempt;
    if (attempts < 1) attempts = 1;
    if (policy == T98S_RETRY_ALL) {
        for (attempt = 0; attempt < attempts; ++attempt) {
            if ((result.error = t98s_write_file(temporary, data, size))) result.stage = T98S_STAGE_WRITE;
            else if ((result.error = replace(temporary, path))) result.stage = T98S_STAGE_REPLACE;
            else return result;
            Sleep((DWORD)delay_ms);
        }
        DeleteFileW(temporary);
        return result;
    }
    if ((result.error = t98s_write_file(temporary, data, size))) {
        result.stage = T98S_STAGE_WRITE;
        return result;
    }
    for (attempt = 0;; ++attempt) {
        if (!(result.error = replace(temporary, path))) {
            result.stage = T98S_STAGE_NONE;
            return result;
        }
        result.stage = T98S_STAGE_REPLACE;
        if (policy != T98S_RETRY_REPLACE_DENIED || !t98s_permission_error(result.error) || attempt >= attempts - 1)
            return result;
        Sleep((DWORD)delay_ms);
    }
}

static int64_t unix_ns(FILETIME t) {
    ULARGE_INTEGER v;
    v.LowPart = t.dwLowDateTime;
    v.HighPart = t.dwHighDateTime;
    return ((int64_t)v.QuadPart - 116444736000000000LL) * 100;
}

unsigned long t98s_stamp(const wchar_t* path, int64_t* size, int64_t* mtime_ns) {
    BY_HANDLE_FILE_INFORMATION info;
    HANDLE file = CreateFileW(path, FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                              NULL, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, NULL);
    if (file == INVALID_HANDLE_VALUE) {
        const unsigned long error = GetLastError();
        WIN32_FIND_DATAW found;
        HANDLE search;
        if (error != ERROR_ACCESS_DENIED && error != ERROR_SHARING_VIOLATION) return error;
        if ((search = FindFirstFileW(path, &found)) == INVALID_HANDLE_VALUE) return error;
        FindClose(search);
        *size = ((int64_t)found.nFileSizeHigh << 32) | found.nFileSizeLow;
        *mtime_ns = unix_ns(found.ftLastWriteTime);
        return 0;
    }
    if (!GetFileInformationByHandle(file, &info)) {
        const unsigned long error = GetLastError();
        CloseHandle(file);
        return error;
    }
    CloseHandle(file);
    *size = ((int64_t)info.nFileSizeHigh << 32) | info.nFileSizeLow;
    *mtime_ns = unix_ns(info.ftLastWriteTime);
    return 0;
}
