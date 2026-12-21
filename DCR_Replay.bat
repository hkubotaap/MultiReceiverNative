@echo off
rem Display replay only (native_ui\data trace): no receiver services, no Python.
setlocal
set "native=%~dp0native_ui\bin\multireceiver_native.exe"
if not exist "%native%" (
  echo The native window has not been built. Run: python\python.exe app\tools\build_native_ui.py
  pause
  exit /b 1
)
start "" "%native%" %*
