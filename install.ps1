# Monitor Systemu - instalator
#   install.ps1              instaluje/aktualizuje aplikację w Program Files + moduł pomiarowy
#   install.ps1 -SensorsOnly naprawia tylko moduł pomiarowy i sterownik (wywoływane z aplikacji)
#   install.ps1 -Uninstall   usuwa wszystko
# Wymaga uprawnień administratora (sam poprosi o zgodę UAC).
param([switch]$SensorsOnly, [switch]$Uninstall, [switch]$NoLaunch)
$ErrorActionPreference = 'Stop'

$id    = [Security.Principal.WindowsIdentity]::GetCurrent()
$admin = (New-Object Security.Principal.WindowsPrincipal $id).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $admin) {
  $a = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$PSCommandPath`"")
  if ($SensorsOnly) { $a += '-SensorsOnly' }; if ($Uninstall) { $a += '-Uninstall' }; if ($NoLaunch) { $a += '-NoLaunch' }
  Start-Process powershell.exe -Verb RunAs -ArgumentList $a -Wait
  exit
}

# błąd: pokaż komunikat i zaczekaj, zamiast zamknąć okno bez słowa
trap {
  Write-Host ''
  Write-Host "Instalacja nie powiodła się / Installation failed:" -ForegroundColor Red
  Write-Host "  $_" -ForegroundColor Red
  Write-Host ''
  Read-Host 'Naciśnij Enter, aby zamknąć / Press Enter to close' | Out-Null
  exit 1
}
$Host.UI.RawUI.WindowTitle = 'Monitor Systemu - instalacja'
Write-Host ''
Write-Host '  Monitor Systemu - instalacja' -ForegroundColor Cyan
Write-Host ''

$dest     = Join-Path $env:ProgramFiles 'MonitorSystemu'
$exe      = Join-Path $dest 'MonitorSystemu.exe'
$taskPath = '\MonitorSystemu\'
$taskName = 'Czujniki'
$uninstKey = 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\MonitorSystemu'
$links = @(
  (Join-Path ([Environment]::GetFolderPath('CommonPrograms'))        'Monitor Systemu.lnk'),
  (Join-Path ([Environment]::GetFolderPath('CommonDesktopDirectory')) 'Monitor Systemu.lnk')
)

function Stop-Sensors {
  Get-ScheduledTask -TaskPath $taskPath -TaskName $taskName -ErrorAction SilentlyContinue | Stop-ScheduledTask -ErrorAction SilentlyContinue
  Get-Process MonitorSystemu, PresentMon -ErrorAction SilentlyContinue |
    Where-Object { $_.Path -and $_.Path.StartsWith($dest, [StringComparison]::OrdinalIgnoreCase) } | Stop-Process -Force -ErrorAction SilentlyContinue
}

if ($Uninstall) {
  Stop-Sensors
  Get-Process MonitorSystemu -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  Unregister-ScheduledTask -TaskPath $taskPath -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
  $links | Where-Object { Test-Path $_ } | Remove-Item -Force
  Remove-Item $uninstKey -Recurse -Force -ErrorAction SilentlyContinue
  Start-Sleep 1
  # skrypt działa z folderu, który usuwamy - usunięcie kończy osobny proces
  Start-Process cmd.exe -WindowStyle Hidden -ArgumentList "/c timeout /t 2 >nul & rmdir /s /q `"$dest`""
  Write-Host 'Odinstalowano Monitor Systemu. Ustawienia zostają w %APPDATA%\MonitorSystemu.' -ForegroundColor Green
  Write-Host 'Sterownik PawnIO zostaje (mogą go używać inne programy) - usuniesz go w "Aplikacje zainstalowane".'
  exit
}

