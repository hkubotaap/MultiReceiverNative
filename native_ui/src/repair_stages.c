/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#define LISTENING_DSP_EXPORTS
#include <windows.h>
#include <stdlib.h>
#include <wchar.h>
#include "listening_dsp.h"
typedef struct Stage {struct Stage* next;int keep;wchar_t path[MAX_PATH];} Stage;
typedef struct {Stage* first;} Stages;
void* listening_dsp_repair_stages_create(void){return calloc(1,sizeof(Stages));}
const wchar_t* listening_dsp_repair_stages_add(void* handle,const wchar_t* directory,const wchar_t* prefix,uint32_t* error){
    Stages* c=handle;Stage* stage;if(!error)return 0;*error=0;
    if(!c||!directory||!prefix){*error=ERROR_INVALID_PARAMETER;return 0;}
    stage=calloc(1,sizeof(*stage));if(!stage){*error=ERROR_NOT_ENOUGH_MEMORY;return 0;}
    /* uUnique=0 atomically reserves and closes a new empty .tmp file. */
    if(!GetTempFileNameW(directory,prefix,0,stage->path)){*error=GetLastError();free(stage);return 0;}
    stage->next=c->first;c->first=stage;return stage->path;
}
void listening_dsp_repair_stages_keep(void* handle,const wchar_t* path){
    Stages* c=handle;Stage* stage;if(!c||!path)return;
    for(stage=c->first;stage;stage=stage->next)if(!_wcsicmp(stage->path,path)){stage->keep=1;return;}
}
void listening_dsp_repair_stages_destroy(void* handle){
    Stages* c=handle;Stage *stage,*next;if(!c)return;
    for(stage=c->first;stage;stage=next){next=stage->next;
        if(!stage->keep)DeleteFileW(stage->path);free(stage);
    }free(c);
}
