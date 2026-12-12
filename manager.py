"""
Per-user selfbot instance (Telethon).
Runs on the user's own Telegram account using a saved StringSession.
"""
import asyncio
import logging
import os
import re
from typing import Optional

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateProfileRequest

from config import API_ID, API_HASH, BOT_USERNAME
from db import Database

log = logging.getLogger("king.userbot")


class UserbotInstance:
    def __init__(self, user_id: int, session_string: str, db: Database):
        self.user_id = user_id
        self.session_string = session_string
        self.db = db
        self.client: Optional[TelegramClient] = None
        self._task: Optional[asyncio.Task] = None
        self.me = None
        self.running = False

    async def start(self):
        if not API_ID or not API_HASH:
            raise RuntimeError("API_ID/API_HASH not configured")
        self.client = TelegramClient(StringSession(self.session_string), API_ID, API_HASH)
        self._register_handlers()
        await self.client.connect()
        if not await self.client.is_user_authorized():
            raise RuntimeError("Session is not authorized")
        self.me = await self.client.get_me()
        self.running = True
        log.info("Userbot started for user_id=%s tg_id=%s", self.user_id, getattr(self.me, 'id', None))

    async def run(self):
        """Run until disconnected."""
        if not self.client:
            await self.start()
        try:
            await self.client.run_until_disconnected()
        finally:
            self.running = False

    async def stop(self):
        self.running = False
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                pass

    def _register_handlers(self):
        c = self.client

        @c.on(events.NewMessage(outgoing=True, pattern=r"^\.پنل$"))
        async def panel_cmd(event):
            try:
                results = await event.client.inline_query(BOT_USERNAME, "panel")
                if not results:
                    await event.edit("❌ پنل پیدا نشد. مطمئن شو BOT_USERNAME درست است و inline mode بات فعاله.")
                    return
                try:
                    await results[0].click(event.chat_id, hide_via=True)
                except TypeError:
                    await results[0].click(event.chat_id)
                try:
                    await event.delete()
                except Exception:
                    pass
            except Exception as e:
                try:
                    await event.edit(f"❌ خطا در باز کردن پنل: {e}")
                except Exception:
                    pass

        @c.on(events.NewMessage(outgoing=True, pattern=r"^\.panel$"))
        async def panel_cmd_en(event):
            await panel_cmd(event)

        @c.on(events.NewMessage(outgoing=True, pattern=r"^اسم (.+)$"))
        async def set_name_cmd(event):
            name = event.pattern_match.group(1).strip()
            try:
                await event.client(UpdateProfileRequest(first_name=name))
                await event.edit(f"✅ اسم به «{name}» تغییر کرد.")
            except Exception as e:
                await event.edit(f"❌ خطا: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^بیو (.+)$"))
        async def set_bio_cmd(event):
            bio = event.pattern_match.group(1).strip()
            try:
                await event.client(UpdateProfileRequest(about=bio))
                await event.edit("✅ بیو آپدیت شد.")
            except Exception as e:
                await event.edit(f"❌ خطا: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^حساب (.+)$"))
        async def calc_cmd(event):
            expr = event.pattern_match.group(1).strip()
            if not re.fullmatch(r"[0-9\+\-\*\/\.\(\) ]+", expr):
                await event.edit("❌ عبارت نامعتبر.")
                return
            try:
                result = eval(expr, {"__builtins__": {}}, {})
                await event.edit(f"🧮 `{expr}` = `{result}`")
            except Exception:
                await event.edit("❌ خطا در محاسبه.")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^اطلاعات$"))
        async def info_cmd(event):
            if not event.is_reply:
                await event.edit("روی پیام کاربر ریپلای کن و بزن: اطلاعات")
                return
            reply = await event.get_reply_message()
            sender = await reply.get_sender()
            if not sender:
                await event.edit("کاربر پیدا نشد.")
                return
            name = getattr(sender, 'first_name', '') or ''
            last = getattr(sender, 'last_name', '') or ''
            uname = getattr(sender, 'username', None)
            text = (
                "👤 اطلاعات کاربر\n\n"
                f"نام: {name} {last}\n"
                f"آیدی عددی: {sender.id}\n"
                f"یوزرنیم: @{uname}" if uname else
                "👤 اطلاعات کاربر\n\n"
                f"نام: {name} {last}\n"
                f"آیدی عددی: {sender.id}\n"
                f"یوزرنیم: —"
            )
            await event.edit(text)

        @c.on(events.NewMessage(outgoing=True, pattern=r"^id$"))
        async def id_cmd(event):
            if event.is_reply:
                reply = await event.get_reply_message()
                sender = await reply.get_sender()
                await event.edit(f"🆔 `{sender.id}`")
            else:
                await event.edit(f"🆔 `{event.chat_id}`")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^راهنما$"))
        async def help_cmd(event):
            await event.edit(
                "راهنمای KING\n\n"
                ".پنل — باز کردن پنل\n"
                "اسم <نام> — تغییر اسم\n"
                "بیو <متن> — تغییر بیو\n"
                "حساب <عبارت> — ماشین حساب\n"
                "اطلاعات (ریپلای) — اطلاعات کاربر\n"
                "id — آیدی"
            )


