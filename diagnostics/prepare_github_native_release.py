from pathlib import Path
import hashlib,json,zipfile
root=Path.cwd()
original=Path('D:/MultiReceiverNative')
baseline=root/'diagnostics/MultiReceiverNative_release_20261219'
out=root/'diagnostics/native_release_artifacts'
repo=root/'diagnostics/github_MultiReceiverNative'
out.mkdir(exist_ok=True);repo.mkdir(exist_ok=True)
m=json.loads((baseline/'manifest.json').read_text(encoding='utf-8'))
files={}
for name,meta in m['files'].items():
 if name=='DCR_Replay.bat' and not (original/name).exists():continue
 source=baseline/name if name.startswith(('data/','config/')) else original/name
 assert source.is_file(),name
 data=source.read_bytes()
 assert hashlib.sha256(data).hexdigest()==meta['sha256'],name
 if name=='README.txt':
  text=data.decode('utf-8-sig')
  text='\n'.join(line for line in text.splitlines() if not line.startswith('DCR_Replay.bat'))+'\n'
  data=b'\xef\xbb\xbf'+text.encode('utf-8')
 files[name]=data
manifest=dict(schema=1,edition='native-default-ambe-only',files={n:dict(bytes=len(b),sha256=hashlib.sha256(b).hexdigest()) for n,b in files.items()})
files['manifest.json']=(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n').encode('utf-8')
for name in files:
 assert not name.lower().endswith(('.py','.pyc','.c','.cpp','.h','.hpp','.pdb','.obj','.pt','.onnx','.npz','.tkw'))
 assert 'ralcwi' not in name.lower()
 assert 'key_tool_instance' not in name and not name.endswith(('.sqlite3','-wal','-shm'))
assert set(n for n in files if n.startswith('data/'))=={'data/audio_settings.json','data/key_tool_config.json'}
version='v2026.12.19';filename=f'MultiReceiverNative-win64-{version}.zip'
archive=out/filename
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as z:
 for name,body in files.items():z.writestr('MultiReceiverNative/'+name,body)
with zipfile.ZipFile(archive) as z:
 assert z.testzip() is None
 for name,body in files.items():assert z.read('MultiReceiverNative/'+name)==body
sha=hashlib.sha256(archive.read_bytes()).hexdigest()
(out/(filename+'.sha256')).write_text(sha+'  '+filename+'\n',encoding='ascii')
(repo/'README.md').write_text('''# MultiReceiverNative

Windows x64向けの配布専用リポジトリです。開発用ソースは含みません。

## ダウンロード

[最新の配布版](https://github.com/hkubotaap/MultiReceiverNative/releases/latest)

ZIPを展開し、MultiReceiverNative/DCR_Receiver.bat を実行してください。
初期設定はRTL-SDRです。HackRFは画面でプロファイルを切り替えてください。

## 同梱内容

- ネイティブ受信画面・記録確認ツール・RF配信・無線機接続
- 既定のAMBE+2再生エンジン
- 必要な実行時DLL、実行用画面資産、ライセンス文書

RALCWIボコーダー、追加AMBE+2エンジン、Python本体、研究用・AI音声強調モデルは同梱しません。
個人設定、受信・録音データ、実行中の管理ファイルも含みません。
python フォルダーには実行時DLLだけを配置しています。

Windows標準の日本語フォントと、SDRに対応したUSBドライバーが必要です。
ライセンス文書はZIP内の licenses を参照してください。

各Releaseの .sha256 ファイルと、展開後の manifest.json でファイルを照合できます。
''',encoding='utf-8')
(repo/'release-manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
(repo/'SHA256SUMS').write_text(sha+'  '+filename+'\n',encoding='ascii')
notes='''Windows x64向け・ソースなしの配布版です。

- AMBE+2は既定エンジンのみ
- RALCWIボコーダー・追加AMBE+2エンジン・Python本体は非同梱
- 個人設定・録音・実行中の管理ファイルは非同梱
- DLL依存関係、合成RF入力、既定AMBE+2復号、Web画面の応答を検証済み

ZIPを展開し、MultiReceiverNative/DCR_Receiver.bat を実行してください。
初回の記録一覧表示では詳細索引を作成します。
'''
(out/'release-notes.md').write_text(notes,encoding='utf-8')
(out/'artifact-report.json').write_text(json.dumps(dict(version=version,file=filename,files=len(files),bytes=archive.stat().st_size,sha256=sha),indent=2),encoding='utf-8')
print(json.dumps(dict(repo=str(repo),archive=str(archive),files=len(files),bytes=archive.stat().st_size,sha256=sha)))
