@echo off
rem Monitor Systemu - instalacja / installation
if not exist "%~dp0install.ps1" goto zip
if not exist "%~dp0MonitorSystemu\MonitorSystemu.exe" goto zip
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
exit /b
:zip
echo.
echo  Najpierw rozpakuj caly plik ZIP: prawy przycisk myszy na ZIP ^> "Wyodrebnij wszystkie...",
echo  a potem uruchom Install.cmd z rozpakowanego folderu.
echo.
echo  Extract the whole ZIP first (right-click ^> "Extract All..."), then run Install.cmd from that folder.
echo.
pause
