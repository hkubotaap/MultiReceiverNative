/*
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * sdrio: RTL-SDR and HackRF straight from librtlsdr / libhackrf, without SoapySDR.
 *
 * A device's USB thread (librtlsdr's read_async loop, libhackrf's transfer thread)
 * calls back with raw samples; the callback converts them to interleaved float I/Q the
 * way SoapySDR's drivers did ((u8 - 127.4) / 128 for RTL-SDR, int8 / 128 for HackRF) and
 * puts them into a ring of about a second. The flowgraph reads the ring through sdr_read(),
 * so the USB thread never waits for the consumer. When the ring is full the new block is
 * dropped and counted (one overflow per episode, as the "O" markers SoapySDR printed).
 *
 * The two vendor libraries are loaded at run time (sdr_load) from paths the caller gives:
 * no import library and no HackRF header are needed to build, and a missing driver only
 * disables its own device kind. Kind 2 is a synthetic device (a tone in noise, paced by
 * the clock) that tests use to exercise the ring, the overflow count and failures without
 * hardware.
 */
#define _CRT_SECURE_NO_WARNINGS
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#define SIO_EXPORT __declspec(dllexport)
typedef CRITICAL_SECTION sio_mutex;
typedef CONDITION_VARIABLE sio_cond;
typedef HANDLE sio_thread;
typedef HMODULE sio_lib;
#define SIO_THREAD_FN static DWORD WINAPI
#define SIO_THREAD_RETURN return 0
static void sio_mutex_init(sio_mutex *m) { InitializeCriticalSection(m); }
static void sio_mutex_free(sio_mutex *m) { DeleteCriticalSection(m); }
static void sio_lock(sio_mutex *m) { EnterCriticalSection(m); }
static void sio_unlock(sio_mutex *m) { LeaveCriticalSection(m); }
static void sio_cond_init(sio_cond *c) { InitializeConditionVariable(c); }
static void sio_cond_free(sio_cond *c) { (void)c; }
static void sio_signal(sio_cond *c) { WakeAllConditionVariable(c); }
/* returns 0 on timeout */
static int sio_wait(sio_cond *c, sio_mutex *m, int ms) { return SleepConditionVariableCS(c, m, (DWORD)ms) != 0; }
static void sio_sleep_ms(int ms) { Sleep((DWORD)ms); }
static double sio_now(void)
{
    static LARGE_INTEGER freq;
    LARGE_INTEGER t;
    if (!freq.QuadPart)
        QueryPerformanceFrequency(&freq);
    QueryPerformanceCounter(&t);
    return (double)t.QuadPart / (double)freq.QuadPart;
}
static sio_lib sio_open_lib(const char *path) { return LoadLibraryExA(path, NULL, LOAD_WITH_ALTERED_SEARCH_PATH); }
static void *sio_sym(sio_lib lib, const char *name) { return (void *)GetProcAddress(lib, name); }
static int sio_thread_start(sio_thread *t, DWORD (WINAPI *fn)(LPVOID), void *arg)
{
    *t = CreateThread(NULL, 0, fn, arg, 0, NULL);
    return *t != NULL;
}
static void sio_thread_join(sio_thread t) { WaitForSingleObject(t, INFINITE); CloseHandle(t); }
static void sio_raise_priority(void) { SetThreadPriority(GetCurrentThread(), THREAD_PRIORITY_HIGHEST); }
#else
#include <dlfcn.h>
#include <pthread.h>
#include <time.h>
#include <unistd.h>
#define SIO_EXPORT __attribute__((visibility("default")))
typedef pthread_mutex_t sio_mutex;
typedef pthread_cond_t sio_cond;
typedef pthread_t sio_thread;
typedef void *sio_lib;
#define SIO_THREAD_FN static void *
#define SIO_THREAD_RETURN return NULL
static void sio_mutex_init(sio_mutex *m) { pthread_mutex_init(m, NULL); }
static void sio_mutex_free(sio_mutex *m) { pthread_mutex_destroy(m); }
static void sio_lock(sio_mutex *m) { pthread_mutex_lock(m); }
static void sio_unlock(sio_mutex *m) { pthread_mutex_unlock(m); }
static void sio_cond_init(sio_cond *c) { pthread_cond_init(c, NULL); }
static void sio_cond_free(sio_cond *c) { pthread_cond_destroy(c); }
static void sio_signal(sio_cond *c) { pthread_cond_broadcast(c); }
static int sio_wait(sio_cond *c, sio_mutex *m, int ms)
{
    struct timespec at;
    clock_gettime(CLOCK_REALTIME, &at);
    at.tv_sec += ms / 1000;
    at.tv_nsec += (long)(ms % 1000) * 1000000L;
    if (at.tv_nsec >= 1000000000L) { at.tv_sec++; at.tv_nsec -= 1000000000L; }
    return pthread_cond_timedwait(c, m, &at) == 0;
}
static void sio_sleep_ms(int ms) { usleep((useconds_t)ms * 1000); }
static double sio_now(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (double)t.tv_sec + (double)t.tv_nsec * 1e-9;
}
static sio_lib sio_open_lib(const char *path) { return dlopen(path, RTLD_NOW); }
static void *sio_sym(sio_lib lib, const char *name) { return dlsym(lib, name); }
static int sio_thread_start(sio_thread *t, void *(*fn)(void *), void *arg) { return pthread_create(t, NULL, fn, arg) == 0; }
static void sio_thread_join(sio_thread t) { pthread_join(t, NULL); }
static void sio_raise_priority(void) {}
#endif

