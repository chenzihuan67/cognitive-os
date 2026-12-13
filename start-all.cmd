@echo off
setlocal
title Cognitive OS - Studio + Ollama
cd /d "%~dp0"
set "COGNITIVE_START_LOCAL=1"
call start-studio.cmd
