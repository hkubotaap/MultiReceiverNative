/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* rf_backend.exe: the RF backend's C pipeline as a program (Python removal; native_ui/RF_BACKEND.md).
 *
 * The pipeline plan (JSON written by the Python backend, std_t98_30ch_multi_rf_backend.pipeline_plan: the
 * front end's, the channel bank's and the correlator's construction arguments and the radio's setup) builds
 * frontend.c, chanbank.c and rf_correlator.c. Input: an IQ capture in the backend's batches (FrontEndBlock.feed)
 * or the radio (sdrio, rf_radio.c; FrontEndBlock._radio_work). Output: files, or the frame endpoint (a one-client
 * push server, STD_T98_MULTI_FRAME_SOCKET, else 127.0.0.1:48811) and --status-socket (ipc_tcp.c).
 *
 *   rf_backend.exe --plan plan.json (--replay capture.cf32 | --radio) [--seconds S] [--sample-clock]
 *                  [--frames-out file] [--status-out file] [--status-socket host:port] [--app-root dir]
 *
 * --sample-clock: the correlator's clock is the capture's sample count (1000 s + samples / rate), as in
 * rf_replay_compare.py, so the output can be compared byte for byte with the Python backend's
 * (tests/test_rf_backend_program.py). Frames: each packet as a 4-byte little-endian length and its bytes.
 * Status: one "channel<TAB>json" line per text. Also supports monitors, auto gain, controls, band switching,
 * IQ capture, weak/dual demodulation and two local SDRs (native_ui/RF_MULTIPATH.md). */
#define _CRT_SECURE_NO_WARNINGS   /* fopen of the plan, the capture and the output files */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <math.h>
#include <string.h>
#include <time.h>

#include "ipc_tcp.h"
#include "mini_json.h"
#include "rf_gain_loop.h"
#include "rf_monitors.h"
#include "rf_control.h"
#include "rf_eye.h"
#include "py_float.h"
#include "rf_radio.h"
#include "rf_dqpsk.h"
#include "remote_iq_client.h"
#include "rf_server.h"
#include "rf_select.h"

#define STATUS_SOURCE_RF 5

typedef struct fe_t fe_t;
typedef struct cb_bank cb_bank;
typedef struct rc_t rc_t;
fe_t *fe_create(int nfft, const float *pfb_taps, int n_pfb_taps, int interp, int decim, const float *rs_taps,
                int n_rs_taps, int rotate, double inc, int nout, const int *map, int correct);
int fe_process(fe_t *f, const float *in_f, int n_in, float *pre_f, float *cor_f, int out_cap, float *chan_f,
               int chan_cap, int *nt);
int fe_max_steps(const fe_t *f, int max_samples);
void fe_destroy(fe_t *f);
cb_bank *cb_create(int nch, int interp, const float *rs_taps, int rs_ntaps, double squelch_db, double squelch_alpha,
                   float demod_gain, int dc_len, const float *rx_taps, int rx_ntaps, float sps, float loop_bw,
                   float damping, float ted_gain, float max_dev, int nthreads);
int cb_process(cb_bank *b, const float *const *in, int n, float *const *out, int cap, int *count);
void cb_powers(const cb_bank *b, double *out);
void cb_set_enabled(cb_bank *b, int index, int enabled);
int cb_set_alternate(cb_bank *b,int index,cb_bank *other,int local);
void cb_backlogs(const cb_bank *b,int *out);
void cb_copy_threshold(cb_bank *target,const cb_bank *source);
int cb_set_lookback(cb_bank *b, int samples);
void cb_destroy(cb_bank *b);
typedef int (*RcSend)(const uint8_t *payload, size_t size, void *context);
typedef void (*RcPublish)(int channel_id, const char *json, size_t size, void *context);
typedef double (*RcMonotonic)(void *context);
typedef long long (*RcMonotonicNs)(void *context);
rc_t *rc_create(int channels, const float *word, int word_length, double error_threshold_ratio, float input_gain,
                int flywheel_probe);
void rc_set_callbacks(rc_t *c, RcSend send, RcPublish publish, RcMonotonic monotonic, RcMonotonicNs monotonic_ns,
                      void *context);
void rc_set_ghost_plan(rc_t *c, int has, double spur_step_hz, double spacing_hz, double center_index,
                       double lo_channels, int num_channels);
int rc_set_bank(rc_t *c, const cb_bank *bank, double sps, int lookback_samples, double symbol_gain, int frame_refine);
void rc_set_backfill(rc_t *c, int backfill);
int rc_set_lookback(rc_t *c, int lookback);
int rc_process(rc_t *c, const float *const *rows, const int *counts, const double *power);
void rc_destroy(rc_t *c);
void rc_stats(const rc_t *c, double *last_detect_at, long long *sync_detect_count);
void rc_set_standard(rc_t *weak,rc_t *standard);
void rc_symbol_counts(const rc_t *c,long long *seen);
int rc_sending_start(const rc_t *c,double *start);

typedef struct {
    rc_t *rc;
    double *last_detect;
} Counts;

static void sync_counts(long long *out, void *context) {   /* the correlator's sync_detect_count, for the gain loop */
    Counts *k = (Counts *)context;
    rc_stats(k->rc, k->last_detect, out);
}

static void monitor_counts(long long *counts, double *last_detect, void *context) {
    rc_stats(((Counts *)context)->rc, last_detect, counts);
}

static long long *counts_scratch(int channels) {   /* rc_stats wants both arrays */
    static __declspec(thread) long long *scratch;
    static __declspec(thread) int size;
    if (channels > size) {
        free(scratch);
        scratch = (long long *)calloc((size_t)channels, sizeof(long long));
        size = scratch ? channels : 0;
    }
    return scratch;
}

void fe_set_map(fe_t *f, const int *map, int n);
void rc_request_reset(rc_t *c);

/* ---- band switch and IQ capture (asked on the control socket, done here between batches) ---------------------- */

typedef struct {
    double rf_freq, freq_offset, lo_offset, applied, rate;
    int num_channels, nfft;
    double spur_step, spacing;
    const Json *args;
    FILE *capture;
    char capture_path[1024];
    ULONGLONG capture_end;
} Band;

static void json_string(char **o, const char *text) {   /* json.dumps of UTF-8 text, ensure_ascii */
    const unsigned char *p = (const unsigned char *)text;
    *(*o)++ = '"';
    while (*p) {
        unsigned code;
        int extra;
        if (*p < 0x80) {
            if (*p == '"' || *p == '\\') *(*o)++ = '\\', *(*o)++ = (char)*p;
            else if (*p < 0x20) *o += sprintf(*o, "\\u%04x", *p);
            else *(*o)++ = (char)*p;
            ++p;
            continue;
        }
        extra = *p >= 0xf0 ? 3 : *p >= 0xe0 ? 2 : 1;
        code = *p++ & (0x3f >> extra);
        while (extra-- && *p) code = code << 6 | (*p++ & 0x3f);
        if (code >= 0x10000) {
            code -= 0x10000;
            *o += sprintf(*o, "\\u%04x\\u%04x", 0xd800 + (code >> 10), 0xdc00 + (code & 0x3ff));
        } else
            *o += sprintf(*o, "\\u%04x", code);
    }
    *(*o)++ = '"';
    **o = 0;
}

static void build_channel_map(int nfft, int num, int *map) {   /* backend_config.build_channel_map */
    int at = 0, i, neg = num / 2, pos = num - num / 2 - 1;
    unsigned char *used = (unsigned char *)calloc((size_t)nfft, 1);
    for (i = nfft - neg; i < nfft; ++i) map[at++] = i;
    map[at++] = 0;
    for (i = 1; i <= pos; ++i) map[at++] = i;
    for (i = 0; i < at; ++i) used[map[i]] = 1;
    for (i = 0; i < nfft; ++i)
        if (!used[i]) map[at++] = i;
    free(used);
}

static void publish_capture(Status *status, const char *state, const char *path, double seconds, long long bytes) {
    char text[8192], *o = text, number[64];
    o += sprintf(o, "{\"iq_capture\":{\"state\":\"%s\",\"path\":", state);
    json_string(&o, path);
    pf_json(seconds, number, sizeof number);
    o += sprintf(o, ",\"seconds\":%s", number);
    if (bytes >= 0) o += sprintf(o, ",\"bytes\":%lld", bytes);
    o += sprintf(o, "}}");
    ipc_status_publish(0, text, (size_t)(o - text), status);
}

static void finish_capture(Band *b, Status *status) {
    long long size;
    fflush(b->capture);
    size = _ftelli64(b->capture);
    fclose(b->capture);
    b->capture = NULL;
    publish_capture(status, "done", b->capture_path, (double)size / 8 / b->rate, size);
}

static FILE *open_utf8(const char *path, const wchar_t *mode) {
    wchar_t wide[1024];
    FILE *f = NULL;
    if (!MultiByteToWideChar(CP_UTF8, 0, path, -1, wide, 1024)) return NULL;
    return _wfopen_s(&f, wide, mode) ? NULL : f;
}

