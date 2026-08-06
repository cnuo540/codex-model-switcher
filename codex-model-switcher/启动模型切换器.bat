@echo off
setlocal
cd /d "%~dp0"

rem Silent start of the model switcher GUI (console hidden via VBS, GUI shows normally)
if "%~1"=="" (
  wscript.exe "%~dp0switcher-gui.vbs"
) else (
  set "PY="
  if exist "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" set "PY=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
  if not defined PY set "PY=python"
  "%PY%" "%~dp0codex_switcher.py" %*
)
exit /b
