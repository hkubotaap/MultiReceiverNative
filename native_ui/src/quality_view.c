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
#include "quality_view.h"

#include <ctype.h>
#include <math.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#ifdef _WIN32
#include <windows.h>
#endif

#include "call_log.h"

/* --------------------------------------------------------------------------------------------- points */
typedef struct {
    double start;
    int has_level; double level;
    int has_crc; double crc;
    char label[128];
    int data;
    int has_rec; int64_t rec[8];   /* received lost loss_unknown voice fec_bad unknown fec_unknown max_gap_ms */
    int has_csm; char csm[96];
} QPoint;

typedef struct {
    char *path;
    uint64_t identity;
    size_t offset;
    QPoint *points;
    int count, cap;
} FileCache;

struct QualityLogC {
    FileCache *files;
    int count, cap;
};

QualityLogC *qv_new(void) { return (QualityLogC *)calloc(1, sizeof(QualityLogC)); }

void qv_free(QualityLogC *q) {
    int i;
    if (!q) return;
    for (i = 0; i < q->count; ++i) free(q->files[i].path), free(q->files[i].points);
    free(q->files);
    free(q);
}

static void add_point(FileCache *f, const QPoint *p) {
    if (f->count == f->cap) {
        f->cap = f->cap ? f->cap * 2 : 256;
        f->points = (QPoint *)realloc(f->points, (size_t)f->cap * sizeof(QPoint));
    }
    f->points[f->count++] = *p;
}

/* QualityLog._decoded_row */
static int decoded_row(char **f, int count) {
    if (count <= 4) return 0;
    if (f[4][0]) return 1;
    return f[6][0] != 0 || (count > 13 && strcmp(f[13], "") && strcmp(f[13], "0"));
}

#ifdef _WIN32
static int stat_file(const char *path, uint64_t *size, uint64_t *identity) {
    wchar_t wide[1024];
    HANDLE h;
    BY_HANDLE_FILE_INFORMATION info;
    MultiByteToWideChar(CP_UTF8, 0, path, -1, wide, 1024);
    h = CreateFileW(wide, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, NULL, OPEN_EXISTING, 0, NULL);
    if (h == INVALID_HANDLE_VALUE) return 0;
    if (!GetFileInformationByHandle(h, &info)) { CloseHandle(h); return 0; }
    *size = ((uint64_t)info.nFileSizeHigh << 32) | info.nFileSizeLow;
    *identity = ((uint64_t)info.nFileIndexHigh << 32) | info.nFileIndexLow;
    CloseHandle(h);
    return 1;
}
static FILE *open_at(const char *path) {
    wchar_t wide[1024];
    MultiByteToWideChar(CP_UTF8, 0, path, -1, wide, 1024);
    return _wfopen(wide, L"rb");
}
#endif

static FileCache *file_for(QualityLogC *q, const char *path) {
    int i;
    for (i = 0; i < q->count; ++i)
        if (!strcmp(q->files[i].path, path)) return &q->files[i];
    if (q->count == q->cap) {
        q->cap = q->cap ? q->cap * 2 : 16;
        q->files = (FileCache *)realloc(q->files, (size_t)q->cap * sizeof(FileCache));
    }
    memset(&q->files[q->count], 0, sizeof(FileCache));
    q->files[q->count].path = _strdup(path);
    return &q->files[q->count++];
}