#define SIO_RTL 0
#define SIO_HACKRF 1
#define SIO_TEST 2

/* ------------------------------------------------------------------ */
/* the vendor APIs                                                     */
/* ------------------------------------------------------------------ */
typedef struct rtlsdr_dev rtlsdr_dev_t;
typedef void (*rtl_read_cb)(unsigned char *buf, uint32_t len, void *ctx);
static struct {
    sio_lib lib;
    uint32_t (*get_device_count)(void);
    const char *(*get_device_name)(uint32_t);
    int (*get_device_usb_strings)(uint32_t, char *, char *, char *);
    int (*open)(rtlsdr_dev_t **, uint32_t);
    int (*close)(rtlsdr_dev_t *);
    int (*set_sample_rate)(rtlsdr_dev_t *, uint32_t);
    uint32_t (*get_sample_rate)(rtlsdr_dev_t *);
    int (*set_center_freq)(rtlsdr_dev_t *, uint32_t);
    int (*set_freq_correction)(rtlsdr_dev_t *, int);
    int (*set_tuner_gain_mode)(rtlsdr_dev_t *, int);
    int (*set_tuner_gain)(rtlsdr_dev_t *, int);
    int (*get_tuner_gain)(rtlsdr_dev_t *);
    int (*set_bias_tee)(rtlsdr_dev_t *, int);
    int (*set_tuner_bandwidth)(rtlsdr_dev_t *, uint32_t);
    int (*reset_buffer)(rtlsdr_dev_t *);
    int (*read_async)(rtlsdr_dev_t *, rtl_read_cb, void *, uint32_t, uint32_t);
    int (*cancel_async)(rtlsdr_dev_t *);
} rtl;

typedef struct hackrf_device hackrf_device;
typedef struct {
    hackrf_device *device;
    uint8_t *buffer;
    int buffer_length;
    int valid_length;
    void *rx_ctx;
    void *tx_ctx;
} hackrf_transfer;
typedef struct {
    char **serial_numbers;
    int *usb_board_ids;
    int *usb_device_index;
    int devicecount;
    void **usb_devices;
    int usb_devicecount;
} hackrf_device_list_t;
typedef int (*hackrf_cb)(hackrf_transfer *);
static struct {
    sio_lib lib;
    int initialised;
    int (*init)(void);
    hackrf_device_list_t *(*device_list)(void);
    void (*device_list_free)(hackrf_device_list_t *);
    const char *(*usb_board_id_name)(int);
    int (*open)(hackrf_device **);
    int (*open_by_serial)(const char *, hackrf_device **);
    int (*close)(hackrf_device *);
    int (*set_sample_rate)(hackrf_device *, double);
    int (*set_freq)(hackrf_device *, uint64_t);
    int (*set_lna_gain)(hackrf_device *, uint32_t);
    int (*set_vga_gain)(hackrf_device *, uint32_t);
    int (*set_amp_enable)(hackrf_device *, uint8_t);
    int (*set_antenna_enable)(hackrf_device *, uint8_t);
    int (*set_baseband_filter_bandwidth)(hackrf_device *, uint32_t);
    uint32_t (*compute_baseband_filter_bw)(uint32_t);
    uint32_t (*compute_baseband_filter_bw_round_down_lt)(uint32_t);
    int (*start_rx)(hackrf_device *, hackrf_cb, void *);
    int (*stop_rx)(hackrf_device *);
    int (*is_streaming)(hackrf_device *);
} hrf;

#define NEED(table, field, name)                                  \
    do {                                                          \
        *(void **)&(table).field = sio_sym((table).lib, name);    \
        if (!(table).field) { missing = name; }                   \
    } while (0)

/* kind 0 / 1 / 2: load the vendor library at `path` (ignored for the test device).
 * Returns 0, or -1 when the library or a function it must have is missing. */
