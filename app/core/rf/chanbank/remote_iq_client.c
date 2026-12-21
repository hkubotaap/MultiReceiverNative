/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* See remote_iq_client.h. The protocol is core/rf/remote_iq.py's: a greeting (RIQ_MAGIC + a 32-byte challenge), the request (command, a 32-byte
 * nonce, HMAC(key, RIQ_MAGIC + challenge + nonce + command)), the metadata packet (JSON + HMAC(key, challenge + nonce + JSON)), then packets
 * with a 13-byte header (kind, size, sample sequence; big endian). */
#define _CRT_SECURE_NO_WARNINGS
#include "remote_iq_client.h"

#include <bcrypt.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include <ws2tcpip.h>

#define HEADER_BYTES 13
static const unsigned char NO_DATA_FIRST[] = {82, 70, 227, 131, 135, 227, 131, 188, 227, 130, 191, 233, 133, 141, 228, 191, 161, 227, 130, 181, 227, 131, 188, 227, 131, 144, 227, 129, 139, 227, 130, 137, 0};   /* UTF-8 */
static const unsigned char NO_DATA_LAST[] = {231, 167, 146, 233, 150, 147, 227, 131, 135, 227, 131, 188, 227, 130, 191, 227, 129, 140, 229, 177, 138, 227, 129, 141, 227, 129, 190, 227, 129, 155, 227, 130, 147, 227, 128, 130, 227, 130, 181, 227, 131, 188, 227, 131, 144, 229, 129, 180, 227, 129, 174, 229, 143, 151, 228, 191, 161, 239, 188, 136, 83, 68, 82, 239, 188, 137, 227, 129, 140, 230, 173, 162, 227, 129, 190, 227, 129, 163, 227, 129, 166, 227, 129, 132, 227, 129, 170, 227, 129, 132, 227, 129, 139, 227, 128, 129, 227, 130, 181, 227, 131, 188, 227, 131, 144, 227, 129, 174, 231, 148, 187, 233, 157, 162, 227, 130, 146, 231, 162, 186, 232, 170, 141, 227, 129, 151, 227, 129, 166, 227, 129, 143, 227, 129, 160, 227, 129, 149, 227, 129, 132, 239, 188, 136, 230, 173, 162, 227, 129, 190, 227, 129, 163, 227, 129, 166, 227, 129, 132, 227, 130, 140, 227, 129, 176, 85, 83, 66, 227, 129, 174, 230, 138, 156, 227, 129, 141, 229, 183, 174, 227, 129, 151, 229, 190, 140, 227, 129, 171, 233, 150, 139, 229, 167, 139, 227, 129, 151, 231, 155, 180, 227, 129, 153, 239, 188, 137, 0};   /* UTF-8 */

const unsigned char RIQ_MAGIC[8] = {'T', '9', '8', 'I', 'Q', 0, 1, 0};

static int fail(char *error, int size, const char *text) {
    if (error && size > 0) snprintf(error, (size_t)size, "%s", text);
    return -1;
}

int riq_hmac(const unsigned char *key, size_t key_length, const unsigned char *const *parts, const size_t *lengths, int count, unsigned char out[32]) {
    BCRYPT_ALG_HANDLE algorithm = NULL;
    BCRYPT_HASH_HANDLE hash = NULL;
    int ok = 0, i;
    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, NULL, BCRYPT_ALG_HANDLE_HMAC_FLAG) < 0) return 0;
    if (BCryptCreateHash(algorithm, &hash, NULL, 0, (PUCHAR)key, (ULONG)key_length, 0) >= 0) {
        ok = 1;
        for (i = 0; i < count && ok; ++i) ok = BCryptHashData(hash, (PUCHAR)parts[i], (ULONG)lengths[i], 0) >= 0;
        ok = ok && BCryptFinishHash(hash, out, 32, 0) >= 0;
        BCryptDestroyHash(hash);
    }
    BCryptCloseAlgorithmProvider(algorithm, 0);
    return ok;
}

