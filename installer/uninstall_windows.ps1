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
$Msgs = Join-Path $Settings "messages.dat"
$Keep = $true
if ((Test-Path $Docs) -or (Test-Path $Msgs)) {
    Write-Host ""
    $A = Read-Host "  Keep your messages (Inbox, Sent and Documents\UVLink)? (Y = keep, N = delete)"
    if ($A -match "^[Nn]") { $Keep = $false }
}
if (Test-Path $Settings) {
    if ($Keep) { Get-ChildItem $Settings -Force | Where-Object { $_.Name -ne "messages.dat" } | Remove-Item -Recurse -Force }
    else { Remove-Item $Settings -Recurse -Force }
}
if (Test-Path $Docs) {
    if ($Keep) { Write-Host "  Messages kept." }
    else { Remove-Item $Docs -Recurse -Force; Write-Host "  Messages deleted." }
}
# the program folder is removed last (this script may be running from it)
Set-Location $env:TEMP
if (Test-Path $Dest) { Remove-Item $Dest -Recurse -Force -ErrorAction SilentlyContinue }
Write-Host ""
Write-Host "  UVLink has been removed." -ForegroundColor Green
Write-Host ""
