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
#include <stdint.h>

typedef struct {char* data;size_t size,capacity;} Writer;
typedef struct Parent {PyObject* object;const struct Parent* previous;} Parent;
static int append(Writer* w,const char* data,size_t n){
    size_t required,capacity;char* next;
    if(n>(size_t)PY_SSIZE_T_MAX-w->size){PyErr_NoMemory();return 0;}
    required=w->size+n;
    if(required>w->capacity){
        capacity=w->capacity?w->capacity:256;
        while(capacity<required){if(capacity>(size_t)PY_SSIZE_T_MAX/2){capacity=required;break;}capacity*=2;}
        next=PyMem_Realloc(w->data,capacity);if(!next){PyErr_NoMemory();return 0;}
        w->data=next;w->capacity=capacity;
    }
    if(n)memcpy(w->data+w->size,data,n);w->size=required;return 1;
}
static int exact(PyObject* value,PyTypeObject* expected){
    PyObject* type=PyObject_Type(value);int match;if(!type)return 0;
    match=type==(PyObject*)expected;Py_DECREF(type);return match;
}
static int quoted(Writer* w,PyObject* value){
    PyObject* bytes=PyUnicode_AsEncodedString(value,"utf-8","surrogatepass");char* data;Py_ssize_t size,i,start=0;int ok=0;
    static const char digits[]="0123456789abcdef";
    if(!bytes)return 0;if(PyBytes_AsStringAndSize(bytes,&data,&size)<0)goto done;
    if(!append(w,"\"",1))goto done;
    for(i=0;i<size;++i){
        unsigned char ch=(unsigned char)data[i];char escape[6]={'\\','u','0','0',0,0};const char* special=0;size_t length=2;
        if(ch=='"')special="\\\"";else if(ch=='\\')special="\\\\";
        else if(ch==8)special="\\b";else if(ch==9)special="\\t";else if(ch==10)special="\\n";
        else if(ch==12)special="\\f";else if(ch==13)special="\\r";
        else if(ch<32){escape[4]=digits[ch>>4];escape[5]=digits[ch&15];special=escape;length=6;}
        if(special){if(!append(w,data+start,(size_t)(i-start))||!append(w,special,length))goto done;start=i+1;}
    }
    ok=append(w,data+start,(size_t)(size-start))&&append(w,"\"",1);
done:Py_DECREF(bytes);return ok;
}
static int numeric(Writer* w,PyObject* value){
    PyObject* repr=PyObject_Repr(value);PyObject* bytes;char* data;Py_ssize_t size;int ok=0;
    if(!repr)return 0;bytes=PyUnicode_AsEncodedString(repr,"ascii","strict");Py_DECREF(repr);if(!bytes)return 0;
    if(PyBytes_AsStringAndSize(bytes,&data,&size)<0)goto done;
    if(size==3&&!memcmp(data,"nan",3))ok=append(w,"NaN",3);
    else if(size==3&&!memcmp(data,"inf",3))ok=append(w,"Infinity",8);
    else if(size==4&&!memcmp(data,"-inf",4))ok=append(w,"-Infinity",9);
    else ok=append(w,data,(size_t)size);
done:Py_DECREF(bytes);return ok;
}
static int key(Writer* w,PyObject* value){
    if(exact(value,&PyUnicode_Type))return quoted(w,value);
    if(!append(w,"\"",1))return 0;
    if(value==Py_None){if(!append(w,"null",4))return 0;}
    else if(value==Py_True){if(!append(w,"true",4))return 0;}
    else if(value==Py_False){if(!append(w,"false",5))return 0;}
    else if(exact(value,&PyLong_Type)||exact(value,&PyFloat_Type)){if(!numeric(w,value))return 0;}
    else return 0;
    return append(w,"\"",1);
}
static int emit(Writer* w,PyObject* value,const Parent* parent,unsigned depth){
    const Parent* at;Parent current;int dictionary,list,tuple;Py_ssize_t i,size;
    if(depth>256)return 0;
    if(value==Py_None)return append(w,"null",4);
    if(value==Py_True)return append(w,"true",4);
    if(value==Py_False)return append(w,"false",5);
    if(exact(value,&PyUnicode_Type))return quoted(w,value);
    if(exact(value,&PyLong_Type)||exact(value,&PyFloat_Type))return numeric(w,value);
    dictionary=exact(value,&PyDict_Type);list=exact(value,&PyList_Type);tuple=exact(value,&PyTuple_Type);
    if(!dictionary&&!list&&!tuple)return 0;
    for(at=parent;at;at=at->previous)if(at->object==value)return 0;
    current.object=value;current.previous=parent;
    if(Py_EnterRecursiveCall(" while encoding JSON"))return 0;
    if(!append(w,dictionary?"{":"[",1))goto failed;
    if(dictionary){
        Py_ssize_t position=0;PyObject *k,*v;int first=1;
        while(PyDict_Next(value,&position,&k,&v)){
            if(!first&&!append(w,", ",2))goto failed;first=0;
            if(!key(w,k)||!append(w,": ",2)||!emit(w,v,&current,depth+1))goto failed;
        }
    }else{
        size=list?PyList_Size(value):PyTuple_Size(value);if(size<0)goto failed;
        for(i=0;i<size;++i){PyObject* item=list?PyList_GetItem(value,i):PyTuple_GetItem(value,i);
            if(!item||(i&&!append(w,", ",2))||!emit(w,item,&current,depth+1))goto failed;
        }
    }
    if(!append(w,dictionary?"}":"]",1))goto failed;
    Py_LeaveRecursiveCall();return 1;
failed:Py_LeaveRecursiveCall();return 0;
}
PyObject* receiver_json_dumps(PyObject* self,PyObject* value){
    Writer w={0};PyObject* result;int ok;(void)self;
    ok=emit(&w,value,0,0);
    if(ok)result=PyUnicode_DecodeUTF8(w.data,(Py_ssize_t)w.size,"surrogatepass");
    else if(PyErr_Occurred())result=0;
    else {result=Py_NotImplemented;Py_INCREF(result);}
    PyMem_Free(w.data);return result;
}
