import asyncio
import base64
import struct
import logging
import math
import time
import json
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, List, Tuple, Set

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import CommandStart, Command
from aiogram.types import (
    Message, CallbackQuery,
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton, ReplyKeyboardRemove
)
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.fsm.storage.base import StorageKey
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest
from aiogram.utils.keyboard import InlineKeyboardBuilder
import html


def _btn(text, callback_data, style=None):
    try:
        if style:
            return InlineKeyboardButton(text=text, callback_data=callback_data, style=style)
    except Exception:
        pass
    return InlineKeyboardButton(text=text, callback_data=callback_data)

from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.errors import SessionPasswordNeededError, PhoneCodeInvalidError, PhoneNumberInvalidError, FloodWaitError, PasswordHashInvalidError

from config import BOT_TOKEN, BOT_USERNAME, ADMIN_IDS, BRAND_NAME, CHANNEL_SOON_TEXT, CHANNEL_URL, CHANNEL_TITLE, API_ID, API_HASH, PANEL_TITLE, PANEL_IMAGE_URL, PANEL_IMAGE_PATH
from db import Database, now_ts
from fonts import FONT_LIST, apply_font, font_preview, FONT_LABELS

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("king")

class _LazyDB:
    _inst = None
    def _db(self):
        if self._inst is None:
            self._inst = Database()
        return self._inst
    def __getattr__(self, name):
        return getattr(self._db(), name)

db = _LazyDB()
router = Router()

# Multi-user selfbot manager (set by main.py)
manager = None

# Pending login states: {telegram_user_id: {"client": TelegramClient, "phone": str, "phone_code_hash": str}}
pending_logins = {}
# Simple pending input flags (more reliable than FSM for inline callbacks)
pending_name_input: set = set()
pending_bio_input: set = set()
pending_forcejoin_input: set = set()


# ---------- main menu (KING) ----------
def main_menu(self_expiry_text: str = "—") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=" مدیریت سلف", callback_data="self_panel", style="success")
    kb.button(text=f"انقضا: {self_expiry_text}", callback_data="noop", style="primary")
    kb.button(text="💎 موجودی", callback_data="balance", style="success")
    kb.button(text="زیرمجموعه", callback_data="invite", style="primary")
    kb.button(text=" سلف بات چیست؟", callback_data="self_what_is_main", style="primary")
    kb.button(text=" حساب کاربری", callback_data="account", style="primary")

    # Channel: soon or real link
    if CHANNEL_URL:
        kb.button(text=f" {CHANNEL_TITLE}", url=CHANNEL_URL)
    else:
        kb.button(text=f" {CHANNEL_TITLE} (بزودی)", callback_data="channel_soon", style="danger")

    # layout: 1,1,1,2,1,1
    kb.adjust(1, 1, 1, 2, 1, 1)
    return kb.as_markup()


# ---------- self panel ----------
def self_panel_inactive() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="فعالسازی سلف", callback_data="self_activate_new", style="success")
    kb.button(text="بازگشت", callback_data="back", style="danger")
    kb.adjust(1)
    return kb.as_markup()


def self_panel_active() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="وضعیت سلف", callback_data="self_status", style="primary")
    kb.button(text="حذف / قطع سلف", callback_data="self_deactivate", style="danger")
    kb.button(text="بازگشت", callback_data="back")
    kb.adjust(1)
    return kb.as_markup()


def self_activate_confirm() -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="ارسال شماره", callback_data="self_send_phone", style="success")
    kb.button(text="بازگشت", callback_data="self_panel", style="danger")
    kb.adjust(1)
    return kb.as_markup()


# ---------- account ----------
def account_kb(name: str, user_id: int, referrals: int) -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text=name, callback_data="noop")
    kb.button(text="نام اکانت", callback_data="noop")
    kb.button(text=str(user_id), callback_data="noop")
    kb.button(text="آیدی عددی", callback_data="noop")
    kb.button(text=str(referrals), callback_data="noop")
    kb.button(text="تعداد رفرال", callback_data="noop")
    kb.button(text="بازگشت", callback_data="account_back", style="danger")
    kb.adjust(2, 2, 2, 1)
    return kb.as_markup()


# ---------- misc ----------
def back_only(data: str = "back") -> InlineKeyboardMarkup:
    kb = InlineKeyboardBuilder()
    kb.button(text="بازگشت", callback_data=data)
    kb.adjust(1)
    return kb.as_markup()


# ---------- FSM ----------
class SelfActivate(StatesGroup):
    waiting_phone = State()
    waiting_code = State()
    waiting_password = State()


class SpamSetup(StatesGroup):
    waiting_value = State()


class SecretarySetup(StatesGroup):
    waiting_text = State()


class ReactionSetup(StatesGroup):
    waiting_emoji = State()


class NameSetup(StatesGroup):
    waiting_name = State()


class BioSetup(StatesGroup):
    waiting_bio = State()


class ForceJoinSetup(StatesGroup):
    waiting_target = State()


# ---------- helpers ----------
def fmt_expiry(ts: Optional[int]) -> str:
    if not ts:
        return "—"
    dt = datetime.fromtimestamp(ts, tz=timezone.utc) + timedelta(hours=3, minutes=30)
    return dt.strftime("%Y/%m/%d %H:%M")


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def main_menu_for(user_id: int) -> InlineKeyboardMarkup:
    u = db.get_user(user_id)
    exp = None
    if u and u.get("self_active") and u.get("self_expiry"):
        if u["self_expiry"] > now_ts():
            exp = fmt_expiry(u["self_expiry"])
    return main_menu(exp or "—")


async def safe_edit(message: Message, text: str, reply_markup=None, parse_mode=ParseMode.HTML):
    try:
        await message.edit_text(text, reply_markup=reply_markup, parse_mode=parse_mode)
    except TelegramBadRequest as e:
        msg = str(e).lower()
        if "message is not modified" in msg:
            try:
                await message.edit_reply_markup(reply_markup=reply_markup)
            except Exception:
                pass
        else:
            try:
                await message.answer(text, reply_markup=reply_markup, parse_mode=parse_mode)
            except Exception:
                pass


async def show_main_menu_target(message: Message, user_id: int, edit: bool = False):
    text = f"به ربات <b>{html.escape(BRAND_NAME)}</b> خوش اومدی 👇"
    markup = main_menu_for(user_id)
    if edit:
        await safe_edit(message, text, reply_markup=markup)
    else:
        await message.answer(text, reply_markup=markup)


# ---------- /start ----------
@router.message(F.text.in_({".پنل", ".panel", "پنل"}))
async def open_panel_text(message: Message):
    db.upsert_user(message.from_user.id, message.from_user.first_name, message.from_user.username)
    msg_key = f"private:{message.from_user.id}"
    expanded_state.setdefault(msg_key, set())
    text, markup = build_main_panel(message.from_user.id, msg_key)
    await message.answer(text, reply_markup=markup)

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()

    args = (message.text or "").split(maxsplit=1)
    referrer_id = None
    snoop_owner_id = None
    if len(args) > 1:
        payload = args[1].strip()
        if payload.startswith("snoop_"):
            raw = payload[len("snoop_"):]
            if raw.isdigit():
                snoop_owner_id = int(raw)
        elif payload.startswith("ref_"):
            raw = payload[4:]
            if raw.isdigit():
                referrer_id = int(raw)
        elif payload.isdigit():
            referrer_id = int(payload)

    user = message.from_user
    existed = db.get_user(user.id) is not None
    db.ensure_user(user.id, name=user.full_name or "", username=user.username or "", referrer_id=referrer_id)

    # snoop link visit
    if snoop_owner_id and snoop_owner_id != user.id:
        try:
            uname = f"@{user.username}" if user.username else "(بدون یوزرنیم)"
            ts = datetime.now(timezone(timedelta(hours=3, minutes=30))).strftime("%Y/%m/%d %H:%M")
            label = f"{user.full_name or '—'} | {uname} | ID: {user.id} | {ts}"
            db.list_add(snoop_owner_id, "snoops", str(user.id), label)
            await message.bot.send_message(
                snoop_owner_id,
                f"🕵️ یه نفر وارد لینک فضولی شما شد!\n\n"
                f"نام: {html.escape(user.full_name or '—')}\n"
                f"یوزرنیم: {html.escape(uname)}\n"
                f"آیدی: <code>{user.id}</code>\n"
                f"زمان: {ts}"
            )
        except Exception:
            pass

    if not existed and referrer_id and referrer_id != user.id:
        ref_user = db.get_user(referrer_id)
        if ref_user:
            try:
                await message.bot.send_message(
                    referrer_id,
                    "🎉 یک کاربر جدید با لینک شما وارد ربات شد!"
                )
            except Exception:
                pass

    await show_main_menu_target(message, user.id, edit=False)


async def _cleanup_pending_login(uid: int):
    pending = pending_logins.pop(uid, None)
    if pending:
        try:
            await pending["client"].disconnect()
        except Exception:
            pass


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext):
    uid = message.from_user.id
    await _cleanup_pending_login(uid)
    pending_name_input.discard(uid)
    pending_bio_input.discard(uid)
    pending_forcejoin_input.discard(uid)
    await state.clear()
    await message.answer("لغو شد.", reply_markup=main_menu_for(uid))


# ---------- noop / channel soon ----------
@router.callback_query(F.data == "noop")
async def cb_noop(call: CallbackQuery):
    await call.answer()


@router.callback_query(F.data == "balance")
async def cb_balance(call: CallbackQuery):
    uid = call.from_user.id
    db.ensure_user(uid, call.from_user.full_name or "", call.from_user.username or "")
    diamonds = db.get_diamonds(uid, 100)
    if is_admin(uid):
        await call.answer(f"💎 موجودی شما: {diamonds} الماس (ادمین)", show_alert=True)
        return
    await call.answer(f"💎 موجودی شما: {diamonds} الماس\n\nهر 1 الماس = 1 دقیقه روشن بودن سلف", show_alert=True)


@router.callback_query(F.data == "channel_soon")
async def cb_channel_soon(call: CallbackQuery):
    await call.answer(CHANNEL_SOON_TEXT, show_alert=True)


# ---------- back to main ----------
@router.callback_query(F.data == "back")
async def cb_back(call: CallbackQuery, state: FSMContext):
    await _cleanup_pending_login(call.from_user.id)
    await state.clear()
    db.ensure_user(call.from_user.id, call.from_user.full_name or "", call.from_user.username or "")
    await call.answer()
    await show_main_menu_target(call.message, call.from_user.id, edit=True)


@router.callback_query(F.data == "account_back")
async def cb_account_back(call: CallbackQuery, state: FSMContext):
    await cb_back(call, state)


# ---------- account ----------
@router.callback_query(F.data == "account")
async def cb_account(call: CallbackQuery):
    db.ensure_user(call.from_user.id, call.from_user.full_name or "", call.from_user.username or "")
    u = db.get_user(call.from_user.id)
    refs = db.count_referrals(call.from_user.id)
    name = html.escape((call.from_user.full_name or "—").strip() or "—")
    markup = account_kb(name=name, user_id=call.from_user.id, referrals=refs)
    await call.answer()
    await safe_edit(call.message, "حساب کاربری شما:", reply_markup=markup)


# ---------- self panel ----------
@router.callback_query(F.data == "self_panel")
async def cb_self_panel(call: CallbackQuery, state: FSMContext):
    await _cleanup_pending_login(call.from_user.id)
    await state.clear()
    db.ensure_user(call.from_user.id, call.from_user.full_name or "", call.from_user.username or "")
    u = db.get_user(call.from_user.id)
    active = bool(u and u.get("self_active") and (u.get("self_expiry") or 0) > now_ts())
    running = bool(manager and manager.is_running(call.from_user.id))
    await call.answer()
    if active:
        text = (
            "1️⃣ <b>مدیریت سلف</b>\n\n"
            f"✅ سلف شما فعال است.\n"
            f"⚙️ وضعیت اجرا: {'در حال اجرا' if running else 'متوقف/در انتظار'}\n"
            f"📅 انقضا: {fmt_expiry(u.get('self_expiry'))}\n"
        )
        await safe_edit(call.message, text, reply_markup=self_panel_active())
    else:
        text = "1️⃣ <b>مدیریت سلف</b>"
        await safe_edit(call.message, text, reply_markup=self_panel_inactive())



@router.callback_query(F.data == "self_activate_new")
async def cb_self_activate_new(call: CallbackQuery, state: FSMContext):
    if not API_ID or not API_HASH:
        await call.answer("API_ID/API_HASH تنظیم نشده. به ادمین اطلاع بده.", show_alert=True)
        return
    await call.answer()
    await state.set_state(SelfActivate.waiting_phone)
    text = "لطفا شماره موبایل خود را وارد کنید:\n\nمثال: <code>+98912xxxxxxx</code>"
    await safe_edit(call.message, text, reply_markup=self_activate_confirm())
    contact_kb = ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text="ارسال شماره", request_contact=True)]],
        resize_keyboard=True,
        one_time_keyboard=True
    )
    await call.message.answer("روی دکمه‌ی «ارسال شماره» پایین صفحه بزن یا شماره را دستی بفرست.", reply_markup=contact_kb)


@router.callback_query(F.data == "self_send_phone")
async def cb_self_send_phone(call: CallbackQuery, state: FSMContext):
    await call.answer("از دکمه «ارسال شماره» پایین صفحه استفاده کنید یا شماره را دستی بفرست.", show_alert=True)


async def _start_login_for_phone(message: Message, state: FSMContext, phone: str):
    """Create Telethon client, send code, store pending login."""
    uid = message.from_user.id
    # cleanup previous
    old = pending_logins.get(uid)
    if old:
        try:
            await old["client"].disconnect()
        except Exception:
            pass
        pending_logins.pop(uid, None)

    client = TelegramClient(StringSession(), API_ID, API_HASH)
    await client.connect()
    try:
        sent = await client.send_code_request(phone)
    except PhoneNumberInvalidError:
        await client.disconnect()
        await message.answer("❌ شماره نامعتبر است. دوباره بفرست.", reply_markup=ReplyKeyboardRemove())
        return
    except FloodWaitError as e:
        await client.disconnect()
        await message.answer(f"❌ تلگرام محدودیت گذاشته. {e.seconds} ثانیه بعد دوباره تلاش کن.", reply_markup=ReplyKeyboardRemove())
        return
    except Exception as e:
        await client.disconnect()
        await message.answer(f"❌ خطا در ارسال کد: {html.escape(str(e))}", reply_markup=ReplyKeyboardRemove())
        return

    pending_logins[uid] = {
        "client": client,
        "phone": phone,
        "phone_code_hash": sent.phone_code_hash,
    }
    await state.set_state(SelfActivate.waiting_code)
    await state.update_data(phone=phone)
    await message.answer("✅ شماره دریافت شد. کد تایید تلگرام برات ارسال شد.", reply_markup=ReplyKeyboardRemove())
    await message.answer(
        "کد تایید تلگرام را ارسال کنید.\n"
        "⚠️ برای جلوگیری از باطل شدن کد، بین ارقام فاصله بگذارید. مثال: <code>1 2 3 4 5</code>",
        parse_mode=ParseMode.HTML
    )


@router.message(SelfActivate.waiting_phone, F.contact)
async def self_receive_phone_contact(message: Message, state: FSMContext):
    contact = message.contact
    phone = contact.phone_number or ""
    if not phone.startswith("+"):
        phone = "+" + phone
    await _start_login_for_phone(message, state, phone)


@router.message(SelfActivate.waiting_phone)
async def self_receive_phone_text(message: Message, state: FSMContext):
    phone = (message.text or "").strip().replace(" ", "")
    if not phone.startswith("+") or len(phone) < 10:
        await message.answer("❌ شماره نامعتبر است. شماره را با کد کشور بفرستید. مثال: <code>+98912xxxxxxx</code>", parse_mode=ParseMode.HTML)
        return
    await _start_login_for_phone(message, state, phone)