SIO_EXPORT int sdr_load(int kind, const char *path)
{
    const char *missing = NULL;
    if (kind == SIO_TEST)
        return 0;
    if (kind == SIO_RTL) {
        if (rtl.lib)
            return 0;
        rtl.lib = sio_open_lib(path);
        if (!rtl.lib)
            return -1;
        NEED(rtl, get_device_count, "rtlsdr_get_device_count");
        NEED(rtl, get_device_name, "rtlsdr_get_device_name");
        NEED(rtl, get_device_usb_strings, "rtlsdr_get_device_usb_strings");
        NEED(rtl, open, "rtlsdr_open");
        NEED(rtl, close, "rtlsdr_close");
        NEED(rtl, set_sample_rate, "rtlsdr_set_sample_rate");
        NEED(rtl, get_sample_rate, "rtlsdr_get_sample_rate");
        NEED(rtl, set_center_freq, "rtlsdr_set_center_freq");
        NEED(rtl, set_freq_correction, "rtlsdr_set_freq_correction");
        NEED(rtl, set_tuner_gain_mode, "rtlsdr_set_tuner_gain_mode");
        NEED(rtl, set_tuner_gain, "rtlsdr_set_tuner_gain");
        NEED(rtl, reset_buffer, "rtlsdr_reset_buffer");
        NEED(rtl, read_async, "rtlsdr_read_async");
        NEED(rtl, cancel_async, "rtlsdr_cancel_async");
        /* optional: older builds lack them */
        *(void **)&rtl.get_tuner_gain = sio_sym(rtl.lib, "rtlsdr_get_tuner_gain");
        *(void **)&rtl.set_bias_tee = sio_sym(rtl.lib, "rtlsdr_set_bias_tee");
        *(void **)&rtl.set_tuner_bandwidth = sio_sym(rtl.lib, "rtlsdr_set_tuner_bandwidth");
        return missing ? -1 : 0;
    }
    if (kind == SIO_HACKRF) {
        if (hrf.lib)
            return 0;
        hrf.lib = sio_open_lib(path);
        if (!hrf.lib)
            return -1;
        NEED(hrf, init, "hackrf_init");
        NEED(hrf, device_list, "hackrf_device_list");
        NEED(hrf, device_list_free, "hackrf_device_list_free");
        NEED(hrf, usb_board_id_name, "hackrf_usb_board_id_name");
        NEED(hrf, open, "hackrf_open");
        NEED(hrf, open_by_serial, "hackrf_open_by_serial");
        NEED(hrf, close, "hackrf_close");
        NEED(hrf, set_sample_rate, "hackrf_set_sample_rate");
        NEED(hrf, set_freq, "hackrf_set_freq");
        NEED(hrf, set_lna_gain, "hackrf_set_lna_gain");
        NEED(hrf, set_vga_gain, "hackrf_set_vga_gain");
        NEED(hrf, set_amp_enable, "hackrf_set_amp_enable");
        NEED(hrf, set_baseband_filter_bandwidth, "hackrf_set_baseband_filter_bandwidth");
        NEED(hrf, compute_baseband_filter_bw, "hackrf_compute_baseband_filter_bw");
        NEED(hrf, start_rx, "hackrf_start_rx");
        NEED(hrf, stop_rx, "hackrf_stop_rx");
        NEED(hrf, is_streaming, "hackrf_is_streaming");
        *(void **)&hrf.set_antenna_enable = sio_sym(hrf.lib, "hackrf_set_antenna_enable");
        *(void **)&hrf.compute_baseband_filter_bw_round_down_lt =
            sio_sym(hrf.lib, "hackrf_compute_baseband_filter_bw_round_down_lt");
        if (missing)
            return -1;
        if (!hrf.initialised) {
            if (hrf.init() != 0)
                return -1;
            hrf.initialised = 1;
        }
        return 0;
    }
    return -1;
}

/* ------------------------------------------------------------------ */
/* the device                                                          */
/* ------------------------------------------------------------------ */
typedef struct sdr {
    int kind;
    void *dev;                    /* rtlsdr_dev_t * or hackrf_device * */
    double rate;
    int hackrf_lna, hackrf_vga, hackrf_amp;

    float *ring;                  /* interleaved I, Q floats */
    uint64_t cap;                 /* samples, a power of two */
    uint64_t head, tail;          /* samples ever written / read */
    sio_mutex lock;
    sio_cond data;
    int overflow_active;
    uint64_t overflows, dropped;
    int failed, stopping, streaming;
    char message[160];

    sio_thread thread;            /* RTL: read_async loop; test device: generator */
    int thread_running;
    uint32_t buf_len, buf_num;    /* RTL */
    float lut[256];
    sio_mutex control;            /* one control call at a time */

    double test_fail_after;       /* test device: seconds until it reports a failure (0 = never) */
    int test_silent;              /* test device opened with serial "silent": no generator, tests push the samples */
} sdr;

static void set_error(char *err, int len, const char *text)
{
    if (err && len > 0) {
        strncpy(err, text, (size_t)len - 1);
        err[len - 1] = 0;
    }
}

