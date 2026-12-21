/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#include "rf_select.h"
#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <deque>
#include <limits>
#include <mutex>
#include <stdexcept>
#include <string>
#include <vector>
extern "C" {
#include "protocol_core.h"
}
namespace {
constexpr int N=192, RECENT=40, MAX_PACKET=24+8*N;
constexpr unsigned SYNC=1, INVERTED=128, FLY=16, LOOKBACK=32, DUAL=256, BACKFILL=512;
unsigned u16(const uint8_t* p) { return p[0] | unsigned(p[1])<<8; }
uint64_t u64(const uint8_t* p) { uint64_t x=0; for(int i=0;i<8;++i) x|=uint64_t(p[i])<<(8*i); return x; }
void w16(uint8_t* p,unsigned x) { p[0]=uint8_t(x);p[1]=uint8_t(x>>8); }
void w64(uint8_t* p,uint64_t x) { for(int i=0;i<8;++i)p[i]=uint8_t(x>>(8*i)); }
using Bytes=std::vector<uint8_t>;
int hard(uint8_t b) { const int v=int(int8_t(b));return v <= -32 ? -3 : v <= 0 ? -1 : v <= 32 ? 1 : 3; }
bool identity(const uint8_t* p,int polarity,std::array<int,2>& id) {
    float symbols[N];uint8_t bits[PC_FRAME_BITS];double soft[PC_FRAME_BITS];PcRich rich;PcSacch sacch;
    for(int i=0;i<N;++i)symbols[i]=int8_t(p[i]) / 16.f * polarity;
    pc_frame_float(symbols,bits,soft);pc_rich(bits+PC_RICH,&rich);
    if(!rich.parity_ok||rich.f!=1||pc_sacch(bits+PC_SACCH,soft+PC_SACCH,&sacch)<0||!sacch.crc_ok)return false;
    id={sacch.user_code,sacch.maker_code};return true;
}
double median(std::vector<double> v) { if(v.empty())return 0;std::sort(v.begin(),v.end());const auto n=v.size();return n%2?v[n/2]:(v[n/2-1]+v[n/2])/2; }
struct Clock {
    struct Pair {double t,offset;};std::deque<Pair> pairs;std::vector<Pair> jumps;bool ready=false;double slope=0,intercept=0;uint64_t resets=0;
    double map(double t)const{return t+slope*t+intercept;}
    void fit(double rate) {
        if(pairs.empty()){ready=false;return;}const double latest=pairs.back().t;
        std::vector<double> times,offsets;for(auto p:pairs)if(latest-p.t<=1200*rate){times.push_back(p.t);offsets.push_back(p.offset);}
        slope=0;intercept=median(offsets);ready=true;
        if(times.size()>=10&&*std::max_element(times.begin(),times.end())-*std::min_element(times.begin(),times.end())>=120*rate){
            double x=0,y=0,xx=0,xy=0;for(size_t i=0;i<times.size();++i){x+=times[i]-latest;y+=offsets[i];}x/=times.size();y/=times.size();
            for(size_t i=0;i<times.size();++i){const double d=times[i]-latest-x;xx+=d*d;xy+=d*(offsets[i]-y);}if(xx>0){slope=xy/xx;intercept=y-slope*(x+latest);}
        }
    }
    void add(double second,double first,double frame,double rate) {
        const double offset=first-second;
        if(ready&&std::abs(offset-(map(second)-second))>.25*frame){
            jumps.erase(std::remove_if(jumps.begin(),jumps.end(),[&](Pair p){return std::abs(p.offset-offset)>.05*frame;}),jumps.end());
            jumps.push_back({second,offset});if(jumps.size()>=3){pairs.assign(jumps.begin(),jumps.end());jumps.clear();++resets;fit(rate);}return;
        }
        jumps.clear();pairs.push_back({second,offset});if(pairs.size()>400)pairs.pop_front();fit(rate);
    }
};
struct Recent {double wall,at;std::array<uint8_t,N> samples;};
struct Slot {double at,created;std::array<Bytes,2> packets;};
struct Channel {
    std::vector<Slot> pending;std::deque<std::array<uint8_t,N>> sent;
    std::array<std::deque<Recent>,2> recent;std::array<double,2> progress{{0,0}};
    double detected=std::numeric_limits<double>::quiet_NaN();uint64_t last_ns=0,lookback=0;bool has_lookback=false;
};
}
struct RfSelector {
    std::recursive_mutex mutex;int channels;double rate,frame;bool diversity;RfsSend send;void* context;
    std::vector<Channel> state;Clock clock;uint32_t sequence=0;uint64_t counts[5]{};std::string error;bool enabled[2]={true,true};
    RfSelector(int n,double r,bool d,RfsSend fn,void* ctx):channels(n),rate(r),frame(.08*r),diversity(d),send(fn),context(ctx),state(n){}
    int emit(Bytes p,double at) {const auto seq=sequence++;for(int i=0;i<4;++i)p[4+i]=uint8_t(seq>>(8*i));return send(p.data(),p.size(),at,context);}
    bool late(Channel& c,const Bytes& p,double at) {
        if(!(u16(p.data()+18)&BACKFILL))return false;
        bool found=std::isfinite(c.detected)&&at<=c.detected+.4*frame;
        if(!found){std::array<int,2> id;const int polarity=u16(p.data()+18)&INVERTED?-1:1;
            if(identity(p.data()+24,polarity,id))for(const auto& old:c.sent){int same=0;for(int i=0;i<N;++i)same+=hard(p[24+i])==hard(old[i]);std::array<int,2> other;
                if(same>=.85*N&&identity(old.data(),polarity,other)&&id==other){found=true;break;}}
        }
        if(found)++counts[4];return found;
    }
    void learn(int source,Channel& c,const Bytes& p,double at,double wall) {
        bool any=false;for(int i=0;i<N;++i)any|=p[24+i]!=0;if(!any)return;
        int best=-1;double matched=0;
        for(const auto& other:c.recent[1-source])if(wall-other.wall<=3){int same=0;for(int i=0;i<N;++i)same+=hard(p[24+i])==hard(other.samples[i]);if(same>=.9*N&&same>best){best=same;matched=other.at;}}
        if(best>=0)clock.add(source?at:matched,source?matched:at,frame,rate);
        Recent entry;entry.wall=wall;entry.at=at;std::copy_n(p.data()+24,N,entry.samples.data());c.recent[source].push_back(entry);if(c.recent[source].size()>RECENT)c.recent[source].pop_front();
    }
    int offer(int source,Bytes p,double at,bool has_at,double wall) {
        const int ch=int(u16(p.data()+16))-1;auto& c=state[ch];const auto flags=u16(p.data()+18);
        if(flags&LOOKBACK){const auto ns=u64(p.data()+8);if(c.has_lookback&&std::abs(double(ns)-double(c.lookback))<1e9)return 1;c.lookback=ns;c.has_lookback=true;return emit(std::move(p),std::numeric_limits<double>::quiet_NaN());}
        if(!has_at)return source==0?emit(std::move(p),std::numeric_limits<double>::quiet_NaN()):1;
        if(diversity){learn(source,c,p,at,wall);if(source){if(!clock.ready){++counts[3];return 1;}at=clock.map(at);}}
        if(late(c,p,at))return 1;
        for(auto& slot:c.pending)if(std::abs(slot.at-at)<=.4*frame&&slot.packets[source].empty()){slot.packets[source]=std::move(p);return 1;}
        if(c.pending.size()>=128)throw std::runtime_error("frame selection queue overflow");
        Slot slot;slot.at=at;slot.created=wall;slot.packets[source]=std::move(p);c.pending.push_back(std::move(slot));
        std::stable_sort(c.pending.begin(),c.pending.end(),[](const Slot&a,const Slot&b){return a.at<b.at;});return 1;
    }
    bool ready(const Channel& c,const Slot& slot,double now,double wall)const {
        const int missing=slot.packets[0].empty()?0:slot.packets[1].empty()?1:-1;if(missing<0)return true;
        if(!enabled[missing])return true;
        if(diversity){if(missing==1&&!clock.ready)return true;if(wall-slot.created>=.6)return true;const double floor=missing?clock.map(c.progress[1]):c.progress[0];return floor>=slot.at+.4*frame;}
        return c.progress[missing]>=slot.at+1.5*frame||now-slot.at>=.5*rate+frame;
    }
    int output(Channel& c,Slot slot) {
        bool detected=false;for(const auto& p:slot.packets)if(!p.empty()&&!(u16(p.data()+18)&FLY))detected=true;
        const int gap=std::isfinite(c.detected)?int(std::nearbyint((slot.at-c.detected)/frame)):-100;
        int missed=detected?(gap>1&&gap<=13?gap-1:0):gap;
        if(!detected&&(gap<1||gap>12))return 1;
        const Bytes* first=nullptr;
        for(const auto& p:slot.packets)if(!p.empty()&&bool(u16(p.data()+18)&FLY)!=detected){if(!first)first=&p;missed=std::min(missed,int(u16(p.data()+22)));}
        if(!first)return 1;if(detected)c.detected=slot.at;
        Bytes out=*first;unsigned flags=(u16(out.data()+18)&~(SYNC|FLY))|(detected?SYNC:FLY);
        if(!slot.packets[0].empty()&&!slot.packets[1].empty()&&((u16(slot.packets[0].data()+18)^u16(slot.packets[1].data()+18))&INVERTED)==0){
            out.resize(24);out.insert(out.end(),slot.packets[0].begin()+24,slot.packets[0].end());out.insert(out.end(),slot.packets[1].begin()+24,slot.packets[1].end());flags|=DUAL;++counts[0];
        }else ++counts[first==&slot.packets[0]?1:2];
        if(out.size()>MAX_PACKET)throw std::runtime_error("too many frame candidates");
        for(size_t at=24;at+N<=out.size();at+=N){std::array<uint8_t,N> saved;std::copy_n(out.data()+at,N,saved.data());c.sent.push_back(saved);if(c.sent.size()>RECENT)c.sent.pop_front();}
        const auto ns=std::max(u64(first->data()+8),c.last_ns+1);c.last_ns=ns;w64(out.data()+8,ns);w16(out.data()+18,flags);w16(out.data()+20,unsigned(out.size()-24));w16(out.data()+22,unsigned(missed));
        return emit(std::move(out),slot.at);
    }
};
extern "C" {
static std::recursive_mutex fft_mutex;
void rfs_fft_lock(void){fft_mutex.lock();}
void rfs_fft_unlock(void){fft_mutex.unlock();}
void rfs_enable_source(RfSelector*s,int source,int enabled){if(!s||source<0||source>1)return;std::lock_guard<std::recursive_mutex> lock(s->mutex);s->enabled[source]=enabled!=0;}
RfSelector* rfs_create(int n,double r,int diversity,RfsSend fn,void* context){try{if(n<=0||n>512||!std::isfinite(r)||r<=0||!fn)return nullptr;static std::once_flag tables;std::call_once(tables,[]{float f[N]{};uint8_t bits[N*2];double soft[N*2];pc_frame_float(f,bits,soft);});return new RfSelector(n,r,diversity!=0,fn,context);}catch(...){return nullptr;}}
void rfs_destroy(RfSelector*s){delete s;}
int rfs_offer(RfSelector*s,int source,const uint8_t*p,size_t n,double at,int has_at,double wall){if(!s)return 0;std::lock_guard<std::recursive_mutex> lock(s->mutex);try{
    if(source<0||source>1||!p||n<24+N||n>MAX_PACKET||u16(p)!=1||u16(p+2)!=1||u16(p+20)!=n-24||(n-24)%N||u16(p+16)<1||int(u16(p+16))>s->channels||!std::isfinite(wall)||(has_at&&!std::isfinite(at)))throw std::runtime_error("invalid frame selector input");
    return s->offer(source,Bytes(p,p+n),at,has_at!=0,wall);
}catch(const std::exception&e){s->error=e.what();return 0;}}
void rfs_progress(RfSelector*s,int source,int ch,double floor){if(!s||source<0||source>1||ch<0||ch>=s->channels||!std::isfinite(floor))return;std::lock_guard<std::recursive_mutex> lock(s->mutex);s->state[ch].progress[source]=floor;}
int rfs_flush(RfSelector*s,double now,double wall,int final){if(!s)return 0;std::lock_guard<std::recursive_mutex> lock(s->mutex);try{for(auto&c:s->state)while(!c.pending.empty()&&(final||s->ready(c,c.pending.front(),now,wall))){auto slot=std::move(c.pending.front());c.pending.erase(c.pending.begin());if(!s->output(c,std::move(slot)))return 0;}return 1;}catch(const std::exception&e){s->error=e.what();return 0;}}
void rfs_reset(RfSelector*s){if(!s)return;std::lock_guard<std::recursive_mutex> lock(s->mutex);for(auto&c:s->state){c.pending.clear();c.sent.clear();c.detected=std::numeric_limits<double>::quiet_NaN();for(auto&r:c.recent)r.clear();}}
double rfs_floor(RfSelector*s,int ch){if(!s||ch<0||ch>=s->channels)return 0;std::lock_guard<std::recursive_mutex> lock(s->mutex);auto&c=s->state[ch];double floor=std::min(c.progress[0],c.progress[1])-1.5*s->frame;return c.pending.empty()?floor:std::min(floor,c.pending.front().at);}
void rfs_stats(RfSelector*s,uint64_t*counts,double*mapping){if(!s)return;std::lock_guard<std::recursive_mutex> lock(s->mutex);if(counts){std::copy_n(s->counts,5,counts);counts[5]=s->clock.pairs.size();counts[6]=s->clock.resets;}if(mapping){mapping[0]=s->clock.ready;mapping[1]=s->clock.slope;mapping[2]=s->clock.intercept;}}
const char* rfs_error(RfSelector*s){return s?s->error.c_str():"frame selector allocation failed";}
}
