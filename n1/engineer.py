"""An engineer in the owner's bot: a trusted person sees how the agent works and helps to tune it.

Everything here is code, no LLM: the engineer's words never reach a model, so nobody can be talked into anything.
Who: a person with `n1 trust`, in a private chat with the bot, after the owner let them in with a button.
What they see: state, settings, error codes. Never chats, files, paths, task texts, names or keys.
What they change: only SETTINGS. Each change waits for the owner's button, except during a live session the owner opened
for LIVE_FOR seconds; there it applies at once and the owner sees every step and can undo it.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import platform
import re
import time
from collections import Counter

from . import config, peer, policy, telemetry
from .agent import ADVICE

log = logging.getLogger("n1")
REQUEST_FOR = 3600  # an unanswered card dies after this
LIVE_FOR = 1800
DECLINED_FOR = 86400  # after "no" to an access request the same person cannot ask again for a day
CARDS_A_DAY = 10
MESSAGES, WINDOW = 30, 600
LOG_TAIL = 300_000
CODES = set(ADVICE)
MODELS = {"sonnet": r"sonnet|соннет\w*", "opus": r"opus|опус\w*", "haiku": r"haiku|хайку"}
NUMBERS = {"timeout_sec": (60, 1800), "context_messages": (5, 40)}
SETTINGS = {"model": "модель", "timeout_sec": "предел времени на задачу", "context_messages": "сколько сообщений чата видит агент",
            "updates": "обновления программы"}
DONE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d):\S* INFO (?:bot )?done (?:chat=-?\d+ )?msg=\d+ ok=(True|False) code=(\w*)\s*$")

HELP = """Я показываю инженеру состояние агента и принимаю правки настроек. Пиши словами:

• статус: проверки, бот, последние ошибки
• настройки: что сейчас стоит
• обновись: проверить новую версию сейчас

Изменить (владелец подтверждает кнопкой):
• модель sonnet / opus / haiku
• время 15 (минут на задачу, от 1 до 30)
• контекст 20 (сообщений чата, от 5 до 40)
• обновления сами / спрашивать
• верни: вернуть настройки, как были до тебя

• живая сессия: 30 минут правок без подтверждения каждой, если владелец пустит. «Закончить» завершает раньше.

