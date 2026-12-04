#!/usr/bin/env bash
# N1 kit installer (macOS + Linux). Safe to re-run: every step is idempotent; an existing Telegram login is never repeated.
#   ./install.sh                  full install: venv, deps, Telegram login (only if none yet), autostart
#   ./install.sh --clean          clean reinstall: backup keys/session, drop venv + autostart, install again (NO re-login)
#   N1_SKIP_INIT=1 ./install.sh   only venv + deps (no login, no autostart question)
#   N1_SKIP_SERVICE=1 ...         do not install autostart
#   N1_NO_TELEMETRY=1 ...         send no anonymous install statistics
set -uo pipefail

KIT="$(cd "$(dirname "$0")" && pwd)"
N1_HOME="${N1_HOME:-$HOME/.n1}"
VENV="$N1_HOME/venv"
CLEAN=0; [ "${1:-}" = "--clean" ] && CLEAN=1; [ "${N1_CLEAN:-}" = "1" ] && CLEAN=1
mkdir -p "$N1_HOME/logs"; chmod 700 "$N1_HOME" 2>/dev/null || true
LOG="$N1_HOME/logs/install-$(date +%Y%m%d-%H%M%S).log"
exec > >(tee -a "$LOG") 2>&1
export N1_HOME

STEP="старт"
ts() { date '+%H:%M:%S'; }
say() { printf '\n[%s] ==> %s\n' "$(ts)" "$*"; }
green() { printf '\033[32m%s\033[0m\n' "$*"; }
red() { printf '\033[31m%s\033[0m\n' "$*"; }

tel() {  # tel <event> [step] [error] ; fire-and-forget, never fails the install
  [ "${N1_NO_TELEMETRY:-}" = "1" ] && return 0
  if [ -x "$VENV/bin/python" ]; then
    ( "$VENV/bin/python" -m n1 tel "$@" >/dev/null 2>&1 & ) 2>/dev/null || true
  else
    ( curl -s --max-time 3 -X POST -H 'Content-Type: application/json' \
        -d "{\"install_id\":\"pre\",\"os\":\"$(uname -s | tr A-Z a-z)\",\"arch\":\"$(uname -m)\",\"event\":\"$1\",\"step\":\"${2:-}\"}" \
        https://n1.marshub.uz/t >/dev/null 2>&1 & ) 2>/dev/null || true
  fi
}

fail() {  # fail <plain-russian reason>
  red "✗ N1 не установился. Шаг: «${STEP}». $*"
  red "  Что делать: открой Терминал и выполни  n1 report  (если не получится — пришли файл $LOG)."
  tel step_fail "${STEP}" "$*"
  exit 1
}
trap 'fail "Неожиданная ошибка (строка $LINENO)."' ERR
set -e

step_ok() { tel step_ok "${STEP}"; }
begin() { STEP="$1"; say "$1"; }

echo
echo "N1 установка · лог: $LOG"
[ "${N1_NO_TELEMETRY:-}" = "1" ] || echo "Отправляется анонимная статистика (случайный номер, система, версия, шаг, ошибка без личных данных). Переписка не отправляется. Отключить: N1_NO_TELEMETRY=1"
tel install_start

# ------------------------------------------------------------------ preflight
begin "Проверка перед установкой"
PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3.9 python3; do
  if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then PY="$c"; break; fi
done
[ -n "$PY" ] || fail "Нужен Python 3.9 или новее. Mac: xcode-select --install или brew install python. Linux: sudo apt install python3 python3-venv"
"$PY" -c 'import venv, ensurepip' 2>/dev/null || fail "Не хватает модуля venv. Linux: sudo apt install python3-venv"
echo "python: $($PY --version)"
FREE_MB=$(df -Pm "$HOME" | awk 'NR==2{print $4}')
[ "${FREE_MB:-1000}" -ge 500 ] || fail "Мало места на диске (свободно ${FREE_MB} МБ, нужно 500). Освободи место и запусти снова."
for url in https://github.com https://pypi.org https://telegram.org; do
  curl -sI --max-time 10 "$url" >/dev/null 2>&1 || fail "Нет связи с $url. Проверь интернет или VPN и запусти снова."
done
echo "интернет, диск и Python в порядке"
step_ok

if [ "$CLEAN" = "1" ]; then
  begin "Чистая переустановка: сохраняю вход и убираю старое"
  [ -x "$VENV/bin/python" ] && "$VENV/bin/python" -m n1 cleanup --backup || true
  [ -x "$VENV/bin/n1" ] && "$VENV/bin/n1" service uninstall || true
  rm -rf "$VENV" "$N1_HOME"/venv.* "$N1_HOME/releases"
  echo "старое окружение и автозапуск убраны; вход в Telegram, настройки и ключи сохранены"
  step_ok
fi

# ------------------------------------------------------------------ venv
begin "Окружение и зависимости"
if [ -x "$VENV/bin/python" ] && ! "$VENV/bin/python" -c 'import n1' 2>/dev/null && [ "$CLEAN" = "0" ]; then
  echo "старое окружение сломано — пересоздаю"; rm -rf "$VENV"
fi
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
"$VENV/bin/python" -m pip install -q -U pip
"$VENV/bin/python" -m pip install -q --upgrade "$KIT"
mkdir -p "$HOME/.local/bin"
ln -sf "$VENV/bin/n1" "$HOME/.local/bin/n1"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *)
  echo "Добавь в ~/.zshrc (или ~/.bashrc):  export PATH=\"\$HOME/.local/bin:\$PATH\"  и открой новый терминал." ;; esac
[ "${N1_AT_STABLE:-}" = "1" ] && "$VENV/bin/python" -c 'from n1 import update; update.mark_installed()' || true
step_ok

begin "Уборка хвостов старых установок"
"$VENV/bin/n1" cleanup
step_ok

begin "Claude Code"
if command -v claude >/dev/null || [ -x "$HOME/.local/bin/claude" ]; then
  echo "claude найден"
else
  echo "Claude Code не найден. Поставь:  curl -fsSL https://claude.ai/install.sh | bash"
  echo "затем один раз запусти 'claude' и войди в аккаунт (или используй DeepSeek: provider=deepseek в ~/.n1/config.json)."
fi
step_ok

if [ "${N1_SKIP_INIT:-}" = "1" ]; then say "пропущено: настройка и автозапуск (N1_SKIP_INIT=1)"; tel install_done; exit 0; fi

if [ -f "$N1_HOME/n1.session" ] && [ -f "$N1_HOME/config.json" ]; then
  begin "Вход в Telegram уже есть — это обновление, повторно входить не нужно"
else
  begin "Настройка и вход в Telegram (один раз)"
  "$VENV/bin/n1" init
fi
step_ok

if [ "${N1_SKIP_SERVICE:-}" != "1" ]; then
  begin "Автозапуск"
  "$VENV/bin/n1" service install
  step_ok
fi

begin "Финальная проверка"
trap - ERR
if "$VENV/bin/n1" verify; then
  tel install_done
  green "N1 установлен и работает ✅  Через минуту в «Избранном» придёт «N1 запущен». Не пришло — выполни: n1 report"
else
  STEP="Финальная проверка"
  fail "Агент не ответил после установки."
fi