/* Room for `samples` more, else count the overflow (once per episode) and say no. */
static int ring_reserve(sdr *s, uint64_t samples)
{
    int ok;
    sio_lock(&s->lock);
    ok = s->cap - (s->head - s->tail) >= samples;
    if (!ok) {
        if (!s->overflow_active) {
            s->overflow_active = 1;
            s->overflows++;
        }
        s->dropped += samples;
    } else {
        s->overflow_active = 0;
    }
    sio_unlock(&s->lock);
    return ok;
}

static void ring_publish(sdr *s, uint64_t samples)
{
    sio_lock(&s->lock);
    s->head += samples;
    sio_signal(&s->data);
    sio_unlock(&s->lock);
}

/* Convert n samples of raw bytes into the ring (head is only ever moved by the producer). */
static void ring_put_bytes(sdr *s, const uint8_t *raw, uint64_t samples, int is_signed)
{
    uint64_t pos, first, i;
    float *out;
    if (!samples || !ring_reserve(s, samples))
        return;
    pos = s->head & (s->cap - 1);
    first = samples < s->cap - pos ? samples : s->cap - pos;
    out = s->ring + 2 * pos;
    if (is_signed) {
        for (i = 0; i < 2 * first; i++)
            out[i] = (float)(int8_t)raw[i] * (1.0f / 128.0f);
        out = s->ring;
        for (i = 0; i < 2 * (samples - first); i++)
            out[i] = (float)(int8_t)raw[2 * first + i] * (1.0f / 128.0f);
    } else {
        for (i = 0; i < 2 * first; i++)
            out[i] = s->lut[raw[i]];
        out = s->ring;
        for (i = 0; i < 2 * (samples - first); i++)
            out[i] = s->lut[raw[2 * first + i]];
    }
    ring_publish(s, samples);
}

static void ring_put_floats(sdr *s, const float *raw, uint64_t samples)
{
    uint64_t pos, first;
    if (!samples || !ring_reserve(s, samples))
        return;
    pos = s->head & (s->cap - 1);
    first = samples < s->cap - pos ? samples : s->cap - pos;
    memcpy(s->ring + 2 * pos, raw, (size_t)first * 8);
    memcpy(s->ring, raw + 2 * first, (size_t)(samples - first) * 8);
    ring_publish(s, samples);
}

static void mark_failed(sdr *s, const char *text)
{
    sio_lock(&s->lock);
    if (!s->failed) {
        s->failed = 1;
        strncpy(s->message, text, sizeof s->message - 1);
        s->message[sizeof s->message - 1] = 0;
    }
    sio_signal(&s->data);
    sio_unlock(&s->lock);
}

static void rtl_callback(unsigned char *buf, uint32_t len, void *ctx)
{
    ring_put_bytes((sdr *)ctx, buf, len / 2, 0);
}

SIO_THREAD_FN rtl_thread(void *arg)
{
    sdr *s = (sdr *)arg;
    int rc;
    sio_raise_priority();
    rc = rtl.read_async((rtlsdr_dev_t *)s->dev, rtl_callback, s, s->buf_num, s->buf_len);
    if (!s->stopping) {
        char text[64];
        snprintf(text, sizeof text, "rtlsdr_read_async ended (%d): the dongle stopped streaming", rc);
        mark_failed(s, text);
    }
    SIO_THREAD_RETURN;
}

static int hackrf_callback(hackrf_transfer *t)
{
    sdr *s = (sdr *)t->rx_ctx;
    ring_put_bytes(s, t->buffer, (uint64_t)t->valid_length / 2, 1);
    return 0;
}

/* A tone 100 kHz above the centre in a little noise, paced by the clock. */
SIO_THREAD_FN test_thread(void *arg)
{
    sdr *s = (sdr *)arg;
    enum { BLOCK = 4096 };
    float block[2 * BLOCK];
    double started = sio_now(), phase = 0.0, step, sent = 0.0;
    uint32_t seed = 12345;
    step = 2.0 * 3.14159265358979323846 * 100000.0 / s->rate;
    while (!s->stopping) {
        double due = (sio_now() - started) * s->rate;
        if (s->test_fail_after > 0 && sio_now() - started >= s->test_fail_after) {
            mark_failed(s, "test device failure");
            break;
        }
        if (due - sent < BLOCK) {
            sio_sleep_ms(1);
            continue;
        }
        for (int i = 0; i < BLOCK; i++) {
            float noise_i, noise_q;
            seed = seed * 1664525u + 1013904223u;
            noise_i = ((int32_t)(seed >> 8) / 8388608.0f - 1.0f) * 0.01f;
            seed = seed * 1664525u + 1013904223u;
            noise_q = ((int32_t)(seed >> 8) / 8388608.0f - 1.0f) * 0.01f;
            block[2 * i] = 0.25f * (float)cos(phase) + noise_i;
            block[2 * i + 1] = 0.25f * (float)sin(phase) + noise_q;
            phase += step;
            if (phase > 6.283185307179586)
                phase -= 6.283185307179586;
        }
        ring_put_floats(s, block, BLOCK);
        sent += BLOCK;
    }
    SIO_THREAD_RETURN;
}

