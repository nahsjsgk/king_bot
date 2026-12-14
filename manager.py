"""
Per-user selfbot instance (Telethon).
Runs on the user's own Telegram account using a saved StringSession.
"""
import asyncio
import logging
import time
import os
import re
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateProfileRequest, UpdateStatusRequest
from telethon.tl.functions.contacts import ResolveUsernameRequest
from telethon.tl.functions.messages import SendReactionRequest
from telethon.tl.types import ReactionEmoji

from config import API_ID, API_HASH, BOT_USERNAME, ADMIN_IDS, BOT_TOKEN
from db import Database
from fonts import apply_font, _is_arabic, _apply_persian_style, FONT_MAPS
import aiohttp

log = logging.getLogger("king.userbot")


async def _bot_api_send_message(chat_id: int, text: str) -> bool:
    token = (BOT_TOKEN or "").strip()
    if not token or token == "PUT_YOUR_BOT_TOKEN_HERE":
        return False
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = {"chat_id": chat_id, "text": text}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(url, json=payload, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                return resp.status == 200
    except Exception as e:
        log.warning("bot api sendMessage failed: %s", e)
        return False

IRAN_TZ = timezone(timedelta(hours=3, minutes=30))

def iran_now():
    return datetime.now(IRAN_TZ)

def format_iran_time():
    return iran_now().strftime("%H:%M")

def format_iran_clock():
    return iran_now().strftime("%H:%M:%S")

# Simple font maps for name styling
_FONT_MAP = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
    "𝓪𝓫𝓬𝓭𝓮𝓯𝓰𝓱𝓲𝓳𝓴𝓵𝓶𝓷𝓸𝓹𝓺𝓻𝓼𝓽𝓾𝓿𝔀𝔁𝔂𝔃𝓐𝓑𝓒𝓓𝓔𝓕𝓖𝓗𝓘𝓙𝓚𝓛𝓜𝓝𝓞𝓟𝓠𝓡𝓢𝓣𝓤𝓥𝓦𝓧𝓨𝓩0123456789"
)
_BOLD_MAP = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789",
    "𝗮𝗯𝗰𝗱𝗲𝗳𝗴𝗵𝗶𝗷𝗸𝗹𝗺𝗻𝗼𝗽𝗾𝗿𝘀𝘁𝘂𝘃𝘄𝘅𝘆𝘇𝗔𝗕𝗖𝗗𝗘𝗙𝗚𝗛𝗜𝗝𝗞𝗟𝗠𝗡𝗢𝗣𝗤𝗥𝗦𝗧𝗨𝗩𝗪𝗫𝗬𝗭𝟬𝟭𝟮𝟯𝟰𝟱𝟲𝟳𝟴𝟵"
)

def stylize_name(name: str, font: bool=False, bold: bool=False) -> str:
    if bold:
        return name.translate(_BOLD_MAP)
    if font:
        return name.translate(_FONT_MAP)
    return name


