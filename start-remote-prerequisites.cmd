@echo off
setlocal
cd /d "%~dp0"
title Cognitive OS - Remote prerequisites
set PYTHONUTF8=1
where py >nul 2>&1
if errorlevel 1 (
  python -m pip install -r requirements-remote.txt
) else (
  py -3 -m pip install -r requirements-remote.txt
)
if errorlevel 1 goto failed
where cloudflared.exe >nul 2>&1
if not errorlevel 1 goto ready
where winget.exe >nul 2>&1
if errorlevel 1 goto manual
echo Installing official Cloudflare connector through Windows Package Manager...
winget install --id Cloudflare.cloudflared --exact --source winget --accept-source-agreements --accept-package-agreements
if errorlevel 1 goto manual
echo Installation completed. Restart Cognitive OS so it receives the updated PATH.
goto finish
:manual
echo Install Cloudflare's official Windows connector from its official download page.
start "" "https://developers.cloudflare.com/tunnel/downloads/"
echo Add cloudflared.exe to PATH, then restart Cognitive OS.
goto finish
:ready
echo Authentication dependencies and Cloudflare connector are available.
echo Start Cognitive OS and use Remote Access Settings. No network is opened by this script.
:finish
pause
exit /b 0
:failed
echo Installation failed. No remote listener was enabled.
pause
exit /b 1