async def start_userbot_for_session(user_id: int, session_string: str, db: Database) -> UserbotInstance:
    inst = UserbotInstance(user_id, session_string, db)
    await inst.start()
    return inst


# =========================
# Multi-instance manager
# =========================

class SelfbotManager:
    def __init__(self, db: Database):
        self.db = db
        self.instances: Dict[int, UserbotInstance] = {}
        self._tasks: Dict[int, asyncio.Task] = {}
        self._lock = asyncio.Lock()

    async def start_for_user(self, user_id: int, session_string: str) -> UserbotInstance:
        async with self._lock:
            await self.stop_for_user(user_id, mark_inactive=False)
            inst = await start_userbot_for_session(user_id, session_string, self.db)
            self.instances[user_id] = inst
            self._tasks[user_id] = asyncio.create_task(self._run_instance(user_id, inst))
            return inst

    async def _run_instance(self, user_id: int, inst: UserbotInstance):
        try:
            await inst.run()
        except asyncio.CancelledError:
            pass
        except Exception as e:
            log.exception("Userbot instance crashed user_id=%s: %s", user_id, e)
        finally:
            # don't mark inactive automatically on crash; could be transient
            log.info("Userbot instance ended user_id=%s", user_id)

    async def stop_for_user(self, user_id: int, mark_inactive: bool = True) -> bool:
        inst = self.instances.pop(user_id, None)
        task = self._tasks.pop(user_id, None)
        stopped = False
        if task:
            task.cancel()
            try:
                await task
            except Exception:
                pass
        if inst:
            try:
                await inst.stop()
                stopped = True
            except Exception:
                pass
        if mark_inactive:
            self.db.set_session_active(user_id, False)
            self.db.set_self_active(user_id, False, None)
        return stopped

    async def load_active_sessions(self):
        sessions = self.db.list_active_sessions()
        log.info("Loading %s active sessions", len(sessions))
        for s in sessions:
            uid = s["user_id"]
            ss = s.get("session_string")
            if not ss:
                continue
            try:
                await self.start_for_user(uid, ss)
                log.info("Restored session for user_id=%s", uid)
            except Exception as e:
                log.exception("Failed to restore session user_id=%s: %s", uid, e)

    def is_running(self, user_id: int) -> bool:
        inst = self.instances.get(user_id)
        return bool(inst and inst.running)

    def running_count(self) -> int:
        return sum(1 for i in self.instances.values() if i.running)

    async def shutdown(self):
        for uid in list(self.instances.keys()):
            try:
                await self.stop_for_user(uid, mark_inactive=False)
            except Exception:
                pass
