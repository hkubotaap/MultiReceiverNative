/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#define _CRT_SECURE_NO_WARNINGS
#include "call_log.h"

#include <ctype.h>
#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifdef _WIN32
#include <windows.h>
#endif

#include "key_store.h"

static const char DATA_LABEL[] = "データ(DQPSK)";

static int put(char *out, int cap, int at, const char *format, ...) {
    va_list args;
    int n;
    if (at < 0) return at;
    va_start(args, format);
    n = vsnprintf(out + at, (size_t)(at < cap ? cap - at : 0), format, args);
    va_end(args);
    return (n < 0 || at + n >= cap) ? -1 : at + n;
}

static const char *verdict_label(int verdict) {
    switch (verdict) {
    case CL_OK: return "適合";
    case CL_VIOLATION: return "違反";
    case CL_UNREGISTERED: return "未登録";
    case CL_UNVERIFIED: return "未確定";
    case CL_NO_CSM: return "CSM不明";
    default: return "確認中";
    }
}

/* one field then NUL */
#define FIELD(...) do { at = put(out, cap, at, __VA_ARGS__); if (at < 0 || at >= cap) return -1; out[at++] = 0; } while (0)

int cl_row(const ClCall *call, double wall_start, const char *alias, char *out, int cap) {
    int at = 0, i;
    char stamp[32], key[48] = "", number[16];
    time_t moment = (time_t)floor(wall_start);
    struct tm local;
    double duration = call->last_open - call->started;
    if (!(duration > 0)) duration = 0;   /* max(0.0, last_open - started) */
    if (localtime_s(&local, &moment)) return -1;
    strftime(stamp, sizeof stamp, "%Y-%m-%d %H:%M:%S", &local);
    FIELD("%s", stamp);
    FIELD("%.1f", duration);
    FIELD("%s", call->label);
    if (call->has_freq && call->frequency_hz) FIELD("%.5f", call->frequency_hz / 1e6); else FIELD("%s", "");
    FIELD("%s", call->has_csm ? call->csm : "");
    FIELD("%s", alias ? alias : "");
    if (call->has_uc) FIELD("%lld", (long long)call->user_code); else FIELD("%s", "");
    FIELD("%s", call->encrypted < 0 ? "" : call->encrypted ? "ON" : "OFF");
    if (!call->has_key) FIELD("%s", "");
    else {
        t98_key_format(call->key, key);
        if (call->key_estimated) FIELD("%s(推定)", key); else FIELD("%s", key);
    }
    FIELD("%s", verdict_label(call->verdict));
    FIELD("%s", call->reasons);
    FIELD("%s", call->data ? DATA_LABEL : "音声");
    if (call->level_count) FIELD("%.1f", call->level_sum / call->level_count); else FIELD("%s", "");
    if (call->crc_count) FIELD("%.0f", call->crc_sum / call->crc_count); else FIELD("%s", "");
    for (i = 0; i < 8; ++i) {
        if (call->has_reception) { snprintf(number, sizeof number, "%lld", (long long)call->reception[i]); FIELD("%s", number); }
        else FIELD("%s", "");
    }
    return at;
}

/* ----------------------------------------------------------------------------------------------- stamps */
/* time.strptime(text, "%Y-%m-%d %H:%M:%S") as _strptime's regular expression reads it: a 4-digit year; month, day, hour,
 * minute and second with one or two digits (day may also be " d"); one or more white-space characters between date and time */
static int digit_at(const char *s, int i) { return isdigit((unsigned char)s[i]); }

/* a number of one or two digits in [lo, hi] at *s; the longer form first as in the regex alternatives; followed by `after`
 * (a character, or 0 for the end of the text, or ' ' for white space). Returns the width or 0. */
static int number_field(const char *s, int lo, int hi, char after, int *value) {
    int w, v;
    for (w = 2; w >= 1; --w) {
        int ok = 1, k;
        v = 0;
        for (k = 0; k < w; ++k) {
            if (!digit_at(s, k)) { ok = 0; break; }
            v = v * 10 + (s[k] - '0');
        }
        if (!ok || v < lo || v > hi) continue;
        if (w == 2 && s[0] == '0' && lo > 0 && v < 10 && v < lo) continue;
        if (after == 0 ? s[w] == 0 : after == ' ' ? isspace((unsigned char)s[w]) != 0 : s[w] == after) {
            *value = v;
            return w;
        }
    }
    return 0;
}