Чаты, файлы, тексты задач и ключи отсюда недоступны никому."""


# -------------------------------------------------------------------- what was asked
def parse(text: str) -> tuple:
    """("status",) | ("set", key, value) | ... | ("help",). Anything not recognised is "help": nothing is guessed."""
    t = re.sub(r"\s+", " ", text.lower().replace("ё", "е")).strip(" .!?/")
    if re.search(r"\bмодел|\bmodel", t) or any(re.fullmatch(rx, t) for rx in MODELS.values()):
        hits = [m for m, rx in MODELS.items() if re.search(rf"\b(?:{rx})\b", t)]
        return ("set", "model", hits[0]) if len(hits) == 1 else ("config",)
    for key, rx in (("timeout_sec", r"\bвремя|\bтаймаут|\btimeout"), ("context_messages", r"\bконтекст|\bcontext")):
        if re.search(rx, t):
            n = re.findall(r"-?\d+", t)
            return ("set", key, int(n[0][:6]) * (60 if key == "timeout_sec" else 1)) if len(n) == 1 else ("config",)
    if re.search(r"\bобновлени", t):
        if re.search(r"спрашива|\bask\b", t):
            return ("set", "updates", "ask")
        if re.search(r"\bсам[аио]?\b|\bauto\b|автомат", t):
            return ("set", "updates", "auto")
    for kind, rx in (("stop", r"законч|заверш|\bstop\b"), ("undo", r"\bверни|\bоткат|\bundo"), ("live", r"сесси|на живую|вживую|\blive\b"),
                     ("update", r"\bобнови|\bupdate"), ("config", r"настройк|конфиг|\bconfig|settings"),
                     ("status", r"статус|здоров|состояни|ошибк|верси|как дела|как ты|\bжив|status|health|version|errors")):
        if re.search(rx, t):
            return (kind,)
    return ("help",)


# -------------------------------------------------------------------- settings
def read(key: str):
    return policy.mode("kit") if key == "updates" else config.load_config()[key]


def show(key: str, value) -> str:
    if key == "timeout_sec":
        return f"{value / 60:g} мин" if isinstance(value, (int, float)) else "?"
    if key == "updates":
        return {"auto": "ставит сам", "ask": "спрашивает владельца", "off": "выключены"}.get(value, "?")
    return str(value)[:40]


def problem(key: str, value) -> str:
    """Why this value cannot be set, "" when it can."""
    if key == "model":
        if value not in MODELS:
            return "Такой модели в списке нет: sonnet, opus, haiku."
        if config.load_config()["provider"] != "anthropic":
            return "Агент работает не через Claude, модель отсюда не меняется."
    elif key in NUMBERS:
        lo, hi = NUMBERS[key]
        if type(value) is not int or not lo <= value <= hi:
            return f"Можно от {show(key, lo)} до {show(key, hi)}."
    elif key != "updates" or value not in ("auto", "ask"):
        return "Это отсюда не меняется."
    return "Так уже стоит." if read(key) == value else ""


def _raw() -> dict:
    p = config.config_path()
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def write(key: str, value) -> None:
    if key == "updates":
        policy.set_mode("kit", value)
    else:
        config.save_config({**_raw(), key: value})


# -------------------------------------------------------------------- what the engineer sees
def recent(limit: int = 20) -> list[tuple[str, bool, str]]:
    """(time, ok, code) of the last finished tasks. Only these three fields leave the log, and only known codes."""
    try:
        with open(config.log_path(), "rb") as f:
            f.seek(max(0, os.path.getsize(config.log_path()) - LOG_TAIL))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    hits = [m for m in map(DONE.match, lines) if m]
    return [(m[1], m[2] == "True", m[3] if m[3] in CODES else "unknown") for m in hits[-limit:]]


def checks() -> list[str]:
    """Failed doctor rows without paths: a folder name may be private."""
    from . import doctor
    rows = [next((p for p in ("claude CLI", "конфиг", "рабочая папка", "vault") if name.startswith(p)), name)
            for ok, name, _ in doctor.checks() if not ok]
    return [re.sub(r"\S*[/\\].*", "", name, flags=re.S).strip(" :") for name in rows]


def status(cfg: dict, bot_state: str, active: int) -> str:
    bad, tasks = checks(), recent()
    out = [f"{cfg['agent_name'] or 'Агент'}, версия {telemetry.kit_version()}, {platform.system()} {platform.release()}",
           "Проверки: " + ("всё в порядке" if not bad else "не в порядке: " + "; ".join(bad)),
           f"Бот: {'работает' if bot_state == 'ok' else bot_state}. Сейчас задач в работе: {active}"]
    if tasks:
        fails = [t for t in tasks if not t[1]]
        out.append(f"Последние задачи: {len(tasks) - len(fails)} удачно, {len(fails)} с ошибкой")
        out += [f"• {code}, {n} раз: {ADVICE[code]}" for code, n in Counter(t[2] for t in fails).most_common(3)]
        out.append(f"Последняя: {tasks[-1][0]}, {'удачно' if tasks[-1][1] else tasks[-1][2]}")
    else:
        out.append("Последние задачи: в журнале пока нет")
    return telemetry.redact("\n".join(out), 3000)


def settings(cfg: dict) -> str:
    deepseek = cfg["provider"] == "deepseek"
    rows = [f"• {name}: {show(k, read(k))}" for k, name in SETTINGS.items() if not (deepseek and k == "model")]
    if deepseek:
        rows.insert(0, "• модель: DeepSeek (отсюда не меняется)")
    rows.append(f"• общие навыки: {show('updates', policy.mode('skills'))} (меняет только владелец)")
    rows.append(f"• задач одновременно: {cfg['max_parallel']} (меняет только владелец)")
    return "Настройки сейчас:\n" + "\n".join(rows)


def invite(bot) -> str:
    """The answer to "give me an operator" in the owner's own chat."""
    if not bot.token:
        return "Оператора пока нет: владелец ещё не подключил своего бота (в терминале: n1 bot)."
    if bot.state != "ok":
        return f"Мой оператор @{bot.name}, но сейчас он не на связи."
    return f"Мой оператор: @{bot.name}. Открой его, нажми Start и напиши «статус». Владелец подтвердит доступ кнопкой."


# -------------------------------------------------------------------- state on disk
def path():
    return config.home() / "engineer.json"


