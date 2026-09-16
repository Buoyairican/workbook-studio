@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Workbook Studio is not installed yet. Double-click "Install Workbook Studio.cmd" first.
  pause
  exit /b 1
)
start "" /b ".venv\Scripts\pythonw.exe" -m workbook_studio.launch
