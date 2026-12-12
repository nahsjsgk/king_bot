"""
KING Self-Bot - Configuration
"""
import os
from pathlib import Path

# Load .env if present (for local/AWS deployment)
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent / ".env")
except Exception:
    pass

# ---------- Management Bot (BotFather) ----------
BOT_TOKEN = os.getenv("BOT_TOKEN", "PUT_YOUR_BOT_TOKEN_HERE")

# Bot username (without @) - used by selfbot to open panel via inline
BOT_USERNAME = os.getenv("BOT_USERNAME", "YourKingBot")

# Admin numeric IDs (comma-separated in env: ADMIN_IDS=123,456)
_admin_env = os.getenv("ADMIN_IDS", "").strip()
if _admin_env:
    ADMIN_IDS = [int(x.strip()) for x in _admin_env.split(",") if x.strip().isdigit()]
else:
    ADMIN_IDS = [
        # 123456789,
    ]

# ---------- Branding ----------
BRAND_NAME = "KING"
PANEL_TITLE = "㋡ 𝗞𝗜𝗡𝗚 𝗣𝗔𝗡𝗘𝗟"
PANEL_IMAGE_PATH = os.getenv("PANEL_IMAGE_PATH", "assets/panel.jpg")
# Public URL for inline photo panel (optional). If empty, inline panel is sent as text/article.
PANEL_IMAGE_URL = os.getenv("PANEL_IMAGE_URL", "")

# Channel button: "soon" as requested
CHANNEL_TITLE = "چنل"
CHANNEL_SOON_TEXT = "به‌زودی..."
# If you later want a real channel link, set this:
CHANNEL_URL = os.getenv("CHANNEL_URL", "")  # empty => show "soon"

# ---------- Self-bot (Telegram API / user account) ----------
# Get these from https://my.telegram.org
API_ID = int(os.getenv("API_ID", "0"))
API_HASH = os.getenv("API_HASH", "")

# Session name for the userbot (saved locally)
SESSION_NAME = os.getenv("SESSION_NAME", "king_self")

# ---------- Database ----------
# On AWS/servers, set DB_PATH to a persistent path like /data/king.db
_default_db = str(Path(__file__).resolve().parent / "king.db")
DB_PATH = os.getenv("DB_PATH", _default_db)
