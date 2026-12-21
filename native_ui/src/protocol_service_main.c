/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* protocol_service.exe: std_t98_multi_protocol_service.py without Python (Windows).
 *
 * The loop of main(): frames from the RF backend (a client of its frame endpoint), voice bursts to the audio
 * service (a one-client push server on the voice endpoint), status events to --status-socket; in between
 * protocol_service.c decides as ProtocolEngine does. The transport is ipc/transport/_tcp.py's: TCP loopback,
 * each message behind a 4-byte big-endian length, endpoints as host:port (STD_T98_MULTI_FRAME_SOCKET,
 * STD_T98_MULTI_VOICE_SOCKET, else 127.0.0.1:48811 / :48812). Not taken over from the Python service: the
 * console dashboard (the supervisor runs it --headless), stall_probe and profile_hook diagnostics.
 *
 * protocol_service.exe [--headless] [--status-socket host:port] [--app-root <app folder>]
 * The app folder (default: two levels above the exe, app/core/native) holds vendor/ralcwi/ralcwi_v1.npz and
 * vendor/ambe2/_ambe2phaseshelf.dll (else _ambe2cshelf.dll). */
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "ipc_tcp.h"
#include "protocol_service.h"

PC_EXPORT int pc_load_ralcwi_checks(const char* npz_path);
PC_EXPORT int pc_load_ambe_fec(const char* dll_path);

#define STATUS_SOURCE_PROTOCOL 1

/* ---- main --------------------------------------------------------------------------------------------------- */

typedef struct {
    Server voice;
    Status status;
} Outputs;

static int outputs_send(const uint8_t* packet, size_t size, void* context) {
    return ipc_server_send(packet, size, &((Outputs*)context)->voice);
}

static void outputs_publish(int channel, const char* json, size_t size, void* context) {
    ipc_status_publish(channel, json, size, &((Outputs*)context)->status);
}

static double wall_time(void) {   /* time.time() */
    FILETIME ft;
    ULARGE_INTEGER value;
    GetSystemTimePreciseAsFileTime(&ft);
    value.LowPart = ft.dwLowDateTime;
    value.HighPart = ft.dwHighDateTime;
    return (double)(value.QuadPart - 116444736000000000ULL) / 1e7;
}

static void json_text(char* out, size_t capacity, const char* text) {   /* a JSON string of an ASCII endpoint */
    size_t n = 0;
    out[n++] = '"';
    for (; *text && n + 3 < capacity; ++text)
        if (*text >= 0x20 && *text != '"' && *text != '\\') out[n++] = *text;
    out[n++] = '"';
    out[n] = 0;
}

static const char* endpoint(const char* variable, const char* fallback) {
    const char* value = getenv(variable);
    return value && *value ? value : fallback;
}

