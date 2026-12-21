import sys; sys.stdout.reconfigure(encoding='utf-8', errors='replace')
import os,subprocess,json
from pathlib import Path
root=Path.cwd()
finder=Path(os.environ['ProgramFiles(x86)'])/'Microsoft Visual Studio/Installer/vswhere.exe'
vs=json.loads(subprocess.check_output([str(finder),'-latest','-products','*','-requires','Microsoft.VisualStudio.Component.VC.Tools.x86.x64','-format','json','-utf8'],encoding='utf-8'))[0]
dev=Path(vs['installationPath'])/'Common7/Tools/VsDevCmd.bat'
out=subprocess.check_output(f'cmd.exe /d /s /c ""{dev}" -arch=x64 -host_arch=x64 >nul && set"',text=True)
env=dict(os.environ)
for line in out.splitlines():
 k,sep,v=line.partition('=')
 if sep and k:env[k.upper()]=v
env['VSLANG']='1033'
r=subprocess.run(['cmake','--build','native_ui/build','--parallel','2','--target','controller_native','recording_tool_native','audio_service_native','rfplan_plan','web_receiver_native','controller_vocoders','controller_specs'],env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
(root/'diagnostics/native_release_build.log').write_bytes(r.stdout)
print(r.stdout.decode('utf-8',errors='replace')[-5000:])
r.check_returncode()
