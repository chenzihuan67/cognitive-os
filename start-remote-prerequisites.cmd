@echo off
setlocal
cd /d "%~dp0"
title Cognitive OS - Remote prerequisites
set PYTHONUTF8=1
set "PYTHONHOME="
set "PYTHONPATH="
if not defined LOCALAPPDATA goto failed
set "RUNTIME=%LOCALAPPDATA%\CognitiveOS-Runtime\remote-v1"
set "VENV_PY=%RUNTIME%\Scripts\python.exe"
if /i "%~1"=="--check" goto check
if exist "%VENV_PY%" goto install
echo Preparing a separate Python environment for Managed Ship...
where py >nul 2>&1
if errorlevel 1 (
  python -m venv "%RUNTIME%"
) else (
  py -3 -m venv "%RUNTIME%"
)
if errorlevel 1 goto failed
:install
"%VENV_PY%" -I -c "import sys; sys.exit(0 if sys.prefix != sys.base_prefix and sys.version_info >= (3,11) else 1)"
if errorlevel 1 goto failed
echo Checking and installing authentication packages in the dedicated environment...
if exist "offline-wheels\" goto offline
"%VENV_PY%" -I -m pip --require-virtualenv install -r requirements-remote.txt
if errorlevel 1 goto failed
goto check
:offline
echo Using local authentication wheels. Standard Windows x64 CPython 3.11-3.14 only.
"%VENV_PY%" -I -m pip --isolated --disable-pip-version-check --require-virtualenv install --no-index --no-cache-dir --only-binary=:all: --require-hashes --find-links=offline-wheels -r requirements-remote-win.lock
if not errorlevel 1 goto check
echo Offline preparation failed. Verify the complete offline-wheels folder and Python version.
goto failed
:check
if not exist "%VENV_PY%" goto failed
echo Checking dependencies, Tk, JWT, signature support and the Ship entry...
"%VENV_PY%" -I -m pip check
if errorlevel 1 goto failed
"%VENV_PY%" -I -c "from jwt import PyJWKClient; from jwt.algorithms import RSAAlgorithm; from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey; import tkinter"
if errorlevel 1 goto failed
"%VENV_PY%" -m cognitive_os.ship_update --help >nul
if errorlevel 1 goto failed
where cloudflared.exe >nul 2>&1
if not errorlevel 1 goto ready
if exist "%ProgramFiles%\cloudflared\cloudflared.exe" goto ready
if exist "%ProgramFiles(x86)%\cloudflared\cloudflared.exe" goto ready
if /i "%~1"=="--check" goto manual
where winget.exe >nul 2>&1
if errorlevel 1 goto manual
echo Installing official Cloudflare connector through Windows Package Manager...
winget install --id Cloudflare.cloudflared --exact --source winget --accept-source-agreements --accept-package-agreements
if errorlevel 1 goto manual
echo Rechecking installed connector...
call "%~f0" --check
exit /b %ERRORLEVEL%
:manual
echo The Cloudflare connector was not verified. Install it and check PATH.
echo https://developers.cloudflare.com/tunnel/downloads/
if /i "%~1"=="--check" exit /b 2
if /i not "%~1"=="--prepare" if not defined GITHUB_ACTIONS pause
exit /b 2
:ready
echo Authentication dependencies and connector executable found. Public access is not verified.
:finish
echo Use start-managed-ship.cmd with the existing instance. No remote listener was enabled.
if /i "%~1"=="--check" exit /b 0
if /i not "%~1"=="--prepare" if not defined GITHUB_ACTIONS pause
exit /b 0
:failed
echo Remote runtime unavailable. Check Python 3.11+, Tk and dependency installation.
echo No remote listener was enabled.
if /i "%~1"=="--check" exit /b 1
if /i not "%~1"=="--prepare" if not defined GITHUB_ACTIONS pause
exit /b 1
