/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The receiver's loopback IPC transport in C (ipc/transport/_tcp.py): TCP on 127.0.0.1, each message behind a
 * 4-byte big-endian length. A one-client push server (UdsSeqpacketServer: a backlog of 8 MiB, then the client is
 * dropped), a client connect with retries, and the status publisher (StatusPublisher over try_send: a message
 * is dropped while a partial one is pending). Used by protocol_service.exe and rf_backend.exe. Windows. */
#ifndef T98_IPC_TCP_H
#define T98_IPC_TCP_H
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>
#include <stddef.h>
#include <stdint.h>

#define IPC_MAX_MESSAGE (64u * 1024 * 1024)
#define IPC_MAX_SEND_BACKLOG (8u * 1024 * 1024)

typedef struct {
    uint8_t* data;
    size_t size, capacity;
} Buffer;

typedef struct {
    SOCKET listener, client;
    Buffer pending;
} Server;

typedef struct {
    SOCKET socket;
    Buffer pending;    /* the rest of a message the socket took only partly */
    uint32_t sequence;
    int source;        /* STATUS_SOURCE_* of message_schema */
} Status;

int ipc_reserve(Buffer* b, size_t more);
int ipc_append_framed(Buffer* b, const uint8_t* payload, size_t size);
void ipc_consume(Buffer* b, size_t n);
int ipc_parse_endpoint(const char* text, struct sockaddr_in* address);
void ipc_nonblocking(SOCKET s);
SOCKET ipc_connect(const struct sockaddr_in* address, int retry_ms, int timeout_ms);
int ipc_server_open(Server* v, const struct sockaddr_in* address);
void ipc_server_drop(Server* v);
int ipc_server_flush(Server* v);
/* UdsSeqpacketServer.send: 1 when the client took it (context: a Server) */
int ipc_server_send(const uint8_t* payload, size_t size, void* context);
LONGLONG ipc_monotonic_ns(void);
int ipc_status_flush(Status* st);
/* StatusPublisher.publish (context: a Status) */
void ipc_status_publish(int channel_id, const char* json, size_t size, void* context);
#endif
