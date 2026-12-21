/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_OUTPUT_LOOP_H
#define T98_OUTPUT_LOOP_H
#include "live_writer.h"
#ifdef OUTPUT_LOOP_EXPORTS
#define OUTPUT_LOOP_API __declspec(dllexport)
#else
#define OUTPUT_LOOP_API __declspec(dllimport)
#endif
typedef struct {uint32_t kind,action;int32_t error;uint32_t reserved;uint64_t bytes;LiveWriteState state;double duration;} OutputEvent;
OUTPUT_LOOP_API unsigned library_audio_loop_event_size(void);
OUTPUT_LOOP_API void* library_audio_loop_create(const wchar_t*,int,double,unsigned long,unsigned long,
    unsigned long,int64_t,const LiveWriteState*);
OUTPUT_LOOP_API int library_audio_loop_submit(void*,const uint8_t*,uint64_t);
OUTPUT_LOOP_API int library_audio_loop_configure(void*,int,double,unsigned long,unsigned long);
OUTPUT_LOOP_API int library_audio_loop_next(void*,OutputEvent*);
OUTPUT_LOOP_API void library_audio_loop_ack(void*);
OUTPUT_LOOP_API void library_audio_loop_interrupt(void*);
OUTPUT_LOOP_API void library_audio_loop_stop(void*);
OUTPUT_LOOP_API void library_audio_loop_destroy(void*);
#endif
