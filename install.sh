#!/usr/bin/env bash
# N1 kit installer (macOS + Linux). Re-runnable.
#   ./install.sh                  full install: venv, deps, Telegram login, autostart
#   N1_SKIP_INIT=1 ./install.sh   only venv + deps (no login)
#   N1_SKIP_SERVICE=1 ...         do not install autostart
set -euo pipefail

KIT="$(cd "$(dirname "$0")" && pwd)"
N1_HOME="${N1_HOME:-$HOME/.n1}"
VENV="$N1_HOME/venv"
say() { printf '\n==> %s\n' "$*"; }
die() { echo "install: $*" >&2; exit 1; }

say "1/5 Python"
PY=""
for c in python3.13 python3.12 python3.11 python3.10 python3; do
  if command -v "$c" >/dev/null && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 9))' 2>/dev/null; then PY="$c"; break; fi
done
[ -n "$PY" ] || die "нужен Python 3.9+. Mac: xcode-select --install или brew install python. Linux: sudo apt install python3 python3-venv"
"$PY" -c 'import venv' 2>/dev/null || die "нет модуля venv. Linux: sudo apt install python3-venv"
echo "python: $($PY --version)"

say "2/5 Окружение и зависимости"
mkdir -p "$N1_HOME"; chmod 700 "$N1_HOME"
[ -x "$VENV/bin/python" ] || "$PY" -m venv "$VENV"
"$VENV/bin/pip" install -q -U pip
"$VENV/bin/pip" install -q "$KIT"
mkdir -p "$HOME/.local/bin"
ln -sf "$VENV/bin/n1" "$HOME/.local/bin/n1"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *)
  echo "Добавь в ~/.zshrc (или ~/.bashrc):  export PATH=\"\$HOME/.local/bin:\$PATH\"  и открой новый терминал." ;; esac

say "3/5 Claude Code"
if command -v claude >/dev/null || [ -x "$HOME/.local/bin/claude" ]; then
  echo "claude найден"
else
  echo "Claude Code не найден. Поставь:  curl -fsSL https://claude.ai/install.sh | bash"
  echo "затем один раз запусти 'claude' и войди в аккаунт (или используй DeepSeek: provider=deepseek в ~/.n1/config.json)."
fi

if [ "${N1_SKIP_INIT:-}" = "1" ]; then say "пропущено: init (N1_SKIP_INIT=1)"; exit 0; fi

export N1_HOME
if [ -f "$N1_HOME/n1.session" ] && [ -f "$N1_HOME/config.json" ]; then
  say "4/5 Вход в Telegram уже есть — это обновление, повторно входить не нужно"
else
  say "4/5 Настройка и вход в Telegram (один раз)"
  "$VENV/bin/n1" init
fi

if [ "${N1_SKIP_SERVICE:-}" != "1" ]; then
  say "5/5 Автозапуск"
  "$VENV/bin/n1" service install
fi
sleep 3
"$VENV/bin/n1" doctor || true
echo
echo "Готово. Через минуту в Telegram в «Избранном» придёт «N1 запущен ✅». Не пришло — запусти: n1 report"
