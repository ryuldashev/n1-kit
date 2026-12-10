"""n1 command line. Talks to the running daemon over a unix socket; never opens a 2nd Telegram connection."""
from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import re
import sys
from pathlib import Path

from . import bot, config, guest, ipc, peer, policy, telemetry


def _call(req: dict, timeout: float = 120) -> dict:
    r = ipc.call(config.socket_path(), req, timeout)
    if not r.get("ok"):
        print(r.get("error", "ошибка"), file=sys.stderr)
        sys.exit(1)
    return r


def cmd_send(a) -> None:
    r = _call({"cmd": "send", "chat": a.chat, "text": a.text, "reply_to": a.reply_to})
    print(f"sent id={r['id']}")


def cmd_read(a) -> None:
    for m in _call({"cmd": "read", "chat": a.chat, "n": a.n})["messages"]:
        print(f"[{m['id']}] {m['date']} {m['from']}: {m['text']}")


def cmd_find(a) -> None:
    for h in _call({"cmd": "find", "q": a.name})["results"]:
        print(f"{h['id']}\t{h['kind']}\t{h['name']}")


def cmd_allow(a) -> None:
    ref = a.chat
    cid = int(ref) if ref.lstrip("-").isdigit() else None
    if cid is None:
        hits = _call({"cmd": "find", "q": ref})["results"]
        if len(hits) != 1:
            print("нужен ровно один чат, найдено: " + ", ".join(f"{h['id']} {h['name']}" for h in hits), file=sys.stderr)
            sys.exit(1)
        if hits[0]["kind"] == "channel":
            print("публичные каналы разрешать нельзя", file=sys.stderr)
            sys.exit(1)
        cid = hits[0]["id"]
    raw = json.loads(config.config_path().read_text(encoding="utf-8"))
    ids = raw.setdefault("allow_chats", [])
    if a.remove:
        raw["allow_chats"] = [i for i in ids if i != cid]
    elif cid not in ids:
        ids.append(cid)
    config.save_config(raw)
    print("allow_chats:", raw["allow_chats"])


def user_id(who: str) -> int:
    if who.isdigit():
        return int(who)
    hits = [h for h in _call({"cmd": "find", "q": who})["results"] if h["kind"] == "user"]
    if len(hits) != 1:
        print("нужен ровно один человек, найдено: " + ", ".join(f"{h['id']} {h['name']}" for h in hits), file=sys.stderr)
        sys.exit(1)
    return hits[0]["id"]


def cmd_share(a) -> None:
    """Values are not printed back; without a value in the command it is asked for, so it stays out of the shell history."""
    if a.who is None:
        for uid, mine in peer.shared().items():
            print(f"{uid}: {', '.join(mine)}")
        return
    uid = user_id(a.who)
    if a.fact:
        value = None if a.remove else (a.value or getpass.getpass(f"{a.fact} (ввод не виден): ").strip())
        if value == "":
            print("пустое значение, ничего не изменено", file=sys.stderr)
            sys.exit(1)
        peer.set_fact(uid, a.fact, value)
    print("открыто этому человеку:", ", ".join(peer.facts(uid)) or "ничего")


def cmd_trust(a) -> None:
    if a.who is None:
        print("trust:", config.load_config()["trust"] or "никому (агент гостям не отвечает)")
        if peer.alpha_active():
            print("Альфа: до 1 января 2027 открыт доступ техпомощи разработчику N1 (здоровье и версия). "
                  "Отключить: n1 trust \"Имя\" 0")
        return
    uid = user_id(a.who)
    try:
        trust = peer.set_trust(uid, a.level)
    except ValueError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    print("trust:", trust or "никому")
    if a.level:
        call = config.load_config()["agent_name"] or "полное имя агента (задай: n1 name)"
        print(f"Теперь этот человек может написать тебе в личку: «{call}, как здоровье?» — агент ответит отчётом.")
        if a.level == 2:
            print(f"И дать текстовую задачу: «{call}, придумай идею поста». Она идёт за счёт твоей подписки: до {guest.DAILY_MAX} в день, "
                  "большие объёмы агент урезает до одной штуки. О каждой придёт запись в Избранное. "
                  "Свои данные для документов открываешь сам: n1 share <кто> email")
        print("Чаты, файлы и заметки гостю недоступны. Отключить: n1 trust <кто> 0")


def check_name(name: str) -> str:
    """A full name is a few plain words: it is matched in other people's messages and shown in the signature."""
    name = " ".join(name.split(" ")).strip()
    if not re.fullmatch(r"[^\W\d_]+(?:[ '’‘ʻʼ-][^\W\d_]+){0,4}", name) or len(name) > 40:
        raise ValueError("имя — несколько слов без знаков препинания, например: Ном Тахирович")
    return name


