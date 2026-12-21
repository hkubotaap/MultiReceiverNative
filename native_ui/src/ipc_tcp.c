/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The receiver's loopback IPC transport in C (ipc/transport/_tcp.py): TCP on 127.0.0.1, each message behind a
 * 4-byte big-endian length. A one-client push server (UdsSeqpacketServer: a backlog of 8 MiB, then the client is
 * dropped), a client connect with retries, and the status publisher (StatusPublisher over try_send: a message
 * is dropped while a partial one is pending). Used by protocol_service.exe and rf_backend.exe. Windows. */
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include "ipc_tcp.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>


int ipc_reserve(Buffer* b, size_t more) {
    if (b->size + more > b->capacity) {
        size_t capacity = b->capacity ? b->capacity : 65536;
        uint8_t* grown;
        while (capacity < b->size + more) capacity *= 2;
        if (!(grown = (uint8_t*)realloc(b->data, capacity))) return -1;
        b->data = grown;
        b->capacity = capacity;
    }
    return 0;
}

int ipc_append_framed(Buffer* b, const uint8_t* payload, size_t size) {   /* _frame */
    if (size > IPC_MAX_MESSAGE || ipc_reserve(b, size + 4)) return -1;
    b->data[b->size] = (uint8_t)(size >> 24), b->data[b->size + 1] = (uint8_t)(size >> 16);
    b->data[b->size + 2] = (uint8_t)(size >> 8), b->data[b->size + 3] = (uint8_t)size;
    memcpy(b->data + b->size + 4, payload, size);
    b->size += size + 4;
    return 0;
}

void ipc_consume(Buffer* b, size_t n) {
    memmove(b->data, b->data + n, b->size - n);
    b->size -= n;
}

int ipc_parse_endpoint(const char* text, struct sockaddr_in* address) {   /* "host:port" or "port" */
    const char* colon = strrchr(text, ':');
    char host[64] = "127.0.0.1";
    long port;
    char* end;
    if (colon) {
        if ((size_t)(colon - text) >= sizeof host) return -1;
        if (colon > text) {
            memcpy(host, text, (size_t)(colon - text));
            host[colon - text] = 0;
        }
        text = colon + 1;
    }
    port = strtol(text, &end, 10);
    if (end == text || *end || port <= 0 || port > 65535) return -1;
    memset(address, 0, sizeof *address);
    address->sin_family = AF_INET;
    address->sin_port = htons((u_short)port);
    return inet_pton(AF_INET, host, &address->sin_addr) == 1 ? 0 : -1;
}

void ipc_nonblocking(SOCKET s) {
    u_long on = 1;
    int nodelay = 1;
    ioctlsocket(s, FIONBIO, &on);
    setsockopt(s, IPPROTO_TCP, TCP_NODELAY, (const char*)&nodelay, sizeof nodelay);
}

/* UdsSeqpacketClient._connect: retry every retry_ms; timeout_ms < 0 waits for ever */
SOCKET ipc_connect(const struct sockaddr_in* address, int retry_ms, int timeout_ms) {
    const ULONGLONG deadline = GetTickCount64() + (ULONGLONG)(timeout_ms < 0 ? 0 : timeout_ms);
    for (;;) {
        SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        if (s != INVALID_SOCKET) {
            if (connect(s, (const struct sockaddr*)address, sizeof *address) == 0) {
                ipc_nonblocking(s);
                return s;
            }
            closesocket(s);
        }
        if (timeout_ms >= 0 && GetTickCount64() >= deadline) return INVALID_SOCKET;
        Sleep((DWORD)retry_ms);
    }
}

/* ---- the voice endpoint (UdsSeqpacketServer: one consumer, best-effort push) ------------------------------- */


int ipc_server_open(Server* v, const struct sockaddr_in* address) {   /* _listen */
    int exclusive = 1;
    v->client = INVALID_SOCKET;
    v->listener = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (v->listener == INVALID_SOCKET) return -1;
    setsockopt(v->listener, SOL_SOCKET, SO_EXCLUSIVEADDRUSE, (const char*)&exclusive, sizeof exclusive);
    if (bind(v->listener, (const struct sockaddr*)address, sizeof *address) || listen(v->listener, 1)) return -1;
    ipc_nonblocking(v->listener);
    return 0;
}