int riq_same(const unsigned char *a, const unsigned char *b, size_t n) {
    unsigned char difference = 0;
    size_t i;
    for (i = 0; i < n; ++i) difference |= (unsigned char)(a[i] ^ b[i]);
    return difference == 0;
}

int riq_receive_exact(SOCKET s, unsigned char *out, size_t count) {   /* 1, 0 when the connection closed, -1 on a timeout or an error */
    size_t done = 0;
    while (done < count) {
        const int got = recv(s, (char *)out + done, (int)(count - done), 0);
        if (got == 0) return 0;
        if (got < 0) return -1;
        done += (size_t)got;
    }
    return 1;
}

int riq_send_all(SOCKET s, const unsigned char *data, size_t count) {
    size_t done = 0;
    while (done < count) {
        const int sent = send(s, (const char *)data + done, (int)(count - done), 0);
        if (sent <= 0) return -1;
        done += (size_t)sent;
    }
    return 0;
}

static void set_timeout(SOCKET s, int ms) {
    DWORD value = (DWORD)ms;
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (const char *)&value, sizeof value);
    setsockopt(s, SOL_SOCKET, SO_SNDTIMEO, (const char *)&value, sizeof value);
}

static SOCKET open_socket(const char *host, int port, int timeout_ms) {
    struct addrinfo hints, *list = NULL, *a;
    char service[16];
    SOCKET s = INVALID_SOCKET;
    memset(&hints, 0, sizeof hints);
    hints.ai_family = AF_INET;
    hints.ai_socktype = SOCK_STREAM;
    snprintf(service, sizeof service, "%d", port);
    if (getaddrinfo(host, service, &hints, &list)) return INVALID_SOCKET;
    for (a = list; a && s == INVALID_SOCKET; a = a->ai_next) {
        SOCKET candidate = socket(a->ai_family, a->ai_socktype, a->ai_protocol);
        u_long nonblocking = 1, blocking = 0;
        fd_set writable;
        struct timeval wait;
        if (candidate == INVALID_SOCKET) continue;
        ioctlsocket(candidate, FIONBIO, &nonblocking);
        connect(candidate, a->ai_addr, (int)a->ai_addrlen);
        FD_ZERO(&writable);
        FD_SET(candidate, &writable);
        wait.tv_sec = timeout_ms / 1000, wait.tv_usec = (timeout_ms % 1000) * 1000;
        if (select(0, NULL, &writable, NULL, &wait) == 1) {
            int code = 0, length = sizeof code;
            getsockopt(candidate, SOL_SOCKET, SO_ERROR, (char *)&code, &length);
            if (!code) {
                ioctlsocket(candidate, FIONBIO, &blocking);
                s = candidate;
                continue;
            }
        }
        closesocket(candidate);
    }
    freeaddrinfo(list);
    return s;
}

