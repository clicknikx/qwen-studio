@echo off
title Qwen Studio 3 - Qwen-Image 2.1
cd /d "%~dp0"

echo ===================================================================
echo   Qwen Studio 3  -  Qwen-Image 2.1 (ComfyUI)  +  Lutheos agent
echo   UI:   http://127.0.0.1:7860
echo   API:  http://127.0.0.1:7860/docs   (tools: /api/tools)
echo ===================================================================
echo.

set PYTHON="A:\ComfyUI\venv\Scripts\python.exe"

if not exist %PYTHON% (
    echo [ERROR] Python environment not found at A:\ComfyUI\venv
    pause
    exit /b 1
)

:: Tip: ComfyUI is started automatically (with live previews) if it is not running.
start "" powershell -NoProfile -Command "Start-Sleep -Seconds 3; Start-Process 'http://127.0.0.1:7860'"

%PYTHON% server.py

pause
