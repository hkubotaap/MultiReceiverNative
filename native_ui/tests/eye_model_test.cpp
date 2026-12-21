/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "eye_model.hpp"
#include <stdexcept>
#include <iostream>
using namespace t98;
using namespace t98::eye_model;
static void require(bool value){if(!value)throw std::runtime_error("eye model regression");}
int main(){
    EyeTile smooth_tile;
    smooth_tile.acc={0,255};
    require(smooth(smooth_tile,0));
    smooth_tile.acc={255,0};
    require(smooth(smooth_tile,.016));
    require(smooth_tile.displayed[0]>0&&smooth_tile.displayed[0]<100);
    require(smooth_tile.displayed[1]>155&&smooth_tile.displayed[1]<255);
    for(int i=2;i<100;++i)smooth(smooth_tile,i*.016);
    require(smooth_tile.displayed==smooth_tile.acc);
    EyeTile slow,fast;
    const uint8_t black[]={0},white[]={255};
    const EyeFigures active{70,5,20,4.5f,true};
    feed(slow,black,1,1,active,0,.6f,1000);
    feed(fast,black,1,1,active,0,.6f,1000);
    feed(slow,white,1,1,active,.25,.6f,1000.25);
    for(int i=1;i<=5;++i)feed(fast,white,1,1,active,i*.05,.6f,1000+i*.05);
    require(std::abs(slow.acc[0]-fast.acc[0])<.001f);
    EyeTile t;
    const uint8_t image[]={10,40,80,255},noise[]={0,0,0,0};
    const EyeFigures signal{70,5,20,4.5f,true},idle{0,90,0,4.5f,false};
    int next=1;
    feed(t,image,2,2,signal,10,.6f,1000);
    require(t.call&&t.call->opens.size()==1&&calling(t,10));
    const auto previous=t.acc;
    feed(t,noise,2,2,idle,10.25,.6f,1000.25);
    fade(t,11.5);
    require(t.acc==previous&&calling(t,11.5)&&!finish(t,11.5,next));
    require(finish(t,12.1,next)&&t.history.size()==1);
    require(t.history.back()->frames==1&&t.history.back()->image[3]==255);
    feed(t,noise,2,2,idle,13,.6f,1003);
    require(t.history.size()==1&&t.acc==previous);
    feed(t,image,2,2,signal,20,.6f,1010);
    feed(t,image,2,2,signal,20.25,.6f,1010.25);
    require(t.call->opens.size()==2&&!finish(t,21.5,next));
    require(finish(t,22.5,next)&&t.history.size()==2);
    for(int i=0;i<15;++i){feed(t,image,2,2,signal,30+i*3,.6f,1020+i*3);require(finish(t,32.1+i*3,next));}
    require(t.history.size()==12&&t.history.back()->id==17);
    std::cout<<"eye history, short calls and gap stability passed\n";
}
