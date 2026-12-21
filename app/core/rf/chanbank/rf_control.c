/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The RF program's control socket: std_t98_30ch_multi_rf_backend._run_control_loop. A client of the supervisor's
 * control endpoint (it binds before starting the backend); each message (ipc/message_schema.py Control*Packet)
 * is checked as its decode() does and applied as the backend's setter does. Band switching, IQ capture and
 * HackRF gains are not in the program yet: those commands are reported and ignored. */
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#include "rf_control.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

void fe_set_correct(void *f, int enabled);

enum {
    MSG_SQUELCH = 6, MSG_GAIN = 7, MSG_HACKRF_GAIN = 10, MSG_CORRECT_IQ = 11, MSG_FREQ_AUTO = 12, MSG_BAND = 13,
    MSG_IQ_CAPTURE = 14, MSG_AUTO_GAIN = 15, MSG_CALL_CHANNELS = 16, MSG_EYE_CHANNELS = 17
};

static unsigned u16(const uint8_t *p) { return p[0] | (unsigned)p[1] << 8; }
static uint32_t u32(const uint8_t *p) { return u16(p) | (uint32_t)u16(p + 2) << 16; }
static float f32(const uint8_t *p) {
    const uint32_t v = u32(p);
    float f;
    memcpy(&f, &v, 4);
    return f;
}

static int failed(const char *what) {
    fprintf(stderr, "Control command failed: %s\n", what);
    fflush(stderr);
    return 0;
}

