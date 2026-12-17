@echo off
chcp 65001 >nul
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 goto use_py
python app.py --open
goto finished
:use_py
where py >nul 2>nul
if errorlevel 1 goto missing
py -3 app.py --open
goto finished
:missing
echo Python 3.10 or newer is required. Install Python and run this file again.
:finished
pause
