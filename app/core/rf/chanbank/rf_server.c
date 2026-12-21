/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* See rf_server.h; the protocol is core/rf/remote_iq.py's. */
#define _CRT_SECURE_NO_WARNINGS
#include "rf_server.h"

#include <bcrypt.h>
#include <float.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <ws2tcpip.h>

#define HEADER_BYTES 13
#define QUEUE_BLOCKS 16
#define KEEPALIVE_MS 1000

typedef struct IqsPacket {
    struct IqsPacket *next;
    size_t size;
    unsigned char data[1];
} IqsPacket;

typedef struct IqsSlot {
    IqServer *server;
    SOCKET socket;
    CRITICAL_SECTION lock;
    HANDLE ready, thread;
    IqsPacket *head, *tail;
    size_t bytes, limit;
    int failed, active;
    char failure[256];
} IqsSlot;

static void put_header(unsigned char *out, char kind, uint32_t size, uint64_t sequence) {
    int i;
    out[0] = (unsigned char)kind;
    out[1] = (unsigned char)(size >> 24), out[2] = (unsigned char)(size >> 16), out[3] = (unsigned char)(size >> 8), out[4] = (unsigned char)size;
    for (i = 0; i < 8; ++i) out[5 + i] = (unsigned char)(sequence >> (56 - 8 * i));
}

static void slot_free_packets(IqsSlot *slot) {
    while (slot->head) {
        IqsPacket *next = slot->head->next;
        free(slot->head);
        slot->head = next;
    }
    slot->tail = NULL;
    slot->bytes = 0;
}

/* a client's packet queue; 0 when it is full (the client is to be dropped) */
static int slot_put(IqsSlot *slot, const unsigned char *data, size_t size) {
    IqsPacket *packet;
    EnterCriticalSection(&slot->lock);
    if (slot->failed || slot->bytes + size > slot->limit) { LeaveCriticalSection(&slot->lock); return 0; }
    packet = (IqsPacket *)malloc(sizeof(IqsPacket) + size);
    if (!packet) { LeaveCriticalSection(&slot->lock); return 0; }
    packet->next = NULL, packet->size = size;
    memcpy(packet->data, data, size);
    if (slot->tail) slot->tail->next = packet; else slot->head = packet;
    slot->tail = packet;
    slot->bytes += size;
    LeaveCriticalSection(&slot->lock);
    SetEvent(slot->ready);
    return 1;
}

static void slot_fail(IqsSlot *slot, const char *why) {
    EnterCriticalSection(&slot->lock);
    slot->failed = 1;
    snprintf(slot->failure, sizeof slot->failure, "%s", why);
    slot_free_packets(slot);
    LeaveCriticalSection(&slot->lock);
    SetEvent(slot->ready);
}

static void forget(IqServer *s, IqsSlot *slot) {
    int i;
    EnterCriticalSection(&s->lock);
    for (i = 0; i < IQS_MAX_CLIENTS; ++i) if (s->slots[i] == slot) s->slots[i] = NULL;
    LeaveCriticalSection(&s->lock);
}

static int peer_gone(SOCKET sock) {
    fd_set readable;
    struct timeval none = {0, 0};
    char byte;
    FD_ZERO(&readable);
    FD_SET(sock, &readable);
    if (select(0, &readable, NULL, NULL, &none) != 1) return 0;
    return recv(sock, &byte, 1, MSG_PEEK) <= 0;
}

