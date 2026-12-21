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
#include <math.h>
#include <string.h>
#include "json_tokens.h"
static unsigned hex(const char* p){unsigned n=0,i;for(i=0;i<4;++i){unsigned ch=(unsigned char)p[i];n=n*16+(ch<='9'?ch-'0':ch<='F'?ch-'A'+10:ch-'a'+10);}return n;}
static int piece(PyObject* list,PyObject* item){int error;if(!item)return -1;error=PyList_Append(list,item);Py_DECREF(item);return error;}
static PyObject* text(const JsonTokens* c,const JsonToken* t){
    size_t at=t->start,end=t->end;PyObject *parts,*separator,*result;
    if(!memchr(c->data+at,'\\',end-at))return PyUnicode_DecodeUTF8(c->data+at,(Py_ssize_t)(end-at),"strict");
    parts=PyList_New(0);if(!parts)return 0;
    while(at<end){
        size_t first=at;unsigned ch;
        while(at<end&&c->data[at]!='\\')++at;
        if(at>first&&piece(parts,PyUnicode_DecodeUTF8(c->data+first,(Py_ssize_t)(at-first),"strict"))<0)goto failed;
        if(at==end)break;++at;ch=(unsigned char)c->data[at++];
        if(ch=='u'){
            ch=hex(c->data+at);at+=4;
            if(ch>=0xd800&&ch<=0xdbff&&end-at>=6&&c->data[at]=='\\'&&c->data[at+1]=='u'){
                unsigned low=hex(c->data+at+2);
                if(low>=0xdc00&&low<=0xdfff){ch=0x10000+((ch-0xd800)<<10)+(low-0xdc00);at+=6;}
            }
        }else if(ch=='b')ch=8;else if(ch=='f')ch=12;else if(ch=='n')ch=10;else if(ch=='r')ch=13;else if(ch=='t')ch=9;
        if(piece(parts,PyUnicode_FromOrdinal((int)ch))<0)goto failed;
    }
    separator=PyUnicode_FromString("");if(!separator)goto failed;
    result=PyUnicode_Join(separator,parts);Py_DECREF(separator);Py_DECREF(parts);return result;
failed:Py_DECREF(parts);return 0;
}
static PyObject* build(const JsonTokens*,size_t);
static PyObject* build_value(const JsonTokens* c,size_t index){
    const JsonToken* t=c->tokens+index;size_t cursor=index+1,i;PyObject* value;
    switch(t->kind){
    case JT_STRING:return text(c,t);
    case JT_OBJECT:
        value=PyDict_New();if(!value)return 0;
        for(i=0;i<t->children;i+=2){
            PyObject *key=build(c,cursor),*item;cursor=c->tokens[cursor].next;
            if(!key){Py_DECREF(value);return 0;}item=build(c,cursor);cursor=c->tokens[cursor].next;
            if(!item){Py_DECREF(key);Py_DECREF(value);return 0;}
            if(PyDict_SetItem(value,key,item)<0){Py_DECREF(key);Py_DECREF(item);Py_DECREF(value);return 0;}
            Py_DECREF(key);Py_DECREF(item);
        }return value;
    case JT_ARRAY:
        value=PyList_New((Py_ssize_t)t->children);if(!value)return 0;
        for(i=0;i<t->children;++i){PyObject* item=build(c,cursor);cursor=c->tokens[cursor].next;
            if(!item){Py_DECREF(value);return 0;}
            if(PyList_SetItem(value,(Py_ssize_t)i,item)<0){Py_DECREF(value);return 0;}
        }return value;
    case JT_INTEGER:{
        size_t size=t->end-t->start;char* data=PyMem_Malloc(size+1);char* end;
        if(!data)return PyErr_NoMemory();memcpy(data,c->data+t->start,size);data[size]=0;
        value=PyLong_FromString(data,&end,10);PyMem_Free(data);return value;
    }
    case JT_FLOAT:{
        PyObject* data=PyUnicode_FromStringAndSize(c->data+t->start,(Py_ssize_t)(t->end-t->start));
        if(!data)return 0;value=PyFloat_FromString(data);Py_DECREF(data);return value;
    }
    case JT_TRUE:return PyBool_FromLong(1);
    case JT_FALSE:return PyBool_FromLong(0);
    case JT_NULL:Py_RETURN_NONE;
    case JT_NAN:return PyFloat_FromDouble(NAN);
    case JT_INF:return PyFloat_FromDouble(HUGE_VAL);
    case JT_NEGINF:return PyFloat_FromDouble(-HUGE_VAL);
    default:PyErr_SetString(PyExc_ValueError,"Native JSON requires reference");return 0;
    }
}
static PyObject* build(const JsonTokens* c,size_t index){
    PyObject* value;
    if(Py_EnterRecursiveCall(" while decoding JSON"))return 0;
    value=build_value(c,index);Py_LeaveRecursiveCall();return value;
}
static PyObject* loads(PyObject* self,PyObject* source){
    char* data;Py_ssize_t length;JsonTokens tokens;int error;PyObject* value;(void)self;
    if(PyBytes_AsStringAndSize(source,&data,&length)<0)return 0;
    error=receiver_json_tokenize(&tokens,data,(size_t)length);
    if(error){receiver_json_tokens_free(&tokens);
        if(error==2)return PyErr_NoMemory();
        PyErr_SetString(PyExc_ValueError,"Native JSON requires reference");return 0;
    }
    value=build(&tokens,0);receiver_json_tokens_free(&tokens);return value;
}
static PyObject* abi(PyObject* self,PyObject* unused){(void)self;(void)unused;return PyLong_FromLong(1);}
PyObject* receiver_json_dumps(PyObject*,PyObject*);
PyObject* receiver_repair_loop(PyObject*,PyObject*);
PyObject* receiver_repair_packet(PyObject*,PyObject*);
PyObject* receiver_repair_execute(PyObject*,PyObject*);
PyObject* receiver_repair_pcm_bytes(PyObject*,PyObject*);
PyObject* receiver_bind_repair_sink(PyObject*,PyObject*);
PyObject* receiver_write_repair_sink(PyObject*,PyObject*);
PyObject* receiver_sink_index_api(PyObject*,PyObject*);
PyObject* receiver_sink_capture_api(PyObject*,PyObject*);
PyObject* receiver_sink_queue_api(PyObject*,PyObject*);
static PyMethodDef methods[]={
    {"repair_sink_index",receiver_sink_index_api,METH_O,"Read live or saved native frame count."},
    {"capture_repair_sink",receiver_sink_capture_api,METH_VARARGS,"Record original key-wait evidence."},
    {"queue_repair_sink",receiver_sink_queue_api,METH_VARARGS,"Queue immutable PCM for a native row."},
    {"bind_repair_sink",receiver_bind_repair_sink,METH_O,"Bind a live native repair output owner."},
    {"write_repair_sink",receiver_write_repair_sink,METH_VARARGS,"Commit native PCM and encoded metadata together."},
    {"repair_loop_sink",receiver_repair_loop,METH_VARARGS,"Run repair iteration with a direct native output bridge."},
    {"repair_pcm_bytes",receiver_repair_pcm_bytes,METH_VARARGS,"Copy ordinary decoder PCM16 into immutable bytes."},
    {"repair_loop_pcm",receiver_repair_loop,METH_VARARGS,"Run repair iteration with native PCM buffer transfer."},
    {"repair_execute",receiver_repair_execute,METH_VARARGS,"Coordinate closed repair setup, IO, validation and publication."},
    {"repair_packet_v2",receiver_repair_packet,METH_VARARGS,"Build compatible recording packets and quality metadata."},
    {"repair_loop",receiver_repair_loop,METH_VARARGS,"Run repair metadata/decoder iteration with the selected decoder bridge."},
    {"dumps",receiver_json_dumps,METH_O,"Serialize metadata with ensure_ascii=False and default separators."},
    {"loads",loads,METH_O,"Parse UTF-8 JSON bytes preserving all object fields."},
    {"abi",abi,METH_NOARGS,"Native JSON ABI version."},{0,0,0,0}};
static struct PyModuleDef module={PyModuleDef_HEAD_INIT,"_receiver_json",0,-1,methods,0,0,0,0};
PyMODINIT_FUNC PyInit__receiver_json(void){return PyModule_Create(&module);}
