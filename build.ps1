# Buduje program i paczkę ZIP do wydania (release\MonitorSystemu-<wersja>.zip)
#   python -m pip install -r requirements.txt
#   powershell -ExecutionPolicy Bypass -File .\build.ps1
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$ver = (Select-String -Path app.py -Pattern 'VERSION = "([^"]+)"').Matches[0].Groups[1].Value

python -m PyInstaller --noconfirm --clean --windowed --onedir --name MonitorSystemu --icon icon.ico `
  --add-data "ui;ui" --add-data "icon.ico;." --add-data "vendor;vendor" `
  --hidden-import pystray._win32 --hidden-import gpu_generic --exclude-module tkinter app.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller nie zbudował programu.' }

$pkg = "release\MonitorSystemu-$ver"
if (Test-Path release) { Remove-Item release -Recurse -Force }
New-Item -ItemType Directory -Force $pkg | Out-Null
Copy-Item dist\MonitorSystemu "$pkg\MonitorSystemu" -Recurse
Copy-Item install.ps1, Install.cmd, CZYTAJ-MNIE.txt, LICENSE, THIRD_PARTY_NOTICES.md $pkg
# w ZIP-ie jeden folder - "Wypakuj tutaj" nie rozsypie plików po Pobranych
Compress-Archive $pkg "release\MonitorSystemu-$ver.zip" -Force
Write-Host "Gotowe: release\MonitorSystemu-$ver.zip" -ForegroundColor Green
