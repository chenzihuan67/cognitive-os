@echo off
setlocal
cd /d "%~dp0"
echo Cognitive OS - isolated public media checks
echo Uses Python 3.14 and temporary hash-pinned wheels. No private media or accounts.
where py.exe >nul 2>nul
if errorlevel 1 (
  python -I -B -X utf8 windows_accept.py
) else (
  py -3.14 -I -B -X utf8 windows_accept.py
)
set "result=%ERRORLEVEL%"
if /i not "%~1"=="--ci" pause
exit /b %result%
