/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#ifndef T98_LISTENING_DSP_H
#define T98_LISTENING_DSP_H
#include <stdint.h>
#ifdef LISTENING_DSP_EXPORTS
#define LISTENING_DSP_API __declspec(dllexport)
#else
#define LISTENING_DSP_API __declspec(dllimport)
#endif
#ifdef __cplusplus
extern "C" {
#endif
/* ABI 1, caller-owned buffers, no shared state or allocations. Counts are mono
 * samples. Return 0 on success, -1 for invalid arguments before processing.
 * AGC state[11]: target, peak_limit, gain, started, silence_floor, relative_floor,
 * level_power, speech_seconds, weak_tau, max_gain, min_gain.
 * curves[4*frame]: exp(-time/tau), tau=.08,.18,.30,.001, in that order.
 * stages[7*count]: b0,b1,b2,a1,a2,z1,z2; at most five biquads.
 * compressor[5]: ratio, level, gain, attack, release; block=0 bypasses it.
 * Noise state[2691]: history[1024], tail[128], noise/power/gain[513] each.
 * window[1024], taper[129], twiddles[1024] (cos[512], sin[512]); init is 0/1.
 * Codec state and source recordings are never changed.
 */
LISTENING_DSP_API uint32_t listening_dsp_abi(void);
LISTENING_DSP_API int listening_dsp_agc(double* state,uint32_t rate,uint32_t frame,
    const double* curves,const int16_t* input,uint64_t samples,int16_t* output);
LISTENING_DSP_API int listening_dsp_chain(double* stages,uint32_t count,double* compressor,
    uint32_t block,double gain,double* samples,uint64_t length,int16_t* output);
LISTENING_DSP_API int listening_dsp_noise(uint32_t rate,double alpha,double floor,
    double* state,uint32_t* initialized,const double* window,const double* taper,
    const double* twiddles,const double* samples,uint64_t length,double* output);
/* Live 8 kHz speech AGC: state[3]=gain,envelope,fast_samples_left;
 * params[7]=target,max_gain,floor,envelope_alpha,attack,release,fast.
 * hold is one byte per 160 samples; absent trailing entries mean false. */
LISTENING_DSP_API int listening_dsp_speech(double* state,const double* params,
    const int16_t* input,uint64_t length,const uint8_t* hold,uint64_t holds,int16_t* output);
/* Reception state[3]=low,gain,target. Parameters[8]=minimum,percent (NaN if
 * unknown),received,listening,hysteresis,mute_depth,top_db,bottom_db. */
LISTENING_DSP_API int listening_dsp_quality_target(double* state,const double* parameters);
LISTENING_DSP_API int listening_dsp_quality_gain(double* state,const double* input,
    uint64_t length,uint32_t ramp_samples,int16_t* output);
/* Interpolation: phases is factor*taps, or NULL for linear; history is taps-1
 * oldest-first values (HQ only). previous is the integer last input sample. */
LISTENING_DSP_API int listening_dsp_upsample(const double* input,uint64_t length,uint32_t factor,
    const double* phases,uint32_t taps,double* history,int32_t* previous,int16_t* output);
/* Pitch filler state[4]=lost,position,periods,period; history ends with the most
 * recent speech. Output is double, preserving cross-fade before PCM conversion. */
LISTENING_DSP_API int listening_dsp_pitch_fill(const double* history,uint32_t history_size,
    uint64_t* state,uint64_t count,int advance,double* output);
/* Append resumed speech to a 580-sample history, cross-fading up to 40
 * samples from the existing filler. Separate caller-owned input/output/history. */
LISTENING_DSP_API int listening_dsp_pitch_push(const double* history,uint32_t size,
    const uint64_t* state,const double* input,uint64_t count,double* output,
    double* next_history,uint32_t* next_size);
/* Simple concealment: six caller-computed .8**run gains preserve libm rounding.
 * Increment run only for emitted fading blocks; the rest is silence. */
LISTENING_DSP_API int listening_dsp_decay(const int16_t* previous,const double* gains,
    uint64_t blocks,int enabled,int64_t* run,int16_t* output);
/* RICH voice/data policy. result[6]=parity,mask0,mask2,data_run,in_data,reserved. */
LISTENING_DSP_API int listening_dsp_voice_policy(int mode,int parity,int rich,
    int64_t data_run,int in_data,int64_t* result);
/* Packet gate input bits: listening, noise, in_data, voice, mismatch,
 * quality_low. Result[2]: flags(squelch,mute,reset,skip), reason index 0..7.
 * secret: -1 unknown, 0 plaintext, 1 secret. No codec or key ownership. */
LISTENING_DSP_API int listening_dsp_packet_gate(int secret,int key,double target,
    double gain,uint32_t flags,uint32_t* result);
LISTENING_DSP_API int listening_dsp_pending_loss(int64_t missed,int64_t prefed,
    int64_t maximum,int64_t* result);
/* Per-block action: flags mute,squelch,crc_conceal,pitch,last_good,error_hold.
 * action: 0 normal,1 repeat,2 unavailable. result: operation,hold,new_run.
 * operations: mute,feed_only,good,repeat,pitch,decay,silence. */
LISTENING_DSP_API int listening_dsp_block_policy(uint32_t flags,int action,
    int64_t run,int64_t* result);
/* int16 block statistics; integer square sums are exact in double at 160 samples. */
LISTENING_DSP_API int listening_dsp_voice_statistics(const int16_t* pcm,double* result);
/* rows are interleaved RMS/ZCR pairs, oldest first; no history mutation. */
LISTENING_DSP_API int listening_dsp_key_quality(const double* rows,uint32_t count,
    int plaintext,int listening,int previous,int32_t* mismatch);
/* Packet preparation combines identity/key transition and RICH state.
 * state[4]=secret(-1/0/1),data_run,in_data,key_mismatch.
 * flags: listening,key_changed,key_present,crc,parity,trusted_type,call_secret,rich.
 * output[4]=parity,first_voice,second_voice,reset_analysis. Atomic on failure. */
LISTENING_DSP_API int listening_dsp_receive_prepare(int64_t* state,int mode,
    uint32_t flags,int32_t* output);
/* Live mixer preserves float32 multiply/add/divide/gain rounding per stage.
 * lengths/capacity are int16 samples; channels are processed in caller order. */
LISTENING_DSP_API int listening_dsp_mix(const int16_t* const* inputs,const uint64_t* lengths,
    const float* weights,uint32_t channels,float gain,float* scratch,int16_t* output,uint64_t capacity);
typedef struct {int64_t id;double last;uint32_t kind;uint32_t reserved;} ListeningOutputSlot;
/* Caller-owned slots: kind 1 admitted, 2 refused. Expire, refresh and admit in
 * candidate order; priority channels use no ordinary slot. capacity>=count+candidates. */
LISTENING_DSP_API int listening_dsp_output_limit(ListeningOutputSlot* slots,uint32_t* count,
    uint32_t capacity,const int64_t* candidates,uint32_t candidates_count,
    const int64_t* priority,uint32_t priority_count,int64_t limit,double now,double call_end);
/* Live output policies, caller-owned snapshots/results. */
LISTENING_DSP_API int listening_dsp_output_duck(const uint8_t* channels,uint32_t count,
    const uint8_t* audible,uint32_t audible_count,int has_priority,double now,double hold,
    double* until,uint8_t* duck);
LISTENING_DSP_API int listening_dsp_output_select(const int64_t* order,const uint8_t* allowed,
    uint32_t count,int sequential,int active_held,int64_t active_index,uint8_t* selected,int64_t* next);
LISTENING_DSP_API int listening_dsp_output_ready(const uint8_t* flags,const double* elapsed,
    uint32_t count,double flush,uint8_t* result);
/* PCM FIFO owns copies of bytes. Caller serializes each queue; view is valid
 * until mutation. Allocation/argument failures leave the queue unchanged. */
LISTENING_DSP_API void* listening_dsp_queue_create(void);
LISTENING_DSP_API void listening_dsp_queue_destroy(void*);
LISTENING_DSP_API void listening_dsp_queue_clear(void*);
LISTENING_DSP_API uint64_t listening_dsp_queue_count(const void*);
LISTENING_DSP_API uint64_t listening_dsp_queue_bytes(const void*);
LISTENING_DSP_API int listening_dsp_queue_append(void*,const uint8_t*,uint64_t,uint64_t);
LISTENING_DSP_API int listening_dsp_queue_view(const void*,uint64_t,const uint8_t**,uint64_t*,uint64_t*);
/* Detach ownership: returned lease remains valid after queue clear/destroy.
 * The caller releases it through the originating DLL after writing. */
LISTENING_DSP_API void* listening_dsp_queue_take(void*,const uint8_t**,uint64_t*,uint64_t*);
LISTENING_DSP_API void listening_dsp_queue_release(void*);
LISTENING_DSP_API int listening_dsp_queue_drop(void*);
LISTENING_DSP_API int listening_dsp_queue_trim(void*,int64_t,int64_t,int64_t*,uint64_t*,uint64_t*);
/* Length-prefixed temporary spool. Duplicate and own a Windows file handle;
 * the original Python TemporaryFile remains open for delete-on-close lifetime.
 * All operations return Win32 error codes; read is peek, commit advances. */
LISTENING_DSP_API void* listening_dsp_spool_create(void* file,int reset_empty);
LISTENING_DSP_API void listening_dsp_spool_destroy(void*);
LISTENING_DSP_API int listening_dsp_spool_append(void*,const uint8_t*,uint32_t);
LISTENING_DSP_API int listening_dsp_spool_peek(void*,void**,uint32_t*,uint64_t*);
LISTENING_DSP_API int listening_dsp_spool_commit(void*,uint64_t);
LISTENING_DSP_API int listening_dsp_spool_stats(void*,uint64_t*);
LISTENING_DSP_API void listening_dsp_spool_release(void*);
/* Bounded FIFO of opaque tokens. Waits release the queue lock; no Python calls.
 * transfer returns WAIT_TIMEOUT on full/empty, DWORD_MAX timeout means infinite.
 * Destroy only after all users have returned. */
LISTENING_DSP_API void* listening_dsp_task_create(uint32_t);
LISTENING_DSP_API void listening_dsp_task_destroy(void*);
LISTENING_DSP_API int listening_dsp_task_transfer(void*,uint64_t*,int,uint32_t);
LISTENING_DSP_API uint32_t listening_dsp_task_count(void*);
/* Batched recording boundary/confirmation/rejection/admission policy.
 * Caller-owned zero-initialized state; ABI sizes must match before use. */
LISTENING_DSP_API uint32_t listening_dsp_record_control_state_size(void);
LISTENING_DSP_API uint32_t listening_dsp_record_control_input_size(void);
LISTENING_DSP_API uint32_t listening_dsp_record_control(void*,const void*);
/* Opaque repair-session groups retain insertion order and record deadlines.
 * expire returns context-owned removed tokens, valid until the next mutation.
 * All calls are serialized by the recording worker. No Python pointers. */
LISTENING_DSP_API void* listening_dsp_repair_wait_create(void);
LISTENING_DSP_API void listening_dsp_repair_wait_destroy(void*);
LISTENING_DSP_API int listening_dsp_repair_wait_add(void*,uint64_t,uint64_t,double);
LISTENING_DSP_API int listening_dsp_repair_wait_drop(void*,uint64_t);
LISTENING_DSP_API int listening_dsp_repair_wait_expire(void*,double,uint32_t,const uint64_t**,uint64_t*);
/* Idle-session ordered registry borrows caller-owned earliest and timestamp
 * cells (double at, uint32 valid/reserved). Cells must outlive registration.
 * Serialized, no waits/callbacks. Expired tokens do not remove entries. */
LISTENING_DSP_API void* listening_dsp_idle_create(double*);
LISTENING_DSP_API void listening_dsp_idle_destroy(void*);
LISTENING_DSP_API int listening_dsp_idle_add(void*,uint64_t,const void*);
LISTENING_DSP_API int listening_dsp_idle_drop(void*,uint64_t);
LISTENING_DSP_API int listening_dsp_idle_expired(void*,double,const uint64_t**,uint64_t*);
/* Pre-created private backup; copy old WAV then publish staged WAV/EDU.
 * No retries. phase 1=copy,2=WAV,3=EDU with rollback OK,4=rollback failed.
 * On phase 4 caller must retain backup. RAW is never touched. */
LISTENING_DSP_API uint32_t listening_dsp_repair_publish(const wchar_t*,const wchar_t*,const wchar_t*,
    const wchar_t*,const wchar_t*,uint32_t*,uint32_t*);
LISTENING_DSP_API uint32_t listening_dsp_repair_route(uint32_t);
/* Buffered private repair-stage outputs. Duplicate empty-file handles; finish
 * patches mono PCM16/8k WAV, text translates LF to CRLF. Destroy never flushes.
 * Any write/finish error poisons the context: discard stages, never retry. */
LISTENING_DSP_API void* listening_dsp_repair_output_create(void*,void*,uint32_t*);
LISTENING_DSP_API void listening_dsp_repair_output_destroy(void*);
LISTENING_DSP_API uint32_t listening_dsp_repair_output_pcm(void*,const uint8_t*,uint64_t);
LISTENING_DSP_API uint32_t listening_dsp_repair_output_text(void*,const uint8_t*,uint64_t);
LISTENING_DSP_API uint32_t listening_dsp_repair_output_row(void*,const uint8_t*,uint64_t,const uint8_t*,uint64_t);
LISTENING_DSP_API uint32_t listening_dsp_repair_output_finish(void*);
/* Optional job control: progress[frames,waiting,expected_samples] stays owned
 * by the output context. Per-row flags: 1=frame,2=key-wait capture. */
LISTENING_DSP_API int listening_dsp_repair_job_begin(void*,const uint8_t*,uint64_t,uint64_t);
LISTENING_DSP_API const uint64_t* listening_dsp_repair_job_progress(void*);
LISTENING_DSP_API uint32_t listening_dsp_repair_job_row(void*,const uint8_t*,uint64_t,const uint8_t*,uint64_t,uint32_t);
LISTENING_DSP_API int listening_dsp_repair_job_check(void*,int);

/* Repair source metadata. stamps are size/FILETIME pairs. Canonical mono
 * PCM16/8k wave reader returns 0=handled,1=reference layout,-1=OS error. */
LISTENING_DSP_API void* listening_dsp_repair_stages_create(void);
LISTENING_DSP_API const wchar_t* listening_dsp_repair_stages_add(void*,const wchar_t*,const wchar_t*,uint32_t*);
LISTENING_DSP_API void listening_dsp_repair_stages_keep(void*,const wchar_t*);
LISTENING_DSP_API void listening_dsp_repair_stages_destroy(void*);
LISTENING_DSP_API void* listening_dsp_repair_snapshot_create(const wchar_t* const*,uint32_t*);
LISTENING_DSP_API const uint64_t* listening_dsp_repair_snapshot_values(void*);
LISTENING_DSP_API int listening_dsp_repair_snapshot_check(void*,const wchar_t* const*,uint32_t*);
LISTENING_DSP_API void listening_dsp_repair_snapshot_destroy(void*);
LISTENING_DSP_API uint32_t listening_dsp_repair_source_stamps(const wchar_t* const*,uint32_t,uint64_t*);
LISTENING_DSP_API int listening_dsp_repair_wave_frames(const wchar_t*,uint64_t*,uint32_t*);
/* Recording sinks duplicate the existing exclusively-created file handle. */
LISTENING_DSP_API void* listening_dsp_file_create(void*);
LISTENING_DSP_API void listening_dsp_file_destroy(void*);
LISTENING_DSP_API int listening_dsp_file_seek(void*,int64_t,int,uint64_t*);
LISTENING_DSP_API int listening_dsp_file_write(void*,const uint8_t*,uint64_t);
/* Sequential bytes: one ReadFile, EOF count=0, no layout/tail normalization. */
LISTENING_DSP_API int listening_dsp_file_read(void*,uint8_t*,uint64_t,uint64_t*);
/* Update RAW header then append one burst; no rollback or backend replay. */
LISTENING_DSP_API int listening_dsp_raw_append(void*,const uint8_t*,uint64_t,const uint8_t*,uint64_t);
LISTENING_DSP_API int listening_dsp_wav_write(void*,const uint8_t*,uint64_t);
LISTENING_DSP_API int listening_dsp_wav_finish(void*);
LISTENING_DSP_API int listening_dsp_record_keep(uint64_t samples,uint64_t minimum,
    uint64_t frames,uint64_t crc,uint32_t percent,int discard,int32_t* keep);
/* Publish without replacement, or delete only explicitly supplied owned files.
 * Retry Win32 access/sharing/lock errors; remove pending directory only if empty.
 * Partial progress is reported, never replayed through another backend. */
LISTENING_DSP_API uint32_t listening_dsp_record_finalize(const wchar_t* const* sources,
    const wchar_t* const* destinations,uint32_t count,int publish,const wchar_t* pending,
    uint32_t attempts,uint32_t delay_ms,uint32_t* completed);
/* Read-only nonrecursive scan. Packed LE records: size64,FILETIME64,name_bytes32,
 * directory32,UTF8 name. Reparse/device entries request reference fallback. */
LISTENING_DSP_API int listening_dsp_scan_directory(const wchar_t*,const wchar_t*,void**,uint64_t*,uint32_t*);
LISTENING_DSP_API void listening_dsp_scan_release(void*);
/* Index bytes retain the existing JSON schema. Save closes .tmp before atomic replace. */
LISTENING_DSP_API uint32_t listening_dsp_index_read(const wchar_t*,void**,uint64_t*);
LISTENING_DSP_API uint32_t listening_dsp_index_save(const wchar_t*,const uint8_t*,uint64_t);
LISTENING_DSP_API void listening_dsp_index_release(void*);
LISTENING_DSP_API uint32_t listening_dsp_folder_stamp(const wchar_t*,uint64_t*);
LISTENING_DSP_API int listening_dsp_cache_reuse(int64_t now,int64_t stamp,int64_t settle,
    int has_cached,int64_t cached_stamp);
/* Recovered-burst policy: action 0=play unchanged,1=drop/update pending,
 * 2=restore lost slots and consume pending,3=expire/consume pending. */
LISTENING_DSP_API int listening_dsp_recovery(int recovered,int enabled,int pending,
    int64_t slots,int64_t missed,double elapsed,double window,int64_t maximum,
    int64_t* result,int32_t* action);
/* Borrow NumPy's selected native CBLAS ddot (32/64-bit BLAS integer ABI).
 * Never a Python callback. Keeping the same reduction preserves lag ties. */
LISTENING_DSP_API int listening_dsp_pitch_estimate(const double* history,uint32_t size,
    void* ddot,uint32_t integer_bits,uint32_t window,uint32_t minimum,uint32_t maximum,uint32_t* lag);
#ifdef __cplusplus
}
#endif
#endif
