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

/* Fixed scope stacks own managers and unbound special methods. Each exit gets
 * its active exception state, exactly like nested Python with statements. */
typedef struct {PyObject* manager;PyObject* exit;} Scope;
typedef struct {Scope items[3];unsigned count;} Scopes;
static int finish(Scopes* scopes){
    while(scopes->count){
        Scope scope=scopes->items[--scopes->count];
        PyObject *type=NULL,*value=NULL,*tb=NULL,*result;
        PyObject *old_type=NULL,*old_value=NULL,*old_tb=NULL;int suppressed;
        PyErr_Fetch(&type,&value,&tb);
        if(type){
            PyErr_NormalizeException(&type,&value,&tb);
            PyErr_GetExcInfo(&old_type,&old_value,&old_tb);
            Py_XINCREF(type);Py_XINCREF(value);Py_XINCREF(tb);PyErr_SetExcInfo(type,value,tb);
        }
        result=PyObject_CallFunctionObjArgs(scope.exit,scope.manager,type?type:Py_None,value?value:Py_None,tb?tb:Py_None,NULL);
        if(type)PyErr_SetExcInfo(old_type,old_value,old_tb);
        Py_DECREF(scope.exit);Py_DECREF(scope.manager);
        if(!result){Py_XDECREF(type);Py_XDECREF(value);Py_XDECREF(tb);continue;}
        suppressed=PyObject_IsTrue(result);Py_DECREF(result);
        if(type&&suppressed==0){PyErr_Restore(type,value,tb);continue;}
        Py_XDECREF(type);Py_XDECREF(value);Py_XDECREF(tb);
    }
    return !PyErr_Occurred();
}
static PyObject* enter(Scopes* scopes,PyObject* manager){
    PyObject *type,*exit,*method,*value;if(!manager)return NULL;
    type=PyObject_Type(manager);if(!type){Py_DECREF(manager);return NULL;}
    method=PyObject_GetAttrString(type,"__enter__");
    exit=method?PyObject_GetAttrString(type,"__exit__"):NULL;Py_DECREF(type);
    if(!method||!exit){Py_XDECREF(method);Py_XDECREF(exit);Py_DECREF(manager);return NULL;}
    value=PyObject_CallFunctionObjArgs(method,manager,NULL);Py_DECREF(method);
    if(!value){Py_DECREF(exit);Py_DECREF(manager);return NULL;}
    scopes->items[scopes->count].manager=manager;scopes->items[scopes->count].exit=exit;++scopes->count;
    return value;
}
static int discard(PyObject* value){if(!value)return 0;Py_DECREF(value);return 1;}

