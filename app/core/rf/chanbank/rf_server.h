/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The RF IQ server in C (core/rf/remote_iq.py IQServer): a TCP listener, the challenge/response handshake with the shared token, and a bounded queue
 * per client, fed with the post-resampler IQ (cf32 / cs16 / cs8) or with demodulated frames. The producer never waits for the network: a client
 * whose queue is full is disconnected with the reason. Windows. */
#ifndef T98_RF_SERVER_H
#define T98_RF_SERVER_H
#include "remote_iq_client.h"

#define IQS_MAX_CLIENTS 16

struct IqsPacket;
struct IqsSlot;

typedef struct IqServer {
    SOCKET listener;
    unsigned char key[256];
    size_t key_length;
    char *metadata;              /* the stream's JSON text */
    int format, max_clients, port, stopped;
    CRITICAL_SECTION lock;
    struct IqsSlot *slots[IQS_MAX_CLIENTS];
    int pending, closing;
    unsigned long long sample_index;
    long long bytes_sent, overruns;
    char last_disconnect[256];
    HANDLE accept_thread;
} IqServer;

/* 0, or -1 with the reason in error. format: RIQ_CF32 / RIQ_CS16 / RIQ_CS8 / RIQ_FRAMES */
int iqs_open(IqServer *s, const char *host, int port, const char *metadata, int format, const char *token, int max_clients, char *error, int size);
/* complex float32 pairs; the samples are counted even while nobody listens */
int iqs_publish(IqServer *s, const float *iq, int samples);
/* one FramePacket; 1 when a client took it. Same shape as ipc_server_send, for the correlator's frame callback */
int iqs_send_frame(const uint8_t *payload, size_t size, void *context);
void iqs_snapshot(IqServer *s, int *clients, long long *bytes, long long *overruns, char *last_disconnect, int size);
void iqs_close(IqServer *s);
#endif
