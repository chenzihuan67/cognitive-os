@echo off
setlocal
title Cognitive OS - Ollama (127.0.0.1:11434)
set "AIROOT=%~dp0..\.."
for %%I in ("%AIROOT%") do set "AIROOT=%%~fI"
set "OLLAMA_MODELS=%AIROOT%\Resources\Models\Ollama"
set "OLLAMA_HOST=127.0.0.1:11434"
set "OLLAMA_NO_CLOUD=1"
set "OLLAMA_NUM_PARALLEL=1"
set "OLLAMA_MAX_LOADED_MODELS=1"
set "OLLAMA_CONTEXT_LENGTH=8192"
set "OLLAMA_KEEP_ALIVE=0"
if not exist "%AIROOT%\Software\Ollama\ollama.exe" (
    echo Missing Ollama. Install standalone Ollama in Software\Ollama first.
    exit /b 1
)
if not exist "%OLLAMA_MODELS%" mkdir "%OLLAMA_MODELS%"
"%AIROOT%\Software\Ollama\ollama.exe" serve
