/*
 * This file is part of MultiReceiverNative.
 * Copyright (C) 2026 MultiReceiverNative authors.
 *
 * This program is free software: you can redistribute it and/or modify it under the terms of the
 * GNU General Public License, version 3 (see licenses/application-GPL-3.txt). It is distributed
 * WITHOUT ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR A
 * PARTICULAR PURPOSE.
 */
#define LISTENING_DSP_EXPORTS
#include "listening_dsp.h"
#include <math.h>
#include <stddef.h>
#include <string.h>
#include <emmintrin.h>

uint32_t listening_dsp_abi(void){return 1;}
static double clamp(double x,double low,double high){return x<low?low:x>high?high:x;}
static int16_t rounded(double x,double limit){
    double top=limit<32767.?limit:32767.;
    /* x64 SSE2 conversion honors the same nearest/even rounding mode without
     * a per-sample CRT nearbyint call. Clipping guarantees the integer range. */
    return (int16_t)_mm_cvtsd_si32(_mm_set_sd(clamp(x,-limit,top)));
}

int listening_dsp_speech(double* state,const double* params,const int16_t* input,uint64_t length,
    const uint8_t* hold,uint64_t holds,int16_t* output){
    uint64_t i;
    if(!state||!params||!input||!output||(holds&&!hold)||!isfinite(state[0])||state[1]<0)return -1;
    for(i=0;i<length;++i){
        double x=input[i]/32768.,y;
        if(!(i/160<holds&&hold[i/160])){
            double rms;
            state[1]+=params[3]*(x*x-state[1]);rms=sqrt(state[1]);
            if(rms>params[2]){
                double wanted=fmin(params[1],fmax(.25,params[0]/rms));
                double a=wanted<state[0]?params[4]:state[2]>0?params[6]:params[5];
                state[0]+=a*(wanted-state[0]);
            }
            state[2]=state[2]>0?state[2]-1:0;
        }
        y=x*state[0];if(fabs(y)>.85)y=copysign(.85+.15*tanh((fabs(y)-.85)/.15),y);
        output[i]=(int16_t)clamp(y*32768.,-32768.,32767.);
    }
    return 0;
}

int listening_dsp_agc(double* s,uint32_t rate,uint32_t frame,const double* curves,
    const int16_t* input,uint64_t samples,int16_t* output){
    uint64_t start;
    if(!s||!curves||!input||!output||rate<1000||rate>192000||!frame||frame>rate
        ||!(s[0]>0&&s[0]<s[1]&&s[1]<=32767)||!(s[2]>0)||!(s[8]>0))return -1;
    for(start=0;start<samples;start+=frame){
        uint32_t i,n=(uint32_t)((samples-start)<frame?(samples-start):frame),curve;
        double sum=0,peak=0,rms,seconds=(double)n/rate,floor,wanted,tau,from,to;
        for(i=0;i<n;++i){double x=input[start+i],magnitude=fabs(x);sum+=x*x;if(magnitude>peak)peak=magnitude;}
        rms=sqrt(sum/n);floor=s[3]?fmax(s[4],s[5]*sqrt(s[6])):s[4];
        if(rms>=floor){
            double blend,level_tau;
            if(!s[3]){s[6]=rms*rms;s[3]=1;}
            s[7]+=seconds;level_tau=.1+.5*fmin(1.,s[7]/2.);
            blend=1-exp(-seconds/level_tau);s[6]+=blend*(rms*rms-s[6]);
            wanted=clamp(s[0]/sqrt(s[6]),s[10],s[9]);
            curve=wanted<s[2]?0:1;tau=curve==0?.08:.18;
        }else if(s[3]&&rms>=s[4]){
            double blend=1-exp(-seconds/s[8]);
            s[6]+=blend*(rms*rms-s[6]);wanted=clamp(s[0]/sqrt(s[6]),s[10],s[9]);curve=2;tau=.30;
        }else{wanted=s[2];curve=2;tau=.30;}
        if(peak&&s[2]*peak>.9*s[1]){wanted=fmin(wanted,.9*s[1]/peak);curve=3;tau=.001;}
        from=log(s[2]);to=log(fmax(wanted,1e-9));
        s[2]=exp(to+(from-to)*exp(-seconds/tau));
        for(i=0;i<n;++i){
            double x=input[start+i]*exp(to+(from-to)*curves[(size_t)curve*frame+i]);
            double knee=.9*s[1],magnitude=fabs(x);
            if(magnitude>knee)x=copysign(knee+(s[1]-knee)*tanh((magnitude-knee)/(s[1]-knee)),x);
            output[start+i]=rounded(x,s[1]);
        }
    }
    return 0;
}

