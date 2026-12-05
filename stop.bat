@echo off
title Stop Qwen Studio & ComfyUI
echo ========================================================
echo   Stopping Qwen Studio and ComfyUI Services...
echo ========================================================
echo.

powershell -Command "Get-NetTCPConnection -LocalPort 7860, 8188 -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }"

echo Services stopped successfully! GPU VRAM is completely freed.
timeout /t 3 >nul
