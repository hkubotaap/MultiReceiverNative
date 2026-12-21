@echo off
rem DCR Receiver: the native window and its receiver controller. Everything is found relative to this folder.
setlocal
rem Receive without GNU Radio (C front end and channel bank on the native runtime).
rem To use GNU Radio instead, set STD_T98_NO_GR=0 before running this file.
if not defined STD_T98_NO_GR set "STD_T98_NO_GR=1"
rem The RF side runs as the C program app\core\rf\chanbank\rf_backend.exe (and the protocol service as
rem app\core\native\protocol_service_*.exe). To use the Python RF backend instead, set STD_T98_RF_PROGRAM=0.
if not defined STD_T98_RF_PROGRAM set "STD_T98_RF_PROGRAM=1"
rem The audio and secret-key services run as the C++ programs native_ui\bin\audio_service_native.exe and secret_service_native.exe.
rem To use the Python services instead, set STD_T98_AUDIO_NATIVE=0 and/or STD_T98_SECRET_NATIVE=0 before running this file.
if not defined STD_T98_AUDIO_NATIVE set "STD_T98_AUDIO_NATIVE=1"
if not defined STD_T98_SECRET_NATIVE set "STD_T98_SECRET_NATIVE=1"
rem The launcher and the controller are C++ programs (native_ui\bin\multireceiver_launcher.exe, controller_native.exe).
rem To use the Python controller instead, set STD_T98_CONTROLLER=python (the launcher then starts app\tools\run_native_receiver.py).
if exist "%~dp0native_ui\bin\multireceiver_launcher.exe" (
  start "" "%~dp0native_ui\bin\multireceiver_launcher.exe" %*
  exit /b 0
)
set "PY=%~dp0python\pythonw.exe"
if not exist "%PY%" (
  echo The Python runtime was not found: %~dp0python
  pause
  exit /b 1
)
start "" "%PY%" "%~dp0app\tools\run_native_receiver.py" %*
