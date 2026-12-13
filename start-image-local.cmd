@echo off
setlocal
title Cognitive OS - ComfyUI Image (127.0.0.1:8188)
cd /d "%~dp0"
set PYTHONUTF8=1
where py >nul 2>&1
if errorlevel 1 (
  python -m cognitive_os.studio_image_setup --local-models
) else (
  py -3 -m cognitive_os.studio_image_setup --local-models
)
if errorlevel 1 pause