PyObject* receiver_repair_execute(PyObject* self,PyObject* args){
    PyObject *paths,*key,*options,*packet,*api,*raw_path,*edu_path,*wav_path;
    Scopes outer={0},inner={0};
    PyObject *sources=NULL,*pool=NULL,*samples=NULL,*decoder=NULL,*settings=NULL;
    PyObject *wav_stage=NULL,*edu_stage=NULL,*backup=NULL,*raw=NULL,*source=NULL,*pair=NULL,*metadata=NULL,*output=NULL;
    PyObject *header=NULL,*job=NULL,*gain=NULL,*constructor=NULL,*empty=NULL,*kwargs=NULL,*value=NULL,*result=NULL;
    int truth;(void)self;
    if(!PyArg_ParseTuple(args,"OOOOO",&paths,&key,&options,&packet,&api))return NULL;
    if(!PyTuple_Check(paths)||PyTuple_Size(paths)!=3){PyErr_SetString(PyExc_ValueError,"Expected three repair paths");return NULL;}
    raw_path=PyTuple_GetItem(paths,0);edu_path=PyTuple_GetItem(paths,1);wav_path=PyTuple_GetItem(paths,2);
    sources=enter(&outer,PyObject_CallMethod(api,"SourceSnapshot","(O)",paths));if(!sources)goto done;
    pool=enter(&outer,PyObject_CallMethod(api,"StageFiles",NULL));if(!pool)goto done;
    samples=PyObject_CallMethod(api,"wave_frames","(O)",wav_path);if(!samples)goto done;
    if(samples==Py_None){Py_CLEAR(samples);samples=PyObject_CallMethod(api,"reference_wave_frames","(O)",wav_path);if(!samples)goto done;}
    constructor=PyObject_GetAttrString(api,"VoicePlayback");gain=PyObject_GetAttrString(api,"gain");
    empty=PyTuple_New(0);kwargs=PyDict_New();if(!constructor||!gain||!empty||!kwargs)goto done;
    if(PyDict_SetItemString(kwargs,"agc_gain",gain)<0)goto done;
    decoder=PyObject_Call(constructor,empty,kwargs);if(!decoder||PyObject_SetAttrString(decoder,"secret",Py_True)<0)goto done;
    settings=PyDict_New();if(!settings||PyDict_Merge(settings,options,1)<0||PyDict_SetItemString(settings,"listen_preserve_audio",Py_False)<0)goto done;
    wav_stage=PyObject_CallMethod(pool,"stage","(O)",wav_path);if(!wav_stage)goto done;
    edu_stage=PyObject_CallMethod(pool,"stage","(O)",edu_path);if(!edu_stage)goto done;
    raw=enter(&inner,PyObject_CallMethod(api,"raw_source","(O)",raw_path));if(!raw)goto done;
    source=enter(&inner,PyObject_CallMethod(api,"text_source","(O)",edu_path));if(!source)goto done;
    pair=enter(&inner,PyObject_CallMethod(api,"repair_outputs","OO",edu_stage,wav_stage));if(!pair)goto done;
    if(PySequence_Size(pair)!=2){if(!PyErr_Occurred())PyErr_SetString(PyExc_ValueError,"Expected metadata and PCM outputs");goto done;}
    metadata=PySequence_GetItem(pair,0);output=PySequence_GetItem(pair,1);if(!metadata||!output)goto done;
    header=PyObject_CallMethod(raw,"read","i",52);if(!header)goto done;
    job=PyObject_CallMethod(api,"RepairJob","OOO",output,header,samples);if(!job)goto done;
    if(!discard(PyObject_CallMethod(output,"setnchannels","i",1))||!discard(PyObject_CallMethod(output,"setsampwidth","i",2))
        ||!discard(PyObject_CallMethod(output,"setframerate","i",8000)))goto done;
    if(!discard(PyObject_CallMethod(api,"run_loop","OOOOOOOOO",source,raw,metadata,output,job,decoder,key,settings,packet)))goto done;
    if(!finish(&inner))goto done;
    value=PyObject_GetAttrString(job,"waited");if(!value)goto done;
    truth=PyObject_IsTrue(value);Py_CLEAR(value);if(truth<0)goto done;
    if(!truth){result=Py_False;Py_INCREF(result);goto done;}
    if(!discard(PyObject_CallMethod(sources,"check",NULL)))goto done;
    backup=PyObject_CallMethod(pool,"stage","(O)",wav_path);if(!backup)goto done;
    value=PyObject_CallMethod(api,"publish","OOOOOO",wav_path,edu_path,wav_stage,edu_stage,backup,pool);if(!value)goto done;
    truth=PyObject_IsTrue(value);Py_CLEAR(value);if(truth<0)goto done;
    if(!truth){
        value=PyObject_CallMethod(api,"reference_publish","OOOOOO",wav_path,edu_path,wav_stage,edu_stage,backup,pool);
        if(!value)goto done;Py_CLEAR(value);
    }
    result=Py_True;Py_INCREF(result);
done:
    if(!finish(&inner)){Py_CLEAR(result);}
    if(!finish(&outer)){Py_CLEAR(result);}
    Py_XDECREF(sources);Py_XDECREF(pool);Py_XDECREF(samples);Py_XDECREF(decoder);Py_XDECREF(settings);
    Py_XDECREF(wav_stage);Py_XDECREF(edu_stage);Py_XDECREF(backup);Py_XDECREF(raw);Py_XDECREF(source);
    Py_XDECREF(pair);Py_XDECREF(metadata);Py_XDECREF(output);Py_XDECREF(header);Py_XDECREF(job);
    Py_XDECREF(gain);Py_XDECREF(constructor);Py_XDECREF(empty);Py_XDECREF(kwargs);Py_XDECREF(value);
    if(!result&&!PyErr_Occurred())Py_RETURN_NONE;return result;
}
