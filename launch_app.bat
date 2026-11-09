@echo off
setlocal
cd /d "%~dp0"
wscript.exe //B //Nologo "%~dp0TNCSC_ID_Card.vbs"
endlocal
