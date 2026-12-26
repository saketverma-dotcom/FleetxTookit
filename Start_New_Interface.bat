@echo off
rem Runs FleetX Toolkit from source, to try it before a release. The first start installs what it needs.
cd /d "%~dp0"
set PY=.venv-new\Scripts\python.exe
if not exist "%PY%" (
  echo First start: setting up, this can take a few minutes...
  py -3 -m venv .venv-new 2>nul || python -m venv .venv-new
  if not exist "%PY%" goto nopython
)
"%PY%" -c "import PySide6.QtWidgets, requests, openpyxl, keyring" 2>nul
if errorlevel 1 (
  "%PY%" -m pip install -r requirements.txt
  if errorlevel 1 goto noinstall
)
"%PY%" FleetX_Toolkit.py
if errorlevel 1 pause
exit /b
:nopython
echo Python was not found. Install Python 3.12 from python.org, then run this again.
pause
exit /b 1
:noinstall
echo The setup could not finish. Send the text above to Claude.
pause
exit /b 1