/* QualityLog._calls: read what was appended since the last read, only complete lines */
static FileCache *calls_of(QualityLogC *q, const char *path) {
    uint64_t size = 0, identity = 0;
    FileCache *f;
    char *chunk;
    size_t want, end, got;
    FILE *file;
    ClLog *log;
    char *fields[24];
    int count;
    f = file_for(q, path);
    if (!stat_file(path, &size, &identity)) {   /* deleted: a new file of that name starts over */
        f->offset = 0;
        f->count = 0;
        f->identity = 0;
        return f;
    }
    if (size < f->offset || f->identity != identity) {
        f->offset = 0;
        f->count = 0;
    }
    f->identity = identity;
    if (size <= f->offset) return f;
    file = open_at(path);
    if (!file) return f;
    want = (size_t)(size - f->offset);
    chunk = (char *)malloc(want + 1);
    fseek(file, (long)f->offset, SEEK_SET);
    got = fread(chunk, 1, want, file);
    fclose(file);
    for (end = got; end > 0 && chunk[end - 1] != '\n'; --end) {}
    {
        const char *text = chunk;
        size_t length = end;
        ClCall call;
        if (f->offset == 0 && length >= 3 && !memcmp(chunk, "\xEF\xBB\xBF", 3)) text += 3, length -= 3;
        log = cl_open_buffer(text, length);
        while (log && (count = cl_next_row(log, fields)) != 0) {
            if (!decoded_row(fields, count)) continue;
            if (!cl_from_row((const char *const *)fields, count, &call)) continue;
            {
                QPoint p;
                int i;
                memset(&p, 0, sizeof p);
                p.start = call.started;
                p.has_level = call.level_count != 0;
                p.level = p.has_level ? call.level_sum / call.level_count : 0;
                p.has_crc = call.crc_count != 0;
                p.crc = p.has_crc ? call.crc_sum / call.crc_count : 0;
                snprintf(p.label, sizeof p.label, "%s", call.label);
                p.data = call.data;
                p.has_rec = call.has_reception;
                for (i = 0; i < 8; ++i) p.rec[i] = call.reception[i];
                p.has_csm = call.has_csm;
                snprintf(p.csm, sizeof p.csm, "%s", call.csm);
                add_point(f, &p);
            }
        }
        cl_close(log);
    }
    f->offset += end;
    free(chunk);
    return f;
}

/* ------------------------------------------------------------------------------------------ metrics */
enum { M_LOSS, M_FEC, M_VALID, M_CRC };

static int quality_percent(const int64_t *c, double *out) {   /* reception_quality.quality_percent on received.. fec_unknown */
    const int64_t expected = c[3] + c[5] + c[1] * 4;
    if (c[2] || c[6] || !expected) return 0;
    *out = 100.0 * (double)(c[3] - c[4]) / (double)expected;
    return 1;
}

static int point_metric(const QPoint *p, int metric, double *out) {
    const int64_t *q = p->rec;
    if (metric == M_CRC) { if (!p->has_crc) return 0; *out = p->crc; return 1; }
    if (!p->has_rec) return 0;
    if (metric == M_LOSS) {
        if (!(q[0] && !q[2])) return 0;
        *out = 100.0 * (double)q[1] / (double)(q[0] + q[1]);
        return 1;
    }
    if (metric == M_FEC) {
        if (!(q[3] && !q[6])) return 0;
        *out = 100.0 * (double)q[4] / (double)q[3];
        return 1;
    }
    return quality_percent(q, out);
}

/* numpy's pairwise sum of float64 (the mean of a list goes through it) */
static double pairwise(const double *a, int n) {
    int i;
    if (n < 8) {
        double r = 0.0;
        for (i = 0; i < n; ++i) r += a[i];
        return r;
    } else if (n <= 128) {
        double r[8], res;
        for (i = 0; i < 8; ++i) r[i] = a[i];
        for (i = 8; i < n - (n % 8); i += 8) {
            r[0] += a[i + 0]; r[1] += a[i + 1]; r[2] += a[i + 2]; r[3] += a[i + 3];
            r[4] += a[i + 4]; r[5] += a[i + 5]; r[6] += a[i + 6]; r[7] += a[i + 7];
        }
        res = ((r[0] + r[1]) + (r[2] + r[3])) + ((r[4] + r[5]) + (r[6] + r[7]));
        for (; i < n; ++i) res += a[i];
        return res;
    } else {
        int n2 = n / 2;
        n2 -= n2 % 8;
        return pairwise(a, n2) + pairwise(a + n2, n - n2);
    }
}

