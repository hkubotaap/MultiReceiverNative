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
#include <windows.h>
#include <stdint.h>
#include <stdlib.h>
typedef uint32_t (*JobRow)(void*,const uint8_t*,uint64_t,const uint8_t*,uint64_t,uint32_t);
typedef const uint64_t* (*Progress)(void*);
typedef struct {PyObject *owner,*dll,*reason,*required,*waiting,*handle_key,*failed_key,*pcm_key,*wait_key,*saved_key;void* handle;JobRow row;const uint64_t* progress;} Sink;
static const char* name="receiver.repair_sink.v2";
static void free_sink(Sink* sink){
    Py_XDECREF(sink->owner);Py_XDECREF(sink->dll);Py_XDECREF(sink->reason);
    Py_XDECREF(sink->required);Py_XDECREF(sink->waiting);Py_XDECREF(sink->handle_key);
    Py_XDECREF(sink->failed_key);Py_XDECREF(sink->pcm_key);Py_XDECREF(sink->wait_key);Py_XDECREF(sink->saved_key);free(sink);
}
static void release(PyObject* capsule){
    Sink* sink=PyCapsule_GetPointer(capsule,name);if(!sink)return;
    free_sink(sink);
}
PyObject* receiver_bind_repair_sink(PyObject* self,PyObject* owner){
    PyObject *dll=NULL,*library=NULL,*handle=NULL,*capsule=NULL;void* module;void* context;JobRow row;Progress progress;const uint64_t* values;Sink* sink;(void)self;
    dll=PyObject_GetAttrString(owner,"dll");if(!dll)goto done;
    library=PyObject_GetAttrString(dll,"_handle");if(!library)goto done;
    module=PyLong_AsVoidPtr(library);if(PyErr_Occurred())goto done;
    handle=PyObject_GetAttrString(owner,"handle");if(!handle)goto done;
    if(handle==Py_None){capsule=Py_None;Py_INCREF(capsule);goto done;}
    context=PyLong_AsVoidPtr(handle);if(PyErr_Occurred())goto done;
    row=(JobRow)GetProcAddress((HMODULE)module,"listening_dsp_repair_job_row");
    progress=(Progress)GetProcAddress((HMODULE)module,"listening_dsp_repair_job_progress");
    values=context&&progress?progress(context):NULL;
    if(!context||!row||!values){capsule=Py_None;Py_INCREF(capsule);goto done;}
    sink=calloc(1,sizeof(*sink));if(!sink){PyErr_NoMemory();goto done;}
    sink->owner=owner;Py_INCREF(owner);sink->dll=dll;Py_INCREF(dll);sink->handle=context;sink->row=row;sink->progress=values;
    sink->reason=PyUnicode_FromString("reason");sink->required=PyUnicode_FromString("Key required");sink->waiting=PyUnicode_FromString("Call state pending");
    sink->handle_key=PyUnicode_FromString("handle");sink->failed_key=PyUnicode_FromString("failed");
    sink->pcm_key=PyUnicode_FromString("pending");sink->wait_key=PyUnicode_FromString("job_waited");sink->saved_key=PyUnicode_FromString("job_saved");
    if(!sink->reason||!sink->required||!sink->waiting||!sink->handle_key||!sink->failed_key||!sink->pcm_key||!sink->wait_key||!sink->saved_key){free_sink(sink);goto done;}
    capsule=PyCapsule_New(sink,name,release);if(!capsule)free_sink(sink);
done:Py_XDECREF(dll);Py_XDECREF(library);Py_XDECREF(handle);return capsule;
}
int receiver_repair_sink_row(PyObject* capsule,PyObject* text){
    Sink* sink=PyCapsule_GetPointer(capsule,name);PyObject *handle=NULL,*failed=NULL,*pending=NULL,*waited=NULL;
    const char *utf8,*pcm=NULL;Py_ssize_t length,pcm_length=0;uint32_t flags,error;int truth,ok=0;void* context;
    if(!sink)return 0;
    /* Reference Metadata.write encodes before checking the output state. */
    utf8=PyUnicode_AsUTF8AndSize(text,&length);if(!utf8)return 0;
    handle=PyObject_GetAttr(sink->owner,sink->handle_key);if(!handle)goto done;
    if(handle==Py_None){PyErr_SetString(PyExc_ValueError,"repair stage is closed or failed");goto done;}
    context=PyLong_AsVoidPtr(handle);if(PyErr_Occurred())goto done;
    failed=PyObject_GetAttr(sink->owner,sink->failed_key);if(!failed)goto done;
    truth=PyObject_IsTrue(failed);if(truth<0)goto done;
    if(!context||truth||context!=sink->handle){PyErr_SetString(PyExc_ValueError,"repair stage is closed or failed");goto done;}
    pending=PyObject_GetAttr(sink->owner,sink->pcm_key);if(!pending)goto done;
    if(pending!=Py_None&&PyBytes_AsStringAndSize(pending,(char**)&pcm,&pcm_length)<0)goto done;
    waited=PyObject_GetAttr(sink->owner,sink->wait_key);if(!waited)goto done;
    truth=PyObject_IsTrue(waited);if(truth<0)goto done;
    flags=(pending!=Py_None?1:0)|(truth?2:0);
    Py_BEGIN_ALLOW_THREADS
    error=sink->row(context,(const uint8_t*)pcm,(uint64_t)pcm_length,(const uint8_t*)utf8,(uint64_t)length,flags);
    Py_END_ALLOW_THREADS
    if(error){
        if(PyObject_SetAttr(sink->owner,sink->failed_key,Py_True)<0)goto done;
        PyErr_SetFromWindowsErr((int)error);goto done;
    }
    if(PyObject_SetAttr(sink->owner,sink->pcm_key,Py_None)<0||PyObject_SetAttr(sink->owner,sink->wait_key,Py_False)<0)goto done;
    ok=1;
done:Py_XDECREF(handle);Py_XDECREF(failed);Py_XDECREF(pending);Py_XDECREF(waited);return ok;
}
PyObject* receiver_write_repair_sink(PyObject* self,PyObject* args){
    PyObject *capsule,*text;(void)self;
    if(!PyArg_ParseTuple(args,"OO",&capsule,&text))return NULL;
    if(!receiver_repair_sink_row(capsule,text))return NULL;Py_RETURN_NONE;
}

