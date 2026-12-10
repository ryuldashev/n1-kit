"""The owner's own Telegram bot: a second way to talk to the agent, next to the userbot session.

Plain HTTPS Bot API, no Telethon. Tasks come only from the owner's private chat. A person the owner trusts can talk to
engineer.py there, without any LLM; everybody else and all groups are ignored.
The token lives in ~/.n1/secrets.json and must never reach argv, logs, telemetry or an exception.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import time
import urllib.error
import urllib.request
from collections import deque

from . import config, telemetry
from .agent import AgentResult, failure_text, run_agent
from .prompt import build_prompt

log = logging.getLogger("n1")
TOKEN = re.compile(r"\d{6,12}:[A-Za-z0-9_-]{30,}")
POLL = 20  # seconds a getUpdates call waits for a message
RELOAD = 3  # seconds between looks at the token while there is nothing to poll
BACKOFF_MIN, BACKOFF_MAX = 5, 300
CONFLICTS, CONFLICT_WINDOW = 3, 1800  # this many within the window = another program holds the bot; one is normal after a restart
SEND_RETRY = (2, 5)
STALE = 600  # an older message waited for the computer to wake up: "turn the music off" from the morning is not a task
REPLY_LIMIT = 3900
FORWARD_LIMIT = 3000

NOTICES = {
    "token": "Бот @{name} не работает: Telegram не принимает его токен. Возьми новый в @BotFather и введи в терминале: "
             "n1 bot. Агент в «Избранном» работает как раньше.",
    "conflict": "Бот @{name} не работает: его уже держит другая программа, а двоим Telegram не отдаёт. Останови ту программу "
                "или создай в @BotFather отдельного бота и введи его токен: n1 bot. Агент в «Избранном» работает как раньше.",
}


class BotError(Exception):
    """code: the Bot API error code, 0 when there was no answer from Telegram."""

    def __init__(self, code: int, text: str, retry_after: int = 0) -> None:
        super().__init__(f"{code} {text}")
        self.code, self.retry_after = code, retry_after


def call(token: str, method: str, params: dict | None = None, timeout: float = 15):
    if not TOKEN.fullmatch(token):
        raise BotError(401, "malformed token")
    try:
        req = urllib.request.Request(f"https://api.telegram.org/bot{token}/{method}", data=json.dumps(params or {}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())["result"]
    except urllib.error.HTTPError as e:
        try:
            d = json.loads(e.read())
            error = BotError(e.code, str(d.get("description", "")).replace(token, "<bot-token>"),
                             int((d.get("parameters") or {}).get("retry_after", 0)))
        except Exception:  # noqa: BLE001
            error = BotError(e.code, "")
    except Exception as e:  # noqa: BLE001
        error = BotError(0, type(e).__name__)  # the text of the original may contain the URL, and the URL the token
    raise error  # outside `except`: the original must not travel along as __context__


def saved() -> dict:
    """{} or {"token", "id", "username"}. Raises ValueError/OSError while the file is being rewritten."""
    return config.load_secrets().get("bot") or {}


def notice_path():
    return config.home() / "bot_notice"


def connect(token: str) -> dict:
    """Check the token with Telegram and store it. The running daemon picks it up by itself."""
    me = call(token, "getMe")
    if not me.get("is_bot"):
        raise BotError(401, "not a bot")
    if call(token, "getWebhookInfo").get("url"):
        raise BotError(409, "webhook")
    sec = config.load_secrets()
    sec["bot"] = {"token": token, "id": me["id"], "username": me.get("username", "")}
    config.save_secrets(sec)
    notice_path().unlink(missing_ok=True)
    return sec["bot"]


def disconnect() -> bool:
    sec = config.load_secrets()
    if not sec.pop("bot", None):
        return False
    config.save_secrets(sec)
    return True


async def in_thread(fn, *args):
    """Like asyncio.to_thread, but on a daemon thread: the executor is joined on exit, so a long poll there would hold
    the old daemon alive during an update."""
    loop = asyncio.get_running_loop()
    fut = loop.create_future()

    def done(result, error) -> None:
        if not fut.done():
            fut.set_exception(error) if error else fut.set_result(result)

    def work() -> None:
        result = error = None
        try:
            result = fn(*args)
        except Exception as e:  # noqa: BLE001 - handed to the awaiting side
            error = e
        try:
            loop.call_soon_threadsafe(done, result, error)
        except RuntimeError:  # the loop is already closed
            pass
    threading.Thread(target=work, daemon=True, name="n1-bot").start()
    return await fut


class Bot:
    def __init__(self, daemon) -> None:
        self.d = daemon
        self.state = "off"  # off | starting | ok | token | conflict | network
        self._use({})

    def _use(self, bot: dict) -> None:
        self.token, self.id, self.name = bot.get("token", ""), bot.get("id"), bot.get("username", "")
        self.offset = None
        self.fails = 0
        self.conflicts: deque = deque(maxlen=CONFLICTS)  # times; a successful poll in between does not clear them
        self.retry_at = 0.0
        self.stale_told = False
        self.history: deque = deque(maxlen=max(1, config.DEFAULTS["context_messages"]))
        self.state = "starting" if self.token else "off"

    def _reload(self) -> None:
        try:
            bot = saved()
        except (OSError, ValueError):
            return  # being rewritten right now: keep the current one until the next look
        if bot.get("token", "") != self.token:
            self._use(bot)
            log.info("bot: %s", f"@{self.name}" if self.token else "off")

    async def api(self, method: str, params: dict, timeout: float = 15):
        return await in_thread(call, self.token, method, params, timeout)

    # ---------------------------------------------------------------- polling
    async def run(self) -> None:
        while True:
            try:
                await self.step()
            except Exception as e:  # noqa: BLE001 - the bot must never take the daemon down
                log.error("bot loop: %s", type(e).__name__)
                await asyncio.sleep(RELOAD)

    async def step(self) -> None:
        self._reload()
        if not self.token or time.monotonic() < self.retry_at:
            await asyncio.sleep(RELOAD)
            return
        # the first answer comes at once, so `n1 bot status` does not wait for a whole long poll
        params = {"timeout": POLL if self.state == "ok" else 0, "allowed_updates": ["message", "callback_query"]}
        if self.offset is not None:
            params["offset"] = self.offset
        token = self.token
        try:
            updates = await self.api("getUpdates", params, POLL + 10)
        except BotError as e:
            await self._failed(e)
            return
        self.fails = 0
        self.state = "ok"
        self._reload()
        if self.token != token:  # switched off or replaced while waiting
            return
        for u in updates:
            self.offset = u["update_id"] + 1
            try:
                if u.get("callback_query"):
                    await self.on_button(u["callback_query"])
                else:
                    await self.on_message(u.get("message") or {})
            except Exception as e:  # noqa: BLE001
                log.error("bot update failed: %s", type(e).__name__)

    async def _failed(self, e: BotError) -> None:
        self.fails += 1
        now, held = time.monotonic(), False
        delay = min(BACKOFF_MAX, BACKOFF_MIN * 2 ** min(self.fails - 1, 10))
        if e.code == 409:
            self.conflicts.append(now)
            held = len(self.conflicts) == CONFLICTS and now - self.conflicts[0] < CONFLICT_WINDOW
            delay = BACKOFF_MAX if held else delay  # do not keep taking messages from the other program
        self.retry_at = now + max(delay, e.retry_after)
        self.state = {401: "token", 404: "token", 409: "conflict"}.get(e.code, "network")
        log.warning("bot poll failed: %s", e)
        if self.state == "token" or held:
            await self._notice(self.state)

    async def _notice(self, kind: str) -> None:
        """Once per connected token, also across restarts; `n1 bot` clears the mark."""
        p = notice_path()
        mark = f"{self.id} {kind}"
        told = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
        if mark in told or config.kill_path().exists():
            return
        await self.d.say_me(NOTICES[kind].format(name=self.name), self.d.cfg())
        p.write_text("\n".join([*told, mark]), encoding="utf-8")

    # ---------------------------------------------------------------- messages
    def is_owner(self, m: dict, cfg: dict) -> bool:
        owner, chat = cfg["owner_id"], m.get("chat") or {}
        return bool(owner) and chat.get("type") == "private" and chat.get("id") == owner and (m.get("from") or {}).get("id") == owner

    async def on_button(self, q: dict) -> None:
        cfg = self.d.cfg()
        if self.is_owner({"from": q.get("from"), "chat": (q.get("message") or {}).get("chat")}, cfg) and not config.kill_path().exists():
            if str(q.get("data", "")).startswith("o:"):
                await self.d.desk.on_press(q, cfg)

    async def on_message(self, m: dict) -> None:
        cfg = self.d.cfg()
        if config.kill_path().exists():
            return
        if not self.is_owner(m, cfg):
            self.d.desk.accept(m, cfg)
            return
        text = (m.get("text") or "").strip()
        if text == "/start" or text.startswith("/start "):
            await self.send(cfg, f"Я {cfg['agent_name'] or 'твой агент'}, работаю на твоём компьютере. Пиши задачу обычным текстом.")
            return
        if time.time() - m.get("date", 0) > STALE:
            if not self.stale_told:
                self.stale_told = True
                await self.send(cfg, "Компьютер был недоступен, старые сообщения я не выполнял. Если задача ещё нужна, пришли её снова.")
            return
        self.stale_told = False
        if m.get("forward_origin") or m.get("via_bot"):  # somebody else's words must not become a task
            body = text or m.get("caption") or "[медиа]"
            self.history.append(f"[переслано, чужой текст]: {body[:FORWARD_LIMIT]}")
            await self.send(cfg, "Вижу пересланное. Напиши, что с ним сделать.")
            return
        if not text:
            await self.send(cfg, "Здесь я пока понимаю только текст. Голосовое пришли в «Избранное».")
            return
        self.d.active += 1
        before = "\n".join(self.history)
        self.history.append(f"{cfg['owner_name'] or 'owner'}: {text[:600]}")
        t = asyncio.ensure_future(self.handle(m, cfg, text, before))
        t.add_done_callback(self.d._task_done)

    async def handle(self, m: dict, cfg: dict, task: str, history: str) -> None:
        """Every started task ends in exactly one task_ok/task_fail."""
        async with self.d.sem:
            if config.kill_path().exists():
                return
            t0 = time.time()
            telemetry.send("task_start")
            log.info("bot task msg=%s len=%s", m["message_id"], len(task))
            try:
                await self.react(m, "👀")
                res = await asyncio.to_thread(run_agent, self.prompt(cfg, m, task, history), cfg)
            except asyncio.CancelledError:
                telemetry.send("task_fail", step="interrupted", error="interrupted", duration_ms=(time.time() - t0) * 1000)
                raise
            except Exception as e:  # noqa: BLE001 - the owner must always see an outcome
                log.error("bot task failed: %s", type(e).__name__)
                res = AgentResult(False, failure_text("internal"), "internal")
            self.history.append(f"{cfg['agent_name'] or 'агент'}: {res.text[:600]}")
            if not await self.send(cfg, res.text) and res.ok:
                res = AgentResult(False, "", "internal")
            ms = (time.time() - t0) * 1000
            if res.ok:
                telemetry.send("task_ok", duration_ms=ms)
            else:
                telemetry.send("task_fail", step=res.code, error=f"{res.code} status={res.status}", duration_ms=ms)
            await self.react(m, "👌" if res.ok else "🤷")
            log.info("bot done msg=%s ok=%s code=%s", m["message_id"], res.ok, res.code)

    def prompt(self, cfg: dict, m: dict, task: str, history: str) -> str:
        r = m.get("reply_to_message") or {}
        replied = (r.get("text") or r.get("caption") or "")[:FORWARD_LIMIT]
        return build_prompt(cfg, {"chat_id": cfg["owner_id"], "msg_id": m["message_id"], "task": task},
                            f"личный чат с ботом @{self.name}", replied=replied, history=history)

    async def send(self, cfg: dict, text: str, buttons: dict | None = None, to: int | None = None) -> int:
        """To the owner, or to the engineer `to`. The message id, 0 when the text did not go out. Silent during a pause."""
        params = {"chat_id": to or cfg["owner_id"], "text": text[:REPLY_LIMIT], **({"reply_markup": buttons} if buttons else {})}
        for delay in (*SEND_RETRY, None):
            if config.kill_path().exists():
                return 0
            try:
                return (await self.api("sendMessage", params))["message_id"]
            except BotError as e:
                log.warning("bot reply not sent: %s", e)
                if delay is None or e.code not in (0, 429, 500, 502, 503, 504):
                    return 0
                await asyncio.sleep(max(delay, min(e.retry_after, 60)))
        return 0

    async def edit(self, cfg: dict, message_id, text: str, buttons: dict | None = None) -> None:
        """Replaces the text and the buttons."""
        params = {"chat_id": cfg["owner_id"], "message_id": message_id, "text": text[:REPLY_LIMIT], **({"reply_markup": buttons} if buttons else {})}
        try:
            await self.api("editMessageText", params)
        except BotError as e:
            log.info("bot edit failed: %s", e)

    async def toast(self, q: dict, text: str) -> None:
        try:
            await self.api("answerCallbackQuery", {"callback_query_id": q.get("id"), "text": text[:190]})
        except BotError as e:  # an old press cannot be answered any more
            log.info("bot toast failed: %s", e)

    async def react(self, m: dict, emoji: str) -> None:
        if config.kill_path().exists():
            return
        try:
            await self.api("setMessageReaction", {"chat_id": m["chat"]["id"], "message_id": m["message_id"],
                                                  "reaction": [{"type": "emoji", "emoji": emoji}]})
        except BotError as e:
            log.info("bot reaction failed: %s", e)
