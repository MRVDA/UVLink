# UVLink uninstaller for Windows - Copyright (C) 2026 MRVDA (github.com/MRVDA/UVLink), GPL-3.0
$ProgressPreference = "SilentlyContinue"
$Dest = Join-Path $env:LOCALAPPDATA "UVLink"
$Docs = Join-Path ([Environment]::GetFolderPath("MyDocuments")) "UVLink"
Write-Host ""
Write-Host "  Removing UVLink..." -ForegroundColor Green
Get-CimInstance Win32_Process -Filter "Name = 'pythonw.exe' OR Name = 'python.exe'" -ErrorAction SilentlyContinue |
    Where-Object { $_.CommandLine -like "*UVLink.pyw*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 1
foreach ($L in @((Join-Path ([Environment]::GetFolderPath("Desktop")) "UVLink.lnk"),
                 (Join-Path ([Environment]::GetFolderPath("Programs")) "UVLink.lnk"))) {
    if (Test-Path $L) { Remove-Item $L -Force }
}
$Settings = Join-Path $env:APPDATA "UVLink"
if (Test-Path $Settings) { Remove-Item $Settings -Recurse -Force }
if (Test-Path $Docs) {
    Write-Host ""
    $A = Read-Host "  Keep your saved messages and files in Documents\UVLink? (Y = keep, N = delete)"
    if ($A -match "^[Nn]") { Remove-Item $Docs -Recurse -Force; Write-Host "  Saved messages deleted." }
    else { Write-Host "  Saved messages kept in Documents\UVLink." }
}
# the program folder is removed last (this script may be running from it)
Set-Location $env:TEMP
if (Test-Path $Dest) { Remove-Item $Dest -Recurse -Force -ErrorAction SilentlyContinue }
Write-Host ""
Write-Host "  UVLink has been removed." -ForegroundColor Green
Write-Host ""
