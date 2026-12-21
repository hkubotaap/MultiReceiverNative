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
#include "usage_report.h"

#include <math.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifdef _WIN32
#include <windows.h>
#endif

#include "call_log.h"

static const char DATA_LABEL[] = "データ(DQPSK)";

typedef struct {
    double started, seconds;
    char channel[128], mhz[32], csm[96], alias[128], uc[32], secret[16], key[48], verdict[24], reasons[512];
    int data;
} Logged;

/* ------------------------------------------------------------------------------------------ the log cache */
typedef struct { char *path; uint64_t size, mtime; Logged *calls; int count; } LogFile;
static LogFile *g_files;
static int g_file_count, g_file_cap;

#ifdef _WIN32
static int stat_of(const char *path, uint64_t *size, uint64_t *mtime) {
    wchar_t wide[1024];
    WIN32_FILE_ATTRIBUTE_DATA data;
    MultiByteToWideChar(CP_UTF8, 0, path, -1, wide, 1024);
    if (!GetFileAttributesExW(wide, GetFileExInfoStandard, &data)) return 0;
    *size = ((uint64_t)data.nFileSizeHigh << 32) | data.nFileSizeLow;
    *mtime = ((uint64_t)data.ftLastWriteTime.dwHighDateTime << 32) | data.ftLastWriteTime.dwLowDateTime;
    return 1;
}
static FILE *open_path(const char *path, const char *mode) {
    wchar_t wide[1024], wmode[8];
    MultiByteToWideChar(CP_UTF8, 0, path, -1, wide, 1024);
    MultiByteToWideChar(CP_UTF8, 0, mode, -1, wmode, 8);
    return _wfopen(wide, wmode);
}
#endif

static LogFile *file_entry(const char *path) {
    int i;
    for (i = 0; i < g_file_count; ++i)
        if (!strcmp(g_files[i].path, path)) return &g_files[i];
    if (g_file_count == g_file_cap) {
        g_file_cap = g_file_cap ? g_file_cap * 2 : 16;
        g_files = (LogFile *)realloc(g_files, (size_t)g_file_cap * sizeof(LogFile));
    }
    memset(&g_files[g_file_count], 0, sizeof(LogFile));
    g_files[g_file_count].path = _strdup(path);
    return &g_files[g_file_count++];
}

static void forget(const char *path) {
    int i;
    for (i = 0; i < g_file_count; ++i)
        if (!strcmp(g_files[i].path, path)) {
            free(g_files[i].calls);
            g_files[i].calls = NULL;
            g_files[i].count = 0;
            g_files[i].size = g_files[i].mtime = 0;
        }
}

static void copy_to(char *dst, size_t size, const char *src) { snprintf(dst, size, "%s", src); }

/* usage_report._read_log */
static LogFile *read_log(const char *path) {
    uint64_t size, mtime;
    LogFile *f;
    FILE *file;
    char *text;
    ClLog *log;
    char *fields[24];
    int count, header = 1, cap = 0;
    if (!stat_of(path, &size, &mtime)) { forget(path); return NULL; }
    f = file_entry(path);
    if (f->path && f->size == size && f->mtime == mtime && (f->calls || size == 0 || f->count == 0) && f->mtime) return f;
    file = open_path(path, "rb");
    if (!file) return NULL;
    text = (char *)malloc((size_t)size + 1);
    if (fread(text, 1, (size_t)size, file) != (size_t)size) { fclose(file); free(text); return NULL; }
    fclose(file);
    {
        const char *body = text;
        size_t length = (size_t)size;
        if (length >= 3 && !memcmp(text, "\xEF\xBB\xBF", 3)) body += 3, length -= 3;
        free(f->calls);
        f->calls = NULL;
        f->count = 0;
        log = cl_open_buffer(body, length);
    }
    while (log && (count = cl_next_row(log, fields)) != 0) {
        Logged *c;
        double started, seconds;
        if (header) { header = 0; continue; }   /* rows[1:] */
        if (count < 11) continue;
        if (!cl_parse_stamp(fields[0], &started) || !cl_float(fields[1], &seconds)) continue;
        if (f->count == cap) {
            cap = cap ? cap * 2 : 256;
            f->calls = (Logged *)realloc(f->calls, (size_t)cap * sizeof(Logged));
        }
        c = &f->calls[f->count++];
        memset(c, 0, sizeof *c);
        c->started = started;
        c->seconds = seconds;
        copy_to(c->channel, sizeof c->channel, fields[2]);
        copy_to(c->mhz, sizeof c->mhz, fields[3]);
        copy_to(c->csm, sizeof c->csm, fields[4]);
        copy_to(c->alias, sizeof c->alias, fields[5]);
        copy_to(c->uc, sizeof c->uc, fields[6]);
        copy_to(c->secret, sizeof c->secret, fields[7]);
        copy_to(c->key, sizeof c->key, fields[8]);
        copy_to(c->verdict, sizeof c->verdict, fields[9]);
        copy_to(c->reasons, sizeof c->reasons, fields[10]);
        c->data = count > 11 && !strcmp(fields[11], DATA_LABEL);
    }
    cl_close(log);
    free(text);
    f->size = size;
    f->mtime = mtime;
    return f;
}