static int handshake(RiqClient *c, int metadata_only, SOCKET *out, char *error, int size) {
    unsigned char greeting[8 + 32], nonce[32], request[65], header[HEADER_BYTES], payload[RIQ_MAX_METADATA], proof[32];
    const unsigned char command = metadata_only ? 'M' : 'S';
    const unsigned char *parts[4];
    size_t lengths[4];
    uint32_t length;
    SOCKET s = open_socket(c->host, c->port, c->timeout_ms);
    int one = 1;
    if (s == INVALID_SOCKET) return fail(error, size, "cannot connect to the RF server");
    set_timeout(s, c->timeout_ms);
    setsockopt(s, IPPROTO_TCP, TCP_NODELAY, (const char *)&one, sizeof one);
    if (riq_receive_exact(s, greeting, sizeof greeting) != 1) goto broken;
    if (memcmp(greeting, RIQ_MAGIC, sizeof RIQ_MAGIC)) { closesocket(s); return fail(error, size, "Unsupported RF server protocol"); }
    if (BCryptGenRandom(NULL, nonce, sizeof nonce, BCRYPT_USE_SYSTEM_PREFERRED_RNG) < 0) goto broken;
    parts[0] = RIQ_MAGIC, lengths[0] = sizeof RIQ_MAGIC;
    parts[1] = greeting + 8, lengths[1] = 32;
    parts[2] = nonce, lengths[2] = 32;
    parts[3] = &command, lengths[3] = 1;
    request[0] = command;
    memcpy(request + 1, nonce, 32);
    if (!riq_hmac(c->key, c->key_length, parts, lengths, 4, request + 33)) goto broken;
    if (riq_send_all(s, request, sizeof request)) goto broken;
    if (riq_receive_exact(s, header, sizeof header) != 1) goto broken;
    length = (uint32_t)header[1] << 24 | (uint32_t)header[2] << 16 | (uint32_t)header[3] << 8 | header[4];
    if (header[0] != 'M' || length <= 32 || length > RIQ_MAX_METADATA) { closesocket(s); return fail(error, size, "Invalid RF metadata response"); }
    if (riq_receive_exact(s, payload, length) != 1) goto broken;
    parts[0] = greeting + 8, lengths[0] = 32;
    parts[1] = nonce, lengths[1] = 32;
    parts[2] = payload, lengths[2] = length - 32;
    if (!riq_hmac(c->key, c->key_length, parts, lengths, 3, proof) || !riq_same(proof, payload + length - 32, 32)) {
        closesocket(s);
        return fail(error, size, "RF server authentication failed");
    }
    memcpy(c->metadata, payload, length - 32);
    c->metadata[length - 32] = 0;
    c->metadata_size = (int)(length - 32);
    *out = s;
    return 0;
broken:
    closesocket(s);
    return fail(error, size, "the RF server did not answer (is the access token the same on both sides?)");
}

/* the "format" and "sample_rate" of the metadata: a plain scan, the full check is the caller's */
static int find_format(const char *text) {
    const char *at = strstr(text, "\"format\"");
    if (!at) return -1;
    at = strchr(at + 8, '"');
    if (!at) return -1;
    ++at;
    if (!strncmp(at, "cf32-le\"", 8)) return RIQ_CF32;
    if (!strncmp(at, "cs16-scaled-le\"", 15)) return RIQ_CS16;
    if (!strncmp(at, "cs8-scaled\"", 11)) return RIQ_CS8;
    if (!strncmp(at, "frames-v1\"", 10)) return RIQ_FRAMES;
    return -1;
}

int riq_connect(RiqClient *c, const char *host, int port, const char *token, int metadata_only, int timeout_ms, char *error, int size) {
    WSADATA wsa;
    SOCKET s;
    memset(c, 0, sizeof *c);
    c->socket = INVALID_SOCKET;
    if (!token || strlen(token) < 16 || strlen(token) > sizeof c->key) return fail(error, size, "RF access token must contain at least 16 bytes");
    if (WSAStartup(MAKEWORD(2, 2), &wsa)) return fail(error, size, "winsock");
    memcpy(c->key, token, strlen(token));
    c->key_length = strlen(token);
    snprintf(c->host, sizeof c->host, "%s", host);
    c->port = port, c->timeout_ms = timeout_ms > 0 ? timeout_ms : 5000;
    if (handshake(c, metadata_only, &s, error, size)) return -1;
    c->format = find_format(c->metadata);
    if (c->format < 0) { closesocket(s); return fail(error, size, "Unsupported remote IQ format"); }
    if (metadata_only) closesocket(s);
    else c->socket = s;
    return 0;
}

int riq_start_stream(RiqClient *c, char *error, int size) {
    char before[RIQ_MAX_METADATA];
    int before_size = c->metadata_size;
    SOCKET s;
    memcpy(before, c->metadata, sizeof before);
    if (c->socket != INVALID_SOCKET) return 0;
    if (handshake(c, 0, &s, error, size)) return -1;
    if (c->metadata_size != before_size || memcmp(before, c->metadata, (size_t)before_size)) {
        closesocket(s);
        return fail(error, size, "RF server configuration changed while preparing the receiver; reconnect");
    }
    c->socket = s;
    return 0;
}

static float load_le_float(const unsigned char *p) {
    float value;
    memcpy(&value, p, 4);
    return value;
}

