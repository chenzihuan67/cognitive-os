@echo off
setlocal
pushd "%~dp0.." || exit /b 1
set "PY=D:\AI\Projects\cos-personal-mcp\venv\Scripts\python.exe"
if defined RUNNER_TEMP if exist "%RUNNER_TEMP%\cos-prepared\venv\Scripts\python.exe" set "PY=%RUNNER_TEMP%\cos-prepared\venv\Scripts\python.exe"
set "PATH=%PATH%;%LOCALAPPDATA%\agy\bin;%ProgramFiles%\GitHub CLI"
if "%~1"=="--verify" (
  "%PY%" -I -B -c "import sys,runpy;sys.path.insert(0,'.');runpy.run_module('compute_lab.relay',run_name='__main__')" --verify
) else (
  "%PY%" -I -B -u -c "import sys,runpy;sys.path.insert(0,'.');runpy.run_module('compute_lab.relay',run_name='__main__')"
)
set "RESULT=%ERRORLEVEL%"
popd
if not "%~1"=="--verify" pause
exit /b %RESULT%