/* start_iq_capture: the stream before the DC correction for seconds into path, path.json beside it */
static void start_capture(Band *b, Status *status, const char *path, double seconds) {
    char meta_path[1100], text[16384], *o = text, number[64], started[32];
    const char *name = strrchr(path, '\\') ? strrchr(path, '\\') + 1 : strrchr(path, '/') ? strrchr(path, '/') + 1 : path;
    const Json *arg;
    time_t clock = time(NULL);
    struct tm local;
    FILE *f;
    if (b->capture) fclose(b->capture), b->capture = NULL;
    {   /* path.parent.mkdir(parents=True) */
        wchar_t wide[1024], *cut;
        MultiByteToWideChar(CP_UTF8, 0, path, -1, wide, 1024);
        for (cut = wide + 3; (cut = wcspbrk(cut, L"\\/")) != NULL; ++cut) {
            const wchar_t keep = *cut;
            *cut = 0;
            CreateDirectoryW(wide, NULL);
            *cut = keep;
        }
    }
    localtime_s(&local, &clock);
    strftime(started, sizeof started, "%Y-%m-%d %H:%M:%S", &local);
    o += sprintf(o, "{\"sample_rate\":");
    pf_json(b->rate, number, sizeof number), o += sprintf(o, "%s,\"seconds\":", number);
    pf_json(seconds, number, sizeof number), o += sprintf(o, "%s,\"started\":\"%s\",\"center_hz\":", number, started);
    pf_json(b->rf_freq, number, sizeof number), o += sprintf(o, "%s,\"num_channels\":%d,\"freq_err_offset_hz\":", number, b->num_channels);
    pf_json(b->applied, number, sizeof number), o += sprintf(o, "%s,\"lo_offset_hz\":", number);
    pf_json(b->lo_offset, number, sizeof number), o += sprintf(o, "%s,\"args\":[", number);
    for (arg = b->args ? b->args->child : NULL; arg; arg = arg->next) {
        if (arg != b->args->child) *o++ = ',';
        if (o - text > 15000) break;
        json_string(&o, arg->string ? arg->string : "");
    }
    o += sprintf(o, "],\"replay\":");
    {
        char replay[1200];
        snprintf(replay, sizeof replay, "python std_t98_30ch_multi_rf_backend.py <args> --replay %s", name);
        json_string(&o, replay);
    }
    o += sprintf(o, "}");
    snprintf(meta_path, sizeof meta_path, "%s.json", path);
    if ((f = open_utf8(meta_path, L"wb"))) {
        fwrite(text, 1, (size_t)(o - text), f);
        fclose(f);
    }
    if (!(b->capture = open_utf8(path, L"wb"))) {
        fprintf(stderr, "Control command failed: cannot write %s\n", path);
        return;
    }
    snprintf(b->capture_path, sizeof b->capture_path, "%s", path);
    b->capture_end = GetTickCount64() + (ULONGLONG)(seconds * 1000);
    publish_capture(status, "recording", path, seconds, -1);
}

static long long radio_overflows(void *context) {
    unsigned long long stats[4];
    radio_stats((Radio *)context, stats);
    return (long long)stats[0];
}

typedef struct {
    Radio *radio;
    double base_hz;
} Retune;

static int retune_radio(double offset_hz, void *context) {   /* retune_freq_error */
    Retune *t = (Retune *)context;
    return radio_set_frequency(t->radio, t->base_hz + offset_hz);
}

typedef struct {
    RfSelector *selector;
    void *outlet;
    HANDLE thread;
    volatile LONG stop;
    CRITICAL_SECTION lock;
    LONG generation;
    double center;
    int channels, sample_clock;
    const char *secondary;
    char app_root[1024], seconds[64];
} Pair;
static DWORD WINAPI pair_work(void *context);
static void pair_stop(Pair *p){
    if(!p||!p->thread)return;
    InterlockedExchange(&p->stop,1);
    WaitForSingleObject(p->thread,INFINITE);CloseHandle(p->thread);p->thread=NULL;
}

typedef struct {
    FILE *frames, *status;
    Server *frame_server;
    IqServer *net_server;   /* an RF IQ server's clients take the frames instead */
    Status *status_client;
    int sample_clock;
    long long fed;
    double rate;
    long long frame_count, status_count;
    RfSelector *selector;
    Pair *pair;
    int receiver;
    rc_t *frame_source;
    int source,channels,quiet;
    double channel_rate,*anchor_at;
    long long *anchor_symbol;
    int *backlogs;
    long long *seen;
} Run;
static double monotonic(void *context);

static int send_direct(const uint8_t *payload, size_t size, void *context) {
    Run *r = (Run *)context;
    uint8_t length[4] = {(uint8_t)size, (uint8_t)(size >> 8), (uint8_t)(size >> 16), (uint8_t)(size >> 24)};
    ++r->frame_count;
    if (r->net_server) return iqs_send_frame(payload, size, r->net_server);
    if (r->frame_server) return ipc_server_send(payload, size, r->frame_server);
    if (r->frames) {
        fwrite(length, 1, 4, r->frames);
        fwrite(payload, 1, size, r->frames);
    }
    return 1;
}
static int pair_frame(const uint8_t *payload,size_t size,double at,void *context){
    Pair *p=(Pair*)context;(void)at;return send_direct(payload,size,p->outlet);
}
static int selected_frame(const uint8_t *payload,size_t size,double at,void *context) {
    Run *r=(Run*)context;
    return r->pair?rfs_offer(r->pair->selector,r->receiver,payload,size,at,isfinite(at),monotonic(r)):send_direct(payload,size,r);
}
static int send_frame(const uint8_t *payload,size_t size,void *context) {
    Run *r=(Run*)context;
    if(r->selector||r->pair){
        double start=0,at=0;const int channel=(int)(payload[16]|payload[17]<<8)-1;
        const int has=rc_sending_start(r->frame_source,&start);
        if(has)at=r->anchor_at[channel]+(start-r->anchor_symbol[channel])*r->channel_rate/2400.0;
        return r->selector?rfs_offer(r->selector,r->source,payload,size,at,has,monotonic(r)):
            rfs_offer(r->pair->selector,r->receiver,payload,size,at,has,monotonic(r));
    }
    return send_direct(payload,size,r);
}

static void publish(int channel, const char *json, size_t size, void *context) {
    Run *r = (Run *)context;
    if(r->quiet)return;
    ++r->status_count;
    if (r->status_client) ipc_status_publish(channel, json, size, r->status_client);
    if (r->status) {
        fprintf(r->status, "%d\t", channel);
        fwrite(json, 1, size, r->status);
        fputc('\n', r->status);
    }
}

static long long qpc_ns(void) {   /* time.monotonic_ns() as the other processes read it (ipc_monotonic_ns) */
    return ipc_monotonic_ns();
}

static double monotonic(void *context) {
    const Run *r = (const Run *)context;
    return r->sample_clock ? 1000.0 + (double)r->fed / r->rate : (double)((long long)GetTickCount64() * 1000000) / 1e9;   /* time.monotonic() */
}

static long long monotonic_ns(void *context) {
    const Run *r = (const Run *)context;
    return r->sample_clock ? 1000000000000LL + (long long)((double)r->fed * 1e9 / r->rate) : qpc_ns();
}

static char *read_text(const char *path, size_t *size) {
    FILE *f = fopen(path, "rb");
    char *text = NULL;
    long n;
    if (!f) return NULL;
    if (!fseek(f, 0, SEEK_END) && (n = ftell(f)) > 0 && !fseek(f, 0, SEEK_SET) && (text = (char *)malloc((size_t)n + 1))) {
        *size = fread(text, 1, (size_t)n, f);
        text[*size] = 0;
    }
    fclose(f);
    return text;
}

static int fail(const char *message) {
    fprintf(stderr, "rf_backend: %s\n", message);
    return 1;
}

/* ---- an RF IQ server as the input (IQNetworkSource) and the frame relay (_relay_remote_frames) ------------------------ */

typedef struct {
    RiqClient client;
    CRITICAL_SECTION lock;
    float *ring;                 /* complex float32 pairs, one second of the stream */
    size_t capacity, head, count;   /* in floats */
    HANDLE ready, thread;
    char failure[512];
    int failed, closed;
} RemoteSource;

static DWORD WINAPI remote_reader(LPVOID argument) {   /* IQNetworkSource._receive: TCP is read apart from the processing */
    RemoteSource *r = (RemoteSource *)argument;
    static float block[RIQ_BLOCK_BYTES + 64];   /* a cs8 packet holds up to 32766 samples */
    for (;;) {
        char error[512] = "";
        int samples = 0, kind;
        kind = riq_receive(&r->client, block, (int)(sizeof block / sizeof block[0]), NULL, &samples, error, sizeof error);
        EnterCriticalSection(&r->lock);
        if (r->closed) { LeaveCriticalSection(&r->lock); return 0; }
        if (kind != RIQ_IQ) {
            snprintf(r->failure, sizeof r->failure, "%s", error), r->failed = 1;
            LeaveCriticalSection(&r->lock);
            SetEvent(r->ready);
            return 0;
        }
        if (r->count + (size_t)samples * 2 > r->capacity) {
            snprintf(r->failure, sizeof r->failure, "RF IQ client decode buffer full: decoding cannot keep up with the incoming stream (1 second limit)");
            r->failed = 1;
            LeaveCriticalSection(&r->lock);
            SetEvent(r->ready);
            return 0;
        }
        {
            size_t tail = (r->head + r->count) % r->capacity, k, floats = (size_t)samples * 2;
            for (k = 0; k < floats; ++k) r->ring[(tail + k) % r->capacity] = block[k];
            r->count += floats;
        }
        LeaveCriticalSection(&r->lock);
        SetEvent(r->ready);
    }
}

