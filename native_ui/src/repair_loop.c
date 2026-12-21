/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <string.h>
#include "playback_frame_api.h"

PyObject* receiver_pcm16_bytes(PyObject*,PyObject*);
int receiver_repair_sink_row(PyObject*,PyObject*);
PyObject* receiver_repair_sink_index(PyObject*);
int receiver_repair_sink_capture(PyObject*,PyObject*);
int receiver_repair_sink_queue(PyObject*,PyObject*);

typedef struct {
    PyObject *raw_read,*write_pcm,*write_metadata,*capture,*complete,*check;
    PyObject *job,*decoder,*decode,*key,*settings,*packet,*loads,*dumps,*array_type,*sink;
    PyObject *frame,*one,*unavailable,*dtype,*newline,*wait_scope;
    /* decoder.repair_frame_api(settings): the C playback core decodes each frame without the Python decoder */
    PyObject *api_result,*api_handle,*api_options;const T98PlaybackFrameApi* api;
} Loop;
static PyObject* call0(PyObject* fn){return PyObject_CallFunctionObjArgs(fn,NULL);}
static PyObject* call1(PyObject* fn,PyObject* a){return PyObject_CallFunctionObjArgs(fn,a,NULL);}
static int discard(PyObject* result){if(!result)return 0;Py_DECREF(result);return 1;}
static int fail(const char* message,PyObject* type){PyErr_SetString(type,message);return 0;}
static int process(Loop* c,PyObject* line){
    PyObject *stripped=NULL,*row=NULL,*payload=NULL,*index=NULL,*packet=NULL,*decoded=NULL,*pcm=NULL;
    PyObject *previous,*kind,*f,*actions=NULL,*reason=NULL,*converted=NULL,*bytes=NULL,*playback=NULL,*list=NULL;
    PyObject *text=NULL,*terminated=NULL,*size=NULL;int truth,is_frame=0,ok=0,contains;
    stripped=PyObject_CallMethod(line,"strip",NULL);if(!stripped)goto done;
    truth=PyObject_IsTrue(stripped);if(truth<0)goto done;if(!truth){ok=1;goto done;}
    row=call1(c->loads,line);if(!row)goto done;
    if(!PyDict_Check(row)){fail("Invalid recording metadata",PyExc_ValueError);goto done;}
    kind=PyDict_GetItemString(row,"type");f=PyDict_GetItemString(row,"F");
    if(kind){is_frame=PyObject_RichCompareBool(kind,c->frame,Py_EQ);if(is_frame<0)goto done;}
    if(is_frame){is_frame=f?PyObject_RichCompareBool(f,c->one,Py_EQ):0;if(is_frame<0)goto done;}
    if(is_frame){
        size=PyLong_FromLong(36);if(!size)goto done;payload=call1(c->raw_read,size);Py_CLEAR(size);if(!payload)goto done;
        {Py_ssize_t length=PyObject_Length(payload);if(length<0)goto done;if(length!=36){fail("RAW/EDU recording mismatch",PyExc_ValueError);goto done;}}
        previous=PyDict_GetItemString(row,"capture_playback");if(!previous)previous=PyDict_GetItemString(row,"playback");
        if(previous&&PyDict_Check(previous)){
            int captured=c->sink&&c->sink!=Py_None?receiver_repair_sink_capture(c->sink,previous):2;
            if(!captured||(captured==2&&!discard(call1(c->capture,previous)))||PyDict_SetItemString(row,"capture_playback",previous)<0)goto done;
        }
        index=c->sink&&c->sink!=Py_None?receiver_repair_sink_index(c->sink):PyObject_GetAttrString(c->job,"index");if(!index)goto done;
        packet=PyObject_CallFunctionObjArgs(c->packet,index,payload,row,Py_True,NULL);if(!packet)goto done;
        if(c->api){
            int16_t out[640];const char* names[4];const char* why=NULL;int n=0,i,rc;
            rc=c->api->decode(c->api_handle,packet,c->key,c->api_options,out,names,&n,&why);
            if(rc<0)goto done;
            if(rc==0)c->api=NULL;   /* not taken: decoder.decode from here on (LivePlayback hands the call over) */
            if(rc==1){   /* the same checks, PCM and playback row as the decoder object path below */
                for(i=0;i<n;++i)if(!strcmp(names[i],"UNAVAILABLE")){fail("Recording decoder did not produce one complete burst",PyExc_RuntimeError);goto done;}
                bytes=PyBytes_FromStringAndSize((const char*)out,sizeof out);if(!bytes)goto done;
                if(c->sink&&c->sink!=Py_None){if(!receiver_repair_sink_queue(c->sink,bytes))goto done;}
                else if(!discard(call1(c->write_pcm,bytes)))goto done;
                list=PyList_New(n);if(!list)goto done;
                for(i=0;i<n;++i){PyObject* name=PyUnicode_FromString(names[i]);if(!name)goto done;PyList_SetItem(list,i,name);}
                reason=PyUnicode_FromString(why);if(!reason)goto done;
                goto playback_row;
            }
        }
        decoded=PyObject_CallFunctionObjArgs(c->decode,packet,c->key,c->settings,NULL);if(!decoded)goto done;
        if(PySequence_Size(decoded)!=2){if(!PyErr_Occurred())PyErr_SetString(PyExc_ValueError,"Expected two decoder results");goto done;}
        pcm=PySequence_GetItem(decoded,0);if(!pcm)goto done;
        {Py_ssize_t length=PyObject_Length(pcm);if(length<0)goto done;
            if(length!=640){fail("Recording decoder did not produce one complete burst",PyExc_RuntimeError);goto done;}}
        actions=PyObject_GetAttrString(c->decoder,"recording_actions");if(!actions)goto done;
        contains=PySequence_Contains(actions,c->unavailable);if(contains<0)goto done;
        if(contains){fail("Recording decoder did not produce one complete burst",PyExc_RuntimeError);goto done;}
        if(c->array_type){bytes=receiver_pcm16_bytes(pcm,c->array_type);if(!bytes)goto done;}
        if(!bytes||bytes==Py_NotImplemented){
            Py_CLEAR(bytes);
            converted=PyObject_CallMethod(pcm,"astype","O",c->dtype);if(!converted)goto done;
            bytes=PyObject_CallMethod(converted,"tobytes",NULL);
        }
        if(!bytes)goto done;
        if(c->sink&&c->sink!=Py_None){if(!receiver_repair_sink_queue(c->sink,bytes))goto done;}
        else if(!discard(call1(c->write_pcm,bytes)))goto done;
        Py_CLEAR(actions);actions=PyObject_GetAttrString(c->decoder,"recording_actions");if(!actions)goto done;
        list=PySequence_List(actions);reason=PyObject_GetAttrString(c->decoder,"last_reason");
        if(!list||!reason)goto done;
playback_row:
        playback=PyDict_New();if(!playback)goto done;
        if(PyDict_SetItemString(playback,"actions",list)<0||PyDict_SetItemString(playback,"reason",reason)<0
            ||PyDict_SetItemString(playback,"scope",c->wait_scope)<0||PyDict_SetItemString(playback,"key_restored",Py_True)<0
            ||PyDict_SetItemString(row,"playback",playback)<0)goto done;
        if((!c->sink||c->sink==Py_None)&&!discard(call0(c->complete)))goto done;
    }
    text=call1(c->dumps,row);if(!text)goto done;terminated=PyUnicode_Concat(text,c->newline);
    if(!terminated)goto done;
    if(c->sink&&c->sink!=Py_None){if(!receiver_repair_sink_row(c->sink,terminated))goto done;}
    else if(!discard(call1(c->write_metadata,terminated)))goto done;
    ok=1;
done:
    Py_XDECREF(stripped);Py_XDECREF(row);Py_XDECREF(payload);Py_XDECREF(index);Py_XDECREF(packet);
    Py_XDECREF(decoded);Py_XDECREF(pcm);Py_XDECREF(actions);Py_XDECREF(reason);Py_XDECREF(converted);
    Py_XDECREF(bytes);Py_XDECREF(playback);Py_XDECREF(list);Py_XDECREF(text);Py_XDECREF(terminated);Py_XDECREF(size);
    return ok;
}
PyObject* receiver_repair_loop(PyObject* self,PyObject* args){
    Loop c={0};PyObject *source,*raw,*metadata,*output,*iterator=NULL,*line=NULL,*tail=NULL,*size=NULL;int ok=0;(void)self;
    if(!PyArg_ParseTuple(args,"OOOOOOOOOOO|OO",&source,&raw,&metadata,&output,&c.job,&c.decoder,&c.key,&c.settings,&c.packet,&c.loads,&c.dumps,&c.array_type,&c.sink))return NULL;
    c.raw_read=PyObject_GetAttrString(raw,"read");if(!c.raw_read)goto done;
    c.write_pcm=PyObject_GetAttrString(output,"writeframesraw");if(!c.write_pcm)goto done;
    c.write_metadata=PyObject_GetAttrString(metadata,"write");if(!c.write_metadata)goto done;
    c.capture=PyObject_GetAttrString(c.job,"capture");if(!c.capture)goto done;
    c.complete=PyObject_GetAttrString(c.job,"complete_frame");if(!c.complete)goto done;
    c.check=PyObject_GetAttrString(c.job,"check");if(!c.check)goto done;
    c.decode=PyObject_GetAttrString(c.decoder,"decode");if(!c.decode)goto done;
    {   /* the C playback core's per-frame entry, when the decoder offers it for these settings */
        PyObject* offer=PyObject_GetAttrString(c.decoder,"repair_frame_api");
        if(!offer){if(!PyErr_ExceptionMatches(PyExc_AttributeError))goto done;PyErr_Clear();}
        else{
            c.api_result=call1(offer,c.settings);Py_DECREF(offer);if(!c.api_result)goto done;
            if(c.api_result!=Py_None){
                PyObject* capsule;const T98PlaybackFrameApi* api;
                if(!PyTuple_Check(c.api_result)||PyTuple_Size(c.api_result)!=3){PyErr_SetString(PyExc_ValueError,"Invalid playback frame API");goto done;}
                capsule=PyTuple_GetItem(c.api_result,0);c.api_handle=PyTuple_GetItem(c.api_result,1);c.api_options=PyTuple_GetItem(c.api_result,2);
                api=(const T98PlaybackFrameApi*)PyCapsule_GetPointer(capsule,T98_PLAYBACK_FRAME_API);if(!api)goto done;
                if(api->version==T98_PLAYBACK_FRAME_API_VERSION)c.api=api;
            }
        }
    }
    c.frame=PyUnicode_FromString("frame");c.one=PyLong_FromLong(1);c.unavailable=PyUnicode_FromString("UNAVAILABLE");
    c.dtype=PyUnicode_FromString("<i2");c.newline=PyUnicode_FromString("\n");c.wait_scope=PyUnicode_FromString("saved_pcm");
    if(!c.frame||!c.one||!c.unavailable||!c.dtype||!c.newline||!c.wait_scope)goto done;
    iterator=PyObject_GetIter(source);if(!iterator)goto done;
    while((line=PyIter_Next(iterator))!=NULL){int success=process(&c,line);Py_CLEAR(line);if(!success)goto done;}
    if(PyErr_Occurred())goto done;
    size=PyLong_FromLong(1);if(!size)goto done;tail=call1(c.raw_read,size);if(!tail||!discard(call1(c.check,tail)))goto done;ok=1;
done:
    Py_XDECREF(c.raw_read);Py_XDECREF(c.write_pcm);Py_XDECREF(c.write_metadata);Py_XDECREF(c.capture);
    Py_XDECREF(c.complete);Py_XDECREF(c.check);Py_XDECREF(c.decode);Py_XDECREF(c.frame);Py_XDECREF(c.one);
    Py_XDECREF(c.unavailable);Py_XDECREF(c.dtype);Py_XDECREF(c.newline);Py_XDECREF(c.wait_scope);
    Py_XDECREF(c.api_result);Py_XDECREF(iterator);Py_XDECREF(line);Py_XDECREF(tail);Py_XDECREF(size);
    if(!ok)return NULL;Py_RETURN_NONE;
}
