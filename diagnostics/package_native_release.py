"""Prepare the source-free default-AMBE native runtime; never writes outside the workspace."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct

ROOT=Path(__file__).resolve().parents[1]
STAGE=ROOT/'diagnostics/MultiReceiverNative_release_20261219'
STAGE.mkdir(exist_ok=True)
FILES={}


def add(src,relative):
    src=Path(src);dest=STAGE/relative
    assert dest.resolve().is_relative_to(STAGE.resolve())
    if not src.is_file():raise FileNotFoundError(src)
    dest.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(src,dest)
    FILES[Path(relative).as_posix()]=src
    return dest


def write(relative,text):
    p=STAGE/relative;p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(text,encoding='utf-8-sig' if relative.endswith('.txt') else 'utf-8')
    return p


def imports(path):
    b=Path(path).read_bytes()
    if b[:2]!=b'MZ':raise ValueError(path)
    pe=struct.unpack_from('<I',b,0x3c)[0]
    if b[pe:pe+4]!=b'PE\0\0':raise ValueError(path)
    n,sz=struct.unpack_from('<H',b,pe+6)[0],struct.unpack_from('<H',b,pe+20)[0]
    opt=pe+24;magic=struct.unpack_from('<H',b,opt)[0]
    if magic not in (0x20b,0x10b):raise ValueError(path)
    dirs=opt+(112 if magic==0x20b else 96)
    sections=[]
    for i in range(n):
        s=opt+sz+40*i
        vs,va,rawsz,offset=struct.unpack_from('<IIII',b,s+8)
        sections.append((va,max(vs,rawsz),offset))
    def offset(rva):
        for va,size,at in sections:
            if va<=rva<va+size:return at+rva-va
        if rva<struct.unpack_from('<I',b,opt+60)[0]:return rva
        raise ValueError(f'Invalid PE RVA in {path}')
    def text(rva):
        at=offset(rva);return b[at:b.index(0,at)].decode('ascii')
    out=[]
    rva=struct.unpack_from('<I',b,dirs+8)[0]
    if rva:
        at=offset(rva)
        while any(b[at:at+20]):
            name=struct.unpack_from('<I',b,at+12)[0]
            out.append(text(name));at+=20
    # Delay-load imports also need to be present when the feature is used.
    rva=struct.unpack_from('<I',b,dirs+8*13)[0]
    if rva:
        at=offset(rva)
        while any(b[at:at+32]):
            flags,name=struct.unpack_from('<II',b,at)
            if not flags&1:raise ValueError(f'Unsupported delay import in {path}')
            out.append(text(name));at+=32
    return out


def main():
    # Explicit canonical programs only: no old copies, build outputs, or development tools.
    programs={
        'multireceiver_launcher.exe':ROOT/'native_ui/bin/multireceiver_launcher.exe',
        'multireceiver_native.exe':ROOT/'native_ui/bin/multireceiver_native.exe',
        'controller_native.exe':ROOT/'native_ui/bin/pending/controller_native.exe',
        'recording_tool_native.exe':ROOT/'native_ui/build/recording_tool_native.exe',
        'audio_service_native.exe':ROOT/'native_ui/build/audio_service_native.exe',
        'radio_bench_native.exe':ROOT/'native_ui/bin/radio_bench_native.exe',
        'rfplan_plan.exe':ROOT/'native_ui/bin/pending/rfplan_plan.exe',
        'web_receiver_native.exe':ROOT/'native_ui/build/web_receiver_native.exe',
    }
    for name,src in programs.items():add(src,'native_ui/bin/'+name)
    add(ROOT/'app/core/rf/chanbank/rf_backend.exe','app/core/rf/chanbank/rf_backend.exe')
    add(ROOT/'app/core/rf/sdrio/sdrio.dll','app/core/rf/sdrio/sdrio.dll')
    manifest=json.loads((ROOT/'app/core/native/protocol_service.json').read_text())
    protocol=ROOT/'app/core/native'/manifest['library']
    assert hashlib.sha256(protocol.read_bytes()).hexdigest()==manifest['sha256']
    add(protocol,'app/core/native/'+protocol.name)
    add(ROOT/'app/core/native/protocol_service.json','app/core/native/protocol_service.json')
    # The deployed protocol service loads this default decoder DLL for AMBE FEC.
    add(ROOT/'app/vendor/ambe2/_ambe2phaseshelf.dll','app/vendor/ambe2/_ambe2phaseshelf.dll')
    pa='python/Lib/site-packages/_sounddevice_data/portaudio-binaries/libportaudio64bit.dll'
    add(ROOT/pa,pa)
    for name in ('fftw3.dll','fftw3f.dll','rtlsdr.dll','hackrf-0.dll','libusb-1.0.dll'):
        add(ROOT/'python/Library/bin'/name,'python/Library/bin/'+name)
    for p in (ROOT/'native_ui/design').glob('*.png'):add(p,'native_ui/design/'+p.name)
    add(ROOT/'native_ui/data/demo.t98ui','native_ui/data/demo.t98ui')
    # Runtime assets used by the statistics screen, not implementation sources.
    add(ROOT/'app/stats_dashboard.tpl.html','app/stats_dashboard.tpl.html')
    add(ROOT/'app/chart.umd.min.js','app/chart.umd.min.js')
    add(ROOT/'app/LICENSE','licenses/application-GPL-3.txt')
    add(ROOT/'app/vendor/LICENSE','licenses/vendor-GPL-3.txt')
    for src,relative in [(ROOT/'native_ui/vendor/imgui/LICENSE.txt','licenses/imgui.txt'),
                         (ROOT/'native_ui/vendor/json/LICENSE.MIT','licenses/nlohmann-json.txt')]:add(src,relative)
    # Resolve only the native DLL closure, without copying the Python installation.
    roots=[ROOT/'python/Library/bin',ROOT/'python',ROOT/'python/DLLs']
    pool={p.name.lower():p for folder in roots for p in folder.glob('*.dll')}
    system=Path(os.environ.get('SystemRoot',r'C:\Windows'))/'System32'
    system_names={p.name.lower() for p in system.glob('*.dll')}
    pending=[p for p in STAGE.rglob('*') if p.suffix.lower() in ('.exe','.dll')]
    seen=set();graph={}
    while pending:
        binary=pending.pop();relative=binary.relative_to(STAGE).as_posix()
        if relative in seen:continue
        seen.add(relative);names=imports(binary);graph[relative]=names
        for name in names:
            low=name.lower()
            if low.startswith(('api-ms-','ext-ms-')):continue
            if low.startswith('python'):raise RuntimeError(f'Unexpected interpreter dependency: {binary}: {name}')
            # Windows components stay on the target OS, not in the package.
            if low in system_names and low not in pool:continue
            source=pool.get(low)
            if source:
                target='python/Library/bin/'+source.name
                if target not in FILES:pending.append(add(source,target))
            elif low not in system_names:raise FileNotFoundError(f'{relative} needs {name}')
    write('app/runtime_features.json',json.dumps(dict(default_ambe_only=True,python=False,ralcwi=False),indent=2)+'\n')
    write('config/profiles/rtl-sdr.toml','[sdr]\ndriver = "rtlsdr"\nfreq_auto = true\nauto_gain = true\n[demod]\nsquelch_threshold = -100\n')
    write('config/profiles/hackrf.toml','[sdr]\ndriver = "hackrf"\nsample_rate = 8000000.0\nagc = false\ntuner_gain = 30\n[demod]\nsquelch_threshold = -100\n')
    write('config/settings.json',json.dumps(dict(band='351',profile_path='config/profiles/rtl-sdr.toml',backend_args='',rf_mode='local'),indent=2)+'\n')
    write('data/audio_settings.json',json.dumps(dict(playback_engine='auto',ralcwi_playback_engine='auto',ralcwi_decode=False,ai_denoise=False,recording=True,voice_output=True),indent=2)+'\n')
    write('data/key_tool_config.json',json.dumps(dict(library_playback_engine='auto',library_ralcwi_playback_engine='auto',ai_enhance_auto=False),indent=2)+'\n')
    startup='@echo off\r\nsetlocal\r\ncd /d "%~dp0"\r\n'
    for name,value in dict(STD_T98_CONTROLLER='cpp',STD_T98_AUDIO_NATIVE='1',STD_T98_PROTOCOL_NATIVE='1',STD_T98_RF_PROGRAM='1',STD_T98_RF_PLANNER='native',STD_T98_KEYTOOL_NATIVE='1',STD_T98_NO_GR='1',DCR_RALCWI_AI='0').items():startup+=f'set "{name}={value}"\r\n'
    startup+='start "" "%~dp0native_ui\\bin\\multireceiver_launcher.exe" %*\r\n'
    (STAGE/'DCR_Receiver.bat').write_bytes(startup.encode('ascii'))
    (STAGE/'DCR_Replay.bat').write_bytes(b'@echo off\r\ncd /d "%~dp0"\r\nstart "" "%~dp0native_ui\\bin\\multireceiver_native.exe" --replay "%~dp0native_ui\\data\\demo.t98ui"\r\n')
    write('README.txt','Multi Receiver Native / Windows x64\n\nDCR_Receiver.bat を実行してください。RTL-SDR用の初期設定です。HackRFは画面でプロファイルを切り替えてください。\nDCR_Replay.bat はSDRを使わない表示データのデモです。\n\n同梱: ネイティブ受信画面、記録確認、RF配信、無線機接続、既定AMBE+2デコーダー、実行時DLL。\n非同梱: 開発用ソース、Python本体、RALCWIボコーダー、追加AMBE+2エンジン、研究用・AI音声強調モデル、個人設定、受信・録音データ。\n統計表示用のHTMLテンプレート・圧縮JavaScriptと、起動用BATは実行用資産として同梱します。\npythonフォルダーには実行時DLLだけを配置しています。Python実行ファイルは含みません。\nWindows標準の日本語フォント、SDRに対応したUSBドライバーが必要です。\n設定と記録はこの配布フォルダーのconfig/dataに作成されます。\n')
    write('licenses/THIRD_PARTY.txt','実行時コンポーネント: Dear ImGui (MIT), nlohmann/json (MIT), FFTW (GPL), libusb (LGPL), librtlsdr (GPL), libhackrf (GPL), PortAudio (MIT), Microsoft Visual C++ runtime (Microsoft redistributable).\n各コンポーネントの権利は元の著作者に帰属します。Windows標準DLLは同梱せずOS側のものを使用します。\nhttps://github.com/ocornut/imgui\nhttps://github.com/nlohmann/json\nhttps://www.fftw.org/\nhttps://github.com/libusb/libusb\nhttps://osmocom.org/projects/rtl-sdr\nhttps://github.com/greatscottgadgets/hackrf\nhttps://www.portaudio.com/\n')
    # Preserve the installed packages' license texts, without copying their source trees.
    dll_names={p.name.lower() for p in STAGE.rglob('*.dll')}
    cache=Path(os.environ['USERPROFILE'])/'radioconda/pkgs'
    for meta in (ROOT/'python/conda-meta').glob('*.json'):
        record=json.loads(meta.read_text(encoding='utf-8'))
        if not any(Path(f).name.lower() in dll_names for f in record.get('files',[])):continue
        folder=cache/meta.stem/'info/licenses'
        if folder.is_dir():
            for license_file in folder.rglob('*'):
                if license_file.is_file():
                    relative='licenses/packages/'+meta.stem+'/'+license_file.relative_to(folder).as_posix()
                    # COPYING.LIB is a license text, not a static-link library.
                    if license_file.name.upper()=='COPYING.LIB':
                        old=STAGE/relative
                        if old.exists():old.unlink()
                        relative+='.txt'
                    add(license_file,relative)
    forbidden={'.py','.pyc','.pyo','.c','.cpp','.h','.hpp','.lib','.obj','.pdb','.map','.pt','.pth','.npz','.onnx','.tkw'}
    actual=[p for p in STAGE.rglob('*') if p.is_file() and p!=STAGE/'manifest.json']
    assert not [p for p in actual if p.suffix.lower() in forbidden]
    assert not any('ralcwi' in p.relative_to(STAGE).as_posix().lower() for p in actual)
    assert not (STAGE/'python/python.exe').exists()
    report=dict(schema=1,edition='native-default-ambe-only',files={p.relative_to(STAGE).as_posix():dict(bytes=p.stat().st_size,sha256=hashlib.sha256(p.read_bytes()).hexdigest()) for p in actual})
    (STAGE/'manifest.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    (ROOT/'diagnostics/native_release_dependencies.json').write_text(json.dumps(graph,indent=2),encoding='utf-8')
    print(json.dumps(dict(stage=str(STAGE),files=len(actual)+1,bytes=sum(p.stat().st_size for p in actual),native_binaries=len(graph))))


if __name__=='__main__':main()
