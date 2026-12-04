# N1 installer for Windows 10/11 (native, no WSL, no admin).
#   powershell -ExecutionPolicy Bypass -File install.ps1            full install / update
#   ... -Clean                                                       clean reinstall (keeps Telegram login, config, keys)
#   $env:N1_SKIP_INIT=1      only venv + deps + shortcuts (no login, no autostart)
#   $env:N1_SKIP_SERVICE=1   do not install autostart
#   $env:N1_NO_TELEMETRY=1   send no anonymous install statistics
param([switch]$Clean)
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
try { [Console]::OutputEncoding = [System.Text.Encoding]::UTF8; $OutputEncoding = [System.Text.Encoding]::UTF8 } catch {}
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}

$Kit = Split-Path -Parent $MyInvocation.MyCommand.Path
if ($env:N1_CLEAN -eq '1') { $Clean = $true }
$N1Home = if ($env:N1_HOME) { $env:N1_HOME } else { Join-Path $env:USERPROFILE '.n1' }
$env:N1_HOME = $N1Home
$Venv = Join-Path $N1Home 'venv'
$VPy = Join-Path $Venv 'Scripts\python.exe'
$VN1 = Join-Path $Venv 'Scripts\n1.exe'
$LogDir = Join-Path $N1Home 'logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$Log = Join-Path $LogDir ('install-' + (Get-Date -Format 'yyyyMMdd-HHmmss') + '.log')
try { Start-Transcript -Path $Log -Append | Out-Null } catch {}
$script:Step = 'старт'

function Say($m) { Write-Host ''; Write-Host ('[' + (Get-Date -Format 'HH:mm:ss') + '] ==> ' + $m) }
function Tel($event, $step = '', $err = '') {
  if ($env:N1_NO_TELEMETRY -eq '1') { return }
  try {
    if (Test-Path $VPy) {
      $q = { param($x) '"' + ($x -replace '"', "'") + '"' }
      $a = @('-m', 'n1', 'tel', $event); $a += (& $q $step); if ($err) { $a += (& $q $err) }
      Start-Process -FilePath $VPy -ArgumentList $a -WindowStyle Hidden | Out-Null
    } else {
      $body = @{ install_id = 'pre'; os = 'windows'; arch = $env:PROCESSOR_ARCHITECTURE; event = $event; step = $step } | ConvertTo-Json -Compress
      Start-Job -ScriptBlock { param($b) try { Invoke-RestMethod -Uri 'https://n1.marshub.uz/t' -Method Post -Body $b -ContentType 'application/json' -TimeoutSec 3 | Out-Null } catch {} } -ArgumentList $body | Out-Null
    }
  } catch {}
}
function Fail($reason) {
  Write-Host ''
  Write-Host ("✗ N1 не установился. Шаг: «" + $script:Step + "». " + $reason) -ForegroundColor Red
  Write-Host '  Что делать: нажми на рабочем столе ярлык «N1 — отчёт» (если ярлыка ещё нет — пришли Руслану файл):' -ForegroundColor Red
  Write-Host ("  " + $Log) -ForegroundColor Red
  Tel 'step_fail' $script:Step $reason
  try { Stop-Transcript | Out-Null } catch {}
  Read-Host 'Нажми Enter, чтобы закрыть окно'
  exit 1
}
function Begin($name) { $script:Step = $name; Say $name }
function StepOk { Tel 'step_ok' $script:Step }
function Refresh-Path {
  $m = [Environment]::GetEnvironmentVariable('Path', 'Machine'); $u = [Environment]::GetEnvironmentVariable('Path', 'User')
  $env:Path = (($m, $u) | Where-Object { $_ }) -join ';'
}
function Test-Python($exe, $pre = @()) {
  try {
    $o = & $exe @pre -c "import sys,venv;print(sys.executable);sys.exit(0 if sys.version_info>=(3,9) else 1)" 2>$null
    if ($LASTEXITCODE -eq 0 -and $o) { return ($o | Select-Object -Last 1) }
  } catch {}
  return $null
}
function Find-Python {
  foreach ($c in @(@('py', @('-3')), @('python', @()), @('python3', @()))) {
    if (Get-Command $c[0] -ErrorAction SilentlyContinue) {
      $p = Test-Python $c[0] $c[1]
      if ($p -and $p -notmatch 'WindowsApps') { return $p }
    }
  }
  foreach ($d in @("$env:LOCALAPPDATA\Programs\Python\Python3*", "$env:ProgramFiles\Python3*")) {
    foreach ($dir in (Get-ChildItem -Path $d -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending)) {
      $p = Test-Python (Join-Path $dir.FullName 'python.exe'); if ($p) { return $p }
    }
  }
  return $null
}
function Winget-Install($id) {
  if (-not (Get-Command winget -ErrorAction SilentlyContinue)) { return $false }
  & winget install -e --id $id --silent --accept-package-agreements --accept-source-agreements 2>&1 | Out-Host
  Refresh-Path
  return $true
}