async def _finalize_self_login(message: Message, state: FSMContext, client: TelegramClient, phone: str):
    """Save session, start selfbot instance, notify user."""
    uid = message.from_user.id
    session_string = client.session.save()
    me = await client.get_me()
    tg_id = me.id

    # Save to DB
    db.save_session(uid, phone, session_string, active=True)
    # Set expiry 30 days by default (can be changed by admin)
    expiry = now_ts() + 30 * 86400
    db.ensure_user(uid, message.from_user.full_name or "", message.from_user.username or "")
    db.set_self_active(uid, True, expiry, phone)

    # cleanup pending login client first (avoid two clients on same session)
    pending = pending_logins.pop(uid, None)
    if pending:
        try:
            await pending["client"].disconnect()
        except Exception:
            pass

    # Start running selfbot instance
    global manager
    started = False
    start_err = None
    if manager is not None:
        try:
            await manager.start_for_user(uid, session_string)
            started = True
        except Exception as e:
            start_err = e
            log.exception("Failed to start selfbot instance for %s: %s", uid, e)

    await state.clear()
    if started:
        await message.answer(
            "✅ سلف با موفقیت فعال شد و اجرا شد!\n\n"
            f"📱 شماره: <code>{html.escape(phone)}</code>\n"
            f"👤 اکانت: <code>{tg_id}</code>\n"
            f"📅 انقضا: {fmt_expiry(expiry)}\n\n"
            "حالا در هر چتی دستور <code>.پنل</code> را بفرست.",
            parse_mode=ParseMode.HTML
        )
    else:
        await message.answer(
            "⚠️ لاگین تلگرام موفق شد و سشن ذخیره شد، اما اجرای سلف‌بات با خطا مواجه شد.\n\n"
            f"📱 شماره: <code>{html.escape(phone)}</code>\n"
            f"👤 اکانت: <code>{tg_id}</code>\n"
            f"📅 انقضا: {fmt_expiry(expiry)}\n\n"
            f"خطا: <code>{html.escape(str(start_err) if start_err else 'manager not ready')}</code>\n\n"
            "بعد از Deploy/Restart دوباره تلاش کن یا وضعیت سلف را چک کن.",
            parse_mode=ParseMode.HTML
        )


@router.message(SelfActivate.waiting_code)
async def self_receive_code(message: Message, state: FSMContext):
    code = (message.text or "").replace(" ", "").strip()
    if not code.isdigit() or len(code) < 4:
        await message.answer("❌ کد نامعتبر است. دوباره بفرستید (با فاصله بین ارقام).")
        return
    uid = message.from_user.id
    pending = pending_logins.get(uid)
    if not pending:
        await state.clear()
        await message.answer("❌ نشست لاگین پیدا نشد. دوباره از «فعالسازی سلف» شروع کن.")
        return
    client = pending["client"]
    phone = pending["phone"]
    phone_code_hash = pending["phone_code_hash"]
    try:
        await client.sign_in(phone, code, phone_code_hash=phone_code_hash)
    except SessionPasswordNeededError:
        await state.set_state(SelfActivate.waiting_password)
        await message.answer("🔐 این اکانت رمز دو مرحله‌ای (2FA) دارد. رمز را ارسال کنید:")
        return
    except PhoneCodeInvalidError:
        await message.answer("❌ کد اشتباه است. دوباره بفرست.")
        return
    except Exception as e:
        await message.answer(f"❌ خطا در ورود: {html.escape(str(e))}")
        return

    await _finalize_self_login(message, state, client, phone)


@router.message(SelfActivate.waiting_password)
async def self_receive_password(message: Message, state: FSMContext):
    password = (message.text or "").strip()
    if not password:
        await message.answer("رمز را ارسال کنید.")
        return
    uid = message.from_user.id
    pending = pending_logins.get(uid)
    if not pending:
        await state.clear()
        await message.answer("❌ نشست لاگین پیدا نشد. دوباره شروع کن.")
        return
    client = pending["client"]
    phone = pending["phone"]
    try:
        await client.sign_in(password=password)
    except PasswordHashInvalidError:
        await message.answer("❌ رمز دو مرحله‌ای اشتباه است. دوباره بفرست.")
        return
    except Exception as e:
        await message.answer(f"❌ خطا: {html.escape(str(e))}")
        return

    await _finalize_self_login(message, state, client, phone)


@router.callback_query(F.data == "self_status")
async def cb_self_status(call: CallbackQuery):
    db.ensure_user(call.from_user.id, call.from_user.full_name or "", call.from_user.username or "")
    u = db.get_user(call.from_user.id)
    await call.answer()
    running = False
    if manager is not None:
        try:
            running = manager.is_running(call.from_user.id)
        except Exception:
            running = False
    session = db.get_session(call.from_user.id)
    has_session = bool(session and session.get("session_string"))
    diamonds = db.get_diamonds(call.from_user.id, 100)
    is_adm = is_admin(call.from_user.id)

    if u and u.get("self_active") and (u.get("self_expiry") or 0) > now_ts():
        text = (
            "✅ <b>وضعیت سلف</b>\n\n"
            f"📱 شماره: <code>{html.escape(u.get('self_phone') or '—')}</code>\n"
            f"📅 انقضا: {fmt_expiry(u.get('self_expiry'))}\n"
            f"⏳ باقی‌مانده: {max(0, (u['self_expiry'] - now_ts()) // 86400)} روز\n"
            f"⚙️ اجرا روی سرور: {'✅ روشن' if running else '❌ خاموش'}\n"
            f"💎 الماس: {'نامحدود' if is_adm else str(diamonds)}\n"
            f"🗂 سشن ذخیره: {'✅' if has_session else '❌'}"
        )
        if not running:
            text += "\n\n⚠️ سلف در دیتابیس فعال است ولی روی سرور اجرا نیست. دوباره فعالسازی/لاگین کن یا Deploy+Restart رو بزن."
    else:
        text = (
            "⚠️ سلف فعالی ندارید.\n\n"
            f"⚙️ اجرا روی سرور: {'✅ روشن' if running else '❌ خاموش'}\n"
            f"💎 الماس: {'نامحدود' if is_adm else str(diamonds)}\n"
            f"🗂 سشن ذخیره: {'✅' if has_session else '❌'}"
        )
    await safe_edit(call.message, text, reply_markup=back_only("self_panel"))


@router.callback_query(F.data == "self_deactivate")
async def cb_self_deactivate(call: CallbackQuery):
    db.ensure_user(call.from_user.id, call.from_user.full_name or "", call.from_user.username or "")
    uid = call.from_user.id
    # stop running instance
    global manager
    if manager is not None:
        try:
            await manager.stop_for_user(uid, mark_inactive=True)
        except Exception:
            pass
    db.set_self_active(uid, False, None)
    db.set_session_active(uid, False)
    await call.answer("سلف غیرفعال شد.", show_alert=True)
    await safe_edit(call.message, "1️⃣ <b>مدیریت سلف</b>", reply_markup=self_panel_inactive())


# ---------- invite / referral ----------
@router.callback_query(F.data == "invite")
async def cb_invite(call: CallbackQuery):
    db.ensure_user(call.from_user.id, call.from_user.full_name or "", call.from_user.username or "")
    refs = db.count_referrals(call.from_user.id)
    bot_info = await call.bot.get_me()
    link = f"https://t.me/{bot_info.username}?start=ref_{call.from_user.id}"
    text = (
        "👥 <b>زیرمجموعه‌گیری</b>\n\n"
        f"🔗 لینک دعوت شما:\n<code>{html.escape(link)}</code>\n\n"
        f"👤 تعداد زیرمجموعه‌ها: <b>{refs}</b> نفر\n\n"
        "با ارسال این لینک برای دوستانت، بعد از ورودشون به ربات عضو مجموعه‌ات میشن."
    )
    await call.answer()
    await safe_edit(call.message, text, reply_markup=back_only("back"))


# ---------- what is self bot ----------
@router.callback_query(F.data == "self_what_is_main")
async def cb_what_is_self(call: CallbackQuery):
    text = (
        "1️⃣ سلف بات چیست؟\n\n"
        "سلف به رباتی گفته میشه که روی اکانت شما نصب میشه و امکانات خاصی رو در اختیارتون میزاره.\n\n"
        "لازم به ذکر هست که نصب شدن بر روی اکانت شما به معنی وارد شدن ربات به اکانت شما هست "
        "( به دلیل دستور گرفتن و انجام فعالیت ها )\n\n"
        "از جمله امکاناتی که در اختیار شما قرار میدهد شامل موارد زیر است:\n\n"
        "❈ گذاشتن ساعت با فونت های مختلف بر روی بیو، اسم\n"
        "❈ قابلیت تنظیم حالت خوانده شدن خودکار پیام ها\n"
        "❈ تنظیم حالت پاسخ خودکار\n"
        "❈ جواب دادن به شخصی که به شما توهین میکنه\n"
        "❈ اعلان پیام ادیت و حذف شده در پیوی\n"
        "❈ نمایش قلب متحرک با ۴۰ رنگ مختلف\n"
        "❈ تنظیم فونت پیام‌های ارسالی\n"
        "❈ ارسال اسپم در هر چتی\n"
        "❈ تنظیم تبچی و فوروارد خودکار\n"
        "❈ تبدیل متن به صدا\n"
        "❈ دریافت آب و هوا، قیمت ارز، اخبار و اطلاعات ویکی‌پدیا\n\n"
        "⚠️ توجه: بعد از فعال سازی سلف در همین چت دستور .پنل را ارسال کنید."
    )
    await call.answer()
    await safe_edit(call.message, text, reply_markup=back_only("back"))


# ---------- admin ----------
@router.message(Command("admin"))
async def cmd_admin(message: Message):
    if not is_admin(message.from_user.id):
        return
    total = db.total_users()
    running = manager.running_count() if manager else 0
    sessions = len(db.list_active_sessions())
    text = (
        "🛠 <b>پنل ادمین</b>\n\n"
        f"👥 تعداد کاربران: {total}\n"
        f"🤖 سلف‌های فعال (DB): {sessions}\n"
        f"⚙️ سلف‌های در حال اجرا: {running}\n\n"
        "دستورات:\n"
        "<code>/stats</code>\n"
        "<code>/set_self &lt;user_id&gt; &lt;days&gt;</code>\n"
        "<code>/unset_self &lt;user_id&gt;</code>\n"
        "<code>/broadcast &lt;text&gt;</code> (یا ریپلای)\n"
    )
    await message.answer(text, parse_mode=ParseMode.HTML)


@router.message(Command("stats"))
async def cmd_stats(message: Message):
    if not is_admin(message.from_user.id):
        return
    await message.answer(f"👥 کاربران: {db.total_users()}")


@router.message(Command("set_self"))
async def cmd_set_self(message: Message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer("فرمت: /set_self <user_id> <days>")
        return
    uid, days = int(parts[1]), int(parts[2])
    if not db.get_user(uid):
        await message.answer("کاربر پیدا نشد.")
        return
    expiry = now_ts() + days * 86400
    db.set_self_active(uid, True, expiry)
    await message.answer(f"✅ سلف کاربر {uid} تا {fmt_expiry(expiry)} فعال شد.")
    try:
        await message.bot.send_message(uid, f"✅ سلف شما فعال شد!\n📅 انقضا: {fmt_expiry(expiry)}")
    except Exception:
        pass


@router.message(Command("unset_self"))
async def cmd_unset_self(message: Message):
    if not is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) != 2:
        await message.answer("فرمت: /unset_self <user_id>")
        return
    uid = int(parts[1])
    db.set_self_active(uid, False, None)
    await message.answer(f"✅ سلف کاربر {uid} غیرفعال شد.")


@router.message(Command("broadcast"))
async def cmd_broadcast(message: Message):
    if not is_admin(message.from_user.id):
        return
    text = ""
    if message.reply_to_message:
        text = message.reply_to_message.text or message.reply_to_message.caption or ""
    else:
        parts = (message.text or "").split(maxsplit=1)
        text = parts[1] if len(parts) > 1 else ""
    if not text:
        await message.answer("متن همگانی را بعد از دستور بنویس یا روی یک پیام ریپلای کن.")
        return
    import sqlite3
    con = sqlite3.connect(db.path)
    cur = con.cursor()
    cur.execute("SELECT user_id FROM users")
    ids = [r[0] for r in cur.fetchall()]
    con.close()
    ok = 0
    fail = 0
    for uid in ids:
        try:
            await message.bot.send_message(uid, text)
            ok += 1
        except Exception:
            fail += 1
        await asyncio.sleep(0.05)
    await message.answer(f"ارسال شد. موفق: {ok} | ناموفق: {fail}")



# ---------- PANEL DATA & RENDERING ----------
# Track expanded sections per (owner_id, message_key)
# message_key is the inline_message_id (string) when available, else message_id
expanded_state: Dict[str, set] = {}


def is_on(owner_id: int, key: str) -> bool:
    return db.is_on(owner_id, key)

def on_off_label(owner_id: int, key: str) -> str:
    return "✓ ᴏɴ" if is_on(owner_id, key) else "✗ ᴏꜰꜰ"

def on_off_fa(owner_id: int, key: str) -> str:
    return "✓ روشن" if is_on(owner_id, key) else "✗ خاموش"


SECTIONS: List[Tuple[str, str, List[Tuple[str, str, str]]]] = [
    ("مدیریت اکانت", "acc", [
        ("سکوت کاربران", "user_mute", "menu"),
        ("قفل پیوی", "lock_pv_commands", "menu"),
        ("سین خودکار", "auto_seen_commands", "menu"),
        ("ذخیره پیام", "save_message_commands", "menu"),
        ("پاکسازی", "clear_commands", "menu"),
        ("همیشه آنلاین", "online_commands", "menu"),
        ("بلاک", "block_commands", "menu"),
        ("دشمنان", "enemy_commands", "menu"),
        ("دوستان", "friend_commands", "menu"),
        ("تایپینگ", "typing_commands", "menu"),
        ("آنتی لاگین", "antilogin_commands", "menu"),
        ("کپی پروفایل", "copyprofile_commands", "menu"),
        ("ساعت اسم", "name_clock_commands", "menu"),
        ("ساعت بیو", "bio_clock_commands", "menu"),
        ("فونت پیام", "font_commands", "menu"),
        ("عضویت اجباری پیوی", "force_join_commands", "menu"),
        ("ایموجی پریمیوم", "premium_emoji_commands", "menu"),
        ("فضولها", "snoop_list", "menu"),
    ]),
    ("بازی میوی", "mew", [
        ("بازی میوبات", "miogame_commands", "menu"),
        ("میو خودکار", "auto_mew_commands", "menu"),
        ("پیشی خودکار", "auto_pishi_commands", "menu"),
        ("ماهیگیری خودکار", "auto_fish_commands", "menu"),
    ]),
    ("خودکارها", "auto", [
        ("منشی خودکار", "auto_reply_commands", "menu"),
        ("منشی حرفه‌ای", "secretary_commands", "menu"),
        ("پاسخ خودکار", "keyword_reply_commands", "menu"),
        ("تبچی خودکار", "tabchi_commands", "menu"),
        ("بنر خودکار", "banner_commands", "menu"),
        ("خودکار دلخواه", "custom_auto_commands", "menu"),
        ("کامنت اول", "first_comment_commands", "menu"),
        ("ریکت خودکار", "reaction_commands", "menu"),
    ]),
    ("ابزارها", "tools", [
        ("ماشین حساب", "calculator_commands", "menu"),
        ("تبدیل متن به ویس", "voice_convert", "menu"),
        ("فونت پیام", "font_commands", "menu"),
        ("اسپم", "spam_commands", "menu"),
        ("ریپورتر", "reporter_commands", "menu"),
        ("آب و هوا", "weather_commands", "menu"),
        ("نرخ ارز", "currency_commands", "menu"),
        ("اطلاعات کاربر", "info_commands", "menu"),
        ("آی‌پی", "ip_commands", "menu"),
        ("ایمیل فیک", "fakemail_commands", "menu"),
        ("کوتاه کردن لینک", "shorten_commands", "menu"),
        ("ساخت QR", "qrcode_commands", "menu"),
        ("بکاپ چت", "backup_commands", "menu"),
        ("لوکیشن فیک", "location_commands", "menu"),
        ("لینک‌یاب", "tools2_commands", "menu"),
        ("گوگل و دیجی‌کالا", "tools2_commands", "menu"),
        ("شزام و ویس به متن", "media2_commands", "menu"),
        ("تقلب", "games_commands", "menu"),
    ]),
    ("هوش مصنوعی", "ai", [
        ("هوش مصنوعی", "ai_commands", "menu"),
        ("تولید تصویر", "image_gen_commands", "menu"),
        ("ترجمه پیام", "translate_commands", "menu"),
        ("متن‌خوانی عکس", "ocr_commands", "menu"),
    ]),
    ("دانلود و رسانه", "dl", [
        ("سرچ آهنگ", "song_commands", "menu"),
        ("ساخت استیکر", "sticker_commands", "menu"),
        ("دانلود اینستا", "insta_commands", "menu"),
        ("دانلود یوتیوب", "youtube_commands", "menu"),
        ("دانلود با کیفیت", "youtube_commands", "menu"),
        ("ویدیو مسیج / گیف", "video_tools_commands", "menu"),
        ("محتوا", "content_edit_commands", "menu"),
        ("لایو و پخش ویس‌چت", "live_commands", "menu"),
    ]),
    ("گروه و چنل", "grp", [
        ("تگ گروهی", "tag_commands", "menu"),
        ("آمار کاربر", "stats_commands", "menu"),
        ("رصد کاربر", "rasad_commands", "menu"),
        ("منیجر گروه", "groupmgr_commands", "menu"),
        ("سندر گروه", "sender_commands", "menu"),
        ("چنل ها و گروه های من", "mychats_commands", "menu"),
    ]),
    ("سلف", "self", [
        ("دستور زبانی سلف", "selfnl_commands", "menu"),
        ("فیلتر کلمات", "filter_words_commands", "menu"),
        ("ایموجی پریمیوم چنل", "premium_channel_guide", "menu"),
    ]),
]