/* NumPy's contiguous pairwise reduction order, for compressor RMS after IIR. */
static double square_sum(const double* x,size_t n){
    size_t i;
    if(n<8){double result=-0.;for(i=0;i<n;++i)result+=x[i]*x[i];return result;}
    if(n<=128){
        double r[8],result;
        for(i=0;i<8;++i)r[i]=x[i]*x[i];
        for(i=8;i<n-n%8;i+=8){unsigned j;for(j=0;j<8;++j)r[j]+=x[i+j]*x[i+j];}
        result=((r[0]+r[1])+(r[2]+r[3]))+((r[4]+r[5])+(r[6]+r[7]));
        for(;i<n;++i)result+=x[i]*x[i];return result;
    }else{size_t half=n/2;half-=half%8;return square_sum(x,half)+square_sum(x+half,n-half);}
}

int listening_dsp_chain(double* stages,uint32_t count,double* comp,uint32_t block,
    double gain,double* samples,uint64_t length,int16_t* output){
    uint32_t stage;uint64_t i,start;
    if(!stages||count>5||!comp||!samples||!output||!isfinite(gain))return -1;
    for(stage=0;stage<count;++stage){
        double* s=stages+stage*7;double z1=s[5],z2=s[6];
        for(i=0;i<length;++i){double x=samples[i],y=s[0]*x+z1;
            z1=s[1]*x-s[3]*y+z2;z2=s[2]*x-s[4]*y;samples[i]=y;}
        s[5]=z1;s[6]=z2;
    }
    if(block)for(start=0;start<length;start+=block){
        uint32_t n=(uint32_t)((length-start)<block?(length-start):block),j;
        double rms=sqrt(square_sum(samples+start,n)/n)/32768.;
        double level=rms>1e-6?20*log10(rms):-120.;
        double rate=level>comp[1]?comp[3]:comp[4],raise_db,target,step;
        comp[1]+=rate*(level-comp[1]);
        raise_db=clamp(comp[0]*(-26.-comp[1]),-12.,15.)*clamp((comp[1]+60.)/10.,0.,1.);
        target=pow(10.,raise_db/20.);step=(target-comp[2])/n;
        for(j=0;j<n;++j){double factor=comp[2]+(j+1)*step;if(j+1==n)factor=target;samples[start+j]*=factor;}
        comp[2]=target;
    }
    for(i=0;i<length;++i){
        double x=samples[i]*gain,knee=.85*32768.,room=32767.-knee;
        if(fabs(x)>knee)x=copysign(knee+room*tanh((fabs(x)-knee)/room),x);
        output[i]=rounded(x,32768.);if(x>32767.)output[i]=32767;
    }
    return 0;
}

/* Fixed 1024-point complex FFT. Twiddles/windows are immutable caller tables;
 * all transform scratch is local, so independent streams can run concurrently. */
static void fft1024(double* re,double* im,const double* twiddle,int inverse){
    unsigned i,j=0,length;
    for(i=1;i<1024;++i){
        unsigned bit=512;for(;j&bit;bit>>=1)j^=bit;j^=bit;
        if(i<j){double t=re[i];re[i]=re[j];re[j]=t;t=im[i];im[i]=im[j];im[j]=t;}
    }
    for(length=2;length<=1024;length*=2){
        unsigned half=length/2,stride=1024/length,start;
        for(start=0;start<1024;start+=length)for(j=0;j<half;++j){
            unsigned a=start+j,b=a+half,w=j*stride;
            double wr=twiddle[w],wi=inverse?twiddle[512+w]:-twiddle[512+w];
            double tr=wr*re[b]-wi*im[b],ti=wr*im[b]+wi*re[b];
            re[b]=re[a]-tr;im[b]=im[a]-ti;re[a]+=tr;im[a]+=ti;
        }
    }
    if(inverse)for(i=0;i<1024;++i){re[i]/=1024.;im[i]/=1024.;}
}

