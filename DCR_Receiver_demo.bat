@echo off
rem Simulated reception (97 ch demo traffic): no SDR is opened and config\settings.json is not changed.
call "%~dp0DCR_Receiver.bat" --mock %*
