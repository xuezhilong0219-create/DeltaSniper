@echo off
setlocal
cd /d "%~dp0"
title DeltaSniper

rem This file is deliberately ASCII-only with CRLF line endings:
rem a .bat containing Chinese breaks under a different console codepage
rem (cmd slices the comment lines and runs them as commands).
rem All user-facing messages come from launcher.py instead.

rem Pick a real Python, skipping the Microsoft Store alias stub
rem (C:\...\WindowsApps\pythonw.exe just opens the Store).
set "PYW="
for /f "delims=" %%I in ('where pyw.exe 2^>nul') do if not defined PYW set "PYW=%%I"
if defined PYW goto launch
for /f "delims=" %%I in ('where pythonw.exe 2^>nul') do if not defined PYW set "PYW=%%I"
if not defined PYW goto nopython
echo "%PYW%" | find /i "WindowsApps" >nul
if not errorlevel 1 goto nopython

:launch
start "" "%PYW%" launcher.py
exit /b 0

:nopython
echo.
echo   Python was not found on this computer.
echo.
echo   1. Download Python 3.9 or newer: https://www.python.org/downloads/
echo   2. During setup, tick "Add Python to PATH".
echo   3. Double-click this file again.
echo.
pause
exit /b 1
