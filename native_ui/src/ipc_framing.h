/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_IPC_FRAMING_H
#define T98_IPC_FRAMING_H
#include <stdint.h>
#ifdef IPC_FRAMING_EXPORTS
#define IPC_API __declspec(dllexport)
#else
#define IPC_API __declspec(dllimport)
#endif
#ifdef __cplusplus
extern "C" {
#endif
IPC_API uint32_t ipc_framing_abi(void);
IPC_API void* ipc_framing_create(uint32_t limit);
IPC_API void ipc_framing_destroy(void*);
/* After copying outputs, commit compacts and releases oversized storage. */
IPC_API void ipc_framing_commit(void*);
IPC_API uint64_t ipc_framing_storage(void*);
/* Feed copies bytes; outputs borrow context buffers until next feed/destroy.
 * positions are offset/length uint64 pairs in wire, including zero messages.
 * 0 success,1 oversized prefix,2 allocation failure,3 invalid/poisoned.
 * Valid messages before an error are returned before that deferred error. */
IPC_API int ipc_framing_feed(void*,const uint8_t*,uint64_t,const uint8_t**,const uint64_t**,uint64_t*,uint64_t*);
#ifdef __cplusplus
}
#endif
#endif