# ---- sprawdzenie środowiska (zanim cokolwiek zmienimy)
function Get-WebView2Version {
  $id = '{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
  foreach ($k in "HKLM:\SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\$id",
                 "HKLM:\SOFTWARE\Microsoft\EdgeUpdate\Clients\$id",
                 "HKCU:\SOFTWARE\Microsoft\EdgeUpdate\Clients\$id") {
    $v = (Get-ItemProperty $k -Name pv -ErrorAction SilentlyContinue).pv
    if ($v -and $v -ne '0.0.0.0') { return $v }
  }
  return $null
}
if (-not $SensorsOnly -and -not $Uninstall) {
  if (-not [Environment]::Is64BitOperatingSystem) { throw 'Monitor Systemu wymaga 64-bitowego Windows 10 lub 11.' }
  if ([Environment]::OSVersion.Version.Build -lt 17763) { throw 'Monitor Systemu wymaga Windows 10 w wersji 1809 lub nowszej (albo Windows 11). Zaktualizuj system.' }
  $net = (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full' -Name Release -ErrorAction SilentlyContinue).Release
  if (-not $net -or $net -lt 461808) { throw 'Brak .NET Framework 4.7.2 lub nowszego - zainstaluj go z Windows Update.' }

  if (-not (Get-WebView2Version)) {
    Write-Host 'Brakuje Microsoft Edge WebView2 Runtime (silnik okna aplikacji).' -ForegroundColor Yellow
    Write-Host 'Pobieram go od Microsoftu i instaluję...'
    $wv = Join-Path $env:TEMP 'MicrosoftEdgeWebview2Setup.exe'
    try {
      [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
      Invoke-WebRequest 'https://go.microsoft.com/fwlink/p/?LinkId=2124703' -OutFile $wv -UseBasicParsing
      $sig = Get-AuthenticodeSignature $wv
      if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'O=Microsoft Corporation') { throw 'zły podpis pliku' }
      Start-Process $wv -ArgumentList '/silent', '/install' -Wait
    } catch {
      Write-Host "Nie udało się zainstalować WebView2 automatycznie ($_)." -ForegroundColor Yellow
    } finally { Remove-Item $wv -Force -ErrorAction SilentlyContinue }
    if (-not (Get-WebView2Version)) {
      Start-Process 'https://developer.microsoft.com/microsoft-edge/webview2/'
      throw 'Zainstaluj "Evergreen Bootstrapper" ze strony, która się otworzyła, i uruchom Install.cmd ponownie.'
    }
    Write-Host 'WebView2 zainstalowany.' -ForegroundColor Green
  }
}

if (-not $SensorsOnly) {
  $src = Join-Path $PSScriptRoot 'dist\MonitorSystemu'
  if (-not (Test-Path (Join-Path $src 'MonitorSystemu.exe'))) { $src = Join-Path $PSScriptRoot 'MonitorSystemu' }
  if (-not (Test-Path (Join-Path $src 'MonitorSystemu.exe'))) { throw "Nie znaleziono plików programu obok instalatora." }

  Stop-Sensors
  Get-Process MonitorSystemu -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
  Start-Sleep -Milliseconds 500
  if (Test-Path $dest) { Remove-Item $dest -Recurse -Force }
  New-Item -ItemType Directory -Force $dest | Out-Null
  Copy-Item (Join-Path $src '*') $dest -Recurse -Force
  Copy-Item $PSCommandPath (Join-Path $dest 'install.ps1') -Force
  Get-ChildItem $dest -Recurse -File | Unblock-File   # pliki z pobranego ZIP-a

  # dawna instalacja w profilu użytkownika (wersje < 3.0)
  $old = Join-Path $env:LOCALAPPDATA 'Programs\MonitorSystemu'
  if (Test-Path $old) { Remove-Item $old -Recurse -Force -ErrorAction SilentlyContinue }
  foreach ($l in @((Join-Path ([Environment]::GetFolderPath('Programs')) 'Monitor Systemu.lnk'),
                   (Join-Path ([Environment]::GetFolderPath('Desktop'))  'Monitor Systemu.lnk'))) {
    if (Test-Path $l) { Remove-Item $l -Force }
  }

  $shell = New-Object -ComObject WScript.Shell
  foreach ($l in $links) {
    $s = $shell.CreateShortcut($l)
    $s.TargetPath = $exe; $s.WorkingDirectory = $dest; $s.IconLocation = "$exe,0"
    $s.Description = 'Monitor parametrów komputera'; $s.Save()
  }

  New-Item $uninstKey -Force | Out-Null
  $ver = (Get-Item $exe).VersionInfo.ProductVersion; if (-not $ver) { $ver = '3.0' }
  $props = @{
    DisplayName = 'Monitor Systemu'; DisplayIcon = "$exe,0"; Publisher = 'Monitor Systemu'; DisplayVersion = $ver
    InstallLocation = $dest; NoModify = 1; NoRepair = 1
    UninstallString = "powershell.exe -NoProfile -ExecutionPolicy Bypass -File `"$dest\install.ps1`" -Uninstall"
    EstimatedSize = [int]((Get-ChildItem $dest -Recurse -File | Measure-Object Length -Sum).Sum / 1KB)
  }
  foreach ($k in $props.Keys) { New-ItemProperty $uninstKey -Name $k -Value $props[$k] -Force | Out-Null }
}

if (-not (Test-Path $exe)) { throw "Aplikacja nie jest zainstalowana w $dest." }

# sterownik PawnIO (podpisany) - potrzebny do odczytu temperatury procesora
if (-not (Test-Path 'HKLM:\SYSTEM\CurrentControlSet\Services\PawnIO')) {
  $pawn = Get-ChildItem $dest -Recurse -Filter 'PawnIO_setup.exe' -ErrorAction SilentlyContinue | Select-Object -First 1
  if ($pawn -and (Get-AuthenticodeSignature $pawn.FullName).Status -eq 'Valid') {
    Write-Host 'Instaluję sterownik PawnIO...'
    $p = Start-Process $pawn.FullName -ArgumentList '-install', '-silent' -Wait -PassThru
    if ($p.ExitCode -ne 0) { Write-Warning "Instalator PawnIO zakończył się kodem $($p.ExitCode)." }
  } else { Write-Warning 'Brak podpisanego instalatora PawnIO - temperatura procesora nie będzie dostępna.' }
}

# moduł pomiarowy: zadanie systemowe (konto SYSTEM) uruchamiane przy starcie Windows, wznawiane po awarii
Stop-Sensors
$action    = New-ScheduledTaskAction -Execute $exe -Argument '--sensors' -WorkingDirectory $dest
$trigger   = New-ScheduledTaskTrigger -AtStartup
$principal = New-ScheduledTaskPrincipal -UserId 'NT AUTHORITY\SYSTEM' -LogonType ServiceAccount -RunLevel Highest
$settings  = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable `
               -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
               -MultipleInstances IgnoreNew -Priority 7
Register-ScheduledTask -TaskPath $taskPath -TaskName $taskName -Action $action -Trigger $trigger -Principal $principal `
  -Settings $settings -Description 'Monitor Systemu: odczyt czujników (FPS, temperatura CPU, SMART). Tylko odczyt.' -Force | Out-Null
Start-ScheduledTask -TaskPath $taskPath -TaskName $taskName
Write-Host "Moduł pomiarowy uruchomiony." -ForegroundColor Green

if (-not $SensorsOnly) {
  Write-Host "Zainstalowano: $exe" -ForegroundColor Green
  Write-Host 'Skróty: menu Start i pulpit ("Monitor Systemu").'
  Write-Host 'Odinstalowanie: Ustawienia > Aplikacje > Zainstalowane aplikacje > Monitor Systemu.'
  Write-Host ''
  Write-Host 'Gotowe! Uruchamiam aplikację... / Done! Starting the app...' -ForegroundColor Green
  if (-not $NoLaunch) {
    Start-Sleep 3
    # aplikację uruchamiamy BEZ uprawnień administratora (jako zwykły użytkownik, przez Eksploratora)
    Start-Process explorer.exe -ArgumentList "`"$exe`""
  }
}
