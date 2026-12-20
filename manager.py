"""
Per-user selfbot instance (Telethon).
Runs on the user's own Telegram account using a saved StringSession.
"""
import asyncio
import logging
import math
import time
import json
import secrets
import os
import re
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.functions.account import UpdateProfileRequest, UpdateStatusRequest
from telethon.tl.functions.contacts import ResolveUsernameRequest
from telethon.tl.functions.messages import SendReactionRequest
from telethon.tl.functions.photos import UploadProfilePhotoRequest
from telethon.tl.functions.users import GetFullUserRequest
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
        self._panel_prompts = {}
        self._settings_changed = asyncio.Event()
        self._last_online_sent = 0.0
        self._last_diamond_minute = None
        self._forcejoin_warned = {}  # sender_id -> ts
        self._pvlock_warned = {}  # sender_id -> ts
        self._msg_cache = {}  # (chat_id, msg_id) -> dict
        self._msg_cache_order = []
        self._known_auth_hashes = None
        self._last_antilogin_check = None
        self._skip_save_edit_ids = set()  # msg ids edited by font handler etc.
        self._premium_emoji_skip_ids = set()  # msg ids already processed for premium emoji
        self._skip_outgoing_transform_ids = set()  # msg ids already transformed (font/premium)
        self._skip_save_delete_ids = set()  # msg ids deleted by bot itself (premium replace etc.)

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
                        if time.monotonic() - self._last_online_sent >= 50:
                            try:
                                await self.client(UpdateStatusRequest(offline=False))
                                self._last_online_sent = time.monotonic()
                            except Exception as e:
                                log.warning("always_online update failed for %s: %s", uid, e)
                    else:
                        self._last_online_sent = 0.0
                except Exception as e:
                    log.warning("always_online error for %s: %s", uid, e)

                # Time/clock on name
                try:
                    if self.db.is_on(uid, "name_clock"):
                        if self.db.is_on(uid, "name_clock_restore_pending"):
                            self.db.set_setting(uid, "name_clock_restore_pending", "off")
                        base = (self.db.get_setting(uid, "base_name", "") or None)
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
                        # A persisted request also works when the selfbot was offline
                        # when the panel switch was pressed. Retry on Telegram errors.
                        if self.db.is_on(uid, "name_clock_restore_pending"):
                            base = (self.db.get_setting(uid, "base_name", "") or "").strip()
                            if base:
                                font_key = self.db.get_setting(uid, "name_font", "off") or "off"
                                display = apply_font(base, font_key)
                                await self.client(UpdateProfileRequest(first_name=display[:64]))
                                self.db.set_setting(uid, "name_clock_restore_pending", "off")
                                log.info("name restored after clock disabled for %s", uid)
                            else:
                                log.warning("Cannot restore name clock for %s: base name missing", uid)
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

                # Antilogin check (every ~5 min)
                try:
                    if self.db.is_on(uid, "anti_login"):
                        now_min = int(time.time() // 300)
                        if self._last_antilogin_check != now_min:
                            self._last_antilogin_check = now_min
                            from telethon.tl.functions.account import GetAuthorizationsRequest
                            auths = await self.client(GetAuthorizationsRequest())
                            hashes = set()
                            for a in getattr(auths, 'authorizations', []) or []:
                                h = getattr(a, 'hash', None)
                                if h is not None:
                                    hashes.add(h)
                            if self._known_auth_hashes is None:
                                self._known_auth_hashes = hashes
                            else:
                                new_hashes = hashes - self._known_auth_hashes
                                if new_hashes:
                                    self._known_auth_hashes = hashes
                                    try:
                                        await self.client.send_message('me', '⚠️ آنتی‌لاگین: نشست جدیدی روی اکانت شما شناسایی شد!')
                                    except Exception:
                                        pass
                except Exception as e:
                    log.warning("antilogin check error for %s: %s", uid, e)

            except asyncio.CancelledError:
                return
            except Exception as e:
                log.warning("background loop error: %s", e)

            # Wake immediately on panel changes; still check time once per second.
            try:
                await asyncio.wait_for(self._settings_changed.wait(), timeout=1)
            except asyncio.TimeoutError:
                pass
            finally:
                self._settings_changed.clear()

    async def _get_bot_entity_cached(self):
        if getattr(self, "_bot_entity_cache", None) is not None:
            return self._bot_entity_cache
        bot_entity = None
        try:
            bot_entity = await self.client.get_entity(BOT_USERNAME)
        except Exception:
            pass
        if bot_entity is None:
            try:
                from telethon.tl.functions.contacts import ResolveUsernameRequest
                resolved = await self.client(ResolveUsernameRequest(BOT_USERNAME))
                if resolved and resolved.users:
                    bot_entity = resolved.users[0]
            except Exception:
                pass
        if bot_entity is None:
            bot_entity = BOT_USERNAME
        self._bot_entity_cache = bot_entity
        return bot_entity

    async def _send_premium_via_bot(self, event, text, entities, reply_to=None):
        ent_payload = []
        for eent in (entities or []):
            try:
                tname = type(eent).__name__
                if tname == 'MessageEntityCustomEmoji':
                    ent_payload.append({"type": "custom_emoji", "offset": int(eent.offset), "length": int(eent.length), "document_id": str(eent.document_id)})
                elif tname == 'MessageEntityBold':
                    ent_payload.append({"type": "bold", "offset": int(eent.offset), "length": int(eent.length)})
                elif tname == 'MessageEntityItalic':
                    ent_payload.append({"type": "italic", "offset": int(eent.offset), "length": int(eent.length)})
                elif tname == 'MessageEntityCode':
                    ent_payload.append({"type": "code", "offset": int(eent.offset), "length": int(eent.length)})
                else:
                    d = {"type": str(getattr(eent, 'type', tname)).lower().replace('messageentity',''), "offset": int(eent.offset), "length": int(eent.length)}
                    if hasattr(eent, 'document_id'):
                        d["document_id"] = str(eent.document_id)
                    if hasattr(eent, 'url') and getattr(eent, 'url'):
                        d["url"] = eent.url
                    ent_payload.append(d)
            except Exception:
                pass
        payload = {"text": text, "entities": ent_payload}
        try:
            self.db.set_setting(self.user_id, "premium_inline_payload", json.dumps(payload, ensure_ascii=False))
        except Exception:
            pass

        # Try inline bot method first (message appears via bot)
        try:
            bot_entity = await self._get_bot_entity_cached()
            nonce = str(int(time.time() * 1000))
            results = await self.client.inline_query(bot_entity, f"premoji:{self.user_id}:{nonce}")
            if results:
                # delete original then send via bot
                try:
                    self._skip_save_delete_ids.add(event.id)
                except Exception:
                    pass
                try:
                    await event.delete()
                except Exception:
                    pass
                try:
                    await results[0].click(event.chat_id, reply_to=reply_to, hide_via=False)
                    return
                except TypeError:
                    try:
                        await results[0].click(event.chat_id, reply_to=reply_to)
                        return
                    except TypeError:
                        await results[0].click(event.chat_id)
                        return
        except Exception as e:
            log.warning("premium emoji inline failed: %s", e)

        # Fallback: delete and resend directly
        try:
            self._skip_save_delete_ids.add(event.id)
        except Exception:
            pass
        try:
            await event.delete()
        except Exception:
            pass
        sent = await self.client.send_message(event.chat_id, text, formatting_entities=entities, reply_to=reply_to)
        try:
            if sent and getattr(sent, 'id', None):
                self._skip_outgoing_transform_ids.add(sent.id)
                if len(self._skip_outgoing_transform_ids) > 500:
                    self._skip_outgoing_transform_ids = set(list(self._skip_outgoing_transform_ids)[-200:])
        except Exception:
            pass

    def _register_handlers(self):
        c = self.client

        @c.on(events.NewMessage(outgoing=True))
        async def panel_prompt_reply(event):
            key = (event.chat_id, getattr(event, "reply_to_msg_id", None))
            field = self._panel_prompts.get(key)
            if not field:
                return
            text = (event.raw_text or "").strip()
            if text in ("لغو", "/cancel"):
                self._panel_prompts.pop(key, None)
                await event.edit("لغو شد.")
                return
            try:
                if not text or len(text) > (3000 if field in ("secretary_text", "spam_text") else 128):
                    raise ValueError("متن معتبر بفرست")
                if field in ("spam_count", "spam_delay"):
                    value = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫", "01234567890123456789."))
                    if field == "spam_count":
                        if not value.isascii() or not value.isdigit() or int(value) < 1:
                            raise ValueError("تعداد باید عدد صحیح مثبت باشد")
                        text = str(int(value))
                    else:
                        delay = float(value)
                        if not math.isfinite(delay) or delay < 0:
                            raise ValueError("فاصله باید عدد غیرمنفی باشد")
                        text = str(delay)
                if field in ("spam_target", "force_join_target") and any(c.isspace() for c in text):
                    raise ValueError("یک آیدی یا لینک بفرست")
                if field == "reaction_emoji":
                    text = text.split()[0]
                if field in ("base_name", "base_bio"):
                    limit = 64 if field == "base_name" else 70
                    if len(text) > limit:
                        raise ValueError("متن بیش از حد طولانی است")
                    self.db.set_setting(self.user_id, field, text)
                    font = self.db.get_setting(self.user_id, "name_font" if field == "base_name" else "bio_font", "off") or "off"
                    clock = self.db.is_on(self.user_id, "name_clock" if field == "base_name" else "bio_clock")
                    display = apply_font(text, font)
                    if clock:
                        clock_text = apply_font(iran_now().strftime("%H:%M"), font)
                        display = f"{display} | {clock_text}" if field == "base_name" else clock_text
                    await self.client(UpdateProfileRequest(**({"first_name": display[:64]} if field == "base_name" else {"about": display[:70]})))
                    self._settings_changed.set()
                else:
                    self.db.set_setting(self.user_id, field, text)
                self._panel_prompts.pop(key, None)
                await event.edit("✅ تنظیم ذخیره شد.")
            except Exception as exc:
                log.warning("Panel reply setting error for %s: %s", self.user_id, exc)
                try:
                    await event.respond("❌ مقدار معتبر نیست یا اعمال نشد؛ دوباره روی پیام تنظیم ریپلای کن.")
                except Exception:
                    pass

        @c.on(events.NewMessage(incoming=True))
        async def auto_seen_handler(event):
            try:
                uid = self.user_id
                # Determine chat type for seen
                is_private = bool(getattr(event, 'is_private', False))
                is_group = bool(getattr(event, 'is_group', False))
                is_channel = bool(getattr(event, 'is_channel', False) and not is_group)
                sender_id = getattr(event, 'sender_id', None) or getattr(event, 'chat_id', None)
                sender = None
                is_bot = False
                if is_private:
                    try:
                        sender = await event.get_sender()
                    except Exception:
                        sender = None
                    if sender:
                        is_bot = bool(getattr(sender, 'bot', False))
                        sender_id = getattr(sender, 'id', sender_id) or sender_id
                    # fallback for private chat
                    if sender_id is None:
                        sender_id = getattr(event, 'chat_id', None)

                # Cache private messages for delete/edit save (always cache PV text; media only when enabled)
                try:
                    if is_private:
                        key = (event.chat_id, event.id)
                        media_path = None
                        _media = getattr(event.message, 'media', None)
                        has_media = bool(_media) and type(_media).__name__ not in ('MessageMediaWebPage', 'MessageMediaEmpty')
                        if has_media and (self.db.is_on(uid, "save_media") or self.db.is_on(uid, "save_del")):
                            try:
                                size = getattr(getattr(event.message, 'file', None), 'size', None)
                                if size is not None and size > 25 * 1024 * 1024:
                                    media_path = None
                                else:
                                    os.makedirs('/tmp/king_media_cache', exist_ok=True)
                                    media_path = await event.download_media(file=f'/tmp/king_media_cache/{uid}_{event.chat_id}_{event.id}')
                                    if media_path and (not os.path.exists(media_path) or os.path.getsize(media_path) == 0):
                                        media_path = None
                            except Exception:
                                media_path = None
                        self._msg_cache[key] = {
                            "text": (event.raw_text or "")[:500],
                            "sender_id": sender_id,
                            "chat_id": event.chat_id,
                            "ts": time.time(),
                            "name": getattr(sender, 'first_name', '') or str(sender_id or ''),
                            "media_path": media_path,
                            "has_media": has_media,
                        }
                        self._msg_cache_order.append(key)
                        if len(self._msg_cache_order) > 800:
                            oldk = self._msg_cache_order.pop(0)
                            oldv = self._msg_cache.pop(oldk, None)
                            try:
                                if oldv and oldv.get('media_path') and os.path.exists(oldv['media_path']):
                                    os.remove(oldv['media_path'])
                            except Exception:
                                pass
                except Exception:
                    pass

                # Self-destruct / TTL media save
                try:
                    if is_private and sender_id and sender_id != uid and (self.db.is_on(uid, "save_media") or self.db.is_on(uid, "save_del")):
                        media = getattr(event.message, 'media', None)
                        ttl = getattr(media, 'ttl_seconds', None)
                        if ttl:
                            os.makedirs('/tmp/king_media_cache', exist_ok=True)
                            path = await event.download_media(file=f'/tmp/king_media_cache/ttl_{uid}_{event.chat_id}_{event.id}')
                            if path:
                                sname = getattr(sender, 'first_name', '') or str(sender_id)
                                import html as _html
                                safe_sname = _html.escape(str(sname))
                                sid = str(sender_id)
                                uid_link = f'<a href="tg://user?id={sid}">{_html.escape(sid)}</a>'
                                cap = f"🔒 <b>مدیای تایم‌دار ذخیره شد</b>\nاز: {safe_sname} ({uid_link})\nچت: {_html.escape(str(event.chat_id))}\nTTL: {_html.escape(str(ttl))}s"
                                try:
                                    await self.client.send_file('me', path, caption=cap, parse_mode='html')
                                except Exception:
                                    try:
                                        await self.client.send_message('me', cap, parse_mode='html', link_preview=False)
                                    except Exception:
                                        pass
                                try:
                                    os.remove(path)
                                except Exception:
                                    pass
                except Exception:
                    pass

                # Muted users in PV
                if is_private and sender_id and sender_id != uid:
                    try:
                        if self.db.list_has(uid, "muted", str(sender_id)):
                            try:
                                await event.client.delete_messages(event.chat_id, [event.id], revoke=False)
                            except Exception:
                                try:
                                    await event.delete()
                                except Exception:
                                    pass
                            return
                    except Exception:
                        pass

                # PV lock
                if is_private and sender_id and sender_id != uid:
                    try:
                        del_msg = self.db.is_on(uid, "pv_lock_delete")
                        del_chat = self.db.is_on(uid, "pv_lock_clear_chat")
                        # backward compat: old pv_lock_all acts as delete-message
                        if (not del_msg and not del_chat) and self.db.is_on(uid, "pv_lock_all"):
                            del_msg = True
                        if del_msg or del_chat:
                            if del_chat:
                                # delete the whole chat/dialog
                                try:
                                    await event.client.delete_dialog(event.chat_id, revoke=True)
                                except Exception:
                                    try:
                                        await event.client.delete_messages(event.chat_id, [event.id], revoke=False)
                                    except Exception:
                                        try:
                                            await event.delete()
                                        except Exception:
                                            pass
                                # don't send warning after deleting dialog (it would recreate chat)
                            else:
                                # delete only the incoming message
                                try:
                                    await event.client.delete_messages(event.chat_id, [event.id], revoke=False)
                                except Exception:
                                    try:
                                        await event.delete()
                                    except Exception:
                                        try:
                                            await event.client.delete_messages(event.chat_id, [event.id], revoke=True)
                                        except Exception:
                                            pass
                                # notify sender once (cooldown)
                                try:
                                    now_ts_v = time.time()
                                    last = self._pvlock_warned.get(sender_id, 0)
                                    if now_ts_v - last > 30:
                                        self._pvlock_warned[sender_id] = now_ts_v
                                        await event.respond("🔒 پیوی قفل است. پیام شما دریافت نشد.")
                                except Exception:
                                    pass
                            return
                    except Exception:
                        pass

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
                                await event.client.delete_messages(event.chat_id, [event.id], revoke=False)
                            except Exception:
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

                # Secretary: reply once to each incoming human private message.
                # The two panel modes share one text and never send duplicates.
                if is_private and not is_bot and sender_id and sender_id != uid and (self.db.is_on(uid, "auto_reply") or self.db.is_on(uid, "secretary")):
                    try:
                        reply_text = (self.db.get_setting(uid, "secretary_text", "فعلا در دسترس نیستم🙏") or "فعلا در دسترس نیستم🙏")
                        await event.reply(reply_text, parse_mode=None)
                    except Exception as exc:
                        log.warning("secretary reply failed for %s: %s", uid, exc)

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

                # Auto reaction (normal / big)
                auto_react = self.db.is_on(uid, "auto_reaction")
                auto_react_big = self.db.is_on(uid, "auto_reaction_big")
                if auto_react or auto_react_big:
                    emoji = (self.db.get_setting(uid, "reaction_emoji", "") or "").strip()
                    if emoji:
                        try:
                            await event.client(SendReactionRequest(
                                peer=event.chat_id,
                                msg_id=event.id,
                                reaction=[ReactionEmoji(emoticon=emoji)],
                                big=bool(auto_react_big and not auto_react),
                                add_to_recent=False
                            ))
                        except Exception as e:
                            log.debug("auto_reaction failed: %s", e)
            except Exception:
                pass

        @c.on(events.NewMessage(outgoing=True, pattern=r"^\.?پنل$"))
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
                panel_nonce = secrets.token_hex(6)
                results = await event.client.inline_query(bot_entity, f"panel:{panel_nonce}")
                if not results:
                    await event.edit(f"❌ پنل پیدا نشد. BOT_USERNAME={BOT_USERNAME} و inline mode بات رو چک کن.")
                    return
                # Register the chat before sending; Telethon may return None
                # for an otherwise successful inline send.
                try:
                    locations = json.loads(self.db.get_setting(self.user_id, "panel_message_locations", "[]"))
                    if not isinstance(locations, list):
                        locations = []
                    locations = locations[-99:] + [[int(event.chat_id), 0, panel_nonce]]
                    self.db.set_setting(self.user_id, "panel_message_locations", json.dumps(locations))
                except Exception:
                    log.exception("Could not register panel location for %s", self.user_id)
                    raise
                try:
                    panel_message = await results[0].click(event.chat_id, hide_via=True)
                except TypeError:
                    try:
                        panel_message = await results[0].click(event.chat_id)
                    except Exception:
                        panel_message = await results[0].click(event.chat_id, reply_to=event.reply_to_msg_id)
                if panel_message and getattr(panel_message, "id", None):
                    try:
                        locations = json.loads(self.db.get_setting(self.user_id, "panel_message_locations", "[]"))
                        for item in locations:
                            if isinstance(item, list) and len(item) == 3 and item[2] == panel_nonce:
                                item[1] = int(panel_message.id)
                        self.db.set_setting(self.user_id, "panel_message_locations", json.dumps(locations))
                    except Exception:
                        log.exception("Could not update panel message id for %s", self.user_id)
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

        @c.on(events.NewMessage(outgoing=True, pattern=r"^سکوت$"))
        async def mute_cmd(event):
            if not event.is_reply:
                await event.edit("❌ روی پیام طرف ریپلای کن و بزن سکوت.")
                return
            try:
                reply = await event.get_reply_message()
                sender = await reply.get_sender()
                if not sender:
                    await event.edit("❌ کاربر پیدا نشد.")
                    return
                sid = str(sender.id)
                name = getattr(sender, 'first_name', '') or sid
                self.db.list_add(self.user_id, "muted", sid, name)
                await event.edit(f"✅ {name} سکوت شد.")
            except Exception as e:
                await event.edit(f"❌ خطا: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^حذف سکوت$"))
        async def unmute_cmd(event):
            if not event.is_reply:
                await event.edit("❌ روی پیام طرف ریپلای کن و بزن حذف سکوت.")
                return
            try:
                reply = await event.get_reply_message()
                sender = await reply.get_sender()
                if not sender:
                    await event.edit("❌ کاربر پیدا نشد.")
                    return
                sid = str(sender.id)
                name = getattr(sender, 'first_name', '') or sid
                self.db.list_remove(self.user_id, "muted", sid)
                await event.edit(f"✅ {name} از سکوت خارج شد.")
            except Exception as e:
                await event.edit(f"❌ خطا: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^دشمن$"))
        async def enemy_add_cmd(event):
            if not event.is_reply:
                await event.edit("❌ روی پیام طرف ریپلای کن و بزن دشمن.")
                return
            try:
                reply = await event.get_reply_message()
                sender = await reply.get_sender()
                if not sender:
                    await event.edit("❌ کاربر پیدا نشد.")
                    return
                sid = str(sender.id)
                name = getattr(sender, 'first_name', '') or sid
                self.db.list_add(self.user_id, "enemies", sid, name)
                await event.edit(f"✅ {name} به لیست دشمن اضافه شد.")
            except Exception as e:
                await event.edit(f"❌ خطا: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^حذف دشمن$"))
        async def enemy_remove_cmd(event):
            if not event.is_reply:
                await event.edit("❌ روی پیام طرف ریپلای کن و بزن حذف دشمن.")
                return
            try:
                reply = await event.get_reply_message()
                sender = await reply.get_sender()
                if not sender:
                    await event.edit("❌ کاربر پیدا نشد.")
                    return
                sid = str(sender.id)
                name = getattr(sender, 'first_name', '') or sid
                self.db.list_remove(self.user_id, "enemies", sid)
                await event.edit(f"✅ {name} از لیست دشمن حذف شد.")
            except Exception as e:
                await event.edit(f"❌ خطا: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^لیست دشمن$"))
        async def enemy_list_cmd(event):
            items = self.db.list_all(self.user_id, "enemies")
            if not items:
                await event.edit("لیست دشمن خالیه.")
                return
            lines = ["👿 لیست دشمن:"]
            for it in items[:30]:
                lines.append(f"• {it.get('item_value','')} ({it.get('item_key')})")
            await event.edit("\n".join(lines))

        @c.on(events.NewMessage(outgoing=True, pattern=r"^دوست$"))
        async def friend_add_cmd(event):
            if not event.is_reply:
                await event.edit("❌ روی پیام طرف ریپلای کن و بزن دوست.")
                return
            try:
                reply = await event.get_reply_message()
                sender = await reply.get_sender()
                if not sender:
                    await event.edit("❌ کاربر پیدا نشد.")
                    return
                sid = str(sender.id)
                name = getattr(sender, 'first_name', '') or sid
                self.db.list_add(self.user_id, "friends", sid, name)
                await event.edit(f"✅ {name} به لیست دوست اضافه شد.")
            except Exception as e:
                await event.edit(f"❌ خطا: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^حذف دوست$"))
        async def friend_remove_cmd(event):
            if not event.is_reply:
                await event.edit("❌ روی پیام طرف ریپلای کن و بزن حذف دوست.")
                return
            try:
                reply = await event.get_reply_message()
                sender = await reply.get_sender()
                if not sender:
                    await event.edit("❌ کاربر پیدا نشد.")
                    return
                sid = str(sender.id)
                name = getattr(sender, 'first_name', '') or sid
                self.db.list_remove(self.user_id, "friends", sid)
                await event.edit(f"✅ {name} از لیست دوست حذف شد.")
            except Exception as e:
                await event.edit(f"❌ خطا: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^لیست دوست$"))
        async def friend_list_cmd(event):
            items = self.db.list_all(self.user_id, "friends")
            if not items:
                await event.edit("لیست دوست خالیه.")
                return
            lines = ["🤝 لیست دوست:"]
            for it in items[:30]:
                lines.append(f"• {it.get('item_value','')} ({it.get('item_key')})")
            await event.edit("\n".join(lines))

        @c.on(events.NewMessage(outgoing=True, pattern=r"^(قفل پیوی|قفل پیوی روشن|قفل پیوی خاموش|حذف پیام پیوی روشن|حذف پیام پیوی خاموش|حذف چت پیوی روشن|حذف چت پیوی خاموش|وضعیت قفل پیوی)$"))
        async def pv_lock_cmd(event):
            txt = (event.raw_text or "").strip()
            uid = self.user_id
            if txt == "وضعیت قفل پیوی":
                dm = self.db.is_on(uid, "pv_lock_delete")
                dc = self.db.is_on(uid, "pv_lock_clear_chat")
                await event.edit(f"🔒 وضعیت قفل پیوی:\nحذف پیام: {'روشن ✅' if dm else 'خاموش ❌'}\nپاک کردن چت: {'روشن ✅' if dc else 'خاموش ❌'}")
                return
            if txt == "حذف پیام پیوی روشن":
                self.db.set_setting(uid, "pv_lock_delete", "on")
                self.db.set_setting(uid, "pv_lock_all", "off")
                await event.edit("✅ حذف پیام پیوی روشن شد.")
                return
            if txt == "حذف پیام پیوی خاموش":
                self.db.set_setting(uid, "pv_lock_delete", "off")
                if not self.db.is_on(uid, "pv_lock_clear_chat"):
                    self.db.set_setting(uid, "pv_lock_all", "off")
                await event.edit("❌ حذف پیام پیوی خاموش شد.")
                return
            if txt == "حذف چت پیوی روشن":
                self.db.set_setting(uid, "pv_lock_clear_chat", "on")
                self.db.set_setting(uid, "pv_lock_all", "off")
                await event.edit("✅ پاک کردن چت پیوی روشن شد.")
                return
            if txt == "حذف چت پیوی خاموش":
                self.db.set_setting(uid, "pv_lock_clear_chat", "off")
                if not self.db.is_on(uid, "pv_lock_delete"):
                    self.db.set_setting(uid, "pv_lock_all", "off")
                await event.edit("❌ پاک کردن چت پیوی خاموش شد.")
                return
            if txt == "قفل پیوی روشن":
                self.db.set_setting(uid, "pv_lock_delete", "on")
                self.db.set_setting(uid, "pv_lock_all", "off")
                await event.edit("🔒 حذف پیام پیوی روشن شد.\nپیام‌های PV جدید حذف میشن و به فرستنده هشدار داده میشه.")
                return
            if txt == "قفل پیوی خاموش":
                self.db.set_setting(uid, "pv_lock_delete", "off")
                self.db.set_setting(uid, "pv_lock_clear_chat", "off")
                self.db.set_setting(uid, "pv_lock_all", "off")
                await event.edit("🔓 قفل پیوی خاموش شد (هر دو حالت).")
                return
            # toggle delete-message mode
            cur = self.db.is_on(uid, "pv_lock_delete")
            new_val = "off" if cur else "on"
            self.db.set_setting(uid, "pv_lock_delete", new_val)
            if new_val == "off" and not self.db.is_on(uid, "pv_lock_clear_chat"):
                self.db.set_setting(uid, "pv_lock_all", "off")
            await event.edit(("🔒 حذف پیام پیوی روشن شد." if new_val == "on" else "🔓 حذف پیام پیوی خاموش شد."))

        def _get_premium_emoji_map(self_uid):
            items = self.db.list_all(self_uid, "premium_emoji")
            mapping = {}
            for it in items:
                k = (it.get('item_key') or '').strip()
                v = (it.get('item_value') or '').strip()
                if k and v:
                    mapping[k] = v
            return mapping

        def _build_premium_entities(text, mapping):
            if not mapping or not text:
                return []
            try:
                from telethon.tl.types import MessageEntityCustomEmoji
            except Exception:
                return []
            entities = []
            for simple, doc_id in mapping.items():
                if not simple or not doc_id:
                    continue
                # try variants (with/without variation selector)
                variants = [simple]
                no_vs = simple.replace('\ufe0f', '')
                if no_vs != simple:
                    variants.append(no_vs)
                vs = simple + '\ufe0f' if '\ufe0f' not in simple else simple
                if vs != simple and vs not in variants:
                    variants.append(vs)
                # also try common heart/star cases by searching base char
                seen_variants = set()
                for variant in variants:
                    if not variant or variant in seen_variants:
                        continue
                    seen_variants.add(variant)
                    start = 0
                    while True:
                        idx = text.find(variant, start)
                        if idx == -1:
                            break
                        try:
                            utf16_offset = len(text[:idx].encode('utf-16-le')) // 2
                            utf16_len = len(variant.encode('utf-16-le')) // 2
                            entities.append(MessageEntityCustomEmoji(offset=utf16_offset, length=utf16_len, document_id=int(doc_id)))
                        except Exception:
                            pass
                        start = idx + len(variant)
            # remove overlaps (keep first)
            entities.sort(key=lambda e: (e.offset, -(e.length)))
            filtered = []
            last_end = -1
            for e in entities:
                if e.offset < last_end:
                    continue
                filtered.append(e)
                last_end = e.offset + e.length
            return filtered

        @c.on(events.NewMessage(outgoing=True, pattern=r"^\.تنظیم ایموجی پریمیوم\s+(.+)$"))
        async def set_premium_emoji_cmd(event):
            if event.chat_id != self.user_id:
                try:
                    await event.edit("❌ این دستور فقط در سیو مسیج کار می‌کنه.")
                except Exception:
                    pass
                return
            try:
                raw = event.raw_text or ""
                prefix = ".تنظیم ایموجی پریمیوم "
                custom = None
                for ent in (event.message.entities or []):
                    if type(ent).__name__ == 'MessageEntityCustomEmoji':
                        custom = ent
                        break
                if not custom:
                    await event.edit("❌ ایموجی پریمیوم پیدا نشد.\nمثال: .تنظیم ایموجی پریمیوم 🔥(ایموجی پریمیوم)")
                    return
                # remove premium emoji span from full text (utf-16 offsets)
                b = raw.encode('utf-16-le')
                off = custom.offset * 2
                ln = custom.length * 2
                simple_text = (b[:off] + b[off+ln:]).decode('utf-16-le', errors='ignore')
                if simple_text.startswith(prefix):
                    simple_text = simple_text[len(prefix):]
                simple_text = simple_text.strip()
                # Also remove any variation selector spaces
                simple_text = simple_text.replace('\ufe0f', '').strip() or simple_text.strip()
                if not simple_text:
                    await event.edit("❌ ایموجی ساده رو هم کنار ایموجی پریمیوم بفرست.\nمثال: .تنظیم ایموجی پریمیوم 🔥⭐")
                    return
                self.db.list_add(self.user_id, "premium_emoji", simple_text, str(custom.document_id))
                # auto-enable feature
                self.db.set_setting(self.user_id, "premium_emoji", "on")
                await event.edit(f"✅ تنظیم شد: {simple_text} → ایموجی پریمیوم\n(حالت ایموجی پریمیوم هم روشن شد)")
            except Exception as e:
                await event.edit(f"❌ خطا: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^\.حذف ایموجی پریمیوم\s+(.+)$"))
        async def del_premium_emoji_cmd(event):
            if event.chat_id != self.user_id:
                try:
                    await event.edit("❌ این دستور فقط در سیو مسیج کار می‌کنه.")
                except Exception:
                    pass
                return
            try:
                arg = (event.pattern_match.group(1) or '').strip()
                arg_norm = arg.replace('\ufe0f', '').strip() or arg
                # try exact and normalized
                self.db.list_remove(self.user_id, "premium_emoji", arg)
                self.db.list_remove(self.user_id, "premium_emoji", arg_norm)
                await event.edit(f"✅ حذف شد: {arg_norm}")
            except Exception as e:
                await event.edit(f"❌ خطا: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^\.لیست ایموجی پریمیوم$"))
        async def list_premium_emoji_cmd(event):
            if event.chat_id != self.user_id:
                try:
                    await event.edit("❌ این دستور فقط در سیو مسیج کار می‌کنه.")
                except Exception:
                    pass
                return
            items = self.db.list_all(self.user_id, "premium_emoji")
            if not items:
                await event.edit("لیست ایموجی پریمیوم خالیه.")
                return
            lines = ["⭐️ لیست ایموجی پریمیوم:"]
            for it in items[:50]:
                k = it.get('item_key', '')
                v = it.get('item_value', '')
                lines.append(f"• {k} → {v}")
            await event.edit("\n".join(lines))

        @c.on(events.NewMessage(outgoing=True))
        async def premium_emoji_apply_handler(event):
            try:
                uid = self.user_id
                if event.id in getattr(self, '_skip_outgoing_transform_ids', set()):
                    try:
                        self._skip_outgoing_transform_ids.discard(event.id)
                    except Exception:
                        pass
                    return
                txt = (event.raw_text or "")
                st = txt.strip()
                if not st:
                    return
                lower = st.lower()
                # skip commands
                if lower.startswith(('.', '/')) or lower.startswith('پاکسازی'):
                    return
                # skip known command texts
                if lower in ('id','راهنما','پنل','اطلاعات','وضعیت ساعت','بلاک','آن بلاک','آنبلاک','انلاک',
                             'سکوت','حذف سکوت','دشمن','حذف دشمن','لیست دشمن','دوست','حذف دوست','لیست دوست',
                             'کپی پروفایل','ریست پروفایل','قفل پیوی','قفل پیوی روشن','قفل پیوی خاموش','وضعیت قفل پیوی',
                             'حذف پیام پیوی روشن','حذف پیام پیوی خاموش','حذف چت پیوی روشن','حذف چت پیوی خاموش'):
                    return
                # if font handler is active, let font handler handle it
                font_key = self.db.get_setting(uid, "msg_font", "off") or "off"
                if font_key and font_key != "off" and self.db.is_on(uid, "msg_font_on"):
                    return
                if not self.db.is_on(uid, "premium_emoji"):
                    return
                mapping = _get_premium_emoji_map(uid)
                if not mapping:
                    return
                if not any(k in txt for k in mapping.keys()):
                    return
                entities = _build_premium_entities(txt, mapping)
                if not entities:
                    return
                reply_to = event.reply_to_msg_id if getattr(event.message, 'reply_to_msg_id', None) else None
                await self._send_premium_via_bot(event, txt, entities, reply_to=reply_to)
            except Exception:
                pass

        @c.on(events.NewMessage(outgoing=True, pattern=r"^پاکسازی(?:\s+(\d+))?$"))
        async def clear_history_cmd(event):
            try:
                m = event.pattern_match
                count = int(m.group(1)) if m and m.group(1) else None
                chat_id = event.chat_id

                if event.is_private:
                    # If count specified, delete last N of my messages
                    if count:
                        await event.edit(f"⏳ در حال پاکسازی {count} پیام...")
                        deleted = 0
                        async for msg in event.client.iter_messages(chat_id, from_user='me', limit=count):
                            try:
                                await msg.delete()
                                deleted += 1
                            except Exception:
                                pass
                        try:
                            await event.respond(f"✅ {deleted} پیام پاک شد.")
                        except Exception:
                            pass
                        return
                    # full clear in PV
                    try:
                        await event.edit("⏳ در حال پاکسازی...")
                    except Exception:
                        pass
                    try:
                        await event.client.delete_dialog(chat_id, revoke=True)
                        return
                    except Exception:
                        # fallback: delete my own messages
                        deleted = 0
                        async for msg in event.client.iter_messages(chat_id, from_user='me', limit=1000):
                            try:
                                await msg.delete()
                                deleted += 1
                            except Exception:
                                pass
                        try:
                            await event.respond(f"✅ پاکسازی انجام شد ({deleted} پیام).")
                        except Exception:
                            pass
                        return

                # Group/channel/supergroup: delete own messages
                limit = count or 100
                if limit > 1000:
                    limit = 1000
                try:
                    await event.edit(f"⏳ در حال پاکسازی {limit} پیام من...")
                except Exception:
                    pass
                deleted = 0
                async for msg in event.client.iter_messages(chat_id, from_user='me', limit=limit):
                    try:
                        await msg.delete()
                        deleted += 1
                    except Exception:
                        pass
                try:
                    await event.client.send_message(chat_id, f"✅ {deleted} پیام پاک شد.")
                except Exception:
                    pass
            except Exception as e:
                try:
                    await event.respond(f"❌ خطا در پاکسازی: {e}")
                except Exception:
                    pass

        @c.on(events.NewMessage(outgoing=True, pattern=r"^کپی پروفایل$"))
        async def copy_profile_cmd(event):
            if not event.is_reply:
                await event.edit("❌ روی پیام کاربر ریپلای کن و بزن کپی پروفایل.")
                return
            try:
                reply = await event.get_reply_message()
                sender = await reply.get_sender()
                if not sender:
                    await event.edit("❌ کاربر پیدا نشد.")
                    return
                full = await event.client(GetFullUserRequest(sender.id)) if False else None
            except Exception:
                full = None
            try:
                # save current profile for restore
                me = await event.client.get_me()
                me_full = None
                try:
                    from telethon.tl.functions.users import GetFullUserRequest
                    me_full = await event.client(GetFullUserRequest(me.id))
                except Exception:
                    pass
                old_name = getattr(me, 'first_name', '') or ''
                old_about = ''
                try:
                    old_about = getattr(me_full.full_user, 'about', '') or '' if me_full else ''
                except Exception:
                    old_about = ''
                self.db.set_setting(self.user_id, "backup_name", old_name)
                self.db.set_setting(self.user_id, "backup_bio", old_about)

                # copy target
                target_name = getattr(sender, 'first_name', '') or ''
                target_last = getattr(sender, 'last_name', '') or ''
                target_about = ''
                try:
                    from telethon.tl.functions.users import GetFullUserRequest
                    target_full = await event.client(GetFullUserRequest(sender.id))
                    target_about = getattr(target_full.full_user, 'about', '') or ''
                except Exception:
                    target_about = ''
                await event.client(UpdateProfileRequest(first_name=target_name[:64], last_name=target_last[:64], about=target_about[:70]))
                # also try copy photo
                try:
                    photos = await event.client.get_profile_photos(sender, limit=1)
                    if photos:
                        path = await event.client.download_media(photos[0])
                        if path:
                            await event.client(UploadProfilePhotoRequest(file=await event.client.upload_file(path)))
                            try:
                                os.remove(path)
                            except Exception:
                                pass
                except Exception:
                    pass
                await event.edit("✅ پروفایل کپی شد. (برای برگشت: ریست پروفایل)")
            except Exception as e:
                await event.edit(f"❌ خطا در کپی پروفایل: {e}")

        @c.on(events.NewMessage(outgoing=True, pattern=r"^ریست پروفایل$"))
        async def reset_profile_cmd(event):
            try:
                old_name = self.db.get_setting(self.user_id, "backup_name", "")
                old_about = self.db.get_setting(self.user_id, "backup_bio", "")
                if not old_name and not old_about:
                    await event.edit("❌ بکاپ پروفایلی پیدا نشد.")
                    return
                await event.client(UpdateProfileRequest(first_name=(old_name or "KING")[:64], about=old_about[:70]))
                await event.edit("✅ پروفایل به حالت قبلی برگشت.")
            except Exception as e:
                await event.edit(f"❌ خطا در ریست پروفایل: {e}")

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

        def _parse_int(s):
            if s is None:
                return None
            fa = '۰۱۲۳۴۵۶۷۸۹'
            ar = '٠١٢٣٤٥٦٧٨٩'
            out = []
            for ch in str(s):
                if ch in fa:
                    out.append(str(fa.index(ch)))
                elif ch in ar:
                    out.append(str(ar.index(ch)))
                else:
                    out.append(ch)
            try:
                return int(''.join(out))
            except Exception:
                return None

        @c.on(events.NewMessage(outgoing=True, pattern=r"^(?:\.?برداشت|cashout)$"))
        async def mines_cashout_text_cmd(event):
            try:
                uid = self.user_id
                raw = self.db.get_setting(uid, "mines_game", "")
                if not raw:
                    return
                try:
                    game = json.loads(raw)
                except Exception:
                    return
                if not game.get("active") or game.get("over"):
                    return
                revealed = [int(x) for x in game.get("revealed", [])]
                pot = float(game.get("pot", game.get("bet", 0)))
                pot_int = int(pot)
                if pot_int < 0:
                    pot_int = 0
                game["over"] = True
                game["active"] = False
                game["cashout"] = True
                game["pot"] = pot_int
                self.db.set_setting(uid, "mines_game", json.dumps(game, ensure_ascii=False))
                try:
                    self.db.add_diamonds(uid, pot_int, default_diamonds=100)
                except Exception:
                    pass
                try:
                    await event.edit(f"💰 برداشت شد!\n\nمبلغ برداشت: {pot_int} الماس\nتعداد خانه‌های درست: {len(revealed)}")
                except Exception:
                    pass
            except Exception:
                pass

        @c.on(events.NewMessage(outgoing=True, pattern=r"^\.دوز\s+([0-9۰-۹٠-٩]+)$"))
        async def ttt_game_cmd(event):
            try:
                m = re.match(r"^\.دوز\s+([0-9۰-۹٠-٩]+)$", (event.raw_text or "").strip())
                if not m:
                    return
                amount = _parse_int(m.group(1))
                if not amount or amount <= 0:
                    await event.edit("❌ مبلغ نامعتبره.")
                    return
                uid = self.user_id
                # check balance
                if uid not in ADMIN_IDS:
                    bal = self.db.get_diamonds(uid, 100)
                    if bal < amount:
                        await event.edit(f"❌ موجودی کافی نیست.\n💎 موجودی شما: {bal} الماس")
                        return
                    self.db.add_diamonds(uid, -amount, default_diamonds=100)

                import random
                game = {
                    "owner_id": uid,
                    "bet": amount,
                    "board": [""] * 9,
                    "turn": "X",
                    "player_x": uid,
                    "player_o": None,
                    "status": "waiting",
                    "winner": None,
                    "chat_id": event.chat_id,
                    "created_at": int(time.time()),
                }
                self.db.set_setting(uid, "ttt_game", json.dumps(game, ensure_ascii=False))

                bot_entity = await self._get_bot_entity_cached()
                results = await self.client.inline_query(bot_entity, f"ttt:{uid}")
                if not results:
                    # refund
                    if uid not in ADMIN_IDS:
                        self.db.add_diamonds(uid, amount, default_diamonds=100)
                    self.db.set_setting(uid, "ttt_game", "")
                    await event.edit("❌ نتیجه اینلاین پیدا نشد. مطمئن شو ربات inline فعاله.")
                    return
                try:
                    await event.delete()
                except Exception:
                    pass
                try:
                    await results[0].click(event.chat_id)
                except Exception:
                    # refund on failure
                    if uid not in ADMIN_IDS:
                        self.db.add_diamonds(uid, amount, default_diamonds=100)
                    self.db.set_setting(uid, "ttt_game", "")
                    try:
                        await self.client.send_message(event.chat_id, "❌ خطا در ساخت بازی دوز.")
                    except Exception:
                        pass
            except Exception as e:
                try:
                    await event.edit(f"❌ خطا در شروع دوز: {e}")
                except Exception:
                    pass

        @c.on(events.NewMessage(outgoing=True, pattern=r"^\.مین\s+([0-9۰-۹٠-٩]+)$"))
        async def mines_game_cmd(event):
            try:
                m = re.match(r"^\.مین\s+([0-9۰-۹٠-٩]+)$", (event.raw_text or "").strip())
                if not m:
                    return
                amount = _parse_int(m.group(1))
                if not amount or amount <= 0:
                    await event.edit("❌ مبلغ نامعتبره.")
                    return
                uid = self.user_id
                # check balance
                if uid not in ADMIN_IDS:
                    bal = self.db.get_diamonds(uid, 100)
                    if bal < amount:
                        await event.edit(f"❌ موجودی کافی نیست.\n💎 موجودی شما: {bal} الماس")
                        return
                    self.db.add_diamonds(uid, -amount, default_diamonds=100)

                import random, json as _json
                mine_index = random.randint(0, 8)
                game = {
                    "owner_id": uid,
                    "bet": amount,
                    "pot": amount,
                    "mine_index": mine_index,
                    "revealed": [],
                    "active": True,
                    "chat_id": event.chat_id,
                }
                self.db.set_setting(uid, "mines_game", _json.dumps(game, ensure_ascii=False))

                # open via inline bot
                bot_entity = await self._get_bot_entity_cached()
                results = await self.client.inline_query(bot_entity, f"mines:{uid}")
                if not results:
                    # refund
                    if uid not in ADMIN_IDS:
                        self.db.add_diamonds(uid, amount, default_diamonds=100)
                    await event.edit("❌ نتیجه اینلاین پیدا نشد. مطمئن شو ربات inline فعاله.")
                    return
                try:
                    await event.delete()
                except Exception:
                    pass
                try:
                    await results[0].click(event.chat_id)
                except TypeError:
                    await results[0].click(event.chat_id)
            except Exception as e:
                try:
                    await event.edit(f"❌ خطا در شروع بازی: {e}")
                except Exception:
                    pass

        @c.on(events.NewMessage(outgoing=True, pattern=r"^\.کم\s+([0-9۰-۹٠-٩]+)$"))
        async def deduct_diamonds_cmd(event):
            try:
                if not event.is_reply:
                    await event.edit("❌ روی پیام کاربر ریپلای کن و بزن: .کم 3000")
                    return
                m = re.match(r"^\.کم\s+([0-9۰-۹٠-٩]+)$", (event.raw_text or "").strip())
                if not m:
                    return
                amount = _parse_int(m.group(1))
                if not amount or amount <= 0:
                    await event.edit("❌ عدد نامعتبره.")
                    return
                reply = await event.get_reply_message()
                target = await reply.get_sender()
                if not target:
                    await event.edit("❌ کاربر پیدا نشد.")
                    return
                target_id = int(getattr(target, 'id', 0))
                if not target_id:
                    await event.edit("❌ آیدی نامعتبر.")
                    return
                new_bal = self.db.add_diamonds(target_id, -amount, default_diamonds=100)
                name = getattr(target, 'first_name', '') or str(target_id)
                await event.edit(f"✅ {amount} الماس از {name} کم شد.\n💎 موجودی فعلی: {new_bal} الماس")
            except Exception as e:
                try:
                    await event.edit(f"❌ خطا: {e}")
                except Exception:
                    pass

        @c.on(events.NewMessage(outgoing=True, pattern=r"^موجودی$"))
        async def my_balance_cmd(event):
            try:
                uid = self.user_id
                bal = self.db.get_diamonds(uid, 100)
                if uid in ADMIN_IDS:
                    await event.edit(f"💎 موجودی شما: {bal} الماس (ادمین)")
                    return
                await event.edit(f"💎 موجودی شما: {bal} الماس")
            except Exception:
                pass

        @c.on(events.NewMessage(outgoing=True, pattern=r"^موجودیش$"))
        async def target_balance_cmd(event):
            try:
                if not event.is_reply:
                    # show own balance as fallback
                    uid = self.user_id
                    bal = self.db.get_diamonds(uid, 100)
                    if uid in ADMIN_IDS:
                        await event.edit(f"💎 موجودی شما: {bal} الماس (ادمین)")
                        return
                    await event.edit(f"💎 موجودی شما: {bal} الماس")
                    return
                reply = await event.get_reply_message()
                target = await reply.get_sender()
                if not target:
                    await event.edit("❌ کاربر پیدا نشد.")
                    return
                target_id = int(getattr(target, 'id', 0))
                name = getattr(target, 'first_name', '') or str(target_id)
                bal = self.db.get_diamonds(target_id, 100)
                if target_id in ADMIN_IDS:
                    await event.edit(f"💎 موجودی {name}: {bal} الماس (ادمین)")
                    return
                await event.edit(f"💎 موجودی {name}: {bal} الماس")
            except Exception:
                pass

        @c.on(events.NewMessage(outgoing=True, pattern=r"^راهنما$"))
        async def help_cmd(event):
            await event.edit(
                "راهنمای KING\n\n"
                "پنل یا .پنل — باز کردن پنل\n"
                "اسم <نام> — تغییر اسم\n"
                "بیو <متن> — تغییر بیو\n"
                "حساب <عبارت> — ماشین حساب\n"
                "اطلاعات (ریپلای) — اطلاعات کاربر\n"
                "id — آیدی\n"
                "موجودی — موجودی شما\n"
                "موجودیش (ریپلای) — موجودی طرف\n"
                ".انتقال الماس <تعداد> (ریپلای) — انتقال الماس\n"
                ".کم <تعداد> (ریپلای) — کم کردن الماس طرف\n"
                ".مین <مبلغ> — بازی مین\n"
                ".دوز <مبلغ> — بازی دوز دونفره"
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
        async def cache_outgoing_for_save(event):
            try:
                uid = self.user_id
                if not event.is_private:
                    return
                key = (event.chat_id, event.id)
                media_path = None
                _media = getattr(event.message, 'media', None)
                has_media = bool(_media) and type(_media).__name__ not in ('MessageMediaWebPage', 'MessageMediaEmpty')
                if has_media and (self.db.is_on(uid, "save_media") or self.db.is_on(uid, "save_del")):
                    try:
                        size = getattr(getattr(event.message, 'file', None), 'size', None)
                        if size is not None and size > 25 * 1024 * 1024:
                            media_path = None
                        else:
                            os.makedirs('/tmp/king_media_cache', exist_ok=True)
                            media_path = await event.download_media(file=f'/tmp/king_media_cache/{uid}_{event.chat_id}_{event.id}')
                    except Exception:
                        media_path = None
                self._msg_cache[key] = {
                    "text": (event.raw_text or "")[:500],
                    "sender_id": uid,
                    "chat_id": event.chat_id,
                    "ts": time.time(),
                    "name": "من (خودم)",
                    "media_path": media_path,
                    "has_media": has_media,
                    "outgoing": True,
                }
                self._msg_cache_order.append(key)
                if len(self._msg_cache_order) > 800:
                    oldk = self._msg_cache_order.pop(0)
                    oldv = self._msg_cache.pop(oldk, None)
                    try:
                        if oldv and oldv.get('media_path') and os.path.exists(oldv['media_path']):
                            os.remove(oldv['media_path'])
                    except Exception:
                        pass
            except Exception:
                pass

        @c.on(events.MessageDeleted())
        async def on_message_deleted(event):
            try:
                uid = self.user_id
                save_del_on = self.db.is_on(uid, "save_del")
                save_media_on = self.db.is_on(uid, "save_media")
                if not save_del_on and not save_media_on:
                    return
                chat_id = event.chat_id
                # only private chats for now
                deleted_ids = list(getattr(event, 'deleted_ids', []) or [])
                if not deleted_ids:
                    return
                for mid in deleted_ids[:10]:
                    if mid in getattr(self, '_skip_save_delete_ids', set()):
                        try:
                            self._skip_save_delete_ids.discard(mid)
                        except Exception:
                            pass
                        continue
                    cached = None
                    if chat_id:
                        cached = self._msg_cache.get((chat_id, mid))
                    if not cached:
                        # fallback: search by message id
                        for k, v in list(self._msg_cache.items()):
                            if k[1] == mid:
                                cached = v
                                chat_id = chat_id or k[0]
                                break
                    if not cached:
                        continue
                    if not save_del_on and not (save_media_on and cached.get('has_media')):
                        continue
                    text = cached.get("text") or "(بدون متن)"
                    name = cached.get("name") or str(cached.get("sender_id") or "")
                    sender_id = cached.get("sender_id") or ""
                    has_media = cached.get("has_media")
                    media_note = "\nمدیا: دارد" if has_media else ""
                    direction = "ارسالی (خودم)" if cached.get("outgoing") else "دریافتی"
                    ts = cached.get("ts")
                    time_str = ""
                    if ts:
                        try:
                            from datetime import datetime, timezone, timedelta
                            time_str = datetime.fromtimestamp(ts, timezone(timedelta(hours=3, minutes=30))).strftime("%Y-%m-%d %H:%M:%S")
                        except Exception:
                            time_str = ""
                    import html as _html
                    safe_name = _html.escape(str(name))
                    safe_text = _html.escape(str(text))
                    sid = str(sender_id)
                    uid_link = f'<a href="tg://user?id={sid}">{_html.escape(sid)}</a>' if sid else "نامشخص"
                    chat_link = f'<a href="tg://user?id={chat_id}">{_html.escape(str(chat_id))}</a>' if chat_id else "نامشخص"
                    msg = (
                        "🗑 <b>پیام حذف شد</b>\n\n"
                        f"از: {safe_name} ({uid_link})\n"
                        f"نوع: {_html.escape(direction)}\n"
                        f"چت: {chat_link}{_html.escape(media_note)}\n"
                        + (f"زمان: {_html.escape(time_str)}\n" if time_str else "")
                        + f"\nمتن:\n{safe_text}"
                    )
                    plain = (
                        "🗑 پیام حذف شد\n\n"
                        f"از: {name} ({sender_id})\n"
                        f"نوع: {direction}\n"
                        f"چت: {chat_id}{media_note}\n"
                        + (f"زمان: {time_str}\n" if time_str else "")
                        + f"\nمتن:\n{text}"
                    )
                    try:
                        media_path = cached.get("media_path")
                        if media_path and os.path.exists(media_path):
                            sent = False
                            try:
                                await self.client.send_file('me', media_path, caption=msg[:1024], parse_mode='html')
                                sent = True
                            except Exception:
                                try:
                                    await self.client.send_file('me', media_path, caption=plain[:1024])
                                    sent = True
                                except Exception:
                                    try:
                                        await self.client.send_file('me', media_path)
                                        await self.client.send_message('me', msg, parse_mode='html', link_preview=False)
                                        sent = True
                                    except Exception:
                                        pass
                            try:
                                os.remove(media_path)
                            except Exception:
                                pass
                            if not sent:
                                try:
                                    await self.client.send_message('me', plain, link_preview=False)
                                except Exception:
                                    pass
                        else:
                            try:
                                await self.client.send_message('me', msg, parse_mode='html', link_preview=False)
                            except Exception:
                                await self.client.send_message('me', plain, link_preview=False)
                    except Exception:
                        try:
                            await self.client.send_message('me', plain, link_preview=False)
                        except Exception:
                            pass
            except Exception:
                pass

        @c.on(events.MessageEdited())
        async def on_message_edited(event):
            try:
                uid = self.user_id
                if not self.db.is_on(uid, "save_edit"):
                    return
                if not event.is_private:
                    return
                # skip font-handler / bot-programmatic edits
                if event.id in getattr(self, '_skip_save_edit_ids', set()):
                    try:
                        self._skip_save_edit_ids.discard(event.id)
                    except Exception:
                        pass
                    # update cache silently so next real edit has correct baseline
                    try:
                        old_cached = self._msg_cache.get((event.chat_id, event.id), {})
                        if old_cached:
                            old_cached["text"] = (event.raw_text or "")[:500]
                            old_cached["ts"] = time.time()
                            self._msg_cache[(event.chat_id, event.id)] = old_cached
                        else:
                            # keep baseline if we at least know sender
                            pass
                    except Exception:
                        pass
                    return
                is_out = bool(getattr(event, 'out', False))
                old = self._msg_cache.get((event.chat_id, event.id), {})
                old_text = old.get("text") or "(نامشخص)"
                # For outgoing edits: ignore bot/command edits, but allow real manual user edits.
                if is_out:
                    st_old = (old.get("text") or "").strip().lower()
                    if st_old.startswith(('.', '/')):
                        return
                    bot_cmds = {
                        'id','راهنما','پنل','اطلاعات','وضعیت ساعت','بلاک','آن بلاک','آنبلاک','انلاک',
                        'سکوت','حذف سکوت','پاکسازی','دشمن','حذف دشمن','لیست دشمن','دوست','حذف دوست','لیست دوست',
                        'کپی پروفایل','ریست پروفایل','قفل پیوی','قفل پیوی روشن','قفل پیوی خاموش','وضعیت قفل پیوی',
                        'حذف پیام پیوی روشن','حذف پیام پیوی خاموش','حذف چت پیوی روشن','حذف چت پیوی خاموش',
                        'موجودی','موجودیش'
                    }
                    if st_old in bot_cmds or st_old.startswith('پاکسازی') or any(st_old.startswith(p) for p in ('اسم ', 'بیو ', 'حساب ', 'انتقال الماس ')):
                        return
                    # if we don't have old cache, be conservative for outgoing (likely bot edit)
                    if not old.get("text"):
                        return
                sender = None
                try:
                    sender = await event.get_sender()
                except Exception:
                    sender = None
                if sender:
                    name = getattr(sender, 'first_name', '') or str(getattr(sender, 'id', ''))
                    sender_id = getattr(sender, 'id', '')
                else:
                    sender_id = getattr(event, 'sender_id', None) or getattr(event, 'chat_id', '')
                    name = "من (خودم)" if str(sender_id) == str(uid) else str(sender_id)
                new_text = (event.raw_text or "")[:500]
                # update cache (preserve media info)
                self._msg_cache[(event.chat_id, event.id)] = {
                    "text": new_text,
                    "sender_id": sender_id,
                    "chat_id": event.chat_id,
                    "ts": time.time(),
                    "name": name,
                    "media_path": old.get("media_path"),
                    "has_media": old.get("has_media") or bool(getattr(event.message, 'media', None)),
                }
                direction = "ارسالی (خودم)" if str(sender_id) == str(uid) else "دریافتی"
                time_str = ""
                try:
                    from datetime import datetime, timezone, timedelta
                    time_str = datetime.now(timezone(timedelta(hours=3, minutes=30))).strftime("%Y-%m-%d %H:%M:%S")
                except Exception:
                    time_str = ""
                import html as _html
                safe_name = _html.escape(str(name))
                safe_old = _html.escape(str(old_text))
                safe_new = _html.escape(str(new_text))
                sid = str(sender_id)
                uid_link = f'<a href="tg://user?id={sid}">{_html.escape(sid)}</a>' if sid else "نامشخص"
                chat_link = f'<a href="tg://user?id={event.chat_id}">{_html.escape(str(event.chat_id))}</a>'
                msg = (
                    "✏️ <b>پیام ادیت شد</b>\n\n"
                    f"از: {safe_name} ({uid_link})\n"
                    f"نوع: {_html.escape(direction)}\n"
                    f"چت: {chat_link}\n"
                    + (f"زمان: {_html.escape(time_str)}\n" if time_str else "")
                    + f"\nقبل:\n{safe_old}\n\nبعد:\n{safe_new}"
                )
                try:
                    await self.client.send_message('me', msg, parse_mode='html', link_preview=False)
                except Exception:
                    plain = (
                        "✏️ پیام ادیت شد\n\n"
                        f"از: {name} ({sender_id})\n"
                        f"نوع: {direction}\n"
                        f"چت: {event.chat_id}\n"
                        + (f"زمان: {time_str}\n" if time_str else "")
                        + f"\nقبل:\n{old_text}\n\nبعد:\n{new_text}"
                    )
                    try:
                        await self.client.send_message('me', plain, link_preview=False)
                    except Exception:
                        pass
            except Exception:
                pass

        @c.on(events.NewMessage(outgoing=True))
        async def msg_font_handler(event):
            try:
                uid = self.user_id
                if event.id in getattr(self, '_skip_outgoing_transform_ids', set()):
                    try:
                        self._skip_outgoing_transform_ids.discard(event.id)
                    except Exception:
                        pass
                    return
                font_key = self.db.get_setting(uid, "msg_font", "off") or "off"
                font_on = self.db.get_setting(uid, "msg_font_on", "off") == "on"
                if not font_on or not font_key or font_key == "off":
                    return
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
                if lower in ('id', 'راهنما', 'پنل', 'اطلاعات', 'وضعیت ساعت', 'بلاک', 'آن بلاک', 'آنبلاک', 'انلاک',
                             'سکوت', 'حذف سکوت', 'پاکسازی', 'دشمن', 'حذف دشمن', 'لیست دشمن', 'دوست', 'حذف دوست', 'لیست دوست',
                             'کپی پروفایل', 'ریست پروفایل',
                             'قفل پیوی', 'قفل پیوی روشن', 'قفل پیوی خاموش', 'وضعیت قفل پیوی',
                             'حذف پیام پیوی روشن', 'حذف پیام پیوی خاموش', 'حذف چت پیوی روشن', 'حذف چت پیوی خاموش',
                             'موجودی', 'موجودیش', 'برداشت', 'cashout'):
                    return
                if lower.startswith('پاکسازی'):
                    return
                if any(st.startswith(p) for p in ('اسم ', 'بیو ', 'حساب ', 'انتقال الماس ')):
                    return
                def _mark_skip_edit(mid):
                    try:
                        self._skip_save_edit_ids.add(mid)
                        if len(self._skip_save_edit_ids) > 500:
                            self._skip_save_edit_ids = set(list(self._skip_save_edit_ids)[-200:])
                    except Exception:
                        pass

                premium_map = _get_premium_emoji_map(uid)
                if not self.db.is_on(uid, "premium_emoji"):
                    premium_map = {}

                if font_key == "tg_bold":
                    # Bold: markdown bold works for both Persian and English in messages
                    final_text = f"**{st}**"
                    premium_entities_plain = _build_premium_entities(st, premium_map)
                    try:
                        if premium_entities_plain:
                            # can't mix parse_mode markdown with custom emoji entities reliably; send as plain bold via entities
                            try:
                                from telethon.tl.types import MessageEntityBold
                                bold_entity = MessageEntityBold(offset=0, length=len(st.encode('utf-16-le')) // 2)
                                reply_to = event.reply_to_msg_id if getattr(event.message, 'reply_to_msg_id', None) else None
                                await self._send_premium_via_bot(event, st, [bold_entity] + premium_entities_plain, reply_to=reply_to)
                            except Exception:
                                _mark_skip_edit(event.id)
                                await event.edit(final_text, parse_mode='md')
                        else:
                            _mark_skip_edit(event.id)
                            await event.edit(final_text, parse_mode='md')
                    except Exception:
                        # fallback: unicode sans-bold
                        from fonts import FONT_MAPS as _FM, _apply_persian_style as _aps
                        m = _FM.get('sans_bold', {})
                        styled = ''.join(m.get(ch, ch) for ch in st)
                        if any(_is_arabic(ch) for ch in st):
                            styled = _aps(styled, 'sans_bold')
                        if styled and styled != st:
                            try:
                                pents = _build_premium_entities(styled, premium_map)
                                if pents:
                                    reply_to = event.reply_to_msg_id if getattr(event.message, 'reply_to_msg_id', None) else None
                                    await self._send_premium_via_bot(event, styled, pents, reply_to=reply_to)
                                else:
                                    _mark_skip_edit(event.id)
                                    await event.edit(styled)
                            except Exception:
                                pass
                    return

                styled = apply_font(st, font_key)
                premium_entities = _build_premium_entities(styled, premium_map)
                if styled == st and not premium_entities:
                    return
                if premium_entities:
                    reply_to = event.reply_to_msg_id if getattr(event.message, 'reply_to_msg_id', None) else None
                    await self._send_premium_via_bot(event, styled, premium_entities, reply_to=reply_to)
                else:
                    _mark_skip_edit(event.id)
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
        self._repeated_send_tasks: Dict[int, asyncio.Task] = {}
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

    def start_repeated_send(self, user_id, target, text, count, bot, delay=2):
        inst = self.instances.get(user_id)
        if not inst or not inst.running or not inst.client:
            return False, "سلف فعال نیست."
        existing = self._repeated_send_tasks.get(user_id)
        if existing and not existing.done():
            return False, "یک ارسال در حال اجراست؛ اول لغوش کن."
        if not isinstance(count, int) or count < 1 or not math.isfinite(delay) or delay < 0:
            return False, "تعداد یا فاصله نامعتبر است."

        async def run():
            sent = 0
            reason = "✅ ارسال تمام شد"
            try:
                peer = int(target) if target.lstrip("-").isdigit() else target
                entity = await inst.client.get_input_entity(peer)
                while sent < count:
                    if not inst.running:
                        reason = "⏹ سلف متوقف شد"
                        break
                    await inst.client.send_message(entity, text, parse_mode=None)
                    sent += 1
                    if sent < count:
                        await asyncio.sleep(delay)
            except asyncio.CancelledError:
                reason = "⏹ ارسال لغو شد"
            except Exception as exc:
                log.warning("Repeated send failed for %s: %s", user_id, exc)
                reason = "❌ ارسال متوقف شد؛ مقصد یا محدودیت تلگرام را بررسی کن"
            finally:
                self._repeated_send_tasks.pop(user_id, None)
                try:
                    await bot.send_message(user_id, f"{reason}؛ {sent} از {count} پیام ارسال شد.")
                except Exception:
                    log.exception("Could not send repeated-send result to %s", user_id)
        task = asyncio.create_task(run())
        self._repeated_send_tasks[user_id] = task
        def cleanup(done):
            if self._repeated_send_tasks.get(user_id) is done:
                self._repeated_send_tasks.pop(user_id, None)
        task.add_done_callback(cleanup)
        return True, "ارسال شروع شد"

    def cancel_repeated_send(self, user_id):
        task = self._repeated_send_tasks.get(user_id)
        if not task or task.done():
            return False
        task.cancel()
        return True

    async def apply_profile_font(self, user_id: int, target: str) -> tuple[bool, str]:
        """Apply the selected font to the live profile, including an active clock."""
        inst = self.instances.get(user_id)
        if not inst or not inst.client or not inst.running:
            return False, "فونت ذخیره شد، اما سلف فعال نیست و اعمال نشد."
        try:
            if target == "name":
                base = (self.db.get_setting(user_id, "base_name", "") or "").strip()
                if not base:
                    me = await inst.client.get_me()
                    base = (getattr(me, "first_name", "") or "").strip()
                    if self.db.is_on(user_id, "name_clock"):
                        base = base.rsplit(" | ", 1)[0].strip()
                    if not base:
                        return False, "فونت ذخیره شد؛ ابتدا اسم پایه را تنظیم کن."
                    self.db.set_setting(user_id, "base_name", base)
                font = self.db.get_setting(user_id, "name_font", "off") or "off"
                display = apply_font(base, font)
                clock = self.db.is_on(user_id, "name_clock")
                if clock:
                    display += " | " + apply_font(iran_now().strftime("%H:%M"), font)
                await inst.client(UpdateProfileRequest(first_name=display[:64]))
                inst._last_name_applied = display if clock else None
            elif target == "bio":
                font = self.db.get_setting(user_id, "bio_font", "off") or "off"
                clock = self.db.is_on(user_id, "bio_clock")
                if clock:
                    display = apply_font(iran_now().strftime("%H:%M"), font)
                else:
                    base = self.db.get_setting(user_id, "base_bio", "") or ""
                    if not base:
                        full = await inst.client(GetFullUserRequest("me"))
                        base = getattr(full.full_user, "about", "") or ""
                        if not base:
                            return False, "فونت ذخیره شد؛ ابتدا بیو را تنظیم کن."
                        self.db.set_setting(user_id, "base_bio", base[:70])
                    display = apply_font(base, font)
                await inst.client(UpdateProfileRequest(about=display[:70]))
                inst._last_bio_applied = display if clock else None
            else:
                return False, "نوع فونت نامعتبر است."
            return True, "فونت روی پروفایل اعمال شد ✅"
        except Exception as exc:
            log.warning("Could not apply %s font for %s: %s", target, user_id, exc)
            return False, "فونت ذخیره شد، اما تلگرام تغییر پروفایل را نپذیرفت؛ دوباره تلاش کن."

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
