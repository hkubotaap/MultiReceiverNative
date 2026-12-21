/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
// JSON-lines radio bench helper. PortAudio is loaded directly; no Python runtime.
#include <windows.h>
#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstdint>
#include <filesystem>
#include <future>
#include <iostream>
#include <map>
#include <mutex>
#include <string>
#include <vector>
#include "json.hpp"

using json=nlohmann::json;
namespace {
constexpr double PI=3.14159265358979323846;
struct Device { int version; const char* name; int host,inputs,outputs; double low_in,low_out,high_in,high_out,rate; };
struct Host { int version,type; const char* name; int count,input,output; };
struct Params { int device,channels; unsigned long format; double latency; void* extra; };
struct Time { double input,current,output; };
using Callback=int(const void*,void*,unsigned long,const Time*,unsigned long,void*);
struct Audio {
    HMODULE dll=nullptr; bool initialized=false;
    int (*init)(); int (*term)(); int (*count)(); const Device* (*info)(int); const Host* (*host)(int);
    int (*default_in)(); int (*default_out)(); const char* (*error)(int);
    int (*open)(void**,const Params*,const Params*,double,unsigned long,unsigned long,Callback*,void*);
    int (*start)(void*); int (*abort)(void*); int (*close)(void*); int (*active)(void*);
    void load(const std::wstring& path) {
        if(dll){FreeLibrary(dll);dll=nullptr;}
        dll=LoadLibraryW(path.c_str()); if(!dll)throw std::runtime_error("PortAudio DLLを読み込めません");
#define LOAD(member,name) member=reinterpret_cast<decltype(member)>(GetProcAddress(dll,name)); if(!member)throw std::runtime_error("PortAudio APIがありません: " name)
        LOAD(init,"Pa_Initialize"); LOAD(term,"Pa_Terminate"); LOAD(count,"Pa_GetDeviceCount");
        LOAD(info,"Pa_GetDeviceInfo"); LOAD(host,"Pa_GetHostApiInfo"); LOAD(default_in,"Pa_GetDefaultInputDevice");
        LOAD(default_out,"Pa_GetDefaultOutputDevice"); LOAD(error,"Pa_GetErrorText"); LOAD(open,"Pa_OpenStream");
        LOAD(start,"Pa_StartStream"); LOAD(abort,"Pa_AbortStream"); LOAD(close,"Pa_CloseStream"); LOAD(active,"Pa_IsStreamActive");
#undef LOAD
        check(init()); initialized=true;
    }
    void check(int code) {if(code<0)throw std::runtime_error(error(code));}
    ~Audio(){if(initialized)term();if(dll)FreeLibrary(dll);}
};
std::string lower(std::string s){for(char& c:s)if(c>='A'&&c<='Z')c+=32;return s;}
std::string trim(std::string s){auto a=s.find_first_not_of(" \t\r\n"),b=s.find_last_not_of(" \t\r\n");return a==s.npos?"":s.substr(a,b-a+1);}
size_t characters(const std::string& s){size_t n=0;for(unsigned char c:s)if((c&192)!=128)++n;return n;}
bool alias(const std::string& name){const auto n=lower(name);for(const char* x:{"サウンド マッパー","sound mapper","プライマリ サウンド","primary sound"})if(n.find(x)!=n.npos)return true;return false;}
bool same_endpoint(std::string a,std::string b){a=lower(trim(a));b=lower(trim(b));
    // Count characters, rather than UTF-8 bytes, for the original eight-character threshold.
    auto chars=[](const std::string& s){size_t n=0;for(unsigned char c:s)if((c&192)!=128)++n;return n;};
    return std::min(chars(a),chars(b))>=8&&(a.find(b)!=a.npos||b.find(a)!=b.npos||a.compare(0,std::min(a.size(),b.size()),b,0,std::min(a.size(),b.size()))==0);
}
struct Meter {
    std::mutex lock; double peak=0,square=0; uint64_t count=0,clipped=0;
    void feed(const float* x,size_t n){std::lock_guard<std::mutex> g(lock);for(size_t i=0;i<n;++i){double a=std::abs(x[i]);peak=std::max(peak,a);square+=double(x[i])*x[i];clipped+=a>=.999f;}count+=n;}
    std::string read(){std::lock_guard<std::mutex> g(lock);if(!count)return "";
        auto db=[](double x){return x>0?20*std::log10(x):-120.;};char text[200];
        std::snprintf(text,sizeof text,"ピーク %.1f dBFS  平均 %.1f dBFS",db(peak),db(std::sqrt(square/count)));
        std::string out=text;if(clipped){std::snprintf(text,sizeof text,"  クリップ %.2f %%",100.*clipped/count);out+=text;}
        peak=square=0;count=clipped=0;return out;
    }
};
std::vector<float> vowel(int rate,int seconds,double level){
    const size_t n=size_t(rate)*seconds;std::vector<double> wave(n);double phase=0,peak=0;
    for(size_t i=0;i<n;++i){const double f0=140*(1+.03*std::sin(2*PI*5.5*i/rate));phase+=2*PI*f0/rate;
        for(int h=1;h<60;++h){double f=h*f0;if(f>=std::min(3800.,rate/2.-200))break;
            double gain=0;for(auto cw:{std::pair{800.,90.},std::pair{1200.,110.},std::pair{2600.,160.}})gain+=std::exp(-.5*std::pow((f-cw.first)/cw.second,2));
            wave[i]+=gain/std::sqrt(double(h))*std::sin(h*phase);
        }
        const size_t fade=std::min(n/2,size_t(.02*rate));
        if(fade>1){if(i<fade)wave[i]*=double(i)/(fade-1);if(i>=n-fade)wave[i]*=double(n-1-i)/(fade-1);}
        peak=std::max(peak,std::abs(wave[i]));
    }
    const double gain=std::pow(10.,level/20)/std::max(peak,1e-12);std::vector<float> out(n);
    for(size_t i=0;i<n;++i)out[i]=float(wave[i]*gain);return out;
}
struct Stream {
    Audio& pa; void* handle=nullptr; bool output=false;int channels=1,column=0,rate=48000;
    size_t position=0;std::vector<float> signal;Meter meter;std::mutex lock;
    explicit Stream(Audio& p):pa(p){}
    static int callback(const void* input,void* output,unsigned long frames,const Time*,unsigned long,void* ctx){
        auto& s=*static_cast<Stream*>(ctx);
        if(s.output){auto* out=static_cast<float*>(output);std::lock_guard<std::mutex> g(s.lock);
            const size_t n=std::min(size_t(frames),s.signal.size()-s.position);
            std::copy_n(s.signal.data()+s.position,n,out);std::fill(out+n,out+frames,0.f);s.meter.feed(out,n);s.position+=n;
            return n<frames?1:0;
        }
        const auto* in=static_cast<const int16_t*>(input);
        // Fixed-size scratch; no allocation in the input callback.
        float samples[256];for(size_t at=0;at<frames;){size_t n=std::min(size_t(256),size_t(frames)-at);
            for(size_t i=0;i<n;++i)samples[i]=in?in[(at+i)*s.channels+s.column]/32768.f:0;
            s.meter.feed(samples,n);at+=n;}return 0;
    }
    double seconds(){std::lock_guard<std::mutex> g(lock);return double(position)/rate;}
    void start(int device){const auto* d=pa.info(device);if(!d)throw std::runtime_error("音声デバイスが見つかりません");
        // sounddevice's existing bench streams use the default "high" latency.
        Params p{device,channels,output?1ul:8ul,output?d->high_out:d->high_in,nullptr};
        pa.check(pa.open(&handle,output?nullptr:&p,output?&p:nullptr,rate,0,0,callback,this));pa.check(pa.start(handle));}
    ~Stream(){if(handle){pa.abort(handle);pa.close(handle);}}
};
struct Bench {
    Audio pa;std::wstring dll;json values=json::object(),inputs=json::array(),outputs=json::array();
    bool visible=false,loading=false;std::string meter_text="—",output_text="—",load_error;
    std::future<void> worker;std::unique_ptr<Stream> meter,sound;
    std::string api(const Device& d){const auto* h=pa.host(d.host);return h&&h->name?h->name:"";}
    std::string key(const Device& d){return std::string(d.name)+"|"+api(d);}
    std::string input_key(){if(!values.value("radio_input",false))return "";auto k=values.value("radio_input_device",std::string("respeaker"));return k.empty()?"default":k;}
    double level(){auto x=values.value("radio_output_level_db",json(-20.));return x.is_number()?x.get<double>():-20.;}
    void wait(){if(worker.valid())worker.get();}
    void devices(){wait();loading=true;visible=true;
        worker=std::async(std::launch::async,[this]{try{if(!pa.initialized)pa.load(dll);}catch(const std::exception& e){load_error=e.what();}});
    }
    void lists(){inputs=json::array({{"使わない（無線機をつないでいない）",""},{"ReSpeaker（自動検出）","respeaker"},{"既定の入力","default"}});
        outputs=json::array({{"（選んでいません）",""}});
        if(pa.initialized)for(int i=0;i<pa.count();++i)if(const auto* d=pa.info(i)){
            json row=json::array({std::string(d->name)+" ("+api(*d)+")",key(*d)});
            if(d->inputs>0)inputs.push_back(row);if(d->outputs>0&&!alias(d->name))outputs.push_back(row);
        }loading=false;
    }
    int resolve(const std::string& wanted,bool output){wait();if(!pa.initialized)throw std::runtime_error(load_error.empty()?"PortAudioを利用できません":load_error);
        if(!output&&wanted=="default")return pa.default_in();
        int found=-1,rank=999;
        for(int i=0;i<pa.count();++i)if(const auto* d=pa.info(i))if((output?d->outputs:d->inputs)>0){
            if(!output&&wanted=="respeaker"){
                if(lower(d->name).find("respeaker")==std::string::npos)continue;
                const auto a=api(*d);int r=a=="Windows WASAPI"?0:a=="MME"?1:a=="Windows DirectSound"?2:a=="Windows WDM-KS"?3:4;
                if(r<rank){found=i;rank=r;}
            }else if(key(*d)==wanted)return i;
        }
        if(found>=0)return found;
        if(wanted=="respeaker")throw std::runtime_error("ReSpeakerが見つかりません（USBの接続を確認してください）");
        throw std::runtime_error(std::string(output?"音声出力が見つかりません: ":"音声入力が見つかりません: ")+wanted.substr(0,wanted.find('|')));
    }
    json frequencies(){json out=json::array({{"受信したRALCWIの通話すべて",0}});std::map<int,int64_t> sorted;
        const auto fs=values.value("frequencies",json::object()),labels=values.value("labels",json::object());
        for(auto it=fs.begin();it!=fs.end();++it)sorted[std::stoi(it.key())]=it.value().get<int64_t>();
        for(auto [ch,f]:sorted){char text[100];std::snprintf(text,sizeof text,"  %.5f MHz",f/1e6);char fallback[24];std::snprintf(fallback,sizeof fallback,"CH%02d",ch);
            out.push_back({labels.value(std::to_string(ch),std::string(fallback))+text,f});}
        const auto wanted=values.value("radio_input_frequency",int64_t(0));bool exists=false;for(auto& row:out)exists|=row[1]==wanted;
        if(wanted&&!exists){char text[100];std::snprintf(text,sizeof text,"%.5f MHz（現在の受信範囲外）",wanted/1e6);out.push_back({text,wanted});}return out;
    }
    json status(){if(!visible)return {{"open",false}};if(loading)return {{"open",false},{"loading",true}};
        auto in=inputs,out=outputs;auto selected=input_key();if(values.value("radio_input",false)&&selected.empty())selected="default";
        const std::string selected_out=values.value("radio_output_device",std::string());
        auto missing=[](json& rows,const std::string& k){if(k.empty())return;for(auto& r:rows)if(r[1]==k)return;rows.push_back({k.substr(0,k.find('|'))+"（見つかりません）",k});};missing(in,selected);missing(out,selected_out);
        static const json texts=json::parse(
#include "radio_bench_texts.inc"
        );
        return {{"open",true},{"texts",texts},{"inputs",in},{"input",selected},{"channels",json::array({{"マイク1の生音（研究用・既定）","raw"},{"ReSpeakerの処理済みの音（聞きやすさ優先）","processed"}})},
            {"channel",values.value("radio_input_channel",std::string("raw"))},{"frequencies",frequencies()},{"frequency",values.value("radio_input_frequency",int64_t(0))},
            {"outputs",out},{"output",selected_out},{"level",level()},{"level_range",{-60.,-6.}},{"seconds_range",{1,30}},
            {"meter",bool(meter)},{"meter_text",meter_text},{"playing",bool(sound)},{"output_text",output_text}};
    }
    json setting(const json& req){std::string field=req.value("field",std::string());const auto x=req.value("value",json());
        if(field=="input"||field=="channel"||field=="frequency"){
            auto device=input_key(),channel=values.value("radio_input_channel",std::string("raw"));if(channel.empty())channel="raw";
            auto freq=values.value("radio_input_frequency",int64_t(0));
            if(field=="input"){if(!x.is_string()||characters(x.get_ref<const std::string&>())>512)throw std::runtime_error("Invalid radio input");device=x.get<std::string>();}
            if(field=="channel"){if(x!="raw"&&x!="processed")throw std::runtime_error("Invalid radio input channel");channel=x.get<std::string>();}
            if(field=="frequency"){bool found=false;if(x.is_number_integer())for(auto& row:frequencies())found|=row[1]==x;if(!found)throw std::runtime_error("Invalid radio channel");freq=x.get<int64_t>();}
            return {{"radio_input",!device.empty()},{"radio_input_device",device},{"radio_input_channel",channel},{"radio_input_frequency",freq}};
        }
        if(field=="output"){if(!x.is_string()||characters(x.get_ref<const std::string&>())>512)throw std::runtime_error("Invalid radio output");return {{"radio_output_device",x}};}
        if(field=="level"){if(!x.is_number()||x.get<double>()<-60||x.get<double>()>-6)throw std::runtime_error("Invalid radio output level");return {{"radio_output_level_db",x.get<double>()}};}
        throw std::runtime_error("Invalid radio setting");
    }
    void set_meter(const json& on){if(!on.is_boolean())throw std::runtime_error("Invalid radio meter request");meter.reset();meter_text="—";if(!on.get<bool>())return;
        auto wanted=input_key();if(values.value("radio_input",false)&&wanted.empty())wanted="default";
        if(wanted.empty()){meter_text="入力を選んでください";return;}
        try{int device=resolve(wanted,false);const auto* d=pa.info(device);if(!d)throw std::runtime_error("音声入力が見つかりません");
            auto stream=std::make_unique<Stream>(pa);stream->rate=int(d->rate);
            if(wanted=="respeaker"&&d->inputs>=5){stream->channels=d->inputs;stream->column=values.value("radio_input_channel",std::string("raw"))=="processed"?0:1;}
            stream->start(device);meter=std::move(stream);meter_text="測定中…";
        }catch(const std::exception& e){meter_text="開けません: "+std::string(e.what());}
    }
    void stop(bool input=true,const std::string& message="止めました"){if(sound){sound.reset();output_text=message;}if(input&&meter){meter.reset();meter_text="—";}}
    void test(const json& req){if(req.value("stop",false)){stop(false);return;}
        const auto seconds=req.value("seconds",json());if(!seconds.is_number_integer()||seconds<1||seconds>30)throw std::runtime_error("Invalid test sound length");
        if(sound)throw std::runtime_error("試験音を再生中です。");const auto wanted=values.value("radio_output_device",std::string());
        if(wanted.empty()){output_text="出力を選んでください";return;}
        try{int device=resolve(wanted,true);const auto* d=pa.info(device);const auto* def=pa.info(pa.default_out());
            if(alias(d->name))throw std::runtime_error("この出力（サウンド マッパー／プライマリ サウンド ドライバー）は、PCの既定のスピーカーの別名です。\n受信音声もそこで鳴るため、無線機用には実際の出力（KH3200V-Qなど）を選んでください。");
            if(device==pa.default_out()||(def&&same_endpoint(d->name,def->name)))throw std::runtime_error("この出力はPCの既定のスピーカーです。受信音声もここで鳴るため、無線機のマイクに入ると\nVOXで送信してしまいます。無線機用には別の出力（USBオーディオなど）を使ってください。");
            if(level()>-6)throw std::runtime_error("試験音は -6 dBFS 以下にしてください");
            auto stream=std::make_unique<Stream>(pa);stream->output=true;stream->rate=int(d->rate);stream->signal=vowel(stream->rate,seconds.get<int>(),level());
            stream->start(device);sound=std::move(stream);output_text="再生中…";
        }catch(...){output_text="鳴らせません";throw;}
    }
    bool tick(){bool changed=false;if(loading&&worker.valid()&&worker.wait_for(std::chrono::seconds(0))==std::future_status::ready){wait();lists();changed=true;}
        if(meter){auto text=meter->meter.read();if(!text.empty()&&text!=meter_text){meter_text=text;changed=true;}
            int active=pa.active(meter->handle);if(active<=0){meter.reset();meter_text=active<0?"開けません: 音声入力が停止しました":"入力が停止しました";changed=true;}}
        if(sound){auto text=sound->meter.read();char prefix[96];const double seconds=sound->seconds();int active=pa.active(sound->handle);
            if(active<=0){std::snprintf(prefix,sizeof prefix,"終わりました（%.1f 秒）",seconds);stop(false,active<0?"鳴らせません":prefix);changed=true;}
            else if(!text.empty()){std::snprintf(prefix,sizeof prefix,"再生中 %.0f 秒  ",seconds);output_text=prefix+text;changed=true;}}
        return changed;
    }
    ~Bench(){wait();stop();}
};
void emit(const json& j){std::cout<<j.dump(-1,' ',false)<<'\n'<<std::flush;}
}
int wmain(int argc,wchar_t** argv){
    Bench bench;bench.dll=argc>1?argv[1]:L"";HANDLE input=GetStdHandle(STD_INPUT_HANDLE);std::string pending;bool quit=false;
    auto next=std::chrono::steady_clock::now();
    while(!quit){DWORD available=0;bool disk=GetFileType(input)==FILE_TYPE_DISK;
        if(!disk&&!PeekNamedPipe(input,nullptr,0,nullptr,&available,nullptr))break;
        if(disk||available){char buffer[4096];DWORD got=0;if(!ReadFile(input,buffer,disk?sizeof buffer:std::min(DWORD(sizeof buffer),available),&got,nullptr)||!got)break;
            pending.append(buffer,got);if(pending.size()>1024*1024)return 2;
            size_t end;while((end=pending.find('\n'))!=pending.npos){auto line=pending.substr(0,end);pending.erase(0,end+1);auto req=json::parse(line,nullptr,false);if(!req.is_object())continue;
                json reply={{"id",req.value("id",json())},{"ok",true}};
                try{if(req.contains("values")&&req["values"].is_object())bench.values=req["values"];
                    auto op=req.value("op",std::string());
                    if(op=="quit"){bench.stop();quit=true;emit(reply);break;}
                    if(op=="view"){auto open=req.value("open",json());if(!open.is_boolean())throw std::runtime_error("Invalid radio bench request");
                        if(open.get<bool>()){if(!bench.visible)bench.devices();}else{bench.stop();bench.visible=false;}}
                    else if(op=="devices")bench.devices();
                    else if(op=="setting")reply["audio"]=bench.setting(req.value("request",json::object()));
                    else if(op=="meter")bench.set_meter(req.value("on",json()));
                    else if(op=="test")bench.test(req.value("request",json::object()));
                    else if(op!="status")throw std::runtime_error("Invalid radio request");
                    reply["status"]=bench.status();
                }catch(const std::exception& e){reply["ok"]=false;reply["error"]=e.what();reply["status"]=bench.status();}emit(reply);
            }
        }
        auto now=std::chrono::steady_clock::now();if(now>=next){next=now+std::chrono::milliseconds(200);try{if(bench.tick())emit({{"event","status"},{"status",bench.status()}});}catch(const std::exception& e){emit({{"event","error"},{"error",e.what()}});}}
        if(!quit)Sleep(10);
    }return 0;
}
