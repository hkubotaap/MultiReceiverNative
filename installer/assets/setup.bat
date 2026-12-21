@echo off
rem DCR Receiver first-time setup for a new PC. Run once (it asks for administrator rights).
rem   1. installs the fonts the native window loads from C:\Windows\Fonts (only those that are missing)
rem   2. checks that the bundled Python runtime starts
setlocal
cd /d "%~dp0"

net session >nul 2>&1
if errorlevel 1 (
  echo Administrator rights are needed to install fonts. Asking for them...
  powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
  exit /b
)

echo [1/3] Fonts
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_fonts.ps1"
if errorlevel 1 (
  echo Some fonts could not be installed. See the messages above.
  set "FAILED=1"
)

echo [2/3] Bundled Python
if not exist "%~dp0python\python.exe" (
  echo The Python runtime was not found: %~dp0python
  echo Copy the whole python folder from the original PC.
  set "FAILED=1"
) else (
  "%~dp0python\python.exe" -B -c "import sys, numpy, scipy; print('  Python', sys.version.split()[0], '- numpy', numpy.__version__, '- scipy', scipy.__version__)"
  if errorlevel 1 set "FAILED=1"
)

echo [3/3] Vocoder files and relative paths
"%~dp0python\python.exe" -B "%~dp0app\tools\check_vocoder_bundle.py" --quick
if errorlevel 1 set "FAILED=1"

if not exist "%~dp0native_ui\bin\multireceiver_native.exe" (
  echo The native window was not found: native_ui\bin\multireceiver_native.exe
  set "FAILED=1"
)

echo.
if defined FAILED (
  echo Setup finished with problems.
) else (
  echo Setup finished. Start DCR_Receiver.bat (or DCR_Receiver_demo.bat to try without an SDR).
  echo For an RTL-SDR or HackRF, install the WinUSB driver once with Zadig: tools\zadig-2.9.exe
)
pause