/* ------------------------------------------------------------------ */
/* enumeration and open                                                */
/* ------------------------------------------------------------------ */
/* "index<TAB>serial<TAB>name\n" per device of `kind`. Returns the count, or -1 (not loaded). */
SIO_EXPORT int sdr_list(int kind, char *out, int outlen)
{
    int count = 0, used = 0;
    if (outlen > 0)
        out[0] = 0;
    if (kind == SIO_RTL) {
        uint32_t n, i;
        if (!rtl.lib)
            return -1;
        n = rtl.get_device_count();
        for (i = 0; i < n; i++) {
            char manufacturer[256] = "", product[256] = "", serial[256] = "";
            const char *name = rtl.get_device_name(i);
            int rc = rtl.get_device_usb_strings(i, manufacturer, product, serial);
            int w = snprintf(out + used, (size_t)(outlen - used), "%u\t%s\t%s%s\n", i, rc == 0 ? serial : "",
                             name ? name : "RTL-SDR", rc == 0 ? "" : " (in use?)");
            if (w < 0 || used + w >= outlen)
                break;
            used += w;
            count++;
        }
    } else if (kind == SIO_HACKRF) {
        hackrf_device_list_t *list;
        int i;
        if (!hrf.lib)
            return -1;
        list = hrf.device_list();
        if (!list)
            return 0;
        for (i = 0; i < list->devicecount; i++) {
            const char *serial = list->serial_numbers && list->serial_numbers[i] ? list->serial_numbers[i] : "";
            const char *name = hrf.usb_board_id_name(list->usb_board_ids ? list->usb_board_ids[i] : -1);
            int w = snprintf(out + used, (size_t)(outlen - used), "%d\t%s\t%s\n", i, serial, name ? name : "HackRF");
            if (w < 0 || used + w >= outlen)
                break;
            used += w;
            count++;
        }
        hrf.device_list_free(list);
    } else if (kind == SIO_TEST) {
        snprintf(out, (size_t)outlen, "0\ttest\tSynthetic test device\n");
        count = 1;
    }
    return count;
}

static uint64_t ring_capacity_for(double rate)
{
    uint64_t cap = 1u << 20;
    while ((double)cap < rate && cap < (1u << 24))
        cap <<= 1;                          /* 1 .. 2 s of samples (2 MS/s: 2^21 = 1.05 s); at most 128 MB: 0.84 s at 20 MS/s */
    return cap;
}

/*
 * serial: exact serial (RTL-SDR) / serial or its tail (HackRF); empty = use `index`.
 * buf_len / buf_num: RTL-SDR USB transfer size in bytes and count (0 = the library default).
 */
SIO_EXPORT sdr *sdr_open(int kind, const char *serial, int index, unsigned buf_len, unsigned buf_num,
                         char *err, int errlen)
{
    sdr *s;
    int rc = 0, i;
    s = (sdr *)calloc(1, sizeof *s);
    if (!s) {
        set_error(err, errlen, "out of memory");
        return NULL;
    }
    s->kind = kind;
    s->buf_len = buf_len ? buf_len : 16384;
    s->buf_num = buf_num;
    s->rate = 2000000.0;
    sio_mutex_init(&s->lock);
    sio_mutex_init(&s->control);
    sio_cond_init(&s->data);
    for (i = 0; i < 256; i++)
        s->lut[i] = ((float)i - 127.4f) / 128.0f;
    if (kind == SIO_RTL) {
        uint32_t n, chosen = (uint32_t)(index < 0 ? 0 : index);
        if (!rtl.lib) { set_error(err, errlen, "librtlsdr is not loaded"); goto fail; }
        n = rtl.get_device_count();
        if (serial && serial[0]) {
            uint32_t k;
            int found = 0;
            for (k = 0; k < n && !found; k++) {
                char manufacturer[256] = "", product[256] = "", dev_serial[256] = "";
                if (rtl.get_device_usb_strings(k, manufacturer, product, dev_serial) == 0 && strcmp(dev_serial, serial) == 0) {
                    chosen = k;
                    found = 1;
                }
            }
            if (!found) {
                char text[200];
                snprintf(text, sizeof text, "no RTL-SDR with serial '%s' (%u RTL-SDR device(s) visible)", serial, n);
                set_error(err, errlen, text);
                goto fail;
            }
        } else if (chosen >= n) {
            char text[120];
            snprintf(text, sizeof text, "no RTL-SDR at index %d (%u device(s) visible)", index, n);
            set_error(err, errlen, text);
            goto fail;
        }
        rc = rtl.open((rtlsdr_dev_t **)&s->dev, chosen);
        if (rc != 0) {
            char text[120];
            snprintf(text, sizeof text, "rtlsdr_open failed (%d): the device is busy or has no WinUSB driver", rc);
            set_error(err, errlen, text);
            goto fail;
        }
    } else if (kind == SIO_HACKRF) {
        if (!hrf.lib) { set_error(err, errlen, "libhackrf is not loaded"); goto fail; }
        rc = (serial && serial[0]) ? hrf.open_by_serial(serial, (hackrf_device **)&s->dev)
                                   : hrf.open((hackrf_device **)&s->dev);
        if (rc != 0) {
            char text[160];
            snprintf(text, sizeof text, "hackrf_open failed (%d): no such HackRF, or it is busy", rc);
            set_error(err, errlen, text);
            goto fail;
        }
        s->hackrf_lna = 16;
        s->hackrf_vga = 16;
    } else if (kind == SIO_TEST) {
        s->test_silent = serial && strcmp(serial, "silent") == 0;
    } else {
        set_error(err, errlen, "unknown device kind");
        goto fail;
    }
    s->cap = ring_capacity_for(s->rate);
    s->ring = (float *)malloc((size_t)s->cap * 2 * sizeof(float));
    if (!s->ring) {
        set_error(err, errlen, "out of memory for the sample ring");
        goto fail_device;
    }
    return s;

fail_device:
    if (kind == SIO_RTL && s->dev)
        rtl.close((rtlsdr_dev_t *)s->dev);
    else if (kind == SIO_HACKRF && s->dev)
        hrf.close((hackrf_device *)s->dev);
fail:
    sio_cond_free(&s->data);
    sio_mutex_free(&s->control);
    sio_mutex_free(&s->lock);
    free(s);
    return NULL;
}