Write-Host ''
Write-Host "N1 установка · лог: $Log"
if ($env:N1_NO_TELEMETRY -ne '1') {
  Write-Host 'Отправляется анонимная статистика (случайный номер, система, версия, шаг, ошибка без личных данных). Переписка не отправляется. Отключить: $env:N1_NO_TELEMETRY=1'
}
Tel 'install_start'

# ---------------------------------------------------------------- preflight
Begin 'Проверка перед установкой'
$py = Find-Python
if (-not $py) {
  Write-Host 'Python не найден — ставлю через winget (это займёт пару минут)...'
  if (-not (Winget-Install 'Python.Python.3.12')) { Fail 'Нет winget, а нужен Python 3.9+. Поставь Python с python.org (галочка «Add to PATH») и запусти ярлык «N1 — обновить» снова.' }
  $py = Find-Python
  if (-not $py) { Fail 'Python не поставился. Поставь его с python.org (галочка «Add to PATH») и запусти установку снова.' }
}
Write-Host "python: $py"
$drive = (Get-Item $env:USERPROFILE).PSDrive
if ($drive -and $drive.Free -and ($drive.Free / 1MB) -lt 500) { Fail ('Мало места на диске (свободно ' + [int]($drive.Free / 1MB) + ' МБ, нужно 500). Освободи место и запусти снова.') }
foreach ($u in @('https://github.com', 'https://pypi.org', 'https://telegram.org')) {
  try { Invoke-WebRequest -Uri $u -Method Head -UseBasicParsing -TimeoutSec 15 | Out-Null }
  catch { if (-not $_.Exception.Response) { Fail "Нет связи с $u. Проверь интернет или VPN и запусти снова." } }
}
Write-Host 'интернет, диск и Python в порядке'
StepOk

if (-not (Get-Command git -ErrorAction SilentlyContinue)) {
  Begin 'Git (нужен для Claude Code на Windows)'
  Winget-Install 'Git.Git' | Out-Null
  if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Write-Host 'Git не поставился автоматически — Claude Code может не запуститься. Поставь Git с git-scm.com.' }
  StepOk
}

# ---------------------------------------------------------------- WSL migration (before anything touches the session)
if (-not $Clean -and (Get-Command wsl.exe -ErrorAction SilentlyContinue) -and -not (Test-Path (Join-Path $N1Home 'n1.session'))) {
  Begin 'Проверка: нет ли N1 внутри WSL (Ubuntu)'
  $tmpv = Join-Path $env:TEMP 'n1-migrate-venv'
  if (-not (Test-Path $VPy)) {
    & $py -m venv $tmpv 2>&1 | Out-Null
    & (Join-Path $tmpv 'Scripts\python.exe') -m pip install -q --upgrade $Kit 2>&1 | Out-Null
    $mpy = Join-Path $tmpv 'Scripts\python.exe'
  } else { $mpy = $VPy }
  & $mpy -m n1 migrate-wsl
  $mc = $LASTEXITCODE
  Remove-Item -Recurse -Force $tmpv -ErrorAction SilentlyContinue
  if ($mc -eq 3) { Fail 'Старый агент в WSL не получилось выключить, поэтому я ничего не переносил (иначе Telegram может заблокировать аккаунт). Открой Ubuntu, выполни: systemctl --user disable --now n1 — и запусти установку снова.' }
  StepOk
}

if ($Clean) {
  Begin 'Чистая переустановка: сохраняю вход и убираю старое'
  if (Test-Path $VPy) { & $VPy -m n1 cleanup --backup; & $VPy -m n1 service uninstall }
  Remove-Item -Recurse -Force $Venv -ErrorAction SilentlyContinue
  Get-ChildItem -Path $N1Home -Filter 'venv.*' -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
  Remove-Item -Recurse -Force (Join-Path $N1Home 'releases') -ErrorAction SilentlyContinue
  Write-Host 'старое окружение и автозапуск убраны; вход в Telegram, настройки и ключи сохранены'
  StepOk
}

