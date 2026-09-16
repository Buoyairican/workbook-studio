@echo off
cd /d "%~dp0"
echo Installing Workbook Studio on this PC...
python -m venv .venv
if errorlevel 1 (
  py -3 -m venv .venv
  if errorlevel 1 goto failed
)
.venv\Scripts\python.exe -c "import sys; sys.exit(sys.version_info < (3, 10))"
if errorlevel 1 (
  echo Python 3.10 or newer is required.
  goto failed
)
.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m pip install -r requirements-ui.txt
if errorlevel 1 goto failed
where npm >nul 2>&1
if errorlevel 1 (
  echo Node.js/npm is missing. Install Node.js, then run this installer again.
  goto failed
)
call npm install
if errorlevel 1 goto failed
.venv\Scripts\python.exe -m playwright install chromium
if errorlevel 1 goto failed
.venv\Scripts\python.exe scripts\prepare_icons.py
if errorlevel 1 goto failed
echo.
echo Installation complete. Double-click "Launch Workbook Studio.cmd" to start.
pause
exit /b 0
:failed
echo.
echo Installation did not finish. Please keep this window open and review the error above.
pause
exit /b 1