/* Settings. Each returns 0, a negative vendor error, or -100 when this device cannot do it. */
SIO_EXPORT int sdr_set_sample_rate(sdr *s, double rate)
{
    int rc = -100;
    sio_lock(&s->control);
    if (s->kind == SIO_RTL) {
        rc = rtl.set_sample_rate((rtlsdr_dev_t *)s->dev, (uint32_t)llround(rate));
        if (rc == 0)
            s->rate = (double)rtl.get_sample_rate((rtlsdr_dev_t *)s->dev);
    } else if (s->kind == SIO_HACKRF) {
        rc = hrf.set_sample_rate((hackrf_device *)s->dev, rate);
        if (rc == 0)
            s->rate = rate;
    } else {
        s->rate = rate;
        rc = 0;
    }
    if (rc == 0) {
        /* the ring is sized for about a second at the rate in use; only before streaming */
        uint64_t cap = ring_capacity_for(s->rate);
        if (!s->streaming && cap != s->cap) {
            float *bigger = (float *)malloc((size_t)cap * 2 * sizeof(float));
            if (bigger) {
                free(s->ring);
                s->ring = bigger;
                s->cap = cap;
                s->head = s->tail = 0;
            }
        }
    }
    sio_unlock(&s->control);
    return rc;
}

SIO_EXPORT double sdr_get_sample_rate(sdr *s) { return s->rate; }

SIO_EXPORT int sdr_set_frequency(sdr *s, double hz)
{
    int rc = -100;
    sio_lock(&s->control);
    if (s->kind == SIO_RTL)
        rc = rtl.set_center_freq((rtlsdr_dev_t *)s->dev, (uint32_t)llround(hz));
    else if (s->kind == SIO_HACKRF)
        rc = hrf.set_freq((hackrf_device *)s->dev, (uint64_t)llround(hz));
    else
        rc = 0;
    sio_unlock(&s->control);
    return rc;
}

/* RTL-SDR crystal correction in ppm. librtlsdr answers -2 when the value is unchanged: not an error. */
SIO_EXPORT int sdr_set_freq_correction(sdr *s, double ppm)
{
    int rc = -100;
    if (s->kind == SIO_RTL) {
        sio_lock(&s->control);
        rc = rtl.set_freq_correction((rtlsdr_dev_t *)s->dev, (int)llround(ppm));
        sio_unlock(&s->control);
        if (rc == -2)
            rc = 0;
    } else if (s->kind == SIO_TEST) {
        rc = 0;
    }
    return rc;
}

/* Analog bandwidth. HackRF: the nearest filter below `hz`; the value used goes to *applied (0 = unknown). */
SIO_EXPORT int sdr_set_bandwidth(sdr *s, double hz, double *applied)
{
    int rc = -100;
    if (applied)
        *applied = 0.0;
    sio_lock(&s->control);
    if (s->kind == SIO_RTL && rtl.set_tuner_bandwidth) {
        rc = rtl.set_tuner_bandwidth((rtlsdr_dev_t *)s->dev, (uint32_t)llround(hz));
        if (applied)
            *applied = hz;
    } else if (s->kind == SIO_HACKRF) {
        uint32_t want = (uint32_t)llround(hz);
        uint32_t bw = hrf.compute_baseband_filter_bw_round_down_lt ? hrf.compute_baseband_filter_bw_round_down_lt(want)
                                                                  : hrf.compute_baseband_filter_bw(want);
        rc = hrf.set_baseband_filter_bandwidth((hackrf_device *)s->dev, bw);
        if (applied)
            *applied = (double)bw;
    } else if (s->kind == SIO_TEST) {
        rc = 0;
    }
    sio_unlock(&s->control);
    return rc;
}