/* ------------------------------------------------------------------------------------------ the report */
typedef struct { char key[128]; int count; } Entry;
typedef struct { Entry *items; int count, cap; } Counter;

static void bump(Counter *c, const char *key) {
    int i;
    for (i = 0; i < c->count; ++i)
        if (!strcmp(c->items[i].key, key)) { ++c->items[i].count; return; }
    if (c->count == c->cap) {
        c->cap = c->cap ? c->cap * 2 : 8;
        c->items = (Entry *)realloc(c->items, (size_t)c->cap * sizeof(Entry));
    }
    copy_to(c->items[c->count].key, sizeof c->items[0].key, key);
    c->items[c->count++].count = 1;
}

static int get_count(const Counter *c, const char *key) {
    int i;
    for (i = 0; i < c->count; ++i)
        if (!strcmp(c->items[i].key, key)) return c->items[i].count;
    return 0;
}

typedef struct {
    char csm[96], alias[128], note[1024];
    int registered, calls, data_calls;
    double seconds, first, last;
    int has_first;
    Counter verdicts, channels, user_codes;
} Station;

struct UsageReport {
    double since, until;
    Logged *calls; int call_count;
    Station *stations; int station_count;
    int unknown;
};

static const char *LABEL_ORDER[5] = {"適合", "違反", "未登録", "未確定", "CSM不明"};

static const char *pair_lookup(const char *const *pairs, int count, const char *key) {
    int i;
    for (i = 0; i < count; ++i)
        if (!strcmp(pairs[2 * i], key)) return pairs[2 * i + 1];
    return "";
}

static Station *station_of(UsageReport *r, int *cap, const char *csm, const char *const *aliases, int alias_count) {
    int i;
    for (i = 0; i < r->station_count; ++i)
        if (!strcmp(r->stations[i].csm, csm)) return &r->stations[i];
    if (r->station_count == *cap) {
        *cap = *cap ? *cap * 2 : 32;
        r->stations = (Station *)realloc(r->stations, (size_t)*cap * sizeof(Station));
    }
    memset(&r->stations[r->station_count], 0, sizeof(Station));
    copy_to(r->stations[r->station_count].csm, sizeof r->stations[0].csm, csm);
    copy_to(r->stations[r->station_count].alias, sizeof r->stations[0].alias, pair_lookup(aliases, alias_count, csm));
    return &r->stations[r->station_count++];
}

static int alerts_of(const Station *s) { return get_count(&s->verdicts, "違反") + get_count(&s->verdicts, "未登録"); }

static int cmp_station(const void *a, const void *b) {
    const Station *x = (const Station *)a, *y = (const Station *)b;
    const int ax = alerts_of(x), ay = alerts_of(y);
    if (ax != ay) return ay - ax;                       /* -alerts */
    if (x->registered != y->registered) return y->registered - x->registered;   /* not registered: registered first */
    if (x->calls != y->calls) return y->calls - x->calls;
    return strcmp(x->csm, y->csm);
}