def load() -> dict:
    try:
        d = json.loads(path().read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def store(d: dict) -> None:
    tmp = path().with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path())


def forget(user_id) -> None:
    """Takes back the access and the live session."""
    st = load()
    had = st.get("engineers", {}).pop(str(user_id), None)
    if str((st.get("live") or {}).get("by")) == str(user_id):
        had = st.pop("live")
    if had is not None:
        store(st)


def keyboard(*buttons: tuple[str, str]) -> dict:
    return {"inline_keyboard": [[{"text": text, "callback_data": data} for text, data in buttons]]}


class Desk:
    def __init__(self, daemon) -> None:
        self.d = daemon
        self.limit = peer.Limiter(rate=MESSAGES, window=WINDOW)
        self.tasks: set = set()

    # ---------------------------------------------------------------- access
    def allowed(self, cfg: dict, user_id) -> bool:
        return bool(cfg["owner_id"]) and type(user_id) is int and user_id != cfg["owner_id"] and peer.level(cfg, user_id) >= 1

    def admitted(self, cfg: dict, user_id) -> bool:
        return self.allowed(cfg, user_id) and str(user_id) in load().get("engineers", {})

    @staticmethod
    def live(user_id) -> float:
        """When the live session of this person ends, 0 when there is none."""
        s = load().get("live") or {}
        ok = s.get("by") == user_id and s.get("since", 0) <= time.time() < s.get("until", 0)
        return s["until"] if ok else 0

    def accept(self, m: dict, cfg: dict) -> None:
        """Called for every message that is not the owner's. Strangers and groups get silence."""
        user, chat = m.get("from") or {}, m.get("chat") or {}
        uid = user.get("id")
        if (chat.get("type") != "private" or chat.get("id") != uid or user.get("is_bot") or not self.allowed(cfg, uid)
                or time.time() - m.get("date", 0) > REQUEST_FOR or not self.limit.allow(uid)):
            return
        # a task: checks take seconds and must not hold the owner's messages
        t = asyncio.ensure_future(self.serve(cfg, uid, str(user.get("first_name") or "?")[:40], m.get("text") or ""))
        self.tasks.add(t)
        t.add_done_callback(self._done)

    def _done(self, t) -> None:
        self.tasks.discard(t)
        if not t.cancelled() and t.exception():
            log.error("engineer request failed: %s", type(t.exception()).__name__)

    async def serve(self, cfg: dict, uid: int, name: str, text: str) -> None:
        async def say(body: str) -> None:
            await self.d.bot.send(cfg, body, to=uid)

        if not self.admitted(cfg, uid):
            if time.time() - load().get("declined", {}).get(str(uid), 0) < DECLINED_FOR:
                await say("Владелец сейчас не открыл доступ. Договорись с ним напрямую.")
                return
            await say(await self.ask(cfg, uid, name, "access"))
            return
        kind, *args = parse(text)
        log.info("engineer %s: %s", uid, kind)
        if kind == "status":
            await say(await asyncio.to_thread(status, cfg, self.d.bot.state, self.d.active))
        elif kind == "config":
            await say(settings(cfg))
        elif kind == "update":
            await say("Проверяю новую версию…")
            await say(await self.update())
        elif kind == "stop":
            await say("Живая сессия закончена." if await self.stop(cfg, uid) else "Живой сессии сейчас нет.")
        elif kind == "live":
            until = self.live(uid)
            await say(f"Живая сессия уже идёт, до {clock(until)}." if until else await self.ask(cfg, uid, name, "live"))
        elif kind in ("set", "undo"):
            await say(await self.change(cfg, uid, name, dict([args]) if kind == "set" else undoable(), kind))
        else:
            await say(HELP)

    async def update(self) -> str:
        r = await self.d.check_update_now()
        return {"same": f"Новее ничего нет, стоит последняя версия: {telemetry.kit_version()}.",
                "scheduled": "Ставлю новую версию. Минуту буду недоступен, потом спроси «статус».",
                "waiting": "Новая версия есть. Владелец просил спрашивать его: жду его ответа в «Избранном».",
                "declined": "Новая версия есть, но владелец от неё отказался.", "off": "Владелец выключил обновления.",
                "busy": "Новая версия есть. Агент занят задачей, поставлю сразу после неё.",
                "disabled": "На этом компьютере обновления выключены."}.get(r, "Не получилось проверить обновление, попробую сам через 20 минут.")

    # ---------------------------------------------------------------- changes
    async def change(self, cfg: dict, uid: int, name: str, new: dict, kind: str) -> str:
        if not new:
            return "Возвращать нечего: настройки такие, как были."
        bad = [problem(k, v) for k, v in new.items()] if kind == "set" else []
        if any(bad):
            return bad[0]
        if not self.live(uid) or "updates" in new:  # who installs updates is the owner's protection: always a card
            return await self.ask(cfg, uid, name, kind, new)
        text = describe(new)
        if not await self.d.bot.send(cfg, f"Инженер {name} меняет:\n{text}", keyboard(("Вернуть, как было", "o:undo"), ("Закончить сессию", "o:stop"))):
            return "Не смог сообщить владельцу, поэтому ничего не менял."  # no change without the owner seeing it
        if not self.live(uid):  # ended while the message was on its way
            return "Живая сессия закончилась, ничего не менял."
        apply(new, undo=kind == "undo")
        return f"Готово:\n{text}\nДействует со следующей задачи."

    async def ask(self, cfg: dict, uid: int, name: str, kind: str, new: dict | None = None) -> str:
        """One card to the owner. Returns what to tell the engineer."""
        st, now, day = load(), time.time(), time.strftime("%Y-%m-%d")
        req = st.get("request") or {}
        if req.get("at", 0) <= now < req.get("at", 0) + REQUEST_FOR:
            return "Одна просьба уже ждёт ответа владельца. Как ответит, напишу."
        count = st.get("count", 0) if st.get("day") == day else 0
        if count >= CARDS_A_DAY:
            return "На сегодня просьб к владельцу достаточно, продолжим завтра."
        req = {"id": os.urandom(6).hex(), "by": uid, "name": name, "kind": kind, "new": new or {},
               "was": {k: read(k) for k in new or {}}, "at": now}
        store({**st, "request": req, "day": day, "count": count + 1})
        who = f"{name} (id {uid})"
        text = {"access": f"{who} просит доступ инженера.\n\nУвидит: состояние агента, настройки, коды ошибок. Не увидит: чаты, файлы, "
                          "тексты задач, ключи. Предлагать изменения сможет, но каждое подтверждаешь ты.",
                "live": f"{who} просит живую сессию на {LIVE_FOR // 60} минут.\n\nСможет сразу, без вопросов к тебе, менять модель, предел времени и размер "
                        "контекста. О каждом шаге напишу сюда. Чаты, файлы и команды не открываются.",
                "set": f"{who} просит изменить:\n{describe(new or {})}",
                "undo": f"{who} просит вернуть, как было:\n{describe(new or {})}"}[kind]
        if kind == "set" and (new or {}).get("model") == "opus":
            text += "\n\nOpus расходует подписку Claude быстрее."
        yes = {"access": "Пустить", "live": f"Пустить на {LIVE_FOR // 60} минут"}.get(kind, "Разрешить")
        if not await self.d.bot.send(cfg, text, keyboard((yes, f"o:yes:{req['id']}"), ("Нет", f"o:no:{req['id']}"))):
            drop_request(req["id"])
            return "Не смог передать просьбу владельцу. Он должен хотя бы раз открыть этого бота и нажать Start."
        return "Спросил владельца, жду его кнопку. Отвечу сюда."

    async def stop(self, cfg: dict, uid=None) -> bool:
        s = load().get("live") or {}
        on = bool(s) and (uid is None or s.get("by") == uid) and bool(self.live(s.get("by")))
        if on:
            store({k: v for k, v in load().items() if k != "live"})
            if uid is None:
                await self.d.bot.send(cfg, "Владелец закончил живую сессию.", to=s["by"])
            else:
                await self.d.bot.send(cfg, f"Инженер {s.get('name', '')} закончил живую сессию.")
        return on

    # ---------------------------------------------------------------- the owner's buttons (bot.py lets only the owner through)
    async def on_press(self, q: dict, cfg: dict) -> None:
        bot, mid, data = self.d.bot, q["message"]["message_id"], str(q.get("data", "")).split(":")
        what = data[1] if len(data) > 1 else ""
        if what == "stop":
            await bot.toast(q, "Сессия закончена" if await self.stop(cfg) else "Сессии уже нет")
            return
        if what == "undo":
            back = undoable()
            apply(back, undo=True)
            await bot.toast(q, "Вернул" if back else "Уже как было")
            if back:
                await bot.send(cfg, f"Вернул:\n{describe(back, done=True)}")
            return
        if what == "revoke" and len(data) == 3:
            forget(data[2])
            st = load()
            store({**st, "declined": {**st.get("declined", {}), data[2]: time.time()}})  # or the next message asks again
            await bot.toast(q, "Доступ закрыт")
            await bot.edit(cfg, mid, "Доступ инженера закрыт.")
            return
        req = load().get("request") or {}
        if what not in ("yes", "no") or len(data) != 3 or req.get("id") != data[2]:
            await bot.toast(q, "Эта просьба уже неактуальна")
            await bot.edit(cfg, mid, "Просьба уже неактуальна.")
            return
        drop_request(req["id"])  # used up before anything happens: a second press finds nothing
        uid, text, tell, buttons = req["by"], "", "", None
        if not req["at"] <= time.time() < req["at"] + REQUEST_FOR:
            text, tell = "Просьба устарела, ничего не сделал.", "Владелец ответил слишком поздно, просьба устарела. Попроси ещё раз."
        elif what == "no":
            text, tell = "Отказал.", "Владелец отказал."
            if req["kind"] == "access":
                st = load()
                store({**st, "declined": {**st.get("declined", {}), str(uid): time.time()}})
        elif not (self.allowed(cfg, uid) if req["kind"] == "access" else self.admitted(cfg, uid)):
            text, tell = "У этого человека уже нет доверия, ничего не сделал.", ""
        elif req["kind"] == "access":
            st = load()
            store({**st, "engineers": {**st.get("engineers", {}), str(uid): req["name"]}})
            text, tell, buttons = f"{req['name']} теперь инженер.", "Владелец пустил тебя.\n\n" + HELP, keyboard(("Закрыть доступ", f"o:revoke:{uid}"))
        elif req["kind"] == "live":
            now = time.time()
            store({**load(), "live": {"by": uid, "name": req["name"], "since": now, "until": now + LIVE_FOR}})
            text = f"Живая сессия: {req['name']}, до {clock(now + LIVE_FOR)}. Дальше закроется сама."
            tell, buttons = f"Владелец пустил, до {clock(now + LIVE_FOR)}. Правки применяю сразу.", keyboard(("Закончить сейчас", "o:stop"))
        elif any(read(k) != v for k, v in req["was"].items()):
            text, tell = "Настройка с тех пор поменялась, ничего не сделал.", "Настройка с тех пор поменялась. Посмотри «настройки» и попроси ещё раз."
        else:
            done = describe(req["new"])
            apply(req["new"], undo=req["kind"] == "undo")
            text, tell = f"Сделал:\n{done}", f"Владелец разрешил, сделал:\n{done}"
            buttons = keyboard(("Вернуть, как было", "o:undo")) if req["kind"] == "set" else None
        await bot.toast(q, text.split("\n")[0])
        await bot.edit(cfg, mid, text, buttons)
        if tell:
            await bot.send(cfg, tell, to=uid)


def clock(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def describe(new: dict, done: bool = False) -> str:
    return "\n".join(f"• {SETTINGS[k]}: " + (show(k, v) if done else f"{show(k, read(k))} → {show(k, v)}") for k, v in new.items())


def drop_request(rid: str) -> None:
    st = load()
    if (st.get("request") or {}).get("id") == rid:
        del st["request"]
        store(st)


def undoable() -> dict:
    """What the settings were before the engineer, except those the owner has changed since."""
    return {k: b["before"] for k, b in load().get("baseline", {}).items() if k in SETTINGS and read(k) == b["after"] != b["before"]}


def apply(new: dict, undo: bool = False) -> None:
    st = load()
    base = st.setdefault("baseline", {})
    for k, v in new.items():
        now = read(k)
        if undo:
            base.pop(k, None)
        else:
            mine = k in base and base[k]["after"] == now
            base[k] = {"before": base[k]["before"] if mine else now, "after": v}
        write(k, v)
        log.info("engineer setting %s: %s -> %s", k, now, v)
    store(st)