static DWORD WINAPI serve_client(LPVOID argument) {
    IqsSlot *slot = (IqsSlot *)argument;
    IqServer *s = slot->server;
    SOCKET sock = slot->socket;
    unsigned char greeting[8 + 32], request[65], proof[32], *packet;
    unsigned char challenge[32];
    const unsigned char *parts[4];
    size_t lengths[4], raw_size = strlen(s->metadata);
    DWORD timeout = 3000;
    int one = 1, registered = 0, i;
    ULONGLONG last_sent = GetTickCount64();
    setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, (const char *)&timeout, sizeof timeout);
    setsockopt(sock, SOL_SOCKET, SO_SNDTIMEO, (const char *)&timeout, sizeof timeout);
    setsockopt(sock, IPPROTO_TCP, TCP_NODELAY, (const char *)&one, sizeof one);
    if (BCryptGenRandom(NULL, challenge, sizeof challenge, BCRYPT_USE_SYSTEM_PREFERRED_RNG) < 0) goto done;
    memcpy(greeting, RIQ_MAGIC, 8);
    memcpy(greeting + 8, challenge, 32);
    if (riq_send_all(sock, greeting, sizeof greeting)) goto done;
    if (riq_receive_exact(sock, request, sizeof request) != 1) goto done;
    parts[0] = RIQ_MAGIC, lengths[0] = 8;
    parts[1] = challenge, lengths[1] = 32;
    parts[2] = request + 1, lengths[2] = 32;
    parts[3] = request, lengths[3] = 1;
    if ((request[0] != 'M' && request[0] != 'S') || !riq_hmac(s->key, s->key_length, parts, lengths, 4, proof) || !riq_same(proof, request + 33, 32)) goto done;
    /* the metadata packet: the JSON and HMAC(key, challenge + nonce + JSON) */
    parts[0] = challenge, lengths[0] = 32;
    parts[1] = request + 1, lengths[1] = 32;
    parts[2] = (const unsigned char *)s->metadata, lengths[2] = raw_size;
    if (!riq_hmac(s->key, s->key_length, parts, lengths, 3, proof)) goto done;
    packet = (unsigned char *)malloc(HEADER_BYTES + raw_size + 32);
    if (!packet) goto done;
    put_header(packet, 'M', (uint32_t)(raw_size + 32), 0);
    memcpy(packet + HEADER_BYTES, s->metadata, raw_size);
    memcpy(packet + HEADER_BYTES + raw_size, proof, 32);
    i = riq_send_all(sock, packet, HEADER_BYTES + raw_size + 32);
    free(packet);
    if (i || request[0] == 'M') goto done;
    EnterCriticalSection(&s->lock);
    if (s->stopped) { LeaveCriticalSection(&s->lock); goto done; }
    --s->pending;
    registered = 1;
    for (i = 0; i < IQS_MAX_CLIENTS && s->slots[i]; ++i) {}
    if (i < IQS_MAX_CLIENTS) s->slots[i] = slot;
    LeaveCriticalSection(&s->lock);
    if (i >= IQS_MAX_CLIENTS) goto done;
    slot->active = 1;
    for (;;) {
        IqsPacket *item = NULL;
        int failed;
        char failure[256];
        if (s->stopped) break;
        EnterCriticalSection(&slot->lock);
        failed = slot->failed;
        snprintf(failure, sizeof failure, "%s", slot->failure);
        if (!failed && slot->head) {
            item = slot->head;
            slot->head = item->next;
            if (!slot->head) slot->tail = NULL;
            slot->bytes -= item->size;
        }
        LeaveCriticalSection(&slot->lock);
        if (failed) {   /* the reason, at a packet boundary, before closing */
            unsigned char text[HEADER_BYTES + 256];
            size_t n = strlen(failure) > 255 ? 255 : strlen(failure);
            put_header(text, 'E', (uint32_t)n, s->sample_index);
            memcpy(text + HEADER_BYTES, failure, n);
            riq_send_all(sock, text, HEADER_BYTES + n);
            break;
        }
        if (!item) {
            WaitForSingleObject(slot->ready, 250);
            if (peer_gone(sock)) break;
            if (s->format == RIQ_FRAMES && GetTickCount64() - last_sent >= KEEPALIVE_MS) {   /* frames stop while every channel is idle */
                unsigned char keepalive[HEADER_BYTES];
                put_header(keepalive, 'K', 0, 0);
                if (riq_send_all(sock, keepalive, sizeof keepalive)) break;
                last_sent = GetTickCount64();
            }
            continue;
        }
        i = riq_send_all(sock, item->data, item->size);
        if (!i) {
            EnterCriticalSection(&s->lock);
            s->bytes_sent += (long long)item->size - HEADER_BYTES;
            LeaveCriticalSection(&s->lock);
        }
        free(item);
        if (i) {
            if (!s->stopped) {
                EnterCriticalSection(&s->lock);
                snprintf(s->last_disconnect, sizeof s->last_disconnect, "RF IQ socket error: %d", WSAGetLastError());
                LeaveCriticalSection(&s->lock);
                fprintf(stderr, "%s\n", s->last_disconnect);
            }
            break;
        }
        last_sent = GetTickCount64();
    }
done:
    forget(s, slot);
    EnterCriticalSection(&s->lock);
    if (!registered) --s->pending;
    if (slot->failed && s->closing > 0) --s->closing;
    LeaveCriticalSection(&s->lock);
    shutdown(sock, SD_BOTH);
    closesocket(sock);
    slot->active = 0;
    EnterCriticalSection(&slot->lock);
    slot_free_packets(slot);
    LeaveCriticalSection(&slot->lock);
    DeleteCriticalSection(&slot->lock);
    CloseHandle(slot->ready);
    CloseHandle(slot->thread);
    free(slot);
    return 0;
}

