/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include <windows.h>
#include <stdint.h>
#define SERVICE_API __declspec(dllexport)
static INIT_ONCE initialized=INIT_ONCE_STATIC_INIT;
static HANDLE owned_job;
static BOOL CALLBACK initialize_job(PINIT_ONCE once,PVOID parameter,PVOID* context){
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits;HANDLE job;
    (void)once;(void)parameter;(void)context;
    job=CreateJobObjectW(0,0);if(!job)return TRUE;
    ZeroMemory(&limits,sizeof(limits));limits.BasicLimitInformation.LimitFlags=JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if(!SetInformationJobObject(job,JobObjectExtendedLimitInformation,&limits,sizeof(limits))){CloseHandle(job);return TRUE;}
    /* Non-inheritable, process-owned handle. Do not close on DLL teardown:
       OS process termination closes it, matching the previous global owner. */
    owned_job=job;return TRUE;
}
SERVICE_API uint32_t native_service_abi(void){return 1;}
SERVICE_API int native_service_job_assign(void* process){
    if(!InitOnceExecuteOnce(&initialized,initialize_job,0,0)||!owned_job)return 0;
    return !!AssignProcessToJobObject(owned_job,(HANDLE)process);
}