class UserbotInstance:
    def __init__(self, user_id: int, session_string: str, db: Database):
        self.user_id = user_id
        self.session_string = session_string
        self.db = db
        self.client: Optional[TelegramClient] = None
        self._task: Optional[asyncio.Task] = None
        self._bg_task: Optional[asyncio.Task] = None
        self.me = None
        self.running = False
        self._last_name_applied = None
        self._last_bio_applied = None
        self._last_diamond_minute = None
        self._forcejoin_warned = {}  # sender_id -> ts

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
        self._bg_task = asyncio.create_task(self._background_loop())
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
        if self._bg_task:
            self._bg_task.cancel()
            try:
                await self._bg_task
            except Exception:
                pass
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                pass

    async def _background_loop(self):
        """Apply enabled features periodically (Iran time)."""
        await asyncio.sleep(3)
        while self.running and self.client:
            try:
                uid = self.user_id
                now = iran_now()
                tstr = now.strftime("%H:%M")

                # Diamond billing: 1 diamond per minute while selfbot is running (admins unlimited)
                try:
                    if uid not in ADMIN_IDS:
                        if self._last_diamond_minute != tstr:
                            remaining = self.db.get_diamonds(uid, 100)
                            if remaining <= 0:
                                log.info("User %s has no diamonds; stopping selfbot", uid)
                                try:
                                    self.db.set_session_active(uid, False)
                                    self.db.set_self_active(uid, False, None)
                                except Exception:
                                    pass
                                try:
                                    await self.client.send_message('me', '⛔ موجودی الماس شما تمام شد و سلف متوقف شد.')
                                except Exception:
                                    pass
                                asyncio.create_task(self.client.disconnect())
                                return
                            self.db.deduct_diamond_minute(uid, 1, default_diamonds=100)
                            self._last_diamond_minute = tstr
                except Exception as e:
                    log.warning("diamond billing error for %s: %s", uid, e)

                # Auto online
                try:
                    if self.db.is_on(uid, "always_online"):
                        try:
                            await self.client(UpdateStatusRequest(offline=False))
                        except Exception:
                            pass
                except Exception as e:
                    log.warning("always_online error for %s: %s", uid, e)

                # Time/clock on name
                try:
                    if self.db.is_on(uid, "name_clock"):
                        base = (self.db.get_setting(uid, "base_name", "") or None)
                        if base:
                            # clean accidental duplicated time suffixes
                            cleaned = re.sub(r'(\s*[|•-]\s*\d{1,2}:\d{2}(:\d{2})?\s*)+$', '', base).strip()
                            if cleaned and cleaned != base:
                                base = cleaned
                                self.db.set_setting(uid, "base_name", base)
                        if not base:
                            current = getattr(self.me, 'first_name', None) or "KING"
                            base = re.sub(r'(\s*[|•-]\s*\d{1,2}:\d{2}(:\d{2})?\s*)+$', '', current).strip() or "KING"
                            self.db.set_setting(uid, "base_name", base)
                        font_key = self.db.get_setting(uid, "name_font", "off") or "off"
                        styled_base = apply_font(base, font_key)
                        styled_time = apply_font(tstr, font_key)
                        name = f"{styled_base} | {styled_time}"
                        if name != self._last_name_applied:
                            try:
                                await self.client(UpdateProfileRequest(first_name=name[:64]))
                                self._last_name_applied = name
                                log.info("name_clock updated for %s -> %s", uid, tstr)
                            except Exception as e:
                                log.warning("name_clock update failed: %s", e)
                    else:
                        # if clock turned off, reset so next enable reapplies cleanly
                        self._last_name_applied = None
                except Exception as e:
                    log.warning("name_clock block error for %s: %s", uid, e)

                # Time/clock on bio
                try:
                    if self.db.is_on(uid, "bio_clock"):
                        font_key = self.db.get_setting(uid, "bio_font", "off") or "off"
                        bio = apply_font(tstr, font_key)
                        if bio != self._last_bio_applied:
                            try:
                                await self.client(UpdateProfileRequest(about=bio[:70]))
                                self._last_bio_applied = bio
                                log.info("bio_clock updated for %s -> %s", uid, tstr)
                            except Exception as e:
                                log.warning("bio_clock update failed: %s", e)
                    else:
                        self._last_bio_applied = None
                except Exception as e:
                    log.warning("bio_clock block error for %s: %s", uid, e)

            except asyncio.CancelledError:
                return
            except Exception as e:
                log.warning("background loop error: %s", e)

            # Check every 1s. Equality checks prevent duplicate API calls.
            await asyncio.sleep(1)

    def _register_handlers(self):
        c = self.client

        @c.on(events.NewMessage(incoming=True))
        async def auto_seen_handler(event):
            try:
                uid = self.user_id
                # Determine chat type for seen
                is_private = event.is_private
                is_group = event.is_group
                is_channel = event.is_channel and not event.is_group
                sender = await event.get_sender() if is_private else None
                is_bot = bool(getattr(sender, 'bot', False)) if sender else False

                # Force join for PV
                if is_private and not is_bot and self.db.is_on(uid, "force_join"):
                    target = (self.db.get_setting(uid, "force_join_target", "") or "").strip()
                    sender_id = getattr(sender, 'id', None)
                    if target and sender_id and sender_id != uid:
                        joined = False
                        check_ok = False
                        try:
                            t = target.strip()
                            ent = await event.client.get_entity(t)
                            # primary check
                            try:
                                from telethon.tl.functions.channels import GetParticipantRequest
                                await event.client(GetParticipantRequest(ent, sender_id))
                                joined = True
                                check_ok = True
                            except Exception as e2:
                                en2 = type(e2).__name__.lower()
                                msg2 = str(e2).lower()
                                if 'usernotparticipant' in en2 or 'user not participant' in msg2 or 'not a participant' in msg2:
                                    joined = False
                                    check_ok = True
                                else:
                                    # fallback
                                    try:
                                        perms = await event.client.get_permissions(ent, sender_id)
                                        # If explicitly banned/left -> not joined
                                        if perms is None:
                                            joined = False
                                            check_ok = True
                                        elif getattr(perms, 'is_banned', False):
                                            joined = False
                                            check_ok = True
                                        elif getattr(perms, 'left', False):
                                            joined = False
                                            check_ok = True
                                        else:
                                            # for public channels, non-members may still get default perms
                                            # try participants count heuristic not possible; use joined=True only if participant exists
                                            participant = getattr(perms, 'participant', None)
                                            if participant is not None:
                                                joined = True
                                                check_ok = True
                                            else:
                                                # uncertain: treat as not joined to enforce (safer for owner's request)
                                                joined = False
                                                check_ok = True
                                    except Exception as e3:
                                        en3 = type(e3).__name__.lower()
                                        msg3 = str(e3).lower()
                                        if 'usernotparticipant' in en3 or 'not participant' in msg3:
                                            joined = False
                                            check_ok = True
                                        else:
                                            log.warning("force_join perm fallback failed for %s target=%s: %s", uid, target, e3)
                                            joined = True
                                            check_ok = False
                        except Exception as e:
                            en = type(e).__name__.lower()
                            msg = str(e).lower()
                            if 'usernotparticipant' in en or 'not participant' in msg:
                                joined = False
                                check_ok = True
                            else:
                                log.warning("force_join check error for %s target=%s: %s", uid, target, e)
                                joined = True
                                check_ok = False

                        if check_ok and not joined:
                            try:
                                await event.delete()
                            except Exception:
                                pass
                            now_ts_v = time.time()
                            last = self._forcejoin_warned.get(sender_id, 0)
                            if now_ts_v - last > 2:
                                self._forcejoin_warned[sender_id] = now_ts_v
                                try:
                                    await event.respond(f"⛔️ برای چت کردن اول باید عضو این کانال/گپ بشی:\n{target}\n\nبعد از عضویت دوباره پیام بده.")
                                except Exception as e:
                                    log.warning("force_join warn send failed: %s", e)
                            return

                do_seen = False
                if is_private and is_bot and self.db.is_on(uid, "seen_bot"):
                    do_seen = True
                elif is_private and not is_bot and self.db.is_on(uid, "seen_pv"):
                    do_seen = True
                elif is_group and self.db.is_on(uid, "seen_gr"):
                    do_seen = True
                elif is_channel and self.db.is_on(uid, "seen_ch"):
                    do_seen = True

                if do_seen:
                    try:
                        await event.client.send_read_acknowledge(event.chat_id, max_id=event.id)
                    except Exception:
                        pass

                # Typing mode
                if self.db.is_on(uid, "typing_action") and (is_private or is_group):
                    try:
                        async with event.client.action(event.chat_id, 'typing'):
                            await asyncio.sleep(1)
                    except Exception:
                        pass

                # Auto reaction
                if self.db.is_on(uid, "auto_reaction"):
                    emoji = (self.db.get_setting(uid, "reaction_emoji", "") or "").strip()
                    if emoji:
                        try:
                            await event.client(SendReactionRequest(
                                peer=event.chat_id,
                                msg_id=event.id,
                                reaction=[ReactionEmoji(emoticon=emoji)],
                                big=False,
                                add_to_recent=False
                            ))
                        except Exception as e:
                            log.debug("auto_reaction failed: %s", e)
            except Exception:
                pass

        @c.on(events.NewMessage(outgoing=True, pattern=r"^\.پنل$"))
        async def panel_cmd(event):
            try:
                bot_entity = None
                # resolve bot entity robustly
                try:
                    bot_entity = await event.client.get_entity(BOT_USERNAME)
                except Exception:
                    pass
                if bot_entity is None:
                    try:
                        resolved = await event.client(ResolveUsernameRequest(BOT_USERNAME))
                        if resolved and resolved.users:
                            bot_entity = resolved.users[0]
                    except Exception:
                        pass
                if bot_entity is None:
                    bot_entity = BOT_USERNAME
                results = await event.client.inline_query(bot_entity, "panel")
                if not results:
                    await event.edit(f"❌ پنل پیدا نشد. BOT_USERNAME={BOT_USERNAME} و inline mode بات رو چک کن.")
                    return
                try:
                    await results[0].click(event.chat_id, hide_via=True)
                except TypeError:
                    try:
                        await results[0].click(event.chat_id)
                    except Exception:
                        await results[0].click(event.chat_id, reply_to=event.reply_to_msg_id)
                try:
                    await event.delete()
                except Exception:
                    pass
            except Exception as e:
                try:
                    await event.edit(
                        f"❌ پنل اینلاین باز نشد: {e}\n\n"
                        f"➡️ مستقیم برو داخل ربات: @{BOT_USERNAME} و /panel رو بزن."
                    )
                except Exception:
                    pass

        @c.on(events.NewMessage(outgoing=True, pattern=r"^\.panel$"))
        async def panel_cmd_en(event):
            await panel_cmd(event)

        @c.on(events.NewMessage(outgoing=True, pattern=r"^اسم (.+)$"))
        async def set_name_cmd(event):
            name = event.pattern_match.group(1).strip()
            try:
                self.db.set_setting(self.user_id, "base_name", name[:64])
                font_key = self.db.get_setting(self.user_id, "name_font", "off") or "off"
                display = apply_font(name[:64], font_key)
                await event.client(UpdateProfileRequest(first_name=display[:64]))
                self._last_name_applied = None
                await event.edit(f"✅ اسم به «{display}» تغییر کرد.")
            except Exception as e:
                await event.edit(f"❌ خطا: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^بیو (.+)$"))
        async def set_bio_cmd(event):
            bio = event.pattern_match.group(1).strip()
            try:
                self.db.set_setting(self.user_id, "base_bio", bio[:70])
                font_key = self.db.get_setting(self.user_id, "bio_font", "off") or "off"
                display = apply_font(bio[:70], font_key)
                await event.client(UpdateProfileRequest(about=display[:70]))
                self._last_bio_applied = None
                await event.edit(f"✅ بیو آپدیت شد: {display}")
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

        @c.on(events.NewMessage(outgoing=True, pattern=r"^بلاک$"))
        async def block_cmd(event):
            if not event.is_reply:
                await event.edit("❌ روی پیام طرف ریپلای کن و بزن بلاک.")
                return
            try:
                reply = await event.get_reply_message()
                sender = await reply.get_sender()
                if not sender:
                    await event.edit("❌ کاربر پیدا نشد.")
                    return
                from telethon.tl.functions.contacts import BlockRequest
                await event.client(BlockRequest(id=sender))
                name = getattr(sender, 'first_name', '') or 'کاربر'
                await event.edit(f"✅ {name} بلاک شد.")
            except Exception as e:
                await event.edit(f"❌ خطا در بلاک: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^(آنبلاک|آن بلاک|انلاک)$"))
        async def unblock_cmd(event):
            if not event.is_reply:
                await event.edit("❌ روی پیام طرف ریپلای کن و بزن آنبلاک.")
                return
            try:
                reply = await event.get_reply_message()
                sender = await reply.get_sender()
                if not sender:
                    await event.edit("❌ کاربر پیدا نشد.")
                    return
                from telethon.tl.functions.contacts import UnblockRequest
                await event.client(UnblockRequest(id=sender))
                name = getattr(sender, 'first_name', '') or 'کاربر'
                await event.edit(f"✅ {name} آنبلاک شد.")
            except Exception as e:
                await event.edit(f"❌ خطا در آنبلاک: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^id$"))
        async def id_cmd(event):
            if event.is_reply:
                reply = await event.get_reply_message()
                sender = await reply.get_sender()
                await event.edit(f"🆔 `{sender.id}`")
            else:
                await event.edit(f"🆔 `{event.chat_id}`")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^وضعیت ساعت$"))
        async def clock_status_cmd(event):
            uid = self.user_id
            now = iran_now()
            tstr = now.strftime("%H:%M")
            nc = self.db.is_on(uid, "name_clock")
            bc = self.db.is_on(uid, "bio_clock")
            base_name = self.db.get_setting(uid, "base_name", "") or "(خالی)"
            base_bio = self.db.get_setting(uid, "base_bio", "") or "(خالی)"
            name_font = self.db.get_setting(uid, "name_font", "off") or "off"
            lines = [
                "⏰ وضعیت ساعت",
                f"زمان ایران: {tstr}",
                f"ساعت اسم: {'روشن' if nc else 'خاموش'}",
                f"ساعت بیو: {'روشن' if bc else 'خاموش'}",
                f"اسم پایه: {base_name}",
                f"بیو پایه: {base_bio}",
                f"فونت اسم: {name_font}",
                f"سلف فعال: {self.running}",
            ]
            # try force apply
            if nc:
                try:
                    font_key = self.db.get_setting(uid, "name_font", "off") or "off"
                    styled_base = apply_font(base_name if base_name != "(خالی)" else "KING", font_key)
                    styled_time = apply_font(tstr, font_key)
                    name = f"{styled_base} | {styled_time}"
                    await event.client(UpdateProfileRequest(first_name=name[:64]))
                    self._last_name_applied = name
                    lines.append(f"✅ اسم آپدیت شد: {name[:40]}")
                except Exception as e:
                    lines.append(f"❌ خطا اسم: {e}")
            if bc:
                try:
                    font_key = self.db.get_setting(uid, "bio_font", "off") or "off"
                    styled_bio = apply_font(tstr, font_key)
                    await event.client(UpdateProfileRequest(about=styled_bio[:70]))
                    self._last_bio_applied = styled_bio
                    lines.append(f"✅ بیو آپدیت شد: {styled_bio}")
                except Exception as e:
                    lines.append(f"❌ خطا بیو: {e}")
            if not nc and not bc:
                lines.append("ℹ️ هیچکدوم روشن نیست. از پنل روشنشون کن.")
            await event.edit("\n".join(lines))

        @c.on(events.NewMessage(outgoing=True, pattern=r"^راهنما$"))
        async def help_cmd(event):
            await event.edit(
                "راهنمای KING\n\n"
                ".پنل — باز کردن پنل\n"
                "اسم <نام> — تغییر اسم\n"
                "بیو <متن> — تغییر بیو\n"
                "حساب <عبارت> — ماشین حساب\n"
                "اطلاعات (ریپلای) — اطلاعات کاربر\n"
                "id — آیدی\n"
                ".انتقال الماس <تعداد> (ریپلای) — انتقال الماس"
            )

        @c.on(events.NewMessage(outgoing=True, pattern=r"^\.انتقال\s+الماس\s+(\d+)$"))
        async def transfer_diamonds_cmd(event):
            try:
                if not event.is_reply:
                    await event.edit("❌ این دستور رو باید روی پیام طرف ریپلای کنید.")
                    return
                m = re.match(r"^\.انتقال\s+الماس\s+(\d+)$", (event.raw_text or "").strip())
                if not m:
                    return
                amount = int(m.group(1))
                if amount <= 0:
                    await event.edit("❌ تعداد الماس باید بیشتر از 0 باشد.")
                    return

                reply = await event.get_reply_message()
                target = await reply.get_sender()
                if not target:
                    await event.edit("❌ کاربر مقصد پیدا نشد.")
                    return
                target_id = int(getattr(target, "id", 0))
                if not target_id:
                    await event.edit("❌ آیدی مقصد نامعتبر است.")
                    return

                uid = self.user_id
                # prevent self-transfer
                if target_id == uid:
                    await event.edit("❌ نمی‌تونی به خودت الماس منتقل کنی.")
                    return

                # check balance (admin unlimited)
                if uid not in ADMIN_IDS:
                    bal = self.db.get_diamonds(uid, 100)
                    if bal < amount:
                        await event.edit(f"❌ موجودی کافی نیست.\nموجودی شما: {bal} الماس")
                        return
                    self.db.add_diamonds(uid, -amount, default_diamonds=100)

                new_target_bal = self.db.add_diamonds(target_id, amount, default_diamonds=100)

                sender_name = ""
                try:
                    me = self.me or await event.client.get_me()
                    sender_name = (getattr(me, "first_name", "") or "").strip()
                except Exception:
                    sender_name = ""
                sender_display = f"{sender_name} ({uid})".strip()

                # message in current chat
                chat_msg = (
                    f"✅ {amount} الماس به کاربر {target_id} منتقل شد.\n"
                    f"توسط: {sender_display}"
                )
                await event.edit(chat_msg)

                # notify target in bot PM
                bot_msg = (
                    f"💎 {amount} الماس به حساب شما اضافه شد.\n"
                    f"توسط: {sender_display}\n"
                    f"آیدی شما: {target_id}\n"
                    f"موجودی جدید: {new_target_bal} الماس"
                )
                sent = await _bot_api_send_message(target_id, bot_msg)
                if not sent:
                    # fallback: try to notify in chat reply context already done
                    pass
            except Exception as e:
                log.warning("transfer_diamonds_cmd failed: %s", e)
                try:
                    await event.edit("❌ خطا در انتقال الماس.")
                except Exception:
                    pass


        @c.on(events.NewMessage(outgoing=True))
        async def msg_font_handler(event):
            try:
                uid = self.user_id
                font_key = self.db.get_setting(uid, "msg_font", "off") or "off"
                font_on = self.db.get_setting(uid, "msg_font_on", "off") == "on"
                # active if a font is selected AND (toggle is on OR toggle was never explicitly set but font was picked)
                if not font_key or font_key == "off":
                    return
                if not font_on:
                    # auto-heal: if a font is selected but toggle is off, treat as on
                    # (user selected a font from panel)
                    self.db.set_setting(uid, "msg_font_on", "on")
                    font_on = True
                text = event.raw_text or event.text or ""
                if not text:
                    return
                st = text.strip()
                if not st:
                    return
                lower = st.lower()
                # skip commands
                if lower.startswith(('.', '/')):
                    return
                if lower in ('id', 'راهنما', 'پنل', 'اطلاعات', 'وضعیت ساعت', 'بلاک', 'آن بلاک', 'آنبلاک', 'انلاک'):
                    return
                if any(st.startswith(p) for p in ('اسم ', 'بیو ', 'حساب ', 'انتقال الماس ')):
                    return
                if font_key == "tg_bold":
                    # Bold: markdown bold works for both Persian and English in messages
                    try:
                        await event.edit(f"**{st}**", parse_mode='md')
                    except Exception:
                        # fallback: unicode sans-bold
                        from fonts import FONT_MAPS as _FM, _apply_persian_style as _aps
                        m = _FM.get('sans_bold', {})
                        styled = ''.join(m.get(ch, ch) for ch in st)
                        if any(_is_arabic(ch) for ch in st):
                            styled = _aps(styled, 'sans_bold')
                        if styled and styled != st:
                            try:
                                await event.edit(styled)
                            except Exception:
                                pass
                    return

                styled = apply_font(st, font_key)
                if styled == st:
                    return
                await event.edit(styled)
            except Exception as e:
                log.debug("msg_font_handler error: %s", e)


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
            # balance check (admins unlimited)
            if user_id not in ADMIN_IDS:
                diamonds = self.db.get_diamonds(user_id, 100)
                if diamonds <= 0:
                    raise RuntimeError("❌ موجودی الماس شما کافی نیست. برای روشن بودن سلف حداقل 1 الماس لازم است.")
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
            # cleanup if this is still the current instance
            try:
                if self.instances.get(user_id) is inst:
                    self.instances.pop(user_id, None)
                    self._tasks.pop(user_id, None)
            except Exception:
                pass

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
            # skip users with no diamonds (admins exempt)
            if uid not in ADMIN_IDS:
                try:
                    diamonds = self.db.get_diamonds(uid, 100)
                    if diamonds <= 0:
                        log.info("Skipping restore for user_id=%s (no diamonds)", uid)
                        continue
                except Exception:
                    pass
            try:
                await self.start_for_user(uid, ss)
                log.info("Restored session for user_id=%s", uid)
            except Exception as e:
                log.exception("Failed to restore session user_id=%s: %s", uid, e)

    def get_instance(self, user_id: int):
        return self.instances.get(user_id)

    async def apply_name(self, user_id: int, name: str) -> tuple[bool, str]:
        """Set profile name now (and store as base_name). Returns (ok, message)."""
        name = (name or "").strip()
        if not name:
            return False, "اسم خالیه."
        self.db.set_setting(user_id, "base_name", name[:64])
        inst = self.instances.get(user_id)
        if not inst or not inst.client or not inst.running:
            return True, "اسم ذخیره شد. وقتی سلف روشن باشه اعمال میشه."
        # apply with font if configured (and not clock mode overriding later)
        font_key = self.db.get_setting(user_id, "name_font", "off") or "off"
        display = apply_font(name[:64], font_key)
        try:
            await inst.client(UpdateProfileRequest(first_name=display[:64]))
            inst._last_name_applied = None  # allow clock loop to manage next tick
            return True, f"اسم تنظیم شد: {display[:64]}"
        except Exception as e:
            return False, f"ذخیره شد ولی اعمال نشد: {e}"

    async def apply_bio(self, user_id: int, bio: str) -> tuple[bool, str]:
        """Set profile bio now (and store as base_bio). Returns (ok, message)."""
        bio = (bio or "").strip()
        if not bio:
            return False, "بیو خالیه."
        self.db.set_setting(user_id, "base_bio", bio[:70])
        inst = self.instances.get(user_id)
        if not inst or not inst.client or not inst.running:
            return True, "بیو ذخیره شد. وقتی سلف روشن باشه اعمال میشه."
        font_key = self.db.get_setting(user_id, "bio_font", "off") or "off"
        display = apply_font(bio[:70], font_key)
        try:
            await inst.client(UpdateProfileRequest(about=display[:70]))
            inst._last_bio_applied = None
            return True, f"بیو تنظیم شد: {display[:70]}"
        except Exception as e:
            return False, f"ذخیره شد ولی اعمال نشد: {e}"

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
