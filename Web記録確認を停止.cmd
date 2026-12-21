@echo off
cd /d "%~dp0"
"%~dp0native_ui\bin\web_receiver_native.exe" --stop
if errorlevel 1 pause