void ipc_server_drop(Server* v) {
    if (v->client != INVALID_SOCKET) closesocket(v->client);
    v->client = INVALID_SOCKET;
    v->pending.size = 0;
}

int ipc_server_flush(Server* v) {
    while (v->pending.size) {
        const int sent = send(v->client, (const char*)v->pending.data, (int)min(v->pending.size, 1u << 30), 0);
        if (sent == SOCKET_ERROR) {
            if (WSAGetLastError() == WSAEWOULDBLOCK) return 1;
            ipc_server_drop(v);
            return 0;
        }
        if (sent <= 0) {
            ipc_server_drop(v);
            return 0;
        }
        ipc_consume(&v->pending, (size_t)sent);
    }
    return 1;
}

int ipc_server_send(const uint8_t* payload, size_t size, void* context) {
    Server* v = (Server*)context;
    if (v->client == INVALID_SOCKET) {
        SOCKET client = accept(v->listener, NULL, NULL);
        if (client == INVALID_SOCKET) return 0;
        ipc_nonblocking(client);
        v->client = client;
        v->pending.size = 0;
    }
    if (ipc_append_framed(&v->pending, payload, size)) return 0;
    if (v->pending.size > IPC_MAX_SEND_BACKLOG) {   /* the consumer cannot keep up: drop it */
        ipc_server_drop(v);
        return 0;
    }
    return ipc_server_flush(v);
}

/* ---- status (StatusPublisher over UdsSeqpacketClient.try_send) ---------------------------------------------- */


LONGLONG ipc_monotonic_ns(void) {
    /* time.monotonic_ns() of the receiver's Python 3.12 processes: GetTickCount64() ms (Python 3.13 moved to
     * QueryPerformanceCounter). Every process must use the same clock: frame and status times are compared. */
    return (LONGLONG)GetTickCount64() * 1000000;
}

int ipc_status_flush(Status* st) {
    while (st->pending.size) {
        const int sent = send(st->socket, (const char*)st->pending.data, (int)st->pending.size, 0);
        if (sent == SOCKET_ERROR) return 0;
        ipc_consume(&st->pending, (size_t)sent);
    }
    return 1;
}

void ipc_status_publish(int channel_id, const char* json, size_t size, void* context) {
    Status* st = (Status*)context;
    uint8_t header[28];
    Buffer framed = {0};
    const LONGLONG ns = ipc_monotonic_ns();
    int i, sent;
    if (st->socket == INVALID_SOCKET) return;
    /* STATUS_HEADER "<HHIQHHI": version, MSG_TYPE_STATUS, sequence, ipc_monotonic_ns, source, channel, length */
    header[0] = 1, header[1] = 0, header[2] = 3, header[3] = 0;
    for (i = 0; i < 4; ++i) header[4 + i] = (uint8_t)(st->sequence >> (8 * i));
    for (i = 0; i < 8; ++i) header[8 + i] = (uint8_t)((unsigned long long)ns >> (8 * i));
    header[16] = (uint8_t)st->source, header[17] = (uint8_t)(st->source >> 8);
    header[18] = (uint8_t)channel_id, header[19] = (uint8_t)(channel_id >> 8);
    for (i = 0; i < 4; ++i) header[20 + i] = (uint8_t)((uint32_t)size >> (8 * i));
    ++st->sequence;
    if (!ipc_status_flush(st)) return;   /* still busy: this one is dropped */
    if (ipc_reserve(&framed, 4 + 24 + size)) return;
    framed.data[0] = (uint8_t)((24 + size) >> 24), framed.data[1] = (uint8_t)((24 + size) >> 16);
    framed.data[2] = (uint8_t)((24 + size) >> 8), framed.data[3] = (uint8_t)(24 + size);
    memcpy(framed.data + 4, header, 24);
    memcpy(framed.data + 28, json, size);
    framed.size = 28 + size;
    sent = send(st->socket, (const char*)framed.data, (int)framed.size, 0);
    if (sent != SOCKET_ERROR && (size_t)sent < framed.size && !ipc_reserve(&st->pending, framed.size - (size_t)sent)) {
        memcpy(st->pending.data, framed.data + sent, framed.size - (size_t)sent);
        st->pending.size = framed.size - (size_t)sent;
    }
    free(framed.data);
}