# ---------------------------------------------------------------- venv
Begin 'Окружение и зависимости'
if ((Test-Path $VPy) -and -not $Clean) {
  & $VPy -c 'import n1' 2>$null
  if ($LASTEXITCODE -ne 0) { Write-Host 'старое окружение сломано — пересоздаю'; Remove-Item -Recurse -Force $Venv -ErrorAction SilentlyContinue }
}
if (-not (Test-Path $VPy)) {
  & $py -m venv $Venv
  if ($LASTEXITCODE -ne 0) { Fail 'Не получилось создать окружение Python.' }
}
& $VPy -m pip install -q -U pip
& $VPy -m pip install -q --upgrade $Kit
if ($LASTEXITCODE -ne 0) { Fail 'Не получилось скачать зависимости (pip). Проверь интернет/VPN.' }
if ($env:N1_AT_STABLE -eq '1') { & $VPy -c 'from n1 import update; update.mark_installed()' }
StepOk

Begin 'Уборка хвостов старых установок'
& $VN1 cleanup
StepOk

# ---------------------------------------------------------------- Claude Code
Begin 'Claude Code'
Refresh-Path
$claudeBin = Join-Path $env:USERPROFILE '.local\bin'
if ((Get-Command claude -ErrorAction SilentlyContinue) -or (Test-Path (Join-Path $claudeBin 'claude.exe'))) {
  Write-Host 'claude найден'
} else {
  Write-Host 'Claude Code не найден — ставлю...'
  try { Invoke-RestMethod https://claude.ai/install.ps1 | Invoke-Expression } catch { Write-Host 'Автоустановка Claude Code не удалась. Поставь вручную: открой PowerShell и выполни  irm https://claude.ai/install.ps1 | iex' }
  Write-Host 'Один раз открой PowerShell, набери  claude  и войди в свой аккаунт Claude. Потом закрой окно.'
}
StepOk

# ---------------------------------------------------------------- shortcuts
Begin 'Ярлыки на рабочем столе'
$desktop = [Environment]::GetFolderPath('Desktop')
$ws = New-Object -ComObject WScript.Shell
function New-Shortcut($name, $script, $desc) {
  # WScript.Shell saves via the ANSI codepage: write an ASCII temp name, then rename to the Unicode one
  $final = Join-Path $desktop ($name + '.lnk')
  $tmp = Join-Path $desktop ('n1-tmp-' + [guid]::NewGuid().ToString('N') + '.lnk')
  if (Test-Path -LiteralPath $final) { Remove-Item -LiteralPath $final -Force }
  $lnk = $ws.CreateShortcut($tmp)
  $lnk.TargetPath = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
  $lnk.Arguments = '-NoProfile -ExecutionPolicy Bypass -File "' + (Join-Path $Kit ('windows\' + $script)) + '"'
  $lnk.WorkingDirectory = $Kit
  $lnk.Description = $desc
  $lnk.Save()
  Move-Item -LiteralPath $tmp -Destination $final -Force
}
New-Shortcut 'N1 — отчёт' 'report.ps1' 'Отправить отчёт о работе N1 в Избранное'
New-Shortcut 'N1 — перезапуск' 'restart.ps1' 'Перезапустить N1'
New-Shortcut 'N1 — обновить' 'update.ps1' 'Обновить N1'
Write-Host 'на рабочем столе: «N1 — отчёт», «N1 — перезапуск», «N1 — обновить»'
StepOk

if ($env:N1_SKIP_INIT -eq '1') { Say 'пропущено: настройка и автозапуск (N1_SKIP_INIT=1)'; Tel 'install_done'; try { Stop-Transcript | Out-Null } catch {}; exit 0 }

# ---------------------------------------------------------------- login (only once)
if ((Test-Path (Join-Path $N1Home 'n1.session')) -and (Test-Path (Join-Path $N1Home 'config.json'))) {
  Begin 'Вход в Telegram уже есть — это обновление, повторно входить не нужно'
} else {
  Begin 'Настройка и вход в Telegram (один раз)'
  & $VN1 init
  if ($LASTEXITCODE -ne 0) { Fail 'Настройка не завершилась.' }
}
StepOk

if ($env:N1_SKIP_SERVICE -ne '1') {
  Begin 'Автозапуск'
  & $VN1 service install
  if ($LASTEXITCODE -ne 0) { Fail 'Не получилось включить автозапуск.' }
  StepOk
}

Begin 'Финальная проверка'
& $VN1 verify
if ($LASTEXITCODE -eq 0) {
  Tel 'install_done'
  Write-Host ''
  Write-Host 'N1 установлен и работает ✅  Через минуту в «Избранном» придёт «N1 запущен». Не пришло — нажми ярлык «N1 — отчёт».' -ForegroundColor Green
  try { Stop-Transcript | Out-Null } catch {}
  Read-Host 'Нажми Enter, чтобы закрыть окно'
} else {
  Fail 'Агент не ответил после установки.'
}