def set_name(raw: dict, name: str) -> None:
    raw["agent_name"] = check_name(name)
    if raw.get("signature", "").startswith(peer.AGENT_SIGNATURE):  # the stock one is rebuilt from the new name
        del raw["signature"]


def cmd_name(a) -> None:
    if a.name is None:
        print(config.load_config()["agent_name"] or "полное имя не задано; задать: n1 name \"Ном Тахирович\"")
        return
    p = config.config_path()
    raw = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    try:
        set_name(raw, a.name)
    except ValueError as e:
        print(e, file=sys.stderr)
        sys.exit(1)
    config.save_config(raw)
    print(f"Имя: {raw['agent_name']}. В личке и в группах из `n1 allow` он отвечает доверенным людям (n1 trust), "
          "когда его зовут этим полным именем.")


def cmd_updates(a) -> None:
    if a.what in ("да", "нет", "yes", "no"):
        yes = a.what in ("да", "yes")
        print(policy.answer_text(yes, policy.answer(yes)))
        return
    if a.what:
        try:
            policy.set_mode(a.what, a.mode)
        except ValueError as e:
            print(e, file=sys.stderr)
            sys.exit(1)
    for layer, title in policy.LAYERS.items():
        print(f"{layer:7} {policy.mode(layer):5} {title}: {policy.MODES[policy.mode(layer)]}")


BOT_STATES = {"ok": "работает", "starting": "подключается", "token": "Telegram не принимает токен, введи новый: n1 bot",
              "conflict": "его держит другая программа", "network": "нет связи с Telegram", "off": "агент ещё не подхватил, подожди полминуты"}


def die(text: str) -> None:
    print(text, file=sys.stderr)
    sys.exit(1)


def cmd_bot(a) -> None:
    """The token is only ever typed into a hidden prompt: an argument would stay in the shell history."""
    if a.action == "status":
        b = bot.saved()
        if not b:
            print("Бот не подключён. Подключить: n1 bot")
            return
        r = ipc.call(config.socket_path(), {"cmd": "ping"}, timeout=5)
        print(f"@{b['username']}: " + (BOT_STATES.get(r.get("bot"), "эта версия агента ботов не умеет, выполни n1 restart")
                                       if r.get("ok") else "агент не запущен, проверь: n1 doctor"))
        return
    if a.action == "off":
        print("Бот отключён, агент в «Избранном» работает как раньше. Токен остаётся действующим, отозвать его можно в @BotFather."
              if bot.disconnect() else "Бот и так не подключён.")
        return
    if a.action:
        die("Есть только n1 bot, n1 bot status и n1 bot off. Токен в команду не вставляй: запусти n1 bot, он спросит. "
            "Если уже вставил, отзови токен в @BotFather и возьми новый.")
    if not sys.stdin.isatty():
        die("Токен вводит человек в обычном терминале: открой его сам и запусти n1 bot.")
    if not config.load_secrets().get("api_id"):
        die("Сначала настрой агента: n1 init")
    print("Нужен токен бота из @BotFather. Если этого бота уже держит другая программа, сначала останови её.")
    token = getpass.getpass("Токен (ввод не виден): ").strip()
    if not bot.TOKEN.fullmatch(token):
        die("Это не похоже на токен, ничего не изменено. Он выглядит так: цифры, двоеточие, длинная строка.")
    try:
        b = bot.connect(token)
    except bot.BotError as e:
        die({401: "Telegram не принимает этот токен", 404: "Telegram не принимает этот токен",
             409: "У бота включён webhook: его держит другая программа. Возьми отдельного бота"}.get(
                 e.code, f"Не получилось проверить токен ({e})") + ". Ничего не изменено.")
    print(f"Подключён @{b['username']}. Открой https://t.me/{b['username']} и нажми Start: отвечает он только тебе.")
    if not ipc.call(config.socket_path(), {"cmd": "ping"}, timeout=5).get("ok"):
        print("Агент сейчас не запущен, проверь: n1 doctor")


def cmd_doctor(a) -> None:
    from . import doctor
    sys.exit(doctor.run(smoke=getattr(a, "smoke", False)))


def cmd_report(a) -> None:
    from . import report
    text = report.build(a.lines)
    r = ipc.call(config.socket_path(), {"cmd": "send", "chat": a.chat, "text": text[-3900:]}, timeout=30)
    print(text)
    if r.get("ok"):
        print(f"\nОтчёт отправлен в Telegram ({'Избранное' if a.chat == 'me' else a.chat}) — перешли его тому, кто помогает.")
    else:
        print(f"\nВ Telegram не ушло ({r.get('error')}). Сделай скриншот этого окна и пришли его.")
        sys.exit(1)