static int cmp_started(const void *a, const void *b) {
    const Logged *x = (const Logged *)a, *y = (const Logged *)b;
    return (x->started > y->started) - (x->started < y->started);
}

/* qsort is not stable: sort an index array with the original position as the tie-break */
typedef struct { Logged call; int order; } Tagged;
static int cmp_tagged(const void *a, const void *b) {
    const Tagged *x = (const Tagged *)a, *y = (const Tagged *)b;
    if (x->call.started != y->call.started) return x->call.started < y->call.started ? -1 : 1;
    return x->order - y->order;
}

UsageReport *ur_build(const char *log_dir, double since, double until, const char *const *rule_pairs, int rule_count,
                      const char *const *alias_pairs, int alias_count) {
    UsageReport *r = (UsageReport *)calloc(1, sizeof *r);
    Tagged *tagged = NULL;
    int tagged_count = 0, tagged_cap = 0, station_cap = 0, i;
    double day;
    char seen[16][1100];
    int seen_count = 0;
    r->since = since;
    r->until = until;
    for (day = since - 86400.0; day < until + 86400.0; day += 86400.0) {
        char path[1100], name[40];
        time_t moment = (time_t)floor(day);
        struct tm local;
        LogFile *f;
        int dup = 0, k;
        if (localtime_s(&local, &moment)) continue;
        strftime(name, sizeof name, "usage_%Y-%m-%d.csv", &local);
        snprintf(path, sizeof path, "%s\\%s", log_dir, name);
        for (k = 0; k < seen_count; ++k) if (!strcmp(seen[k], path)) dup = 1;
        if (dup) continue;
        if (seen_count < 16) snprintf(seen[seen_count++], sizeof seen[0], "%s", path);
        f = read_log(path);
        if (!f) continue;
        for (k = 0; k < f->count; ++k) {
            if (!(since <= f->calls[k].started && f->calls[k].started < until)) continue;
            if (tagged_count == tagged_cap) {
                tagged_cap = tagged_cap ? tagged_cap * 2 : 256;
                tagged = (Tagged *)realloc(tagged, (size_t)tagged_cap * sizeof(Tagged));
            }
            tagged[tagged_count].call = f->calls[k];
            tagged[tagged_count].order = tagged_count;
            ++tagged_count;
        }
    }
    qsort(tagged, (size_t)tagged_count, sizeof(Tagged), cmp_tagged);
    r->calls = (Logged *)malloc(sizeof(Logged) * (size_t)(tagged_count ? tagged_count : 1));
    for (i = 0; i < tagged_count; ++i) r->calls[i] = tagged[i].call;
    r->call_count = tagged_count;
    free(tagged);
    for (i = 0; i < rule_count; ++i) {   /* the registered stations and their notes */
        Station *s = station_of(r, &station_cap, rule_pairs[2 * i], alias_pairs, alias_count);
        const char *note = rule_pairs[2 * i + 1];
        s->registered = 1;
        if (note[0]) {
            char haystack[1100];
            char *token, *save;
            int present = 0;
            snprintf(haystack, sizeof haystack, "%s", s->note);
            for (token = haystack; token;) {   /* note not in station.note.split(" / ") */
                char *next = strstr(token, " / ");
                if (next) *next = 0;
                if (!strcmp(token, note)) present = 1;
                token = next ? next + 3 : NULL;
            }
            (void)save;
            if (!present) {
                if (s->note[0]) { strncat(s->note, " / ", sizeof s->note - strlen(s->note) - 1); strncat(s->note, note, sizeof s->note - strlen(s->note) - 1); }
                else snprintf(s->note, sizeof s->note, "%s", note);
            }
        }
    }
    for (i = 0; i < r->call_count; ++i) {
        const Logged *c = &r->calls[i];
        Station *s;
        if (!c->csm[0]) { ++r->unknown; continue; }
        s = station_of(r, &station_cap, c->csm, alias_pairs, alias_count);
        if (!s->alias[0]) copy_to(s->alias, sizeof s->alias, c->alias);
        ++s->calls;
        s->seconds += c->seconds;
        s->data_calls += c->data;
        bump(&s->verdicts, c->verdict);
        bump(&s->channels, c->channel);
        if (c->uc[0]) bump(&s->user_codes, c->uc);
        if (!s->has_first) s->first = s->last = c->started, s->has_first = 1;
        else {
            if (c->started < s->first) s->first = c->started;
            if (c->started > s->last) s->last = c->started;
        }
    }
    {   /* sorted(stations, key=(-alerts, not registered, -calls, csm)): the keys are unique */
        qsort(r->stations, (size_t)r->station_count, sizeof(Station), cmp_station);
    }
    (void)cmp_started;
    return r;
}

