import os
import sqlite3
import threading
import time
from typing import Optional, Dict, Any, List

from config import DB_PATH


def now_ts() -> int:
    return int(time.time())


class Database:
    def __init__(self, path: str = DB_PATH):
        self.path = path
        db_dir = os.path.dirname(self.path)
        if db_dir:
            os.makedirs(db_dir, exist_ok=True)
        self._lock = threading.Lock()
        self._con = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        self._con.row_factory = sqlite3.Row
        self._init()

    def _init(self):
        with self._lock:
            cur = self._con.cursor()
            # ---- Management bot users ----
            cur.execute("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                name TEXT,
                username TEXT,
                referrer_id INTEGER,
                created_at INTEGER NOT NULL,
                self_expiry INTEGER,
                self_phone TEXT,
                self_active INTEGER NOT NULL DEFAULT 0
            )
            """)
            cur.execute("""
            CREATE TABLE IF NOT EXISTS referrals (
                referrer_id INTEGER NOT NULL,
                referred_id INTEGER NOT NULL UNIQUE,
                created_at INTEGER NOT NULL
            )
            """)

            # ---- Selfbot settings (per owner account) ----
            cur.execute("""
            CREATE TABLE IF NOT EXISTS selfbot_settings (
                owner_id INTEGER NOT NULL,
                key TEXT NOT NULL,
                value TEXT,
                PRIMARY KEY (owner_id, key)
            )
            """)

            # ---- Generic lists (muted/enemies/friends/snoop/keywords/etc.) ----
            cur.execute("""
            CREATE TABLE IF NOT EXISTS lists (
                owner_id INTEGER NOT NULL,
                list_name TEXT NOT NULL,
                item_key TEXT NOT NULL,
                item_value TEXT,
                created_at INTEGER NOT NULL,
                PRIMARY KEY (owner_id, list_name, item_key)
            )
            """)

            # ---- Selfbot sessions (multi-user) ----
            cur.execute("""
            CREATE TABLE IF NOT EXISTS sessions (
                user_id INTEGER PRIMARY KEY,
                phone TEXT,
                session_string TEXT,
                active INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            )
            """)

            # ---- Diamonds / balance ----
            cur.execute("""
            CREATE TABLE IF NOT EXISTS balances (
                user_id INTEGER PRIMARY KEY,
                diamonds INTEGER NOT NULL DEFAULT 100,
                updated_at INTEGER NOT NULL
            )
            """)
            # best-effort migration for older dbs that might not have balances rows
            self._con.commit()

    # ---------- users ----------
    def ensure_user(self, user_id: int, name: str = "", username: str = "", referrer_id: Optional[int] = None) -> Dict[str, Any]:
        with self._lock:
            cur = self._con.cursor()
            cur.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
            row = cur.fetchone()
            if row:
                cur.execute("UPDATE users SET name=?, username=? WHERE user_id=?", (name, username or "", user_id))
                cur.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
                res = dict(cur.fetchone())
                self._con.commit()
                return res
            cur.execute(
                "INSERT INTO users (user_id, name, username, referrer_id, created_at) VALUES (?,?,?,?,?)",
                (user_id, name, username or "", referrer_id, now_ts())
            )
            if referrer_id and referrer_id != user_id:
                cur.execute("SELECT 1 FROM users WHERE user_id=?", (referrer_id,))
                if cur.fetchone():
                    try:
                        cur.execute(
                            "INSERT INTO referrals (referrer_id, referred_id, created_at) VALUES (?,?,?)",
                            (referrer_id, user_id, now_ts())
                        )
                    except sqlite3.IntegrityError:
                        pass
            cur.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
            res = dict(cur.fetchone())
            self._con.commit()
            return res

    def get_user(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            cur = self._con.cursor()
            cur.execute("SELECT * FROM users WHERE user_id=?", (user_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def count_referrals(self, user_id: int) -> int:
        with self._lock:
            cur = self._con.cursor()
            cur.execute("SELECT COUNT(*) AS c FROM referrals WHERE referrer_id=?", (user_id,))
            return int(cur.fetchone()["c"])

    def set_self_active(self, user_id: int, active: bool, expiry_ts: Optional[int] = None, phone: Optional[str] = None):
        with self._lock:
            self._con.execute(
                "UPDATE users SET self_active=?, self_expiry=?, self_phone=COALESCE(?, self_phone) WHERE user_id=?",
                (1 if active else 0, expiry_ts, phone, user_id)
            )
            self._con.commit()

    def total_users(self) -> int:
        with self._lock:
            cur = self._con.cursor()
            cur.execute("SELECT COUNT(*) AS c FROM users")
            return int(cur.fetchone()["c"])

    # ---------- selfbot settings ----------
    def get_setting(self, owner_id: int, key: str, default: str = "") -> str:
        with self._lock:
            cur = self._con.cursor()
            cur.execute("SELECT value FROM selfbot_settings WHERE owner_id=? AND key=?", (owner_id, key))
            row = cur.fetchone()
            return row["value"] if row and row["value"] is not None else default

    def set_setting(self, owner_id: int, key: str, value: str):
        with self._lock:
            self._con.execute(
                "INSERT INTO selfbot_settings(owner_id,key,value) VALUES(?,?,?) "
                "ON CONFLICT(owner_id,key) DO UPDATE SET value=excluded.value",
                (owner_id, key, value)
            )
            self._con.commit()

    def toggle_setting(self, owner_id: int, key: str) -> bool:
        with self._lock:
            cur = self._con.cursor()
            cur.execute("SELECT value FROM selfbot_settings WHERE owner_id=? AND key=?", (owner_id, key))
            row = cur.fetchone()
            val = row["value"] if row and row["value"] is not None else "off"
            new_val = "off" if val == "on" else "on"
            self._con.execute(
                "INSERT INTO selfbot_settings(owner_id,key,value) VALUES(?,?,?) "
                "ON CONFLICT(owner_id,key) DO UPDATE SET value=excluded.value",
                (owner_id, key, new_val)
            )
            self._con.commit()
            return new_val == "on"

    def is_on(self, owner_id: int, key: str) -> bool:
        return self.get_setting(owner_id, key, "off") == "on"

    # ---------- lists ----------
    def list_add(self, owner_id: int, list_name: str, item_key: str, item_value: str = ""):
        with self._lock:
            self._con.execute(
                "INSERT OR REPLACE INTO lists(owner_id,list_name,item_key,item_value,created_at) VALUES(?,?,?,?,?)",
                (owner_id, list_name, str(item_key), item_value, now_ts())
            )
            self._con.commit()

    def list_remove(self, owner_id: int, list_name: str, item_key: str):
        with self._lock:
            self._con.execute("DELETE FROM lists WHERE owner_id=? AND list_name=? AND item_key=?",
                        (owner_id, list_name, str(item_key)))
            self._con.commit()

    def list_has(self, owner_id: int, list_name: str, item_key: str) -> bool:
        with self._lock:
            cur = self._con.cursor()
            cur.execute("SELECT 1 FROM lists WHERE owner_id=? AND list_name=? AND item_key=?",
                        (owner_id, list_name, str(item_key)))
            return cur.fetchone() is not None

    def list_all(self, owner_id: int, list_name: str) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._con.cursor()
            cur.execute("SELECT * FROM lists WHERE owner_id=? AND list_name=? ORDER BY created_at DESC",
                        (owner_id, list_name))
            return [dict(r) for r in cur.fetchall()]

    def list_clear(self, owner_id: int, list_name: str):
        with self._lock:
            self._con.execute("DELETE FROM lists WHERE owner_id=? AND list_name=?", (owner_id, list_name))
            self._con.commit()

    # ---------- sessions (multi-user selfbot) ----------
    def save_session(self, user_id: int, phone: str, session_string: str, active: bool = True):
        ts = now_ts()
        with self._lock:
            self._con.execute(
                """
                INSERT INTO sessions(user_id, phone, session_string, active, created_at, updated_at)
                VALUES(?,?,?,?,?,?)
                ON CONFLICT(user_id) DO UPDATE SET
                    phone=excluded.phone,
                    session_string=excluded.session_string,
                    active=excluded.active,
                    updated_at=excluded.updated_at
                """,
                (user_id, phone, session_string, 1 if active else 0, ts, ts)
            )
            self._con.commit()

    def get_session(self, user_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            cur = self._con.cursor()
            cur.execute("SELECT * FROM sessions WHERE user_id=?", (user_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def set_session_active(self, user_id: int, active: bool):
        with self._lock:
            self._con.execute("UPDATE sessions SET active=?, updated_at=? WHERE user_id=?",
                              (1 if active else 0, now_ts(), user_id))
            self._con.commit()

    def delete_session(self, user_id: int):
        with self._lock:
            self._con.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            self._con.commit()

    def list_active_sessions(self) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._con.cursor()
            cur.execute("SELECT * FROM sessions WHERE active=1")
            return [dict(r) for r in cur.fetchall()]

    def all_sessions(self) -> List[Dict[str, Any]]:
        with self._lock:
            cur = self._con.cursor()
            cur.execute("SELECT * FROM sessions ORDER BY updated_at DESC")
            return [dict(r) for r in cur.fetchall()]

    # ---------- diamonds / balance ----------
    def ensure_balance(self, user_id: int, default_diamonds: int = 100) -> int:
        with self._lock:
            cur = self._con.cursor()
            cur.execute("SELECT diamonds FROM balances WHERE user_id=?", (user_id,))
            row = cur.fetchone()
            if row:
                return int(row["diamonds"])
            cur.execute(
                "INSERT OR IGNORE INTO balances(user_id, diamonds, updated_at) VALUES(?,?,?)",
                (user_id, int(default_diamonds), now_ts())
            )
            cur.execute("SELECT diamonds FROM balances WHERE user_id=?", (user_id,))
            row = cur.fetchone()
            self._con.commit()
            return int(row["diamonds"]) if row else int(default_diamonds)

    def get_diamonds(self, user_id: int, default_diamonds: int = 100) -> int:
        return self.ensure_balance(user_id, default_diamonds)

    def set_diamonds(self, user_id: int, diamonds: int):
        diamonds = max(0, int(diamonds))
        with self._lock:
            self._con.execute(
                "INSERT INTO balances(user_id, diamonds, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET diamonds=excluded.diamonds, updated_at=excluded.updated_at",
                (user_id, diamonds, now_ts())
            )
            self._con.commit()

    def add_diamonds(self, user_id: int, amount: int, default_diamonds: int = 100) -> int:
        amount = int(amount)
        with self._lock:
            cur = self._con.cursor()
            cur.execute("SELECT diamonds FROM balances WHERE user_id=?", (user_id,))
            row = cur.fetchone()
            if row:
                current = int(row["diamonds"])
            else:
                current = int(default_diamonds)
                cur.execute("INSERT OR IGNORE INTO balances(user_id, diamonds, updated_at) VALUES(?,?,?)",
                            (user_id, current, now_ts()))
            new_val = max(0, current + amount)
            cur.execute(
                "INSERT INTO balances(user_id, diamonds, updated_at) VALUES(?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET diamonds=excluded.diamonds, updated_at=excluded.updated_at",
                (user_id, new_val, now_ts())
            )
            self._con.commit()
            return new_val

    def deduct_diamond_minute(self, user_id: int, amount: int = 1, default_diamonds: int = 100) -> int:
        # deduct but not below 0
        return self.add_diamonds(user_id, -abs(int(amount)), default_diamonds=default_diamonds)