int riq_receive(RiqClient *c, float *iq, int iq_floats, uint8_t *frame, int *count, char *error, int size) {
    unsigned char header[HEADER_BYTES];
    static unsigned char block[RIQ_BLOCK_BYTES];
    for (;;) {
        uint32_t length;
        uint64_t sequence = 0;
        int got, i;
        if (c->socket == INVALID_SOCKET && riq_start_stream(c, error, size)) return -1;
        got = riq_receive_exact(c->socket, header, sizeof header);
        if (got < 0) {
            char text[512];
            snprintf(text, sizeof text, "%s%.0f%s", (const char *)NO_DATA_FIRST, c->timeout_ms / 1000.0, (const char *)NO_DATA_LAST);
            return fail(error, size, text);
        }
        if (got == 0) return fail(error, size, "RF IQ connection closed");
        length = (uint32_t)header[1] << 24 | (uint32_t)header[2] << 16 | (uint32_t)header[3] << 8 | header[4];
        for (i = 0; i < 8; ++i) sequence = sequence << 8 | header[5 + i];
        if (header[0] == 'E' && length > 0 && length <= 1024) {
            char text[1100];
            if (riq_receive_exact(c->socket, block, length) != 1) return fail(error, size, "RF IQ connection closed");
            memcpy(text, block, length);
            text[length] = 0;
            return fail(error, size, text);
        }
        if (c->format == RIQ_FRAMES) {
            if (header[0] == 'K' && length == 0) continue;
            if (header[0] != 'F' || length == 0 || length > RIQ_MAX_FRAME_BYTES) return fail(error, size, "Invalid RF frame packet");
            if (c->has_next && sequence != c->next_sample) return fail(error, size, "RF frame discontinuity");
            if (riq_receive_exact(c->socket, frame, length) != 1) return fail(error, size, "RF IQ connection closed");
            c->next_sample = sequence + 1, c->has_next = 1;
            c->bytes_received += length;
            *count = (int)length;
            return RIQ_FRAME;
        } else {
            const int sample_bytes = c->format == RIQ_CF32 ? 8 : c->format == RIQ_CS16 ? 4 : 2;
            const int scale_bytes = c->format == RIQ_CF32 ? 0 : 4;
            int samples, k;
            if (header[0] != 'I' || length <= (uint32_t)scale_bytes || length > RIQ_BLOCK_BYTES || (length - scale_bytes) % sample_bytes)
                return fail(error, size, "Invalid RF IQ packet");
            if (c->has_next && sequence != c->next_sample) return fail(error, size, "RF IQ sample discontinuity");
            if (riq_receive_exact(c->socket, block, length) != 1) return fail(error, size, "RF IQ connection closed");
            samples = (int)((length - scale_bytes) / sample_bytes);
            if (samples * 2 > iq_floats) return fail(error, size, "RF IQ packet larger than the buffer");
            if (c->format == RIQ_CF32) {
                for (k = 0; k < samples * 2; ++k) iq[k] = load_le_float(block + 4 * k);
            } else {
                const float scale = load_le_float(block);
                if (!(scale > 0) || !isfinite(scale)) return fail(error, size, "Invalid RF IQ scale");
                if (c->format == RIQ_CS16) {
                    for (k = 0; k < samples * 2; ++k) iq[k] = (float)(int16_t)(block[4 + 2 * k] | block[5 + 2 * k] << 8) * scale;
                } else {
                    for (k = 0; k < samples * 2; ++k) iq[k] = (float)(int8_t)block[4 + k] * scale;
                }
            }
            for (k = 0; k < samples * 2; ++k)
                if (!isfinite(iq[k])) return fail(error, size, "Non-finite decoded RF IQ samples");
            c->next_sample = sequence + (uint64_t)samples, c->has_next = 1;
            c->samples_received += samples;
            c->bytes_received += length;
            *count = samples;
            return RIQ_IQ;
        }
    }
}

void riq_close(RiqClient *c) {
    if (c->socket != INVALID_SOCKET) {
        shutdown(c->socket, SD_BOTH);
        closesocket(c->socket);
        c->socket = INVALID_SOCKET;
    }
}
