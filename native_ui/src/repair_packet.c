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

enum {K_RICH,K_SACCH,K_CRC,K_PARITY,K_M,K_MISSED,K_CODEC,K_FEC,K_BITS,K_RECOVERED,K_CALL,K_CRC_OK,K_PARITY_OK,K_MODE,K_COUNT};
#define K(n) PyTuple_GetItem(names,n)
/* Returned values are owned. Use get() on non-builtin mappings to preserve errors. */
static PyObject* get(PyObject* object,PyObject* key,PyObject* fallback){
    PyObject* value;
    if(PyDict_CheckExact(object)){value=PyDict_GetItemWithError(object,key);if(!value){if(PyErr_Occurred())return NULL;value=fallback;}Py_INCREF(value);return value;}
    return PyObject_CallMethod(object,"get","OO",key,fallback);
}
static PyObject* mapping(PyObject* row,PyObject* name){
    PyObject* value=get(row,name,Py_None);int truth;if(!value)return NULL;
    truth=PyObject_IsTrue(value);if(truth<0){Py_DECREF(value);return NULL;}
    if(!truth){Py_DECREF(value);return PyDict_New();}return value;
}
static int boolean_field(PyObject* quality,PyObject* name,PyObject* object,PyObject* source){
    PyObject* value=get(object,source,Py_True);int truth,result;if(!value)return 0;
    truth=PyObject_IsTrue(value);Py_DECREF(value);if(truth<0)return 0;
    result=PyDict_SetItem(quality,name,truth?Py_True:Py_False);return result==0;
}
static PyObject* integer_field(PyObject* object,PyObject* name,PyObject* zero){
    PyObject *value=get(object,name,zero),*result;int truth;if(!value)return NULL;
    truth=PyObject_IsTrue(value);if(truth<0){Py_DECREF(value);return NULL;}
    result=PyNumber_Long(truth?value:zero);Py_DECREF(value);return result;
}
static int copy_truthy(PyObject* quality,PyObject* row,PyObject* name,int flag){
    PyObject* value=get(row,name,Py_None);int truth,result=0;if(!value)return 0;
    truth=PyObject_IsTrue(value);if(truth>=0)result=truth?PyDict_SetItem(quality,name,flag?Py_True:value):0;
    Py_DECREF(value);return truth>=0&&result==0;
}
PyObject* receiver_repair_packet(PyObject* self,PyObject* args){
    PyObject *constructor,*format,*names,*index,*payload,*row,*secret;
    PyObject *quality=NULL,*rich=NULL,*sacch=NULL,*mode=NULL,*missed=NULL,*bits=NULL;
    PyObject *one=NULL,*zero=NULL,*three=NULL,*call_stat=NULL,*result=NULL;int truth;(void)self;
    if(!PyArg_ParseTuple(args,"OOOOOOO",&constructor,&format,&names,&index,&payload,&row,&secret))return NULL;
    if(!PyTuple_Check(names)||PyTuple_Size(names)!=K_COUNT){PyErr_SetString(PyExc_ValueError,"Invalid repair packet keys");return NULL;}
    one=PyLong_FromLong(1);zero=PyLong_FromLong(0);three=PyLong_FromLong(3);quality=PyDict_New();
    if(!one||!zero||!three||!quality)goto done;
    if(row==Py_None){
        if(PyDict_SetItem(quality,K(K_CRC_OK),Py_True)<0||PyDict_SetItem(quality,K(K_PARITY_OK),Py_True)<0
            ||PyDict_SetItem(quality,K(K_MODE),three)<0)goto done;
        truth=PyObject_IsTrue(secret);if(truth<0)goto done;call_stat=truth?one:zero;Py_INCREF(call_stat);
    }else{
        rich=mapping(row,K(K_RICH));if(!rich)goto done;sacch=mapping(row,K(K_SACCH));if(!sacch)goto done;
        if(!boolean_field(quality,K(K_CRC_OK),sacch,K(K_CRC))||!boolean_field(quality,K(K_PARITY_OK),rich,K(K_PARITY)))goto done;
        mode=get(rich,K(K_M),three);if(!mode||PyDict_SetItem(quality,K(K_MODE),mode)<0)goto done;
        missed=integer_field(row,K(K_MISSED),zero);if(!missed||PyDict_SetItem(quality,K(K_MISSED),missed)<0)goto done;
        if(!copy_truthy(quality,row,K(K_CODEC),0)||!copy_truthy(quality,row,K(K_FEC),0))goto done;
        bits=get(row,K(K_BITS),Py_None);if(!bits)goto done;
        if(PyUnicode_Check(bits)&&PyDict_SetItem(quality,K(K_BITS),bits)<0)goto done;
        if(!copy_truthy(quality,row,K(K_RECOVERED),1))goto done;
        if(secret==Py_True||secret==Py_False){call_stat=secret==Py_True?one:zero;Py_INCREF(call_stat);}
        else call_stat=integer_field(sacch,K(K_CALL),zero);
        if(!call_stat)goto done;
    }
    result=PyObject_CallFunctionObjArgs(constructor,index,one,call_stat,zero,index,format,payload,quality,NULL);
done:
    Py_XDECREF(quality);Py_XDECREF(rich);Py_XDECREF(sacch);Py_XDECREF(mode);Py_XDECREF(missed);
    Py_XDECREF(bits);Py_XDECREF(one);Py_XDECREF(zero);Py_XDECREF(three);Py_XDECREF(call_stat);return result;
}
