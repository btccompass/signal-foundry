@echo off
title Deltron Swing
cd /d "%~dp0"
set PY=
py -3 -c "import sys" >nul 2>nul && set PY=py -3
if not defined PY python -c "import sys" >nul 2>nul && set PY=python
if not defined PY (
  echo Python is not installed. Get it free from python.org, tick "Add python.exe to PATH", then open this again.
  pause
  exit /b 1
)
set LINK=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Deltron Swing.bat
> "%LINK%" echo @echo off
>> "%LINK%" echo start "Deltron Swing" /min "%~dp02-start.bat"
if exist "%LINK%" (echo Done. It now starts by itself when you sign in to Windows.) else (echo That did not work.)
pause
