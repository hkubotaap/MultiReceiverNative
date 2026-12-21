@echo off
rem Build chanbank.dll (C channel bank + DQPSK timing search for the RF backend) with MSVC.
rem FFTW comes from the radioconda / bundled python environment:
rem   build_chanbank.bat [python env dir]   (default: ..\..\..\..\python, else %USERPROFILE%\radioconda)
setlocal
cd /d "%~dp0"
set "PYDIR=%~1"
set "RF_PROGRAM=%~2"
if not defined RF_PROGRAM set "RF_PROGRAM=rf_backend.exe"
if not defined PYDIR if exist "%~dp0..\..\..\..\python\Library\include\fftw3.h" set "PYDIR=%~dp0..\..\..\..\python"
if not defined PYDIR set "PYDIR=%USERPROFILE%\radioconda"
if not exist "%PYDIR%\Library\include\fftw3.h" (
  echo [ERROR] fftw3.h not found under %PYDIR%\Library\include
  exit /b 1
)
where cl >nul 2>nul
if not errorlevel 1 goto build
rem (No parentheses blocks around %ProgramFiles(x86)%: its ")" ends them.)
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
for /f "usebackq delims=" %%i in (`call "%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSDIR=%%i"
if not defined VSDIR goto novs
call "%VSDIR%\VC\Auxiliary\Build\vcvars64.bat" >nul 2>nul
:build
cl /nologo /O2 /arch:AVX2 /fp:precise /W3 /wd4305 /LD /I"%PYDIR%\Library\include" /I"..\..\..\..\native_ui\src" chanbank.c dqpsk.c frame_refine.c sync_lookback.c viterbi.c frontend.c streamdsp.c sync_scan.c level_meter.c ambe_soft.c rf_correlator.c rf_lookback.c rf_gain.c py_float.c rf_monitors.c ..\..\..\..\native_ui\src\protocol_core.c /link /LIBPATH:"%PYDIR%\Library\lib" fftw3f.lib fftw3.lib /OUT:chanbank.dll
if errorlevel 1 exit /b 1
del /q chanbank.obj dqpsk.obj frame_refine.obj sync_lookback.obj viterbi.obj frontend.obj streamdsp.obj sync_scan.obj level_meter.obj ambe_soft.obj rf_correlator.obj rf_lookback.obj rf_gain.obj py_float.obj rf_monitors.obj protocol_core.obj chanbank.exp chanbank.lib 2>nul
echo built %~dp0chanbank.dll
rem rf_backend.exe: the same sources with the RF program's main (rf_backend_main.c)
cl /nologo /O2 /arch:AVX2 /fp:precise /W3 /wd4305 /EHsc /std:c++17 /utf-8 /I"%PYDIR%\Library\include" /I"..\..\..\..\native_ui\src" rf_backend_main.c rf_select.cpp mini_json.c remote_iq_client.c rf_server.c rf_radio.c rf_gain_loop.c rf_eye.c rf_control.c rf_dqpsk.c ..\..\..\..\native_ui\src\dqpsk_core.c ..\eye_native\eye.c ..\..\..\..\native_ui\src\ipc_tcp.c chanbank.c dqpsk.c frame_refine.c sync_lookback.c viterbi.c frontend.c streamdsp.c sync_scan.c level_meter.c ambe_soft.c rf_correlator.c rf_lookback.c rf_gain.c py_float.c rf_monitors.c ..\..\..\..\native_ui\src\protocol_core.c /link /LIBPATH:"%PYDIR%\Library\lib" fftw3f.lib fftw3.lib ws2_32.lib bcrypt.lib /OUT:"%RF_PROGRAM%"
if errorlevel 1 exit /b 1
del /q *.obj rf_backend.exp rf_backend.lib 2>nul
echo built %RF_PROGRAM%
rem rf_dqpsk.dll: the DQPSK branches' RTCM field parser for the tests (tests/test_rf_dqpsk.py); not shipped
cl /nologo /O2 /arch:AVX2 /fp:precise /W3 /wd4305 /LD /DRF_DQPSK_DLL /I"%PYDIR%\Library\include" /I"..\..\..\..\native_ui\src" rf_dqpsk.c mini_json.c py_float.c streamdsp.c dqpsk.c ..\..\..\..\native_ui\src\dqpsk_core.c ..\..\..\..\native_ui\src\ipc_tcp.c /link /LIBPATH:"%PYDIR%\Library\lib" ws2_32.lib /OUT:rf_dqpsk.dll
if errorlevel 1 exit /b 1
del /q *.obj rf_dqpsk.exp rf_dqpsk.lib 2>nul
echo built %~dp0rf_dqpsk.dll
exit /b 0
:novs
echo [ERROR] Visual Studio C++ build tools not found.
exit /b 1