PyObject* receiver_repair_sink_index(PyObject* capsule){
    Sink* sink=PyCapsule_GetPointer(capsule,name);PyObject *handle,*saved,*result;void* context;int truth;
    if(!sink)return NULL;
    handle=PyObject_GetAttr(sink->owner,sink->handle_key);if(!handle)return NULL;
    truth=PyObject_IsTrue(handle);if(truth<0){Py_DECREF(handle);return NULL;}
    if(!truth){
        Py_DECREF(handle);saved=PyObject_GetAttr(sink->owner,sink->saved_key);if(!saved)return NULL;
        result=PySequence_GetItem(saved,0);Py_DECREF(saved);return result;
    }
    context=PyLong_AsVoidPtr(handle);Py_DECREF(handle);if(PyErr_Occurred())return NULL;
    if(context!=sink->handle){PyErr_SetString(PyExc_ValueError,"repair stage is closed or failed");return NULL;}
    return PyLong_FromUnsignedLongLong(sink->progress[0]);
}
/* 2 requests the legacy capture adapter for non-exact metadata mappings. */
int receiver_repair_sink_capture(PyObject* capsule,PyObject* previous){
    Sink* sink=PyCapsule_GetPointer(capsule,name);PyObject* reason;int waited;
    if(!sink)return 0;if(!PyDict_CheckExact(previous))return 2;
    reason=PyDict_GetItemWithError(previous,sink->reason);if(!reason){if(PyErr_Occurred())return 0;reason=Py_None;}
    waited=PyObject_RichCompareBool(sink->required,reason,Py_EQ);if(waited<0)return 0;
    if(!waited){waited=PyObject_RichCompareBool(sink->waiting,reason,Py_EQ);if(waited<0)return 0;}
    return PyObject_SetAttr(sink->owner,sink->wait_key,waited?Py_True:Py_False)==0;
}
int receiver_repair_sink_queue(PyObject* capsule,PyObject* pcm){
    Sink* sink=PyCapsule_GetPointer(capsule,name);PyObject *handle=NULL,*failed=NULL,*pending=NULL,*result;void* context;int truth,ok=0;
    if(!sink)return 0;
    handle=PyObject_GetAttr(sink->owner,sink->handle_key);if(!handle)goto done;
    if(handle==Py_None){PyErr_SetString(PyExc_ValueError,"repair stage is closed or failed");goto done;}
    context=PyLong_AsVoidPtr(handle);if(PyErr_Occurred())goto done;
    failed=PyObject_GetAttr(sink->owner,sink->failed_key);if(!failed)goto done;
    truth=PyObject_IsTrue(failed);if(truth<0)goto done;
    if(!context||truth||context!=sink->handle){PyErr_SetString(PyExc_ValueError,"repair stage is closed or failed");goto done;}
    pending=PyObject_GetAttr(sink->owner,sink->pcm_key);if(!pending)goto done;
    if(pending!=Py_None||!PyBytes_CheckExact(pcm)){
        result=PyObject_CallMethod(sink->owner,"queue_pcm","(O)",pcm);
        if(!result)goto done;Py_DECREF(result);ok=1;
    }else ok=PyObject_SetAttr(sink->owner,sink->pcm_key,pcm)==0;
done:Py_XDECREF(handle);Py_XDECREF(failed);Py_XDECREF(pending);return ok;
}
PyObject* receiver_sink_index_api(PyObject* self,PyObject* capsule){(void)self;return receiver_repair_sink_index(capsule);}
PyObject* receiver_sink_capture_api(PyObject* self,PyObject* args){
    PyObject *capsule,*previous;int status;(void)self;
    if(!PyArg_ParseTuple(args,"OO",&capsule,&previous))return NULL;
    status=receiver_repair_sink_capture(capsule,previous);if(!status)return NULL;
    if(status==2)Py_RETURN_NOTIMPLEMENTED;Py_RETURN_NONE;
}
PyObject* receiver_sink_queue_api(PyObject* self,PyObject* args){
    PyObject *capsule,*pcm;(void)self;
    if(!PyArg_ParseTuple(args,"OO",&capsule,&pcm))return NULL;
    if(!receiver_repair_sink_queue(capsule,pcm))return NULL;Py_RETURN_NONE;
}
