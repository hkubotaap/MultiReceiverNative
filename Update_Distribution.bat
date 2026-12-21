@echo off
setlocal
cd /d "%~dp0"
rem Refresh selected AI models/code and copy only changed runtime files.
"%~dp0python\python.exe" -B "%~dp0app\tools\publish_distribution.py" %*
exit /b %errorlevel%
