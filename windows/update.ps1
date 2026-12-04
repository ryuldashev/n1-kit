$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}
$local = Join-Path (Split-Path -Parent $PSScriptRoot) 'install.ps1'
try {
  Invoke-RestMethod https://n1.marshub.uz/install.ps1 | Invoke-Expression
} catch {
  Write-Host 'Сайт обновлений недоступен — обновляю из локальной копии.'
  & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $local
}