static DWORD WINAPI accept_loop(LPVOID argument) {
    IqServer *s = (IqServer *)argument;
    while (!s->stopped) {
        fd_set readable;
        struct timeval wait = {0, 250000};
        SOCKET client;
        IqsSlot *slot;
        int count = 0, i;
        FD_ZERO(&readable);
        FD_SET(s->listener, &readable);
        if (select(0, &readable, NULL, NULL, &wait) != 1) continue;
        client = accept(s->listener, NULL, NULL);
        if (client == INVALID_SOCKET) { if (s->stopped) break; continue; }
        { u_long blocking = 0; ioctlsocket(client, FIONBIO, &blocking); }   /* an accepted socket inherits the listener's non-blocking mode */
        EnterCriticalSection(&s->lock);
        for (i = 0; i < IQS_MAX_CLIENTS; ++i) count += s->slots[i] != NULL;
        if (s->pending + count + s->closing >= s->max_clients) { LeaveCriticalSection(&s->lock); closesocket(client); continue; }
        ++s->pending;
        LeaveCriticalSection(&s->lock);
        slot = (IqsSlot *)calloc(1, sizeof *slot);
        if (!slot) { EnterCriticalSection(&s->lock); --s->pending; LeaveCriticalSection(&s->lock); closesocket(client); continue; }
        slot->server = s, slot->socket = client, slot->limit = (size_t)QUEUE_BLOCKS * (RIQ_BLOCK_BYTES + HEADER_BYTES);
        InitializeCriticalSection(&slot->lock);
        slot->ready = CreateEventW(NULL, FALSE, FALSE, NULL);
        slot->thread = CreateThread(NULL, 0, serve_client, slot, CREATE_SUSPENDED, NULL);
        if (!slot->thread) { EnterCriticalSection(&s->lock); --s->pending; LeaveCriticalSection(&s->lock); closesocket(client); free(slot); continue; }
        ResumeThread(slot->thread);
    }
    return 0;
}

int iqs_open(IqServer *s, const char *host, int port, const char *metadata, int format, const char *token, int max_clients, char *error, int size) {
    WSADATA wsa;
    struct sockaddr_in address;
    int length = sizeof address;
    u_long nonblocking = 1;
    memset(s, 0, sizeof *s);
    s->listener = INVALID_SOCKET;
    if (!token || strlen(token) < 16 || strlen(token) > sizeof s->key) return snprintf(error, (size_t)size, "RF access token must contain at least 16 bytes"), -1;
    if (WSAStartup(MAKEWORD(2, 2), &wsa)) return snprintf(error, (size_t)size, "winsock"), -1;
    memcpy(s->key, token, strlen(token));
    s->key_length = strlen(token);
    s->metadata = _strdup(metadata);
    s->format = format;
    s->max_clients = max_clients < 1 ? 1 : max_clients > IQS_MAX_CLIENTS ? IQS_MAX_CLIENTS : max_clients;
    InitializeCriticalSection(&s->lock);
    s->listener = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    memset(&address, 0, sizeof address);
    address.sin_family = AF_INET;
    address.sin_port = htons((unsigned short)port);
    if (inet_pton(AF_INET, host, &address.sin_addr) != 1) return snprintf(error, (size_t)size, "the listen address %s is not an IPv4 address", host), -1;
    if (bind(s->listener, (struct sockaddr *)&address, sizeof address) || listen(s->listener, s->max_clients))
        return snprintf(error, (size_t)size, "cannot listen on %s:%d (%d)", host, port, WSAGetLastError()), -1;
    getsockname(s->listener, (struct sockaddr *)&address, &length);
    s->port = ntohs(address.sin_port);
    ioctlsocket(s->listener, FIONBIO, &nonblocking);
    s->accept_thread = CreateThread(NULL, 0, accept_loop, s, 0, NULL);
    return s->accept_thread ? 0 : -1;
}

static void broadcast(IqServer *s, const unsigned char *packet, size_t size, int *delivered) {
    int i;
    EnterCriticalSection(&s->lock);
    for (i = 0; i < IQS_MAX_CLIENTS; ++i) {
        IqsSlot *slot = s->slots[i];
        if (!slot || !slot->active) continue;
        if (!slot_put(slot, packet, size)) {
            char why[256];
            ++s->overruns;
            snprintf(why, sizeof why, "RF IQ server send buffer full: client/network cannot keep up (limit %d bytes)", QUEUE_BLOCKS * (RIQ_BLOCK_BYTES + HEADER_BYTES));
            snprintf(s->last_disconnect, sizeof s->last_disconnect, "%s", why);
            fprintf(stderr, "Remote IQ client disconnected: %s\n", why);
            s->slots[i] = NULL;
            ++s->closing;
            slot_fail(slot, why);
        } else if (delivered) *delivered = 1;
    }
    LeaveCriticalSection(&s->lock);
}

