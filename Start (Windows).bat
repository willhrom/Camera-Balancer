@echo off
cd /d "%~dp0"
if exist .venv\ready goto run
set PY=python
where py >nul 2>nul && set PY=py -3
echo Setting up. This happens once and needs internet.
%PY% -m venv .venv || goto nopy
.venv\Scripts\python -m pip install -r requirements.txt || goto fail
echo ok> .venv\ready
:run
.venv\Scripts\python run.py
pause
exit /b
:nopy
echo.
echo Python was not found. Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH", then try again.
pause
exit /b
:fail
echo.
echo Setup could not download what it needs. Check the internet connection and try again.
pause