void ur_free(UsageReport *r) {
    int i;
    if (!r) return;
    for (i = 0; i < r->station_count; ++i) {
        free(r->stations[i].verdicts.items);
        free(r->stations[i].channels.items);
        free(r->stations[i].user_codes.items);
    }
    free(r->stations);
    free(r->calls);
    free(r);
}

void ur_free_text(char *text) { free(text); }

/* ------------------------------------------------------------------------------------------------ text */
static void period_text(double since, double until, char *out, size_t size) {
    char a[32], b[32];
    time_t t1 = (time_t)floor(since), t2 = (time_t)floor(until - 1);
    struct tm l1, l2;
    localtime_s(&l1, &t1);
    localtime_s(&l2, &t2);
    strftime(a, sizeof a, "%Y-%m-%d", &l1);
    strftime(b, sizeof b, "%Y-%m-%d", &l2);
    if (!strcmp(a, b)) snprintf(out, size, "%s", a);
    else snprintf(out, size, "%s ～ %s", a, b);
}

static void clock_text(int has, double t, char *out, size_t size) {
    time_t moment = (time_t)floor(t);
    struct tm local;
    out[0] = 0;
    if (!has) return;
    if (!localtime_s(&local, &moment)) strftime(out, size, "%Y-%m-%d %H:%M", &local);
}

static int is_alert(const char *verdict) { return !strcmp(verdict, "違反") || !strcmp(verdict, "未登録"); }

char *ur_summary(const UsageReport *r) {
    char period[96], *text = (char *)malloc(512);
    int alerts = 0, used = 0, i;
    for (i = 0; i < r->call_count; ++i) alerts += is_alert(r->calls[i].verdict);
    for (i = 0; i < r->station_count; ++i) used += r->stations[i].calls != 0;
    period_text(r->since, r->until, period, sizeof period);
    snprintf(text, 512, "%s: 交信 %d 件・無線機 %d 台・違反／未登録 %d 件", period, r->call_count - r->unknown, used, alerts);
    if (r->unknown) {
        char extra[64];
        snprintf(extra, sizeof extra, "・CSM不明 %d 件", r->unknown);
        strncat(text, extra, 511 - strlen(text));
    }
    return text;
}

/* _top(counter, 6): "key(count)" for the six most common (count down, first seen first), then "ほかN" */
static void top_text(const Counter *c, char *out, size_t size) {
    int order[512], i, k, n = c->count < 512 ? c->count : 512, shown = n < 6 ? n : 6;
    size_t at = 0;
    for (i = 0; i < n; ++i) order[i] = i;
    for (i = 1; i < n; ++i) {   /* a stable insertion sort by count descending */
        const int v = order[i];
        for (k = i - 1; k >= 0 && c->items[order[k]].count < c->items[v].count; --k) order[k + 1] = order[k];
        order[k + 1] = v;
    }
    out[0] = 0;
    for (i = 0; i < shown; ++i) {
        const int w = snprintf(out + at, at < size ? size - at : 0, "%s%s(%d)", i ? " " : "", c->items[order[i]].key, c->items[order[i]].count);
        if (w < 0 || at + (size_t)w >= size) break;
        at += (size_t)w;
    }
    if (c->count > 6) snprintf(out + at, at < size ? size - at : 0, "%sほか%d", shown ? " " : "", c->count - 6);
}

