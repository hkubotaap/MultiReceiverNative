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
/* Only the decoder's exact ndarray type, mono contiguous native/little-endian
 * signed PCM16. Every successful result owns immutable bytes before release. */
PyObject* receiver_pcm16_bytes(PyObject* pcm,PyObject* array_type){
    PyObject *type,*result;Py_buffer view;int exact,format;
    type=PyObject_Type(pcm);if(!type)return NULL;exact=type==array_type;Py_DECREF(type);
    if(!exact)Py_RETURN_NOTIMPLEMENTED;
    if(PyObject_GetBuffer(pcm,&view,PyBUF_FORMAT|PyBUF_STRIDES)<0){
        if(PyErr_ExceptionMatches(PyExc_BufferError)||PyErr_ExceptionMatches(PyExc_TypeError)){
            PyErr_Clear();Py_RETURN_NOTIMPLEMENTED;
        }return NULL;
    }
    format=view.format&&(!strcmp(view.format,"h")||!strcmp(view.format,"<h")||!strcmp(view.format,"=h")||!strcmp(view.format,"@h"));
    if(view.ndim!=1||view.itemsize!=2||view.len!=1280||!view.shape||view.shape[0]!=640
        ||!format||!PyBuffer_IsContiguous(&view,'C')){
        PyBuffer_Release(&view);Py_RETURN_NOTIMPLEMENTED;
    }
    result=PyBytes_FromStringAndSize(view.buf,view.len);PyBuffer_Release(&view);return result;
}
PyObject* receiver_repair_pcm_bytes(PyObject* self,PyObject* args){
    PyObject *pcm,*array_type;(void)self;
    if(!PyArg_ParseTuple(args,"OO",&pcm,&array_type))return NULL;
    return receiver_pcm16_bytes(pcm,array_type);
}