int main(int argc, char** argv) {
    WSADATA wsa;
    Outputs outputs;
    struct sockaddr_in frame_address, voice_address, status_address;
    const char* frame_endpoint = endpoint("STD_T98_MULTI_FRAME_SOCKET", "127.0.0.1:48811");
    const char* voice_endpoint = endpoint("STD_T98_MULTI_VOICE_SOCKET", "127.0.0.1:48812");
    const char* status_endpoint = NULL;
    char app_root[MAX_PATH * 3] = "", path[MAX_PATH * 3 + 64], started[512], a[160], b[160];
    char flywheel_log[MAX_PATH * 3 + 32];
    PcService* service;
    SOCKET frames;
    Buffer received = {0};
    int i;

    for (i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--status-socket") && i + 1 < argc) status_endpoint = argv[++i];
        else if (!strcmp(argv[i], "--app-root") && i + 1 < argc) snprintf(app_root, sizeof app_root, "%s", argv[++i]);
        else if (strcmp(argv[i], "--headless")) {
            fprintf(stderr, "unknown argument: %s\n", argv[i]);
            return 2;
        }
    }
    if (!*app_root) {   /* <app>/core/native/protocol_service.exe */
        wchar_t module[MAX_PATH];
        int up;
        DWORD n = GetModuleFileNameW(NULL, module, MAX_PATH);
        for (up = 0; up < 3 && n; ++up) {
            while (n && module[n - 1] != L'\\' && module[n - 1] != L'/') --n;
            if (n) module[--n] = 0;
        }
        WideCharToMultiByte(CP_UTF8, 0, module, -1, app_root, (int)sizeof app_root, NULL, NULL);
    }
    snprintf(path, sizeof path, "%s\\vendor\\ralcwi\\ralcwi_v1.npz", app_root);
    if (pc_load_ralcwi_checks(path) < 0) fprintf(stderr, "RALCWI checks not loaded (%s): every frame passes\n", path);
    snprintf(path, sizeof path, "%s\\vendor\\ambe2\\_ambe2phaseshelf.dll", app_root);
    if (pc_load_ambe_fec(path) < 0) {
        snprintf(path, sizeof path, "%s\\vendor\\ambe2\\_ambe2cshelf.dll", app_root);
        if (pc_load_ambe_fec(path) < 0) fprintf(stderr, "AMBE FEC not loaded: candidates are scored without it\n");
    }

    if (WSAStartup(MAKEWORD(2, 2), &wsa)) return 1;
    if (ipc_parse_endpoint(frame_endpoint, &frame_address) || ipc_parse_endpoint(voice_endpoint, &voice_address) ||
        (status_endpoint && ipc_parse_endpoint(status_endpoint, &status_address))) {
        fprintf(stderr, "endpoints must be host:port\n");
        return 2;
    }
    memset(&outputs, 0, sizeof outputs);
    outputs.status.source = STATUS_SOURCE_PROTOCOL;
    outputs.status.socket = status_endpoint ? ipc_connect(&status_address, 50, 1000) : INVALID_SOCKET;
    frames = ipc_connect(&frame_address, 250, -1);
    if (ipc_server_open(&outputs.voice, &voice_address)) {
        fprintf(stderr, "IPC port %s is already in use by another process\n", voice_endpoint);
        return 1;
    }
    {
        char temp[MAX_PATH * 3];
        wchar_t wide[MAX_PATH];
        DWORD n = GetTempPathW(MAX_PATH, wide);
        WideCharToMultiByte(CP_UTF8, 0, wide, n ? -1 : 0, temp, (int)sizeof temp, NULL, NULL);
        snprintf(flywheel_log, sizeof flywheel_log, "%sstd-t98-flywheel.log", n ? temp : "");
    }
    service = pc_service_new(outputs_send, outputs_publish, &outputs, wall_time(), flywheel_log);
    if (!service) return 1;
    json_text(a, sizeof a, frame_endpoint);
    json_text(b, sizeof b, voice_endpoint);
    snprintf(started, sizeof started, "{\"event\":\"service_started\",\"service\":\"protocol\",\"frame_socket\":%s,"
             "\"voice_socket\":%s}", a, b);
    ipc_status_publish(0, started, strlen(started), &outputs.status);

    for (;;) {
        fd_set readable;
        struct timeval timeout = {0, 100000};
        double now;
        FD_ZERO(&readable);
        FD_SET(frames, &readable);
        select(0, &readable, NULL, NULL, &timeout);
        now = wall_time();
        if (FD_ISSET(frames, &readable)) {
            for (;;) {   /* everything the socket has now */
                int got;
                if (ipc_reserve(&received, 65536)) return 1;
                got = recv(frames, (char*)received.data + received.size, 65536, 0);
                if (got > 0) {
                    received.size += (size_t)got;
                    continue;
                }
                if (got == 0 || WSAGetLastError() != WSAEWOULDBLOCK) {   /* the RF backend went: wait for it again */
                    closesocket(frames);
                    received.size = 0;
                    frames = ipc_connect(&frame_address, 250, -1);
                }
                break;
            }
            while (received.size >= 4) {   /* _pop_message */
                const size_t length = (size_t)received.data[0] << 24 | (size_t)received.data[1] << 16 |
                                      (size_t)received.data[2] << 8 | received.data[3];
                if (length > IPC_MAX_MESSAGE) return 1;
                if (received.size < 4 + length) break;
                pc_service_frame(service, received.data + 4, length, now);
                ipc_consume(&received, 4 + length);
            }
        }
        pc_service_tick(service, now);
    }
}