/* the row of a station: the 17 cells as strings; numeric[i] says the Python value was an int */
static void station_cells(const Station *s, char cells[17][1100], int numeric[17]) {
    int i;
    memset(numeric, 0, sizeof(int) * 17);
    snprintf(cells[0], 1100, "%s", s->csm);
    snprintf(cells[1], 1100, "%s", s->alias);
    snprintf(cells[2], 1100, "%s", s->registered ? "登録" : "未登録");
    snprintf(cells[3], 1100, "%s", s->note);
    snprintf(cells[4], 1100, "%d", s->calls); numeric[4] = 1;
    snprintf(cells[5], 1100, "%.1f", s->seconds / 60);
    snprintf(cells[6], 1100, "%d", s->data_calls); numeric[6] = 1;
    for (i = 0; i < 4; ++i) { snprintf(cells[7 + i], 1100, "%d", get_count(&s->verdicts, LABEL_ORDER[i])); numeric[7 + i] = 1; }
    top_text(&s->channels, cells[11], 1100);
    top_text(&s->user_codes, cells[12], 1100);
    clock_text(s->has_first, s->first, cells[13], 1100);
    clock_text(s->has_first, s->last, cells[14], 1100);
}
#define STATION_CELLS 15

static const char *STATION_HEADER[STATION_CELLS] = {"CSM", "別名", "許可設定", "メモ", "交信", "通話時間(分)", "データ", "適合", "違反", "未登録",
                                                    "未確定", "使ったch", "UC", "最初", "最後"};

/* ------------------------------------------------------------------------------------------------ CSV */
static void csv_cell(FILE *f, const char *text) {
    if (strpbrk(text, ",\"\r\n")) {
        const char *c;
        fputc('"', f);
        for (c = text; *c; ++c) {
            if (*c == '"') fputc('"', f);
            fputc(*c, f);
        }
        fputc('"', f);
    } else {
        fputs(text, f);
    }
}

static void csv_row(FILE *f, const char *const *cells, int count) {
    int i;
    for (i = 0; i < count; ++i) {
        if (i) fputc(',', f);
        csv_cell(f, cells[i]);
    }
    fputs("\r\n", f);
}

int ur_write_csv(const UsageReport *r, const char *path) {
    FILE *f = open_path(path, "wb");
    char period[96], calls_text[40], unknown_text[40], stamp[32], seconds[32];
    const char *head[4], *row[15], *alert_head[11] = {"開始", "秒", "ch", "MHz", "CSM", "別名", "UC", "秘話", "秘話番号", "判定", "理由"};
    char cells[17][1100];
    int numeric[17], i, k;
    if (!f) return -1;
    fputs("\xEF\xBB\xBF", f);
    period_text(r->since, r->until, period, sizeof period);
    snprintf(calls_text, sizeof calls_text, "交信 %d", r->call_count);
    snprintf(unknown_text, sizeof unknown_text, "CSM不明 %d", r->unknown);
    head[0] = "利用監視レポート"; head[1] = period; head[2] = calls_text; head[3] = unknown_text;
    csv_row(f, head, 4);
    csv_row(f, STATION_HEADER, STATION_CELLS);
    for (i = 0; i < r->station_count; ++i) {
        station_cells(&r->stations[i], cells, numeric);
        for (k = 0; k < STATION_CELLS; ++k) row[k] = cells[k];
        csv_row(f, row, STATION_CELLS);
    }
    fputs("\r\n", f);
    {
        const char *title[1] = {"違反・未登録の交信"};
        csv_row(f, title, 1);
    }
    csv_row(f, alert_head, 11);
    for (i = 0; i < r->call_count; ++i) {
        const Logged *c = &r->calls[i];
        const char *values[11];
        if (!is_alert(c->verdict)) continue;
        clock_text(1, c->started, stamp, sizeof stamp);
        snprintf(seconds, sizeof seconds, "%.1f", c->seconds);
        values[0] = stamp; values[1] = seconds; values[2] = c->channel; values[3] = c->mhz; values[4] = c->csm; values[5] = c->alias;
        values[6] = c->uc; values[7] = c->secret; values[8] = c->key; values[9] = c->verdict; values[10] = c->reasons;
        csv_row(f, values, 11);
    }
    return fclose(f) ? -1 : 0;
}

