/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#pragma once
#include "eye_window.hpp"
#include <algorithm>
#include <cmath>
namespace t98::eye_model {
constexpr double STALE_SEC=1.2,CALL_HOLD_SEC=2.0,FADE_PER_TICK=.80;
constexpr size_t HISTORY_CALLS=12,MIN_CALL_FRAMES=1;
inline bool live(const EyeTile& t,double now){return t.updated>=0&&now-t.updated<=STALE_SEC;}
// Bridge short gaps between card/sync updates without alternating live and held views.
inline bool calling(const EyeTile& t,double now){return now<=t.call_until&&(t.call.has_value()||(t.figures&&t.figures->active));}
inline void feed(EyeTile& t,const uint8_t* image,int width,int height,const EyeFigures& figures,double now,float persistence,double wall_now) {
    if(!figures.active&&(t.call||!t.history.empty()))return;
    if(figures.active)t.call_until=now+CALL_HOLD_SEC;
    const size_t n=static_cast<size_t>(width)*height;
    if(t.acc.size()!=n||t.width!=width||t.height!=height){t.acc.assign(image,image+n);t.width=width;t.height=height;}
    else {
        // Persistence is defined per 250 ms, independent of producer frequency.
        const float retained=std::pow(persistence,static_cast<float>(std::max(0.,now-t.updated)/.25));
        for(size_t i=0;i<n;++i)t.acc[i]=t.acc[i]*retained+image[i]*(1-retained);
    }
    t.figures=figures;t.updated=now;t.dirty=true;
    if(figures.active) {
        const double w=wall_now;
        if(!t.call||t.call->sum.size()!=n){t.call=EyeCall{};t.call->sum.assign(n,0.f);t.call->started=w;}
        for(size_t i=0;i<n;++i)t.call->sum[i]+=image[i];
        t.call->opens.push_back(figures.open);t.call->spreads.push_back(figures.spread);t.call->offsets.push_back(figures.offset_hz);
        t.call->last=w;
    }
}
// Interpolate the live image at render cadence instead of replacing it on packet arrival.
inline bool smooth(EyeTile& t,double now) {
    if(t.displayed.size()!=t.acc.size()){t.displayed=t.acc;t.rendered_at=now;return true;}
    const float blend=static_cast<float>(1-std::exp(-std::max(0.,now-t.rendered_at)/.08));
    t.rendered_at=now;
    bool changed=false;
    for(size_t i=0;i<t.acc.size();++i){
        const float delta=t.acc[i]-t.displayed[i];
        if(std::abs(delta)>.05f){t.displayed[i]+=delta*blend;changed=true;}
        else if(delta!=0){t.displayed[i]=t.acc[i];changed=true;}
    }
    return changed;
}
inline float median(std::vector<float> v){std::sort(v.begin(),v.end());const size_t m=v.size()/2;return v.size()%2?v[m]:(v[m-1]+v[m])*.5f;}
// Keep even a short call with a single valid image.
inline bool finish(EyeTile& t,double now,int& next_id) {
    if(!t.call||calling(t,now))return false;
    EyeCall call=std::move(*t.call);t.call.reset();
    if(call.opens.size()<MIN_CALL_FRAMES)return false;
    auto record=std::make_shared<EyeRecord>();
    record->id=next_id++;record->width=t.width;record->height=t.height;record->frames=static_cast<int>(call.opens.size());
    const float peak=*std::max_element(call.sum.begin(),call.sum.end());
    record->image.resize(call.sum.size());
    for(size_t i=0;i<call.sum.size();++i)record->image[i]=peak<=0?0:static_cast<uint8_t>(std::lround(std::clamp(call.sum[i]/peak,0.f,1.f)*255));
    record->started=call.started-.25;record->ended=call.last;   // the call started about one image before its first eye
    record->open=median(call.opens);record->spread=median(call.spreads);record->offset_hz=median(call.offsets);
    record->open_min=*std::min_element(call.opens.begin(),call.opens.end());record->open_max=*std::max_element(call.opens.begin(),call.opens.end());
    t.history.push_back(record);if(t.history.size()>HISTORY_CALLS)t.history.pop_front();
    return true;
}
inline void fade(EyeTile& t,double now) {
    if(t.acc.empty()||live(t,now)||calling(t,now))return;
    if(*std::max_element(t.acc.begin(),t.acc.end())<2.f){t.acc.clear();t.dirty=true;return;}
    for(float& v:t.acc)v*=static_cast<float>(FADE_PER_TICK);
    t.dirty=true;
}
}
