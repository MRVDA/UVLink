# UVLink installer for Windows - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink), GPL-3.0
# Installs UVLink for this user only: no admin password, nothing else on the computer is changed.
$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

$Here   = Split-Path -Parent (Split-Path -Parent $MyInvocation.MyCommand.Path)
$Dest   = Join-Path $env:LOCALAPPDATA "UVLink"
$PyDir  = Join-Path $Dest "python"
$AppDir = Join-Path $Dest "app"
$PyUrl  = "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.11.18%2B20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz"
$PySha  = "6d08094757f2f7a0dc7bd6f64bdbd4cab2210c4ba203344cd496b1d506c0379e"
$PyMark = Join-Path $PyDir "uvlink-python-3.11.18.txt"

function Say($t) { Write-Host ""; Write-Host "  $t" -ForegroundColor Green }
function Fail($t) {
    Write-Host ""; Write-Host "  Something went wrong:" -ForegroundColor Red; Write-Host "  $t" -ForegroundColor Red
    Write-Host "  Nothing else on your computer was changed. Try again, or ask your group's setup person."
    exit 1
}

Write-Host ""
Write-Host "  ============================================" -ForegroundColor DarkGreen
Write-Host "    Installing UVLink" -ForegroundColor Green
Write-Host "  ============================================" -ForegroundColor DarkGreen

try { Get-ChildItem -Path $Here -Recurse | Unblock-File } catch {}

# close UVLink if it is open
Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*UVLink.pyw*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }

New-Item -ItemType Directory -Force -Path $Dest | Out-Null

# 1. Python (downloaded once, about 30 MB, checked against a fixed checksum)
if (-not (Test-Path $PyMark)) {
    Say "Step 1 of 4: Downloading Python (one time only, needs internet)..."
    $Tmp = Join-Path $env:TEMP "uvlink-python.tar.gz"
    try { Invoke-WebRequest -Uri $PyUrl -OutFile $Tmp -UseBasicParsing } catch { Fail "Couldn't download Python. Check the internet connection." }
    $Got = (Get-FileHash -Algorithm SHA256 $Tmp).Hash.ToLower()
    if ($Got -ne $PySha) { Remove-Item $Tmp -Force; Fail "The Python download was damaged." }
    if (Test-Path $PyDir) { Remove-Item $PyDir -Recurse -Force }
    & "$env:SystemRoot\System32\tar.exe" -xzf $Tmp -C $Dest
    if ($LASTEXITCODE -ne 0) { Fail "Couldn't unpack Python." }
    Remove-Item $Tmp -Force
    Set-Content -Path $PyMark -Value "UVLink private Python"
} else {
    Say "Step 1 of 4: Python is already installed."
}
$Py  = Join-Path $PyDir "python.exe"
$Pyw = Join-Path $PyDir "pythonw.exe"
if (-not (Test-Path $Py)) { Fail "Python is missing after unpacking." }

# 2. The parts UVLink needs (included in the zip, no internet needed)
Say "Step 2 of 4: Installing the parts UVLink needs..."
$Wheels = Join-Path $Here "wheels\win_amd64"
& $Py -m pip install --disable-pip-version-check --no-warn-script-location --no-index --find-links $Wheels -r (Join-Path $Wheels "requirements.txt") | Out-Null
if ($LASTEXITCODE -ne 0) {
    & $Py -m ensurepip | Out-Null
    & $Py -m pip install --disable-pip-version-check --no-warn-script-location --no-index --find-links $Wheels -r (Join-Path $Wheels "requirements.txt") | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "Couldn't install the parts UVLink needs." }
}

# 3. UVLink itself
Say "Step 3 of 4: Copying UVLink..."
if (Test-Path $AppDir) { Remove-Item $AppDir -Recurse -Force }
Copy-Item -Path (Join-Path $Here "app") -Destination $AppDir -Recurse -Force
Copy-Item -Path (Join-Path $Here "Uninstall UVLink.bat") -Destination $Dest -Force
Copy-Item -Path (Join-Path $Here "installer\uninstall_windows.ps1") -Destination $Dest -Force

$Docs = Join-Path ([Environment]::GetFolderPath("MyDocuments")) "UVLink"
foreach ($f in @("Messages", "Files", "Forms", "Drafts")) { New-Item -ItemType Directory -Force -Path (Join-Path $Docs $f) | Out-Null }

# 4. Shortcuts on the desktop and in the Start menu
Say "Step 4 of 4: Adding the UVLink icon to your desktop..."
$Shell = New-Object -ComObject WScript.Shell
$Icon  = Join-Path $AppDir "uvlink\uvlink.ico"
$Places = @(
    (Join-Path ([Environment]::GetFolderPath("Desktop")) "UVLink.lnk"),
    (Join-Path ([Environment]::GetFolderPath("Programs")) "UVLink.lnk")
)
foreach ($L in $Places) {
    $S = $Shell.CreateShortcut($L)
    $S.TargetPath = $Pyw
    $S.Arguments = '"' + (Join-Path $AppDir "UVLink.pyw") + '"'
    $S.WorkingDirectory = $AppDir
    $S.IconLocation = $Icon
    $S.Description = "UVLink"
    $S.Save()
}

Write-Host ""
Write-Host "  ============================================" -ForegroundColor DarkGreen
Write-Host "    UVLink is installed." -ForegroundColor Green
Write-Host "    Double-click the UVLink icon on your desktop." -ForegroundColor Green
Write-Host "  ============================================" -ForegroundColor DarkGreen
Write-Host ""
