@echo off
cd /d "%~dp0"
"%~dp0native_ui\bin\web_receiver_native.exe" --root "%~dp0."
if errorlevel 1 pause
