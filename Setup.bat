@echo off
setlocal
cd /d "%~dp0"
title TNCSC ID Card Studio - Setup
echo.
echo  TNCSC ID Card Studio - one-time setup
echo  -------------------------------------
echo.

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY where python >nul 2>nul && set "PY=python"
if not defined PY (
    echo  Python 3.11 or newer is required. Install it from https://www.python.org/downloads/
    echo  and tick "Add python.exe to PATH", then run Setup again.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\pythonw.exe" (
    echo  Creating the private Python environment...
    %PY% -m venv .venv || goto :failed
)
echo  Installing components (needs internet once, about 60 MB)...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt || goto :failed

echo  Checking the offline OCR models...
".venv\Scripts\python.exe" -c "from core.local_ocr import session; session('det'); session('rec')" || goto :failed

echo  Adding Desktop and Start Menu shortcuts...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$s = New-Object -ComObject WScript.Shell; $root = (Get-Location).Path;" ^
  "foreach ($dir in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {" ^
  "  $l = $s.CreateShortcut((Join-Path $dir 'TNCSC ID Card Studio.lnk'));" ^
  "  $l.TargetPath = Join-Path $env:WINDIR 'System32\wscript.exe';" ^
  "  $l.Arguments = '//B //Nologo \"' + (Join-Path $root 'TNCSC_ID_Card.vbs') + '\"';" ^
  "  $l.WorkingDirectory = $root; $l.IconLocation = (Join-Path $root 'assets\icon.ico');" ^
  "  $l.Description = 'Make TNCSC employee ID cards from scanned forms'; $l.Save() }" || goto :failed

echo.
echo  Done. Open "TNCSC ID Card Studio" from the Desktop or Start Menu.
echo  Forms are read on this computer; internet is only used if you turn on the online double-check.
echo.
pause
exit /b 0

:failed
echo.
echo  Setup did not finish. Check the message above and run Setup again.
pause
exit /b 1
