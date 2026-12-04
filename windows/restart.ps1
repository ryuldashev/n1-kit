$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
$vpy = Join-Path $env:USERPROFILE '.n1\venv\Scripts\python.exe'
if (-not (Test-Path $vpy)) { Write-Host 'N1 не установлен. Запусти установку заново.'; Read-Host 'Нажми Enter'; exit 1 }
& $vpy -m n1 restart
if ($LASTEXITCODE -eq 0) { Write-Host 'N1 перезапущен. Через минуту в «Избранном» придёт «N1 запущен».' }
else { Write-Host 'Не получилось перезапустить. Нажми ярлык «N1 — отчёт».' }
Read-Host 'Нажми Enter'