SECTION_MAP = {s[1]: s for s in SECTIONS}


def _font_menu_text(owner_id: int, target: str, title: str) -> str:
    # target: name / bio / msg
    if target == "name":
        current = db.get_setting(owner_id, "name_font", "off") or "off"
        base = db.get_setting(owner_id, "base_name", "") or "(تنظیم نشده)"
        sample = apply_font("King", current) if current != "off" else "King"
        return f"{title}\n\nاسم فعلی: {base}\nفونت فعلی: {FONT_LABELS.get(current, 'خاموش')}\nنمونه: {sample}"
    if target == "bio":
        current = db.get_setting(owner_id, "bio_font", "off") or "off"
        base = db.get_setting(owner_id, "base_bio", "") or "(تنظیم نشده)"
        sample = apply_font("King Bio", current) if current != "off" else "King Bio"
        return f"{title}\n\nبیو فعلی: {base[:60]}\nفونت فعلی: {FONT_LABELS.get(current, 'خاموش')}\nنمونه: {sample}"
    # msg
    current = db.get_setting(owner_id, "msg_font", "off") or "off"
    sample = apply_font("Hello King 2026", current) if current != "off" else "Hello King 2026"
    status = on_off_fa(owner_id, "msg_font_on") if False else ("روشن" if (db.get_setting(owner_id,'msg_font_on','off')=='on') else "خاموش")
    return f"{title}\n\nوضعیت: {status}\nفونت فعلی: {FONT_LABELS.get(current, 'خاموش')}\nنمونه: {sample}"