SIO_EXPORT int sdr_set_bias(sdr *s, int on)
{
    int rc = -100;
    sio_lock(&s->control);
    if (s->kind == SIO_RTL && rtl.set_bias_tee)
        rc = rtl.set_bias_tee((rtlsdr_dev_t *)s->dev, on ? 1 : 0);
    else if (s->kind == SIO_HACKRF && hrf.set_antenna_enable)
        rc = hrf.set_antenna_enable((hackrf_device *)s->dev, on ? 1 : 0);
    else if (s->kind == SIO_TEST)
        rc = 0;
    sio_unlock(&s->control);
    return rc;
}

/* RTL-SDR: tuner AGC on/off (what SoapyRTLSDR calls the gain mode). */
SIO_EXPORT int sdr_set_gain_mode(sdr *s, int agc)
{
    int rc = -100;
    if (s->kind == SIO_RTL) {
        sio_lock(&s->control);
        rc = rtl.set_tuner_gain_mode((rtlsdr_dev_t *)s->dev, agc ? 0 : 1);
        sio_unlock(&s->control);
    } else if (s->kind == SIO_TEST) {
        rc = 0;
    }
    return rc;
}

/* RTL-SDR tuner gain in dB (librtlsdr takes tenths of a dB). */
SIO_EXPORT int sdr_set_tuner_gain(sdr *s, double db)
{
    int rc = -100;
    if (s->kind == SIO_RTL) {
        sio_lock(&s->control);
        rc = rtl.set_tuner_gain((rtlsdr_dev_t *)s->dev, (int)llround(db * 10.0));
        sio_unlock(&s->control);
    } else if (s->kind == SIO_TEST) {
        rc = 0;
    }
    return rc;
}

/* The tuner's current gain in dB, or NaN when this build cannot tell. */
SIO_EXPORT double sdr_get_tuner_gain(sdr *s)
{
    double db = NAN;
    if (s->kind == SIO_RTL && rtl.get_tuner_gain) {
        sio_lock(&s->control);
        db = (double)rtl.get_tuner_gain((rtlsdr_dev_t *)s->dev) / 10.0;
        sio_unlock(&s->control);
    }
    return db;
}

/* One HackRF stage: 0 LNA (0..40, steps of 8), 1 VGA (0..62, steps of 2), 2 AMP (0/1). */
SIO_EXPORT int sdr_set_hackrf_stage(sdr *s, int stage, int value)
{
    int rc = -100;
    if (s->kind != SIO_HACKRF)
        return rc;
    sio_lock(&s->control);
    if (stage == 0) {
        rc = hrf.set_lna_gain((hackrf_device *)s->dev, (uint32_t)value);
        if (rc == 0) s->hackrf_lna = value;
    } else if (stage == 1) {
        rc = hrf.set_vga_gain((hackrf_device *)s->dev, (uint32_t)value);
        if (rc == 0) s->hackrf_vga = value;
    } else if (stage == 2) {
        rc = hrf.set_amp_enable((hackrf_device *)s->dev, value ? 1 : 0);
        if (rc == 0) s->hackrf_amp = value ? 1 : 0;
    }
    sio_unlock(&s->control);
    return rc;
}

/* The stages as last written: libhackrf has no readback. out[0..2] = LNA, VGA, AMP. */
SIO_EXPORT void sdr_get_hackrf_stages(sdr *s, int *out)
{
    out[0] = s->hackrf_lna;
    out[1] = s->hackrf_vga;
    out[2] = s->hackrf_amp;
}

/* ------------------------------------------------------------------ */
/* streaming                                                           */
/* ------------------------------------------------------------------ */
SIO_EXPORT int sdr_start(sdr *s)
{
    int rc = 0;
    if (s->streaming)
        return 0;
    s->stopping = 0;
    s->failed = 0;
    s->message[0] = 0;
    sio_lock(&s->lock);
    s->head = s->tail = 0;
    s->overflow_active = 0;
    sio_unlock(&s->lock);
    if (s->kind == SIO_RTL) {
        rtl.reset_buffer((rtlsdr_dev_t *)s->dev);
        if (!sio_thread_start(&s->thread, rtl_thread, s))
            return -1;
        s->thread_running = 1;
    } else if (s->kind == SIO_HACKRF) {
        rc = hrf.start_rx((hackrf_device *)s->dev, hackrf_callback, s);
        if (rc != 0)
            return rc;
    } else if (!s->test_silent) {
        if (!sio_thread_start(&s->thread, test_thread, s))
            return -1;
        s->thread_running = 1;
    }
    s->streaming = 1;
    return 0;
}