static int remote_open(RemoteSource *r, const Json *remote, char *error, int size) {
    const char *host = json_get(remote, "host") && json_get(remote, "host")->string ? json_get(remote, "host")->string : "";
    const char *token = getenv("STD_T98_RF_TOKEN");
    const double rate = json_number(json_get(remote, "sample_rate"), 0);
    memset(r, 0, sizeof *r);
    if (riq_connect(&r->client, host, (int)json_number(json_get(remote, "port"), 9850), token ? token : "", 0, 5000, error, size)) return -1;
    {
        const char *expected = getenv("STD_T98_RF_METADATA");
        if (expected && *expected && strcmp(expected, r->client.metadata)) {
            riq_close(&r->client);
            return snprintf(error, (size_t)size, "RF server configuration changed; reconnect"), -1;
        }
    }
    r->capacity = (size_t)(rate > RIQ_BLOCK_BYTES / 8.0 ? rate : RIQ_BLOCK_BYTES / 8.0) * 2;
    if (!(r->ring = (float *)malloc(r->capacity * sizeof(float)))) return snprintf(error, (size_t)size, "out of memory"), -1;
    InitializeCriticalSection(&r->lock);
    r->ready = CreateEventW(NULL, FALSE, FALSE, NULL);
    r->thread = CreateThread(NULL, 0, remote_reader, r, 0, NULL);
    return r->thread ? 0 : -1;
}

/* up to count complex samples, waiting for all of them (the batch) or the timeout: the count, 0, or -1 once the stream failed and drained */
static int remote_read(RemoteSource *r, float *out, int count, int timeout_ms) {
    const size_t want = (size_t)count * 2;
    size_t got = 0;
    const ULONGLONG deadline = GetTickCount64() + (ULONGLONG)timeout_ms;
    for (;;) {
        EnterCriticalSection(&r->lock);
        while (got < want && r->count) {
            out[got++] = r->ring[r->head];
            r->head = (r->head + 1) % r->capacity;
            --r->count;
        }
        if (got == want) { LeaveCriticalSection(&r->lock); return count; }
        if (r->failed && !r->count) { LeaveCriticalSection(&r->lock); return got ? (int)(got / 2) : -1; }
        LeaveCriticalSection(&r->lock);
        if (GetTickCount64() >= deadline) return (int)(got / 2);
        WaitForSingleObject(r->ready, 20);
    }
}

static void remote_close(RemoteSource *r) {
    EnterCriticalSection(&r->lock);
    r->closed = 1;
    LeaveCriticalSection(&r->lock);
    riq_close(&r->client);
    WaitForSingleObject(r->thread, 1000);
}

static double remote_buffer_ms(RemoteSource *r, double rate) {
    size_t floats;
    EnterCriticalSection(&r->lock);
    floats = r->count;
    LeaveCriticalSection(&r->lock);
    return (double)(floats / 2) * 1000.0 / rate;
}

/* "rf_network", as _relay_remote_frames and IQNetworkSource publish it: the endpoint, the bytes, the server's metadata (its own text) */
static void publish_network(Status *status, const char *endpoint, const RiqClient *c, int with_buffer, double buffer_ms) {
    char text[RIQ_MAX_METADATA + 512], number[64], *o = text;
    o += sprintf(o, "{\"rf_network\":{\"mode\":\"client\",\"endpoint\":\"%s\",\"bytes\":%lld,\"metadata\":%s,\"clients\":1", endpoint,
                 c->bytes_received, c->metadata);
    if (with_buffer) {
        pf_json(buffer_ms, number, sizeof number);
        o += sprintf(o, ",\"buffer_ms\":%s", number);
    }
    o += sprintf(o, "}}");
    ipc_status_publish(0, text, (size_t)(o - text), status);
}

/* a frame server's client: the server demodulated, the frames go on to the protocol service */
static int run_relay(const Json *relay, const char *status_socket, const char *stop_file) {
    RiqClient client;
    Server frame_server;
    Status status;
    char error[512] = "", endpoint[300];
    struct sockaddr_in address;
    const char *frame_endpoint = getenv("STD_T98_MULTI_FRAME_SOCKET"), *token = getenv("STD_T98_RF_TOKEN");
    const char *host = json_get(relay, "host") && json_get(relay, "host")->string ? json_get(relay, "host")->string : "";
    int port = (int)json_number(json_get(relay, "port"), 9850), count = 0;
    ULONGLONG report_at = 0;
    uint8_t frame[RIQ_MAX_FRAME_BYTES];
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa)) return fail("winsock");
    memset(&frame_server, 0, sizeof frame_server);
    memset(&status, 0, sizeof status);
    status.socket = INVALID_SOCKET, status.source = STATUS_SOURCE_RF;
    if (status_socket && !ipc_parse_endpoint(status_socket, &address)) status.socket = ipc_connect(&address, 50, 1000);
    if (ipc_parse_endpoint(frame_endpoint && *frame_endpoint ? frame_endpoint : "127.0.0.1:48811", &address)) return fail("the frame endpoint must be host:port");
    if (ipc_server_open(&frame_server, &address)) return fail("the frame port is already in use by another process");
    if (riq_connect(&client, host, port, token ? token : "", 0, 5000, error, sizeof error)) {
        fprintf(stderr, "Remote frame connection ended: %s\n", error);
        return 1;
    }
    {
        const char *expected = getenv("STD_T98_RF_METADATA");
        if (expected && *expected && strcmp(expected, client.metadata)) {
            riq_close(&client);
            return fail("RF server configuration changed; reconnect");
        }
    }
    snprintf(endpoint, sizeof endpoint, "%s:%d", host, port);
    printf("Receiving demodulated frames from %s\n", endpoint);
    fflush(stdout);
    for (;;) {
        const ULONGLONG now = GetTickCount64();
        if (stop_file && GetFileAttributesA(stop_file) != INVALID_FILE_ATTRIBUTES) break;
        if (now >= report_at) {
            if (status.socket != INVALID_SOCKET) publish_network(&status, endpoint, &client, 0, 0);
            ipc_status_flush(&status);
            report_at = now + 1000;
        }
        if (riq_receive(&client, NULL, 0, frame, &count, error, sizeof error) != RIQ_FRAME) {
            fprintf(stderr, "Remote frame connection ended: %s\n", error);
            riq_close(&client);
            return 1;
        }
        ipc_server_send(frame, (size_t)count, &frame_server);
    }
    riq_close(&client);
    return 0;
}

#define RADIO_STALL_SECONDS 10

