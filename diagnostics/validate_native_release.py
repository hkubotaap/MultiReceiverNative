import ctypes
import hashlib
import http.client
import json
import os
from pathlib import Path
import subprocess
import time

ROOT=Path(__file__).resolve().parents[1]
STAGE=ROOT/'diagnostics/MultiReceiverNative_release_20261219'
OUT=ROOT/'diagnostics/native_release_validation'
OUT.mkdir(exist_ok=True)
system=Path(os.environ['SystemRoot'])
env={k:v for k,v in os.environ.items() if not k.startswith(('STD_T98_','DCR_','AMBE_','RALCWI_'))}
env.update(PATH=str(STAGE/'python/Library/bin')+';'+str(system/'System32'),
           STD_T98_AUDIO_NATIVE='1',STD_T98_PROTOCOL_NATIVE='1',STD_T98_RF_PROGRAM='1',STD_T98_RF_PLANNER='native',
           STD_T98_KEYTOOL_NATIVE='1',DCR_RALCWI_AI='0',STD_T98_WEB_TOKEN='local-release-validation')


def run(exe,request=None,*args,timeout=30):
    p=subprocess.run([str(exe),*map(str,args)],input=json.dumps(request).encode() if request is not None else None,
        cwd=STAGE,env=env,capture_output=True,timeout=timeout,creationflags=subprocess.CREATE_NO_WINDOW)
    if p.returncode:raise RuntimeError(f'{exe.name}: {p.returncode}: '+p.stderr.decode(errors='replace')[-1500:]+p.stdout.decode(errors='replace')[-500:])
    return json.loads(p.stdout) if request is not None else p


def main():
    manifest=json.loads((STAGE/'manifest.json').read_text(encoding='utf-8'))
    for name,record in manifest['files'].items():
        path=STAGE/name
        assert path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==record['sha256'],name
    result=dict(hash_files=len(manifest['files']),python_present=(STAGE/'python/python.exe').exists())
    assert not result['python_present']
    # Test the exact portable DLL directory; no developer library folder is on PATH.
    ctypes.windll.kernel32.SetErrorMode(0x0001|0x0002)
    handles=[]
    with os.add_dll_directory(str(STAGE/'python/Library/bin')):
        for relative,symbol in [('app/core/rf/sdrio/sdrio.dll','sdr_list'),
                ('app/vendor/ambe2/_ambe2phaseshelf.dll','ambe2_fec'),
                ('python/Lib/site-packages/_sounddevice_data/portaudio-binaries/libportaudio64bit.dll','Pa_Initialize')]:
            lib=ctypes.WinDLL(str(STAGE/relative));assert getattr(lib,symbol);handles.append(lib)
    result['loaded_runtime_dlls']=len(handles)
    catalog=run(ROOT/'native_ui/build/controller_vocoders.exe',dict(app=str(STAGE/'app'),recording=True))['catalog']
    assert [x['id'] for x in catalog['ambe']]==['auto'] and not any(x['available'] for x in catalog['ralcwi'])
    result['ambe_engines']=['auto'];result['ralcwi_available']=False
    specs=run(ROOT/'native_ui/build/controller_specs.exe',dict(options=dict(repo_root=str(STAGE/'app'),no_secret=True,
        service_python=str(STAGE/'python/missing.exe'),backend_python=str(STAGE/'python/missing.exe'))))
    assert 'error' not in specs,specs
    assert all(p['native'] for p in specs['processes'] if p['name']!='backend'),specs
    result['native_services']=[p['name'] for p in specs['processes'] if p['native']]
    for profile in ('rtl-sdr.toml','hackrf.toml'):
        plan=run(STAGE/'native_ui/bin/rfplan_plan.exe',dict(distribution_root=str(STAGE),program_exists=True,
            args=['--config',str(STAGE/'config/profiles'/profile),'--band','351','--c-frontend','--c-chanbank']))
        assert plan['kind']=='plan',plan
    result['profile_plans']=['rtl-sdr','hackrf']
    test=run(STAGE/'native_ui/bin/rfplan_plan.exe',dict(distribution_root=str(STAGE),program_exists=True,
        args=['--driver','rtlsdr','--band','351','--c-frontend','--c-chanbank']))
    assert test['kind']=='plan',test
    test['plan']['sdr']['driver']='test'  # Native synthetic input; never opens an SDR.
    plan_file=OUT/'test-plan.json';plan_file.write_text(json.dumps(test['plan']),encoding='utf-8')
    p=run(STAGE/'app/core/rf/chanbank/rf_backend.exe',None,'--plan',plan_file,'--radio','--seconds','0.3',
          '--app-root',STAGE/'app','--frames-out',OUT/'test.frames')
    result['synthetic_rf_exit']=p.returncode
    render=run(ROOT/'native_ui/build/keytool_player.exe',dict(raw=str(ROOT/'diagnostics/engine_probe_raw.t98raw'),
        repo=str(STAGE),key=0,headless=True,out48=str(OUT/'ambe.pcm'),options=dict(playback_engine='auto',
            speaker_agc=False,listen_preserve_audio=True,playback_quality_min_percent=0)))
    assert not render['error'] and render['decoded']==4*3840,render
    result['default_ambe_samples']=render['decoded']
    # Exercise the packaged web executable with no receiver and no sound output.
    ready=OUT/'web-ready.json'
    if ready.exists():ready.unlink()
    data=OUT/'empty-data';data.mkdir(exist_ok=True)
    with (OUT/'web.log').open('wb') as log:
        p=subprocess.Popen([str(STAGE/'native_ui/bin/web_receiver_native.exe'),'--root',str(STAGE),
            '--data-dir',str(data),'--listen','127.0.0.1','--port','0','--no-receiver','--ready-file',str(ready)],
            cwd=STAGE,env=env,stdout=log,stderr=log,creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            end=time.monotonic()+10
            while not ready.exists() and time.monotonic()<end and p.poll() is None:time.sleep(.05)
            assert ready.exists(),(OUT/'web.log').read_text(errors='replace')
            info=json.loads(ready.read_text())
            conn=http.client.HTTPConnection('127.0.0.1',info['port'],timeout=3)
            conn.request('GET','/');response=conn.getresponse();body=response.read()
            assert response.status==200 and b'<html' in body.lower();conn.close()
            stop=run(STAGE/'native_ui/bin/web_receiver_native.exe',None,'--stop','--port',str(info['port']))
            assert p.wait(timeout=5)==0
            result['web_http']=200
        finally:
            if p.poll() is None:p.terminate();p.wait(timeout=5)
    (OUT/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))


if __name__=='__main__':main()
