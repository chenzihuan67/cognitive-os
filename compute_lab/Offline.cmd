@echo off
setlocal
pushd "%~dp0.." || exit /b 1
py -3 -B -E -s -S -m compute_lab.batch
set "RESULT=%ERRORLEVEL%"
popd
if not defined COS_BATCH_CI pause
exit /b %RESULT%