SIO_EXPORT int sdr_stop(sdr *s)
{
    if (!s->streaming)
        return 0;
    s->stopping = 1;
    if (s->kind == SIO_RTL) {
        rtl.cancel_async((rtlsdr_dev_t *)s->dev);
    } else if (s->kind == SIO_HACKRF) {
        hrf.stop_rx((hackrf_device *)s->dev);
    }
    if (s->thread_running) {
        sio_thread_join(s->thread);
        s->thread_running = 0;
    }
    sio_lock(&s->lock);
    sio_signal(&s->data);
    sio_unlock(&s->lock);
    s->streaming = 0;
    return 0;
}

/*
 * Copy up to `max` samples (I, Q floats) into out. Waits until `min_samples` are there or
 * timeout_ms passed, then returns what is available (> 0), 0 for nothing yet, or -1 once
 * the device failed or was stopped and the ring is drained.
 */
SIO_EXPORT int sdr_read(sdr *s, float *out, int max, int min_samples, int timeout_ms)
{
    uint64_t avail, take, pos, first;
    double deadline = sio_now() + timeout_ms / 1000.0;
    sio_lock(&s->lock);
    for (;;) {
        double left;
        avail = s->head - s->tail;
        if (avail >= (uint64_t)(min_samples > 0 ? min_samples : 1))
            break;
        if (s->failed || s->stopping)
            break;
        left = (deadline - sio_now()) * 1000.0;
        if (left <= 0)
            break;
        sio_wait(&s->data, &s->lock, (int)(left + 0.999));
    }
    avail = s->head - s->tail;
    if (avail == 0) {
        int rc = (s->failed || s->stopping) ? -1 : 0;
        sio_unlock(&s->lock);
        if (rc == 0 && s->kind == SIO_HACKRF && s->streaming && hrf.is_streaming((hackrf_device *)s->dev) != 1)
            mark_failed(s, "HackRF stopped streaming");
        return rc;
    }
    take = avail < (uint64_t)max ? avail : (uint64_t)max;
    pos = s->tail & (s->cap - 1);
    sio_unlock(&s->lock);
    first = take < s->cap - pos ? take : s->cap - pos;
    memcpy(out, s->ring + 2 * pos, (size_t)first * 8);
    memcpy(out + 2 * first, s->ring, (size_t)(take - first) * 8);
    sio_lock(&s->lock);
    s->tail += take;
    sio_unlock(&s->lock);
    return (int)take;
}

/* out[0] overflow episodes, out[1] dropped samples, out[2] samples waiting, out[3] ring size. */
SIO_EXPORT void sdr_stats(sdr *s, uint64_t *out)
{
    sio_lock(&s->lock);
    out[0] = s->overflows;
    out[1] = s->dropped;
    out[2] = s->head - s->tail;
    out[3] = s->cap;
    sio_unlock(&s->lock);
}

/* 1 once the device has failed; the text of the reason goes to out. */
SIO_EXPORT int sdr_failed(sdr *s, char *out, int outlen)
{
    int failed;
    sio_lock(&s->lock);
    failed = s->failed;
    set_error(out, outlen, s->message);
    sio_unlock(&s->lock);
    return failed;
}

/*
 * Test hook: put `samples` I/Q pairs into the ring as a USB callback would. format 0: u8 pairs
 * (RTL-SDR), 1: int8 pairs (HackRF), 2: float pairs. Lets tests check the conversions, the
 * ring's wrap-around and the overflow count without a radio.
 */
SIO_EXPORT void sdr_test_push(sdr *s, const void *raw, int samples, int format)
{
    if (format == 2)
        ring_put_floats(s, (const float *)raw, (uint64_t)samples);
    else
        ring_put_bytes(s, (const uint8_t *)raw, (uint64_t)samples, format == 1);
}

/* Test hook: the stream fails now, as when the dongle is unplugged. */
SIO_EXPORT void sdr_test_fail_now(sdr *s) { mark_failed(s, "test device failure"); }

/* The test device reports a failure this many seconds after it starts (0 = never). */
SIO_EXPORT void sdr_test_fail_after(sdr *s, double seconds) { s->test_fail_after = seconds; }

SIO_EXPORT void sdr_close(sdr *s)
{
    if (!s)
        return;
    sdr_stop(s);
    if (s->kind == SIO_RTL && s->dev)
        rtl.close((rtlsdr_dev_t *)s->dev);
    else if (s->kind == SIO_HACKRF && s->dev)
        hrf.close((hackrf_device *)s->dev);
    free(s->ring);
    sio_cond_free(&s->data);
    sio_mutex_free(&s->control);
    sio_mutex_free(&s->lock);
    free(s);
}