static int cmp_double(const void *a, const void *b) { return (*(const double *)a > *(const double *)b) - (*(const double *)a < *(const double *)b); }

/* numpy.percentile(values, q) with the default linear method */
static double percentile(double *values, int n, double q) {
    double virtual_index, gamma, previous, next, diff, result;
    int low;
    qsort(values, (size_t)n, sizeof *values, cmp_double);
    virtual_index = (double)(n - 1) * (q / 100.0);
    low = (int)floor(virtual_index);
    gamma = virtual_index - low;
    previous = values[low];
    next = values[low + 1 < n ? low + 1 : low];
    diff = next - previous;
    result = previous + diff * gamma;
    if (gamma >= 0.5) result = next - diff * (1 - gamma);
    return result;
}

/* ------------------------------------------------------------------------------------------ stations */
typedef struct { char key[128]; QPoint *points; int count, cap; } Station;
typedef struct { Station *items; int count, cap; int *table; int table_size; } Stations;

static unsigned hash_text(const char *s) {
    unsigned h = 2166136261u;
    for (; *s; ++s) h = (h ^ (unsigned char)*s) * 16777619u;
    return h;
}

static void stations_init(Stations *s) { memset(s, 0, sizeof *s); s->table_size = 4096; s->table = (int *)malloc(sizeof(int) * 4096); memset(s->table, 0xFF, sizeof(int) * 4096); }

static Station *station_for(Stations *s, const char *key) {
    unsigned at = hash_text(key) & (unsigned)(s->table_size - 1);
    while (s->table[at] >= 0) {
        if (!strcmp(s->items[s->table[at]].key, key)) return &s->items[s->table[at]];
        at = (at + 1) & (unsigned)(s->table_size - 1);
    }
    if (s->count * 2 >= s->table_size) {   /* grow the table */
        int *old = s->table, old_size = s->table_size, i;
        s->table_size *= 2;
        s->table = (int *)malloc(sizeof(int) * (size_t)s->table_size);
        memset(s->table, 0xFF, sizeof(int) * (size_t)s->table_size);
        for (i = 0; i < s->count; ++i) {
            unsigned h = hash_text(s->items[i].key) & (unsigned)(s->table_size - 1);
            while (s->table[h] >= 0) h = (h + 1) & (unsigned)(s->table_size - 1);
            s->table[h] = i;
        }
        free(old);
        (void)old_size;
        at = hash_text(key) & (unsigned)(s->table_size - 1);
        while (s->table[at] >= 0) at = (at + 1) & (unsigned)(s->table_size - 1);
    }
    if (s->count == s->cap) {
        s->cap = s->cap ? s->cap * 2 : 64;
        s->items = (Station *)realloc(s->items, (size_t)s->cap * sizeof(Station));
    }
    memset(&s->items[s->count], 0, sizeof(Station));
    snprintf(s->items[s->count].key, sizeof s->items[0].key, "%s", key);
    s->table[at] = s->count;
    return &s->items[s->count++];
}

static void stations_free(Stations *s) {
    int i;
    for (i = 0; i < s->count; ++i) free(s->items[i].points);
    free(s->items);
    free(s->table);
}

static int cmp_point(const void *a, const void *b) {
    const QPoint *x = (const QPoint *)a, *y = (const QPoint *)b;
    int k, c;
    if (x->start != y->start) return x->start < y->start ? -1 : 1;
    if (x->has_level != y->has_level) return x->has_level - y->has_level;
    if (x->level != y->level) return x->level < y->level ? -1 : 1;
    if (x->has_crc != y->has_crc) return x->has_crc - y->has_crc;
    if (x->crc != y->crc) return x->crc < y->crc ? -1 : 1;
    if ((c = strcmp(x->label, y->label)) != 0) return c;
    if (x->data != y->data) return x->data - y->data;
    if (x->has_rec != y->has_rec) return x->has_rec - y->has_rec;
    for (k = 0; k < 8; ++k)
        if (x->rec[k] != y->rec[k]) return x->rec[k] < y->rec[k] ? -1 : 1;
    if (x->has_csm != y->has_csm) return x->has_csm - y->has_csm;
    return strcmp(x->csm, y->csm);
}