int cl_parse_stamp(const char *text, double *epoch) {
    struct tm t;
    int year, month, day, hour, minute, second, w, k;
    int days[12] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    const char *p = text;
    time_t result;
    for (k = 0; k < 4; ++k)
        if (!digit_at(p, k)) return 0;
    year = (p[0] - '0') * 1000 + (p[1] - '0') * 100 + (p[2] - '0') * 10 + (p[3] - '0');
    p += 4;
    if (*p++ != '-') return 0;
    if (!(w = number_field(p, 1, 12, '-', &month))) return 0;
    p += w;
    ++p;   /* '-' */
    if (*p == ' ' && p[1] >= '1' && p[1] <= '9' && isspace((unsigned char)p[2])) { day = p[1] - '0'; w = 2; }
    else if (!(w = number_field(p, 1, 31, ' ', &day))) return 0;
    p += w;
    if (!isspace((unsigned char)*p)) return 0;
    while (isspace((unsigned char)*p)) ++p;
    if (!(w = number_field(p, 0, 23, ':', &hour))) return 0;
    p += w + 1;
    if (!(w = number_field(p, 0, 59, ':', &minute))) return 0;
    p += w + 1;
    if (!(w = number_field(p, 0, 61, 0, &second))) return 0;
    if (year < 1) return 0;
    if (month == 2 && ((year % 4 == 0 && year % 100 != 0) || year % 400 == 0)) days[1] = 29;
    if (day < 1 || day > days[month - 1]) return 0;
    memset(&t, 0, sizeof t);
    t.tm_year = year - 1900;
    t.tm_mon = month - 1;
    t.tm_mday = day;
    t.tm_hour = hour;
    t.tm_min = minute;
    t.tm_sec = second;
    t.tm_isdst = -1;
    result = mktime(&t);
    if (result == (time_t)-1) return 0;
    *epoch = (double)result;
    return 1;
}

/* ----------------------------------------------------------------------------------------------- read rows */
static int all_digits(const char *s) {
    if (!*s) return 0;
    for (; *s; ++s)
        if (!isdigit((unsigned char)*s)) return 0;
    return 1;
}

/* float(text) for plain decimal text (spaces around, single underscores); not finite or malformed -> 0 */
static int number_of(const char *original, double *value) {
    char plain[96];
    const char *p, *start = original;
    size_t n = 0, i, end;
    int digits = 0;
    while (isspace((unsigned char)*start)) ++start;
    end = strlen(start);
    while (end > 0 && isspace((unsigned char)start[end - 1])) --end;
    for (i = 0; i < end; ++i) {
        if (start[i] == '_') {
            if (!(i > 0 && isdigit((unsigned char)start[i - 1]) && i + 1 < end && isdigit((unsigned char)start[i + 1]))) return 0;
            continue;
        }
        if (n + 1 >= sizeof plain) return 0;
        plain[n++] = start[i];
    }
    plain[n] = 0;
    p = plain;
    if (*p == '+' || *p == '-') ++p;
    while (isdigit((unsigned char)*p)) ++p, ++digits;
    if (*p == '.') {
        ++p;
        while (isdigit((unsigned char)*p)) ++p, ++digits;
    }
    if (!digits) return 0;
    if (*p == 'e' || *p == 'E') {
        const char *q = p + 1;
        int e = 0;
        if (*q == '+' || *q == '-') ++q;
        while (isdigit((unsigned char)*q)) ++q, ++e;
        if (!e) return 0;
        p = q;
    }
    if (*p) return 0;
    *value = strtod(plain, NULL);
    return isfinite(*value);
}

/* float(text) of a plain decimal (for the other C modules of protocol_core) */
int cl_float(const char *text, double *value) { return number_of(text, value); }

int cl_from_row(const char *const *f, int count, ClCall *out) {
    double started, duration, frequency = 0, level = 0, crc = 0, value;
    int has_level, has_crc, has_freq = 0, i;
    const char *key;
    memset(out, 0, sizeof *out);
    if (count < 11) return 0;
    if (!cl_parse_stamp(f[0], &started)) return 0;
    if (!number_of(f[1], &duration)) return 0;
    if (f[3][0]) {
        if (!number_of(f[3], &frequency)) return 0;
        frequency *= 1e6;
        has_freq = 1;
    }
    has_level = count > 12 && number_of(f[12], &level);
    has_crc = count > 13 && number_of(f[13], &crc);
    snprintf(out->label, sizeof out->label, "%s", f[2]);
    out->has_freq = has_freq;
    out->frequency_hz = frequency;
    out->started = started;
    out->last_open = started + duration;
    out->has_csm = f[4][0] != 0;
    snprintf(out->csm, sizeof out->csm, "%s", f[4]);
    out->has_uc = all_digits(f[6]);
    if (out->has_uc) out->user_code = strtoll(f[6], NULL, 10);
    out->encrypted = !strcmp(f[7], "ON") ? 1 : !strcmp(f[7], "OFF") ? 0 : -1;
    key = f[8];
    {   /* re.fullmatch(r"(\d+)(\(推定\))?", key) */
        size_t n = 0;
        while (isdigit((unsigned char)key[n])) ++n;
        if (n && (!key[n] || !strcmp(key + n, "(推定)"))) {
            char digits[32];
            snprintf(digits, sizeof digits, "%.*s", (int)(n < 31 ? n : 31), key);
            out->has_key = 1;
            out->key = strtoll(digits, NULL, 10);
            out->key_estimated = key[n] != 0;
        }
    }
    out->data = count > 11 && !strcmp(f[11], DATA_LABEL);
    out->level_sum = has_level ? level : 0.0;
    out->level_count = has_level;
    out->crc_sum = has_crc ? crc : 0.0;
    out->crc_count = has_crc;
    if (count >= 22) {   /* row[14:22] must be eight ASCII digit strings */
        int ok = 1;
        for (i = 14; i < 22 && ok; ++i) ok = all_digits(f[i]);
        if (ok) {
            int64_t r[8];
            for (i = 0; i < 8; ++i) r[i] = strtoll(f[14 + i], NULL, 10);
            if (!(r[4] > r[3] || r[2] > r[0])) {   /* fec_bad > voice or loss_unknown > received: dropped */
                out->has_reception = 1;
                memcpy(out->reception, r, sizeof r);
            }
        }
    }
    if (out->data) out->has_reception = 0;
    {   /* channel_keys: the label's key and the frequency */
        PrChannel channel;
        if (pr_channel_key(f[2], &channel)) out->channels[out->channel_count++] = channel;
        if (has_freq) {
            value = nearbyint(frequency);   /* a set: the same frequency as the label's key is one entry */
            if (!(out->channel_count && out->channels[0].is_hz && out->channels[0].hz == (int64_t)value)) {
                memset(&out->channels[out->channel_count], 0, sizeof out->channels[0]);
                out->channels[out->channel_count].is_hz = 1;
                out->channels[out->channel_count].hz = (int64_t)value;
                ++out->channel_count;
            }
        }
    }
    return 1;
}