def cmd_logs(a) -> None:
    from . import report
    print(report.redact(report.log_tail(a.lines)))


def cmd_run(_a) -> None:
    from . import daemon
    daemon.main()


def cmd_pause(_a) -> None:
    config.home().mkdir(parents=True, exist_ok=True)
    config.kill_path().touch()
    print("Пауза включена: агент не реагирует и ничего не отправляет. Снять: n1 resume")


def cmd_resume(_a) -> None:
    config.kill_path().unlink(missing_ok=True)
    print("Пауза снята.")


def cmd_service(a) -> None:
    from . import service
    print(service.install() if a.action == "install" else service.uninstall())


def cmd_restart(_a) -> None:
    from . import service
    print(service.restart())


def cmd_cleanup(a) -> None:
    from . import cleanup
    if a.backup:
        bk = cleanup.backup()
        print(f"копия входа и настроек: {bk}" if bk else "копировать пока нечего")
    sys.exit(cleanup.run())


def cmd_migrate(_a) -> None:
    from . import migrate
    r = migrate.migrate(config.home())
    print(f"migrate: {r}")
    sys.exit(3 if r == "refused" else 0)


def cmd_verify(_a) -> None:
    """Green only when doctor passes AND the daemon answers ping (waits up to 60s for a fresh start)."""
    import time
    from . import doctor
    for _ in range(30):
        if ipc.call(config.socket_path(), {"cmd": "ping"}, timeout=3).get("ok"):
            break
        time.sleep(2)
    sys.exit(doctor.run())


def ask(prompt: str, default: str = "") -> str:
    v = input(f"{prompt}" + (f" [{default}]" if default else "") + ": ").strip()
    return v or default


def cmd_init(_a) -> None:
    """Interactive one-time setup: API credentials, owner, workspace, then Telegram login."""
    config.home().mkdir(parents=True, exist_ok=True)
    sec = config.load_secrets()
    print("API_ID и API_HASH берутся на https://my.telegram.org -> API development tools.")
    sec["api_id"] = int(ask("API_ID", str(sec.get("api_id", ""))))
    sec["api_hash"] = getpass.getpass("API_HASH (ввод скрыт): ").strip() or sec.get("api_hash", "")
    config.save_secrets(sec)
    raw = json.loads(config.config_path().read_text(encoding="utf-8")) if config.config_path().exists() else {}
    raw["owner_name"] = ask("Как тебя зовут (имя для подписи)", raw.get("owner_name", ""))
    while True:
        name = ask("Полное имя агента: имя и отчество от тебя, например Ном Тахирович",
                   raw.get("agent_name") or config.default_agent_name(raw["owner_name"]))
        try:
            if name:
                set_name(raw, name)
            break
        except ValueError as e:
            print(e)
    raw["workspace"] = ask("Рабочая папка агента", raw.get("workspace", config.DEFAULTS["workspace"]))
    vaults = ask("Папки Obsidian через запятую (можно пусто)", ",".join(raw.get("vaults", [])))
    raw["vaults"] = [v.strip() for v in vaults.split(",") if v.strip()]
    raw["provider"] = "deepseek" if ask("Модель: 1 = Claude, 2 = DeepSeek", "1") == "2" else "anthropic"
    config.save_config(raw)
    Path(raw["workspace"]).expanduser().mkdir(parents=True, exist_ok=True)
    if (config.home() / "n1.session").exists():
        print("Вход в Telegram уже выполнен — повторно не входим. Новый вход только при необходимости: n1 login")
        return
    cmd_login(None)


def cmd_login(_a) -> None:
    """Interactive Telegram login. Run ONCE; the daemon must not be running."""
    if ipc.call(config.socket_path(), {"cmd": "ping"}, timeout=5).get("ok"):
        print("Агент уже работает и вошёл в Telegram — повторный вход не нужен и опасен (Telegram сбросит сессию).\n"
              "Проверка: n1 report. Если правда нужен новый вход: n1 service uninstall, потом n1 login.", file=sys.stderr)
        sys.exit(1)
    from telethon import TelegramClient
    sec = config.load_secrets()

    async def go() -> None:
        client = TelegramClient(str(config.session_path()), int(sec["api_id"]), sec["api_hash"])
        await client.start()  # asks phone, code, 2FA password in the terminal
        me = await client.get_me()
        raw = json.loads(config.config_path().read_text(encoding="utf-8")) if config.config_path().exists() else {}
        raw["owner_id"] = me.id
        raw.setdefault("owner_name", me.first_name or "")
        config.save_config(raw)
        print(f"Вход выполнен: {me.first_name}. Сессия: {config.session_path()}.session")
        await client.disconnect()

    asyncio.run(go())


