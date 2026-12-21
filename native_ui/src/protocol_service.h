/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
/* The protocol service's loop in C: std_t98_multi_protocol_service.ProtocolEngine without Python.
 *
 * pc_service_frame takes one frame packet as received (ipc/message_schema.FramePacket bytes) and
 * pc_service_tick runs after every poll, as ProtocolEngine.frame / .tick do. Voice bursts leave as
 * VoiceBurstPacket bytes through send_voice, status events as the JSON text StatusPacket carries
 * through publish. Times are time.time() seconds. tests/test_protocol_service.py feeds the same
 * packets to both and compares every byte that leaves. */
#ifndef T98_PROTOCOL_SERVICE_H
#define T98_PROTOCOL_SERVICE_H
#include <stddef.h>
#include <stdint.h>

#include "protocol_core.h"

/* 1 when a client took the packet (UdsSeqpacketServer.send), else 0 */
typedef int (*PcSendVoice)(const uint8_t* packet, size_t size, void* context);
/* StatusPublisher.publish(channel_id, payload_dict): the payload as json.dumps(..., separators=(",", ":")) */
typedef void (*PcPublish)(int channel_id, const char* json, size_t size, void* context);

typedef struct PcService PcService;

/* flywheel_log: FlywheelStats' log file (NULL: none) */
PC_EXPORT PcService* pc_service_new(PcSendVoice send_voice, PcPublish publish, void* context, double now,
                                    const char* flywheel_log);
PC_EXPORT void pc_service_free(PcService* service);
/* 1 when the console dashboard changed, 0 if not, -1 for a packet the service does not take
 * (not a frame packet of version 1, a size that does not match, not 192 symbols after the candidates) */
PC_EXPORT int pc_service_frame(PcService* service, const uint8_t* payload, size_t size, double now);
PC_EXPORT int pc_service_tick(PcService* service, double now);
#endif