typedef struct {cb_bank *bank;int *indices,count;} Alternate;
static cb_bank *make_bank(const Json *j,int channels,const Json *resampler,int threads) {
    int nt=0,nrx=0;float *taps=json_floats(resampler?resampler:json_get(j,"resampler_taps"),&nt),*rx=json_floats(json_get(j,"rx_taps"),&nrx);
    cb_bank *b=NULL;
    rfs_fft_lock();
    if(taps&&rx)b=cb_create(channels,(int)json_number(json_get(j,"interp"),0),taps,nt,json_number(json_get(j,"squelch_db"),0),json_number(json_get(j,"squelch_alpha"),0),
        (float)json_number(json_get(j,"demod_gain"),0),(int)json_number(json_get(j,"dc_length"),0),rx,nrx,(float)json_number(json_get(j,"sps"),0),(float)json_number(json_get(j,"loop_bw"),0),
        (float)json_number(json_get(j,"damping"),0),(float)json_number(json_get(j,"ted_gain"),0),(float)json_number(json_get(j,"max_deviation"),0),threads);
    rfs_fft_unlock();
    free(taps);free(rx);return b;
}
static int remap_alternate(Alternate *a,cb_bank *primary,const Json *j,int capacity,double center,int channels,double spacing) {
    const Json *alt=json_get(j,"alternate"),*frequencies=json_get(alt,"frequencies"),*p;
    int *indices=(int*)malloc((size_t)capacity*sizeof(int)),n=0,i,k;
    if(!indices)return -1;
    for(i=0;i<channels;++i)for(p=frequencies?frequencies->child:NULL;p;p=p->next)
        if(fabs(p->number-center-(i-channels/2)*spacing)<spacing*1e-6){indices[n++]=i;break;}
    if(n==a->count&&(!n||!memcmp(indices,a->indices,(size_t)n*sizeof(int)))){free(indices);return 0;}
    for(i=0;i<a->count;++i)cb_set_alternate(primary,a->indices[i],NULL,0);
    rfs_fft_lock();cb_destroy(a->bank);rfs_fft_unlock();free(a->indices);a->bank=NULL;a->indices=indices;a->count=n;
    if(!n)return 0;
    a->bank=make_bank(j,n,json_get(alt,"resampler_taps"),1);if(!a->bank)return -1;
    k=(int)json_number(json_get(j,"lookback_samples"),0);if(k>0&&cb_set_lookback(a->bank,k))return -1;
    for(i=0;i<n;++i)if(cb_set_alternate(primary,indices[i],a->bank,i))return -1;
    return 0;
}
static int timing_init(Run *r,int channels,double rate) {
    r->channels=channels;r->channel_rate=rate;
    r->anchor_at=(double*)calloc((size_t)channels,sizeof(double));r->anchor_symbol=(long long*)calloc((size_t)channels,sizeof(long long));
    r->backlogs=(int*)calloc((size_t)channels,sizeof(int));r->seen=(long long*)calloc((size_t)channels,sizeof(long long));
    return r->anchor_at&&r->anchor_symbol&&r->backlogs&&r->seen?0:-1;
}
static int chain_process(Run *r,cb_bank *bank,rc_t *rc,const float *const *rows,const int *counts,const double *power,double end,const Json *params) {
    const double sps=json_number(json_get(params,"sps"),0),interp=json_number(json_get(params,"interp"),1);
    int i;
    if(r->selector||r->pair){
        cb_backlogs(bank,r->backlogs);rc_symbol_counts(rc,r->seen);
        for(i=0;i<r->channels;++i)if(counts[i]){r->anchor_symbol[i]=r->seen[i]+counts[i]-1;r->anchor_at[i]=end-(r->backlogs[i]+sps-3.5)/interp;}
    }
    if(rc_process(rc,rows,counts,power))return -1;
    if(r->selector){rc_symbol_counts(rc,r->seen);for(i=0;i<r->channels;++i)
        rfs_progress(r->selector,r->source,i,r->anchor_at[i]+(r->seen[i]-r->anchor_symbol[i])*r->channel_rate/2400.0);}
    if(r->pair&&!r->selector){rc_symbol_counts(rc,r->seen);for(i=0;i<r->channels;++i)
        rfs_progress(r->pair->selector,r->receiver,i,r->anchor_at[i]+(r->seen[i]-r->anchor_symbol[i]-196)*r->channel_rate/2400.0);}
    return 0;
}