int listening_dsp_noise(uint32_t rate,double alpha,double floor,double* state,uint32_t* initialized,
    const double* window,const double* taper,const double* twiddle,const double* samples,uint64_t length,double* output){
    double re[1024],im[1024],kernel[129],joined[1152];
    double* history=state;double* tail=state?state+1024:0;
    double* noise=state?state+1152:0;double* power=state?state+1665:0;double* gain=state?state+2178:0;
    uint32_t hop=rate/100,i;uint64_t start;
    if(!state||!initialized||!window||!taper||!twiddle||!samples||!output||!hop||hop>1024
        ||!isfinite(alpha)||!(floor>0&&floor<=1)||*initialized>1)return -1;
    for(start=0;start<length;start+=hop){
        uint32_t n=(uint32_t)((length-start)<hop?(length-start):hop),k;
        int loud;
        memmove(history,history+n,(1024-n)*sizeof(double));memcpy(history+1024-n,samples+start,n*sizeof(double));
        loud=sqrt(square_sum(history+1024-hop,hop)/hop)>3.;
        for(i=0;i<1024;++i){re[i]=history[i]*window[i];im[i]=0;}
        fft1024(re,im,twiddle,0);
        for(i=0;i<513;++i){
            double magnitude=hypot(re[i],im[i]),spectrum=magnitude*magnitude,wanted;
            if(!*initialized){noise[i]=power[i]=spectrum;}
            else if(loud){power[i]=.6*power[i]+.4*spectrum;noise[i]=fmin(power[i],noise[i]*1.004+1e-3);}
            wanted=sqrt(fmax(floor*floor,1-alpha*noise[i]/fmax(power[i],1e-9)));
            gain[i]=!*initialized?wanted:.6*gain[i]+.4*wanted;
        }
        *initialized=1;
        for(i=0;i<513;++i){re[i]=gain[i];im[i]=0;}
        for(i=513;i<1024;++i){re[i]=gain[1024-i];im[i]=0;}
        fft1024(re,im,twiddle,1);
        for(i=0;i<129;++i)kernel[i]=re[i<64?960+i:i-64]*taper[i];
        memcpy(joined,tail,128*sizeof(double));memcpy(joined+128,samples+start,n*sizeof(double));
        memcpy(tail,joined+n,128*sizeof(double));
        for(i=0;i<n;++i){double value=0;for(k=0;k<129;++k)value+=joined[i+k]*kernel[128-k];output[start+i]=value;}
    }
    return 0;
}

