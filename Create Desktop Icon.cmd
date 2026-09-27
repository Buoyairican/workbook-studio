@echo off
rem Puts a "Workbook Studio" icon on the desktop that opens Studio with one double-click.
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" (
  echo Workbook Studio is not installed yet. Double-click "Install Workbook Studio.cmd" first.
  if /i not "%~1"=="/quiet" pause
  exit /b 1
)
set "WS_HOME=%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$h = $env:WS_HOME.TrimEnd('\'); $desktop = [Environment]::GetFolderPath('Desktop'); $link = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $desktop 'Workbook Studio.lnk')); $link.TargetPath = (Join-Path $h '.venv\Scripts\pythonw.exe'); $link.Arguments = '-m workbook_studio.launch'; $link.WorkingDirectory = $h; $link.IconLocation = (Join-Path $h 'workbook_studio\web\studio.ico') + ',0'; $link.Description = 'Open Workbook Studio'; $link.Save()"
if errorlevel 1 (
  echo The desktop icon could not be created.
  if /i not "%~1"=="/quiet" pause
  exit /b 1
)
echo The Workbook Studio icon is on your desktop. Double-click it to open Studio.
if /i not "%~1"=="/quiet" pause
exit /b 0