static int same_point(const QPoint *a, const QPoint *b) {
    return a->start == b->start && a->has_level == b->has_level && a->level == b->level && a->has_crc == b->has_crc &&
           a->crc == b->crc && !strcmp(a->label, b->label) && a->data == b->data && a->has_rec == b->has_rec &&
           !memcmp(a->rec, b->rec, sizeof a->rec) && a->has_csm == b->has_csm && !strcmp(a->csm, b->csm);
}

/* QualityLog._grouped */
static void grouped(QualityLogC *q, const char *log_dir, double since, double until, int by_channel, Stations *out) {
    double day = since - fmod(since, 86400.0) - 86400.0;
    stations_init(out);
    for (; day <= until + 86400.0; day += 86400.0) {
        char path[1100], name[40];
        time_t moment = (time_t)floor(day);
        struct tm local;
        FileCache *f;
        int i;
        if (localtime_s(&local, &moment)) continue;
        strftime(name, sizeof name, "usage_%Y-%m-%d.csv", &local);
        snprintf(path, sizeof path, "%s\\%s", log_dir, name);
        f = calls_of(q, path);
        for (i = 0; i < f->count; ++i) {
            const QPoint *p = &f->points[i];
            const char *key = by_channel ? p->label : (p->has_csm ? p->csm : "");
            Station *s;
            if (!key[0] || !(since <= p->start && p->start <= until)) continue;
            s = station_for(out, key);
            if (s->count == s->cap) {
                s->cap = s->cap ? s->cap * 2 : 16;
                s->points = (QPoint *)realloc(s->points, (size_t)s->cap * sizeof(QPoint));
            }
            s->points[s->count++] = *p;
        }
    }
    {
        int i;
        for (i = 0; i < out->count; ++i) {   /* sorted(set(points), key=start) */
            Station *s = &out->items[i];
            int k, n = 0;
            qsort(s->points, (size_t)s->count, sizeof(QPoint), cmp_point);
            for (k = 0; k < s->count; ++k)
                if (!n || !same_point(&s->points[n - 1], &s->points[k])) s->points[n++] = s->points[k];
            s->count = n;
        }
    }
}

/* StationQuality properties */
typedef struct {
    int calls; double last;
    int has_level; double level;
    int has_crc; double crc;
    int has_loss; double loss;
    int has_fec; double fec;
    int has_valid; double valid;
    int has_gap; int64_t gap;
    int measured;
    int no_csm_points;
} Summary;

static void summarize(const Station *s, Summary *r) {
    double *values = (double *)malloc(sizeof(double) * (size_t)(s->count ? s->count : 1));
    int i, n;
    int64_t t_loss[7] = {0}, t_fec[7] = {0}, t_valid[7] = {0};
    int loss_n = 0, fec_n = 0, valid_n = 0;
    double metric;
    memset(r, 0, sizeof *r);
    r->calls = s->count;
    for (i = 0, n = 0; i < s->count; ++i)
        if (s->points[i].has_level) values[n++] = s->points[i].level;
    if (n) r->has_level = 1, r->level = pairwise(values, n) / n;
    for (i = 0, n = 0; i < s->count; ++i)
        if (s->points[i].has_crc) values[n++] = s->points[i].crc;
    if (n) r->has_crc = 1, r->crc = pairwise(values, n) / n;
    for (i = 0; i < s->count; ++i) {
        const QPoint *p = &s->points[i];
        int k;
        if (i == 0 || p->start > r->last) r->last = p->start;
        if (point_metric(p, M_LOSS, &metric)) {
            ++r->measured;
            ++loss_n;
            for (k = 0; k < 7; ++k) t_loss[k] += p->rec[k];
            if (!r->has_gap || p->rec[7] > r->gap) r->has_gap = 1, r->gap = p->rec[7];
        }
        if (point_metric(p, M_FEC, &metric)) { ++fec_n; for (k = 0; k < 7; ++k) t_fec[k] += p->rec[k]; }
        if (point_metric(p, M_VALID, &metric)) { ++valid_n; for (k = 0; k < 7; ++k) t_valid[k] += p->rec[k]; }
        if (!p->has_csm) ++r->no_csm_points;
    }
    if (loss_n) r->has_loss = 1, r->loss = 100.0 * (double)t_loss[1] / (double)(t_loss[0] + t_loss[1]);
    if (fec_n) r->has_fec = 1, r->fec = 100.0 * (double)t_fec[4] / (double)t_fec[3];
    if (valid_n) r->has_valid = quality_percent(t_valid, &r->valid);
    free(values);
}

