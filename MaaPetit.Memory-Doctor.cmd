@echo off
setlocal
cd /d "%~dp0"
pwsh.exe -NoLogo -NoProfile -File "%~dp0scripts\memory-doctor.ps1" %*
set "status=%ERRORLEVEL%"
if "%~1"=="" pause
exit /b %status%
