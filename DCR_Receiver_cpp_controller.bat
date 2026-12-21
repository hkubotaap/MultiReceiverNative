@echo off
rem DCR Receiver with the C++ controller (native_ui\bin\controller_native.exe) instead of the Python one.
rem The features not ported yet run in a Python follower that the C++ controller starts by itself.
setlocal
set "STD_T98_CONTROLLER=native"
call "%~dp0DCR_Receiver.bat" %*