/* ----------------------------------------------------------------------------------------------- the log */
#define CSV_FIELDS 24
#define CSV_TEXT 512
struct ClLog {
    char *text;
    size_t length, pos;
    int header_done;
};

#ifdef _WIN32
static FILE *open_path(const char *path) {
    wchar_t wide[1024];
    MultiByteToWideChar(CP_UTF8, 0, path, -1, wide, 1024);
    return _wfopen(wide, L"rb");
}
#else
static FILE *open_path(const char *path) { return fopen(path, "rb"); }
#endif

ClLog *cl_open(const char *path) {
    FILE *f = open_path(path);
    ClLog *log;
    long size;
    if (!f) return NULL;
    fseek(f, 0, SEEK_END);
    size = ftell(f);
    fseek(f, 0, SEEK_SET);
    log = (ClLog *)calloc(1, sizeof *log);
    log->text = (char *)malloc((size_t)size + 1);
    if (!log->text || fread(log->text, 1, (size_t)size, f) != (size_t)size) { fclose(f); free(log->text); free(log); return NULL; }
    fclose(f);
    log->text[size] = 0;
    log->length = (size_t)size;
    if (size >= 3 && !memcmp(log->text, "\xEF\xBB\xBF", 3)) log->pos = 3;
    return log;
}

/* a log iterator over text already in memory (no header row to skip): rows via cl_next_row */
ClLog *cl_open_buffer(const char *text, size_t length) {
    ClLog *log = (ClLog *)calloc(1, sizeof *log);
    if (!log) return NULL;
    log->text = (char *)malloc(length + 1);
    if (!log->text) { free(log); return NULL; }
    memcpy(log->text, text, length);
    log->text[length] = 0;
    log->length = length;
    log->header_done = 1;
    return log;
}

void cl_close(ClLog *log) {
    if (log) free(log->text), free(log);
}

/* one csv record into fields (in place, NUL-terminated); returns the field count, 0 at the end */
static int record(ClLog *log, char **fields) {
    size_t i = log->pos;
    char *out = log->text + i;   /* decode in place: the output never outruns the input */
    int count = 0, in_quotes = 0;
    if (i >= log->length) return 0;
    fields[count++] = out;
    for (; i < log->length; ++i) {
        const char c = log->text[i];
        if (in_quotes) {
            if (c == '"') {
                if (i + 1 < log->length && log->text[i + 1] == '"') { *out++ = '"'; ++i; }
                else in_quotes = 0;
            } else *out++ = c;
        } else if (c == '"' && out == fields[count - 1]) {
            in_quotes = 1;
        } else if (c == ',') {
            *out++ = 0;
            if (count < CSV_FIELDS) fields[count++] = out;
        } else if (c == '\r' || c == '\n') {
            if (c == '\r' && i + 1 < log->length && log->text[i + 1] == '\n') ++i;
            ++i;
            break;
        } else *out++ = c;
    }
    *out = 0;
    log->pos = i;
    return count;
}

/* the next raw record: its field count (0 at the end); the fields stay valid until the next call */
int cl_next_row(ClLog *log, char **fields) { return record(log, fields); }

int cl_next(ClLog *log, ClCall *out) {
    char *fields[CSV_FIELDS];
    int count;
    if (!log->header_done) {
        log->header_done = 1;
        if (!record(log, fields)) return 0;   /* rows[1:] */
    }
    while ((count = record(log, fields)) != 0) {
        if (cl_from_row((const char *const *)fields, count, out)) return 1;
    }
    return 0;
}
