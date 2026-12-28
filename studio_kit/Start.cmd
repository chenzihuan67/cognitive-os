@echo off
setlocal
cd /d "%~dp0" || exit /b 1
where py.exe >nul 2>nul
if errorlevel 1 (
  python -I -S -B -X utf8 studio_kit\start.py
) else (
  py -3 -I -S -B -X utf8 studio_kit\start.py
)
set "rc=%ERRORLEVEL%"
if not "%rc%"=="0" echo Requires local Python 3.11+ and a complete extracted folder.
pause
exit /b %rc%
