@echo off
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
where uv >nul 2>nul
if errorlevel 1 (
    echo Install uv first: https://docs.astral.sh/uv/getting-started/installation/
    exit /b 1
)
if /i "%~1"=="tts" goto tts
if /i "%~1"=="all" goto all
if not "%~1"=="" (
    echo Usage: setup.cmd [tts^|all]
    exit /b 1
)
uv sync --locked --python 3.13
if errorlevel 1 exit /b 1
goto doctor
:tts
uv sync --locked --python 3.13 --extra tts
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m video_composer models --tts
if errorlevel 1 exit /b 1
goto doctor
:all
uv sync --locked --python 3.13 --extra tts --extra asr
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m video_composer models --tts --whisper small
if errorlevel 1 exit /b 1
:doctor
".venv\Scripts\python.exe" -m video_composer doctor
if errorlevel 1 (
    echo FFmpeg check failed. Add full FFmpeg to PATH or set FFMPEG and FFPROBE.
    exit /b 1
)
echo Ready. Run run.cmd to open the local interface.
exit /b 0
