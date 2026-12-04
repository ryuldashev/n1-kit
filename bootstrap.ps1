# N1 bootstrap for Windows: irm https://n1.marshub.uz/install.ps1 | iex
# ASCII only on purpose: PowerShell 5.1 may decode a downloaded script with the wrong codepage.
# Fetches the kit (stable tag, else main) into %USERPROFILE%\n1-kit and runs install.ps1 from disk.
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Repo = 'ryuldashev/n1-kit'
$Kit = if ($env:N1_KIT_DIR) { $env:N1_KIT_DIR } else { Join-Path $env:USERPROFILE 'n1-kit' }
$Ref = if ($env:N1_KIT_REF) { $env:N1_KIT_REF } else { 'stable' }

function Get-Zip($ref) {
  $tmp = Join-Path $env:TEMP ('n1-' + [guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $tmp | Out-Null
  $zip = Join-Path $tmp 'kit.zip'
  $urls = @("https://github.com/$Repo/archive/refs/tags/$ref.zip", "https://github.com/$Repo/archive/refs/heads/$ref.zip", "https://github.com/$Repo/archive/refs/heads/main.zip")
  $ok = $false
  foreach ($u in $urls) {
    try { Invoke-WebRequest -UseBasicParsing -Uri $u -OutFile $zip; $ok = $true; break } catch { }
  }
  if (-not $ok) { throw 'could not download the N1 kit from GitHub' }
  Expand-Archive -Path $zip -DestinationPath $tmp -Force
  $src = Get-ChildItem -Path $tmp -Directory | Select-Object -First 1
  if (Test-Path $Kit) { Remove-Item -Recurse -Force $Kit }
  Move-Item -Path $src.FullName -Destination $Kit
  Remove-Item -Recurse -Force $tmp
}

Write-Host 'N1: downloading...'
try {
  Get-Zip $Ref
} catch {
  Write-Host "N1: download failed: $($_.Exception.Message)" -ForegroundColor Red
  Write-Host 'Check the internet connection and run the same line again.'
  return
}
$env:N1_AT_STABLE = if ($Ref -eq 'stable') { '1' } else { '' }
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $Kit 'install.ps1') @args
