@echo off
setlocal
cd /d "%~dp0"
title DeltaSniper (debug console)
echo ============================================================
echo  Debug mode: everything is printed in this window.
echo  Use this when the normal launcher closes without a window.
echo ============================================================
echo.
where python.exe >nul 2>nul
if errorlevel 1 goto nopython
python.exe launcher.py --console
echo.
echo Exit code: %errorlevel%
pause
exit /b 0

:nopython
echo   Python was not found. Install Python 3.9+ and tick "Add Python to PATH".
pause
exit /b 1