/* ---------------------------------------------------------------------------------------- JSON output */
typedef struct { char *text; size_t length, cap; } Out;

static void out_raw(Out *o, const char *s, size_t n) {
    if (o->length + n + 1 > o->cap) {
        o->cap = (o->length + n + 1) * 2 + 1024;
        o->text = (char *)realloc(o->text, o->cap);
    }
    memcpy(o->text + o->length, s, n);
    o->length += n;
    o->text[o->length] = 0;
}

static void out_printf(Out *o, const char *format, ...) {
    char buffer[512];
    va_list args;
    int n;
    va_start(args, format);
    n = vsnprintf(buffer, sizeof buffer, format, args);
    va_end(args);
    if (n > 0) out_raw(o, buffer, (size_t)(n < (int)sizeof buffer ? n : (int)sizeof buffer - 1));
}

static void out_string(Out *o, const char *s) {   /* a JSON string (UTF-8 passes through) */
    out_raw(o, "\"", 1);
    for (; *s; ++s) {
        const unsigned char c = (unsigned char)*s;
        if (c == '"' || c == '\\') { char e[2] = {'\\', (char)c}; out_raw(o, e, 2); }
        else if (c < 0x20) out_printf(o, "\\u%04x", c);
        else out_raw(o, s, 1);
    }
    out_raw(o, "\"", 1);
}

static void out_rounded(Out *o, int has, double value, int digits) {
    if (!has) out_raw(o, "null", 4);
    else out_printf(o, "%.*f", digits, value);
}

/* ------------------------------------------------------------------------------------------- the view */
static const char *metric_label(int metric) {
    return metric == M_LOSS ? "欠落率" : metric == M_FEC ? "音声FEC信頼不可率" : metric == M_VALID ? "音声有効率" : "SACCH CRC参考";
}

static const char *alias_of(const char *const *pairs, int count, const char *csm) {
    int i;
    for (i = 0; i < count; ++i)
        if (!strcmp(pairs[2 * i], csm)) return pairs[2 * i + 1];
    return "";
}

static void lower_copy(const char *s, char *out, size_t size) {
    size_t i = 0;
    for (; s[i] && i + 1 < size; ++i) out[i] = (char)tolower((unsigned char)s[i]);
    out[i] = 0;
}

static int contains(const char *text, const char *term) { return strstr(text, term) != NULL; }

