/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* Python's float repr (and json.dumps' floats) in C, for the RF program's status texts.
 *
 * repr: the shortest digit string that reads back as the same double (the closest of that length: a correctly
 * rounded "%.*e" -- the UCRT's printf rounds correctly), written in exponent form when the decimal exponent is
 * below -4 or above 16 (CPython's format_float_short with 'r'), else as a decimal with at least ".0". json.dumps
 * writes inf / -inf / nan as Infinity / -Infinity / NaN. tests/test_py_float_native.py compares with Python. */
#include "py_float.h"

#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* the shortest round-trip digits (no dot) and the decimal point position: value = 0.d1d2... x 10^decpt */
static int shortest(double x, char *digits, int *decpt) {
    char text[40];
    int p, n = 0, exponent;
    for (p = 1; p <= 17; ++p) {
        snprintf(text, sizeof text, "%.*e", p - 1, x);
        if (strtod(text, NULL) == x) break;
    }
    {
        const char *c = text, *e = strchr(text, 'e');
        for (; c < e; ++c)
            if (*c >= '0' && *c <= '9') digits[n++] = *c;
        exponent = atoi(e + 1);
    }
    while (n > 1 && digits[n - 1] == '0') --n;   /* "%.*e" pads with zeros only past what was needed */
    digits[n] = 0;
    *decpt = exponent + 1;
    return n;
}

PF_EXPORT int pf_repr(double x, char *out, int size) {
    char digits[24], *o = out;
    int n, decpt, i;
    if (x != x) return snprintf(out, (size_t)size, "nan");
    if (isinf(x)) return snprintf(out, (size_t)size, x < 0 ? "-inf" : "inf");
    if (size < 32) return -1;
    if (x == 0) return snprintf(out, (size_t)size, signbit(x) ? "-0.0" : "0.0");
    if (x < 0) *o++ = '-', x = -x;
    n = shortest(x, digits, &decpt);
    if (decpt <= -4 || decpt > 16) {   /* d.ddde[+-]XX */
        *o++ = digits[0];
        if (n > 1) {
            *o++ = '.';
            for (i = 1; i < n; ++i) *o++ = digits[i];
        }
        o += snprintf(o, 8, "e%c%02d", decpt - 1 < 0 ? '-' : '+', abs(decpt - 1));
    } else if (decpt <= 0) {           /* 0.000ddd */
        *o++ = '0', *o++ = '.';
        for (i = 0; i < -decpt; ++i) *o++ = '0';
        for (i = 0; i < n; ++i) *o++ = digits[i];
    } else {                            /* ddd.ddd, ddd.0 */
        for (i = 0; i < decpt; ++i) *o++ = i < n ? digits[i] : '0';
        *o++ = '.';
        if (n > decpt)
            for (i = decpt; i < n; ++i) *o++ = digits[i];
        else
            *o++ = '0';
    }
    *o = 0;
    return (int)(o - out);
}

PF_EXPORT int pf_json(double x, char *out, int size) {
    if (x != x) return snprintf(out, (size_t)size, "NaN");
    if (isinf(x)) return snprintf(out, (size_t)size, x < 0 ? "-Infinity" : "Infinity");
    return pf_repr(x, out, size);
}

PF_EXPORT double pf_round(double x, int digits) {   /* round(x, digits): the double of the correctly rounded decimal */
    char text[64];
    if (!isfinite(x)) return x;
    snprintf(text, sizeof text, "%.*f", digits, x);
    return strtod(text, NULL);
}
