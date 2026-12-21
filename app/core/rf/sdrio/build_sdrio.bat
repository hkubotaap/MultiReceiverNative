@echo off
rem Build sdrio.dll (RTL-SDR / HackRF device layer for the RF backend) with MSVC.
rem No import libraries are needed: librtlsdr and libhackrf are loaded at run time.
setlocal
cd /d "%~dp0"
where cl >nul 2>nul
if not errorlevel 1 goto build
rem (No parentheses blocks around %ProgramFiles(x86)%: its ")" ends them.)
set "VSWHERE=%ProgramFiles(x86)%\Microsoft Visual Studio\Installer\vswhere.exe"
for /f "usebackq delims=" %%i in (`call "%VSWHERE%" -latest -products * -requires Microsoft.VisualStudio.Component.VC.Tools.x86.x64 -property installationPath`) do set "VSDIR=%%i"
if not defined VSDIR goto novs
call "%VSDIR%\VC\Auxiliary\Build\vcvars64.bat" >nul 2>nul
:build
cl /nologo /O2 /arch:AVX2 /W3 /LD sdrio.c /link /OUT:sdrio.dll
if errorlevel 1 exit /b 1
del /q sdrio.obj sdrio.exp sdrio.lib 2>nul
echo built %~dp0sdrio.dll
exit /b 0
:novs
echo [ERROR] Visual Studio C++ build tools not found.
exit /b 1
