@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0build.ps1" %*
set "EXIT_CODE=%ERRORLEVEL%"
if "%EXIT_CODE%" neq "0" (
    echo.
    echo [!] Build failed with exit code %EXIT_CODE%.
)
if "%~1"=="" pause
exit /b %EXIT_CODE%
