@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Workbook Studio is not installed yet. Double-click "Install Workbook Studio.cmd" first.
  pause
  exit /b 1
)
echo Exporting your Studio library for the Claude Project...
".venv\Scripts\python.exe" -m workbook_studio.project_export
if errorlevel 1 (
  echo The export did not finish. Copy the message above and send it to Claude.
  pause
)
