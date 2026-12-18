@echo off
setlocal
chcp 65001 >nul
rem Kkudeok backend launcher. Supports paths with spaces/Korean via %~dp0.
rem Default bind is 127.0.0.1 (this PC only). For a real phone use "adb reverse tcp:8000 tcp:8000"
rem or set KKUDEOK_HOST=0.0.0.0 and allow port 8000 in the firewall (see README.md).
set "ROOT=%~dp0"
set "BE=%ROOT%backend"
if not exist "%BE%\.venv\Scripts\python.exe" (
  echo [setup] creating virtual environment...
  python -m venv "%BE%\.venv" || goto :err
  "%BE%\.venv\Scripts\python.exe" -m pip install -r "%BE%\requirements.txt" || goto :err
)
pushd "%BE%"
"%BE%\.venv\Scripts\python.exe" "%BE%\run.py"
set "RC=%errorlevel%"
popd
exit /b %RC%
:err
echo [error] setup failed.
exit /b 1
