/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_LIVE_WRITER_H
#define T98_LIVE_WRITER_H
#include <stdint.h>
#include <stddef.h>
#if defined(LIVE_WRITER_EXPORTS) || defined(OUTPUT_LOOP_EXPORTS)
#define LIVE_WRITER_API __declspec(dllexport)
#else
#define LIVE_WRITER_API __declspec(dllimport)
#endif
/* Borrow the already initialized sounddevice PortAudio DLL. No global
 * initialize/terminate or device enumeration; one serialized writer owns stream. */
LIVE_WRITER_API void* library_audio_writer_create(const wchar_t* path,int device,double latency,
    unsigned long flags,unsigned long blocksize,int* error);
LIVE_WRITER_API int library_audio_writer_write(void* writer,const uint8_t* data,uint64_t bytes);
LIVE_WRITER_API void library_audio_writer_destroy(void* writer);
typedef struct {
    uint64_t opens,reopens,writes,bytes,failures,underflows,streak;
} LiveWriteState;
LIVE_WRITER_API unsigned library_audio_write_state_size(void);
/* event 1=open,2=write failure,3=successful write (including underflow).
 * action bits: clear writing=1,publish=2,close=4,retry=8. Atomic on error. */
LIVE_WRITER_API int library_audio_write_transition(LiveWriteState*,int event,uint64_t bytes,
    int underflow,int64_t threshold,double now,double gain,uint32_t* action,double* until);
/* Manual-reset wake event for interruptible retry delays; no device callback. */
LIVE_WRITER_API void* library_audio_retry_create(void);
LIVE_WRITER_API void library_audio_retry_destroy(void*);
LIVE_WRITER_API int library_audio_retry_signal(void*);
LIVE_WRITER_API int library_audio_retry_reset(void*);
LIVE_WRITER_API int library_audio_retry_wait(void*,unsigned long milliseconds);
#endif