def main(argv: list[str] | None = None) -> None:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to a legacy codepage; emoji/Cyrillic must not crash
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="n1", description="Личный Telegram-агент N1")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("send", help="отправить сообщение (через работающий демон)")
    s.add_argument("chat"), s.add_argument("text"), s.add_argument("--reply-to", type=int)
    s.set_defaults(f=cmd_send)
    s = sub.add_parser("read", help="прочитать последние сообщения чата")
    s.add_argument("chat"), s.add_argument("-n", type=int, default=20)
    s.set_defaults(f=cmd_read)
    s = sub.add_parser("find", help="найти чат по имени")
    s.add_argument("name")
    s.set_defaults(f=cmd_find)
    s = sub.add_parser("allow", help="разрешить агенту отвечать в чате (имя или id)")
    s.add_argument("chat"), s.add_argument("--remove", action="store_true")
    s.set_defaults(f=cmd_allow)
    s = sub.add_parser("trust", help="что человек может просить у твоего агента (0 = ничего, 1 = здоровье и версия, 2 = ещё и текстовые задачи)")
    s.add_argument("who", nargs="?"), s.add_argument("level", nargs="?", type=int, default=1)
    s.set_defaults(f=cmd_trust)
    s = sub.add_parser("share", help="какие твои данные агент может дать гостю: n1 share <кто> email; закрыть: --remove")
    s.add_argument("who", nargs="?"), s.add_argument("fact", nargs="?"), s.add_argument("value", nargs="?")
    s.add_argument("--remove", action="store_true")
    s.set_defaults(f=cmd_share)
    s = sub.add_parser("name", help="полное имя агента, например «Ном Тахирович»")
    s.add_argument("name", nargs="?")
    s.set_defaults(f=cmd_name)
    s = sub.add_parser("bot", help="свой Telegram-бот для разговора с агентом: n1 bot (спросит токен), n1 bot status, n1 bot off")
    s.add_argument("action", nargs="?")
    s.set_defaults(f=cmd_bot)
    s = sub.add_parser("updates", help="какие обновления принимать: n1 updates kit|skills auto|ask|off; ответить: n1 updates да|нет")
    s.add_argument("what", nargs="?"), s.add_argument("mode", nargs="?")
    s.set_defaults(f=cmd_updates)
    s = sub.add_parser("doctor", help="проверка здоровья")
    s.add_argument("--smoke", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(f=cmd_doctor)
    for name, f, h in [("run", cmd_run, "запустить демон на переднем плане"),
                       ("pause", cmd_pause, "kill switch: остановить реакции"), ("resume", cmd_resume, "снять паузу"),
                       ("init", cmd_init, "первичная настройка + вход в Telegram"),
                       ("login", cmd_login, "повторный вход в Telegram")]:
        sub.add_parser(name, help=h).set_defaults(f=f)
    s = sub.add_parser("report", help="отчёт о здоровье + хвост лога -> в Избранное (или в чат)")
    s.add_argument("chat", nargs="?", default="me"), s.add_argument("-n", "--lines", type=int, default=40)
    s.set_defaults(f=cmd_report)
    s = sub.add_parser("logs", help="последние строки лога")
    s.add_argument("-n", "--lines", type=int, default=60)
    s.set_defaults(f=cmd_logs)
    s = sub.add_parser("tel")  # used by installers
    s.add_argument("event"), s.add_argument("step", nargs="?", default=""), s.add_argument("error", nargs="?", default="")
    s.set_defaults(f=lambda a: telemetry.send(a.event, a.step, a.error, block=True))
    s = sub.add_parser("cleanup", help="убрать хвосты старых установок")
    s.add_argument("--backup", action="store_true", help="сначала копия входа/настроек/ключей в ~/.n1/backup-*")
    s.set_defaults(f=cmd_cleanup)
    s = sub.add_parser("migrate-wsl", help="перенести N1 из WSL на Windows")
    s.set_defaults(f=cmd_migrate)
    s = sub.add_parser("verify", help="финальная проверка: doctor + демон отвечает")
    s.set_defaults(f=cmd_verify)
    sub.add_parser("restart", help="перезапустить агента").set_defaults(f=cmd_restart)
    s = sub.add_parser("service", help="автозапуск (launchd/systemd/Windows)")
    s.add_argument("action", choices=["install", "uninstall"])
    s.set_defaults(f=cmd_service)
    a = p.parse_args(argv)
    a.f(a)