static int has_clients(IqServer *s) {
    int i, any = 0;
    EnterCriticalSection(&s->lock);
    for (i = 0; i < IQS_MAX_CLIENTS; ++i) any |= s->slots[i] != NULL;
    LeaveCriticalSection(&s->lock);
    return any;
}

/* encode_iq: cs16 / cs8 carry a float32 scale per packet (the largest value over the code limit) */
static int encode(IqServer *s, const float *values, int count, unsigned char *out, size_t *size) {
    int i;
    if (s->format == RIQ_CF32) {
        for (i = 0; i < count; ++i) if (!isfinite(values[i])) return -1;
        memcpy(out, values, (size_t)count * 4);
        *size = (size_t)count * 4;
        return 0;
    } else {
        const int limit = s->format == RIQ_CS16 ? 32767 : 127;
        float peak = 0, scale;
        double wide;
        for (i = 0; i < count; ++i) {
            if (!isfinite(values[i])) return -1;
            if (fabsf(values[i]) > peak) peak = fabsf(values[i]);
        }
        wide = peak ? (double)peak / limit : 1.0;
        if (peak && wide < (double)FLT_MIN) wide = (double)FLT_MIN;
        scale = (float)wide;
        memcpy(out, &scale, 4);
        for (i = 0; i < count; ++i) {
            float q = nearbyintf(values[i] / scale);
            if (q > limit) q = (float)limit;
            if (q < -limit) q = (float)-limit;
            if (s->format == RIQ_CS16) { const int16_t v = (int16_t)q; memcpy(out + 4 + 2 * i, &v, 2); }
            else out[4 + i] = (unsigned char)(int8_t)q;
        }
        *size = 4 + (size_t)count * (s->format == RIQ_CS16 ? 2 : 1);
        return 0;
    }
}

int iqs_publish(IqServer *s, const float *iq, int samples) {
    static unsigned char block[HEADER_BYTES + RIQ_BLOCK_BYTES];   /* one producer thread */
    int offset;
    if (!has_clients(s)) { s->sample_index += (unsigned long long)samples; return 0; }   /* no encoding, buffering or history while nobody listens */
    for (offset = 0; offset < samples; offset += RIQ_BLOCK_BYTES / 8) {
        const int n = samples - offset < RIQ_BLOCK_BYTES / 8 ? samples - offset : RIQ_BLOCK_BYTES / 8;
        size_t payload;
        if (encode(s, iq + 2 * (size_t)offset, 2 * n, block + HEADER_BYTES, &payload)) { fprintf(stderr, "Non-finite RF IQ samples\n"); return -1; }
        put_header(block, 'I', (uint32_t)payload, s->sample_index);
        s->sample_index += (unsigned long long)n;
        broadcast(s, block, HEADER_BYTES + payload, NULL);
    }
    return 0;
}

int iqs_send_frame(const uint8_t *payload, size_t size, void *context) {
    IqServer *s = (IqServer *)context;
    unsigned char packet[HEADER_BYTES + RIQ_MAX_FRAME_BYTES];
    int delivered = 0;
    if (!size || size > RIQ_MAX_FRAME_BYTES || !has_clients(s)) return 0;
    put_header(packet, 'F', (uint32_t)size, s->sample_index);
    memcpy(packet + HEADER_BYTES, payload, size);
    ++s->sample_index;
    broadcast(s, packet, HEADER_BYTES + size, &delivered);
    return delivered;
}

void iqs_snapshot(IqServer *s, int *clients, long long *bytes, long long *overruns, char *last_disconnect, int size) {
    int i, n = 0;
    EnterCriticalSection(&s->lock);
    for (i = 0; i < IQS_MAX_CLIENTS; ++i) n += s->slots[i] != NULL;
    *clients = n, *bytes = s->bytes_sent, *overruns = s->overruns;
    snprintf(last_disconnect, (size_t)size, "%s", s->last_disconnect);
    LeaveCriticalSection(&s->lock);
}

void iqs_close(IqServer *s) {
    int i;
    s->stopped = 1;
    closesocket(s->listener);
    WaitForSingleObject(s->accept_thread, 1000);
    EnterCriticalSection(&s->lock);
    for (i = 0; i < IQS_MAX_CLIENTS; ++i) if (s->slots[i]) { shutdown(s->slots[i]->socket, SD_BOTH); SetEvent(s->slots[i]->ready); }
    LeaveCriticalSection(&s->lock);
    Sleep(200);   /* the client threads end on their own */
}