static int rf_backend_run(int argc, char **argv,Pair *pair,int receiver,const char *inline_plan) {
    const char *plan_path = NULL, *replay = NULL, *frames_out = NULL, *status_out = NULL, *status_socket = NULL;
    char app_root[1024] = "";
    int use_radio = 0, live = 0, remote_mode = 0, wait_for_reader = 0, delete_plan = 0, server_mode = 0, server_iq = 0;
    int realtime_replay = 0, exit_code=0;
    LONG pair_generation=0;
    RemoteSource remote;
    IqServer iqs;
    ULONGLONG network_report_at = 0, serve_started = 0;
    char server_endpoint[300] = "";
    ULONGLONG last_samples_at = 0;   /* the radio's last non-empty read */
    const char *stop_file = NULL;   /* --stop-file: the supervisor's graceful stop (the DQPSK sessions close their files) */
    Radio radio;
    Server frame_server;
    Status status_client, gain_status, monitor_status;
    Monitors *monitors = NULL;
    DqBranches *dqpsk = NULL;
    int fsk_on = 1;   /* the plan's bank "fsk": 0 = 4値FSK off for this band (a band switch keeps the chains off) */
    EyeMonitor eye;
    int eye_on = 0;
    Control control;
    const char *control_socket = NULL;
    double *eye_detect = NULL;
    Requests requests;
    Band band;
    Retune retune;
    double plan_squelch;
    GainControl gain;
    Counts counts_source;
    double seconds = 1e18;
    Run run;
    size_t size = 0;
    char *text;
    Json *plan;
    const Json *jfe, *jbank, *jcorr, *jghost;
    fe_t *fe;
    cb_bank *bank;
    Alternate alternate={0};
    cb_bank *weak_bank=NULL;
    rc_t *weak_rc=NULL;
    Run weak_run;
    const Json *weak_params=NULL,*weak_corr=NULL;
    long long channel_samples=0;
    rc_t *rc;
    int i, n, produced, channels, batch_in, batch_out, grid_steps, out_cap = 0, nfft, interp, decim;
    float *pfb, *rs, *bank_rs, *rx, *word, *in=NULL, *pre=NULL, *cor=NULL, *grid=NULL, *symbols = NULL;
    int n_pfb, n_rs, n_bank_rs, n_rx, n_word, *map, *counts=NULL;
    const float **grid_rows=NULL, **symbol_rows=NULL;
    float **out_rows=NULL;
    double *power=NULL;
    FILE *capture;
    memset(&run, 0, sizeof run);
    memset(&gain,0,sizeof gain);memset(&counts_source,0,sizeof counts_source);
    for (i = 1; i < argc; ++i) {
        if (!strcmp(argv[i], "--plan") && i + 1 < argc) plan_path = argv[++i];
        else if (!strcmp(argv[i], "--replay") && i + 1 < argc) replay = argv[++i];
        else if (!strcmp(argv[i], "--seconds") && i + 1 < argc) seconds = atof(argv[++i]);
        else if (!strcmp(argv[i], "--frames-out") && i + 1 < argc) frames_out = argv[++i];
        else if (!strcmp(argv[i], "--status-out") && i + 1 < argc) status_out = argv[++i];
        else if (!strcmp(argv[i], "--sample-clock")) run.sample_clock = 1;
        else if (!strcmp(argv[i], "--realtime-replay")) realtime_replay = 1;
        else if (!strcmp(argv[i], "--radio")) live = 1;   /* the plan says whether the radio or an RF server is the input */
        else if (!strcmp(argv[i], "--wait-for-reader")) wait_for_reader = 1;
        else if (!strcmp(argv[i], "--delete-plan")) delete_plan = 1;   /* the supervisor's one-time plan file */
        else if (!strcmp(argv[i], "--stop-file") && i + 1 < argc) stop_file = argv[++i];
        else if (!strcmp(argv[i], "--control-socket") && i + 1 < argc) control_socket = argv[++i];
        else if (!strcmp(argv[i], "--status-socket") && i + 1 < argc) status_socket = argv[++i];
        else if (!strcmp(argv[i], "--app-root") && i + 1 < argc) snprintf(app_root, sizeof app_root, "%s", argv[++i]);
        else return fail("usage: --plan plan.json (--replay capture.cf32 | --radio) [--seconds S] [--sample-clock] "
                         "[--frames-out file] [--status-out file] [--status-socket host:port] [--app-root dir]");
    }
    if (!plan_path || (!replay) == !live) return fail("--plan and one of --replay / --radio are needed");
    if (realtime_replay && (!replay || run.sample_clock)) return fail("--realtime-replay requires --replay and a wall clock");
    if (!*app_root) {   /* <app>/core/rf/chanbank/rf_backend.exe */
        wchar_t module[MAX_PATH];
        int up;
        DWORD length = GetModuleFileNameW(NULL, module, MAX_PATH);
        for (up = 0; up < 4 && length; ++up) {
            while (length && module[length - 1] != L'\\' && module[length - 1] != L'/') --length;
            if (length) module[--length] = 0;
        }
        WideCharToMultiByte(CP_UTF8, 0, module, -1, app_root, (int)sizeof app_root, NULL, NULL);
    }
    if (!(text = inline_plan?_strdup(inline_plan):read_text(plan_path, &size)) || !(plan = json_parse(text, inline_plan?strlen(text):size))) return fail("cannot read the plan");
    if (delete_plan) remove(plan_path);
    free(text);
    if(receiver){
        run.quiet=1;
        if(json_get(plan,"replay")){replay=json_get(json_get(plan,"replay"),"path")->string;live=0;}
    }
    if (live && json_get(plan, "relay")) return run_relay(json_get(plan, "relay"), status_socket, stop_file);
    remote_mode = live && json_get(plan, "remote") != NULL;
    use_radio = live && !remote_mode;
    server_mode = json_get(plan, "server") != NULL;
    server_iq = server_mode && json_get(json_get(plan, "server"), "mode") && !strcmp(json_get(json_get(plan, "server"), "mode")->string, "iq");
    jfe = json_get(plan, "frontend"), jbank = json_get(plan, "bank"), jcorr = json_get(plan, "correlator");
    if (!jfe || !jbank || !jcorr || json_number(json_get(plan, "version"), 0) != 1) return fail("not a version 1 plan");

    /* the front end (FrontEnd, FrontEndBlock) */
    nfft = (int)json_number(json_get(jfe, "nfft"), 0);
    interp = (int)json_number(json_get(jfe, "interp"), 1), decim = (int)json_number(json_get(jfe, "decim"), 1);
    pfb = json_floats(json_get(jfe, "pfb_taps"), &n_pfb);
    rs = json_floats(json_get(jfe, "resampler_taps"), &n_rs);
    {
        float *bins = json_floats(json_get(jfe, "channel_map"), &channels);
        if (!pfb || !rs || !bins || !channels) return fail("front end plan incomplete");
        map = (int *)malloc((size_t)channels * sizeof(int));
        for (i = 0; i < channels; ++i) map[i] = (int)bins[i];
        free(bins);
    }
    {
        const Json *phase = json_get(jfe, "phase_inc");
        const int rotate = phase && phase->type == JSON_NUMBER;
        rfs_fft_lock();
        fe = fe_create(nfft, pfb, n_pfb, interp, decim, rs, n_rs, rotate, rotate ? phase->number : 0.0, channels, map,
                       json_number(json_get(jfe, "correct"), 1) != 0);
        rfs_fft_unlock();
    }
    if (!fe) return fail("fe_create failed");
    batch_in = (int)json_number(json_get(jfe, "batch_in"), 0);
    run.rate = json_number(json_get(jfe, "input_rate"), 0);
    if (batch_in <= 0 || run.rate <= 0) return fail("front end batch or rate missing");
    batch_out = (int)((long long)batch_in * interp / decim) + 8;
    grid_steps = fe_max_steps(fe, batch_out);

    /* the channel bank (ChannelDsp, ChannelBankSink) */
    bank_rs = json_floats(json_get(jbank, "resampler_taps"), &n_bank_rs);
    rx = json_floats(json_get(jbank, "rx_taps"), &n_rx);
    if (!bank_rs || !rx || (int)json_number(json_get(jbank, "channels"), 0) != channels) return fail("bank plan incomplete");
    rfs_fft_lock();
    bank = cb_create(channels, (int)json_number(json_get(jbank, "interp"), 0), bank_rs, n_bank_rs,
                     json_number(json_get(jbank, "squelch_db"), 0), json_number(json_get(jbank, "squelch_alpha"), 0),
                     (float)json_number(json_get(jbank, "demod_gain"), 0), (int)json_number(json_get(jbank, "dc_length"), 0),
                     rx, n_rx, (float)json_number(json_get(jbank, "sps"), 0), (float)json_number(json_get(jbank, "loop_bw"), 0),
                     (float)json_number(json_get(jbank, "damping"), 0), (float)json_number(json_get(jbank, "ted_gain"), 0),
                     (float)json_number(json_get(jbank, "max_deviation"), 0), (int)json_number(json_get(jbank, "threads"), 1));
    rfs_fft_unlock();
    if (!bank) return fail("cb_create failed");
    if(remap_alternate(&alternate,bank,jbank,channels,json_number(json_get(json_get(plan,"monitors"),"center_hz"),0),
         (int)json_number(json_get(json_get(plan,"monitors"),"num_channels"),channels),json_number(json_get(json_get(plan,"monitors"),"spacing"),6250)))return fail("alternate channel bank failed");
    fsk_on = json_number(json_get(jbank, "fsk"), 1) != 0;
    {
        const Json *enabled = json_get(jbank, "enabled"), *item;
        for (i = 0, item = enabled ? enabled->child : NULL; item && i < channels; item = item->next, ++i)
            if (!item->number) cb_set_enabled(bank, i, 0);
    }
    {
        const int lookback = (int)json_number(json_get(jbank, "lookback_samples"), 0);
        if (lookback > 0 && cb_set_lookback(bank, lookback)) return fail("cb_set_lookback failed");
    }

    /* the correlator (NativeCorrelator) */
    word = json_floats(json_get(jcorr, "sync_word"), &n_word);
    {
        const double gain = json_number(json_get(jcorr, "input_gain"), 1.0);
        const double sps = json_number(json_get(jbank, "sps"), 0);
        const int lookback_samples = (int)json_number(json_get(jbank, "lookback_samples"), 0);
        rc = rc_create(channels, word, n_word, json_number(json_get(jcorr, "threshold_ratio"), 0), (float)gain,
                       json_number(json_get(jcorr, "flywheel_probe"), 1) != 0);
        if (!rc) return fail("rc_create failed");
        rc_set_callbacks(rc, send_frame, publish, monotonic, monotonic_ns, &run);
        jghost = json_get(jcorr, "ghost_plan");
        if (jghost && jghost->type == JSON_OBJECT)
            rc_set_ghost_plan(rc, 1, json_number(json_get(jghost, "spur_step_hz"), 0),
                              json_number(json_get(jghost, "spacing_hz"), 0), json_number(json_get(jghost, "center_index"), 0),
                              json_number(json_get(jghost, "lo_channels"), 0),
                              (int)json_number(json_get(jghost, "num_channels"), channels));
        else
            rc_set_ghost_plan(rc, 0, 0, 0, 0, 0, channels);
        if (lookback_samples > 0) {
            if (rc_set_bank(rc, bank, sps, lookback_samples, gain, json_number(json_get(jcorr, "frame_refine"), 1) != 0))
                return fail("rc_set_bank failed");
            rc_set_backfill(rc, json_number(json_get(jcorr, "backfill"), 1) != 0);
            if (rc_set_lookback(rc, json_number(json_get(jcorr, "lookback"), 1) != 0)) return fail("rc_set_lookback failed");
        }
    }

    run.frame_source=rc;
    if(receiver||json_get(plan,"diversity")){
        run.pair=pair;run.receiver=receiver;
        if(!receiver){
            const Json *diversity=json_get(plan,"diversity");
            const Json *secondary=json_get(diversity,"secondary_plan");
            if(!secondary||secondary->type!=JSON_STRING)return fail("diversity secondary plan missing");
            pair->secondary=secondary->string;pair->outlet=&run;
            InitializeCriticalSection(&pair->lock);
            snprintf(pair->app_root,sizeof pair->app_root,"%s",app_root);snprintf(pair->seconds,sizeof pair->seconds,"%.9g",seconds);
            pair->sample_clock=run.sample_clock;
            pair->selector=rfs_create(channels,json_number(json_get(json_get(plan,"monitors"),"rate"),run.rate)/nfft,1,pair_frame,pair);
            if(!pair->selector)return fail("diversity selector allocation failed");
        }
        if(timing_init(&run,channels,json_number(json_get(json_get(plan,"monitors"),"rate"),run.rate)/nfft))return fail("diversity clock allocation failed");
    }
    if(json_get(plan,"dual")){
        const Json *dual=json_get(plan,"dual"),*enabled,*item;
        const double gain=json_number(json_get(jcorr,"input_gain"),1),sps=json_number(json_get(jbank,"sps"),0);
        const int lookback=(int)json_number(json_get(jbank,"lookback_samples"),0);
        weak_params=json_get(dual,"bank");weak_corr=json_get(dual,"correlator");
        weak_bank=make_bank(weak_params,channels,NULL,(int)json_number(json_get(weak_params,"threads"),1));
        if(!weak_bank)return fail("weak bank creation failed");
        enabled=json_get(weak_params,"enabled");for(i=0,item=enabled?enabled->child:NULL;item&&i<channels;item=item->next,++i)if(!item->number)cb_set_enabled(weak_bank,i,0);
        if(lookback>0&&cb_set_lookback(weak_bank,lookback))return fail("weak lookback allocation failed");
        weak_rc=rc_create(channels,word,n_word,json_number(json_get(weak_corr,"threshold_ratio"),.10),(float)gain,json_number(json_get(jcorr,"flywheel_probe"),1)!=0);
        if(!weak_rc)return fail("weak correlator creation failed");
        if(lookback>0){
            if(rc_set_bank(weak_rc,weak_bank,sps,lookback,gain,json_number(json_get(jcorr,"frame_refine"),1)!=0))return fail("weak correlator bank failed");
            rc_set_backfill(weak_rc,json_number(json_get(jcorr,"backfill"),1)!=0);
            if(rc_set_lookback(weak_rc,json_number(json_get(jcorr,"lookback"),1)!=0))return fail("weak call search failed");
        }
        if(jghost&&jghost->type==JSON_OBJECT)rc_set_ghost_plan(weak_rc,1,json_number(json_get(jghost,"spur_step_hz"),0),json_number(json_get(jghost,"spacing_hz"),0),
            json_number(json_get(jghost,"center_index"),0),json_number(json_get(jghost,"lo_channels"),0),(int)json_number(json_get(jghost,"num_channels"),channels));
        rc_set_standard(weak_rc,rc);
        run.selector=rfs_create(channels,json_number(json_get(json_get(plan,"monitors"),"rate"),run.rate)/nfft,0,selected_frame,&run);
        if(!run.selector||(!run.anchor_at&&timing_init(&run,channels,json_number(json_get(json_get(plan,"monitors"),"rate"),run.rate)/nfft)))return fail("dual selector allocation failed");
        weak_run=run;weak_run.source=1;weak_run.quiet=1;weak_run.frame_source=weak_rc;
        if(timing_init(&weak_run,channels,run.channel_rate))return fail("weak clock allocation failed");
        rc_set_callbacks(weak_rc,send_frame,publish,monotonic,monotonic_ns,&weak_run);
    }

    if (server_mode) {   /* std_t98_rf_server.py: the corrected IQ (or the frames) to the clients that connect */
        const Json *js = json_get(plan, "server");
        const char *token = getenv("STD_T98_RF_TOKEN"), *format = json_get(js, "format") && json_get(js, "format")->string ? json_get(js, "format")->string : "";
        const char *listen_on = json_get(js, "listen") && json_get(js, "listen")->string ? json_get(js, "listen")->string : "0.0.0.0";
        const char *metadata = json_get(js, "metadata_json") && json_get(js, "metadata_json")->string ? json_get(js, "metadata_json")->string : "{}";
        char error[256] = "";
        const int wire = !strcmp(format, "cf32-le") ? RIQ_CF32 : !strcmp(format, "cs16-scaled-le") ? RIQ_CS16 : !strcmp(format, "cs8-scaled") ? RIQ_CS8 : RIQ_FRAMES;
        if (iqs_open(&iqs, listen_on, (int)json_number(json_get(js, "port"), 9850), metadata, wire, token ? token : "",
                     (int)json_number(json_get(js, "max_clients"), 4), error, sizeof error)) {
            fprintf(stderr, "RF server: %s\n", error);
            return 1;
        }
        run.net_server = &iqs;
        snprintf(server_endpoint, sizeof server_endpoint, "%s:%d", listen_on, iqs.port);
        printf("RF IQ server listening on %s\n", server_endpoint);
        fflush(stdout);
        if (wait_for_reader) {   /* a capture's first samples would go nowhere before a client has subscribed */
            const ULONGLONG deadline = GetTickCount64() + 30000;
            int clients = 0;
            long long bytes, overruns;
            char last[8];
            while (!clients && GetTickCount64() < deadline) {
                iqs_snapshot(&iqs, &clients, &bytes, &overruns, last, sizeof last);
                Sleep(20);
            }
        }
    }
    if (frames_out && !(run.frames = fopen(frames_out, "wb"))) return fail("cannot write the frames file");
    if (status_out && !(run.status = fopen(status_out, "wb"))) return fail("cannot write the status file");
    capture = NULL;
    if (replay && !(capture = fopen(replay, "rb"))) return fail("cannot read the capture");
    if (capture && realtime_replay) {
        __int64 bytes;
        if (_fseeki64(capture, 0, SEEK_END) || (bytes = _ftelli64(capture)) < 0 || bytes % (2 * sizeof(float)) || _fseeki64(capture, 0, SEEK_SET))
            return fail("capture must contain complete complex float32 IQ samples");
    }
    if (!receiver&&(!frames_out || status_socket || control_socket)) {   /* the sockets */
        WSADATA wsa;
        struct sockaddr_in address;
        const char *endpoint = getenv("STD_T98_MULTI_FRAME_SOCKET");
        if (WSAStartup(MAKEWORD(2, 2), &wsa)) return fail("winsock");
        memset(&frame_server, 0, sizeof frame_server);
        memset(&status_client, 0, sizeof status_client);
        status_client.socket = INVALID_SOCKET;
        status_client.source = STATUS_SOURCE_RF;
        if (status_socket) {
            if (ipc_parse_endpoint(status_socket, &address)) return fail("--status-socket must be host:port");
            status_client.socket = ipc_connect(&address, 50, 1000);
            run.status_client = &status_client;
        }
        if (!frames_out && !server_mode) {
            if (ipc_parse_endpoint(endpoint && *endpoint ? endpoint : "127.0.0.1:48811", &address))
                return fail("the frame endpoint must be host:port");
            if (ipc_server_open(&frame_server, &address)) return fail("the frame port is already in use by another process");
            run.frame_server = &frame_server;
            if (wait_for_reader) {   /* a capture's first frames would go nowhere before the reader is there */
                const ULONGLONG deadline = GetTickCount64() + 10000;
                while (frame_server.client == INVALID_SOCKET && GetTickCount64() < deadline) {
                    SOCKET client = accept(frame_server.listener, NULL, NULL);
                    if (client != INVALID_SOCKET) {
                        ipc_nonblocking(client);
                        frame_server.client = client;
                    } else
                        Sleep(10);
                }
            }
        }
    }
    if (use_radio) {
        char error[256] = "";
        const Json *sdr = json_get(plan, "sdr");
        if (run.sample_clock) return fail("--sample-clock is for captures");
        if (radio_open(&radio, sdr, app_root, error, sizeof error)) {
            fprintf(stderr, "rf_backend: cannot open the SDR: %s\n", error);
            radio_close(&radio);return 1;
        }
        /* the gain control: its own status connection, as run_auto_gain's StatusPublisher */
        memset(&gain, 0, sizeof gain);
        memset(&gain_status, 0, sizeof gain_status);
        gain_status.socket = INVALID_SOCKET;
        gain_status.source = STATUS_SOURCE_RF;
        if (status_socket) {
            struct sockaddr_in address;
            if (!ipc_parse_endpoint(status_socket, &address)) gain_status.socket = ipc_connect(&address, 50, 1000);
            gain.publish = ipc_status_publish;
            gain.publish_context = &gain_status;
        }
        counts_source.rc = rc;
        counts_source.last_detect = (double *)calloc((size_t)channels, sizeof(double));
        gain.counts = sync_counts;
        gain.counts_context = &counts_source;
        {
            const Json *jm = json_get(plan, "monitors");
            gain.center_hz = json_number(json_get(jm, "center_hz"), 0);
            gain.spacing = json_number(json_get(jm, "spacing"), 6250.0);
            gain.num_channels = (int)json_number(json_get(jm, "num_channels"), channels);
            const Json *offsets = json_get(jm, "channel_offsets");
            if (offsets && offsets->count == gain.num_channels && offsets->count <= 512) {
                const Json *item = offsets->child;
                for (int ch = 0; ch < offsets->count; ++ch, item = item->next) {
                    gain.channel_offsets[ch] = json_number(item, 0);
                    if (fabs(gain.channel_offsets[ch] - (ch - gain.num_channels / 2) * gain.spacing) > 0.5) gain.sparse = 1;
                }
            }
        }
        if (json_get(plan, "gain") && gc_start(&gain, json_get(plan, "gain"), &radio, bank, channels))
            {exit_code=fail("the gain control did not start");goto finish;}
        if (radio_start(&radio)) {exit_code=fail("start streaming failed");goto finish;}
        printf("radio: %s\n", json_get(sdr, "device") && json_get(sdr, "device")->string ? json_get(sdr, "device")->string : "?");
        fflush(stdout);
    }
    if (json_get(plan, "dqpsk") && !(dqpsk = dqb_create(json_get(plan, "dqpsk"), status_socket))) {exit_code=fail("the DQPSK branches did not start");goto finish;}
    in = (float *)malloc((size_t)batch_in * 2 * sizeof(float));
    pre = (float *)malloc((size_t)batch_out * 2 * sizeof(float));
    cor = (float *)malloc((size_t)batch_out * 2 * sizeof(float));
    grid = (float *)malloc((size_t)channels * grid_steps * 2 * sizeof(float));
    grid_rows = (const float **)malloc((size_t)channels * sizeof(float *));
    symbol_rows = (const float **)malloc((size_t)channels * sizeof(float *));
    out_rows = (float **)malloc((size_t)channels * sizeof(float *));
    counts = (int *)calloc((size_t)channels, sizeof(int));
    power = (double *)calloc((size_t)channels, sizeof(double));
    if (!in || !pre || !cor || !grid || !grid_rows || !symbol_rows || !out_rows || !counts || !power) {exit_code=fail("out of memory");goto finish;}
    for (i = 0; i < channels; ++i) grid_rows[i] = grid + (size_t)i * grid_steps * 2;

    /* the monitors on the corrected stream, with a status connection of their own (only with --status-socket) */
    if ((status_socket||receiver) && json_get(plan, "monitors")) {
        const Json *jm = json_get(plan, "monitors");
        struct sockaddr_in address;
        memset(&monitor_status, 0, sizeof monitor_status);
        monitor_status.socket = INVALID_SOCKET;
        monitor_status.source = STATUS_SOURCE_RF;
        if (status_socket&&!ipc_parse_endpoint(status_socket, &address)) monitor_status.socket = ipc_connect(&address, 50, 1000);
        if (!(monitors = (Monitors *)calloc(1, sizeof(Monitors)))) {exit_code=fail("out of memory");goto finish;}
        rfs_fft_lock();
        const int monitor_result=mon_init(monitors, channels, (int)json_number(json_get(jm, "num_channels"), channels),
                     json_number(json_get(jm, "rate"), run.rate), json_number(json_get(jm, "spacing"), 6250.0),
                     json_number(json_get(jm, "center_hz"), 0), json_number(json_get(jm, "applied_hz"), 0),
                     use_radio && json_number(json_get(jm, "freq_auto"), 0) != 0, monotonic(&run));
        rfs_fft_unlock();
        if(monitor_result)
            {exit_code=fail("the monitors did not start");goto finish;}
        const Json *offsets = json_get(jm, "channel_offsets");
        if (offsets && offsets->count == monitors->num_channels && offsets->count <= MON_MAX_CHANNELS) {
            const Json *item = offsets->child;
            for (int ch = 0; ch < offsets->count; ++ch, item = item->next) {
                monitors->channel_offsets[ch] = json_number(item, 0);
                if (fabs(monitors->channel_offsets[ch] - (ch - monitors->num_channels / 2) * monitors->spacing) > 0.5) monitors->sparse = 1;
            }
        }
        monitors->spectrum_on = json_number(json_get(jm, "spectrum"), 1) != 0;
        monitors->unknown_on = json_number(json_get(jm, "unknown_signals"), 1) != 0;
        monitors->freq_error_on = json_number(json_get(jm, "freq_error"), 1) != 0;
        monitors->publish = receiver?NULL:ipc_status_publish;
        monitors->publish_context = &monitor_status;
        counts_source.rc = rc;
        monitors->counts = monitor_counts;
        monitors->counts_context = &counts_source;
        monitors->now = monotonic;
        monitors->now_context = &run;
        plan_squelch = json_number(json_get(jbank, "squelch_db"), -100);
        monitors->squelch_db = use_radio ? &gain.squelch_db : &plan_squelch;
        if (use_radio) {
            monitors->overflows = radio_overflows;
            monitors->overflows_context = &radio;
            retune.radio = &radio;
            retune.base_hz = json_number(json_get(jm, "retune_base_hz"), 0);
            monitors->retune = retune_radio;
            monitors->retune_context = &retune;
        }
        if (dqpsk) {   /* the DQPSK scan's detector reads each spectrum frame's channel powers */
            monitors->on_powers = dqb_on_powers;
            monitors->on_powers_context = dqpsk;
        }
    }

    /* アイパターン, on the correlator's status connection (make_eye_monitor) */
    if (status_socket) {
        if (eye_init(&eye, bank, channels, json_number(json_get(jbank, "sps"), 0),
                     (int)json_number(json_get(jbank, "lookback_samples"), 0)))
            {exit_code=fail("the eye monitor did not start");goto finish;}
        eye.publish = ipc_status_publish;
        eye.publish_context = &status_client;
        eye_detect = (double *)calloc((size_t)channels, sizeof(double));
        eye_on = 1;
    }
    /* the band (switch_band) and the IQ capture */
    memset(&requests, 0, sizeof requests);
    InitializeCriticalSection(&requests.lock);
    memset(&band, 0, sizeof band);
    {
        const Json *jm = json_get(plan, "monitors"), *jg = json_get(jcorr, "ghost_plan");
        band.rf_freq = json_number(json_get(jm, "rf_freq"), 0), band.freq_offset = json_number(json_get(jm, "freq_offset"), 0);
        band.lo_offset = json_number(json_get(jm, "lo_offset"), 0), band.applied = json_number(json_get(jm, "applied_hz"), 0);
        band.num_channels = (int)json_number(json_get(jm, "num_channels"), channels);
        band.spacing = json_number(json_get(jm, "spacing"), 6250.0);
        band.spur_step = json_number(json_get(jg, "spur_step_hz"), 0);
        band.rate = json_number(json_get(jm, "rate"), run.rate);
        band.nfft = nfft;
        band.args = json_get(jm, "args");
    }
    /* the control socket (the supervisor's commands) */
    if (control_socket) {
        memset(&control, 0, sizeof control);
        control.gain = use_radio ? &gain : NULL;
        control.eye = eye_on ? &eye : NULL;
        control.monitors = monitors;
        control.frontend = fe;
        control.replay = !use_radio;
        control.requests = &requests;
        if (control_start(&control, control_socket)) {exit_code=fail("--control-socket must be host:port");goto finish;}
    }

    if (remote_mode) {   /* subscribe only now: nothing is queued for a receiver that is still being built */
        char error[512] = "";
        if (remote_open(&remote, json_get(plan, "remote"), error, sizeof error)) {
            fprintf(stderr, "Remote IQ connection failed: %s\n", error);
            return 1;
        }
        printf("remote IQ: %s:%d\n", remote.client.host, remote.client.port);
        fflush(stdout);
    }
    last_samples_at = serve_started = GetTickCount64();
    if(run.pair&&!receiver){
        pair->thread=CreateThread(NULL,0,pair_work,pair,0,NULL);
        if(!pair->thread){fprintf(stderr,"Diversity: cannot start secondary; using primary only\n");rfs_enable_source(pair->selector,1,0);}
    }
    __try {
    for (;;) {
        int steps = 0;
        if(run.pair&&InterlockedCompareExchange(&pair->stop,0,0))break;
        if(receiver){
            EnterCriticalSection(&pair->lock);
            if(pair_generation!=pair->generation){requests.band=1;requests.band_center_hz=pair->center;requests.band_channels=pair->channels;pair_generation=pair->generation;}
            LeaveCriticalSection(&pair->lock);
        }
        if (stop_file && GetFileAttributesA(stop_file) != INVALID_FILE_ATTRIBUTES) break;
        if ((double)(run.fed + batch_in) > seconds * run.rate + 0.5) break;
        if (capture) {
            n = (int)fread(in, 2 * sizeof(float), (size_t)batch_in, capture);
            if (ferror(capture)) {exit_code=fail("cannot read the capture");goto finish;}
            if (n == 0 || (n < batch_in && !realtime_replay)) break;   /* reference replay keeps whole batches; production consumes the tail */
            if (realtime_replay) for (i = 0; i < 2 * n; ++i) if (!isfinite(in[i])) {exit_code=fail("capture contains non-finite IQ samples");goto finish;}
        } else if (remote_mode) {
            static ULONGLONG report_at = 0;
            const ULONGLONG now = GetTickCount64();
            n = remote_read(&remote, in, batch_in, 200);
            if (now >= report_at && status_socket) {
                char endpoint[300];
                snprintf(endpoint, sizeof endpoint, "%s:%d", remote.client.host, remote.client.port);
                publish_network(&status_client, endpoint, &remote.client, 1, remote_buffer_ms(&remote, run.rate));
                report_at = now + 1000;
            }
            if (n < 0) {
                fprintf(stderr, "Remote IQ stopped: %s\n", remote.failure);
                remote_close(&remote);
                exit_code=1;goto finish;
            }
            if (n == 0) continue;
        } else {
            n = radio_read(&radio, in, batch_in, 200);   /* FrontEndBlock.RADIO_TIMEOUT_MS */
            if (n < 0) {
                char why[256];
                radio_failure(&radio, why, sizeof why);
                fprintf(stderr, "SDR stopped: %s\n", why);
                exit_code=3;goto finish;
            }
            if (n == 0) {
                /* a device that opened and "started" but delivers nothing (a stuck USB endpoint) would leave the
                 * whole receiver silent without a message: say so after RADIO_STALL_SECONDS and stop */
                if (GetTickCount64() - last_samples_at > (ULONGLONG)RADIO_STALL_SECONDS * 1000) {
                    fprintf(stderr, "SDR stopped: no samples for %d s (the device is not streaming; unplug and replug it)\n",
                            RADIO_STALL_SECONDS);
                        exit_code=3;goto finish;
                }
                continue;
            }
            last_samples_at = GetTickCount64();
            gc_measure(&gain, in, n);   /* the input level meter (FrontEndBlock._run) */
        }
        if (requests.band || requests.capture) {   /* the control socket's band switch and IQ capture */
            int switch_band, capture, new_channels;
            double center, capture_seconds;
            char capture_path[1024];
            EnterCriticalSection(&requests.lock);
            switch_band = requests.band, center = requests.band_center_hz, new_channels = requests.band_channels;
            capture = requests.capture, capture_seconds = requests.capture_seconds;
            memcpy(capture_path, requests.capture_path, sizeof capture_path);
            requests.band = requests.capture = 0;
            LeaveCriticalSection(&requests.lock);
            if (switch_band && (new_channels < 1 || new_channels > channels))
                fprintf(stderr, "Control command failed: band needs %d channels; %d chains were built\n", new_channels, channels);
            else if (switch_band) {
                if(run.pair&&!receiver){
                    EnterCriticalSection(&pair->lock);rfs_reset(pair->selector);pair->center=center;pair->channels=new_channels;++pair->generation;LeaveCriticalSection(&pair->lock);
                }
                const double old_tuned = band.rf_freq + band.freq_offset, new_tuned = center + band.freq_offset;
                const double offset = band.applied * new_tuned / old_tuned;
                int *map = (int *)malloc((size_t)nfft * sizeof(int));
                for (i = new_channels; i < channels; ++i) cb_set_enabled(bank, i, 0);
                EnterCriticalSection(&gain.gain_lock);
                radio_set_frequency(&radio, new_tuned + offset + band.lo_offset);
                band.rf_freq = center, band.applied = offset, band.num_channels = new_channels;
                gain.center_hz = new_tuned, gain.num_channels = new_channels;
                LeaveCriticalSection(&gain.gain_lock);
                dqb_retune_band(dqpsk, new_tuned, new_channels, monotonic(&run));   /* fixed branches pause, the scan follows */
                if (monitors) {
                    mon_switch_band(monitors, new_channels, new_tuned, offset, monotonic(&run));
                    retune.base_hz = band.rf_freq + band.freq_offset + band.lo_offset;
                }
                if (map) {
                    build_channel_map(nfft, new_channels, map);
                    fe_set_map(fe, map, channels);
                    free(map);
                }
                rc_request_reset(rc);
                if(weak_rc){rc_request_reset(weak_rc);rfs_reset(run.selector);rc_set_ghost_plan(weak_rc,1,band.spur_step,band.spacing,(double)(new_channels/2),band.lo_offset/band.spacing,new_channels);}
                EnterCriticalSection(&gain.gain_lock);
                const int alternate_result=remap_alternate(&alternate,bank,jbank,channels,new_tuned,new_channels,band.spacing);
                LeaveCriticalSection(&gain.gain_lock);
                if(alternate_result){exit_code=fail("alternate channel remap failed");goto finish;}
                rc_set_ghost_plan(rc, 1, band.spur_step, band.spacing, (double)(new_channels / 2),
                                  band.lo_offset / band.spacing, new_channels);
                for (i = 0; i < new_channels; ++i) cb_set_enabled(bank, i, fsk_on);   /* 4値FSK off: stays off */
                if(weak_bank)for(i=0;i<channels;++i)cb_set_enabled(weak_bank,i,i<new_channels&&fsk_on);
                printf("Band switched: %.5f MHz, %d ch, freq_err_offset %+.0f Hz\n", center / 1e6, new_channels, offset);
                fflush(stdout);
            }
            if (capture) start_capture(&band, &status_client, capture_path, capture_seconds);
        }
        if (band.capture && GetTickCount64() >= band.capture_end) finish_capture(&band, &status_client);
        if ((produced = fe_process(fe, in, n, pre, cor, batch_out, grid, grid_steps, &steps)) < 0)
            {exit_code=fail("fe_process failed");goto finish;}
        if (band.capture && produced > 0) fwrite(pre, 2 * sizeof(float), (size_t)produced, band.capture);
        if (server_iq && produced > 0 && iqs_publish(&iqs, cor, produced)) {exit_code=fail("the IQ has samples that are not numbers");goto finish;}
        if (steps && !server_iq) {
            /* ChannelDsp._output_room: int(n * interp / (sps - 0.1)) + 512, growing only */
            const int need = (int)((double)steps * json_number(json_get(jbank, "interp"), 0) /
                                   (json_number(json_get(jbank, "sps"), 0) - 0.1)) + 512;
            if (need > out_cap) {
                free(symbols);
                if (!(symbols = (float *)calloc((size_t)channels * need, sizeof(float)))) {exit_code=fail("out of memory");goto finish;}
                out_cap = need;
                for (i = 0; i < channels; ++i) out_rows[i] = symbols + (size_t)i * out_cap;
            }
            cb_process(bank, grid_rows, steps, out_rows, out_cap, counts);
            cb_powers(bank, power);
            for (i = 0; i < channels; ++i) symbol_rows[i] = out_rows[i];
            channel_samples+=steps;
            if(chain_process(&run,bank,rc,symbol_rows,counts,power,(double)channel_samples,jbank)){exit_code=fail("primary correlator failed");goto finish;}
            if(weak_bank){
                cb_copy_threshold(weak_bank,bank);weak_run.fed=run.fed;
                cb_process(weak_bank,grid_rows,steps,out_rows,out_cap,counts);cb_powers(weak_bank,power);
                if(chain_process(&weak_run,weak_bank,weak_rc,symbol_rows,counts,power,(double)channel_samples,weak_params)){exit_code=fail("weak correlator failed");goto finish;}
                if(!rfs_flush(run.selector,(double)channel_samples,monotonic(&run),0)){exit_code=fail(rfs_error(run.selector));goto finish;}
            }
            if(run.pair){
                if(run.selector)for(i=0;i<channels;++i)rfs_progress(pair->selector,receiver,i,rfs_floor(run.selector,i));
                if(!rfs_flush(pair->selector,(double)channel_samples,monotonic(&run),0)){exit_code=fail(rfs_error(pair->selector));goto finish;}
            }
            if (eye_on) {   /* between two process calls: the rings are stable */
                rc_stats(rc, eye_detect, counts_scratch(channels));
                eye_update(&eye, eye_detect, monotonic(&run));
            }
        }
        if (monitors) {rfs_fft_lock();mon_feed(monitors, cor, produced, monotonic(&run));rfs_fft_unlock();}   /* FrontEndBlock._feed_taps */
        if (dqpsk && produced > 0) dqb_feed(dqpsk, cor, produced);
        run.fed += n;
        if ((server_mode || realtime_replay) && capture) {   /* saved IQ follows the capture's sample rate */
            const double due = (double)run.fed / run.rate * 1000.0, now = (double)(GetTickCount64() - serve_started);
            if (due > now) Sleep((DWORD)(due - now));
        }
        if (server_mode && status_socket && GetTickCount64() >= network_report_at) {   /* the "rf_network" text, twice a second */
            char text[RIQ_MAX_METADATA + 600], *o = text, number[2][32], last[256], escaped[600], *e = escaped;
            int clients, k;
            long long bytes, overruns;
            iqs_snapshot(&iqs, &clients, &bytes, &overruns, last, sizeof last);
            for (k = 0; last[k] && e < escaped + sizeof escaped - 8; ++k) {
                if (last[k] == '"' || last[k] == '\\') *e++ = '\\';
                *e++ = last[k];
            }
            *e = 0;
            (void)number;
            o += sprintf(o, "{\"rf_network\":{\"mode\":\"server\",\"endpoint\":\"%s\",\"metadata\":%s,\"clients\":%d,\"bytes\":%lld,\"overruns\":%lld,\"last_disconnect\":\"%s\"}}",
                         server_endpoint, json_get(json_get(plan, "server"), "metadata_json")->string, clients, bytes, overruns, escaped);
            ipc_status_publish(0, text, (size_t)(o - text), &status_client);
            network_report_at = GetTickCount64() + 500;
        }
    }
    } __finally {if(!receiver)pair_stop(pair);}
finish:
    if (capture) fclose(capture);
    if (server_mode) iqs_close(&iqs);
    if (remote_mode) remote_close(&remote);
    dqb_close(dqpsk);
    if (use_radio) {
        gc_stop(&gain);
        radio_close(&radio);
    }
    if(run.selector&&!rfs_flush(run.selector,(double)channel_samples,monotonic(&run),1))return fail(rfs_error(run.selector));
    if(run.pair&&!receiver&&!rfs_flush(pair->selector,(double)channel_samples,monotonic(&run),1))return fail(rfs_error(pair->selector));
    if (run.frame_server && run.frame_server->client != INVALID_SOCKET) {   /* what the reader has not taken yet */
        const ULONGLONG deadline = GetTickCount64() + 10000;
        while (run.frame_server->pending.size && run.frame_server->client != INVALID_SOCKET &&
               GetTickCount64() < deadline) {
            ipc_server_flush(run.frame_server);
            Sleep(5);
        }
        shutdown(run.frame_server->client, SD_SEND);
        closesocket(run.frame_server->client);
    }
    if (run.status_client && run.status_client->socket != INVALID_SOCKET) {
        ipc_status_flush(run.status_client);
        shutdown(run.status_client->socket, SD_SEND);
        closesocket(run.status_client->socket);
    }
    if (run.frames) fclose(run.frames);
    if (run.status) fclose(run.status);
    printf("%.3f s: %lld frames, %lld status texts\n", (double)run.fed / run.rate, run.frame_count, run.status_count);
    rc_destroy(rc);
    rfs_fft_lock();
    rc_destroy(weak_rc);cb_destroy(weak_bank);rfs_destroy(run.selector);
    free(run.anchor_at);free(run.anchor_symbol);free(run.backlogs);free(run.seen);
    if(weak_bank){free(weak_run.anchor_at);free(weak_run.anchor_symbol);free(weak_run.backlogs);free(weak_run.seen);}
    cb_destroy(bank);
    cb_destroy(alternate.bank);free(alternate.indices);
    fe_destroy(fe);mon_destroy(monitors);
    rfs_fft_unlock();
    free(in);free(pre);free(cor);free(grid);free(symbols);free(grid_rows);free(symbol_rows);free(out_rows);free(counts);free(power);
    free(pfb);free(rs);free(bank_rs);free(rx);free(word);free(map);free(counts_source.last_detect);
    json_free(plan);
    return exit_code;
}

static DWORD WINAPI pair_work(void *context){
    Pair *p=(Pair*)context;
    char *args[]={"rf_backend","--plan","inline","--radio","--app-root",p->app_root,"--seconds",p->seconds,"--frames-out","NUL","--sample-clock"};
    const int result=rf_backend_run(p->sample_clock?11:10,args,p,1,p->secondary);
    rfs_enable_source(p->selector,1,0);
    fprintf(stderr,"Diversity secondary stopped (%d); continuing on primary\n",result);
    return (DWORD)result;
}
int main(int argc,char **argv){
    Pair pair={0};int result=rf_backend_run(argc,argv,&pair,0,NULL);
    pair_stop(&pair);rfs_destroy(pair.selector);return result;
}
