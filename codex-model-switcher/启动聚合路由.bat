@echo off
setlocal
cd /d "%~dp0"

rem Silent background start of the aggregation Router (window hidden via VBS)
wscript.exe "%~dp0router-silent.vbs"
exit /b