static int apply(Control *c, const uint8_t *p, size_t n) {
    unsigned kind;
    if (n < 4) return 0;
    kind = u16(p + 2);
    if (u16(p) != 1) return failed("Unsupported message version");
    switch (kind) {
    case MSG_SQUELCH:   /* "<HHf" */
        if (n != 8) return failed("Control squelch packet size mismatch.");
        if (c->gain) gc_set_squelch(c->gain, (double)f32(p + 4));
        return 0;
    case MSG_GAIN: {   /* "<HHBf": mode 0 manual, 1 the device's AGC, 2 ours */
        unsigned mode;
        if (n != 9 || (mode = p[4]) > 2) return failed("Invalid control gain packet.");
        if (c->gain) gc_set_gain_control(c->gain, mode != 0, (double)f32(p + 5), mode != 2);
        return 0;
    }
    case MSG_CALL_CHANNELS: {   /* "<HHBH" + count uint32 raster Hz */
        unsigned count, i;
        double *frequencies;
        if (n < 7) return failed("Invalid call channels control size");
        count = u16(p + 5);
        if (p[4] > 1 || n != 7 + 4 * (size_t)count) return failed("Invalid call channels control packet");
        frequencies = (double *)malloc((count ? count : 1) * sizeof(double));
        if (!frequencies) return 0;
        for (i = 0; i < count; ++i) frequencies[i] = (double)u32(p + 7 + 4 * i);
        if (c->gain) gc_set_call_channels(c->gain, frequencies, (int)count, p[4]);
        free(frequencies);
        return 0;
    }
    case MSG_EYE_CHANNELS: {   /* "<HHBH" + count uint16 channel indices */
        unsigned count, i;
        int *channels;
        if (n < 7) return failed("Invalid eye channels control size");
        count = u16(p + 5);
        if (p[4] > 1 || n != 7 + 2 * (size_t)count) return failed("Invalid eye channels control packet");
        channels = (int *)malloc((count ? count : 1) * sizeof(int));
        if (!channels) return 0;
        for (i = 0; i < count; ++i) channels[i] = (int)u16(p + 7 + 2 * i);
        if (c->eye) eye_set_channels(c->eye, channels, (int)count, p[4]);
        free(channels);
        return 0;
    }
    case MSG_AUTO_GAIN: {   /* "<HHBf": call hold, ceiling (0 = the device's range) */
        const double ceiling = n == 9 ? (double)f32(p + 5) : NAN;
        if (n != 9 || p[4] > 1 || !isfinite(ceiling) || ceiling < 0) return failed("Invalid auto gain control packet");
        if (c->gain) gc_set_auto_gain_options(c->gain, p[4], ceiling);
        return 0;
    }
    case MSG_CORRECT_IQ:   /* "<HHB" */
        if (n != 5 || p[4] > 1) return failed("Invalid Correct IQ control packet");
        if (c->frontend) fe_set_correct(c->frontend, p[4]);
        return 0;
    case MSG_FREQ_AUTO:   /* "<HHB" */
        if (n != 5 || p[4] > 1) return failed("Invalid frequency auto control packet");
        if (c->monitors && !c->replay && c->monitors->freq_error_on) c->monitors->fe_auto = p[4];
        return 0;
    case MSG_BAND: {   /* "<HHdH": centre Hz, channels */
        double center;
        uint64_t bits = (uint64_t)u32(p + 4) | (uint64_t)u32(p + 8) << 32;
        if (n != 14) return failed("Invalid band control packet");
        memcpy(&center, &bits, 8);
        if (!isfinite(center) || center <= 0 || !u16(p + 12)) return failed("Invalid band control packet");
        if (c->replay || !c->requests) return failed("band switch needs a local SDR");
        EnterCriticalSection(&c->requests->lock);
        c->requests->band = 1, c->requests->band_center_hz = center, c->requests->band_channels = (int)u16(p + 12);
        LeaveCriticalSection(&c->requests->lock);
        return 0;
    }
    case MSG_IQ_CAPTURE: {   /* "<HHdH" + the UTF-8 path */
        double seconds;
        unsigned length;
        uint64_t bits;
        if (n < 14) return failed("Invalid IQ capture control size");
        bits = (uint64_t)u32(p + 4) | (uint64_t)u32(p + 8) << 32;
        memcpy(&seconds, &bits, 8);
        length = u16(p + 12);
        if (n != 14 + (size_t)length || !length || !c->requests || length >= sizeof c->requests->capture_path ||
            !isfinite(seconds) || seconds <= 0 || seconds > 3600)
            return failed("Invalid IQ capture control packet");
        if (c->replay || !c->requests) return failed("IQ capture is not available while replaying");
        EnterCriticalSection(&c->requests->lock);
        memcpy(c->requests->capture_path, p + 14, length);
        c->requests->capture_path[length] = 0;
        c->requests->capture_seconds = seconds, c->requests->capture = 1;
        LeaveCriticalSection(&c->requests->lock);
        return 0;
    }
    case MSG_HACKRF_GAIN: {   /* "<HHBBBB": auto, LNA 0..40 in 8 dB steps, VGA 0..62 in 2 dB steps, AMP */
        if (n != 8 || p[4] > 1 || p[7] > 1 || p[5] > 40 || p[5] % 8 || p[6] > 62 || p[6] % 2) return failed("Invalid control HackRF gain packet");
        if (c->gain) gc_set_hackrf_gain_control(c->gain, p[4], p[5], p[6], p[7]);
        return 0;
    }
    default:
        return 0;
    }
}

static DWORD WINAPI control_loop(LPVOID argument) {
    Control *c = (Control *)argument;
    SOCKET s = ipc_connect(&c->address, 250, 10000);
    Buffer received = {0};
    u_long blocking = 0;
    if (s == INVALID_SOCKET) return 0;
    ioctlsocket(s, FIONBIO, &blocking);   /* this thread only waits for commands */
    for (;;) {
        int got;
        if (ipc_reserve(&received, 65536)) break;
        got = recv(s, (char *)received.data + received.size, 65536, 0);
        if (got <= 0) break;   /* the supervisor closed the socket: it is stopping the backend */
        received.size += (size_t)got;
        while (received.size >= 4) {
            const size_t length = (size_t)received.data[0] << 24 | (size_t)received.data[1] << 16 |
                                  (size_t)received.data[2] << 8 | received.data[3];
            if (length > IPC_MAX_MESSAGE) goto done;
            if (received.size < 4 + length) break;
            apply(c, received.data + 4, length);
            ipc_consume(&received, 4 + length);
        }
    }
done:
    closesocket(s);
    free(received.data);
    return 0;
}

int control_start(Control *c, const char *endpoint) {
    if (ipc_parse_endpoint(endpoint, &c->address)) return -1;
    c->thread = CreateThread(NULL, 0, control_loop, c, 0, NULL);
    return c->thread ? 0 : -1;
}