/* usage_views.station_matches */
static int station_matches(const Station *s, const Summary *sum, const char *const *terms, int term_count, int min_calls,
                           int measured_only, int by_channel, const char *const *aliases, int alias_count) {
    char texts[64][192], labels[256][256];
    int text_count = 0, label_count = 0, i, k, t;
    if (sum->calls < min_calls) return 0;
    if (measured_only && !(sum->measured || sum->has_level || sum->has_crc)) return 0;
    if (!term_count) return 1;
    if (by_channel) {
        char seen[64][96];
        int seen_count = 0;
        for (i = 0; i < s->count; ++i) {
            const QPoint *p = &s->points[i];
            int dup = 0;
            if (!p->has_csm || !p->csm[0]) continue;
            for (k = 0; k < seen_count; ++k) if (!strcmp(seen[k], p->csm)) dup = 1;
            if (dup || seen_count >= 32) continue;
            snprintf(seen[seen_count++], 96, "%s", p->csm);
        }
        for (k = 0; k < seen_count; ++k) {
            lower_copy(seen[k], texts[text_count++], sizeof texts[0]);
            lower_copy(alias_of(aliases, alias_count, seen[k]), texts[text_count++], sizeof texts[0]);
        }
    } else {
        lower_copy(s->key, texts[text_count++], sizeof texts[0]);
        lower_copy(alias_of(aliases, alias_count, s->key), texts[text_count++], sizeof texts[0]);
    }
    for (i = 0; i < s->count && label_count < 120; ++i) {
        char label[256], squeezed[256];
        size_t a = 0, b = 0;
        int dup = 0;
        lower_copy(s->points[i].label, label, sizeof label);
        for (k = 0; k < label_count; ++k) if (!strcmp(labels[k], label)) dup = 1;
        if (dup) continue;
        snprintf(labels[label_count++], 256, "%s", label);
        for (a = 0; label[a]; ++a)
            if (label[a] != ' ') squeezed[b++] = label[a];
        squeezed[b] = 0;
        dup = 0;
        for (k = 0; k < label_count; ++k) if (!strcmp(labels[k], squeezed)) dup = 1;
        if (!dup && label_count < 128) snprintf(labels[label_count++], 256, "%s", squeezed);
    }
    for (t = 0; t < term_count; ++t) {
        for (i = 0; i < text_count; ++i) if (contains(texts[i], terms[t])) return 1;
        for (i = 0; i < label_count; ++i) if (contains(labels[i], terms[t])) return 1;
    }
    return 0;
}

static int cmp_last_desc(const void *a, const void *b);
typedef struct { int index; double last; } Ordered;
static int cmp_last_desc(const void *a, const void *b) {
    const Ordered *x = (const Ordered *)a, *y = (const Ordered *)b;
    if (x->last != y->last) return x->last > y->last ? -1 : 1;
    return x->index - y->index;   /* a stable sort: the order the stations were created in */
}

static double first_call(const Station *s, int metric, int measured_only, int *found) {
    double best = 0, any = 0, metric_value;
    int has_measured = 0, has_any = 0, i;
    for (i = 0; i < s->count; ++i) {
        const QPoint *p = &s->points[i];
        if (p->has_level || point_metric(p, metric, &metric_value)) {
            if (!has_measured || p->start < best) best = p->start;
            has_measured = 1;
        }
        if (!has_any || p->start < any) any = p->start;
        has_any = 1;
    }
    if (has_measured) return *found = 1, best;
    if (measured_only || !has_any) return *found = 0, 0;
    return *found = 1, any;
}

static double level_top(const Station *s) {
    double top = 0;
    int i, any = 0;
    for (i = 0; i < s->count; ++i)
        if (s->points[i].has_level && (!any || s->points[i].level > top)) top = s->points[i].level, any = 1;
    return fmax(40.0, (any ? top : 0) + 5);
}

