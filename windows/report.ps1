$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$vpy = Join-Path $env:USERPROFILE '.n1\venv\Scripts\python.exe'
if (-not (Test-Path $vpy)) { Write-Host 'N1 не установлен. Запусти установку заново.'; Read-Host 'Нажми Enter'; exit 1 }
& $vpy -m n1 report
if ($LASTEXITCODE -eq 0) { Write-Host ''; Write-Host 'Отчёт отправлен в Избранное, перешли его Руслану. Нажми Enter.' }
else { Write-Host ''; Write-Host 'Отчёт не отправился. Сделай фото этого окна и пришли Руслану. Нажми Enter.' }
Read-Host