def _font_menu_buttons(owner_id: int, target: str, back_cb: str) -> List[List[Tuple[str,str]]]:
    rows: List[List[Tuple[str,str]]] = []
    # toggle for msg font mode
    if target == "msg":
        is_on_msg = db.get_setting(owner_id, "msg_font_on", "off") == "on"
        label = f"فونت پیام: {'✓ ᴏɴ' if is_on_msg else '✗ ᴏꜰꜰ'}"
        rows.append([(label, f"toggle:msg_font_on:{owner_id}")])
    # font choices
    cur_key = {"name":"name_font","bio":"bio_font","msg":"msg_font"}[target]
    current = db.get_setting(owner_id, cur_key, "off") or "off"
    row: List[Tuple[str,str]] = []
    for key, lbl in FONT_LIST:
        mark = "✓ " if current == key else ""
        row.append((f"{mark}{font_preview(key, lbl)}", f"fn:{target}:{key}:{owner_id}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    # off button
    off_mark = "✓ " if current == "off" else ""
    rows.append([(f"{off_mark}خاموش (بدون فونت)", f"fn:{target}:off:{owner_id}")])
    rows.append([("بازگشت", back_cb)])
    return rows


def _font_choice_rows(owner_id: int, target: str, ret: str = "") -> List[List[Tuple[str,str]]]:
    # Return font choice rows (10 fonts + off) for target name/bio/msg.
    key_map = {"name": "name_font", "bio": "bio_font", "msg": "msg_font"}
    current = db.get_setting(owner_id, key_map[target], "off") or "off"
    rows: List[List[Tuple[str,str]]] = []
    row: List[Tuple[str,str]] = []
    for key, lbl in FONT_LIST:
        mark = "✓ " if current == key else ""
        cb = f"fn:{target}:{key}:{owner_id}:{ret}" if ret else f"fn:{target}:{key}:{owner_id}"
        row.append((f"{mark}{font_preview(key, lbl)}", cb))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    off_mark = "✓ " if current == "off" else ""
    off_cb = f"fn:{target}:off:{owner_id}:{ret}" if ret else f"fn:{target}:off:{owner_id}"
    rows.append([(f"{off_mark}خاموش (بدون فونت)", off_cb)])
    return rows


def submenu_def(owner_id: int, key: str) -> Dict:
    # Special dynamic menus
    if key == "set_name_commands":
        base = db.get_setting(owner_id, "base_name", "") or "(تنظیم نشده)"
        nf = db.get_setting(owner_id, "name_font", "off") or "off"
        text = (
            "فونت اسم\n\n"
            f"اسم فعلی: {base}\n"
            f"فونت فعلی: {FONT_LABELS.get(nf, 'خاموش')}\n"
            f"نمونه: {apply_font(base if base != '(تنظیم نشده)' else 'King', nf)}\n\n"
            "✏️ برای تنظیم اسم دکمه زیر رو بزن (یا تو سلف: اسم <نام>)\n"
            "🎨 یکی از فونت‌های زیر رو انتخاب کن (روی اسم اعمال میشه):"
        )
        rows = [[("✏️ تنظیم اسم", f"snp:{owner_id}")]]
        rows += _font_choice_rows(owner_id, "name", "sn")
        rows.append([("بازگشت", f"cmds_back:{owner_id}")])
        return {"title":"فونت اسم","text":text,"buttons":rows}

    if key == "set_bio_commands":
        base = db.get_setting(owner_id, "base_bio", "") or "(تنظیم نشده)"
        bf = db.get_setting(owner_id, "bio_font", "off") or "off"
        text = (
            "فونت بیو\n\n"
            f"بیو فعلی: {base[:60]}\n"
            f"فونت فعلی: {FONT_LABELS.get(bf, 'خاموش')}\n"
            f"نمونه: {apply_font((base if base != '(تنظیم نشده)' else 'King Bio')[:20], bf)}\n\n"
            "✏️ برای تنظیم بیو دکمه زیر رو بزن (یا تو سلف: بیو <متن>)\n"
            "🎨 یکی از فونت‌های زیر رو انتخاب کن (روی بیو اعمال میشه):"
        )
        rows = [[("✏️ تنظیم بیو", f"sbp:{owner_id}")]]
        rows += _font_choice_rows(owner_id, "bio", "sb")
        rows.append([("بازگشت", f"cmds_back:{owner_id}")])
        return {"title":"فونت بیو","text":text,"buttons":rows}

    if key == "name_clock_commands":
        nf = db.get_setting(owner_id, "name_font", "off") or "off"
        base = db.get_setting(owner_id, "base_name", "") or "(پیش‌فرض)"
        text = (
            f"ساعت اسم\n\nوضعیت: {on_off_fa(owner_id,'name_clock')}\n"
            f"اسم پایه: {base}\n"
            f"فونت اسم: {FONT_LABELS.get(nf, 'خاموش')}\n"
            f"نمونه: {apply_font('King', nf) if nf!='off' else 'King'} | 12:00\n\n"
            "نمایش ساعت کنار اسم پروفایل. فونت اسم رو از اینجا انتخاب کن:"
        )
        rows = [
            [(f"ساعت اسم: {on_off_label(owner_id,'name_clock')}", f"toggle:name_clock:{owner_id}")],
            [("✏️ تنظیم اسم پایه", f"snp:{owner_id}")],
        ]
        rows += _font_choice_rows(owner_id, "name", "nc")
        rows.append([("بازگشت", f"cmds_back:{owner_id}")])
        return {"title":"ساعت اسم","text":text,"buttons":rows}

    if key == "bio_clock_commands":
        bf = db.get_setting(owner_id, "bio_font", "off") or "off"
        text = (
            f"ساعت بیو\n\nوضعیت: {on_off_fa(owner_id,'bio_clock')}\n"
            f"فونت بیو: {FONT_LABELS.get(bf, 'خاموش')}\n"
            f"نمونه: {apply_font('King', bf) if bf!='off' else 'King'} | 12:00\n\n"
            "نمایش ساعت در بیوگرافی (فقط زمان). فونت بیو رو از اینجا انتخاب کن:"
        )
        rows = [
            [(f"ساعت بیو: {on_off_label(owner_id,'bio_clock')}", f"toggle:bio_clock:{owner_id}")],
            [("✏️ تنظیم بیو", f"sbp:{owner_id}")],
        ]
        rows += _font_choice_rows(owner_id, "bio", "bc")
        rows.append([("بازگشت", f"cmds_back:{owner_id}")])
        return {"title":"ساعت بیو","text":text,"buttons":rows}

    if key == "font_commands":
        # message font menu
        mf = db.get_setting(owner_id, "msg_font", "off") or "off"
        is_on_msg = db.get_setting(owner_id, "msg_font_on", "off") == "on"
        text = (
            "فونت پیام\n\n"
            f"وضعیت: {'✓ روشن' if is_on_msg else '✗ خاموش'}\n"
            f"فونت فعلی: {FONT_LABELS.get(mf, 'خاموش')}\n"
            f"نمونه: {apply_font('Hello King 2026', mf)}\n\n"
            "یک فونت انتخاب کن (با انتخاب فونت خودش روشن میشه). وقتی روشن باشه پیام‌هات تو هر چتی سریع به فونت انتخابی ادیت میشن."
        )
        rows = []
        # manual toggle still available
        label = f"فونت پیام: {'✓ ᴏɴ' if is_on_msg else '✗ ᴏꜰꜰ'}"
        rows.append([(label, f"toggle:msg_font_on:{owner_id}")])
        rows += _font_choice_rows(owner_id, "msg", "fc")
        rows.append([("بازگشت", f"cmds_back:{owner_id}")])
        return {"title":"فونت پیام","text":text,"buttons":rows}

    if key == "name_font_menu":
        # keep as alias
        return submenu_def(owner_id, "set_name_commands")
    if key == "bio_font_menu":
        return submenu_def(owner_id, "set_bio_commands")

    if key == "snoop_list":
        bot_username = (BOT_USERNAME or "").strip().lstrip("@")
        link = f"https://t.me/{bot_username}?start=snoop_{owner_id}" if bot_username else "(BOT_USERNAME تنظیم نشده)"
        items = db.list_all(owner_id, "snoops")[:15]
        lines = [
            "🕵️ فضول‌ها",
            "",
            "لینک مخصوص شما (بذار تو بیوت):",
            link,
            "",
            "هرکی روی این لینک بزنه و وارد ربات بشه، من بهت خبر میدم.",
            "",
        ]
        if items:
            lines.append("آخرین بازدیدکننده‌ها:")
            for it in items:
                val = it.get("item_value", "") or str(it.get("item_key", ""))
                lines.append(f"• {val}")
        else:
            lines.append("هنوز کسی وارد نشده.")
        return {"title":"فضول‌ها","text":"\n".join(lines),"buttons":[[("بازگشت", f"cmds_back:{owner_id}")]]}

    if key == "force_join_commands":
        target = (db.get_setting(owner_id, "force_join_target", "") or "").strip()
        status = on_off_fa(owner_id, "force_join")
        text = (
            "عضویت اجباری پیوی\n\n"
            f"وضعیت: {status}\n"
            f"کانال/گپ مقصد: {target or '(تنظیم نشده)'}\n\n"
            "وقتی روشنه، اگر کسی تو پیوی پیام بده و عضو کانال/گپ نباشه:\n"
            "• پیامش پاک میشه\n"
            "• براش پیام عضویت ارسال میشه\n\n"
            "اول لینک/یوزرنیم کانال یا گپ رو تنظیم کن، بعد روشنش کن."
        )
        return {
            "title":"عضویت اجباری پیوی",
            "text": text,
            "buttons": [
                [(f"عضویت اجباری: {on_off_label(owner_id,'force_join')}", f"toggle:force_join:{owner_id}")],
                [("✏️ تنظیم لینک کانال/گپ", f"sfp:{owner_id}")],
                [("🗑 حذف مقصد", f"clear_force_join:{owner_id}")],
                [("بازگشت", f"cmds_back:{owner_id}")],
            ],
        }

    d = {"title": key, "text": f"بخش {key}", "buttons": [[("بازگشت", f"cmds_back:{owner_id}")]]}
    defs = {
        "user_mute": {"title":"سکوت کاربران","text":"سکوت کاربران\n\nهر کاربری که سکوت بشه، نمی‌تونه در پیوی بهت پیام بده (پیام‌هاش حذف میشه).\n\nبرای سکوت کردن روی پیام کاربر ریپلای کن و بزن: سکوت\nبرای حذف از سکوت: حذف سکوت","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "lock_pv_commands": {
            "title":"قفل پیوی",
            "text":(
                "🔒 قفل پیوی\n\n"
                f"حذف پیام: {on_off_fa(owner_id,'pv_lock_delete')}\n"
                f"پاک کردن چت: {on_off_fa(owner_id,'pv_lock_clear_chat')}\n\n"
                "• حذف پیام: فقط پیام جدید طرف حذف میشه (چت می‌مونه) و بهش هشدار داده میشه.\n"
                "• پاک کردن چت: کل چت/دیالوگ با طرف پاک میشه.\n\n"
                "می‌تونی یکی یا هر دو رو روشن کنی."
            ),
            "buttons":[
                [(f"حذف پیام: {on_off_label(owner_id,'pv_lock_delete')}", f"toggle:pv_lock_delete:{owner_id}")],
                [(f"پاک کردن چت: {on_off_label(owner_id,'pv_lock_clear_chat')}", f"toggle:pv_lock_clear_chat:{owner_id}")],
                [("بازگشت", f"cmds_back:{owner_id}")],
            ]
        },
        "auto_seen_commands": {"title":"سین خودکار","text":("سین خودکار\n\nپیام‌های دریافتی شما به صورت خودکار سین می‌شوند. برای هر جا می‌توانی جداگانه روشن یا خاموشش کنی.\n\nوضعیت فعلی:\n"+f"چنل‌ها: {on_off_fa(owner_id,'seen_ch')}\n"+f"گروه‌ها: {on_off_fa(owner_id,'seen_gr')}\n"+f"پیوی‌ها: {on_off_fa(owner_id,'seen_pv')}\n"+f"ربات‌ها: {on_off_fa(owner_id,'seen_bot')}"),"buttons":[[(f"سین چنل‌ها: {on_off_label(owner_id,'seen_ch')}",f"toggle:seen_ch:{owner_id}"),(f"سین گروه‌ها: {on_off_label(owner_id,'seen_gr')}",f"toggle:seen_gr:{owner_id}")],[(f"سین پیوی‌ها: {on_off_label(owner_id,'seen_pv')}",f"toggle:seen_pv:{owner_id}"),(f"سین ربات‌ها: {on_off_label(owner_id,'seen_bot')}",f"toggle:seen_bot:{owner_id}")],[("روشن کردن همه",f"seen_all:on:{owner_id}"),("خاموش کردن همه",f"seen_all:off:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "save_message_commands": {"title":"ذخیره پیام","text":("ذخیره پیام\n\nپیام‌های پیوی که پاک یا ادیت می‌شوند در Saved Messages ذخیره می‌شوند.\n\n"+f"پیام پاک‌شده: {on_off_fa(owner_id,'save_del')}\n"+f"پیام ویرایش‌شده: {on_off_fa(owner_id,'save_edit')}\n\n"+"• پیام پاک‌شده: متن و مدیای پیام پاک‌شده ذخیره میشه.\n• پیام ویرایش‌شده: متن قبل و بعد از ادیت ذخیره میشه."),"buttons":[[(f"پیام پاک‌شده: {on_off_label(owner_id,'save_del')}",f"toggle:save_del:{owner_id}")],[(f"پیام ویرایش‌شده: {on_off_label(owner_id,'save_edit')}",f"toggle:save_edit:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "clear_commands": {"title":"پاکسازی","text":"پاکسازی\n\nپاک کردن پیام‌های شما در چت.\n\n• پاکسازی → در پیوی پاکسازی کامل / در گروه حذف پیام‌های من\n• پاکسازی 50 → حذف ۵۰ پیام آخر من\n\nاین دستور رو در همون چت بزن.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "online_commands": {"title":"همیشه آنلاین","text":f"همیشه آنلاین\n\nوضعیت: {on_off_fa(owner_id,'always_online')}\n\nوقتی روشن باشه اکانت همیشه آنلاین می‌مونه.","buttons":[[(f"همیشه آنلاین: {on_off_label(owner_id,'always_online')}",f"toggle:always_online:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "block_commands": {"title":"بلاک","text":"بلاک\n\nبرای بلاک کردن کاربر روی پیامش ریپلای کن و بزن: بلاک\nبرای آنبلاک: آنبلاک","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "enemy_commands": {"title":"دشمنان","text":"دشمنان\n\nریپلای + «دشمن» برای افزودن.\nریپلای + «حذف دشمن» برای حذف.\n«لیست دشمن» برای نمایش لیست.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "friend_commands": {"title":"دوستان","text":"دوستان\n\nریپلای + «دوست» برای افزودن.\nریپلای + «حذف دوست» برای حذف.\n«لیست دوست» برای نمایش لیست.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "typing_commands": {"title":"تایپینگ","text":f"تایپینگ\n\nوضعیت: {on_off_fa(owner_id,'typing_action')}\n\nنمایش وضعیت «در حال تایپ...» در چت‌ها.","buttons":[[(f"تایپینگ: {on_off_label(owner_id,'typing_action')}",f"toggle:typing_action:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "antilogin_commands": {"title":"آنتی لاگین","text":f"آنتی لاگین\n\nوضعیت: {on_off_fa(owner_id,'anti_login')}\n\nهشدار هنگام ورود نشست جدید به اکانت.","buttons":[[(f"آنتی لاگین: {on_off_label(owner_id,'anti_login')}",f"toggle:anti_login:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "copyprofile_commands": {"title":"کپی پروفایل","text":"کپی پروفایل\n\nروی پیام کاربر ریپلای کن و بزن: کپی پروفایل\nبرای برگشت: ریست پروفایل","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "name_clock_commands": {"title":"ساعت اسم","text":f"ساعت اسم\n\nوضعیت: {on_off_fa(owner_id,'name_clock')}\n\nنمایش ساعت کنار اسم پروفایل.","buttons":[[(f"ساعت اسم: {on_off_label(owner_id,'name_clock')}",f"toggle:name_clock:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "bio_clock_commands": {"title":"ساعت بیو","text":f"ساعت بیو\n\nوضعیت: {on_off_fa(owner_id,'bio_clock')}\n\nنمایش ساعت در بیوگرافی.","buttons":[[(f"ساعت بیو: {on_off_label(owner_id,'bio_clock')}",f"toggle:bio_clock:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "set_name_commands": {"title":"ست اسم","text":"ست اسم\n\nبرای تغییر اسم:\nاسم <متن جدید>","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "set_bio_commands": {"title":"ست بیو","text":"ست بیو\n\nبرای تغییر بیو:\nبیو <متن جدید>","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "force_join_commands": {"title":"عضویت اجباری پیوی","text":f"عضویت اجباری پیوی\n\nوضعیت: {on_off_fa(owner_id,'force_join')}\n\nکاربر قبل از چت باید در کانال/گروه مشخص عضو شود.","buttons":[[(f"عضویت اجباری: {on_off_label(owner_id,'force_join')}",f"toggle:force_join:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "premium_emoji_commands": {"title":"ایموجی پریمیوم","text":("ایموجی پریمیوم\n\n"+f"وضعیت: {on_off_fa(owner_id,'premium_emoji')}\n\n"+"دستورات (فقط در سیو مسیج):\n<code>.تنظیم ایموجی پریمیوم [ایموجی ساده][ایموجی پریمیوم]</code>\n<code>.حذف ایموجی پریمیوم [ایموجی ساده]</code>\n<code>.لیست ایموجی پریمیوم</code>\n\nوقتی روشن باشه، ایموجی ساده‌ای که تنظیم کردی خودکار به پریمیوم تبدیل میشه."),"buttons":[[(f"ایموجی پریمیوم: {on_off_label(owner_id,'premium_emoji')}",f"toggle:premium_emoji:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "snoop_list": {"title":"فضولها","text":"فضولها\n\nلیست کاربرانی که پروفایل/آنلاین شما را چک کرده‌اند (در صورت فعال بودن رصد).","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "miogame_commands": {"title":"بازی میوبات","text":"بازی میوبات\n\nدستورات مربوط به بازی میو در این بخش قرار می‌گیرد.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "auto_mew_commands": {"title":"میو خودکار","text":f"میو خودکار\n\nوضعیت: {on_off_fa(owner_id,'auto_mew')}","buttons":[[(f"میو خودکار: {on_off_label(owner_id,'auto_mew')}",f"toggle:auto_mew:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "auto_pishi_commands": {"title":"پیشی خودکار","text":f"پیشی خودکار\n\nوضعیت: {on_off_fa(owner_id,'auto_pishi')}","buttons":[[(f"پیشی خودکار: {on_off_label(owner_id,'auto_pishi')}",f"toggle:auto_pishi:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "auto_fish_commands": {"title":"ماهیگیری خودکار","text":f"ماهیگیری خودکار\n\nوضعیت: {on_off_fa(owner_id,'auto_fish')}","buttons":[[(f"ماهیگیری خودکار: {on_off_label(owner_id,'auto_fish')}",f"toggle:auto_fish:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "auto_reply_commands": {"title":"منشی خودکار","text":f"منشی خودکار\n\nوضعیت: {on_off_fa(owner_id,'auto_reply')}\nمتن فعلی: {html.escape(db.get_setting(owner_id, 'secretary_text', 'فعلا در دسترس نیستم🙏') or 'فعلا در دسترس نیستم🙏')}\n\nدر پیوی به پیام‌های دریافتی پاسخ می‌دهد.","buttons":[[(f"منشی خودکار: {on_off_label(owner_id,'auto_reply')}",f"toggle:auto_reply:{owner_id}")],[("✏️ متن دلخواه",f"secretary_text:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "secretary_commands": {"title":"منشی حرفه‌ای","text":f"منشی حرفه‌ای\n\nوضعیت: {on_off_fa(owner_id,'secretary')}\nمتن فعلی: {html.escape(db.get_setting(owner_id, 'secretary_text', 'فعلا در دسترس نیستم🙏') or 'فعلا در دسترس نیستم🙏')}\n\nدر پیوی به پیام‌های دریافتی پاسخ می‌دهد.","buttons":[[(f"منشی حرفه‌ای: {on_off_label(owner_id,'secretary')}",f"toggle:secretary:{owner_id}")],[("✏️ متن دلخواه",f"secretary_text:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "keyword_reply_commands": {"title":"پاسخ خودکار","text":"پاسخ خودکار (کلمه‌کلیدی)\n\nافزودن: پاسخ <کلمه> | <متن>\nحذف: حذف پاسخ <کلمه>\nلیست: لیست پاسخ","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "tabchi_commands": {"title":"تبچی خودکار","text":f"تبچی خودکار\n\nوضعیت: {on_off_fa(owner_id,'tabchi')}","buttons":[[(f"تبچی: {on_off_label(owner_id,'tabchi')}",f"toggle:tabchi:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "banner_commands": {"title":"بنر خودکار","text":f"بنر خودکار\n\nوضعیت: {on_off_fa(owner_id,'banner')}","buttons":[[(f"بنر خودکار: {on_off_label(owner_id,'banner')}",f"toggle:banner:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "custom_auto_commands": {"title":"خودکار دلخواه","text":"خودکار دلخواه\n\nتنظیم پیام/اکشن خودکار سفارشی.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "first_comment_commands": {"title":"کامنت اول","text":f"کامنت اول\n\nوضعیت: {on_off_fa(owner_id,'first_comment')}","buttons":[[(f"کامنت اول: {on_off_label(owner_id,'first_comment')}",f"toggle:first_comment:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "reaction_commands": {"title":"ریکت خودکار","text":("ریکت خودکار\n\n"+f"ری‌اکشن عادی: {on_off_fa(owner_id,'auto_reaction')}\n"+f"ری‌اکشن بزرگ: {on_off_fa(owner_id,'auto_reaction_big')}\n"+f"ایموجی: {db.get_setting(owner_id, 'reaction_emoji', '') or 'تنظیم نشده'}\n\n"+"فقط یکی از حالت‌های عادی یا بزرگ می‌تونه روشن باشه (ایموجی مشترکه)."),"buttons":[[(f"ریکت خودکار: {on_off_label(owner_id,'auto_reaction')}",f"toggle:auto_reaction:{owner_id}")],[(f"ریکت بزرگ: {on_off_label(owner_id,'auto_reaction_big')}",f"toggle:auto_reaction_big:{owner_id}")],[("تغییر ایموجی",f"set_reaction_emoji:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "calculator_commands": {"title":"ماشین حساب","text":"ماشین حساب\n\nاستفاده:\nحساب 2+2*5","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "voice_convert": {"title":"تبدیل متن به ویس","text":"تبدیل متن به ویس\n\nریپلای روی متن و بزن: ویس","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "font_commands": {"title":"فونت پیام","text":f"فونت پیام\n\nوضعیت: {on_off_fa(owner_id,'font_mode')}\n\nفونت‌های تزئینی برای پیام‌ها.","buttons":[[(f"فونت پیام: {on_off_label(owner_id,'font_mode')}",f"toggle:font_mode:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "spam_commands": {"title":"اسپم","text":("ارسال تکراری\n\n"+f"مقصد: {html.escape(db.get_setting(owner_id, 'spam_target', '') or 'تنظیم نشده')}\n"+f"متن: {html.escape((db.get_setting(owner_id, 'spam_text', '') or 'تنظیم نشده')[:250])}\n"+f"تعداد: {html.escape(db.get_setting(owner_id, 'spam_count', '') or 'تنظیم نشده')}\n"+f"فاصله: {html.escape(db.get_setting(owner_id, 'spam_delay', '2'))} ثانیه\n\nفقط در چت مجاز استفاده کن."),"buttons":[[("👤 آیدی فرد یا گروه",f"spamset:target:{owner_id}"),("✏️ متن پیام",f"spamset:text:{owner_id}")],[("🔢 تعداد پیام",f"spamset:count:{owner_id}"),("⏱ فاصله پیام",f"spamset:delay:{owner_id}")],[("▶️ شروع",f"spamstart:{owner_id}"),("⏹ لغو ارسال",f"spamstop:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "reporter_commands": {"title":"ریپورتر","text":"ریپورتر\n\nمقصد: @DoubleyourPolkadddott\nدلیل درخواستی: کلاهبرداری یا تقلب ← ادعاهای مالی فریبنده و غیرواقعی\nتوضیح: Owner this Channel is Scammer\nهر گزارش شامل ۵ پیام اخیر کانال است. ارسال تا زدن پایان یا بروز خطا ادامه دارد. فقط در صورت اطمینان گزارش کن.","buttons":[[("▶️ شروع گزارش",f"reportfixed:{owner_id}"),("⏹ پایان گزارش",f"reportstop:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "weather_commands": {"title":"آب و هوا","text":"آب و هوا\n\nاستفاده: هوا <نام شهر>","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "currency_commands": {"title":"نرخ ارز","text":"نرخ ارز\n\nاستفاده: ارز","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "info_commands": {"title":"اطلاعات کاربر","text":"اطلاعات کاربر\n\nریپلای روی کاربر و بزن: اطلاعات","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "ip_commands": {"title":"آی‌پی","text":"آی‌پی\n\nاستفاده: ip <address>","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "fakemail_commands": {"title":"ایمیل فیک","text":"ایمیل فیک\n\nاستفاده: ایمیل فیک","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "shorten_commands": {"title":"کوتاه کردن لینک","text":"کوتاه کردن لینک\n\nاستفاده: کوتاه <link>","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "qrcode_commands": {"title":"ساخت QR","text":"ساخت QR\n\nاستفاده: qr <متن/لینک>","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "backup_commands": {"title":"بکاپ چت","text":"بکاپ چت\n\nگرفتن خروجی از پیام‌های چت.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "location_commands": {"title":"لوکیشن فیک","text":"لوکیشن فیک\n\nارسال لوکیشن دلخواه.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "tools2_commands": {"title":"ابزارها ۲","text":"لینک‌یاب / گوگل و دیجی‌کالا\n\nجستجو و ابزارهای کمکی.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "media2_commands": {"title":"رسانه ۲","text":"شزام و ویس به متن\n\nتشخیص موزیک و تبدیل ویس به متن.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "games_commands": {"title":"تقلب","text":"تقلب\n\nدستورات بازی/تفریح.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "ai_commands": {"title":"هوش مصنوعی","text":f"هوش مصنوعی\n\nوضعیت: {on_off_fa(owner_id,'ai_mode')}\n\nپرسش: ai <سوال>","buttons":[[(f"هوش مصنوعی: {on_off_label(owner_id,'ai_mode')}",f"toggle:ai_mode:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "image_gen_commands": {"title":"تولید تصویر","text":"تولید تصویر\n\nاستفاده: imagine <prompt>","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "translate_commands": {"title":"ترجمه پیام","text":"ترجمه پیام\n\nریپلای + ترجمه","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "ocr_commands": {"title":"متن‌خوانی عکس","text":"متن‌خوانی عکس (OCR)\n\nریپلای روی عکس + ocr","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "song_commands": {"title":"سرچ آهنگ","text":"سرچ آهنگ\n\nآهنگ <نام>","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "sticker_commands": {"title":"ساخت استیکر","text":"ساخت استیکر\n\nریپلای روی عکس/ویدیو + استیکر","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "insta_commands": {"title":"دانلود اینستا","text":"دانلود اینستا\n\nارسال لینک اینستاگرام.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "youtube_commands": {"title":"دانلود یوتیوب","text":"دانلود یوتیوب\n\nیوتیوب <لینک>","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "video_tools_commands": {"title":"ویدیو مسیج / گیف","text":"ویدیو مسیج / گیف\n\nتبدیل ویدیو به ویدیو مسیج یا گیف.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "content_edit_commands": {"title":"محتوا","text":"محتوا\n\nویرایش محتوا/کپشن و ابزارهای رسانه.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "live_commands": {"title":"لایو و پخش ویس‌چت","text":"لایو و پخش ویس‌چت\n\nمدیریت پخش در ویس‌چت.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "tag_commands": {"title":"تگ گروهی","text":"تگ گروهی\n\nتگ <متن>\nتوقف تگ","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "stats_commands": {"title":"آمار کاربر","text":"آمار کاربر\n\nنمایش آمار فعالیت در گروه.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "rasad_commands": {"title":"رصد کاربر","text":"رصد کاربر\n\nریپلای + رصد","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "groupmgr_commands": {"title":"منیجر گروه","text":"منیجر گروه\n\nابزارهای مدیریت گروه.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "sender_commands": {"title":"سندر گروه","text":"سندر گروه\n\nارسال همگانی/فوروارد به چت‌ها.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "mychats_commands": {"title":"چنل ها و گروه های من","text":"چنل‌ها و گروه‌های من\n\nنمایش لیست چت‌ها.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "selfnl_commands": {"title":"دستور زبانی سلف","text":f"دستور زبانی سلف\n\nوضعیت: {on_off_fa(owner_id,'nl_commands')}","buttons":[[(f"دستور زبانی: {on_off_label(owner_id,'nl_commands')}",f"toggle:nl_commands:{owner_id}")],[("بازگشت",f"cmds_back:{owner_id}")]]},
        "filter_words_commands": {"title":"فیلتر کلمات","text":"فیلتر کلمات\n\nفیلتر <کلمه>\nحذف فیلتر <کلمه>\nلیست فیلتر","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
        "premium_channel_guide": {"title":"ایموجی پریمیوم چنل","text":"ایموجی پریمیوم چنل\n\nراهنمای فعال‌سازی ایموجی پریمیوم در چنل.","buttons":[[("بازگشت",f"cmds_back:{owner_id}")]]},
    }
    return defs.get(key, d)


def build_main_panel(owner_id: int, msg_key: str, close_nonce: str = "") -> Tuple[str, InlineKeyboardMarkup]:
    text = PANEL_TITLE
    exp = expanded_state.get(msg_key, set())
    kb = InlineKeyboardBuilder()
    for title, key, items in SECTIONS:
        is_exp = key in exp
        arrow = "▴" if is_exp else "▾"
        kb.button(text=f"{title} {arrow}", callback_data=f"sec_toggle:{owner_id}:{key}")
        kb.adjust(1)
        if is_exp:
            row_btns = []
            for label, cb_key, kind in items:
                kb.button(text=label, callback_data=f"{cb_key}:{owner_id}")
                row_btns.append(1)
            # adjust: the section header already added as 1; we need to add 2-per-row for items
            # easier to rebuild with adjust later
    # rebuild properly
    kb = InlineKeyboardBuilder()
    for title, key, items in SECTIONS:
        is_exp = key in exp
        arrow = "▴" if is_exp else "▾"
        kb.row(InlineKeyboardButton(text=f"{title} {arrow}", callback_data=f"sec_toggle:{owner_id}:{key}", style="primary"))
        if is_exp:
            buf = []
            for label, cb_key, kind in items:
                buf.append(InlineKeyboardButton(text=label, callback_data=f"{cb_key}:{owner_id}", style="success"))
                if len(buf) == 2:
                    kb.row(*buf)
                    buf = []
            if buf:
                kb.row(*buf)
    kb.row(
        InlineKeyboardButton(text="حساب کاربری", callback_data=f"account_info:{owner_id}", style="primary"),
    )
    if not close_nonce and not msg_key.startswith("inline:"):
        try:
            mid = _inline_message_number(msg_key)
            saved = json.loads(db.get_setting(owner_id, "panel_message_locations", "[]"))
            found = [x[2] for x in saved if isinstance(x, list) and len(x) == 3 and x[1] == mid]
            if len(found) == 1:
                close_nonce = found[0]
        except Exception:
            log.exception("Could not recover panel close token for %s", owner_id)
    close_data = f"close_panel:{owner_id}" + (f":{close_nonce}" if close_nonce else "")
    kb.row(InlineKeyboardButton(text="✕ بستن پنل", callback_data=close_data, style="danger"))
    return text, kb.as_markup()


def _btn_style(label: str, data: str) -> str:
    if "بازگشت" in label or "بستن" in label:
        return "danger"
    if "خاموش کردن همه" in label:
        return "danger"
    if "روشن کردن همه" in label:
        return "success"
    if data.startswith("toggle:") or data.startswith("seen_all:"):
        if "✓ ᴏɴ" in label or "روشن" in label:
            return "success"
        if "✗ ᴏꜰꜰ" in label or "خاموش" in label:
            return "primary"
    return "primary"


def build_submenu(owner_id: int, key: str) -> Tuple[str, InlineKeyboardMarkup]:
    d = submenu_def(owner_id, key)
    kb = InlineKeyboardBuilder()
    for row in d["buttons"]:
        btns = []
        for (label, data) in row:
            btns.append(InlineKeyboardButton(text=label, callback_data=data, style=_btn_style(label, data)))
        kb.row(*btns)
    return d["text"], kb.as_markup()


def build_account_info(owner_id: int) -> Tuple[str, InlineKeyboardMarkup]:
    text = (
        "حساب کاربری\n\n"
        f"آیدی عددی: {owner_id}\n"
        f"نام برند: {BRAND_NAME}\n"
        f"وضعیت سلف: فعال\n"
    )
    kb = InlineKeyboardBuilder()
    kb.row(InlineKeyboardButton(text="بازگشت", callback_data=f"cmds_back:{owner_id}", style="danger"))
    return text, kb.as_markup()


def find_menu_for_toggle(setting: str) -> Optional[str]:
    mapping = {
        "msg_font_on":"font_commands",
        "pv_lock_all":"lock_pv_commands","pv_lock_delete":"lock_pv_commands","pv_lock_clear_chat":"lock_pv_commands",
        "seen_ch":"auto_seen_commands","seen_gr":"auto_seen_commands","seen_pv":"auto_seen_commands","seen_bot":"auto_seen_commands",
        "save_del":"save_message_commands","save_edit":"save_message_commands","save_media":"save_message_commands",
        "always_online":"online_commands","typing_action":"typing_commands","anti_login":"antilogin_commands",
        "name_clock":"name_clock_commands","bio_clock":"bio_clock_commands","force_join":"force_join_commands","premium_emoji":"premium_emoji_commands",
        "auto_mew":"auto_mew_commands","auto_pishi":"auto_pishi_commands","auto_fish":"auto_fish_commands",
        "auto_reply":"auto_reply_commands","secretary":"secretary_commands","tabchi":"tabchi_commands","banner":"banner_commands",
        "first_comment":"first_comment_commands","auto_reaction":"reaction_commands","auto_reaction_big":"reaction_commands","font_mode":"font_commands","ai_mode":"ai_commands","nl_commands":"selfnl_commands",
    }
    return mapping.get(setting)


# ---------- MINES GAME ----------
def _ttt_check_winner(board):
    wins = [
        (0,1,2),(3,4,5),(6,7,8),
        (0,3,6),(1,4,7),(2,5,8),
        (0,4,8),(2,4,6),
    ]
    for a,b,c in wins:
        if board[a] and board[a] == board[b] == board[c]:
            return board[a]
    if all(board):
        return "draw"
    return None


def build_ttt_board(owner_id: int, game: dict):
    board = list(game.get("board", [""] * 9))
    status = game.get("status", "waiting")
    bet = int(game.get("bet", 0))
    p_x = game.get("player_x")
    p_o = game.get("player_o")
    turn = game.get("turn", "X")
    winner = game.get("winner")

    mark = {"X": "❌", "O": "🔵", "": "⠀"}

    if status == "waiting":
        text = (
            "🎮 بازی دوز (دو نفره)\n\n"
            f"💰 مبلغ شرط: {bet} الماس\n"
            f"👤 سازنده: {p_x}\n\n"
            "نفر دوم دکمه «پیوستن» رو بزنه تا بازی شروع بشه.\n"
            f"🏆 برنده: {bet * 2} الماس"
        )
        rows = [[
            _btn("✅ پیوستن", f"tjoin:{owner_id}", style="success"),
            _btn("❌ بستن", f"tclose:{owner_id}", style="danger"),
        ]]
        return text, InlineKeyboardMarkup(inline_keyboard=rows)

    # active or finished
    turn_name = "❌" if turn == "X" else "🔵"
    if status == "finished":
        if winner == "draw":
            result_line = "🤝 مساوی شد! شرط‌ها برگشت."
        elif winner == "X":
            result_line = f"🏆 برنده: ❌ ({p_x})\n💰 جایزه: {bet * 2} الماس"
        elif winner == "O":
            result_line = f"🏆 برنده: 🔵 ({p_o})\n💰 جایزه: {bet * 2} الماس"
        else:
            result_line = "بازی تمام شد."
        text = (
            "🎮 دوز (تمام شد)\n\n"
            f"❌ X: {p_x}\n"
            f"🔵 O: {p_o}\n"
            f"💰 شرط: {bet} الماس\n\n"
            f"{result_line}"
        )
    else:
        text = (
            "🎮 بازی دوز\n\n"
            f"❌ X: {p_x}\n"
            f"🔵 O: {p_o}\n"
            f"💰 شرط: {bet} | جایزه: {bet * 2}\n\n"
            f"نوبت: {turn_name}"
        )

    rows = []
    for r in range(3):
        btns = []
        for c in range(3):
            i = r * 3 + c
            val = board[i]
            label = mark.get(val, "⠀")
            if status == "finished" or val != "":
                cb = "noop"
            else:
                cb = f"tmove:{owner_id}:{i}"
            btns.append(InlineKeyboardButton(text=label, callback_data=cb))
        rows.append(btns)

    if status == "finished":
        rows.append([_btn("❌ بستن", f"tclose:{owner_id}", style="danger")])
    else:
        rows.append([_btn("❌ بستن (سازنده)", f"tclose:{owner_id}", style="danger")])

    return text, InlineKeyboardMarkup(inline_keyboard=rows)


def build_mines_board(owner_id: int, game: dict):
    bet = int(game.get("bet", 0))
    pot = float(game.get("pot", bet))
    revealed = set(int(x) for x in game.get("revealed", []))
    mine_index = int(game.get("mine_index", -1))
    over = bool(game.get("over", False))
    cashed = bool(game.get("cashout", False))

    pot_disp = int(pot) if float(pot).is_integer() else round(pot, 2)

    if over:
        if cashed:
            text = (
                "💰 برداشت انجام شد!\n\n"
                f"مبلغ شرط: {bet} الماس\n"
                f"مبلغ برداشت: {pot_disp} الماس\n\n"
                "✅ با موفقیت برداشت کردی."
            )
        else:
            text = (
                "💥💣 مین خوردی!\n\n"
                f"مبلغ شرط: {bet} الماس\n"
                "❌ الماس‌هات به فنا رفت!"
            )
    else:
        text = (
            "💣 بازی مین\n\n"
            f"مبلغ شرط: {bet} الماس\n"
            f"پات فعلی: {pot_disp} الماس\n\n"
            "یکی از خونه‌ها رو انتخاب کن.\n"
            "💎 الماس = پات × 1.2\n"
            "💥 مین = باخت"
        )

    rows = []
    for row in range(3):
        btns = []
        for col in range(3):
            idx = row * 3 + col
            if over:
                if idx == mine_index:
                    label = "💣"
                elif idx in revealed:
                    label = "💎"
                else:
                    label = "⠀"
                btns.append(InlineKeyboardButton(text=label, callback_data="noop"))
            else:
                if idx in revealed:
                    btns.append(InlineKeyboardButton(text="💎", callback_data="noop"))
                else:
                    btns.append(InlineKeyboardButton(text="⠀", callback_data=f"mine:{owner_id}:{idx}"))
        rows.append(btns)

    if not over:
        rows.append([_btn(f"💰 برداشت ({pot_disp})", f"mcash:{owner_id}", style="success")])
    else:
        rows.append([_btn("❌ بستن", f"mclose:{owner_id}", style="danger")])

    return text, InlineKeyboardMarkup(inline_keyboard=rows)


@router.callback_query(F.data.startswith("tjoin:"))
async def ttt_join(call: CallbackQuery):
    try:
        owner_id = int((call.data or "").split(":", 1)[1])
    except Exception:
        await call.answer("داده نامعتبر", show_alert=True)
        return
    uid = call.from_user.id
    raw = db.get_setting(owner_id, "ttt_game", "")
    if not raw:
        await call.answer("بازی پیدا نشد.", show_alert=True)
        return
    try:
        game = json.loads(raw)
    except Exception:
        await call.answer("خطا در بازی.", show_alert=True)
        return
    if game.get("status") != "waiting":
        await call.answer("این بازی در انتظار پیوستن نیست.", show_alert=True)
        return
    if uid == int(game.get("owner_id", 0)):
        await call.answer("خودت سازنده‌ای! باید یکی دیگه بپیونده.", show_alert=True)
        return

    bet = int(game.get("bet", 0))
    # deduct bet from joiner (non-admin)
    if uid not in ADMIN_IDS:
        bal = db.get_diamonds(uid, 100)
        if bal < bet:
            await call.answer(f"موجودی کافی نداری. موجودی: {bal}", show_alert=True)
            return
        db.add_diamonds(uid, -bet, default_diamonds=100)

    game["player_o"] = uid
    game["status"] = "active"
    game["turn"] = "X"
    db.set_setting(owner_id, "ttt_game", json.dumps(game, ensure_ascii=False))

    text, markup = build_ttt_board(owner_id, game)
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        elif call.message:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass
    await call.answer("✅ وارد بازی شدی! بازی شروع شد.", show_alert=False)


@router.callback_query(F.data.startswith("tmove:"))
async def ttt_move(call: CallbackQuery):
    try:
        parts = (call.data or "").split(":")
        owner_id = int(parts[1])
        idx = int(parts[2])
    except Exception:
        await call.answer("داده نامعتبر", show_alert=True)
        return
    uid = call.from_user.id
    raw = db.get_setting(owner_id, "ttt_game", "")
    if not raw:
        await call.answer("بازی پیدا نشد.", show_alert=True)
        return
    try:
        game = json.loads(raw)
    except Exception:
        await call.answer("خطا در بازی.", show_alert=True)
        return
    if game.get("status") != "active":
        await call.answer("این بازی فعاله نیست.", show_alert=True)
        return

    board = list(game.get("board", [""] * 9))
    turn = game.get("turn", "X")
    px = int(game.get("player_x"))
    po = game.get("player_o")
    po = int(po) if po is not None else None

    if turn == "X":
        if uid != px:
            await call.answer("نوبت تو نیست.", show_alert=True)
            return
        mark_sym = "X"
    else:
        if uid != po:
            await call.answer("نوبت تو نیست.", show_alert=True)
            return
        mark_sym = "O"

    if idx < 0 or idx > 8 or board[idx] != "":
        await call.answer("این خونه پره.", show_alert=True)
        return

    board[idx] = mark_sym
    game["board"] = board
    winner = _ttt_check_winner(board)

    if winner == "draw":
        game["status"] = "finished"
        game["winner"] = "draw"
        db.set_setting(owner_id, "ttt_game", json.dumps(game, ensure_ascii=False))
        # refund both
        bet = int(game.get("bet", 0))
        try:
            if px not in ADMIN_IDS:
                db.add_diamonds(px, bet, default_diamonds=100)
        except Exception:
            pass
        try:
            if po is not None and int(po) not in ADMIN_IDS:
                db.add_diamonds(int(po), bet, default_diamonds=100)
        except Exception:
            pass
        text, markup = build_ttt_board(owner_id, game)
        try:
            if call.inline_message_id:
                await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
            elif call.message:
                await call.message.edit_text(text, reply_markup=markup)
        except Exception:
            pass
        await call.answer("🤝 مساوی! شرط‌ها برگشت.", show_alert=True)
        return

    if winner in ("X", "O"):
        game["status"] = "finished"
        game["winner"] = winner
        db.set_setting(owner_id, "ttt_game", json.dumps(game, ensure_ascii=False))
        bet = int(game.get("bet", 0))
        win_id = px if winner == "X" else po
        try:
            if win_id is not None:
                db.add_diamonds(int(win_id), bet * 2, default_diamonds=100)
        except Exception:
            pass
        text, markup = build_ttt_board(owner_id, game)
        try:
            if call.inline_message_id:
                await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
            elif call.message:
                await call.message.edit_text(text, reply_markup=markup)
        except Exception:
            pass
        await call.answer(f"🏆 برنده شدی! {bet*2} الماس", show_alert=True)
        return

    # continue
    game["turn"] = "O" if turn == "X" else "X"
    db.set_setting(owner_id, "ttt_game", json.dumps(game, ensure_ascii=False))
    text, markup = build_ttt_board(owner_id, game)
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        elif call.message:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass
    await call.answer()


@router.callback_query(F.data.startswith("tclose:"))
async def ttt_close(call: CallbackQuery):
    try:
        owner_id = int((call.data or "").split(":", 1)[1])
    except Exception:
        await call.answer("داده نامعتبر", show_alert=True)
        return
    uid = call.from_user.id
    raw = db.get_setting(owner_id, "ttt_game", "")
    if not raw:
        # still allow creator to close message
        if uid == owner_id:
            try:
                if call.inline_message_id:
                    await call.bot.edit_message_text("🎮 بازی دوز بسته شد.", inline_message_id=call.inline_message_id, reply_markup=None)
                elif call.message:
                    await call.message.edit_text("🎮 بازی دوز بسته شد.", reply_markup=None)
            except Exception:
                pass
            await call.answer("بسته شد")
        else:
            await call.answer("بازی پیدا نشد.", show_alert=True)
        return
    try:
        game = json.loads(raw)
    except Exception:
        game = {}

    # only creator can close
    if uid != int(game.get("owner_id", owner_id)):
        await call.answer("فقط سازنده می‌تونه ببنده.", show_alert=True)
        return

    status = game.get("status")
    bet = int(game.get("bet", 0))

    # refund if waiting or active (cancel)
    if status == "waiting":
        try:
            if int(game.get("player_x", owner_id)) not in ADMIN_IDS:
                db.add_diamonds(int(game.get("player_x", owner_id)), bet, default_diamonds=100)
        except Exception:
            pass
    elif status == "active":
        # refund both on cancel
        px = int(game.get("player_x", owner_id))
        po = game.get("player_o")
        try:
            if px not in ADMIN_IDS:
                db.add_diamonds(px, bet, default_diamonds=100)
        except Exception:
            pass
        if po is not None:
            try:
                if int(po) not in ADMIN_IDS:
                    db.add_diamonds(int(po), bet, default_diamonds=100)
            except Exception:
                pass

    game["status"] = "finished"
    game["winner"] = "cancelled"
    db.set_setting(owner_id, "ttt_game", json.dumps(game, ensure_ascii=False))

    try:
        if call.inline_message_id:
            await call.bot.edit_message_text("🎮 بازی دوز بسته شد.", inline_message_id=call.inline_message_id, reply_markup=None)
        elif call.message:
            await call.message.edit_text("🎮 بازی دوز بسته شد.", reply_markup=None)
    except Exception:
        pass
    await call.answer("بسته شد")


@router.callback_query(F.data.startswith("mine:"))
async def mine_pick(call: CallbackQuery):
    try:
        parts = (call.data or "").split(":")
        owner_id = int(parts[1])
        idx = int(parts[2])
    except Exception:
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این بازی مال تو نیست.", show_alert=True)
        return

    raw = db.get_setting(owner_id, "mines_game", "")
    if not raw:
        await call.answer("بازی پیدا نشد.", show_alert=True)
        return
    try:
        game = json.loads(raw)
    except Exception:
        await call.answer("خطا در بازی.", show_alert=True)
        return

    if not game.get("active") or game.get("over"):
        await call.answer("این بازی تموم شده.", show_alert=True)
        return

    revealed = [int(x) for x in game.get("revealed", [])]
    mine_index = int(game.get("mine_index", -1))
    if idx in revealed:
        await call.answer("قبلاً انتخاب شده.", show_alert=False)
        return

    if idx == mine_index:
        game["over"] = True
        game["active"] = False
        game["cashout"] = False
        game["revealed"] = revealed
        db.set_setting(owner_id, "mines_game", json.dumps(game, ensure_ascii=False))
        text, markup = build_mines_board(owner_id, game)
        try:
            if call.inline_message_id:
                await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
            elif call.message:
                await call.message.edit_text(text, reply_markup=markup)
        except Exception:
            pass
        await call.answer("💥 مین خوردی! باختی.", show_alert=True)
        return

    # safe pick
    revealed.append(idx)
    game["revealed"] = revealed
    pot = round(float(game.get("pot", game.get("bet", 0))) * 1.2, 2)
    game["pot"] = pot
    pot_disp = int(pot) if float(pot).is_integer() else pot

    # auto cashout if all safe cells found
    if len(revealed) >= 8:
        game["over"] = True
        game["active"] = False
        game["cashout"] = True
        db.set_setting(owner_id, "mines_game", json.dumps(game, ensure_ascii=False))
        try:
            db.add_diamonds(owner_id, int(pot), default_diamonds=100)
        except Exception:
            pass
        text, markup = build_mines_board(owner_id, game)
        try:
            if call.inline_message_id:
                await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
            elif call.message:
                await call.message.edit_text(text, reply_markup=markup)
        except Exception:
            pass
        await call.answer(f"💎 همه رو بردی! برداشت: {int(pot)}", show_alert=True)
        return

    db.set_setting(owner_id, "mines_game", json.dumps(game, ensure_ascii=False))
    text, markup = build_mines_board(owner_id, game)
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        elif call.message:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass
    await call.answer(f"💎 الماس! پات: {pot_disp}", show_alert=False)


@router.callback_query(F.data.startswith("mcash:"))
async def mine_cash(call: CallbackQuery):
    try:
        owner_id = int((call.data or "").split(":", 1)[1])
    except Exception:
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این بازی مال تو نیست.", show_alert=True)
        return

    raw = db.get_setting(owner_id, "mines_game", "")
    if not raw:
        await call.answer("بازی پیدا نشد.", show_alert=True)
        return
    try:
        game = json.loads(raw)
    except Exception:
        await call.answer("خطا در بازی.", show_alert=True)
        return

    if not game.get("active") or game.get("over"):
        await call.answer("این بازی تموم شده.", show_alert=True)
        return

    pot = float(game.get("pot", game.get("bet", 0)))
    pot_int = max(0, int(pot))
    game["over"] = True
    game["active"] = False
    game["cashout"] = True
    game["pot"] = pot_int
    db.set_setting(owner_id, "mines_game", json.dumps(game, ensure_ascii=False))
    try:
        db.add_diamonds(owner_id, pot_int, default_diamonds=100)
    except Exception:
        pass
    text, markup = build_mines_board(owner_id, game)
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        elif call.message:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass
    await call.answer(f"💰 برداشت شد: {pot_int} الماس", show_alert=True)


# legacy handlers for old messages
@router.callback_query(F.data.startswith("minepick"))
async def mine_pick_legacy(call: CallbackQuery):
    data = (call.data or "").replace("minepick_", "minepick:").replace("minepick:", "mine:")
    try:
        parts = data.split(":")
        owner_id = int(parts[1])
        idx = int(parts[2])
    except Exception:
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این بازی مال تو نیست.", show_alert=True)
        return
    raw = db.get_setting(owner_id, "mines_game", "")
    if not raw:
        await call.answer("بازی پیدا نشد.", show_alert=True)
        return
    try:
        game = json.loads(raw)
    except Exception:
        await call.answer("خطا در بازی.", show_alert=True)
        return
    if not game.get("active") or game.get("over"):
        await call.answer("این بازی تموم شده.", show_alert=True)
        return
    revealed = [int(x) for x in game.get("revealed", [])]
    mine_index = int(game.get("mine_index", -1))
    if idx in revealed:
        await call.answer("قبلاً انتخاب شده.", show_alert=False)
        return
    if idx == mine_index:
        game["over"] = True
        game["active"] = False
        game["cashout"] = False
        game["revealed"] = revealed
        db.set_setting(owner_id, "mines_game", json.dumps(game, ensure_ascii=False))
        text, markup = build_mines_board(owner_id, game)
        try:
            if call.inline_message_id:
                await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
            elif call.message:
                await call.message.edit_text(text, reply_markup=markup)
        except Exception:
            pass
        await call.answer("💥 مین خوردی! باختی.", show_alert=True)
        return
    revealed.append(idx)
    game["revealed"] = revealed
    pot = round(float(game.get("pot", game.get("bet", 0))) * 1.2, 2)
    game["pot"] = pot
    pot_disp = int(pot) if float(pot).is_integer() else pot
    if len(revealed) >= 8:
        game["over"] = True
        game["active"] = False
        game["cashout"] = True
        db.set_setting(owner_id, "mines_game", json.dumps(game, ensure_ascii=False))
        try:
            db.add_diamonds(owner_id, int(pot), default_diamonds=100)
        except Exception:
            pass
        text, markup = build_mines_board(owner_id, game)
        try:
            if call.inline_message_id:
                await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
            elif call.message:
                await call.message.edit_text(text, reply_markup=markup)
        except Exception:
            pass
        await call.answer(f"💎 همه رو بردی! برداشت: {int(pot)}", show_alert=True)
        return
    db.set_setting(owner_id, "mines_game", json.dumps(game, ensure_ascii=False))
    text, markup = build_mines_board(owner_id, game)
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        elif call.message:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass
    await call.answer(f"💎 الماس! پات: {pot_disp}", show_alert=False)


@router.callback_query(F.data.startswith("minecash"))
async def mine_cash_legacy(call: CallbackQuery):
    data = (call.data or "").replace("minecash_", "minecash:")
    try:
        owner_id = int(data.split(":", 1)[1])
    except Exception:
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این بازی مال تو نیست.", show_alert=True)
        return
    raw = db.get_setting(owner_id, "mines_game", "")
    if not raw:
        await call.answer("بازی پیدا نشد.", show_alert=True)
        return
    try:
        game = json.loads(raw)
    except Exception:
        await call.answer("خطا در بازی.", show_alert=True)
        return
    if not game.get("active") or game.get("over"):
        await call.answer("این بازی تموم شده.", show_alert=True)
        return
    pot = float(game.get("pot", game.get("bet", 0)))
    pot_int = max(0, int(pot))
    game["over"] = True
    game["active"] = False
    game["cashout"] = True
    game["pot"] = pot_int
    db.set_setting(owner_id, "mines_game", json.dumps(game, ensure_ascii=False))
    try:
        db.add_diamonds(owner_id, pot_int, default_diamonds=100)
    except Exception:
        pass
    text, markup = build_mines_board(owner_id, game)
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        elif call.message:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass
    await call.answer(f"💰 برداشت شد: {pot_int} الماس", show_alert=True)


@router.callback_query(F.data.startswith("mclose:"))
async def mine_close(call: CallbackQuery):
    try:
        owner_id = int((call.data or "").split(":", 1)[1])
    except Exception:
        owner_id = None
    if owner_id is not None and call.from_user.id != owner_id:
        await call.answer("این بازی مال تو نیست.", show_alert=True)
        return
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text("🎮 بازی مین بسته شد.", inline_message_id=call.inline_message_id, reply_markup=None)
        elif call.message:
            await call.message.edit_text("🎮 بازی مین بسته شد.", reply_markup=None)
    except Exception:
        pass
    try:
        await call.answer("بسته شد")
    except Exception:
        pass


@router.callback_query(F.data.startswith("mineclose"))
async def mine_close_legacy(call: CallbackQuery):
    try:
        owner_id = None
        raw = (call.data or "").replace("mineclose_", "mineclose:")
        try:
            owner_id = int(raw.split(":", 1)[1])
        except Exception:
            owner_id = None
        if owner_id is not None and call.from_user.id != owner_id:
            await call.answer("این بازی مال تو نیست.", show_alert=True)
            return
        try:
            if call.inline_message_id:
                await call.bot.edit_message_text("🎮 بازی مین بسته شد.", inline_message_id=call.inline_message_id, reply_markup=None)
            elif call.message:
                await call.message.edit_text("🎮 بازی مین بسته شد.", reply_markup=None)
        except Exception:
            pass
        await call.answer("بسته شد")
    except Exception:
        try:
            await call.answer()
        except Exception:
            pass


# ---------- PANEL (inline + callbacks) ----------
import os as _os
from aiogram.types import InlineQuery, InlineQueryResultArticle, InputTextMessageContent, InlineQueryResultPhoto, InlineQueryResultCachedPhoto, MessageEntity


# cache uploaded panel photo file_id
_panel_photo_cache = {"file_id": None}


@router.inline_query()
async def inline_panel(query: InlineQuery):
    q = (query.query or "").strip()
    if q.startswith("premoji:"):
        try:
            parts = q.split(":", 2)
            owner_id = int(parts[1]) if len(parts) > 1 else query.from_user.id
            payload_raw = db.get_setting(owner_id, "premium_inline_payload", "")
            if not payload_raw:
                await query.answer([], cache_time=1, is_personal=True)
                return
            payload = json.loads(payload_raw)
            text = payload.get("text", "")
            ent_list = []
            for e in payload.get("entities", []):
                try:
                    et = e.get("type", "custom_emoji")
                    if et == "custom_emoji":
                        ent_list.append(MessageEntity(type="custom_emoji", offset=int(e["offset"]), length=int(e["length"]), custom_emoji_id=str(e["document_id"])))
                    elif et in ("bold","italic","underline","strikethrough","spoiler","code","pre"):
                        ent_list.append(MessageEntity(type=et, offset=int(e["offset"]), length=int(e["length"])))
                    else:
                        # best effort
                        if "document_id" in e:
                            ent_list.append(MessageEntity(type="custom_emoji", offset=int(e["offset"]), length=int(e["length"]), custom_emoji_id=str(e["document_id"])))
                        else:
                            ent_list.append(MessageEntity(type=et, offset=int(e["offset"]), length=int(e["length"])))
                except Exception:
                    pass
            results = [
                InlineQueryResultArticle(
                    id=f"premoji_{owner_id}_{int(time.time())}",
                    title="Premium Emoji",
                    description=text[:60],
                    input_message_content=InputTextMessageContent(
                        message_text=text,
                        entities=ent_list or None,
                    ),
                )
            ]
            await query.answer(results, cache_time=1, is_personal=True)
            return
        except Exception:
            try:
                await query.answer([], cache_time=1, is_personal=True)
            except Exception:
                pass
            return

    if q.startswith("ttt:"):
        try:
            parts = q.split(":", 2)
            owner_id = int(parts[1]) if len(parts) > 1 else query.from_user.id
            raw = db.get_setting(owner_id, "ttt_game", "")
            if not raw:
                await query.answer([], cache_time=1, is_personal=True)
                return
            game = json.loads(raw)
            text, markup = build_ttt_board(owner_id, game)
            results = [InlineQueryResultArticle(
                id=f"ttt_{owner_id}_{int(time.time())}",
                title="دوز دو نفره",
                description=f"شرط: {game.get('bet',0)}",
                input_message_content=InputTextMessageContent(message_text=text),
                reply_markup=markup,
            )]
            await query.answer(results, cache_time=1, is_personal=True)
            return
        except Exception:
            try:
                await query.answer([], cache_time=1, is_personal=True)
            except Exception:
                pass
            return

    if q.startswith("mines:"):
        try:
            parts = q.split(":", 2)
            owner_id = int(parts[1]) if len(parts) > 1 else query.from_user.id
            raw = db.get_setting(owner_id, "mines_game", "")
            if not raw:
                await query.answer([], cache_time=1, is_personal=True)
                return
            game = json.loads(raw)
            text, markup = build_mines_board(owner_id, game)
            results = [InlineQueryResultArticle(
                id=f"mines_{owner_id}_{int(time.time())}",
                title="بازی مین",
                description=f"شرط: {game.get('bet',0)}",
                input_message_content=InputTextMessageContent(message_text=text),
                reply_markup=markup,
            )]
            await query.answer(results, cache_time=1, is_personal=True)
            return
        except Exception:
            try:
                await query.answer([], cache_time=1, is_personal=True)
            except Exception:
                pass
            return

    owner_id = query.from_user.id
    msg_key = f"inline:{owner_id}"
    expanded_state.setdefault(msg_key, set())
    nonce = q.split(":", 1)[1] if q.startswith("panel:") else ""
    if not (nonce.isalnum() and len(nonce) <= 16):
        nonce = ""
    text, markup = build_main_panel(owner_id, msg_key, close_nonce=nonce)

    results = []
    # 1) Public URL (best for inline photo)
    panel_url = PANEL_IMAGE_URL
    if panel_url:
        results.append(
            InlineQueryResultPhoto(
                id="king_panel",
                photo_url=panel_url,
                thumbnail_url=panel_url,
                title=PANEL_TITLE,
                description="پنل KING",
                caption=text,
                reply_markup=markup,
            )
        )
        await query.answer(results, cache_time=1, is_personal=True)
        return

    # 2) Cached file_id
    if _panel_photo_cache.get("file_id"):
        results.append(
            InlineQueryResultCachedPhoto(
                id="king_panel_cached",
                photo_file_id=_panel_photo_cache["file_id"],
                title=PANEL_TITLE,
                description="پنل KING",
                caption=text,
                reply_markup=markup,
            )
        )
        await query.answer(results, cache_time=1, is_personal=True)
        return

    # 3) Fallback: text article (buttons work, no photo)
    # To get photo in inline mode set PANEL_IMAGE_URL in .env
    results.append(
        InlineQueryResultArticle(
            id="king_panel_text",
            title=PANEL_TITLE,
            description="باز کردن پنل KING (برای عکس، PANEL_IMAGE_URL را تنظیم کنید)",
            input_message_content=InputTextMessageContent(message_text=text),
            reply_markup=markup,
        )
    )
    await query.answer(results, cache_time=1, is_personal=True)


@router.callback_query(F.data.startswith("sec_toggle:"))
async def cb_sec_toggle(call: CallbackQuery):
    try:
        _, uid_s, section = call.data.split(":", 2)
        owner_id = int(uid_s)
    except Exception:
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    msg_key = call.inline_message_id or (str(call.message.message_id) if call.message else str(call.from_user.id))
    st = expanded_state.setdefault(msg_key, set())
    if section in st:
        st.remove(section)
        await call.answer("بخش بسته شد")
    else:
        st.add(section)
        sec_name = SECTION_MAP.get(section, (section,))[0]
        await call.answer(f"بخش {sec_name} باز شد")
    text, markup = build_main_panel(owner_id, msg_key)
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        else:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass


@router.callback_query(F.data.startswith("cmds_back:"))
async def cb_cmds_back(call: CallbackQuery):
    uid_s = call.data.split(":", 1)[1]
    owner_id = int(uid_s)
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    msg_key = call.inline_message_id or (str(call.message.message_id) if call.message else str(call.from_user.id))
    expanded_state.setdefault(msg_key, set())
    text, markup = build_main_panel(owner_id, msg_key)
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        else:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass
    await call.answer("برگشتی به پنل اصلی")


def _inline_message_number(inline_id: str) -> Optional[int]:
    """Extract the message number from either Telegram inline ID format."""
    try:
        raw = base64.urlsafe_b64decode(inline_id + "=" * (-len(inline_id) % 4))
        if len(raw) == 20:
            return struct.unpack("<iiiq", raw)[1]
        if len(raw) == 24:
            return struct.unpack("<iqiq", raw)[2]
    except (ValueError, TypeError, struct.error):
        pass
    return None


@router.callback_query(F.data.startswith("close_panel:"))
async def cb_close_panel(call: CallbackQuery):
    try:
        parts = call.data.split(":")
        owner_id = int(parts[1])
        nonce = parts[2] if len(parts) == 3 else ""
        if len(parts) not in (2, 3):
            raise ValueError("invalid callback")
    except (ValueError, IndexError):
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    try:
        if not call.inline_message_id:
            if call.message.photo:
                await call.message.edit_caption(caption="پنل بسته شد.", reply_markup=None)
            else:
                await call.message.edit_text("پنل بسته شد.", reply_markup=None)
            await call.answer("پنل بسته شد")
            await asyncio.sleep(0.5)
            await call.message.delete()
        else:
            inst = manager.get_instance(owner_id) if manager is not None else None
            if not inst or not inst.running or not inst.client:
                raise RuntimeError("selfbot is not running")
            locations = json.loads(db.get_setting(owner_id, "panel_message_locations", "[]"))
            if nonce:
                matches = [x for x in locations if isinstance(x, list) and len(x) == 3 and x[2] == nonce]
            else:
                message_id = _inline_message_number(call.inline_message_id)
                matches = [x for x in locations if isinstance(x, list) and len(x) >= 2 and x[1] == message_id]
            if len(matches) != 1:
                raise RuntimeError("panel location missing or ambiguous; open a fresh panel")
            entry = matches[0]
            chat_id, message_id = entry[:2]
            msg = await inst.client.get_messages(chat_id, ids=message_id) if message_id else None
            if not msg and nonce:
                # The inline send can succeed without returning its Message.
                # Find this panel by its unique, owner-specific close button.
                expected = call.data.encode()
                async for candidate in inst.client.iter_messages(chat_id, limit=100):
                    rows = getattr(getattr(candidate, "reply_markup", None), "rows", []) or []
                    if any(getattr(b, "data", None) == expected for row in rows for b in row.buttons):
                        msg = candidate
                        message_id = candidate.id
                        break
            if not msg:
                raise RuntimeError("panel message not found in its recorded chat")
            # The owner-scoped random token was stored before sending. For old
            # callbacks without a token, require an exact button match too.
            if not nonce:
                rows = getattr(getattr(msg, "reply_markup", None), "rows", []) or []
                if not any(getattr(b, "data", None) == call.data.encode() for row in rows for b in row.buttons):
                    raise RuntimeError("old panel button did not match recorded message")
            # Always answer promptly; changing a photo caption or text can fail
            # independently, but that must not prevent deleting the panel.
            await call.answer("پنل بسته شد")
            try:
                if getattr(msg, "media", None):
                    await call.bot.edit_message_caption(caption="پنل بسته شد.", inline_message_id=call.inline_message_id, reply_markup=None)
                else:
                    await call.bot.edit_message_text("پنل بسته شد.", inline_message_id=call.inline_message_id, reply_markup=None)
            except Exception:
                log.exception("Could not update panel close notice for %s", owner_id)
            await asyncio.sleep(0.5)
            await inst.client.delete_messages(chat_id, [message_id])
            locations = [x for x in locations if x != entry]
            db.set_setting(owner_id, "panel_message_locations", json.dumps(locations))
        expanded_state.pop(call.inline_message_id or str(call.message.message_id), None)
    except Exception as exc:
        log.exception("Could not close panel for %s: %s", owner_id, exc)
        try:
            await call.answer("پنل پاک نشد؛ دوباره با .پنل باز کن.", show_alert=True)
        except Exception:
            pass


@router.callback_query(F.data.startswith("account_info:"))
async def cb_account_info_panel(call: CallbackQuery):
    uid_s = call.data.split(":", 1)[1]
    owner_id = int(uid_s)
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    text, markup = build_account_info(owner_id)
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        else:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass
    await call.answer()


async def _ask_in_panel_chat(call: CallbackQuery, owner_id: int, field: str, prompt: str) -> bool:
    """Send a reply prompt from the selfbot in the panel's chat."""
    inst = manager.get_instance(owner_id) if manager is not None else None
    if not inst or not inst.running or not inst.client:
        await call.answer("سلف فعال نیست.", show_alert=True)
        return False
    try:
        if call.inline_message_id:
            mid = _inline_message_number(call.inline_message_id)
            locations = json.loads(db.get_setting(owner_id, "panel_message_locations", "[]"))
            if not isinstance(locations, list):
                raise ValueError("panel location list is invalid")
            # The saved Telegram message id and chat are authoritative.  The
            # user account may not receive a copy of inline keyboard markup,
            # so do not require get_messages() to expose callback buttons.
            known = list(dict.fromkeys(
                (entry[0], entry[1]) for entry in locations
                if isinstance(entry, list) and len(entry) >= 2
                and isinstance(entry[0], int) and mid and entry[1] == mid
            ))
            if len(known) == 1:
                chat_id, panel_id = known[0]
            else:
                # If sending the inline result returned no message ID, locate
                # it in recorded chats by the exact owner-scoped button data.
                matches = []
                chats = list(dict.fromkeys(entry[0] for entry in locations
                    if isinstance(entry, list) and len(entry) >= 2 and isinstance(entry[0], int)))
                for chat in chats:
                    try:
                        async for msg in inst.client.iter_messages(chat, limit=100):
                            rows = getattr(getattr(msg, "reply_markup", None), "rows", []) or []
                            if any(getattr(button, "data", None) == call.data.encode() for row in rows for button in row.buttons):
                                if mid is None or msg.id == mid:
                                    matches.append((chat, msg.id))
                    except Exception as exc:
                        log.warning("Panel search failed for %s chat %s: %s", owner_id, chat, exc)
                matches = list(dict.fromkeys(matches))
                if len(matches) != 1:
                    raise ValueError("panel location missing or ambiguous")
                chat_id, panel_id = matches[0]
        else:
            chat_id, panel_id = call.message.chat.id, call.message.message_id
        sent = await inst.client.send_message(chat_id, prompt + "\nروی همین پیام ریپلای کن؛ برای لغو «لغو» بفرست.", reply_to=panel_id, parse_mode=None)
        if not sent or not sent.id:
            raise ValueError("prompt message not returned")
        inst._panel_prompts[(chat_id, sent.id)] = field
        await call.answer("روی پیام تنظیم ریپلای کن")
        return True
    except Exception as exc:
        log.warning("Cannot send panel reply prompt for %s: %s", owner_id, exc)
        await call.answer("تنظیم در این چت باز نشد؛ با پنل یک پنل جدید بساز.", show_alert=True)
        return False


_report_tasks: Dict[int, asyncio.Task] = {}


@router.callback_query(F.data.startswith("reportfixed:"))
async def cb_report_fixed(call: CallbackQuery):
    try:
        owner_id = int(call.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    inst = manager.get_instance(owner_id) if manager is not None else None
    if not inst or not inst.running or not inst.client:
        await call.answer("سلف فعال نیست.", show_alert=True)
        return
    current = _report_tasks.get(owner_id)
    if current and not current.done():
        await call.answer("گزارش‌ها در حال ارسال هستند.")
        return
    from telethon.tl.functions.messages import ReportRequest
    from telethon.tl.types import ReportResultChooseOption, ReportResultAddComment, ReportResultReported

    async def send_reports():
        target = "@DoubleyourPolkadddott"
        description = "Owner this Channel is Scammer"
        confirmed = 0
        reason = "⏹ ارسال متوقف شد."
        try:
            peer = await inst.client.get_input_entity(target)
            # Actual message IDs, not guessed or fabricated.
            messages = [msg async for msg in inst.client.iter_messages(peer, limit=5)]
            ids = [msg.id for msg in messages if getattr(msg, "id", None)]
            if len(ids) < 5:
                raise RuntimeError("کمتر از پنج پیام قابل دسترسی در کانال است")
            while inst.running:
                option = b""
                stage = 0
                for _ in range(8):
                    result = await inst.client(ReportRequest(peer=peer, id=ids, option=option, message=description))
                    if isinstance(result, ReportResultReported):
                        if stage < 2:
                            raise RuntimeError("تلگرام مسیر دلخواه کلاهبرداری را تأیید نکرد")
                        confirmed += 1
                        break
                    if isinstance(result, ReportResultAddComment):
                        option = result.option
                        continue
                    if isinstance(result, ReportResultChooseOption):
                        selected = None
                        for candidate in result.options:
                            title = candidate.text.casefold().replace("ي", "ی").replace("ك", "ک")
                            if stage == 0 and ("scam" in title or "fraud" in title or "کلاهبردار" in title or "تقلب" in title):
                                selected = candidate
                                break
                            if stage == 1 and (("financial" in title and ("misleading" in title or "unrealistic" in title or "false" in title or "deceptive" in title)) or ("مالی" in title and ("فریب" in title or "غیرواقع" in title or "گمراه" in title))):
                                selected = candidate
                                break
                        if selected is None:
                            raise RuntimeError(f"گزینه درخواستی در مرحله {stage + 1} در پاسخ تلگرام وجود ندارد")
                        option = selected.option
                        stage += 1
                        continue
                    raise RuntimeError("پاسخ ناشناخته از تلگرام")
                else:
                    raise RuntimeError("فرآیند گزارش تکمیل نشد")
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            reason = "⏹ با دکمه پایان متوقف شد؛ وضعیت درخواست در حال ارسال ممکن است نامشخص باشد."
        except Exception as exc:
            log.warning("Channel reports stopped for %s: %s", owner_id, exc)
            reason = f"❌ ارسال متوقف شد: {str(exc)[:200]}"
        finally:
            try:
                await call.bot.send_message(owner_id, f"{reason}\nتعداد گزارش‌های تأییدشده تلگرام: {confirmed}")
            except Exception:
                log.exception("Could not deliver report results to %s", owner_id)
    task = asyncio.create_task(send_reports())
    _report_tasks[owner_id] = task
    def cleanup(done):
        if _report_tasks.get(owner_id) is done:
            _report_tasks.pop(owner_id, None)
    task.add_done_callback(cleanup)
    await call.answer("ارسال گزارش‌ها شروع شد")


@router.callback_query(F.data.startswith("reportstop:"))
async def cb_report_stop(call: CallbackQuery):
    try:
        owner_id = int(call.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    task = _report_tasks.get(owner_id)
    if not task or task.done():
        await call.answer("ارسالی در حال اجرا نیست.")
        return
    task.cancel()
    await call.answer("درخواست توقف ارسال شد")


@router.callback_query(F.data.startswith("spamset:"))
async def cb_spam_set(call: CallbackQuery, state: FSMContext):
    try:
        _, field, uid = call.data.split(":")
        owner_id = int(uid)
        if field not in ("target", "text", "count", "delay"):
            raise ValueError("invalid field")
    except (ValueError, TypeError):
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    prompts = {"target": "آیدی فرد یا گروه را بفرست (مثل @username یا آیدی عددی شناخته‌شده).", "text": "متن پیام را بفرست.", "count": "تعداد پیام را به صورت عدد صحیح مثبت بفرست.", "delay": "فاصله بین پیام‌ها را به ثانیه بفرست؛ مثلاً ۰، ۰.۵ یا ۲."}
    await _ask_in_panel_chat(call, owner_id, "spam_" + field, prompts[field])


@router.message(SpamSetup.waiting_value)
async def spam_setting_receive(message: Message, state: FSMContext):
    data = await state.get_data()
    if message.chat.type != "private" or data.get("owner_id") != message.from_user.id:
        return
    text = (message.text or "").strip()
    if text in ("/cancel", "لغو"):
        await state.clear()
        await message.answer("لغو شد.")
        return
    field = data.get("spam_field")
    if field not in ("target", "text", "count", "delay"):
        await state.clear()
        return
    if not text or len(text) > (3000 if field == "text" else 128):
        await message.answer("مقدار معتبر و غیرخالی بفرست.")
        return
    if field == "count":
        normalized = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "01234567890123456789"))
        if not normalized.isascii() or not normalized.isdigit() or int(normalized) < 1:
            await message.answer("تعداد باید عدد صحیح مثبت باشد.")
            return
        text = str(int(normalized))
    if field == "delay":
        normalized = text.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩٫", "01234567890123456789."))
        try:
            delay = float(normalized)
            if not math.isfinite(delay) or delay < 0:
                raise ValueError("invalid delay")
        except ValueError:
            await message.answer("فاصله باید عدد غیرمنفی و معتبر به ثانیه باشد.")
            return
        text = str(delay)
    if field == "target" and any(c.isspace() for c in text):
        await message.answer("فقط یک آیدی فرد یا گروه بفرست.")
        return
    db.set_setting(message.from_user.id, "spam_" + field, text)
    await state.clear()
    await message.answer("✅ ذخیره شد. به بخش اسپم برگرد و شروع را بزن.")


@router.callback_query(F.data.startswith("spamstart:"))
async def cb_spam_start(call: CallbackQuery):
    try:
        owner_id = int(call.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    if manager is None:
        await call.answer("سلف فعال نیست.", show_alert=True)
        return
    target = db.get_setting(owner_id, "spam_target", "").strip()
    text = db.get_setting(owner_id, "spam_text", "").strip()
    count = db.get_setting(owner_id, "spam_count", "").strip()
    delay_text = db.get_setting(owner_id, "spam_delay", "2").strip()
    try:
        delay = float(delay_text)
        if not math.isfinite(delay) or delay < 0:
            raise ValueError("invalid delay")
    except ValueError:
        await call.answer("فاصله معتبر را تنظیم کن.", show_alert=True)
        return
    if not target or not text or not count.isascii() or not count.isdigit() or int(count) < 1:
        await call.answer("اول مقصد، متن و تعداد معتبر را تنظیم کن.", show_alert=True)
        return
    ok, note = manager.start_repeated_send(owner_id, target, text, int(count), call.bot, delay)
    await call.answer(note, show_alert=not ok)


@router.callback_query(F.data.startswith("spamstop:"))
async def cb_spam_stop(call: CallbackQuery):
    try:
        owner_id = int(call.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    stopped = manager is not None and manager.cancel_repeated_send(owner_id)
    await call.answer("درخواست توقف ارسال شد" if stopped else "ارسالی در حال اجرا نیست.")


@router.callback_query(F.data.startswith("secretary_text:"))
async def cb_secretary_text(call: CallbackQuery, state: FSMContext):
    try:
        owner_id = int(call.data.split(":", 1)[1])
    except (ValueError, IndexError):
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    await _ask_in_panel_chat(call, owner_id, "secretary_text", "✏️ متن دلخواه منشی را بفرست.")


@router.message(SecretarySetup.waiting_text)
async def secretary_text_receive(message: Message, state: FSMContext):
    if message.chat.type != "private":
        return
    data = await state.get_data()
    if data.get("owner_id") != message.from_user.id:
        return
    text = (message.text or "").strip()
    if text in ("/cancel", "لغو"):
        await state.clear()
        await message.answer("لغو شد.")
        return
    if not text or len(text) > 3000:
        await message.answer("یک متن بین ۱ تا ۳۰۰۰ نویسه بفرست.")
        return
    db.set_setting(message.from_user.id, "secretary_text", text)
    await state.clear()
    await message.answer("✅ متن منشی ذخیره شد و از پیام بعدی اعمال می‌شود.")


@router.callback_query(F.data.startswith("set_reaction_emoji:"))
async def cb_set_reaction_emoji(call: CallbackQuery, state: FSMContext):
    owner_id = int(call.data.split(":", 1)[1])
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    await _ask_in_panel_chat(call, owner_id, "reaction_emoji", "ایموجی ری‌اکشن را بفرست، مثلاً ❤️ یا 🔥.")


@router.callback_query(F.data.startswith("fn:"))
async def cb_set_font(call: CallbackQuery):
    # fn:<target>:<font>:<owner_id>[:ret]
    try:
        parts = call.data.split(":")
        # parts: ['fn', target, font_key, uid, maybe_ret]
        if len(parts) == 5:
            _, target, font_key, uid_s, ret = parts
        elif len(parts) == 4:
            _, target, font_key, uid_s = parts
            ret = ""
        else:
            raise ValueError("bad parts")
        owner_id = int(uid_s)
    except Exception:
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    if target not in ("name", "bio", "msg"):
        await call.answer("نامعتبر", show_alert=True)
        return
    if font_key not in {key for key, _ in FONT_LIST} | {"off"}:
        await call.answer("فونت نامعتبر است", show_alert=True)
        return
    key_map = {"name": "name_font", "bio": "bio_font", "msg": "msg_font"}
    db.set_setting(owner_id, key_map[target], font_key)

    # For message font: auto-enable when a font is picked, auto-disable on off
    if target == "msg":
        db.set_setting(owner_id, "msg_font_on", "on" if font_key != "off" else "off")

    # Apply against the current profile state, including a running clock.
    if target in ("name", "bio"):
        if manager is None:
            note = "فونت ذخیره شد، اما سلف فعال نیست و اعمال نشد."
        else:
            try:
                _, note = await manager.apply_profile_font(owner_id, target)
            except Exception:
                log.exception("Could not apply profile font for %s", owner_id)
                note = "فونت ذخیره شد ولی اعمال نشد؛ دوباره تلاش کن."
        await call.answer(note, show_alert=True)
    else:
        await call.answer("فونت تنظیم شد ✅")

    # refresh menu (return to same page)
    ret_map = {
        "sn": "set_name_commands",
        "sb": "set_bio_commands",
        "nc": "name_clock_commands",
        "bc": "bio_clock_commands",
        "fc": "font_commands",
    }
    menu_key = ret_map.get(ret)
    if not menu_key:
        if target == "msg":
            menu_key = "font_commands"
        elif target == "name":
            menu_key = "set_name_commands"
        else:
            menu_key = "set_bio_commands"
    text, markup = build_submenu(owner_id, menu_key)
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        else:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass


@router.callback_query(F.data.startswith("name_font_menu:"))
async def cb_name_font_menu(call: CallbackQuery):
    owner_id = int(call.data.split(":", 1)[1])
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    text, markup = build_submenu(owner_id, "name_font_menu")
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        else:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass
    await call.answer()


@router.callback_query(F.data.startswith("bio_font_menu:"))
async def cb_bio_font_menu(call: CallbackQuery):
    owner_id = int(call.data.split(":", 1)[1])
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    text, markup = build_submenu(owner_id, "bio_font_menu")
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        else:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass
    await call.answer()


@router.callback_query(F.data.startswith("sfp:"))
async def cb_set_force_join_prompt(call: CallbackQuery, state: FSMContext):
    owner_id = int(call.data.split(":", 1)[1])
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    await _ask_in_panel_chat(call, owner_id, "force_join_target", "لینک یا آیدی کانال یا گروه را بفرست.")


@router.callback_query(F.data.startswith("clear_force_join:"))
async def cb_clear_force_join(call: CallbackQuery):
    owner_id = int(call.data.split(":", 1)[1])
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    db.set_setting(owner_id, "force_join_target", "")
    await call.answer("مقصد پاک شد")
    text, markup = build_submenu(owner_id, "force_join_commands")
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        else:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass


@router.callback_query(F.data.startswith("snp:"))
async def cb_set_name_prompt(call: CallbackQuery, state: FSMContext):
    owner_id = int(call.data.split(":", 1)[1])
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    await _ask_in_panel_chat(call, owner_id, "base_name", "اسم جدید را بفرست.")


@router.callback_query(F.data.startswith("sbp:"))
async def cb_set_bio_prompt(call: CallbackQuery, state: FSMContext):
    owner_id = int(call.data.split(":", 1)[1])
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    await _ask_in_panel_chat(call, owner_id, "base_bio", "بیوی جدید را بفرست.")


@router.callback_query(F.data.startswith("toggle:"))
async def cb_toggle(call: CallbackQuery, state: FSMContext):
    try:
        _, setting, uid_s = call.data.split(":", 2)
        owner_id = int(uid_s)
    except Exception:
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    if not find_menu_for_toggle(setting):
        await call.answer("تنظیم نامعتبر است", show_alert=True)
        return
    if setting == "name_clock" and not db.is_on(owner_id, "name_clock"):
        # Always take the actual current profile name, not an old saved base.
        inst = manager.get_instance(owner_id) if manager is not None else None
        if not inst or not inst.running or not inst.client:
            await call.answer("برای روشن کردن ساعت، اول سلف را فعال کن.", show_alert=True)
            return
        try:
            me = await inst.client.get_me()
            current = (getattr(me, "first_name", "") or "").strip()
            if not current:
                raise ValueError("empty current profile name")
            # A quick off/on can happen before the previous clock is removed.
            previous_clock = getattr(inst, "_last_name_applied", None)
            saved_base = (db.get_setting(owner_id, "base_name", "") or "").strip()
            if previous_clock and current == previous_clock[:64] and saved_base:
                current = saved_base
            db.set_setting(owner_id, "base_name", current[:64])
        except Exception:
            log.exception("Could not read current profile name for %s", owner_id)
            await call.answer("اسم فعلی دریافت نشد؛ دوباره تلاش کن.", show_alert=True)
            return
    try:
        new_state = db.toggle_setting(owner_id, setting)
    except Exception:
        log.exception("Failed to toggle %s for %s", setting, owner_id)
        await call.answer("خطا در ذخیره تنظیمات؛ دوباره تلاش کن", show_alert=True)
        return
    if setting == "name_clock" and not new_state:
        # Persist the restoration request so it survives a stopped selfbot.
        db.set_setting(owner_id, "name_clock_restore_pending", "on")

    # Keep legacy pv_lock_all in sync when using new PV lock toggles
    if setting in ("pv_lock_delete", "pv_lock_clear_chat"):
        # if either new toggle is on, ensure legacy key doesn't conflict; if both off, turn legacy off
        any_on = db.is_on(owner_id, "pv_lock_delete") or db.is_on(owner_id, "pv_lock_clear_chat")
        if not any_on:
            db.set_setting(owner_id, "pv_lock_all", "off")

    # Auto-reaction mutual exclusion (shared emoji)
    if setting == "auto_reaction" and new_state:
        db.set_setting(owner_id, "auto_reaction_big", "off")
    if setting == "auto_reaction_big" and new_state:
        db.set_setting(owner_id, "auto_reaction", "off")

    # Event-driven settings are read from DB on the next message. Wake the
    # background task as well for clock/online changes, without waiting a tick.
    if manager is not None:
        inst = manager.get_instance(owner_id)
        if inst is not None and getattr(inst, "_settings_changed", None) is not None:
            inst._settings_changed.set()

    # Special: auto_reaction asks for emoji when enabled (if not set)
    if setting in ("auto_reaction", "auto_reaction_big") and new_state:
        emoji = (db.get_setting(owner_id, "reaction_emoji", "") or "").strip()
        if not emoji:
            await _ask_in_panel_chat(call, owner_id, "reaction_emoji", "ایموجی ری‌اکشن را بفرست، مثلاً ❤️ یا 🔥.")
            return
        # emoji already set, just refresh menu

    await call.answer("روشن شد" if new_state else "خاموش شد")
    menu_key = find_menu_for_toggle(setting)
    if menu_key:
        text, markup = build_submenu(owner_id, menu_key)
        try:
            if call.inline_message_id:
                await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
            else:
                await call.message.edit_text(text, reply_markup=markup)
        except TelegramBadRequest as exc:
            if "message is not modified" not in str(exc).lower():
                log.warning("Could not refresh toggle panel: %s", exc)
        except Exception:
            log.exception("Could not refresh toggle panel")


@router.callback_query(F.data.startswith("seen_all:"))
async def cb_seen_all_panel(call: CallbackQuery):
    try:
        _, mode, uid_s = call.data.split(":", 2)
        owner_id = int(uid_s)
    except Exception:
        await call.answer("داده نامعتبر", show_alert=True)
        return
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    val = "on" if mode == "on" else "off"
    for k in ("seen_ch", "seen_gr", "seen_pv", "seen_bot"):
        db.set_setting(owner_id, k, val)
    await call.answer("همه روشن شد" if val == "on" else "همه خاموش شد")
    text, markup = build_submenu(owner_id, "auto_seen_commands")
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        else:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass


@router.callback_query(F.data.regexp(r"^[a-z0-9_]+:\d+$"))
async def cb_submenu_open(call: CallbackQuery):
    data = call.data
    if data.startswith(("sec_toggle:", "cmds_back:", "close_panel:", "account_info:", "toggle:", "seen_all:")):
        return
    try:
        menu_key, uid_s = data.rsplit(":", 1)
        owner_id = int(uid_s)
    except Exception:
        return
    if call.from_user.id != owner_id:
        await call.answer("این پنل برای شما نیست.", show_alert=True)
        return
    known = {cb_key for _, _, items in SECTIONS for _, cb_key, _ in items}
    if menu_key not in known:
        return
    text, markup = build_submenu(owner_id, menu_key)
    try:
        if call.inline_message_id:
            await call.bot.edit_message_text(text, inline_message_id=call.inline_message_id, reply_markup=markup)
        else:
            await call.message.edit_text(text, reply_markup=markup)
    except Exception:
        pass
    title = submenu_def(owner_id, menu_key).get("title", menu_key)
    await call.answer(f"رفتی به بخش {title}")

@router.message(Command("set_panel_photo"))
async def cmd_set_panel_photo(message: Message):
    if not is_admin(message.from_user.id):
        return
    photo = None
    if message.reply_to_message and message.reply_to_message.photo:
        photo = message.reply_to_message.photo[-1].file_id
    elif message.photo:
        photo = message.photo[-1].file_id
    if not photo:
        await message.answer("روی یک عکس ریپلای کن و بزن /set_panel_photo")
        return
    _panel_photo_cache["file_id"] = photo
    await message.answer("✅ عکس پنل برای حالت inline ذخیره شد.")


@router.message(NameSetup.waiting_name)
async def name_setup_receive(message: Message, state: FSMContext):
    text = (message.text or "").strip()
    uid = message.from_user.id
    if text.lower() in ("/cancel", "لغو"):
        pending_name_input.discard(uid)
        await state.clear()
        await message.answer("لغو شد.")
        return
    if not text:
        await message.answer("اسم خالیه. یه اسم بفرست.")
        return
    pending_name_input.discard(uid)
    db.ensure_user(uid, message.from_user.full_name or "", message.from_user.username or "")
    if manager is None:
        db.set_setting(uid, "base_name", text[:64])
        await state.clear()
        await message.answer("✅ اسم ذخیره شد (سلف فعال نیست).")
        return
    ok, msg = await manager.apply_name(uid, text)
    await state.clear()
    await message.answer(("✅ " if ok else "❌ ") + msg)


@router.message(BioSetup.waiting_bio)
async def bio_setup_receive(message: Message, state: FSMContext):
    text = (message.text or "").strip()
    uid = message.from_user.id
    if text.lower() in ("/cancel", "لغو"):
        pending_bio_input.discard(uid)
        await state.clear()
        await message.answer("لغو شد.")
        return
    if not text:
        await message.answer("بیو خالیه. یه متن بفرست.")
        return
    pending_bio_input.discard(uid)
    db.ensure_user(uid, message.from_user.full_name or "", message.from_user.username or "")
    if manager is None:
        db.set_setting(uid, "base_bio", text[:70])
        await state.clear()
        await message.answer("✅ بیو ذخیره شد (سلف فعال نیست).")
        return
    ok, msg = await manager.apply_bio(uid, text)
    await state.clear()
    await message.answer(("✅ " if ok else "❌ ") + msg)


@router.message(ForceJoinSetup.waiting_target)
async def forcejoin_setup_receive(message: Message, state: FSMContext):
    text = (message.text or "").strip()
    uid = message.from_user.id
    if text.lower() in ("/cancel", "لغو"):
        pending_forcejoin_input.discard(uid)
        await state.clear()
        await message.answer("لغو شد.")
        return
    if not text:
        await message.answer("یه لینک یا یوزرنیم بفرست.")
        return
    pending_forcejoin_input.discard(uid)
    target = text.split()[0]
    db.set_setting(uid, "force_join_target", target)
    await state.clear()
    await message.answer(f"✅ مقصد عضویت اجباری ذخیره شد:\n{target}\n\nحالا می‌تونی از پنل روشنش کنی.")


@router.message(ReactionSetup.waiting_emoji)
async def reaction_emoji_receive(message: Message, state: FSMContext):
    text = (message.text or "").strip()
    if text.lower() in ("/cancel", "لغو"):
        await state.clear()
        await message.answer("لغو شد.")
        return
    # take first emoji/char token
    emoji = text.split()[0] if text else ""
    if not emoji:
        await message.answer("یک ایموجی بفرست.")
        return
    db.set_setting(message.from_user.id, "reaction_emoji", emoji)
    await state.clear()
    await message.answer(f"✅ ری‌اکشن خودکار روشن شد. ایموجی: {emoji}")


@router.message()
async def fallback(message: Message, state: FSMContext):
    uid = message.from_user.id
    text = (message.text or "").strip()

    # Handle pending name/bio input (fallback for inline-callback FSM mismatch)
    if uid in pending_name_input:
        if text.lower() in ("/cancel", "لغو"):
            pending_name_input.discard(uid)
            await state.clear()
            await message.answer("لغو شد.")
            return
        if not text:
            await message.answer("اسم خالیه. یه اسم بفرست.")
            return
        pending_name_input.discard(uid)
        db.ensure_user(uid, message.from_user.full_name or "", message.from_user.username or "")
        if manager is None:
            db.set_setting(uid, "base_name", text[:64])
            await state.clear()
            await message.answer("✅ اسم ذخیره شد (سلف فعال نیست).")
            return
        ok, msg = await manager.apply_name(uid, text)
        await state.clear()
        await message.answer(("✅ " if ok else "❌ ") + msg)
        return

    if uid in pending_bio_input:
        if text.lower() in ("/cancel", "لغو"):
            pending_bio_input.discard(uid)
            await state.clear()
            await message.answer("لغو شد.")
            return
        if not text:
            await message.answer("بیو خالیه. یه متن بفرست.")
            return
        pending_bio_input.discard(uid)
        db.ensure_user(uid, message.from_user.full_name or "", message.from_user.username or "")
        if manager is None:
            db.set_setting(uid, "base_bio", text[:70])
            await state.clear()
            await message.answer("✅ بیو ذخیره شد (سلف فعال نیست).")
            return
        ok, msg = await manager.apply_bio(uid, text)
        await state.clear()
        await message.answer(("✅ " if ok else "❌ ") + msg)
        return

    if uid in pending_forcejoin_input:
        if text.lower() in ("/cancel", "لغو"):
            pending_forcejoin_input.discard(uid)
            await state.clear()
            await message.answer("لغو شد.")
            return
        if not text:
            await message.answer("یه لینک یا یوزرنیم بفرست.")
            return
        pending_forcejoin_input.discard(uid)
        target = text.split()[0]
        db.set_setting(uid, "force_join_target", target)
        await state.clear()
        await message.answer(f"✅ مقصد عضویت اجباری ذخیره شد:\n{target}\n\nحالا می‌تونی از پنل روشنش کنی.")
        return

    current = await state.get_state()
    if current:
        await message.answer("لطفاً ورودی خواسته‌شده را ارسال کنید یا /cancel بزنید.")
        return
    return


@router.callback_query()
async def _debug_unhandled_callback(call: CallbackQuery):
    try:
        data = call.data or ""
        if str(data).startswith(("mine", "mcash")) or call.from_user.id in ADMIN_IDS:
            await call.answer(f"unhandled: {data[:60]}", show_alert=True)
        else:
            await call.answer()
    except Exception:
        try:
            await call.answer()
        except Exception:
            pass



# ---------- main ----------
def build_bot_and_dp():
    if not BOT_TOKEN or BOT_TOKEN == "PUT_YOUR_BOT_TOKEN_HERE":
        raise SystemExit("BOT_TOKEN is not set. Put your token in config.py or BOT_TOKEN env var.")
    bot = Bot(BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.include_router(router)
    return bot, dp


async def run_bot(manager_instance=None):
    global manager
    if manager_instance is not None:
        manager = manager_instance
    bot, dp = build_bot_and_dp()
    await bot.delete_webhook(drop_pending_updates=True)
    log.info("KING bot started")
    await dp.start_polling(bot)


async def main():
    await run_bot(None)


if __name__ == "__main__":
    asyncio.run(main())