/* ----------------------------------------------------------------------------------------------- HTML */
static void escaped(FILE *f, const char *text) {
    for (; *text; ++text) {
        switch (*text) {
        case '&': fputs("&amp;", f); break;
        case '<': fputs("&lt;", f); break;
        case '>': fputs("&gt;", f); break;
        case '"': fputs("&quot;", f); break;
        case '\'': fputs("&#x27;", f); break;
        default: fputc(*text, f);
        }
    }
}

static const char STYLE[] =
    "\nbody { font-family: 'Yu Gothic UI', 'Meiryo', sans-serif; margin: 24px; color: #222; }\n"
    "h1 { font-size: 20px; margin: 0 0 4px; } h2 { font-size: 16px; margin: 24px 0 8px; }\n"
    ".meta { color: #555; margin-bottom: 12px; }\n"
    ".cards { display: flex; gap: 12px; flex-wrap: wrap; margin: 8px 0 4px; }\n"
    ".card { border: 1px solid #ccc; border-radius: 6px; padding: 8px 14px; min-width: 90px; }\n"
    ".card b { display: block; font-size: 20px; } .card.alert b { color: #c0392b; }\n"
    "table { border-collapse: collapse; width: 100%; font-size: 12px; }\n"
    "th, td { border: 1px solid #ccc; padding: 3px 6px; text-align: left; vertical-align: top; }\n"
    "th { background: #f0f0f0; white-space: nowrap; } td.n { text-align: right; } tr.alert td { background: #fdecea; }\n"
    "tr.idle td { color: #888; } @media print { body { margin: 8mm; } .noprint { display: none; } }\n";

static int numeric_text(const char *s) {   /* v.replace('.', '', 1).isdigit() */
    char copy[1100], *dot;
    const char *c;
    snprintf(copy, sizeof copy, "%s", s);
    dot = strchr(copy, '.');
    if (dot) memmove(dot, dot + 1, strlen(dot));
    if (!copy[0]) return 0;
    for (c = copy; *c; ++c)
        if (*c < '0' || *c > '9') return 0;
    return 1;
}

/* the lines are joined with "\n" and the text file is written in text mode on Windows: "\r\n" */
static int g_first_line;
static void line_start(FILE *f) { if (g_first_line) g_first_line = 0; else fputs("\r\n", f); }

