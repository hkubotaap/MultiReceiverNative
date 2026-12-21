@echo off
rem Experimental RALCWI pitch preview of one recording (drag a .t98raw or full-frame EDU .jsonl onto this file).
cd /d "%~dp0"
echo Experimental RALCWI pitch preview. Compatible speech decoding is incomplete.
if "%~1"=="" (
    echo Drag a RALCWI .t98raw or full-frame EDU .jsonl onto this batch file.
    pause
    exit /b 2
)
"%~dp0python\python.exe" "%~dp0research\ralcwi\ralcwi_external_decoder.py" decode "%~1" --pitch-preview --level-dbfs -30
pause
