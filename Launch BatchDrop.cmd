@echo off
setlocal
set "runtime=%SystemDrive%\Python314\pythonw.exe"
if not exist "%runtime%" (
    for %%I in (pythonw.exe) do set "runtime=%%~$PATH:I"
)
if not exist "%runtime%" (
    echo BatchDrop needs Python 3 with Pillow and the MCP package installed.
    pause
    exit /b 1
)
start "BatchDrop" /D "%~dp0." "%runtime%" "%~dp0BatchDrop.pyw"
