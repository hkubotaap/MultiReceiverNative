/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* A small JSON reader (mini_json.c). */
#ifndef T98_MINI_JSON_H
#define T98_MINI_JSON_H
#include <stddef.h>

typedef enum { JSON_NULL, JSON_BOOL, JSON_NUMBER, JSON_STRING, JSON_ARRAY, JSON_OBJECT } JsonType;

typedef struct Json {
    JsonType type;
    char *key;            /* in an object */
    double number;        /* JSON_NUMBER, JSON_BOOL (1/0) */
    char *string;         /* JSON_STRING */
    struct Json *child;   /* JSON_ARRAY / JSON_OBJECT: the first element */
    struct Json *next;
    int count;
} Json;

Json *json_parse(const char *text, size_t size);
void json_free(Json *j);
const Json *json_get(const Json *object, const char *key);
double json_number(const Json *j, double fallback);
float *json_floats(const Json *j, int *count);
#endif