int listening_dsp_quality_target(double* state,const double* p){
    double depth;
    if(!state||!p||p[5]<=0)return -1;
    if(p[3]||p[0]<=0||p[2]<5||isnan(p[1]))state[0]=0;
    else state[0]=p[1]<(state[0]?p[0]+p[4]:p[0]);
    if(!state[0])state[2]=1.;
    else{
        depth=fmax(0.,(p[0]-p[1])/p[5]);
        state[2]=depth>=1.?0.:pow(10.,(p[6]+(p[7]-p[6])*depth)/20.);
    }
    return 0;
}
int listening_dsp_quality_gain(double* state,const double* input,uint64_t length,uint32_t ramp,int16_t* output){
    uint64_t i,n;double start,target,last;
    if(!state||!input||!output||!ramp)return -1;
    start=state[1];target=state[2];n=length<ramp?length:ramp;last=start;
    for(i=0;i<length;++i){
        double gain=i<n?start+(target-start)*((double)(i+1)/ramp):target;
        output[i]=rounded(input[i]*gain,32768.);last=gain;
    }
    if(length)state[1]=n<ramp?last:target;return 0;
}
int listening_dsp_upsample(const double* input,uint64_t length,uint32_t factor,const double* phases,
    uint32_t taps,double* history,int32_t* previous,int16_t* output){
    uint64_t i;uint32_t p,k;
    if(!input||!previous||!output||!factor||length>SIZE_MAX/factor/sizeof(int16_t)
        ||(phases&&(!history||taps<2||taps>512)))return -1;
    for(i=0;i<length;++i){
        if(phases){
            if(factor==6&&taps==32){
                // Six independent accumulators preserve each phase's exact
                // addition order while removing a serial dependency bottleneck.
                double x=input[i],v0=phases[0]*x,v1=phases[32]*x,v2=phases[64]*x;
                double v3=phases[96]*x,v4=phases[128]*x,v5=phases[160]*x;
                for(k=1;k<32;++k){
                    double h=history[31-k];
                    v0+=phases[k]*h;v1+=phases[32+k]*h;v2+=phases[64+k]*h;
                    v3+=phases[96+k]*h;v4+=phases[128+k]*h;v5+=phases[160+k]*h;
                }
                output[i*6]=rounded(v0,32768.);output[i*6+1]=rounded(v1,32768.);output[i*6+2]=rounded(v2,32768.);
                output[i*6+3]=rounded(v3,32768.);output[i*6+4]=rounded(v4,32768.);output[i*6+5]=rounded(v5,32768.);
            }else for(p=0;p<factor;++p){
                const double* h=phases+(size_t)p*taps;double value=h[0]*input[i];
                for(k=1;k<taps;++k)value+=h[k]*history[taps-1-k];
                output[i*factor+p]=rounded(value,32768.);
            }
            memmove(history,history+1,(taps-2)*sizeof(double));history[taps-2]=input[i];
        }else{
            double last=i?input[i-1]:*previous;
            for(p=0;p<factor;++p){
                // np.interp forms positions for the entire current chunk;
                // preserve its fractional rounding before integer truncation.
                double position=(double)(i*factor+p)/factor,fraction=position-i;
                double value=(input[i]-last)*fraction+last;
                output[i*factor+p]=(int16_t)value;
            }
        }
    }
    if(length)*previous=(int32_t)input[length-1];return 0;
}
int listening_dsp_pitch_fill(const double* history,uint32_t size,uint64_t* state,uint64_t count,int advance,double* output){
    uint64_t lost,position,periods,period,k;
    if(!history||!state||!output||!state[3]||state[3]>size/3||count>UINT64_MAX-state[0]
        ||state[1]>UINT64_MAX-3*state[3]
        ||count>UINT64_MAX-state[1]-3*state[3])return -1;
    lost=state[0];position=state[1];periods=state[2];period=state[3];
    for(k=0;k<count;++k){
        uint64_t want=1+(lost>=80)+(lost>=160),n;double gain;
        if(want!=periods){position=(want-1)*period+position%period;periods=want;}
        n=periods*period;gain=lost<320?1.:fmax(0.,1.-(double)(lost-320)/640.);
        output[k]=history[size-n+position%n]*gain;++position;++lost;
    }
    if(advance){state[0]=lost;state[1]=position;state[2]=periods;}return 0;
}
int listening_dsp_pitch_push(const double* history,uint32_t size,const uint64_t* state,
    const double* input,uint64_t count,double* output,double* next_history,uint32_t* next_size){
    double tail[40];uint64_t k,n=0,keep;uint32_t old;
    if(!history||!state||!input||!output||!next_history||!next_size||size>580)return -1;
    if(state[0]&&state[3]&&count){
        uint64_t copy[4];
        for(k=0;k<4;++k)copy[k]=state[k];
        n=count<40?count:40;
        if(listening_dsp_pitch_fill(history,size,copy,n,0,tail))return -1;
    }
    for(k=0;k<count;++k){
        double value=input[k];
        if(k<n){
            double ramp=(double)(k+1)/(double)(n+1);
            /* Separate operations match NumPy's multiply, multiply, add. */
            volatile double a=value*ramp,b=tail[k]*(1.-ramp);
            value=a+b;
        }
        output[k]=value;
    }
    keep=count<580?count:580;
    old=(uint32_t)(580-keep);if(old>size)old=size;
    for(k=0;k<old;++k)next_history[k]=history[size-old+k];
    for(k=0;k<keep;++k)next_history[old+k]=output[count-keep+k];
    *next_size=old+(uint32_t)keep;return 0;
}
int listening_dsp_decay(const int16_t* previous,const double* gains,uint64_t blocks,
    int enabled,int64_t* run,int16_t* output){
    uint64_t block,k;int64_t current;
    if(!gains||!run||!output||blocks>UINT64_MAX/160||*run<0)return -1;
    for(k=0;k<6;++k)if(!isfinite(gains[k])||gains[k]<0.||gains[k]>1.)return -1;
    current=*run;
    for(block=0;block<blocks;++block){
        int fade=enabled&&previous&&current<6;
        if(fade)++current;
        for(k=0;k<160;++k){
            double value=0.;
            if(fade){
                value=(double)previous[k]*gains[current-1];
                if(k<32)value*=((double)k/32.);
                if(k>=128)value*=((double)(159-k)/32.);
            }
            output[block*160+k]=(int16_t)value;
        }
    }
    *run=current;return 0;
}
int listening_dsp_voice_policy(int mode,int parity,int rich,int64_t run,int in_data,int64_t* result){
    int first,second;
    if(!result||run<0)return -1;
    if(parity&&(mode<0||mode>3)&&rich)parity=0;
    first=!parity||mode==2||mode==3;second=!parity||mode==1||mode==3;
    if(parity){
        if(first||second){run=0;in_data=0;}
        else{if(run==INT64_MAX)return -1;++run;if(run>=3)in_data=1;}
    }
    result[0]=!!parity;result[1]=first;result[2]=second;result[3]=run;result[4]=!!in_data;result[5]=0;
    return 0;
}
int listening_dsp_packet_gate(int secret,int key,double target,double gain,uint32_t flags,uint32_t* result){
    int listening=!!(flags&1),noise=!!(flags&2),data=!!(flags&4),voice=!!(flags&8);
    int mismatch=!!(flags&16),quality_low=!!(flags&32),low,squelch,unknown,wait,mute,reset,skip;
    uint32_t reason;
    if(!result||secret< -1||secret>1||flags>63)return -1;
    low=target==0.&&gain==0.;squelch=!listening&&noise;
    unknown=secret<0;wait=unknown||(secret==1&&!key);
    mute=low||data||wait||(squelch&&mismatch);
    reset=low||data||wait||mismatch;skip=(mute&&!mismatch)||!voice;
    reason=data||!voice?0:low||target==0.?1:squelch&&mismatch?2:unknown?3:wait?4:quality_low?5:6;
    result[0]=(squelch?1:0)|(mute?2:0)|(reset?4:0)|(skip?8:0);result[1]=reason;return 0;
}
int listening_dsp_pending_loss(int64_t missed,int64_t prefed,int64_t maximum,int64_t* result){
    if(!result||prefed<0||maximum<0)return -1;
    if(missed<0)missed=0;if(missed>maximum)missed=maximum;
    *result=missed>prefed?missed-prefed:0;return 0;
}
int listening_dsp_block_policy(uint32_t flags,int action,int64_t run,int64_t* result){
    int mute=!!(flags&1),squelch=!!(flags&2),crc=!!(flags&4),pitch=!!(flags&8);
    int good=!!(flags&16),error=!!(flags&32),op;
    if(!result||flags>63||action<0||action>2||run<0)return -1;
    if(mute||action==2)op=0;
    else if(!squelch)op=1;
    else if(!action){op=2;run=0;}
    else{
        if(run==INT64_MAX)return -1;++run;
        op=crc&&run<=3?3:crc&&pitch?4:crc&&good&&run<=6?5:6;
    }
    result[0]=op;result[1]=mute||action||error;result[2]=run;return 0;
}
int listening_dsp_voice_statistics(const int16_t* pcm,double* result){
    double sum=0.;uint32_t i,crossings=0;
    if(!pcm||!result)return -1;
    for(i=0;i<160;++i){double x=pcm[i];sum+=x*x;if(i&&(pcm[i]<0)!=(pcm[i-1]<0))++crossings;}
    result[0]=sqrt(sum/160.);result[1]=(double)crossings/160.;return 0;
}
int listening_dsp_key_quality(const double* rows,uint32_t count,int plaintext,
    int listening,int previous,int32_t* mismatch){
    uint32_t i,active=0,speech=0;double maximum;
    if(!mismatch||(!rows&&count))return -1;
    if(plaintext){*mismatch=0;return 0;}
    *mismatch=!!previous;
    if(listening||count<30)return 0;
    maximum=rows[0];for(i=1;i<count;++i)if(rows[2*i]>maximum)maximum=rows[2*i];
    for(i=0;i<count;++i)if(rows[2*i]>maximum*.20){++active;if(rows[2*i+1]<.18)++speech;}
    if(active>=30)*mismatch=(double)speech/(double)active<.15;return 0;
}
int listening_dsp_receive_prepare(int64_t* state,int mode,uint32_t flags,int32_t* output){
    int64_t next[4],policy[6];int i,parity;
    if(!state||!output||flags>255||state[0]<-1||state[0]>1||state[1]<0)return -1;
    for(i=0;i<4;++i)next[i]=state[i];
    if(flags&2)next[3]=0;
    if(flags&1){next[0]=!!(flags&4);next[3]=0;}
    else if((flags&8)&&(flags&16)&&(flags&32))next[0]=!!(flags&64);
    parity=!!(flags&16);
    if(listening_dsp_voice_policy(mode,parity,!!(flags&128),next[1],(int)!!next[2],policy))return -1;
    next[1]=policy[3];next[2]=policy[4];
    for(i=0;i<4;++i)state[i]=next[i];
    output[0]=(int32_t)policy[0];output[1]=(int32_t)policy[1];output[2]=(int32_t)policy[2];output[3]=!!(flags&2);
    return 0;
}
int listening_dsp_recovery(int recovered,int enabled,int pending,int64_t slots,int64_t missed,
    double elapsed,double window,int64_t maximum,int64_t* result,int32_t* action){
    int64_t total;
    if(!result||!action)return -1;*action=0;*result=0;
    if(recovered&&enabled)return 0;
    if(!recovered&&!pending)return 0;
    if(!recovered&&!(elapsed<=window)){*action=3;return 0;}
    if((missed>0&&slots>INT64_MAX-missed)||(missed<0&&slots<INT64_MIN-missed))return -1;
    total=slots+missed;
    if(recovered){if(total==INT64_MAX)return -1;*result=total+1;*action=1;}
    else{*result=total>maximum?maximum:total;*action=2;}
    return 0;
}
typedef double (*Dot32)(int,const double*,int,const double*,int);
typedef double (*Dot64)(int64_t,const double*,int64_t,const double*,int64_t);
static double dot(void* function,unsigned bits,unsigned n,const double* a,const double* b){
    return bits==64?((Dot64)function)(n,a,1,b,1):((Dot32)function)((int)n,a,1,b,1);
}
int listening_dsp_pitch_estimate(const double* history,uint32_t size,void* function,uint32_t bits,
    uint32_t window,uint32_t minimum,uint32_t maximum,uint32_t* result){
    const double* target;double energy,best=-INFINITY;uint32_t lag;
    if(!history||!function||!result||(bits!=32&&bits!=64)||!window||!minimum||maximum<minimum
        ||window>INT32_MAX||maximum>size||window>size-maximum)return -1;
    target=history+size-window;energy=dot(function,bits,window,target,target)+1e-9;*result=minimum;
    for(lag=minimum;lag<=maximum;++lag){
        const double* past=target-lag;
        double cross=dot(function,bits,window,target,past),past_energy=dot(function,bits,window,past,past);
        double score=cross/sqrt(energy*(past_energy+1e-9));
        if(score>best){best=score;*result=lag;}
    }
    return 0;
}
