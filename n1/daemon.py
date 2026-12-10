"""The daemon: the ONLY process that owns the Telegram session."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import config, engineer, guest, ipc, peer, policy, skills, telemetry, update
from .agent import AgentResult, build_env, failure_text, run_agent
from .bot import Bot
from .prompt import build_prompt
from .triggers import decide

log = logging.getLogger("n1")
TG_LIMIT = 3900
REACT_START, REACT_DONE, REACT_FAIL = "👀", "👌", "🤷"


def is_public_entity(e) -> bool:
    """Broadcast channels and public (username) supergroups: the agent must never write there."""
    if getattr(e, "broadcast", False):
        return True
    return bool(getattr(e, "megagroup", False) and getattr(e, "username", None))


def acquire_lock(path: Path):
    """Single-instance lock. Returns the open file (keep it referenced) or None if another daemon holds it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    f = open(path, "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        return None
    return f


def marked_id(entity, fallback) -> int | str:
    """Chat id in the same form as event.chat_id."""
    from telethon import utils
    try:
        return utils.get_peer_id(entity)
    except TypeError:
        return str(fallback)


def chunk(text: str, limit: int = TG_LIMIT) -> str:
    return text[:limit]


def fmt_line(sender: str, text: str, limit: int = 600) -> str:
    return f"{sender}: {(text or '')[:limit]}"


class Daemon:
    def __init__(self) -> None:
        self.client = None
        self.me = None
        self.own_sent: set[int] = set()  # ids of messages sent by the agent / CLI: never triggers
        self.sem: asyncio.Semaphore | None = None
        self.names: dict[int, str] = {}
        self.peer_limit = peer.Limiter()
        self.agent_sends: dict = {}  # chat id -> messages sent there through `n1 send`
        self.guest_running = False
        self.active = 0  # tasks accepted and not yet finished (running or waiting for a slot)
        self.bot = Bot(self)
        self.desk = engineer.Desk(self)
        self.update_waiters: list = []  # futures of those who asked to check for an update right now
        self.update_wake = None  # exists while autoupdate() sleeps

    # ---------------------------------------------------------------- helpers
    def cfg(self) -> dict:
        c = config.load_config()
        if c["owner_id"] is None and self.me:
            c["owner_id"] = self.me.id
        return c

    async def sender_name(self, msg) -> str:
        cfg = self.cfg()
        if msg.out:
            return cfg["owner_name"] or "owner"
        try:
            s = await msg.get_sender()
            return (getattr(s, "first_name", None) or getattr(s, "title", None) or "?")
        except Exception:
            return "?"

    async def text_of(self, msg) -> str:
        if msg.text:
            return msg.text
        if msg.voice or msg.audio:
            return await self.transcribe(msg) or ""
        return ""

    async def transcribe(self, msg) -> str | None:
        """Telegram's own transcription (Premium), falling back to cfg['transcribe_cmd']."""
        from telethon.tl import functions
        try:
            for _ in range(10):
                r = await self.client(functions.messages.TranscribeAudioRequest(
                    peer=await msg.get_input_chat(), msg_id=msg.id))
                if not getattr(r, "pending", False):
                    return r.text
                await asyncio.sleep(2)
        except Exception as e:
            log.info("telegram transcription unavailable: %s", e)
        cmd = self.cfg()["transcribe_cmd"]
        if not cmd:
            return None
        with tempfile.TemporaryDirectory() as d:
            f = await msg.download_media(file=d)
            r = await asyncio.to_thread(subprocess.run, cmd.replace("{file}", str(f)), shell=True,
                                        capture_output=True, text=True, timeout=300)
            return (r.stdout or "").strip() or None

    async def react(self, chat, msg_id: int, emoji: str) -> None:
        from telethon.tl import functions, types
        try:
            await self.client(functions.messages.SendReactionRequest(
                peer=chat, msg_id=msg_id, reaction=[types.ReactionEmoji(emoticon=emoji)]))
        except Exception as e:
            log.info("react failed: %s", e)

    async def resolve(self, ref):
        ref = str(ref).strip()
        if ref.lower() == "me":
            return await self.client.get_input_entity("me")
        if ref.lstrip("-").isdigit():
            return await self.client.get_input_entity(int(ref))
        if ref.startswith("@"):
            return await self.client.get_input_entity(ref)
        hits = await self.find(ref)
        if len(hits) != 1:
            raise ValueError(f"'{ref}': " + ("не найден" if not hits else
                             "неоднозначно: " + "; ".join(f"{h['id']} {h['name']}" for h in hits[:8])))
        return await self.client.get_input_entity(hits[0]["id"])

    async def find(self, q: str) -> list[dict]:
        q = q.lower()
        out = []
        async for d in self.client.iter_dialogs(limit=500):
            if q in (d.name or "").lower():
                kind = "channel" if getattr(d.entity, "broadcast", False) else \
                    "group" if d.is_group else "user" if d.is_user else "other"
                out.append({"id": d.id, "name": d.name, "kind": kind})
        return out

    # ---------------------------------------------------------------- local CLI protocol
    async def on_ipc(self, req: dict) -> dict:
        cmd = req.get("cmd")
        if cmd == "ping":
            return {"ok": True, "me": self.me.id, "paused": config.kill_path().exists(), "bot": self.bot.state}
        if cmd == "find":
            return {"ok": True, "results": await self.find(req["q"])}
        if cmd == "read":
            peer = await self.resolve(req["chat"])
            lines = []
            for m in reversed(await self.client.get_messages(peer, limit=int(req.get("n", 20)))):
                t = m.text or ("[голосовое]" if m.voice else "[медиа]" if m.media else "")
                lines.append({"id": m.id, "date": m.date.strftime("%Y-%m-%d %H:%M"),
                              "from": await self.sender_name(m), "text": t})
            return {"ok": True, "messages": lines}
        if cmd == "send":
            if config.kill_path().exists():
                return {"ok": False, "error": "пауза (файл PAUSE)"}
            peer = await self.resolve(req["chat"])
            ent = await self.client.get_entity(peer)
            if is_public_entity(ent):
                return {"ok": False, "error": "BLOCKED: публичный канал/группа — агенту туда писать нельзя"}
            key = marked_id(ent, req["chat"])
            if self.bot.id and str(key) == str(self.bot.id):  # it would arrive there as a new task from the owner: a loop
                return {"ok": False, "error": "BLOCKED: это бот самого агента, писать ему от имени владельца нельзя"}
            sent = await self.client.send_message(peer, req["text"], reply_to=req.get("reply_to"))
            self.own_sent.add(sent.id)
            self.agent_sends[key] = self.agent_sends.get(key, 0) + 1
            return {"ok": True, "id": sent.id}
        if cmd == "stop":
            asyncio.get_running_loop().call_later(0.5, lambda: asyncio.ensure_future(self.client.disconnect()))
            return {"ok": True}
        return {"ok": False, "error": f"unknown cmd {cmd!r}"}

    # ---------------------------------------------------------------- Telegram events
    async def on_message(self, event) -> None:
        msg = event.message
        if msg.id in self.own_sent or config.kill_path().exists():
            return
        if self.bot.id and event.chat_id == self.bot.id:  # the bot itself answers there
            return
        cfg = self.cfg()
        text = msg.text or None
        voice = await self.text_of(msg) if (msg.voice or msg.audio) and not text else None
        if not (text or voice):
            return
        m = {"chat_id": event.chat_id, "text": text, "voice_text": voice}
        if cfg["owner_id"] != event.chat_id and event.chat_id not in cfg["allow_chats"]:
            return
        yes = policy.parse_reply(text) if event.chat_id == cfg["owner_id"] else None
        if yes is not None:
            await self.say_me(policy.answer_text(yes, policy.answer(yes)), cfg)
            return
        replied = None
        if msg.reply_to_msg_id:
            replied = await msg.get_reply_message()
            if replied:
                m.update(reply_text=await self.text_of(replied), reply_mine=bool(replied.out),
                         reply_sender=await self.sender_name(replied))
        else:
            prev = [x for x in await self.client.get_messages(event.chat_id, limit=10, max_id=msg.id)
                    if x.out and x.text]
            m["prev_own_text"] = prev[0].text if prev else None
        task = decide(m, cfg)
        if not task:
            return
        self.submit(event, cfg, task, replied)

    def busy(self) -> bool:
        return self.active > 0

    def submit(self, event, cfg: dict, task: str, replied) -> asyncio.Task:
        self.active += 1
        t = asyncio.ensure_future(self.handle(event, cfg, task, replied))
        t.add_done_callback(self._task_done)
        return t

    def _task_done(self, t: asyncio.Task) -> None:
        self.active -= 1
        if not t.cancelled() and t.exception():
            log.error("task handler escaped: %r", t.exception())

    async def handle(self, event, cfg: dict, task: str, replied) -> None:
        """Every accepted task ends in exactly one task_ok/task_fail and a final reaction."""
        msg, chat = event.message, event.chat_id
        react_chat = event.input_chat or chat
        async with self.sem:
            t0 = time.time()
            telemetry.send("task_start")
            res, finished = None, False

            def finish(r: AgentResult) -> None:
                nonlocal finished
                if finished:
                    return
                finished = True
                ms = (time.time() - t0) * 1000
                if r.ok:
                    telemetry.send("task_ok", duration_ms=ms)
                else:
                    telemetry.send("task_fail", step=r.code, error=f"{r.code} status={r.status}", duration_ms=ms)
            try:
                res = await self._process(event, cfg, task, replied)
            except asyncio.CancelledError:
                finish(AgentResult(False, "", "interrupted"))
                await self.react(react_chat, msg.id, REACT_FAIL)
                raise
            except Exception:  # noqa: BLE001 - the person must always see an outcome
                log.exception("task failed chat=%s msg=%s", chat, msg.id)
                res = AgentResult(False, failure_text("internal"), "internal")
                try:
                    s = await self.client.send_message(chat, chunk(res.text) + "\n\n" + cfg["signature"], reply_to=msg.id)
                    self.own_sent.add(s.id)
                except Exception as e:  # noqa: BLE001
                    log.warning("could not report the failure: %s", e)
            finish(res)
            await self.react(react_chat, msg.id, REACT_DONE if res.ok else REACT_FAIL)
            log.info("done chat=%s msg=%s ok=%s code=%s", chat, msg.id, res.ok, res.code)

    async def _process(self, event, cfg: dict, task: str, replied) -> AgentResult:
        msg, chat = event.message, event.chat_id
        log.info("task chat=%s msg=%s len=%s", chat, msg.id, len(task))
        await self.react(event.input_chat or chat, msg.id, REACT_START)
        ent = await event.get_chat()
        title = getattr(ent, "title", None) or getattr(ent, "first_name", None) or str(chat)
        hist = []
        for x in reversed(await self.client.get_messages(chat, limit=cfg["context_messages"], max_id=msg.id)):
            t = await self.text_of(x) if not x.voice else (x.text or "[голосовое]")
            if t and not t.startswith("Журнал. "):  # a guest's words must not reach the owner's agent as context
                hist.append(fmt_line(await self.sender_name(x), t))
        window = ""
        if replied:
            window = fmt_line(await self.sender_name(replied), "▶ " + await self.text_of(replied))
        prompt = build_prompt(cfg, {"chat_id": chat, "msg_id": msg.id, "task": task}, title,
                              replied=window, window=window, history="\n".join(hist))
        sent_before = self.agent_sends.get(chat, 0)
        res = await asyncio.to_thread(run_agent, prompt, cfg)
        skip = res.ok and res.text.strip() == "SKIP"
        if skip and self.agent_sends.get(chat, 0) == sent_before:  # claims it wrote here, but nothing was sent
            res, skip = AgentResult(False, failure_text("empty"), "empty"), False
        if not skip:
            try:
                s = await self.client.send_message(chat, chunk(res.text) + "\n\n" + cfg["signature"], reply_to=msg.id)
                self.own_sent.add(s.id)
            except Exception:  # noqa: BLE001
                log.exception("could not send the reply chat=%s msg=%s", chat, msg.id)
                return AgentResult(False, "", res.code if not res.ok else "internal", res.status)
        return res

    async def on_incoming(self, event) -> None:
        """A trusted person addresses this agent, privately or in an allowed group. Never starts the owner's agent."""
        msg = event.message
        if msg.out or config.kill_path().exists():
            return
        cfg = self.cfg()
        if not event.is_private and event.chat_id not in cfg["allow_chats"]:
            return
        level = peer.level(cfg, event.sender_id)
        if level < 1:
            return
        task = peer.parse(msg.text, cfg, group=not event.is_private)
        if not task or not self.peer_limit.allow(event.sender_id):
            return
        if level >= 2 and event.is_private and not peer.plain_question(task):
            await self.guest_task(event, cfg, task)
            return
        kind = peer.plain_question(task) or peer.classify(task)
        if kind == "operator":
            text = engineer.invite(self.bot)
        else:
            text = await asyncio.to_thread(peer.answer, kind) if kind else peer.refusal(cfg)
        who = await self.sender_name(msg)
        for chat, body in ((event.chat_id, text),
                           ("me", f"Журнал. Твоего агента спросил гость {who} ({event.sender_id}): "
                                  f"{'ответил (' + kind + ')' if kind else 'отказал, такое гостям нельзя'}.")):
            s = await self.client.send_message(chat, chunk(body) + "\n\n" + cfg["signature"])
            self.own_sent.add(s.id)
        telemetry.send("peer_task_ok" if kind else "peer_task_refused")

    async def guest_task(self, event, cfg: dict, task: str) -> None:
        msg = event.message
        who = await self.sender_name(msg)
        if self.guest_running:
            out = guest.Outcome("busy", "Сейчас делаю другую задачу, пришли эту чуть позже.", "parallel")
        else:
            self.guest_running = True
            self.active += 1  # an update must not restart the daemon in the middle
            try:
                await self.react(event.chat_id, msg.id, REACT_START)
                out = await asyncio.to_thread(self.run_guest, cfg, event.sender_id, task)
            except Exception as e:  # noqa: BLE001 - the guest must always see an outcome
                log.exception("guest task failed")
                out = guest.Outcome("fail", "Сейчас не могу выполнить. Владелец это увидит.", type(e).__name__)
            finally:
                self.guest_running = False
                self.active -= 1
        for chat, body in ((event.chat_id, out.text), ("me", guest.journal(who, event.sender_id, task, out))):
            try:
                s = await self.client.send_message(chat, chunk(body) + "\n\n" + cfg["signature"])
                self.own_sent.add(s.id)
            except Exception as e:  # noqa: BLE001 - the journal goes out even when the reply did not
                log.warning("guest message not sent: %s", e)
        telemetry.send("peer_task_ok" if out.kind in ("do", "part") else "peer_task_refused", step=out.kind)

    @staticmethod
    def run_guest(cfg: dict, sender_id, task: str) -> guest.Outcome:
        deepseek = cfg["provider"] == "deepseek"
        return guest.run(task, sender_id, config.home() / "guest_usage.json", claude=cfg["claude"],
                         model=cfg["deepseek_model"] if deepseek else cfg["model"],
                         env=build_env(cfg, base=guest.clean_env()), facts=peer.facts(sender_id))

    # ---------------------------------------------------------------- lifecycle
    async def welcome(self, cfg: dict) -> None:
        marker = config.home() / "welcomed"
        if marker.exists():
            return
        text = (f"N1 запущен ✅ Агент работает на этом компьютере.\n\n"
                f"Проверка: напиши здесь «{cfg['triggers'][0]} привет» — агент ответит.\n"
                f"Если что-то не так — в Терминале: n1 report (отчёт придёт сюда, его можно переслать).\n"
                f"Повторно входить в Telegram не нужно.")
        try:
            sent = await self.client.send_message("me", text)
            self.own_sent.add(sent.id)
            marker.touch()
        except Exception as e:  # noqa: BLE001 - welcome is best effort
            log.warning("welcome failed: %s", e)

    async def alpha_notice(self, cfg: dict) -> None:
        marker = config.home() / "alpha_notice_3"
        if marker.exists() or not peer.alpha_active():
            return
        try:
            await self.say_me(peer.alpha_notice(cfg), cfg)
            marker.touch()
        except Exception as e:  # noqa: BLE001 - repeated on the next start
            log.warning("alpha notice failed: %s", e)

    async def heartbeat(self) -> None:
        while True:
            telemetry.send("daemon_alive")
            await asyncio.sleep(10 * 60)

    async def say_me(self, text: str, cfg: dict) -> None:
        s = await self.client.send_message("me", chunk(text) + "\n\n" + cfg["signature"])
        self.own_sent.add(s.id)

    async def ask_updates(self) -> None:
        if config.kill_path().exists():
            return
        for layer, sha in policy.questions():
            policy.mark_asked(layer, sha)  # before sending: two loops call this and must not ask twice
            try:
                await self.say_me(policy.question_text(layer, sha, update.current_sha()), self.cfg())
            except Exception as e:  # noqa: BLE001 - asked again on the next check
                log.warning("could not ask about the update: %s", e)
                policy.mark_asked(layer, "")

    async def skillsync(self) -> None:
        while True:
            r = await asyncio.to_thread(skills.sync, Path(self.cfg()["workspace"]))
            log.info("skills: %s", r)
            await self.ask_updates()
            await asyncio.sleep(update.CHECK_EVERY)

    async def check_update_now(self, timeout: float = 600) -> str:
        """Wakes autoupdate() instead of running a second check beside it. Same rules, same owner's policy."""
        if update.disabled():
            return "disabled"
        fut = asyncio.get_running_loop().create_future()
        self.update_waiters.append(fut)
        if self.update_wake and not self.update_wake.done():
            self.update_wake.set_result(None)
        try:
            return await asyncio.wait_for(fut, timeout)
        except asyncio.TimeoutError:
            return ""

    async def autoupdate(self) -> None:
        while True:
            waiters, self.update_waiters = self.update_waiters, []
            try:
                r = await asyncio.to_thread(update.check_and_update, busy=self.busy)
                log.info("autoupdate: %s", r)
                await self.ask_updates()
            except Exception as e:  # noqa: BLE001 - an update problem must never take the agent down
                r = ""
                log.warning("autoupdate error: %s", e)
            for w in waiters:
                if not w.done():
                    w.set_result(r)
            if not self.update_waiters:
                self.update_wake = asyncio.get_running_loop().create_future()
                await asyncio.wait([self.update_wake], timeout=update.BUSY_RETRY if r == "busy" else update.CHECK_EVERY)

    async def run(self) -> None:
        from telethon import TelegramClient, events

        sec = config.load_secrets()
        if not sec.get("api_id"):
            raise SystemExit("нет ~/.n1/secrets.json — запусти `n1 init`")
        lock = acquire_lock(config.home() / "daemon.lock")
        for _ in range(30 if os.environ.get("N1_WAIT_LOCK") else 0):  # right after an update the old daemon is still exiting
            if lock is not None:
                break
            await asyncio.sleep(1)
            lock = acquire_lock(config.home() / "daemon.lock")
        if lock is None:
            raise SystemExit("демон уже запущен")
        self._lock = lock  # keep the handle open for the whole process lifetime
        self.client = TelegramClient(str(config.session_path()), int(sec["api_id"]), sec["api_hash"])
        await self.client.connect()
        if not await self.client.is_user_authorized():
            raise SystemExit("нет входа в Telegram — запусти `n1 login`")
        self.me = await self.client.get_me()
        raw = json.loads(config.config_path().read_text(encoding="utf-8")) if config.config_path().exists() else {}
        if raw.get("owner_id") != self.me.id or not raw.get("owner_name"):
            raw["owner_id"] = self.me.id
            raw.setdefault("owner_name", self.me.first_name or "владелец")
            config.save_config(raw)
        cfg = config.load_config()
        self.sem = asyncio.Semaphore(self.cfg()["max_parallel"])
        self.client.add_event_handler(self.on_message, events.NewMessage(outgoing=True))
        self.client.add_event_handler(self.on_incoming, events.NewMessage(incoming=True))
        server = await ipc.serve(config.socket_path(), self.on_ipc)
        log.info("n1 up: owner=%s triggers=%s", cfg["owner_name"], cfg["triggers"])
        await self.welcome(cfg)
        await self.alpha_notice(cfg)
        telemetry.send("daemon_start")
        update.report_last_result()
        bg = [asyncio.ensure_future(self.heartbeat()), asyncio.ensure_future(self.bot.run())]
        if not update.disabled():
            bg.append(asyncio.ensure_future(self.autoupdate()))
        if not skills.disabled():
            bg.append(asyncio.ensure_future(self.skillsync()))
        try:
            await self.client.run_until_disconnected()
        finally:
            for t in bg:
                t.cancel()
            server.close()


def main() -> None:
    kw = {"filename": str(config.log_path()), "encoding": "utf-8"} if sys.platform == "win32" else {}
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", **kw)
    try:
        asyncio.run(Daemon().run())
    except SystemExit:
        raise
    except BaseException as e:
        log.exception("daemon crashed")
        telemetry.send("daemon_crash", error=f"{type(e).__name__}: {e}", block=True)
        raise