int ur_write_html(const UsageReport *r, const char *path, double now) {
    FILE *f = open_path(path, "wb");
    char period[96], stamp[32], cells[17][1100], seconds_text[32], clock_now[32];
    int numeric[17], i, k, used = 0, idle = 0, counts[5] = {0}, alerts = 0;
    double total_seconds = 0;
    time_t moment = (time_t)floor(now);
    struct tm local;
    if (!f) return -1;
    period_text(r->since, r->until, period, sizeof period);
    localtime_s(&local, &moment);
    strftime(clock_now, sizeof clock_now, "%Y-%m-%d %H:%M", &local);
    for (i = 0; i < r->call_count; ++i) {
        const Logged *c = &r->calls[i];
        for (k = 0; k < 5; ++k) counts[k] += !strcmp(c->verdict, LABEL_ORDER[k]);
        alerts += is_alert(c->verdict);
        if (c->csm[0]) total_seconds += c->seconds;
    }
    for (i = 0; i < r->station_count; ++i) { if (r->stations[i].calls) ++used; else ++idle; }
    g_first_line = 1;
    line_start(f); fputs("<!DOCTYPE html><html lang='ja'><head><meta charset='utf-8'>", f);
    line_start(f); fputs("<title>利用監視レポート ", f); escaped(f, period); fputs("</title><style>", f);
    {   /* the style text has line breaks of its own: text mode writes them as CR LF as well */
        const char *c;
        for (c = STYLE; *c; ++c) { if (*c == '\n') fputc('\r', f); fputc(*c, f); }
    }
    fputs("</style></head><body>", f);
    line_start(f); fputs("<h1>利用監視レポート</h1><div class='meta'>期間: ", f); escaped(f, period); fputs("　作成: ", f); escaped(f, clock_now);
    fputs("　判定は記録した時点の許可設定によるものです。</div><div class='cards'>", f);
    snprintf(seconds_text, sizeof seconds_text, "%.1f", total_seconds / 3600);
    {
        char value[48];
        line_start(f); fprintf(f, "<div class='card'>交信（CSM判明）<b>%d</b></div>", r->call_count - r->unknown);
        line_start(f); fprintf(f, "<div class='card'>無線機<b>%d</b></div>", used);
        for (k = 0; k < 5; ++k) {
            snprintf(value, sizeof value, "%d", counts[k]);
            line_start(f);
            fprintf(f, "<div class='card%s'>", k == 1 || k == 2 ? " alert" : "");
            escaped(f, LABEL_ORDER[k]); fprintf(f, "<b>%s</b></div>", value);
        }
        line_start(f); fprintf(f, "<div class='card'>通話時間(時間)<b>%s</b></div>", seconds_text);
    }
    line_start(f); fputs("</div><h2>無線機ごと</h2><table><tr>", f);
    for (k = 0; k < STATION_CELLS; ++k) { line_start(f); fputs("<th>", f); escaped(f, STATION_HEADER[k]); fputs("</th>", f); }
    line_start(f); fputs("</tr>", f);
    for (k = 0; k < 2; ++k) {   /* used first, then idle */
        for (i = 0; i < r->station_count; ++i) {
            const Station *s = &r->stations[i];
            int c;
            if ((k == 0) != (s->calls != 0)) continue;
            station_cells(s, cells, numeric);
            line_start(f);
            fprintf(f, "<tr class='%s'>", alerts_of(s) ? "alert" : !s->calls ? "idle" : "");
            for (c = 0; c < STATION_CELLS; ++c) {
                fputs(numeric[c] || numeric_text(cells[c]) ? "<td class='n'>" : "<td>", f);
                escaped(f, cells[c]);
                fputs("</td>", f);
            }
            fputs("</tr>", f);
        }
    }
    line_start(f); fputs("</table>", f);
    if (idle) { line_start(f); fprintf(f, "<div class='meta'>灰色の %d 台は許可設定にあり、期間内に交信がなかった無線機です。</div>", idle); }
    line_start(f); fprintf(f, "<h2>違反・未登録の交信（%d件）</h2>", alerts);
    if (alerts) {
        static const char *heads[10] = {"開始", "秒", "ch", "CSM", "別名", "UC", "秘話", "秘話番号", "判定", "理由"};
        line_start(f); fputs("<table><tr>", f);
        for (k = 0; k < 10; ++k) { fputs("<th>", f); escaped(f, heads[k]); fputs("</th>", f); }
        fputs("</tr>", f);
        for (i = 0; i < r->call_count; ++i) {
            const Logged *c = &r->calls[i];
            const char *values[10];
            if (!is_alert(c->verdict)) continue;
            clock_text(1, c->started, stamp, sizeof stamp);
            snprintf(seconds_text, sizeof seconds_text, "%.1f", c->seconds);
            values[0] = stamp; values[1] = seconds_text; values[2] = c->channel; values[3] = c->csm; values[4] = c->alias;
            values[5] = c->uc; values[6] = c->secret; values[7] = c->key; values[8] = c->verdict; values[9] = c->reasons;
            line_start(f); fputs("<tr class='alert'>", f);
            for (k = 0; k < 10; ++k) { fputs("<td>", f); escaped(f, values[k]); fputs("</td>", f); }
            fputs("</tr>", f);
        }
        line_start(f); fputs("</table>", f);
    } else {
        line_start(f); fputs("<div class='meta'>ありません。</div>", f);
    }
    if (r->unknown) { line_start(f); fprintf(f, "<div class='meta'>CSM を読み取れなかった交信 %d 件は、無線機ごとの集計に含めていません。</div>", r->unknown); }
    line_start(f); fputs("</body></html>", f);
    return fclose(f) ? -1 : 0;
}
