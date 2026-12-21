/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The RF IQ server's client in C (core/rf/remote_iq.py IQClient): the TCP connection with its challenge/response (HMAC-SHA256
 * over the shared token), the stream's metadata, and the packets (IQ in cf32 / cs16 / cs8, demodulated frames, keepalives).
 * Used by rf_backend.exe (the stream) and by the plan builder (the metadata). Windows (winsock, bcrypt). */
#ifndef T98_REMOTE_IQ_CLIENT_H
#define T98_REMOTE_IQ_CLIENT_H
#include <winsock2.h>
#include <windows.h>
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define RIQ_BLOCK_BYTES 65536
#define RIQ_MAX_METADATA 8192
#define RIQ_MAX_FRAME_BYTES 4096
#define RIQ_DEFAULT_PORT 9850

enum { RIQ_CF32 = 0, RIQ_CS16 = 1, RIQ_CS8 = 2, RIQ_FRAMES = 3 };
enum { RIQ_IQ = 1, RIQ_FRAME = 2 };   /* riq_receive: what came */

typedef struct {
    SOCKET socket;
    unsigned char key[256];
    size_t key_length;
    char host[256];
    int port, timeout_ms, format;
    char metadata[RIQ_MAX_METADATA];   /* the server's JSON text (without its proof) */
    int metadata_size;
    int has_next;
    uint64_t next_sample;
    long long bytes_received, samples_received;
} RiqClient;

/* 0 on success; -1 with the reason in error. metadata_only: the connection ends after the metadata. */
int riq_connect(RiqClient *c, const char *host, int port, const char *token, int metadata_only, int timeout_ms, char *error, int size);
/* the stream's subscription after a metadata-only handshake with defer_stream (a second connection, the same metadata) */
int riq_start_stream(RiqClient *c, char *error, int size);
/* One packet. RIQ_IQ: complex float32 pairs into iq (capacity iq_floats floats), *count samples; RIQ_FRAME: the FramePacket bytes into frame,
 * *count their size; keepalives are consumed. -1 with the reason in error when the stream failed. */
int riq_receive(RiqClient *c, float *iq, int iq_floats, uint8_t *frame, int *count, char *error, int size);
void riq_close(RiqClient *c);

/* shared with the server (rf_server.c) */
extern const unsigned char RIQ_MAGIC[8];
int riq_hmac(const unsigned char *key, size_t key_length, const unsigned char *const *parts, const size_t *lengths, int count, unsigned char out[32]);
int riq_same(const unsigned char *a, const unsigned char *b, size_t n);
int riq_receive_exact(SOCKET s, unsigned char *out, size_t count);   /* 1, 0 when the connection closed, -1 on a timeout or an error */
int riq_send_all(SOCKET s, const unsigned char *data, size_t count);

#ifdef __cplusplus
}
#endif
#endif