char *qv_view(QualityLogC *q, const char *log_dir, double now, int days, int by_channel, const char *metric_name,
              const char *const *terms, int term_count, int min_calls, int measured_only, int shared_axis, int shared_level,
              const char *selected_in, const char *const *aliases, int alias_count) {
    const int metric = !strcmp(metric_name, "loss") ? M_LOSS : !strcmp(metric_name, "fec") ? M_FEC : !strcmp(metric_name, "valid") ? M_VALID : M_CRC;
    Stations stations;
    Summary *sums;
    Ordered *order;
    int *shown, shown_count = 0, i, n;
    char selected[128] = "";
    int has_selected = 0;
    double since = now - days * 86400.0, until = now;
    Out o = {0};
    grouped(q, log_dir, now - days * 86400.0, now, by_channel, &stations);
    n = stations.count;
    sums = (Summary *)calloc((size_t)(n ? n : 1), sizeof(Summary));
    order = (Ordered *)calloc((size_t)(n ? n : 1), sizeof(Ordered));
    shown = (int *)calloc((size_t)(n ? n : 1), sizeof(int));
    for (i = 0; i < n; ++i) {
        summarize(&stations.items[i], &sums[i]);
        order[i].index = i;
        order[i].last = sums[i].calls ? sums[i].last : 0;
    }
    qsort(order, (size_t)n, sizeof(Ordered), cmp_last_desc);
    for (i = 0; i < n; ++i) {
        const int at = order[i].index;
        if (station_matches(&stations.items[at], &sums[at], terms, term_count, min_calls, measured_only, by_channel, aliases, alias_count))
            shown[shown_count++] = at;
    }
    /* default_selection */
    if (selected_in && selected_in[0]) {
        for (i = 0; i < shown_count; ++i)
            if (!strcmp(stations.items[shown[i]].key, selected_in)) { snprintf(selected, sizeof selected, "%s", selected_in); has_selected = 1; }
    }
    if (!has_selected && shown_count) {
        int any_measured = 0, best = -1;
        for (i = 0; i < shown_count; ++i) {
            const Summary *s = &sums[shown[i]];
            if (s->measured || s->has_level || s->has_crc) any_measured = 1;
        }
        for (i = 0; i < shown_count; ++i) {
            const Summary *s = &sums[shown[i]];
            if (any_measured && !(s->measured || s->has_level || s->has_crc)) continue;
            if (best < 0 || sums[shown[i]].last > sums[best].last) best = shown[i];
        }
        if (best >= 0) { snprintf(selected, sizeof selected, "%s", stations.items[best].key); has_selected = 1; }
    }
    /* rows */
    out_raw(&o, "{\"rows\": [", 10);
    for (i = 0; i < shown_count; ++i) {
        const Station *s = &stations.items[shown[i]];
        const Summary *m = &sums[shown[i]];
        char stamp[32] = "";
        time_t moment = (time_t)floor(m->last);
        struct tm local;
        if (m->calls && !localtime_s(&local, &moment)) strftime(stamp, sizeof stamp, "%m/%d %H:%M", &local);
        out_raw(&o, i ? ", [" : "[", i ? 3 : 1);
        out_string(&o, s->key);
        out_raw(&o, ", ", 2);
        if (by_channel) out_printf(&o, "%d", m->no_csm_points);
        else out_string(&o, alias_of(aliases, alias_count, s->key));
        out_printf(&o, ", %d, ", m->calls);
        out_rounded(&o, m->has_level, m->level, 1);
        out_raw(&o, ", ", 2);
        out_rounded(&o, m->has_loss, m->loss, 1);
        out_raw(&o, ", ", 2);
        if (m->has_gap) out_printf(&o, "%lld", (long long)m->gap); else out_raw(&o, "null", 4);
        out_raw(&o, ", ", 2);
        out_rounded(&o, m->has_fec, m->fec, 1);
        out_raw(&o, ", ", 2);
        out_rounded(&o, m->has_valid, m->valid, 1);
        out_printf(&o, ", %d, ", m->measured);
        out_rounded(&o, m->has_crc, m->crc, 0);
        out_raw(&o, ", ", 2);
        out_string(&o, stamp);
        out_printf(&o, ", %.17g]", m->calls ? m->last : 0.0);
    }
    out_printf(&o, "], \"total\": %d, \"selected\": ", n);
    if (has_selected) out_string(&o, selected); else out_raw(&o, "null", 4);
    out_raw(&o, ", \"chart\": ", 11);
    {
        int at = -1;
        if (has_selected)
            for (i = 0; i < n; ++i) if (!strcmp(stations.items[i].key, selected)) at = i;
        if (at < 0) {
            out_printf(&o, "{\"title\": \"\", \"since\": %.17g, \"until\": %.17g, \"top\": 40.0, \"points\": []}", since, until);
        } else {
            const Station *s = &stations.items[at];
            const Summary *m = &sums[at];
            const char *alias = alias_of(aliases, alias_count, selected);
            char title[1024], part[256];
            double value = 0, top, first = 0, top_shared = 0, s_since = since, s_until = until;
            int has_value = 0, has_first = 0, has_top = 0, k;
            has_value = metric == M_LOSS ? m->has_loss : metric == M_FEC ? m->has_fec : metric == M_VALID ? m->has_valid : m->has_crc;
            value = metric == M_LOSS ? m->loss : metric == M_FEC ? m->fec : metric == M_VALID ? m->valid : m->crc;
            if (by_channel) snprintf(title, sizeof title, "%s · %d交信（CSM不明 %d）· ", selected, m->calls, m->no_csm_points);
            else if (alias[0]) snprintf(title, sizeof title, "CSM %s（%s） · %d交信 · ", selected, alias, m->calls);
            else snprintf(title, sizeof title, "CSM %s · %d交信 · ", selected, m->calls);
            strncat(title, "平均レベル ", sizeof title - strlen(title) - 1);
            if (m->has_level) { snprintf(part, sizeof part, "%.1f dB", m->level); strncat(title, part, sizeof title - strlen(title) - 1); }
            else strncat(title, "—", sizeof title - strlen(title) - 1);
            snprintf(part, sizeof part, " · %s ", metric_label(metric));
            strncat(title, part, sizeof title - strlen(title) - 1);
            if (has_value) { snprintf(part, sizeof part, "%.1f%%", value); strncat(title, part, sizeof title - strlen(title) - 1); }
            else strncat(title, "—", sizeof title - strlen(title) - 1);
            if (shared_level) {   /* shared_level_top: 5 dB above the 99th percentile of every shown station's levels */
                int total = 0, w;
                double *all;
                for (i = 0; i < shown_count; ++i) total += stations.items[shown[i]].count;
                all = (double *)malloc(sizeof(double) * (size_t)(total ? total : 1));
                for (i = 0, w = 0; i < shown_count; ++i)
                    for (k = 0; k < stations.items[shown[i]].count; ++k)
                        if (stations.items[shown[i]].points[k].has_level) all[w++] = stations.items[shown[i]].points[k].level;
                if (w) { has_top = 1; top_shared = fmax(40.0, percentile(all, w, 99.0) + 5); }
                free(all);
            }
            if (shared_axis) {
                int pass;
                for (pass = 0; pass < 2 && !has_first; ++pass) {
                    for (i = 0; i < shown_count; ++i) {
                        int found;
                        const double f = first_call(&stations.items[shown[i]], metric, pass == 0, &found);
                        if (found && (!has_first || f < first)) first = f, has_first = 1;
                    }
                }
            }
            top = has_top ? top_shared : level_top(s);
            if (!has_first) { int found; first = first_call(s, metric, 0, &found); has_first = found; }
            if (has_first) s_since = fmax(since, first - fmax(60.0, (until - first) * 0.05));
            s_until = fmax(until, s_since + 1);
            out_raw(&o, "{\"title\": ", 10);
            out_string(&o, title);
            out_printf(&o, ", \"since\": %.17g, \"until\": %.17g, \"top\": %.17g, \"points\": [", s_since, s_until, top);
            for (i = 0; i < s->count; ++i) {
                const QPoint *p = &s->points[i];
                double metric_value = 0;
                const int has_metric = point_metric(p, metric, &metric_value);
                out_raw(&o, i ? ", [" : "[", i ? 3 : 1);
                out_printf(&o, "%.17g, ", p->start);
                out_rounded(&o, p->has_level, p->level, 1);
                out_raw(&o, ", ", 2);
                out_rounded(&o, has_metric, metric_value, 1);
                out_raw(&o, p->has_csm ? ", false]" : ", true]", p->has_csm ? 8 : 7);
            }
            out_raw(&o, "]}", 2);
        }
    }
    out_raw(&o, "}", 1);
    free(sums);
    free(order);
    free(shown);
    stations_free(&stations);
    return o.text;
}

void qv_free_text(char *text) { free(text); }
