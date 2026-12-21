"""Install the validated artifact into the explicitly requested empty directory."""
from pathlib import Path
import hashlib
import json
import shutil

ROOT=Path(__file__).resolve().parents[1]
stage=ROOT/'diagnostics/MultiReceiverNative_release_20261219'
target=Path('D:/MultiReceiverNative')
assert not target.is_symlink() and not target.is_junction()
assert str(target.resolve()).lower()==r'd:\multireceivernative'
assert not target.exists() or not any(target.iterdir()),'Destination is no longer empty; no files were overwritten.'
validation=json.loads((ROOT/'diagnostics/native_release_validation/result.json').read_text())
assert validation['default_ambe_samples']==15360 and validation['synthetic_rf_exit']==0 and validation['web_http']==200
manifest=json.loads((stage/'manifest.json').read_text(encoding='utf-8'))
for name,record in manifest['files'].items():
    source=(stage/name).resolve()
    assert source.is_relative_to(stage.resolve()) and source.is_file()
    assert hashlib.sha256(source.read_bytes()).hexdigest()==record['sha256'],name
target.mkdir(parents=True,exist_ok=True)
for source in stage.rglob('*'):
    if source.is_file():
        dest=target/source.relative_to(stage)
        assert dest.resolve().is_relative_to(target.resolve())
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(source,dest)
for name,record in manifest['files'].items():
    dest=target/name
    assert dest.stat().st_size==record['bytes'] and hashlib.sha256(dest.read_bytes()).hexdigest()==record['sha256'],name
assert hashlib.sha256((target/'manifest.json').read_bytes()).digest()==hashlib.sha256((stage/'manifest.json').read_bytes()).digest()
files=[p for p in target.rglob('*') if p.is_file()]
assert len(files)==len(manifest['files'])+1
print(json.dumps(dict(destination=str(target),files=len(files),bytes=sum(p.stat().st_size for p in files),verified=True)))
