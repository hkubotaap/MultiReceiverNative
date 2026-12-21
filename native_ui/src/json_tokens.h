/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef RECEIVER_JSON_TOKENS_H
#define RECEIVER_JSON_TOKENS_H
#include <stddef.h>
enum { JT_OBJECT,JT_ARRAY,JT_STRING,JT_INTEGER,JT_FLOAT,JT_TRUE,JT_FALSE,JT_NULL,JT_NAN,JT_INF,JT_NEGINF };
typedef struct {size_t start,end,next,children;int kind;} JsonToken;
typedef struct {const char* data;size_t length,at,count,capacity;JsonToken* tokens;int error;} JsonTokens;
/* 0=success,1=syntax/reference,2=allocation,3=depth/reference. Source remains
 * caller-owned. String spans exclude quotes and retain original escapes. */
int receiver_json_tokenize(JsonTokens*,const char*,size_t);
void receiver_json_tokens_free(JsonTokens*);
#endif
