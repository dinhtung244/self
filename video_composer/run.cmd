@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
if not exist ".venv\Scripts\python.exe" (
    echo Run setup.cmd first. See README.md for FFmpeg setup.
    exit /b 1
)
if "%~1"=="" goto ui
if /i "%~1"=="ui" goto uiargs
".venv\Scripts\python.exe" -m video_composer compose %*
exit /b %errorlevel%
:ui
".venv\Scripts\python.exe" -m video_composer ui
exit /b %errorlevel%
:uiargs
".venv\Scripts\python.exe" -m video_composer %*
exit /b %errorlevel%
