"""
KING - Public mode entry point.
Runs the management Telegram bot + restores/hosts active selfbot sessions.

Usage:
  python main.py
"""
import asyncio
import logging

from config import BOT_TOKEN
from db import Database
from manager import SelfbotManager
from bot import build_bot_and_dp, router
import bot as bot_module

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("king.main")


async def main():
    if not BOT_TOKEN or BOT_TOKEN == "PUT_YOUR_BOT_TOKEN_HERE":
        raise SystemExit("BOT_TOKEN is not set. Put your token in .env")

    db = Database()
    mgr = SelfbotManager(db)

    # Make manager and shared DB available to modules
    bot_module.manager = mgr
    bot_module.db = db

    bot, dp = build_bot_and_dp()

    async def on_startup(*args, **kwargs):
        log.info("Restoring active selfbot sessions...")
        try:
            await mgr.load_active_sessions()
            log.info("Active selfbot sessions running: %s", mgr.running_count())
        except Exception as e:
            log.exception("Failed to load active sessions: %s", e)

    async def on_shutdown(*args, **kwargs):
        log.info("Shutting down selfbot manager...")
        await mgr.shutdown()

    dp.startup.register(on_startup)
    dp.shutdown.register(on_shutdown)

    await bot.delete_webhook(drop_pending_updates=True)
    log.info("KING public bot started")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
