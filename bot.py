#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
PRODUCT STORE BOT — Buy Product only
Extracted from RX7 Number Bot product system.
Features:
  - Local stock products (Proxy / Mail / VPN / Meta AI)
  - Sell24 store integration
  - MailKini VPN/Proxy integration
  - Mail OTP + 2FA tools
  - Deposit / Profile / Withdraw (balance)
  - Admin product upload & stock management
"""
import requests
import time
import json
import os
import csv
import io
import uuid
import threading
import random
import re
import html
import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from urllib.parse import urljoin

try:
    import pyotp
except ImportError:
    pyotp = None

# Firebase credentials
FIREBASE_CREDENTIALS = {}
_firebase_env = os.getenv("FIREBASE_CREDENTIALS_JSON", "").strip()
if _firebase_env:
    try:
        FIREBASE_CREDENTIALS = json.loads(_firebase_env)
    except json.JSONDecodeError:
        print("❌ FIREBASE_CREDENTIALS_JSON is not valid JSON")
else:
    _firebase_file = os.getenv("FIREBASE_CREDENTIALS_FILE", "firebase-service-account.json").strip()
    if _firebase_file and os.path.isfile(_firebase_file):
        try:
            with open(_firebase_file, "r", encoding="utf-8") as _f:
                FIREBASE_CREDENTIALS = json.load(_f)
        except (OSError, json.JSONDecodeError) as _e:
            print(f"❌ Could not load Firebase credential file: {_e}")

import firebase_admin
from firebase_admin import credentials, firestore

# ==========================================
# Config
# ==========================================
TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
BASE_URL = f"https://api.telegram.org/bot{TOKEN}" if TOKEN else ""
FILE_URL = f"https://api.telegram.org/file/bot{TOKEN}/"
OWNER_ID = int(os.getenv("OWNER_ID", "7294314847"))
BOT_USERNAME = ""
DB_FILE = "product_bot_data.json"

PEM = {
    "ok": "✅", "no": "❌", "warn": "⚠️", "admin": "📊", "user": "👤",
    "file": "📁", "rocket": "🚀", "graph": "📊", "money": "💸", "gift": "🎁",
    "msg": "💬", "gear": "⚙️", "link": "🔗", "trash": "🗑", "upload": "📤",
    "world": "🌐", "lock": "🔐", "phone": "📱", "num": "🔢", "pin": "📍",
    "star": "✨", "hi": "👋"
}

bot_settings = {
    "admins": [OWNER_ID],
    "withdraw_on": True,
    "min_withdraw": 30.0,
    "buy_product_on": True,
    "mailkini_price_overrides": {},
    "sell24_enabled": False,
    "sell24_store_visible": True,
    "sell24_markup_percent": 10.0,
    "sell24_hidden_products": [],
    "sell24_price_overrides": {},
    "sell24_added_products": {},
    "store_products": {},
    "support_link": "https://t.me/your_support",
    "purchase_log_channel": "",
    "deposit_group": "",
    "deposit_on": True,
    "deposit_min": 50.0,
    "deposit_max": 50000.0,
    "deposit_methods": {
        "bKash": {"number": "", "on": True},
        "Nagad": {"number": "", "on": True},
        "Rocket": {"number": "", "on": True},
    },
    "w_methods": ["bKash", "Nagad"],
    "w_group": "",
    "fj_on": False,
    "fj_channels": [],
    "ref_on": True,
    "ref_join_bonus": 5.0,
    "ref_deposit_percent": 10.0,
    "usdt_rate": 0.0,
    "product_buy_limits": {},  # name -> {"minutes": int, "max_qty": int}
    "promo_codes": {},
}

FS_KEYS = [
    "admins", "withdraw_on", "min_withdraw", "buy_product_on", "store_products",
    "mailkini_price_overrides", "sell24_enabled", "sell24_store_visible",
    "sell24_markup_percent", "sell24_hidden_products", "sell24_price_overrides",
    "sell24_added_products", "deposit_on", "deposit_min", "deposit_max",
    "deposit_methods", "w_methods", "w_group", "fj_on", "fj_channels", "support_link", "purchase_log_channel", "deposit_group",
    "ref_on", "ref_join_bonus", "ref_deposit_percent", "usdt_rate",
    "product_buy_limits", "promo_codes",
]

# Firebase
firebase_credentials_json = json.dumps(FIREBASE_CREDENTIALS)
try:
    cred_dict = json.loads(firebase_credentials_json)
    if not cred_dict:
        raise RuntimeError("Set FIREBASE_CREDENTIALS_JSON or provide firebase-service-account.json")
    cred = credentials.Certificate(cred_dict)
    firebase_admin.initialize_app(cred)
    db = firestore.client()
    print("✅ Firebase Connected!")
except Exception as e:
    print(f"❌ Firebase Error: {e}")
    db = None

user_states = {}
temp_data = {}
user_cache = {}
user_banned_cache = {}
pending_withdrawals = {}
all_known_users = set()
_last_local_save = 0
_SAVE_INTERVAL = 8

def _mount_pool(sess, size=100):
    """Bigger keep-alive pool: threads never wait for / rebuild connections."""
    try:
        ad = requests.adapters.HTTPAdapter(pool_connections=size, pool_maxsize=size, max_retries=0)
        sess.mount("https://", ad)
        sess.mount("http://", ad)
    except Exception:
        pass

tg_session = requests.Session()
_mount_pool(tg_session)

# Background executor: slow, non-critical I/O (Firestore writes, callback answers)
_bg = ThreadPoolExecutor(max_workers=16, thread_name_prefix="bg")

def bg(fn, *args, **kwargs):
    def _run():
        try:
            fn(*args, **kwargs)
        except Exception:
            pass
    try:
        _bg.submit(_run)
    except Exception:
        _run()

def load_db():
    global bot_settings
    if os.path.exists(DB_FILE):
        try:
            with open(DB_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                saved = data.get("bot_settings", {})
                for k, v in saved.items():
                    bot_settings[k] = v
            print("✅ Local product DB loaded")
        except Exception as e:
            print(f"❌ Local DB load error: {e}")
    if db:
        try:
            doc = db.collection("settings").document("product_bot_config").get()
            if doc.exists:
                for k, v in (doc.to_dict() or {}).items():
                    if k in FS_KEYS:
                        bot_settings[k] = v
                print("✅ Firestore config synced")
            else:
                fs_data = {k: bot_settings[k] for k in FS_KEYS if k in bot_settings}
                db.collection("settings").document("product_bot_config").set(fs_data)
        except Exception as e:
            print(f"❌ Firestore load error: {e}")

def save_local_db(force=False):
    global _last_local_save
    now = time.time()
    if not force and (now - _last_local_save) < _SAVE_INTERVAL:
        return
    _last_local_save = now
    try:
        with open(DB_FILE, "w", encoding="utf-8") as f:
            json.dump({"bot_settings": bot_settings}, f)
    except Exception:
        pass

_sync_lock = threading.Lock()
_sync_state = {"dirty": False, "running": False}

def save_db():
    """Never blocks the handler. Rapid successive saves are merged into one write."""
    with _sync_lock:
        _sync_state["dirty"] = True
        if _sync_state["running"]:
            return
        _sync_state["running"] = True

    def _sync():
        while True:
            with _sync_lock:
                if not _sync_state["dirty"]:
                    _sync_state["running"] = False
                    return
                _sync_state["dirty"] = False
            try:
                save_local_db(force=True)
                if db:
                    fs_data = {k: bot_settings[k] for k in FS_KEYS if k in bot_settings}
                    db.collection("settings").document("product_bot_config").set(fs_data)
            except Exception:
                pass
    threading.Thread(target=_sync, daemon=True).start()

load_db()

def api_call(method, payload=None, timeout=None):
    if not TOKEN:
        print("❌ Set TELEGRAM_BOT_TOKEN")
        return {}
    url = f"{BASE_URL}/{method}"
    if timeout is None:
        timeout = (3.05, 8)
    for attempt in range(2):
        try:
            res = tg_session.post(url, json=payload, timeout=timeout)
            data = res.json()
            if res.status_code == 429 and attempt == 0:
                wait = float((data.get("parameters") or {}).get("retry_after", 1) or 1)
                time.sleep(min(wait, 5))
                continue
            return data
        except Exception:
            return {}
    return {}

def _hide_supplier_names_for_user(value, user_id):
    """Hide upstream supplier identities in every user-facing Telegram message.

    Admins retain the original diagnostics and labels. For regular users, only
    visible text is sanitized; callback_data and other functional fields remain intact.
    """
    if is_admin(user_id):
        return value

    def clean_text(text):
        text = str(text or "")
        text = re.sub(r"(?i)\bSELL\s*24\b", "Store", text)
        text = re.sub(r"(?i)\bMail\s*Kini\b", "Store", text)
        # Hide common provider-specific diagnostics without exposing API/source names.
        text = re.sub(r"(?i)\b(?:supplier|upstream)\s*(?:api|provider)?\s*(?:error|failed|unavailable)\b", "Service temporarily unavailable", text)
        return text

    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, list):
        return [_hide_supplier_names_for_user(item, user_id) for item in value]
    if isinstance(value, tuple):
        return tuple(_hide_supplier_names_for_user(item, user_id) for item in value)
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            if key in ("text", "title", "caption") and isinstance(item, str):
                cleaned[key] = clean_text(item)
            elif isinstance(item, (dict, list, tuple)):
                cleaned[key] = _hide_supplier_names_for_user(item, user_id)
            else:
                cleaned[key] = item
        return cleaned
    return value

def send_message(chat_id, text, reply_markup=None, parse_mode="HTML"):
    text = _hide_supplier_names_for_user(text, chat_id)
    reply_markup = _hide_supplier_names_for_user(reply_markup, chat_id) if reply_markup else reply_markup
    payload = {"chat_id": chat_id, "text": text, "parse_mode": parse_mode, "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return api_call("sendMessage", payload)

def edit_message(chat_id, message_id, text, reply_markup=None, parse_mode="HTML"):
    text = _hide_supplier_names_for_user(text, chat_id)
    reply_markup = _hide_supplier_names_for_user(reply_markup, chat_id) if reply_markup else reply_markup
    payload = {"chat_id": chat_id, "message_id": message_id, "text": text, "parse_mode": parse_mode, "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return api_call("editMessageText", payload)

def delete_message(chat_id, message_id):
    return api_call("deleteMessage", {"chat_id": chat_id, "message_id": message_id})

def answer_callback(callback_id, text="", show_alert=False):
    # fire-and-forget: the handler does not wait for this round trip
    bg(api_call, "answerCallbackQuery", {"callback_query_id": callback_id, "text": text, "show_alert": show_alert})

def send_document(chat_id, filename, text_content):
    url = f"{BASE_URL}/sendDocument"
    files = {"document": (filename, text_content)}
    data = {"chat_id": chat_id}
    try:
        tg_session.post(url, data=data, files=files, timeout=30)
    except Exception:
        pass

def render_body_text(text):
    return str(text or "")

def get_cancel_kb():
    return {"inline_keyboard": [[{"text": "Cancel", "callback_data": "cancel_state", "style": "danger"}]]}

def is_admin(user_id):
    return user_id in bot_settings.get("admins", []) or user_id == OWNER_ID


# ===== FORCE JOIN =====
def _fj_normalize_channel_ref(raw):
    """Normalize @user / t.me URL / numeric id → (chat_id, link, title)."""
    s = str(raw or "").strip()
    if not s:
        return "", "", "Channel"
    m = re.search(r"(?:https?://)?(?:www\.)?t\.me/(.+)$", s, re.I)
    if m:
        path = m.group(1).strip().strip("/")
        if path.startswith("+") or path.lower().startswith("joinchat/"):
            link = f"https://t.me/{path}"
            return ("", link, "Channel") if not (s.lstrip("-").isdigit()) else (s, link, "Channel")
        uname = path.split("/")[0].split("?")[0].lstrip("@")
        if uname:
            return f"@{uname}", f"https://t.me/{uname}", uname
    if s.startswith("-") and s[1:].isdigit():
        return s, "", s
    if s.isdigit():
        return s, "", s
    uname = s.lstrip("@").strip()
    if uname and re.fullmatch(r"[A-Za-z0-9_]{4,64}", uname):
        return f"@{uname}", f"https://t.me/{uname}", uname
    return s, (s if s.startswith("http") else ""), s[:40]


def _fj_channels():
    chs = bot_settings.get("fj_channels") or []
    out = []
    for c in chs:
        if isinstance(c, dict):
            cid = str(c.get("id") or "").strip()
            link = str(c.get("link") or "").strip()
            title = str(c.get("title") or "").strip()
            norm_id, norm_link, norm_title = _fj_normalize_channel_ref(cid or link)
            if not norm_id and link:
                norm_id, norm_link2, norm_title2 = _fj_normalize_channel_ref(link)
                norm_link = norm_link or norm_link2
                norm_title = title or norm_title or norm_title2
            out.append({
                "id": norm_id or cid,
                "link": link if link.startswith("http") else (norm_link or link),
                "title": title if (title and not title.startswith("http") and "t.me/" not in title.lower()) else (norm_title or title or norm_id or "Channel"),
            })
        elif isinstance(c, str) and c.strip():
            nid, nlink, ntitle = _fj_normalize_channel_ref(c.strip())
            out.append({"id": nid or c.strip(), "link": nlink or c.strip(), "title": ntitle})
    return out

def check_force_join(user_id):
    """Return (ok, missing_list). missing_list items are channel dicts."""
    if not bot_settings.get("fj_on", False):
        return True, []
    if is_admin(user_id):
        return True, []
    missing = []
    for ch in _fj_channels():
        cid = str(ch.get("id") or "").strip()
        if not cid:
            missing.append(ch)
            continue
        try:
            if cid.startswith("@"):
                chat_id = cid
            elif cid.lstrip("-").isdigit():
                chat_id = int(cid)
            else:
                nid, _, _ = _fj_normalize_channel_ref(cid)
                if not nid:
                    missing.append(ch)
                    continue
                chat_id = int(nid) if str(nid).lstrip("-").isdigit() else nid
            res = api_call("getChatMember", {"chat_id": chat_id, "user_id": user_id}, timeout=(3, 8))
            if not res.get("ok"):
                print(f"⚠️ Force-join getChatMember fail chat={chat_id}: {res}")
                missing.append(ch)
                continue
            status = ((res.get("result") or {}).get("status") or "").lower()
            if status not in ("member", "administrator", "creator", "restricted"):
                missing.append(ch)
        except Exception as e:
            print(f"⚠️ Force-join check error: {e}")
            missing.append(ch)
    return (len(missing) == 0), missing

def force_join_keyboard(missing):
    rows = []
    for ch in missing:
        link = str(ch.get("link") or "").strip()
        cid = str(ch.get("id") or "").strip()
        title = str(ch.get("title") or "").strip()
        if not link:
            _, link, auto_title = _fj_normalize_channel_ref(cid)
            if not title or title.startswith("http"):
                title = auto_title
        if title.startswith("http") or "t.me/" in title.lower():
            title = "Channel"
        title = (title or "Channel")[:32]
        if link and not link.startswith("http"):
            if link.startswith("@"):
                link = f"https://t.me/{link[1:]}"
            elif link.lstrip("-").isdigit():
                link = ""
            else:
                link = f"https://t.me/{link.lstrip('@')}"
        if link:
            rows.append([{"text": f"📢 Join {title}", "url": link}])
        else:
            rows.append([{"text": f"📢 {title}", "callback_data": "dummy_alert"}])
    rows.append([{"text": "✅ I Joined — Check Again", "callback_data": "fj_recheck", "style": "success"}])
    return {"inline_keyboard": rows}

def force_join_settings_text():
    on = bot_settings.get("fj_on", False)
    chs = _fj_channels()
    lines = [
        "🔗 <b>Force Join</b>",
        "",
        f"Status: <b>{'ON' if on else 'OFF'}</b>",
        f"Channels: <b>{len(chs)}</b>",
        "",
    ]
    for i, ch in enumerate(chs, 1):
        lines.append(f"{i}. {html.escape(str(ch.get('title') or ch.get('id') or ''))} — <code>{html.escape(str(ch.get('id') or ''))}</code>")
    return "\n".join(lines)

def force_join_settings_keyboard():
    on = bot_settings.get("fj_on", False)
    rows = [
        [{"text": f"{'🟢' if on else '🔴'} Force Join: {'ON' if on else 'OFF'}", "callback_data": "fj_toggle", "style": "success" if on else "danger"}],
        [{"text": "➕ Add Channel", "callback_data": "fj_add", "style": "success"}],
    ]
    for i, ch in enumerate(_fj_channels()):
        title = str(ch.get("title") or ch.get("id") or f"#{i}")[:28]
        rows.append([{"text": f"🗑 {title}", "callback_data": f"fj_del_{i}", "style": "danger"}])
    rows.append([{"text": "⬅️ Back", "callback_data": "admin_home", "style": "primary"}])
    return {"inline_keyboard": rows}


# ===== PRODUCT BUY RATE LIMIT =====
_buy_rate_cache = {}  # uid -> {product_name: [timestamps]}

def _product_limit_cfg(name):
    limits = bot_settings.get("product_buy_limits") or {}
    cfg = limits.get(name) or {}
    try:
        minutes = int(cfg.get("minutes") or 0)
        max_qty = int(cfg.get("max_qty") or 0)
    except Exception:
        return 0, 0
    return max(0, minutes), max(0, max_qty)

def check_buy_rate_limit(uid, name, qty):
    """Return (ok, message). Tracks purchases in a sliding window."""
    minutes, max_qty = _product_limit_cfg(name)
    if minutes <= 0 or max_qty <= 0:
        return True, ""
    now = time.time()
    window = minutes * 60
    user_map = _buy_rate_cache.setdefault(uid, {})
    times = [t for t in user_map.get(name, []) if now - t < window]
    used = len(times)
    if used + qty > max_qty:
        wait_s = int(window - (now - times[0])) if times else window
        wait_m = max(1, (wait_s + 59) // 60)
        return False, f"⏳ Limit: {max_qty} pcs / {minutes} min. Used: {used}. Wait ~{wait_m} min."
    return True, ""

def record_buy_rate(uid, name, qty):
    minutes, max_qty = _product_limit_cfg(name)
    if minutes <= 0 or max_qty <= 0:
        return
    now = time.time()
    window = minutes * 60
    user_map = _buy_rate_cache.setdefault(uid, {})
    times = [t for t in user_map.get(name, []) if now - t < window]
    times.extend([now] * qty)
    user_map[name] = times


def register_user_local(uid):
    uid_str = str(uid)
    if uid_str not in all_known_users:
        all_known_users.add(uid_str)

_USER_DEFAULTS = {"balance": 0.0, "deposit_balance": 0.0, "reward_balance": 0.0,
                  "referral_balance": 0.0, "total_orders": 0, "banned": False, "redeemed_codes": [], "active_promo": None}

def get_user(user_id):
    u = user_cache.get(user_id)
    if u is not None:
        return u
    if not db:
        data = {"user_id": user_id, **_USER_DEFAULTS}
        return user_cache.setdefault(user_id, data)
    doc_ref = db.collection("users").document(str(user_id))
    doc = doc_ref.get()
    if doc.exists:
        data = doc.to_dict() or {}
        for k, v in _USER_DEFAULTS.items():
            if k not in data:
                data[k] = v
        return user_cache.setdefault(user_id, data)
    new_user = {"user_id": user_id, **_USER_DEFAULTS}
    bg(doc_ref.set, new_user)          # create the doc in the background
    return user_cache.setdefault(user_id, new_user)

def _fs_increment(user_id, field, amount, was_cached):
    def _write():
        db.collection("users").document(str(user_id)).set(
            {"user_id": user_id, field: firestore.Increment(amount)}, merge=True)
    if was_cached:
        bg(_write)                      # cache already has the new value -> don't wait
    else:
        try:
            _write()                    # uncached user: keep read-after-write consistent
        except Exception:
            pass

def _change_balance(user_id, field, amount):
    amount = float(amount)
    was_cached = user_id in user_cache
    if was_cached:
        user_cache[user_id][field] = float(user_cache[user_id].get(field, 0.0) or 0.0) + amount
    if db:
        _fs_increment(user_id, field, amount, was_cached)

def update_balance(user_id, amount):
    _change_balance(user_id, "balance", amount)

def update_deposit_balance(user_id, amount):
    _change_balance(user_id, "deposit_balance", amount)

def update_reward_balance(user_id, amount):
    _change_balance(user_id, "reward_balance", amount)

def _read_ban(user_id):
    """One Firestore read; also warms user_cache so get_user() needs no 2nd read."""
    banned = False
    if db:
        try:
            doc = db.collection("users").document(str(user_id)).get()
            if doc.exists:
                data = doc.to_dict() or {}
                banned = bool(data.get("banned", False))
                if user_id not in user_cache:
                    for k, v in _USER_DEFAULTS.items():
                        data.setdefault(k, v)
                    user_cache.setdefault(user_id, data)
        except Exception:
            pass
    user_banned_cache[user_id] = {"banned": banned, "time": time.time()}
    return banned

def is_user_banned(user_id):
    if is_admin(user_id):
        return False
    ent = user_banned_cache.get(user_id)
    if ent is not None:
        if time.time() - ent["time"] >= 60 and not ent.get("refreshing"):
            ent["refreshing"] = True        # refresh in the background, answer instantly
            bg(_read_ban, user_id)
        return ent["banned"]
    return _read_ban(user_id)               # first sight of this user only

# ===== LANGUAGE / CURRENCY (per user) =====
_ctx = threading.local()   # current user of this worker thread (set in handlers)

MENU_TEXT = {  # command: (English label, Bangla label)
    "BUY_PRODUCT": ("🛒 Buy Product", "🛒 প্রোডাক্ট কিনুন"),
    "BUY_PROXY": ("🌐 Buy Proxy", "🌐 প্রক্সি কিনুন"),
    "BUY_VPN":   ("🛡️ Buy VPN", "🛡️ ভিপিএন কিনুন"),
    "BUY_META":  ("🤖 Buy Meta AI", "🤖 মেটা এআই কিনুন"),
    "BUY_MAIL":  ("📧 Buy Mail", "📧 মেইল কিনুন"),
    "PROFILE":   ("👤 My Profile", "👤 আমার প্রোফাইল"),
    "DEPOSIT":   ("💎 Deposit", "💎 ডিপোজিট"),
    "GEN_2FA":   ("🛡️ Get 2FA", "🛡️ 2FA নিন"),
    "MAIL_OTP":  ("🛡️ Get Mail otp", "🛡️ মেইল OTP নিন"),
    "GET_CODE":  ("🛡️ Get Code", "🛡️ কোড নিন"),
    "REFERRAL":  ("🎁 Referral", "🎁 রেফারেল"),
    "SUPPORT":   ("☎️ Support", "☎️ সাপোর্ট"),
}
_MENU_LABEL_MAP = {lbl: cmd for cmd, labels in MENU_TEXT.items() for lbl in labels}

TR = {  # key: (English, Bangla)
    "welcome": ("🛒 <b>PRODUCT STORE BOT</b>\n\nBuy Proxy, Mail, VPN, Meta AI & more.\nChoose from the menu below.",
                "🛒 <b>প্রোডাক্ট স্টোর বট</b>\n\nপ্রক্সি, মেইল, ভিপিএন, মেটা এআই ও আরও অনেক কিছু কিনুন।\nনিচের মেনু থেকে বেছে নিন।"),
    "profile_title": ("👤 <b>MY PROFILE</b>", "👤 <b>আমার প্রোফাইল</b>"),
    "total": ("Total", "মোট"),
    "deposit": ("Deposit", "ডিপোজিট"),
    "reward": ("Reward", "রিওয়ার্ড"),
    "orders": ("Orders", "অর্ডার"),
    "language": ("Language", "ভাষা"),
    "currency": ("Currency", "কারেন্সি"),
    "choose_lang": ("🌐 Choose your language:", "🌐 আপনার ভাষা বেছে নিন:"),
    "choose_cur": ("💱 Choose your currency.\nAll product prices will be shown in it.",
                   "💱 কারেন্সি বেছে নিন।\nসব প্রোডাক্টের দাম এই কারেন্সিতে দেখাবে।"),
    "lang_changed": ("✅ Language: English", "✅ ভাষা: বাংলা"),
    "cur_changed": ("✅ Currency updated", "✅ কারেন্সি পরিবর্তন হয়েছে"),
    "usdt_not_set": ("❌ USDT price is not set yet.", "❌ USDT-এর দাম এখনো সেট করা হয়নি।"),
    "back": ("⬅️ Back", "⬅️ ফিরে যান"),
    "support": ("☎️ Support", "☎️ সাপোর্ট"),
    "get_code": ("🛡️ <b>Get Code</b>\nChoose an option:", "🛡️ <b>কোড নিন</b>\nএকটি অপশন বেছে নিন:"),
    "deposit_title": ("💎 <b>Deposit</b>\nSelect a method:", "💎 <b>ডিপোজিট</b>\nমেথড সিলেক্ট করুন:"),
}

def set_user_pref(uid, key, value):
    get_user(uid)[key] = value
    if db:
        bg(lambda: db.collection("users").document(str(uid)).set({key: value}, merge=True))

def get_lang(uid):
    if uid is None:
        return "en"
    return "bn" if get_user(uid).get("lang") == "bn" else "en"

def t(key, uid=None):
    if uid is None:
        uid = getattr(_ctx, "uid", None)
    pair = TR.get(key) or (key, key)
    return pair[1] if get_lang(uid) == "bn" else pair[0]

def get_currency(uid):
    """'USDT' only if the user chose it AND admin has set a USDT price."""
    if uid is None:
        return "BDT"
    if get_user(uid).get("currency") == "USDT" and float(bot_settings.get("usdt_rate", 0) or 0) > 0:
        return "USDT"
    return "BDT"

def fmt_money(amount, uid=None):
    """Format a BDT amount in the user's chosen currency (prices are stored in BDT)."""
    amount = float(amount or 0)
    if uid is None:
        uid = getattr(_ctx, "uid", None)
    if get_currency(uid) == "USDT":
        rate = float(bot_settings.get("usdt_rate", 0) or 0)
        txt = f"{amount / rate:.3f}".rstrip("0").rstrip(".")
        return f"{txt or '0'} USDT"
    return f"৳{amount:g}"

def profile_text(uid):
    u = get_user(uid)
    return (
        f"{t('profile_title', uid)}\n"
        f"🆔 <code>{uid}</code>\n"
        f"💰 {t('total', uid)}: <b>{fmt_money(u.get('balance', 0), uid)}</b>\n"
        f"💎 {t('deposit', uid)}: <b>{fmt_money(u.get('deposit_balance', 0), uid)}</b>\n"
        f"🎁 {t('reward', uid)}: <b>{fmt_money(u.get('reward_balance', 0), uid)}</b>\n"
        f"🛒 {t('orders', uid)}: <b>{int(u.get('total_orders', 0) or 0)}</b>"
    )

def profile_keyboard(uid):
    lang_name = "বাংলা" if get_lang(uid) == "bn" else "English"
    return {"inline_keyboard": [
        [{"text": f"🌐 {t('language', uid)}: {lang_name}", "callback_data": "pf_lang", "style": "primary"}],
        [{"text": f"💱 {t('currency', uid)}: {get_currency(uid)}", "callback_data": "pf_cur", "style": "primary"}],
    ]}

def main_menu(user_id):
    i = 1 if get_lang(user_id) == "bn" else 0
    M = lambda k: MENU_TEXT[k][i]
    kb = [
        [{"text": M("BUY_PRODUCT"), "style": "success"}],
        [{"text": M("PROFILE"), "style": "primary"}, {"text": M("DEPOSIT"), "style": "primary"}],
        [{"text": M("GET_CODE"), "style": "danger"}, {"text": M("REFERRAL"), "style": "success"}],
        [{"text": "🎟️ Redeem Code", "style": "success"}, {"text": M("SUPPORT"), "style": "primary"}],
    ]
    # Admin-only: separate Admin Panel button (users never see it)
    if is_admin(user_id):
        kb.append([{"text": "🛠 Admin Panel", "style": "danger"}])
    return {"keyboard": kb, "resize_keyboard": True}

def get_code_menu():
    return {
        "keyboard": [
            [{"text": "🔑 Mail OTP", "style": "primary"}, {"text": "🔐 2FA", "style": "primary"}],
            [{"text": "⬅️ Back", "style": "danger"}],
        ],
        "resize_keyboard": True
    }

# ===== REFERRAL SYSTEM =====
def _user_exists(uid):
    """True if the user already has a profile (cache or Firestore)."""
    if uid in user_cache:
        return True
    if not db:
        return False
    try:
        return db.collection("users").document(str(uid)).get().exists
    except Exception:
        return True  # on error, be safe: never pay a bonus by mistake

def credit_referral(referrer_id, amount, joined=False):
    """Add referral earnings to the referrer's spendable balance + referral stats."""
    amount = float(amount)
    get_user(referrer_id)
    if amount:
        update_balance(referrer_id, amount)
    cu = user_cache.get(referrer_id)
    if cu is not None:
        cu["referral_balance"] = float(cu.get("referral_balance", 0) or 0) + amount
        if joined:
            cu["ref_count"] = int(cu.get("ref_count", 0) or 0) + 1
    if db:
        upd = {"user_id": referrer_id, "referral_balance": firestore.Increment(amount)}
        if joined:
            upd["ref_count"] = firestore.Increment(1)
        bg(lambda: db.collection("users").document(str(referrer_id)).set(upd, merge=True))

def handle_referral_join(new_uid, text):
    """Called only for a brand-new user's /start. Pays the join bonus once."""
    try:
        if not bot_settings.get("ref_on", True):
            return
        parts = (text or "").split(maxsplit=1)
        if len(parts) < 2 or not parts[1].startswith("ref_"):
            return
        ref_s = parts[1][4:].strip()
        if not ref_s.isdigit():
            return
        referrer = int(ref_s)
        if referrer == new_uid or not _user_exists(referrer) or is_user_banned(referrer):
            return
        get_user(new_uid)["referred_by"] = referrer
        if db:
            bg(lambda: db.collection("users").document(str(new_uid)).set({"referred_by": referrer}, merge=True))
        bonus = float(bot_settings.get("ref_join_bonus", 5) or 0)
        credit_referral(referrer, bonus, joined=True)
        try:
            send_message(referrer, render_body_text(
                f"🎉 <b>New referral joined!</b>\n🆔 <code>{new_uid}</code>\n🎁 Bonus: <b>{bonus:g} ৳</b>"
            ))
        except Exception:
            pass
    except Exception as e:
        print(f"⚠️ Referral join error: {e}")

def referral_on_deposit(uid, amount):
    """Called after a deposit is approved. Pays commission to the referrer."""
    try:
        if not bot_settings.get("ref_on", True):
            return
        pct = float(bot_settings.get("ref_deposit_percent", 10) or 0)
        referrer = get_user(uid).get("referred_by")
        if pct <= 0 or not referrer:
            return
        referrer = int(referrer)
        com = round(float(amount) * pct / 100.0, 2)
        if com <= 0:
            return
        credit_referral(referrer, com)
        try:
            send_message(referrer, render_body_text(
                f"💸 <b>Referral commission!</b>\n🆔 <code>{uid}</code> deposited <b>{float(amount):g} ৳</b>\n"
                f"🎁 You got <b>{com:g} ৳</b> ({pct:g}%)"
            ))
        except Exception:
            pass
    except Exception as e:
        print(f"⚠️ Referral commission error: {e}")

def referral_settings_text():
    on = bot_settings.get("ref_on", True)
    return (
        "🎁 <b>Referral Settings</b>\n\n"
        f"Status: <b>{'ON' if on else 'OFF'}</b>\n"
        f"🎁 Join bonus: <b>{float(bot_settings.get('ref_join_bonus', 5) or 0):g} ৳</b>\n"
        f"💸 Deposit commission: <b>{float(bot_settings.get('ref_deposit_percent', 10) or 0):g}%</b>"
    )

def referral_settings_keyboard():
    on = bot_settings.get("ref_on", True)
    return {"inline_keyboard": [
        [{"text": f"{'🟢' if on else '🔴'} Referral: {'ON' if on else 'OFF'}", "callback_data": "ref_toggle", "style": "success" if on else "danger"}],
        [{"text": f"🎁 Join Bonus: ৳{float(bot_settings.get('ref_join_bonus', 5) or 0):g}", "callback_data": "ref_set_bonus", "style": "primary"}],
        [{"text": f"💸 Deposit Commission: {float(bot_settings.get('ref_deposit_percent', 10) or 0):g}%", "callback_data": "ref_set_percent", "style": "primary"}],
        [{"text": "⬅️ Back", "callback_data": "admin_home", "style": "primary"}],
    ]}

def usdt_settings_text():
    rate = float(bot_settings.get("usdt_rate", 0) or 0)
    shown = f"1 USDT = <b>৳{rate:g}</b>" if rate > 0 else "<b>Not set</b> (USDT is disabled for users)"
    return "💱 <b>USDT Price</b>\n\n" + shown

def usdt_settings_keyboard():
    return {"inline_keyboard": [
        [{"text": "✏️ Set USDT Price (BDT)", "callback_data": "cur_set_rate", "style": "primary"}],
        [{"text": "⬅️ Back", "callback_data": "admin_home", "style": "primary"}],
    ]}

def admin_panel_keyboard():
    return {"inline_keyboard": [
        [{"text": "🌐 Product Mgmt", "callback_data": "proxy_manage", "style": "success"},
         {"text": "👤 User Mgmt", "callback_data": "um_panel", "style": "primary"}],
        [{"text": "💳 Deposit Settings", "callback_data": "deposit_settings", "style": "primary"},
         {"text": "📋 Deposit Requests", "callback_data": "deposit_requests", "style": "success"}],
        [{"text": "🛍️ SELL24 Settings", "callback_data": "sell24_settings", "style": "primary"},
         {"text": "🎁 Referral Settings", "callback_data": "ref_settings", "style": "primary"}],
        [{"text": "💱 USDT Price", "callback_data": "cur_settings", "style": "primary"},
         {"text": "📢 Broadcast", "callback_data": "bc_start", "style": "success"}],
        [{"text": "👮 Admin Mgmt", "callback_data": "adm_mgmt", "style": "primary"},
         {"text": "🔗 Force Join", "callback_data": "fj_settings", "style": "primary"}],
        [{"text": "☎️ Support Link", "callback_data": "set_support_link", "style": "primary"},
         {"text": "💰 Deposit Admin Group", "callback_data": "set_deposit_group", "style": "success"}],
        [{"text": "🧾 Purchase Log Channel", "callback_data": "set_purchase_log_channel", "style": "primary"}],
        [{"text": "🎟️ Redeem Code Manager", "callback_data": "promo_admin", "style": "success"}],
        [{"text": "Close", "callback_data": "close_msg", "style": "danger"}],
    ]}




def record_daily_stat(user_id, stat_key, amount=1):
    return

def custom_button_rows(key):
    return []

def forward_button_rows(group):
    return []

# ===== REDEEM / PROMO CODE SYSTEM =====
_promo_lock = threading.RLock()

def promo_admin_keyboard():
    return {"inline_keyboard": [
        [{"text": "➕ Create Redeem Code", "callback_data": "promo_create", "style": "success"}],
        [{"text": "📋 View Codes", "callback_data": "promo_list", "style": "primary"}],
        [{"text": "⬅️ Back", "callback_data": "admin_home", "style": "primary"}],
    ]}

def promo_code_text(code, cfg):
    kinds = {"percent_all": "All products discount", "percent_product": "Specific product discount", "balance": "Free balance", "free_product": "Free product quantity"}
    return (f"🎟️ <b>{html.escape(code)}</b>\nType: {kinds.get(cfg.get('type'), cfg.get('type'))}\n"
            f"Value: {cfg.get('value', 0)}\nProduct: {html.escape(str(cfg.get('product') or 'All products'))}\n"
            f"Used: {len(cfg.get('used_by') or [])}/{int(cfg.get('max_uses') or 0)}")

def apply_redeem_code(uid, raw_code):
    code = str(raw_code or '').strip().upper()
    if not code:
        return False, 'Code দিন।'
    with _promo_lock:
        codes = bot_settings.setdefault('promo_codes', {})
        cfg = codes.get(code)
        if not cfg or not cfg.get('active', True):
            return False, '❌ Invalid বা বন্ধ Redeem Code.'
        user = get_user(uid)
        redeemed = user.get('redeemed_codes') or []
        if user.get('active_promo'):
            return False, '⚠️ আপনার আগের Redeem offer এখনো ব্যবহার হয়নি। আগে সেটি দিয়ে একটি purchase করুন।'
        if code in redeemed:
            return False, '⚠️ এই কোডটি আপনি আগে ব্যবহার করেছেন।'
        used = cfg.setdefault('used_by', [])
        limit = int(cfg.get('max_uses') or 0)
        if limit <= 0 or len(used) >= limit:
            return False, '❌ এই কোডের ব্যবহার সীমা শেষ।'
        kind = cfg.get('type')
        value = float(cfg.get('value') or 0)
        if kind == 'balance':
            update_balance(uid, value)
            update_reward_balance(uid, value)
            used.append(uid)
            redeemed.append(code)
            user['redeemed_codes'] = redeemed
            if db:
                bg(lambda: db.collection('users').document(str(uid)).set({'redeemed_codes': redeemed}, merge=True))
            save_db()
            return True, f'✅ {value:g}৳ ব্যালেন্স যোগ হয়েছে।'
        user['active_promo'] = {'code': code, 'type': kind, 'value': value, 'product': cfg.get('product'), 'max_uses': limit}
        redeemed.append(code)
        user['redeemed_codes'] = redeemed
        used.append(uid)
        if db:
            bg(lambda: db.collection('users').document(str(uid)).set({'redeemed_codes': redeemed, 'active_promo': user['active_promo']}, merge=True))
        save_db()
        if kind == 'percent_all':
            msg = f'✅ {value:g}% ছাড় চালু হয়েছে। পরবর্তী Local, SELL24 ও MailKini product purchase-এ প্রযোজ্য।'
        elif kind == 'percent_product':
            msg = f"✅ {html.escape(str(cfg.get('product')))}-এ {value:g}% ছাড় চালু হয়েছে।"
        else:
            msg = f"🎁 {html.escape(str(cfg.get('product')))}-এর {int(value)} পিস ফ্রি চালু হয়েছে।"
        return True, msg

def promo_discount(uid, product_name, quantity, unit_price):
    user = get_user(uid)
    promo = user.get('active_promo')
    if not isinstance(promo, dict):
        return float(unit_price) * int(quantity), 0.0, None
    kind = promo.get('type')
    if kind == 'percent_all' or (kind == 'percent_product' and str(promo.get('product')) == str(product_name)):
        discount = min(100.0, max(0.0, float(promo.get('value') or 0)))
        total = float(unit_price) * int(quantity)
        return round(total * (1 - discount / 100), 2), round(total * discount / 100, 2), promo
    if kind == 'free_product' and str(promo.get('product')) == str(product_name):
        free_qty = min(int(quantity), max(0, int(float(promo.get('value') or 0))))
        free_value = free_qty * float(unit_price)
        return round((int(quantity) - free_qty) * float(unit_price), 2), round(free_value, 2), promo
    return float(unit_price) * int(quantity), 0.0, None

# ===== PRODUCT / STORE SYSTEM (from original bot) =====
def store_products():
    return bot_settings.setdefault("store_products", {})

def product_size_label(name):
    """Extract size like 200 MB / 1GB from product name."""
    try:
        m = re.search(r'(\d+(?:\.\d+)?\s*(?:MB|GB|mb|gb))', str(name or ""), re.I)
        if m:
            return re.sub(r'\s+', ' ', m.group(1)).strip().upper().replace('MB', 'Mb').replace('GB', 'Gb')
    except Exception:
        pass
    return ""

_HEADER_WORDS = {
    "server", "ip", "host", "hostname", "port", "user", "username", "login",
    "pass", "password", "pwd", "email", "mail", "gmail", "token", "key",
    "apikey", "link", "url", "cookie", "country", "proxy", "vpn", "plan", "type"
}

def category_icon(category):
    return {"IP-PROXY": "🔒", "PREMIUM VPN": "🛡️", "TRUSTED MAIL": "📧", "META AI": "🤖"}.get(category, "📦")

def category_title(category):
    return {"IP-PROXY": "Proxy", "PREMIUM VPN": "VPN", "TRUSTED MAIL": "Mail", "META AI": "Meta AI"}.get(category, str(category or "Product"))

def _field_style(header):
    key = re.sub(r"[^a-z0-9]", "", str(header or "").lower())
    mapping = (
        (("server", "ip", "host", "hostname", "proxy"), "🌐", "IP"),
        (("port",), "🔌", "Port"),
        (("username", "user", "login"), "👤", "User"),
        (("password", "pass", "pwd"), "🔑", "Pass"),
        (("email", "mail", "gmail"), "📧", "Email"),
        (("link", "url"), "🔗", "Link"),
        (("token", "apikey", "key", "cookie"), "🔐", "Token"),
        (("country",), "🌍", "Country"),
    )
    for keys, icon, label in mapping:
        if key in keys:
            return icon, label
    nice = str(header or "").strip() or "Info"
    return "🔹", nice[:1].upper() + nice[1:]

def _cells_look_like_header(cells):
    usable = [str(c).strip() for c in (cells or []) if str(c).strip()]
    if not usable:
        return False
    hits = 0
    dataish = 0
    for raw in usable:
        low = re.sub(r"[^a-z0-9]", "", raw.lower())
        if "@" in raw or re.search(r"\d{3,}", raw) or len(raw) > 28:
            dataish += 1
        if low in _HEADER_WORDS:
            hits += 1
    if hits >= 1 and dataish == 0:
        return True
    if hits >= 1 and hits >= dataish:
        return True
    if dataish == 0 and all(len(c) <= 24 for c in usable):
        return True
    return False

def parse_sheet_rows(content):
    text = str(content or "").lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []
    sample = lines[0]
    if sample.count("\t") >= 1 and sample.count("\t") >= sample.count(","):
        delim = "\t"
    elif sample.count(";") > sample.count(",") and sample.count(";") >= 1:
        delim = ";"
    elif sample.count("|") > sample.count(",") and sample.count("|") >= 1:
        delim = "|"
    else:
        delim = ","
    rows = []
    for row in csv.reader(lines, delimiter=delim):
        cells = [str(c).strip() for c in row]
        while cells and not cells[-1]:
            cells.pop()
        if any(cells):
            rows.append(cells)
    return rows

def _stock_line(cells):
    buf = io.StringIO()
    csv.writer(buf).writerow([str(c).strip() for c in cells])
    return buf.getvalue().strip("\r\n")

def split_stock_line(line, columns):
    try:
        row = next(csv.reader([str(line or "")]))
    except Exception:
        row = [str(line or "")]
    row = [str(c).strip() for c in row]
    if columns:
        if len(row) < len(columns):
            row += [""] * (len(columns) - len(row))
        return row[:len(columns)]
    return row or [str(line or "")]

def ingest_product_csv(name, content):
    """Row 1 = column names (server/port/email/...). Rows from 2 = stock."""
    rows = parse_sheet_rows(content)
    if not rows:
        return 0, []
    product = store_products()[name]
    columns = [str(c).strip() for c in (product.get("columns") or []) if str(c).strip()]
    start = 0
    if _cells_look_like_header(rows[0]):
        if not columns or not (product.get("stock") or []):
            columns = [str(c).strip() for c in rows[0]]
            while columns and not columns[-1]:
                columns.pop()
            product["columns"] = columns
        start = 1
    added = []
    for cells in rows[start:]:
        if not any(str(c).strip() for c in cells):
            continue
        added.append(_stock_line(cells))
    product.setdefault("stock", []).extend(added)
    return len(added), product.get("columns") or []

def product_package_parts(name, product):
    package = str(name or "").strip()
    sub = ""
    m = re.search(r'(\d+(?:\.\d+)?)\s*(MB|GB)', package, re.I)
    if m:
        num = m.group(1)
        if num.endswith(".0"):
            num = num[:-2]
        sub = f"{num}-{m.group(2).upper()}"
        package = (package[:m.start()] + package[m.end():]).strip(" -|/")
    elif product.get("spec_value"):
        unit = "MB" if product.get("unit_type") == "mb" else "Days"
        sub = f"{product.get('spec_value')}-{unit}"
    package = re.sub(r"\s+", "-", package).strip("-") or str(name)
    return package, sub

def _copy_value(cells):
    return ":".join(str(c).strip() for c in cells if str(c).strip())

def _smart_stock_fields(raw, columns, category=""):
    """Split stock line into labeled fields (proxy / mail / generic)."""
    cells = split_stock_line(raw, columns)
    labels = list(columns) if columns else []

    if labels:
        if len(cells) < len(labels):
            cells += [""] * (len(labels) - len(cells))
        return cells[:len(labels)], labels

    if len(cells) > 1:
        if len(cells) >= 4:
            labels = ["server", "port", "username", "password"]
        elif len(cells) == 3:
            labels = ["server", "port", "password"]
        elif len(cells) == 2:
            if "@" in str(cells[0]):
                labels = ["email", "password"]
            else:
                labels = ["server", "port"]
        else:
            labels = ["Data"]
        return cells, labels

    one = str(cells[0] if cells else raw or "").strip()

    # email + password
    if "@" in one:
        for sep in (":", ",", "|", ";"):
            if sep in one:
                left, right = one.split(sep, 1)
                left, right = left.strip(), right.strip()
                if left and right and "@" in left:
                    return [left, right], ["email", "password"]

    # proxy host:port:user:pass
    if ":" in one:
        parts = [p.strip() for p in one.split(":") if p.strip() != ""]
        if len(parts) >= 4:
            if parts[1].isdigit():
                return parts[:4], ["server", "port", "username", "password"]
            # user:pass:host:port
            return [parts[2], parts[3], parts[0], parts[1]], ["server", "port", "username", "password"]
        if len(parts) == 3:
            if parts[1].isdigit():
                return parts, ["server", "port", "password"]
            return parts, ["server", "username", "password"]
        if len(parts) == 2:
            if parts[1].isdigit():
                return parts, ["server", "port"]
            return parts, ["server", "password"]

    return [one], ["Data"]


def build_delivery(name, product, delivered, total):
    """Clean delivery — no Copy buttons. Tap <code> values to copy."""
    from datetime import timedelta
    columns = [str(c).strip() for c in (product.get("columns") or []) if str(c).strip()]
    order_id = "ORD-" + uuid.uuid4().hex[:8].upper()
    now = datetime.utcnow() + timedelta(hours=6)
    package, sub = product_package_parts(name, product)
    cat = category_title(product.get("category"))
    category = str(product.get("category") or "")
    lines = [
        "✅ <b>Delivery Successful!</b>",
        "",
        f"🧾 Order ID: <code>{order_id}</code>",
        f"📅 Time: {now.strftime('%Y-%m-%d %I:%M %p')}",
        f"📦 Category: {html.escape(cat)}",
        f"📁 Package: {html.escape(package)}",
    ]
    if sub:
        lines.append(f"📂 Sub Package: {html.escape(sub)}")
    lines.append("")

    for i, raw in enumerate(delivered, 1):
        cells, labels = _smart_stock_fields(raw, columns, category)
        lines.append(f"🛒 <b>Item {i}:</b>")
        shown = 0
        for idx, label in enumerate(labels):
            value = str(cells[idx] if idx < len(cells) else "").strip()
            if not value:
                continue
            icon, nice = _field_style(label)
            lines.append(f"{icon} {html.escape(nice)}: <code>{html.escape(value)}</code>")
            shown += 1
        if shown == 0:
            lines.append(f"🔹 Data: <code>{html.escape(str(raw))}</code>")
        if i < len(delivered):
            lines.append("〰️〰️〰️〰️〰️〰️〰️〰️")

    lines.append("")
    lines.append(f"📦 Qty: <b>{len(delivered)}</b>")
    lines.append(f"💎 Paid: <b>{fmt_money(total)}</b>")
    # Exact uploaded values only — add 1-click copy buttons for email/pass fields
    copy_kb = []
    for i, raw in enumerate(delivered, 1):
        cells, labels = _smart_stock_fields(raw, columns, category)
        row_btns = []
        for idx, label in enumerate(labels):
            value = str(cells[idx] if idx < len(cells) else "").strip()
            if not value:
                continue
            key = re.sub(r"[^a-z0-9]", "", str(label or "").lower())
            if key in ("email", "mail", "gmail", "password", "pass", "pwd", "username", "user", "login", "token", "refresh_token", "client_id"):
                icon, nice = _field_style(label)
                btn_text = f"{icon} {nice}" if len(delivered) == 1 else f"{icon}{i}"
                row_btns.append({"text": btn_text[:32], "copy_text": {"text": value}, "style": "primary"})
                if len(row_btns) >= 3:
                    copy_kb.append(row_btns)
                    row_btns = []
        if row_btns:
            copy_kb.append(row_btns)
        # Always include full raw line copy so delivery matches upload 100%
        copy_kb.append([{"text": f"📋 Item {i} raw", "copy_text": {"text": str(raw)}, "style": "success"}])
    return "\n".join(lines), copy_kb, order_id


def delivery_csv_text(product, delivered):
    columns = [str(c).strip() for c in (product.get("columns") or []) if str(c).strip()]
    buf = io.StringIO()
    writer = csv.writer(buf)
    if columns:
        writer.writerow(columns)
    for raw in delivered:
        writer.writerow(split_stock_line(raw, columns) if columns else [str(raw)])
    return buf.getvalue()

def csv_upload_hint(category):
    if category == "IP-PROXY":
        sample = (
            "১ নম্বর লাইন = কলামের নাম (A B C D)\n"
            "<code>server,port,username,password</code>\n\n"
            "২ নম্বর লাইন থেকে প্রোডাক্ট:\n"
            "<code>niceproxy.io,17521,user1,pass1</code>\n"
            "<code>niceproxy.io,17522,user2,pass2</code>"
        )
    else:
        sample = (
            "১ নম্বর লাইন = কোন কলামে কী আছে\n"
            "<code>email,password</code>\n\n"
            "২ নম্বর লাইন থেকে প্রোডাক্ট:\n"
            "<code>user@gmail.com,pass123</code>\n"
            "<code>user2@gmail.com,pass456</code>"
        )
    return (
        "📤 CSV/TXT পাঠান।\n\n"
        f"{sample}\n\n"
        "ইউজার ৬টার কম কিনলে এই কলাম অনুযায়ী মেসেজ পাবে (১ ক্লিকে কপি)।\n"
        "৬ বা তার বেশি কিনলে CSV ফাইল পাবে।"
    )

def store_main_keyboard():
    """Buy Product menu: product categories only; account actions stay in the main menu."""
    return {
        "keyboard": [
            [{"text": "🔒 Buy Proxy", "style": "success"}, {"text": "📧 Buy Mail", "style": "success"}],
            [{"text": "🛡️ Buy VPN", "style": "success"}, {"text": "🤖 Meta AI", "style": "success"}],
            [{"text": "⬅️ Back", "style": "danger"}],
        ],
        "resize_keyboard": True
    }


# ==========================================
# MailKini VPN-only reseller integration
# API key must be provided as MAILKINI_API_KEY environment variable.
# ==========================================
MAILKINI_BASE = "https://mailkini.com/api/v1"
MAILKINI_API_KEY = os.getenv("MAILKINI_API_KEY", "").strip()

# SELL24 credentials are read only from the hosting environment.
SELL24_API_KEY = os.getenv("SELL24_API_KEY", "").strip()

SELL24_BASE = "https://securesell24.com/api/v1"
# The Special Services API documentation shows these exact paths under /api,
# not /api/v1. Keep a separate base to avoid silently calling the wrong route.
SELL24_SERVICES_BASE = "https://securesell24.com/api"
_sell24_http = requests.Session()
_mount_pool(_sell24_http)
_sell24_services_cache = {"at": {}, "items": {}}
_sell24_services_lock = threading.Lock()
_sell24_catalog_cache = {"at": 0, "items": []}
_sell24_catalog_lock = threading.Lock()

_mail_otp_sessions = {}
_2fa_sessions = {}  # chat_id -> {"secret": cleaned base32, "label": optional}

def _normalize_2fa_secret(raw):
    """Accept 16–32 char Base32 TOTP secrets (spaces/dashes ignored)."""
    s = re.sub(r"[\s=-]+", "", str(raw or "").strip().upper())
    if not re.fullmatch(r"[A-Z2-7]{16,32}", s):
        return None
    pad = (-len(s)) % 8
    return s + ("=" * pad)

def generate_2fa_code(secret):
    """Return (ok, code_dict_or_error)."""
    cleaned = _normalize_2fa_secret(secret)
    if not cleaned:
        return False, "Invalid 2FA key. Use 16–32 Base32 characters (A–Z, 2–7)."
    try:
        totp = pyotp.TOTP(cleaned)
        code = totp.now()
        remaining = 30 - (int(time.time()) % 30)
        return True, {"code": str(code), "remaining": int(remaining), "secret": cleaned}
    except Exception as e:
        return False, f"Could not generate code: {str(e)[:120]}"

def _2fa_result_text(code, remaining, label=""):
    title = "🔐 <b>2FA</b>" + (f" — {html.escape(label)}" if label else "")
    return (
        f"{title}\n\n"
        f"🔢 Code: <code>{html.escape(str(code))}</code>\n"
        f"⏳ Valid: <b>{int(remaining)}</b>s"
    )

def _2fa_result_kb(code=None):
    """Copy button copies ONLY the 6-digit code, not the whole dict."""
    rows = []
    code_str = str(code or "").strip()
    if code_str:
        rows.append([{"text": f"📋 {code_str}", "copy_text": {"text": code_str}, "style": "success"}])
    rows.append([{"text": "🔄 Refresh Code", "callback_data": "2fa_refresh", "style": "primary"}])
    rows.append([{"text": "➕ New Key", "callback_data": "2fa_new_key", "style": "danger"}])
    return {"inline_keyboard": rows}


def fetch_outlook_otp(email, password, refresh_token, client_id=None):
    client_id = (client_id or "9e5f94bc-e8a4-4e73-b8be-63364c29d753").strip()
    refresh_token = (refresh_token or "").strip()
    if not refresh_token:
        return {"success": False, "error": "refresh_token missing"}
    try:
        tr = tg_session.post("https://login.microsoftonline.com/common/oauth2/v2.0/token", data={
            "client_id": client_id, "grant_type": "refresh_token", "refresh_token": refresh_token,
            "scope": "https://graph.microsoft.com/.default offline_access",
        }, timeout=10)
        tj = tr.json() if tr.content else {}
        access_token = tj.get("access_token")
        if not access_token:
            return {"success": False, "error": f"Token failed: {tj.get('error_description') or tj.get('error') or tr.status_code}"}
        mr = tg_session.get(
            "https://graph.microsoft.com/v1.0/me/messages?$top=6&$orderby=receivedDateTime desc&$select=subject,from,bodyPreview,body,receivedDateTime",
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"}, timeout=10)
        if not mr.ok:
            return {"success": False, "error": f"Graph HTTP {mr.status_code}"}
        items = (mr.json() or {}).get("value") or []
        if not items:
            return {"success": False, "error": "Inbox empty"}
        for it in items:
            subject = it.get("subject") or ""
            preview = it.get("bodyPreview") or ""
            try:
                body = ((it.get("body") or {}).get("content") or "")
            except Exception:
                body = ""
            code = extract_otp_code(f"{subject}\n{preview}\n{body}")
            if code:
                frm = ((it.get("from") or {}).get("emailAddress") or {}).get("address") or "Unknown"
                return {"success": True, "code": code, "from": frm, "subject": subject, "preview": preview, "time": it.get("receivedDateTime") or ""}
        return {"success": False, "error": "No OTP code found"}
    except Exception as e:
        return {"success": False, "error": str(e)[:180]}

def _mail_otp_result_kb():
    return {"inline_keyboard": [[{"text": "🔄 Refresh", "callback_data": "mail_otp_refresh", "style": "primary"}]]}

def sell24_request(method, endpoint, payload=None, params=None):
    key = os.getenv("SELL24_API_KEY", "").strip()
    if not key:
        raise RuntimeError("SELL24_API_KEY is not configured in hosting environment")
    last_err = None
    for attempt in range(2):
        try:
            response = _sell24_http.request(method, SELL24_BASE + endpoint, json=payload, params=params,
                headers={"X-API-Key": key, "Accept": "application/json"}, timeout=45)
            try:
                data = response.json()
            except Exception:
                raise RuntimeError(f"SELL24 returned HTTP {response.status_code}")
            if not response.ok or not data.get("success"):
                message = data.get("message") or data.get("error") or f"SELL24 HTTP {response.status_code}"
                raise RuntimeError(str(message)[:180])
            return data
        except (requests.exceptions.Timeout, requests.exceptions.ConnectionError) as e:
            last_err = e
            if attempt == 0:
                time.sleep(1.5)
                continue
            raise RuntimeError("SELL24 সার্ভার স্লো/টাইমআউট। কিছুক্ষণ পর আবার চেষ্টা করুন।")
        except RuntimeError:
            raise
        except Exception as e:
            raise RuntimeError(str(e)[:180])
    raise RuntimeError(str(last_err)[:180] if last_err else "SELL24 request failed")

def _sell24_unwrap_payload(data):
    """Normalize common SELL24 API response envelopes without changing product fields."""
    if not isinstance(data, dict):
        return data
    payload = data.get("data")
    if isinstance(payload, dict):
        return payload
    if isinstance(payload, list):
        return payload
    return data

def sell24_service_request(service_type):
    """Fetch documented multi-tier Proxy/VPN brands and variants."""
    service_type = str(service_type).lower().strip()
    if service_type not in ("proxy", "vpn"):
        raise ValueError("Unsupported SELL24 service type")
    key = os.getenv("SELL24_API_KEY", "").strip()
    if not key:
        raise RuntimeError("SELL24_API_KEY is not configured in hosting environment")
    url = SELL24_SERVICES_BASE + f"/services/{service_type}"
    response = _sell24_http.get(url, headers={"X-API-Key": key, "Accept": "application/json"}, timeout=45)
    try:
        data = response.json()
    except Exception:
        raise RuntimeError(f"SELL24 {service_type} service returned HTTP {response.status_code}")
    if not response.ok or not isinstance(data, dict) or not data.get("success"):
        message = data.get("message") or data.get("error") or f"SELL24 {service_type} HTTP {response.status_code}"
        raise RuntimeError(str(message)[:180])
    brands = data.get("brands")
    if not isinstance(brands, list):
        raise RuntimeError(f"SELL24 {service_type} response has no brands list")
    return [b for b in brands if isinstance(b, dict)]

def sell24_service_variants(service_type, force=False):
    """Flatten service brands into selectable variants while preserving both IDs."""
    service_type = str(service_type).lower().strip()
    now = time.time()
    with _sell24_services_lock:
        if not force and now - _sell24_services_cache["at"].get(service_type, 0) < 60:
            return list(_sell24_services_cache["items"].get(service_type, []))
        brands = sell24_service_request(service_type)
        flattened = []
        for brand in brands:
            brand_id = brand.get("id")
            brand_name = str(brand.get("name") or f"Brand {brand_id}")
            variants = brand.get("variants")
            if not isinstance(variants, list):
                continue
            for variant in variants:
                if not isinstance(variant, dict) or variant.get("id") is None:
                    continue
                variant_id = variant.get("id")
                try:
                    price = float(variant.get("price") or 0)
                except (TypeError, ValueError):
                    price = 0.0
                try:
                    stock = int(variant.get("stock") or 0)
                except (TypeError, ValueError):
                    stock = 0
                # Stable, namespaced local key; supplier brand/variant IDs remain separate.
                local_id = f"svc:{service_type}:{brand_id}:{variant_id}"
                variant_name = str(variant.get("name") or f"Variant {variant_id}")
                full_name = f"{brand_name} — {variant_name}"
                if service_type == "proxy" and variant.get("proxy_type"):
                    full_name += f" ({variant.get('proxy_type')})"
                # Proxy: stock 0 মানে Infinity — add/buy দুটোই চালু থাকবে
                if service_type == "proxy":
                    is_available = True
                    stock_out = None if stock <= 0 else stock
                else:
                    is_available = stock > 0
                    stock_out = stock
                flattened.append({
                    "id": local_id, "name": full_name, "brand_name": brand_name,
                    "brand_id": str(brand_id), "variant_id": str(variant_id),
                    "service_type": service_type, "service_variant_name": variant_name,
                    "proxy_type": str(variant.get("proxy_type") or ""),
                    "api_price": price, "stock": stock_out,
                    "logo_url": str(brand.get("logo_url") or ""),
                    "is_available": is_available,
                    "_sell24_special_service": True,
                })
        _sell24_services_cache["at"][service_type] = now
        _sell24_services_cache["items"][service_type] = flattened
        return list(flattened)

def sell24_products(force=False):
    now = time.time()
    with _sell24_catalog_lock:
        if not force and now - _sell24_catalog_cache["at"] < 60:
            return list(_sell24_catalog_cache["items"])
        response_data = sell24_request("GET", "/products")
        data = _sell24_unwrap_payload(response_data)

        # Support common API envelopes: data.products, data.items, data.data, etc.
        items = None
        pending = [data]
        seen = set()
        while pending and items is None:
            current = pending.pop(0)
            if id(current) in seen:
                continue
            seen.add(id(current))
            if isinstance(current, list):
                if all(isinstance(item, dict) for item in current):
                    items = current
                continue
            if isinstance(current, dict):
                for key in ("products", "items", "results", "records", "data"):
                    value = current.get(key)
                    if isinstance(value, list) and all(isinstance(item, dict) for item in value):
                        items = value
                        break
                    if isinstance(value, dict):
                        pending.append(value)
        if items is None:
            raise RuntimeError("SELL24 product list response format is invalid or empty")
        items = [item for item in items if isinstance(item, dict)]
        _sell24_catalog_cache.update({"at": now, "items": items})
        return list(items)

def sell24_user_price(product):
    """Customer price: custom override first, else API base + markup %."""
    pid = str(product.get("id") or product.get("slug") or "")
    overrides = bot_settings.setdefault("sell24_price_overrides", {})
    if pid and pid in overrides:
        try:
            return round(max(0.0, float(overrides[pid])), 2)
        except Exception:
            pass
    # Special Services variants expose api_price, not final_price/base_price.
    base = float(product.get("api_price", product.get("final_price", product.get("base_price", 0))) or 0)
    markup = max(0.0, float(bot_settings.get("sell24_markup_percent", 10.0) or 0))
    return round(base * (1 + markup / 100.0), 2)

def sell24_hidden_ids():
    return set(str(x) for x in bot_settings.get("sell24_hidden_products", []))

def sell24_added_ids():
    added = bot_settings.setdefault("sell24_added_products", {})
    if isinstance(added, list):
        return set(str(x) for x in added)
    return set(str(k) for k in (added or {}).keys())

def sell24_is_user_visible(pid):
    """Only admin-added and not-hidden products are shown to users."""
    pid = str(pid)
    if pid in sell24_hidden_ids():
        return False
    added = sell24_added_ids()
    if not added:
        return False
    return pid in added

_sell24_catalog_error = ""
_sell24_categories_cache = {"at": 0, "items": []}
_sell24_categories_lock = threading.Lock()

def sell24_categories(force=False):
    """Read the documented category catalog; never assume supplier category IDs."""
    now = time.time()
    with _sell24_categories_lock:
        if not force and now - _sell24_categories_cache["at"] < 300:
            return list(_sell24_categories_cache["items"])
        response = sell24_request("GET", "/categories")
        payload = _sell24_unwrap_payload(response)
        categories = payload.get("categories", []) if isinstance(payload, dict) else []
        if not isinstance(categories, list):
            raise RuntimeError("SELL24 categories response format is invalid")
        categories = [x for x in categories if isinstance(x, dict)]
        _sell24_categories_cache.update({"at": now, "items": categories})
        return list(categories)

def _sell24_norm(value):
    return re.sub(r"[^a-z0-9]+", " ", str(value or "").lower()).strip()

def _sell24_product_category_values(product):
    values = []
    for key in ("category", "category_id", "cat_id", "category_name"):
        value = product.get(key) if isinstance(product, dict) else None
        if isinstance(value, dict):
            values.extend(value.get(k) for k in ("id", "cat_id", "title", "name", "slug"))
        elif value is not None:
            values.append(value)
    return [_sell24_norm(v) for v in values if v is not None]

def _sell24_category_aliases(category):
    cat = str(category).upper()
    if cat == "IP-PROXY":
        return ("proxy", "proxies", "ip proxy", "ip-proxy", "ip_proxy")
    if cat == "PREMIUM VPN":
        return ("vpn", "premium vpn", "virtual private network")
    if cat == "TRUSTED MAIL":
        return ("mail", "email", "e mail", "trusted mail")
    return ()

def _sell24_matches_api_category(product, category, categories):
    aliases = tuple(_sell24_norm(x) for x in _sell24_category_aliases(category))
    if not aliases:
        return False
    product_values = _sell24_product_category_values(product)
    for cat in categories:
        if not isinstance(cat, dict):
            continue
        cat_values = [_sell24_norm(cat.get(k)) for k in ("id", "cat_id", "title", "name", "slug") if cat.get(k) is not None]
        if not any(any(a == cv or a in cv or cv in a for a in aliases) for cv in cat_values):
            continue
        # Match category id OR title/name carried by the product object.
        if any(v in product_values for v in cat_values if v):
            return True
    return False

def sell24_products_for_category(category):
    """Admin catalog: use dedicated Special Services API for Proxy/VPN."""
    global _sell24_catalog_error
    out = []
    _sell24_catalog_error = ""
    cat = str(category).upper().strip()
    if cat in ("IP-PROXY", "PREMIUM VPN"):
        service_type = "proxy" if cat == "IP-PROXY" else "vpn"
        try:
            out = sell24_service_variants(service_type, force=False)
            if not out:
                _sell24_catalog_error = f"SELL24 {service_type.upper()} API returned no brands/variants"
        except Exception as e:
            _sell24_catalog_error = str(e)[:180]
            print(f"sell24 {service_type} service catalog: {e}")
        return out
    try:
        products = sell24_products(force=False)
        if cat in ("ALL", "ALL PRODUCTS", "*"):
            return products
        for product in products:
            # Keep out-of-stock items in the admin catalog so they can be
            # added/visible; purchase-time availability is checked separately.
            if cat == "TRUSTED MAIL" and _sell24_matches_store_category(product, cat):
                out.append(product)
    except Exception as e:
        _sell24_catalog_error = str(e)[:180]
        print(f"sell24_products_for_category: {e}")
    return out

def sell24_add_category_keyboard():
    return {"inline_keyboard": [
        [{"text": "📧 Mail", "callback_data": "s24_add_cat_TRUSTED MAIL", "style": "primary"}],
        [{"text": "🔒 Proxy", "callback_data": "s24_add_cat_IP-PROXY", "style": "primary"}],
        [{"text": "🛡️ VPN", "callback_data": "s24_add_cat_PREMIUM VPN", "style": "success"}],
        [{"text": "📦 All Products", "callback_data": "s24_add_cat_ALL", "style": "primary"}],
        [{"text": "⬅️ Back", "callback_data": "sell24_settings", "style": "primary"}],
    ]}

def sell24_add_list_keyboard(category):
    rows = []
    added = sell24_added_ids()
    products = sell24_products_for_category(category)
    for p in products[:45]:
        pid = str(p.get("id") or p.get("slug") or "")
        if not pid:
            continue
        name = str(p.get("name") or p.get("title") or p.get("slug") or "Product").strip()
        if p.get("_sell24_special_service"):
            api_base = float(p.get("api_price", 0) or 0)
            raw_stock = p.get("stock")
            if p.get("service_type") == "proxy" and (raw_stock is None or int(raw_stock or 0) <= 0):
                stock_text = "Infinity"
            else:
                stock_text = str(int(raw_stock or 0))
            is_on = pid in added
            mark = "✅ " if is_on else "➕ "
            label = f"{mark}{name[:28]} | ৳{api_base:g} | {stock_text}"
            callback = f"s24_add_pick_{pid}"
        else:
            api_base = float(p.get("final_price", p.get("base_price", 0)) or 0)
            stock = p.get("stock", 0)
            is_on = pid in added
            mark = "✅ " if is_on else "➕ "
            label = f"{mark}{name[:40]} | ৳{api_base:g} | {stock}"
            callback = f"s24_add_pick_{pid}"
        rows.append([{"text": label[:64], "callback_data": callback[:64],
                      "style": "success" if not is_on else "primary"}])
    if not rows:
        err = globals().get("_sell24_catalog_error", "")
        msg = ("⚠️ SELL24 API error: " + err) if err else "📦 No matching products in this category."
        rows.append([{"text": msg[:64], "callback_data": "dummy_alert", "style": "danger"}])
    rows.append([{"text": "🔄 Refresh", "callback_data": f"s24_add_cat_{category}", "style": "primary"}])
    rows.append([{"text": "⬅️ Category", "callback_data": "s24_add_menu", "style": "primary"}])
    return {"inline_keyboard": rows}

def sell24_delete_list_keyboard():
    rows = []
    added = bot_settings.setdefault("sell24_added_products", {})
    if isinstance(added, list):
        added = {str(x): {} for x in added}
        bot_settings["sell24_added_products"] = added
    catalog = {}
    try:
        for p in sell24_products(force=False):
            catalog[str(p.get("id") or p.get("slug") or "")] = p
    except Exception:
        pass
    for pid, meta in sorted(added.items(), key=lambda x: str((x[1] or {}).get("name") or x[0]).lower()):
        meta = meta or {}
        name = meta.get("name") or (catalog.get(pid) or {}).get("name") or pid
        price = bot_settings.get("sell24_price_overrides", {}).get(pid)
        if price is None and pid in catalog:
            price = sell24_user_price(catalog[pid])
        price_txt = f"৳{float(price):g}" if price is not None else "-"
        rows.append([{
            "text": f"🗑️ {str(name)[:24]} | {price_txt}",
            "callback_data": f"s24_del_do_{pid}",
            "style": "danger"
        }])
    if not rows:
        rows.append([{"text": "📦 No added products", "callback_data": "dummy_alert", "style": "primary"}])
    rows.append([{"text": "⬅️ Back", "callback_data": "sell24_settings", "style": "primary"}])
    return {"inline_keyboard": rows}

def sell24_price_picker():
    """List admin-added SELL24 products, including Proxy/VPN Special Services variants."""
    rows = []
    products_by_id = {}

    try:
        for p in sell24_products(force=True):
            pid = str(p.get("id") or p.get("slug") or "")
            if pid:
                products_by_id[pid] = p
    except Exception as exc:
        print(f"SELL24 price list catalog refresh: {exc}")

    # Proxy/VPN Special Services use a separate API.
    for service_type in ("proxy", "vpn"):
        try:
            for p in sell24_service_variants(service_type, force=True):
                pid = str(p.get("id") or "")
                if pid:
                    products_by_id[pid] = p
        except Exception as exc:
            print(f"SELL24 {service_type} price list refresh: {exc}")

    overrides = bot_settings.setdefault("sell24_price_overrides", {})
    added = sell24_added_ids()
    pool = [p for pid, p in products_by_id.items() if not added or pid in added]

    for p in pool[:60]:
        pid = str(p.get("id") or p.get("slug") or "")
        if not pid:
            continue
        name = str(p.get("name") or p.get("title") or pid)
        api_base = float(p.get("api_price", p.get("final_price", p.get("base_price", 0))) or 0)
        current = sell24_user_price(p)
        mark = "✏️ " if pid in overrides else ""
        rows.append([{
            "text": f"{mark}{name[:25]} | ৳{current:g} (API {api_base:g})"[:64],
            "callback_data": f"s24_price_{pid}"[:64],
            "style": "primary"
        }])

    if not rows:
        rows.append([{"text": "📦 Add products first or check SELL24 API", "callback_data": "s24_add_menu", "style": "danger"}])
    rows.append([{"text": "📊 Global Markup %", "callback_data": "s24_markup_set", "style": "success"}])
    rows.append([{"text": "🔄 Refresh", "callback_data": "s24_price_list", "style": "primary"}])
    rows.append([{"text": "⬅️ Back", "callback_data": "sell24_settings", "style": "primary"}])
    return {"inline_keyboard": rows}

def sell24_hide_keyboard():
    rows = []
    try:
        products = sell24_products(force=False)
    except Exception:
        products = []
    hidden = sell24_hidden_ids()
    added = sell24_added_ids()
    pool = [p for p in products if str(p.get("id") or p.get("slug") or "") in added] if added else products[:40]
    for p in pool[:40]:
        pid = str(p.get("id") or p.get("slug") or "")
        if not pid:
            continue
        name = str(p.get("name") or "Product")
        is_hid = pid in hidden
        rows.append([{
            "text": f"{'🙈' if is_hid else '👁️'} {name[:32]}",
            "callback_data": f"s24_hide_tog_{pid}",
            "style": "danger" if is_hid else "success"
        }])
    if not rows:
        rows.append([{"text": "📦 No products", "callback_data": "dummy_alert", "style": "danger"}])
    rows.append([{"text": "🔄 Refresh", "callback_data": "s24_hide_list", "style": "primary"}])
    rows.append([{"text": "⬅️ Back", "callback_data": "sell24_settings", "style": "primary"}])
    return {"inline_keyboard": rows}

def sell24_store_keyboard(products):
    rows = []
    hidden = sell24_hidden_ids()
    visible_products = [
        p for p in products
        if str(p.get("id") or p.get("slug") or "")
        and sell24_is_user_visible(str(p.get("id") or p.get("slug") or ""))
    ]
    for p in visible_products[:35]:
        pid = str(p.get("id") or p.get("slug") or "")
        name = str(p.get("name") or "Product")
        st = p.get("stock")
        if st is None and p.get("service_type") == "proxy":
            stock_text = "∞"
        elif st is None:
            stock_text = "N/A"
        else:
            stock_text = str(max(0, int(st or 0)))
        rows.append([{"text": f"🛍️ {name[:30]} | {fmt_money(sell24_user_price(p))} | Stock: {stock_text}",
                      "callback_data": f"s24_product_{pid}", "style": "success"}])
    if not rows:
        rows.append([{"text": "📦 No available products", "callback_data": "dummy_alert", "style": "danger"}])
    rows.extend([
        [{"text": "🔄 Refresh", "callback_data": "s24_store_refresh", "style": "primary"}],
        [{"text": "⬅️ Back", "callback_data": "buy_product", "style": "primary"}]
    ])
    return {"inline_keyboard": rows}

def show_sell24_store(chat_id, msg_id=None, force=False):
    if not bot_settings.get("sell24_enabled", False) or not bot_settings.get("sell24_store_visible", True):
        body = "🛍️ <b>SELL24 Store</b> এখন বন্ধ আছে।"
        markup = {"inline_keyboard":[[{"text":"⬅️ Back","callback_data":"buy_product"}]]}
    else:
        try:
            products = sell24_products(force=force)
            products = list(products)
            for service_type in ("proxy", "vpn"):
                try:
                    products.extend(sell24_service_variants(service_type, force=force))
                except Exception as service_error:
                    print(f"SELL24 {service_type} store catalog: {service_error}")
            body = "🛍️ <b>SELL24 PRODUCTS</b>\\n\\nপ্রোডাক্ট সিলেক্ট করুন। মূল্যতে বটের সার্ভিস চার্জ অন্তর্ভুক্ত।"
            markup = sell24_store_keyboard(products)
        except Exception as e:
            body = "❌ SELL24 catalog load হয়নি।\\n" + html.escape(str(e)[:160])
            markup = {"inline_keyboard":[[{"text":"🔄 Retry","callback_data":"s24_store_refresh"}],[{"text":"⬅️ Back","callback_data":"buy_product"}]]}
    if msg_id:
        edit_message(chat_id, msg_id, render_body_text(body), reply_markup=markup)
    else:
        send_message(chat_id, render_body_text(body), reply_markup=markup)

def sell24_get_product(product_key):
    product_key = str(product_key)
    if product_key.startswith("svc:"):
        parts = product_key.split(":")
        if len(parts) != 4 or parts[1] not in ("proxy", "vpn"):
            raise RuntimeError("Invalid SELL24 service product ID")
        service_type = parts[1]
        variants = sell24_service_variants(service_type, force=False)
        product = next((p for p in variants if str(p.get("id")) == product_key), None)
        if not product:
            variants = sell24_service_variants(service_type, force=True)
            product = next((p for p in variants if str(p.get("id")) == product_key), None)
        if not product:
            raise RuntimeError("SELL24 service variant not found. Refresh the product list.")
        return product
    products = sell24_products()
    product = next((p for p in products if str(p.get("id")) == product_key or str(p.get("slug")) == product_key), None)
    if not product:
        response_data = sell24_request("GET", f"/products/{product_key}")
        data = _sell24_unwrap_payload(response_data)
        if isinstance(data, dict):
            product = data.get("product") or data.get("item") or data
        else:
            product = {}
    if not product:
        raise RuntimeError("Product not found")
    return product

def _s24_qty_kb(pid, qty):
    return {"inline_keyboard": [
        [{"text": "➖", "callback_data": f"s24_qty_dec_{pid}", "style": "danger"},
         {"text": f"Qty: {qty}", "callback_data": "dummy_alert", "style": "primary"},
         {"text": "➕", "callback_data": f"s24_qty_inc_{pid}", "style": "success"}],
        [{"text": "✏️ Enter quantity", "callback_data": f"s24_qty_custom_{pid}", "style": "primary"}],
        [{"text": "✅ Confirm Buy", "callback_data": f"s24_buy_{pid}", "style": "success"}],
        [{"text": "⬅️ Products", "callback_data": "s24_store_refresh", "style": "primary"}],
    ]}

def sell24_product_detail(chat_id, msg_id, product_key, qty=1):
    product = sell24_get_product(product_key)
    pid = str(product.get("id") or product.get("slug"))
    if not sell24_is_user_visible(pid):
        raise RuntimeError("This product is not available")
    features = product.get("features") or []
    feat_text = ", ".join(map(str, features))[:300] if features else ""
    unit = sell24_user_price(product)
    raw_stock = product.get("stock")
    is_proxy_inf = (product.get("service_type") == "proxy" and raw_stock is None)
    stock = 0 if raw_stock is None else max(0, int(raw_stock or 0))
    qty = max(1, int(qty or 1))
    if not is_proxy_inf and stock > 0:
        qty = min(qty, stock)
    temp = temp_data.get(chat_id) or {}
    temp["s24_qty"] = qty
    temp["s24_pid"] = pid
    temp_data[chat_id] = temp
    stock_label = "∞" if is_proxy_inf else str(stock)
    body = (
        f"🛍️ <b>{html.escape(str(product.get('name') or 'Product'))}</b>\n"
        f"📂 Category: {html.escape(str(product.get('category') or product.get('service_type') or 'Other'))}\n"
        f"💰 Rate: <b>{fmt_money(unit, chat_id)}</b> (প্রতি পিস)\n"
        f"📦 Stock: <b>{stock_label}</b>\n"
    )
    if feat_text:
        body += f"ℹ️ {html.escape(feat_text)}\n"
    s24_total, s24_saving, _s24_promo = promo_discount(chat_id, str(product.get("name") or "Product"), qty, unit)
    body += f"\n🔢 Quantity: <b>{qty}</b>\n💵 Total: <b>{fmt_money(s24_total, chat_id)}</b>"
    if s24_saving > 0:
        body += f"\n🎟️ Promo saving: <b>{fmt_money(s24_saving, chat_id)}</b>"
    body += "\n\nপরিমাণ ঠিক করে Confirm চাপুন।"
    kb = _s24_qty_kb(pid, qty)
    if msg_id:
        edit_message(chat_id, msg_id, render_body_text(body), reply_markup=kb)
    else:
        send_message(chat_id, render_body_text(body), reply_markup=kb)

def sell24_buy_one(chat_id, msg_id, product_key, quantity=1):
    if not bot_settings.get("sell24_enabled", False):
        raise RuntimeError("SELL24 service is disabled")
    product = sell24_get_product(product_key)
    pid = str(product.get("id") or product.get("slug"))
    if not sell24_is_user_visible(pid):
        raise RuntimeError("Product is hidden or not added by admin")
    raw_stock = product.get("stock")
    is_proxy_inf = (product.get("service_type") == "proxy" and raw_stock is None)
    stock = 0 if raw_stock is None else max(0, int(raw_stock or 0))
    quantity = max(1, int(quantity or 1))
    if not is_proxy_inf and stock <= 0:
        raise RuntimeError("এই প্রোডাক্টে এখন স্টক নেই। টাকা কাটা হয়নি।")
    if (not is_proxy_inf) and quantity > stock:
        raise RuntimeError(f"Stock only {stock}. Reduce quantity.")
    unit = sell24_user_price(product)
    total, _promo_preview_saving, _promo_preview = promo_discount(
        chat_id, str(product.get("name") or "Product"), quantity, unit
    )
    user = get_user(chat_id)
    if float((user or {}).get("balance", 0) or 0) < total:
        raise RuntimeError(f"Insufficient bot balance. Need {fmt_money(total, chat_id)}")
    # Supplier order is placed first; only a confirmed success response is charged.
    if product.get("_sell24_special_service"):
        result = sell24_request(
            "POST", "/services/buy",
            payload={
                "variant_id": int(product.get("variant_id")),
                "quantity": quantity,
            },
        )
    else:
        result = sell24_request(
            "POST", "/products/buy",
            payload={"slug": str(product.get("slug") or product.get("id")), "quantity": quantity},
        )
    payload = result.get("data") if isinstance(result.get("data"), dict) else result
    if not isinstance(payload, dict):
        payload = result if isinstance(result, dict) else {}
    if product.get("_sell24_special_service") and str(payload.get("delivery_type") or "").lower() == "manual":
        delivered_name = str(payload.get("brand_name") or product.get("brand_name") or product.get("name") or "SELL24 Service")
        order_code = payload.get("order_code") or payload.get("order_id") or "N/A"
        status = payload.get("status") or "submitted"
        charge, promo_saving, used_promo = promo_discount(
            chat_id, delivered_name, quantity, unit
        )
        update_balance(chat_id, -charge)
        if used_promo:
            get_user(chat_id)["active_promo"] = None
            if db:
                bg(lambda: db.collection("users").document(str(chat_id)).set({"active_promo": None}, merge=True))
        body = (
            "✅ <b>SELL24 Order Submitted</b>\\n"
            f"📦 {html.escape(delivered_name)}\\n"
            f"🧾 Order: <code>{html.escape(str(order_code))}</code>\\n"
            f"🔢 Quantity: <b>{quantity}</b>\\n"
            f"💰 Paid: {fmt_money(charge, chat_id)}\\n"
            f"📌 Status: {html.escape(str(status))}\\n\\n"
            "🕒 এটি Manual Delivery order। SELL24 Admin ডেলিভারি সম্পন্ন করলে আপডেট পাবেন।"
        )
        edit_message(chat_id, msg_id, render_body_text(body), reply_markup={"inline_keyboard":[
            [{"text":"🛍️ More Products","callback_data":"s24_store_refresh"}],
            [{"text":"🏠 Main Menu","callback_data":"close_store"}]
        ]})
        return
    delivered = (
        payload.get("delivered_data") or payload.get("accounts") or payload.get("credentials")
        or payload.get("items") or result.get("delivered_data") or result.get("accounts") or []
    )
    if isinstance(delivered, dict):
        delivered = [delivered]
    lines = []
    if isinstance(delivered, list):
        for item in delivered:
            if isinstance(item, dict):
                parts = []
                for k in ("email", "mail", "username", "user", "login", "password", "pass", "token", "refresh_token", "client_id", "cookie", "raw"):
                    if item.get(k):
                        parts.append(str(item.get(k)))
                if not parts:
                    parts = [f"{k}: {v}" for k, v in item.items() if v not in (None, "")]
                lines.append(" | ".join(parts) if parts else str(item))
            else:
                lines.append(str(item))
    elif isinstance(delivered, str):
        lines = [delivered]
    delivered_text = "\n".join(lines).strip()
    delivered_count = len(lines)
    if delivered_count <= 0:
        raise RuntimeError("SELL24 order is not delivered yet. No balance was deducted; please check again later.")
    if delivered_count > quantity:
        delivered_count = quantity
        lines = lines[:quantity]
    delivered_name = str(product.get("name") or "Product")
    charge, promo_saving, used_promo = promo_discount(chat_id, delivered_name, delivered_count, unit)
    update_balance(chat_id, -charge)
    if used_promo:
        get_user(chat_id)["active_promo"] = None
        if db:
            bg(lambda: db.collection("users").document(str(chat_id)).set({"active_promo": None}, merge=True))
    refund = max(0.0, round(total - (unit * delivered_count), 2))
    order_code = payload.get("order_code") or payload.get("order_id") or result.get("order_code") or "N/A"
    product_name = payload.get("product_name") or result.get("product_name") or product.get("name") or "Product"
    status = payload.get("status") or result.get("status") or "processing"
    body = (
        "✅ <b>SELL24 Order Completed</b>\n"
        f"📦 {html.escape(str(product_name))}\n"
        f"🧾 Order: <code>{html.escape(str(order_code))}</code>\n"
        f"🔢 Delivered: <b>{delivered_count}/{quantity}</b>\n"
        f"💰 Paid: {fmt_money(charge, chat_id)}"
    )
    if delivered_text or lines:
        body += "\n\n📎 Delivery data is attached as CSV only (text blocked)."
        if refund > 0:
            body += f"\nℹ️ Undelivered amount refunded: {fmt_money(refund, chat_id)}"
    else:
        body += "\nStatus: " + html.escape(str(status))
        body += "\n\n⚠️ ডেলিভারি ডেটা পাওয়া যায়নি। SELL24 Orders পেজে চেক করুন।"
    edit_message(chat_id, msg_id, render_body_text(body), reply_markup={"inline_keyboard":[
        [{"text":"🛍️ More Products","callback_data":"s24_store_refresh"}],
        [{"text":"🏠 Main Menu","callback_data":"close_store"}]
    ]})
    # CSV = full lines exactly as Sell24 returned (no split / no reformat)
    if lines:
        try:
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(["data"])
            for row in lines:
                writer.writerow([str(row)])
            safe = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(product_name))[:40] or "sell24"
            send_document(chat_id, f"{safe}_{quantity}pcs.csv", buf.getvalue())
        except Exception as _csv_err:
            print(f"⚠️ SELL24 CSV delivery failed: {_csv_err}")
_mailkini_products_cache = {"at": 0, "items": []}
_mailkini_lock = threading.Lock()
_mailkini_http = requests.Session()
_mount_pool(_mailkini_http)

def mailkini_request(method, path, payload=None, extra_headers=None):
    if not MAILKINI_API_KEY:
        raise RuntimeError("MailKini API key is not configured")
    headers = {"Authorization": f"Bearer {MAILKINI_API_KEY}", "Accept": "application/json"}
    if extra_headers:
        headers.update(extra_headers)
    url = MAILKINI_BASE + path
    response = _mailkini_http.request(method, url, json=payload, headers=headers, timeout=10)
    try:
        data = response.json()
    except Exception:
        raise RuntimeError(f"MailKini returned HTTP {response.status_code}")
    if not response.ok or not data.get("success"):
        err = data.get("error") or {}
        raise RuntimeError(str(err.get("message") or f"MailKini HTTP {response.status_code}"))
    return data.get("data")

def mailkini_vpn_products(force=False):
    """Fetch every in-stock VPN product; hide all other categories."""
    now = time.time()
    with _mailkini_lock:
        if not force and now - _mailkini_products_cache["at"] < 120:
            return list(_mailkini_products_cache["items"])
        items, page = [], 1
        while page <= 20:
            from urllib.parse import urlencode
            query = urlencode({"category": "vpn", "in_stock": 1, "per_page": 100, "page": page})
            data = mailkini_request("GET", "/products?" + query)
            if not isinstance(data, list):
                break
            for product in data:
                category = product.get("category") or {}
                slug = category.get("slug", "") if isinstance(category, dict) else str(category).lower()
                stock = product.get("stock")
                in_stock = product.get("in_stock", False)
                if slug == "vpn" and in_stock and (stock is None or int(stock or 0) > 0):
                    items.append(product)
            if len(data) < 100:
                break
            page += 1
        _mailkini_products_cache.update({"at": now, "items": items})
        return list(items)

def mailkini_product_price(product):
    overrides = bot_settings.setdefault("mailkini_price_overrides", {})
    pid = str(product.get("id"))
    value = overrides.get(pid)
    if value is None:
        value = product.get("price", 0)
    return max(0.0, float(value or 0))


_mailkini_proxy_cache = {"at": 0, "items": []}

def mailkini_hidden_vpn_ids():
    return set(str(x) for x in bot_settings.setdefault("mailkini_hidden_vpn_ids", []))

def mailkini_proxy_products(force=False):
    now = time.time()
    with _mailkini_lock:
        if not force and now - _mailkini_proxy_cache["at"] < 90:
            return list(_mailkini_proxy_cache["items"])
        items = []
        for cat_slug in ("proxy", "proxies", "ip-proxy", "ip_proxy"):
            try:
                page = 1
                while page <= 8:
                    from urllib.parse import urlencode
                    query = urlencode({"category": cat_slug, "in_stock": 1, "per_page": 100, "page": page})
                    data = mailkini_request("GET", "/products?" + query)
                    if not isinstance(data, list) or not data:
                        break
                    for product in data:
                        stock = product.get("stock")
                        if product.get("in_stock", False) and (stock is None or int(stock or 0) > 0):
                            pid = str(product.get("id"))
                            if not any(str(x.get("id")) == pid for x in items):
                                items.append(product)
                    if len(data) < 100:
                        break
                    page += 1
                if items:
                    break
            except Exception:
                continue
        if not items:
            try:
                page = 1
                while page <= 4:
                    from urllib.parse import urlencode
                    query = urlencode({"in_stock": 1, "per_page": 100, "page": page})
                    data = mailkini_request("GET", "/products?" + query)
                    if not isinstance(data, list) or not data:
                        break
                    for product in data:
                        category = product.get("category") or {}
                        slug = str(category.get("slug", "") if isinstance(category, dict) else category).lower()
                        name = str(product.get("name") or "").lower()
                        stock = product.get("stock")
                        if ("proxy" in slug or "proxy" in name) and product.get("in_stock", False) and (stock is None or int(stock or 0) > 0):
                            pid = str(product.get("id"))
                            if not any(str(x.get("id")) == pid for x in items):
                                items.append(product)
                    if len(data) < 100:
                        break
                    page += 1
            except Exception:
                pass
        _mailkini_proxy_cache.update({"at": now, "items": items})
        return list(items)

def mailkini_proxy_add_keyboard(products):
    rows = []
    for product in products:
        stock = product.get("stock")
        stock_text = "∞" if stock is None else str(stock)
        api_price = float(product.get("price", 0) or 0)
        name = str(product.get("name") or "Proxy")
        pid = str(product.get("id"))
        already = any(str((p or {}).get("mailkini_id", "")) == pid for p in store_products().values())
        mark = "✅ " if already else ""
        rows.append([{"text": f"{mark}{name[:28]} | ৳{api_price:g} | Stk:{stock_text}", "callback_data": f"mkproxy_pick_{pid}", "style": "success" if not already else "primary"}])
    if not rows:
        rows.append([{"text": "❌ No proxy found", "callback_data": "dummy_alert", "style": "danger"}])
    rows.append([{"text": "🔄 Refresh", "callback_data": "mkproxy_add_list", "style": "primary"}])
    rows.append([{"text": "⬅️ Back", "callback_data": "proxy_menu_mailkini", "style": "primary"}])
    return {"inline_keyboard": rows}

def mailkini_proxy_del_keyboard():
    rows = []
    for name, p in sorted(store_products().items(), key=lambda x: x[0].lower()):
        if p.get("category") != "IP-PROXY" or not p.get("mailkini_id"):
            continue
        price = float(p.get("price", 0) or 0)
        mk = p.get("mailkini_stock")
        st = "∞" if mk is None else str(mk)
        rows.append([{"text": f"🗑️ {name[:28]} | ৳{price:g} | {st}", "callback_data": f"mkproxy_deldo_{name}", "style": "danger"}])
    if not rows:
        rows.append([{"text": "📦 No MailKini proxy", "callback_data": "dummy_alert", "style": "primary"}])
    rows.append([{"text": "⬅️ Back", "callback_data": "proxy_menu_mailkini", "style": "primary"}])
    return {"inline_keyboard": rows}

def mailkini_vpn_hide_keyboard(products):
    hidden = mailkini_hidden_vpn_ids()
    rows = []
    for product in products:
        pid = str(product.get("id"))
        name = str(product.get("name") or "VPN")
        is_hid = pid in hidden
        rows.append([{"text": f"{'🙈' if is_hid else '👁️'} {name[:32]}", "callback_data": f"mkvpn_hide_tog_{pid}", "style": "danger" if is_hid else "success"}])
    if not rows:
        rows.append([{"text": "❌ No VPN", "callback_data": "dummy_alert", "style": "danger"}])
    rows.append([{"text": "🔄 Refresh", "callback_data": "mkvpn_hide_list", "style": "primary"}])
    rows.append([{"text": "⬅️ Back", "callback_data": "proxy_menu_mailkini", "style": "primary"}])
    return {"inline_keyboard": rows}

def mailkini_vpn_store_keyboard(products, chat_id=None):
    rows = []
    hidden = mailkini_hidden_vpn_ids()
    for product in products:
        pid = str(product.get("id"))
        if pid in hidden:
            continue
        stock = product.get("stock")
        stock_text = "Unlimited" if stock is None else str(stock)
        price = mailkini_product_price(product)
        name = str(product.get("name") or "VPN")
        if chat_id is not None:
            price, _, _ = promo_discount(chat_id, name, 1, price)
        rows.append([{"text": f"🛒 {name[:35]} | {fmt_money(price)} | Stock: {stock_text}",
                      "callback_data": f"mkvpn_{pid}", "style": "success"}])
    if not rows:
        rows.append([{"text": "❌ এখন VPN স্টকে নেই", "callback_data": "dummy_alert", "style": "danger"}])
    rows.append([{"text": "⬅️ Back", "callback_data": "buy_product", "style": "primary"}])
    return {"inline_keyboard": rows}

def show_mailkini_vpn_store(chat_id, msg_id=None):
    body = "🛡️ <b>VPN STORE</b>\n\nনিচে Available VPN দেখানো হলো। প্রতিটির পাশে দাম ও Stock আছে।"
    markup = {"inline_keyboard": []}

    # MailKini and SELL24 visibility are independent settings.
    if bot_settings.get("mailkini_vpn_visible", True):
        try:
            products = mailkini_vpn_products(force=False)
            markup = mailkini_vpn_store_keyboard(products, chat_id)
        except Exception as exc:
            print(f"MailKini VPN catalog unavailable: {exc}")

    if bot_settings.get("sell24_enabled", False) and bot_settings.get("sell24_store_visible", True):
        try:
            sell24_rows = []
            for item in sell24_products(force=False):
                pid = str(item.get("id") or item.get("slug") or "")
                if not pid or item.get("is_available") is False:
                    continue
                if not sell24_is_user_visible(pid):
                    continue
                if not (_sell24_matches_api_category(item, "PREMIUM VPN", sell24_categories())
                        or _sell24_matches_store_category(item, "PREMIUM VPN")):
                    continue
                sell24_rows.append([{"text": f"🛡️ {str(item.get('name') or 'VPN')[:28]} | {fmt_money(sell24_user_price(item))} | Stock: {item.get('stock', 0)}",
                                     "callback_data": f"s24_product_{pid}", "style": "success"}])
            markup.setdefault("inline_keyboard", []).extend(sell24_rows)
        except Exception as exc:
            print(f"SELL24 VPN sync unavailable: {exc}")

    markup.setdefault("inline_keyboard", []).append([{"text":"⬅️ Back","callback_data":"buy_product","style":"primary"}])
    if msg_id:
        edit_message(chat_id, msg_id, render_body_text(body), reply_markup=markup)
    else:
        send_message(chat_id, render_body_text(body), reply_markup=markup)

def mailkini_price_picker():
    rows = []
    try:
        # Force a fresh API read so new products appear in the admin price list.
        for product in mailkini_vpn_products(force=True):
            pid = str(product.get("id") or "")
            if not pid:
                continue
            price = mailkini_product_price(product)
            name = str(product.get("name") or "VPN")
            rows.append([{"text": f"✏️ {name[:28]} | ৳{price:g}"[:64],
                          "callback_data": f"mkvpn_price_{pid}"[:64], "style": "primary"}])
    except Exception as exc:
        print(f"MailKini price list error: {exc}")
        rows.append([{"text":"❌ MailKini API unavailable","callback_data":"dummy_alert","style":"danger"}])
    if not rows:
        rows.append([{"text":"📦 No VPN products returned by MailKini","callback_data":"dummy_alert","style":"danger"}])
    rows.append([{"text":"🔄 Refresh","callback_data":"mkvpn_price_list","style":"primary"}])
    rows.append([{"text":"⬅️ Back","callback_data":"proxy_manage","style":"primary"}])
    return {"inline_keyboard": rows}

def mailkini_complete_order(chat_id, product, quantity, customer_total, order_data):
    """Poll status, deliver only confirmed items, then charge/refund the local wallet."""
    order_id = str(order_data.get("id") or "")
    try:
        current = order_data
        for _ in range(360):
            status = str(current.get("status", "")).lower()
            if current.get("is_final") or status in ("completed", "partial", "failed", "cancelled", "refunded"):
                break
            time.sleep(5)
            current = mailkini_request("GET", f"/orders/{order_id}")
        status = str(current.get("status", "")).lower()
        items = current.get("items") or []
        if status in ("completed", "partial") and not items:
            item_data = mailkini_request("GET", f"/orders/{order_id}/items")
            items = item_data.get("items", []) if isinstance(item_data, dict) else []
        delivered = [str(x) for x in items if str(x).strip()]
        if status not in ("completed", "partial", "failed", "cancelled", "refunded"):
            send_message(chat_id, render_body_text(
                f"⏳ তোমার অর্ডার এখনো Processing-এ আছে। টাকা সাময়িকভাবে কাটা হয়েছে। "
                f"Order ID: <code>{html.escape(order_id)}</code>। ডেলিভারি হলে পাঠানো হবে।"
            ))
            return
        if not delivered or status not in ("completed", "partial"):
            raise RuntimeError("Order was not delivered")
        delivered_count = len(delivered)
        unit_price = mailkini_product_price(product)
        delivered_name = str(product.get("name") or "VPN")
        promo_charge, promo_saving, used_promo = promo_discount(
            chat_id, delivered_name, delivered_count, unit_price
        )
        charge = min(float(customer_total), promo_charge)
        if used_promo:
            get_user(chat_id)["active_promo"] = None
            if db:
                bg(lambda: db.collection("users").document(str(chat_id)).set({"active_promo": None}, merge=True))
        # Charge only confirmed delivered items, including any applicable promo discount.
        u = get_user(chat_id)
        u["total_orders"] = int(u.get("total_orders", 0)) + 1
        try:
            if db:
                db.collection("users").document(str(chat_id)).set({"total_orders": firestore.Increment(1)}, merge=True)
        except Exception:
            pass
        save_db()
        lines = [
            "✅ <b>Delivery Successful!</b>",
            f"🧾 Order ID: <code>{html.escape(order_id)}</code>",
            f"📦 Product: <b>{html.escape(str(product.get('name') or 'VPN'))}</b>",
            f"📊 Delivered: <b>{delivered_count}/{quantity}</b>",
            f"💎 Paid: <b>{fmt_money(charge, chat_id)}</b>",
            "",
            "<b>Delivery Details:</b>"
        ]
        lines.extend(f"<code>{html.escape(item)}</code>" for item in delivered)
        send_message(chat_id, render_body_text("\n".join(lines)), reply_markup=main_menu(chat_id))
        if delivered_count < quantity:
            refund = max(0.0, float(customer_total) - charge)
            if refund:
                update_balance(chat_id, refund)
                send_message(chat_id, render_body_text(f"ℹ️ বাকি {quantity-delivered_count} পিস ডেলিভারি হয়নি। {fmt_money(refund, chat_id)} ফেরত দেওয়া হয়েছে।"))
    except Exception:
        send_message(chat_id, render_body_text("⚠️ অর্ডারটি এখনো নিশ্চিতভাবে ডেলিভার হয়নি। টাকা কাটা হয়নি। অর্ডার আইডি: " + html.escape(order_id)), reply_markup=main_menu(chat_id))

def store_inline_keyboard():
    return {"inline_keyboard": [
        [{"text": "🔒 Buy Proxy", "callback_data": "store_cat_IP-PROXY", "style": "success"}],
        [{"text": "📧 Buy Mail", "callback_data": "store_cat_TRUSTED MAIL", "style": "success"}],
        [{"text": "🛡️ Buy VPN", "callback_data": "store_cat_PREMIUM VPN", "style": "success"}],
        [{"text": "🤖 Meta AI", "callback_data": "store_cat_META AI", "style": "success"}],
        [{"text": "👤 My Balance", "callback_data": "store_my_balance", "style": "primary"}],
        [{"text": "💎 Deposit", "callback_data": "deposit", "style": "primary"}],
        [{"text": "❌ Close", "callback_data": "close_store", "style": "danger"}]
    ]}

def _sell24_product_text(product):
    """Flatten supplier product/category metadata, including deeply nested fields."""
    parts = []
    def walk(value, depth=0):
        if depth > 8:
            return
        if isinstance(value, dict):
            for key, item in value.items():
                # Include field names too: APIs often use category_name/category_slug.
                parts.append(str(key).replace("_", " ").replace("-", " "))
                walk(item, depth + 1)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                walk(item, depth + 1)
        elif value is not None and not isinstance(value, (bool, int, float)):
            parts.append(str(value))
    if isinstance(product, dict):
        walk(product)
    return " ".join(parts).lower()

def _sell24_matches_store_category(product, category):
    """Map supplier categories into the existing customer-facing store sections."""
    raw = _sell24_product_text(product)
    cat = str(category).upper()
    if cat == "IP-PROXY":
        # Broad match: any proxy / IP4 / IP6 style product (name stays original)
        keys = (
            "proxy", "proxies", "socks", "sock5", "socks5", "http proxy", "https proxy",
            "residential", "datacenter", "data center", "isp proxy",
            "ipv4", "ipv6", "ip4", "ip6", "ip-v4", "ip-v6", "ip v4", "ip v6",
            "ip-proxy", "ip_proxy", "ip proxy", "static ip", "rotating",
            "dedicated ip", "shared ip", "residential ip", "mobile proxy",
            "isp ip", "subnet", "ip auth", "ip:port"
        )
        # Pure mail/email accounts are not proxy
        mail_only = any(x in raw for x in (
            "gmail", "outlook", "hotmail", "yahoo", "gmx", "edu mail",
            "email account", "trusted mail", "mailbox", "oauth"
        ))
        if mail_only and not any(x in raw for x in ("proxy", "socks", "ipv4", "ipv6", "ip4", "ip6")):
            return False
        # Pure VPN (no proxy/ip markers) stay in VPN category
        if "vpn" in raw and not any(x in raw for x in ("proxy", "socks", "ipv4", "ipv6", "ip4", "ip6", "ip port")):
            return False
        return any(x in raw for x in keys)
    if cat == "TRUSTED MAIL":
        keys = (
            "mail", "email", "e-mail", "edu", "gmail", "outlook", "hotmail", "yahoo",
            "gmx", "icloud", "proton", "inbox", "mailbox", "oauth"
        )
        if any(x in raw for x in ("proxy", "socks", "vpn")) and not any(x in raw for x in ("mail", "email", "outlook", "hotmail", "gmail")):
            return False
        return any(x in raw for x in keys)
    if cat == "PREMIUM VPN":
        if "proxy" in raw and "vpn" not in raw and "wireguard" not in raw and "openvpn" not in raw:
            return False
        keys = (
            "vpn", "virtual private", "wireguard", "openvpn", "nordvpn", "expressvpn",
            "surfshark", "proton vpn", "private internet", "ipvanish", "cyberghost",
            "purevpn", "tunnelbear", "windscribe", "mullvad", "pia vpn", "hotspot shield",
            "urban vpn", "turbo vpn", "vpn unlimited", "premium vpn"
        )
        return any(x in raw for x in keys)
    if cat == "META AI":
        return "meta ai" in raw or "metaai" in raw
    return False

def _pad_btn(label, min_len=48):
    """Pad button text so short labels stretch closer to full width (Telegram limit 64)."""
    label = str(label or "")
    if len(label) > 64:
        label = label[:61] + "…"
    if len(label) < min_len:
        label = label + ("\u2007" * (min_len - len(label)))
    return label

def store_category_keyboard(category, chat_id=None):
    """Combined list: local inventory and matching external provider stock."""
    rows = []
    icon = category_icon(category)
    for name, p in sorted(store_products().items(), key=lambda x: x[0].lower()):
        if p.get("category") != category:
            continue
        local_stock = len(p.get("stock", []) or [])
        is_mk = bool(p.get("mailkini_id"))
        price = float(p.get("price", 0) or 0)
        if chat_id is not None:
            price, _, _ = promo_discount(chat_id, name, 1, price)
        size = product_size_label(name)
        if is_mk and local_stock <= 0:
            mk = p.get("mailkini_stock")
            stock_label = "∞" if mk is None else str(mk)
        else:
            stock_label = str(local_stock)
        if size:
            label = f"{icon}  {name}   ·   {size}   ·   {fmt_money(price)}   ·   Stock: {stock_label}"
        else:
            label = f"{icon}  {name}   ·   {fmt_money(price)}   ·   Stock: {stock_label}"
        rows.append([{"text": _pad_btn(label), "callback_data": f"store_product_{name}", "style": "success"}])

    # Add matching SELL24 items into the same category list; no separate store button.
    # Use the category-aware catalog so admin-added Special Services variants
    # (svc:proxy/... and svc:vpn/...) are not accidentally omitted.
    if bot_settings.get("sell24_enabled", False) and bot_settings.get("sell24_store_visible", True):
        try:
            for product in sell24_products_for_category(category):
                pid = str(product.get("id") or product.get("slug") or "")
                if not pid or not sell24_is_user_visible(pid):
                    continue
                # Avoid showing hidden products and products outside this section.
                if not product.get("_sell24_special_service") and not _sell24_matches_store_category(product, category):
                    continue
                pname = str(product.get("name") or "Product")
                st = product.get("stock")
                if st is None and product.get("service_type") == "proxy":
                    stock = "∞"
                elif st is None:
                    stock = "N/A"
                else:
                    stock = max(0, int(st or 0))
                api_rate = sell24_user_price(product)
                if chat_id is not None:
                    api_rate, _, _ = promo_discount(chat_id, pname, 1, api_rate)
                label = f"{icon}  {pname[:28]}   ·   {fmt_money(api_rate)}   ·   Stock: {stock}"
                rows.append([{"text": _pad_btn(label), "callback_data": f"s24_product_{pid}", "style": "success"}])
        except Exception as exc:
            print(f"SELL24 category sync unavailable ({category}): {exc}")
    if not rows:
        rows.append([{"text": _pad_btn("❌ Out of Stock"), "callback_data": "dummy_alert", "style": "danger"}])
    rows.append([{"text": "⬅️ Back", "callback_data": "buy_product", "style": "danger"}])
    return {"inline_keyboard": rows}

def _max_buy_qty(chat_id, name):
    p = store_products().get(name) or {}
    price = float(p.get("price", 0) or 0)
    # Apply active percentage/free-item promotions when calculating affordable quantity.
    discounted_one, _, _ = promo_discount(chat_id, name, 1, price)
    price = discounted_one
    local_stock = len(p.get("stock", []) or [])
    if p.get("mailkini_id") and local_stock <= 0:
        mk = p.get("mailkini_stock")
        stock = 9999 if mk is None else max(0, int(mk or 0))
    else:
        stock = local_stock
    if chat_id in user_cache:
        bal = float(user_cache[chat_id].get("balance", 0) or 0)
    else:
        try:
            bal = float(get_user(chat_id).get("balance", 0) or 0)
        except Exception:
            bal = 0.0
    by_bal = stock if price <= 0 else (int(bal // price) if bal > 0 else 0)
    return max(0, min(stock, by_bal)), stock, bal, price

def show_store_product(chat_id, msg_id, name, qty=1):
    p = store_products().get(name)
    if not p:
        return
    max_q, _stock, _bal, price = _max_buy_qty(chat_id, name)
    try:
        qty = max(1, int(qty or 1))
    except Exception:
        qty = 1
    if max_q > 0:
        qty = min(qty, max_q)
    td = temp_data.setdefault(chat_id, {})
    td["qty"] = qty
    td["product"] = name
    total, promo_saving, _promo = promo_discount(chat_id, name, qty, price)
    size = product_size_label(name)
    size_line = f"📦 Size: <b>{html.escape(size)}</b>\n" if size else ""
    local_stock = len(p.get("stock", []) or [])
    if p.get("mailkini_id") and local_stock <= 0:
        mk = p.get("mailkini_stock")
        stock_text = "Unlimited" if mk is None else str(mk)
    else:
        stock_text = str(local_stock)
    text = (
        f"🛒 <b>{html.escape(name)}</b>\n"
        f"{size_line}"
        f"💎 Price: <b>{fmt_money(price)}</b> (each)\n"
        f"📦 Available Stock: <b>{stock_text}</b>\n"
        f"━━━━━━━━━━━━━━━━\n"
        f"🔢 Quantity: <b>{qty}</b>\n"
        f"💰 Total: <b>{fmt_money(total)}</b>\n"
        + (f"🎟️ Promo saving: <b>{fmt_money(promo_saving)}</b>\n" if promo_saving > 0 else "")
        + f"━━━━━━━━━━━━━━━━"
    )
    kb = [
        [
            {"text": "➖ Decrease", "callback_data": f"qty_dec_{name}", "style": "primary"},
            {"text": f"Qty: {qty}", "callback_data": "dummy_alert", "style": "primary"},
            {"text": "➕ Increase", "callback_data": f"qty_inc_{name}", "style": "primary"},
        ],
        [{"text": "✏️ Enter quantity", "callback_data": f"qty_custom_{name}", "style": "primary"}],
        [{"text": "✅ Confirm Buy", "callback_data": f"buy_confirm_{name}", "style": "success"}],
        [{"text": "❌ Cancel", "callback_data": "close_store", "style": "danger"}],
    ]
    markup = {"inline_keyboard": kb}
    if msg_id:
        res = edit_message(chat_id, msg_id, render_body_text(text), reply_markup=markup)
        if not (isinstance(res, dict) and res.get("ok")):
            sent = send_message(chat_id, render_body_text(text), reply_markup=markup)
            try:
                new_id = ((sent or {}).get("result") or {}).get("message_id")
                if new_id:
                    td["product_detail_msg_id"] = new_id
            except Exception:
                pass
    else:
        sent = send_message(chat_id, render_body_text(text), reply_markup=markup)
        try:
            new_id = ((sent or {}).get("result") or {}).get("message_id")
            if new_id:
                td["product_detail_msg_id"] = new_id
        except Exception:
            pass

def proxy_admin_keyboard():
    return {"inline_keyboard": [
        [{"text": "📤 Upload", "callback_data": "proxy_menu_upload", "style": "primary"}],
        [{"text": "🗑️ Delete", "callback_data": "proxy_menu_delete", "style": "danger"}],
        [{"text": "🛡️ MailKini Setting", "callback_data": "proxy_menu_mailkini", "style": "success"}],
        [{"text": "🛍️ SELL24 Setting", "callback_data": "sell24_settings", "style": "success"}],
        [{"text": "📦 Stock Update", "callback_data": "proxy_menu_stock", "style": "primary"}],
        [{"text": "💰 Deposit Setting", "callback_data": "proxy_menu_deposit", "style": "success"}],
        [{"text": "⬅️ Back", "callback_data": "back_to_admin", "style": "primary"}],
    ]}

def proxy_upload_keyboard():
    return {"inline_keyboard": [
        [{"text": "📤 Upload Proxy", "callback_data": "proxy_up_IP-PROXY", "style": "primary"}],
        [{"text": "📤 Upload Mail", "callback_data": "proxy_up_TRUSTED MAIL", "style": "success"}],
        [{"text": "📤 Upload Meta AI", "callback_data": "proxy_up_META AI", "style": "success"}],
        [{"text": "⬅️ Back", "callback_data": "proxy_manage", "style": "primary"}],
    ]}

def proxy_delete_keyboard():
    return {"inline_keyboard": [
        [{"text": "🗑️ Delete Proxy", "callback_data": "proxy_delcat_IP-PROXY", "style": "danger"}],
        [{"text": "🗑️ Delete VPN", "callback_data": "proxy_delcat_PREMIUM VPN", "style": "danger"}],
        [{"text": "🗑️ Delete Mail", "callback_data": "proxy_delcat_TRUSTED MAIL", "style": "danger"}],
        [{"text": "🗑️ Delete Meta AI", "callback_data": "proxy_delcat_META AI", "style": "danger"}],
        [{"text": "⬅️ Back", "callback_data": "proxy_manage", "style": "primary"}],
    ]}

def sell24_settings_keyboard():
    enabled = bool(bot_settings.get("sell24_enabled", False))
    visible = bool(bot_settings.get("sell24_store_visible", True))
    key_ready = bool(os.getenv("SELL24_API_KEY", "").strip())
    markup = float(bot_settings.get("sell24_markup_percent", 10.0) or 0)
    added_n = len(sell24_added_ids())
    return {"inline_keyboard": [
        [{"text": f"{'🟢' if enabled else '🔴'} SELL24 Service: {'ON' if enabled else 'OFF'}", "callback_data": "sell24_toggle", "style": "success" if enabled else "danger"}],
        [{"text": f"{'🟢' if visible else '🔴'} Product Store: {'VISIBLE' if visible else 'HIDDEN'}", "callback_data": "sell24_visibility_toggle", "style": "success" if visible else "danger"}],
        [{"text": f"{'✅' if key_ready else '❌'} API Key: {'Configured' if key_ready else 'Not configured'}", "callback_data": "sell24_key_status", "style": "primary"}],
        [{"text": f"➕ Add Product ({added_n})", "callback_data": "s24_add_menu", "style": "success"}],
        [{"text": "🗑️ Delete Product", "callback_data": "s24_del_list", "style": "danger"}],
        [{"text": "💰 Product Price", "callback_data": "s24_price_list", "style": "primary"}],
        [{"text": "👁️ Hide Products", "callback_data": "s24_hide_list", "style": "danger"}],
        [{"text": f"📊 Markup: {markup:g}%", "callback_data": "s24_markup_set", "style": "success"}],
        [{"text": "💰 SELL24 Wallet Balance", "callback_data": "sell24_balance", "style": "primary"}],
        [{"text": "🔄 Sync Product Catalog", "callback_data": "sell24_sync", "style": "primary"}],
        [{"text": "⬅️ Back", "callback_data": "proxy_manage", "style": "primary"}],
    ]}


def proxy_mailkini_keyboard():
    vpn_visible = bot_settings.get("mailkini_vpn_visible", True)
    return {"inline_keyboard": [
        [{"text": f"{'🟢' if vpn_visible else '🔴'} VPN Store: {'VISIBLE' if vpn_visible else 'HIDDEN'}", "callback_data": "mkvpn_visibility_toggle", "style": "success" if vpn_visible else "danger"}],
        [{"text": "🛡️ VPN Price", "callback_data": "mkvpn_price_list", "style": "primary"}],
        [{"text": "👁️ Hide VPN Items", "callback_data": "mkvpn_hide_list", "style": "danger"}],
        [{"text": "➕ Proxy Add", "callback_data": "mkproxy_add_list", "style": "success"}],
        [{"text": "🗑️ Delete MailKini Proxy", "callback_data": "mkproxy_del_list", "style": "danger"}],
        [{"text": "⬅️ Back", "callback_data": "proxy_manage", "style": "primary"}],
    ]}

def proxy_stock_keyboard():
    on = bot_settings.get("buy_product_on", True)
    return {"inline_keyboard": [
        [{"text": "✏️ Edit Price", "callback_data": "proxy_edit_price", "style": "primary"}],
        [{"text": "⏱ Buy Limit (per product)", "callback_data": "proxy_buy_limit", "style": "primary"}],
        [{"text": "📥 Download Unused Stock", "callback_data": "proxy_unused_stock", "style": "primary"}],
        [{"text": f"{'🟢' if on else '🔴'} Buy Product: {'ON' if on else 'OFF'}", "callback_data": "proxy_toggle", "style": "success" if on else "danger"}],
        [{"text": "⬅️ Back", "callback_data": "proxy_manage", "style": "primary"}],
    ]}

def proxy_picker(prefix, category=None):
    rows = []
    for name, p in store_products().items():
        if category is None or p.get("category") == category:
            icon = category_icon(p.get("category"))
            rows.append([{"text": f"{icon} {name} | 📦 {len(p.get('stock', []) or [])} | 💎 {float(p.get('price', 0) or 0):g}", "callback_data": f"{prefix}_{name}", "style": "primary"}])
    if not rows:
        rows.append([{"text": "📦 No products", "callback_data": "dummy_alert", "style": "danger"}])
    rows.append([{"text": "⬅️ Back", "callback_data": "proxy_manage", "style": "primary"}])
    return {"inline_keyboard": rows}


# ==========================================
# 💎 MANUAL DEPOSIT SYSTEM
# ==========================================
def _deposit_methods():
    methods = bot_settings.setdefault("deposit_methods", {})
    if not methods:
        for m in ("bKash", "Nagad", "Rocket"):
            methods[m] = {"number": "", "on": True}
    for name, cfg in list(methods.items()):
        if not isinstance(cfg, dict):
            methods[name] = {"number": str(cfg or ""), "on": True, "photo": "", "rules": ""}
        else:
            cfg.setdefault("number", "")
            cfg.setdefault("on", True)
            cfg.setdefault("photo", "")
            cfg.setdefault("rules", "")
            # per-method send money limit (0 = use global default)
            if "min" not in cfg or cfg.get("min") in (None, ""):
                cfg["min"] = 0
            if "max" not in cfg or cfg.get("max") in (None, ""):
                cfg["max"] = 0
    return methods

def _dep_method_limits(method):
    """Return (min, max) for a method. 0/missing falls back to global deposit_min/max."""
    cfg = _deposit_methods().get(method, {}) or {}
    gmn = float(bot_settings.get("deposit_min", 50) or 50)
    gmx = float(bot_settings.get("deposit_max", 50000) or 50000)
    try:
        mn = float(cfg.get("min") or 0)
    except Exception:
        mn = 0
    try:
        mx = float(cfg.get("max") or 0)
    except Exception:
        mx = 0
    if mn <= 0:
        mn = gmn
    if mx <= 0:
        mx = gmx
    if mn > mx:
        mn, mx = gmn, gmx
    return mn, mx

def _dep_method_icon(name):
    n = str(name or "").strip().lower()
    icons = {"bkash": "🟣", "nagad": "🟠", "rocket": "🔵", "upay": "🟢", "binance": "🟡", "usdt": "🟡", "crypto": "🟡", "bank": "🏦", "qr": "📷"}
    for k, v in icons.items():
        if k in n:
            return v
    return "💳"

def deposit_user_keyboard():
    rows = []
    for method, cfg in _deposit_methods().items():
        if cfg.get("on", True):
            rows.append([{"text": f"{_dep_method_icon(method)} {method}", "callback_data": f"dep_method_{method}", "style": "primary"}])
    if not rows:
        rows.append([{"text": "🔴 No payment method available", "callback_data": "dummy_alert", "style": "danger"}])
    rows.append([{"text": "❌ Close", "callback_data": "close_msg", "style": "danger"}])
    return {"inline_keyboard": rows}

def deposit_settings_keyboard():
    methods = _deposit_methods()
    rows = []
    for method, cfg in methods.items():
        icon = _dep_method_icon(method)
        on = cfg.get("on", True)
        num = str(cfg.get("number") or "").strip()
        has_qr = bool(str(cfg.get("photo") or "").strip())
        if has_qr and num:
            hint = f" QR+{num[-4:]}" if len(num) >= 4 else " QR+num"
        elif has_qr:
            hint = " QR✅"
        elif len(num) >= 4:
            hint = f" ({num[-4:]})"
        elif num:
            hint = f" ({num})"
        else:
            hint = " (—)"
        has_rules = bool(str(cfg.get("rules") or "").strip())
        mmin, mmax = _dep_method_limits(method)
        # show custom if method has own limit
        own_min = float(cfg.get("min") or 0) > 0
        own_max = float(cfg.get("max") or 0) > 0
        lim_label = f"💰{mmin:g}-{mmax:g}" if (own_min or own_max) else "💰Limit"
        rows.append([
            {"text": f"{icon} {method}: {'ON' if on else 'OFF'}", "callback_data": f"dep_tog_{method}", "style": "success" if on else "danger"},
            {"text": f"📱{hint}", "callback_data": f"dep_num_{method}", "style": "primary"},
            {"text": f"📝{'✅' if has_rules else ''}", "callback_data": f"dep_rules_{method}", "style": "primary"},
            {"text": "🗑", "callback_data": f"dep_del_{method}", "style": "danger"},
        ])
        rows.append([
            {"text": f"{lim_label} ({method})", "callback_data": f"dep_lim_{method}", "style": "primary"},
        ])
    rows.append([{"text": "➕ Add Payment Method", "callback_data": "dep_add_method", "style": "success"}])
    rows.append([{"text": f"💰 Default Min: ৳{float(bot_settings.get('deposit_min', 50)):g}", "callback_data": "dep_set_min", "style": "primary"}])
    rows.append([{"text": f"💰 Default Max: ৳{float(bot_settings.get('deposit_max', 50000)):g}", "callback_data": "dep_set_max", "style": "primary"}])
    rows.append([{"text": f"{'🟢' if bot_settings.get('deposit_on', True) else '🔴'} Deposit: {'ON' if bot_settings.get('deposit_on', True) else 'OFF'}", "callback_data": "dep_toggle", "style": "success"}])
    rows.append([{"text": "⬅️ Back", "callback_data": "proxy_manage", "style": "primary"}])
    return {"inline_keyboard": rows}

def deposit_proxy_keyboard():
    return {"inline_keyboard":[
        [{"text":"💰 Deposit Requests","callback_data":"dep_requests","style":"success"}],
        [{"text":"⚙️ Deposit Settings","callback_data":"dep_settings","style":"primary"}],
        [{"text":"⬅️ Back","callback_data":"proxy_manage","style":"primary"}]
    ]}

def _dep_norm_txid(txid):
    return re.sub(r"\s+", "", str(txid or "")).strip().upper()

def _dep_key(txid):
    import hashlib
    return hashlib.sha256(_dep_norm_txid(txid).encode("utf-8")).hexdigest()

def _dep_counts():
    counts={"pending":0,"approved":0,"rejected":0}
    if not db: return counts
    try:
        for d in db.collection("deposit_requests").stream():
            st=(d.to_dict() or {}).get("status","pending").lower()
            if st in counts: counts[st]+=1
    except: pass
    return counts

def deposit_requests_keyboard():
    c=_dep_counts()
    return {"inline_keyboard":[
        [{"text":f"⏳ Pending: {c['pending']}","callback_data":"dep_list_pending","style":"primary"}],
        [{"text":f"✅ Approved: {c['approved']}","callback_data":"dep_list_approved","style":"success"}],
        [{"text":f"❌ Rejected: {c['rejected']}","callback_data":"dep_list_rejected","style":"danger"}],
        [{"text":"📋 All Requests","callback_data":"dep_list_all","style":"primary"}],
        [{"text":"🔍 Search TXID","callback_data":"dep_search_txid","style":"primary"},{"text":"🔍 Search User ID","callback_data":"dep_search_uid","style":"primary"}],
        [{"text":"⬅️ Back","callback_data":"proxy_manage","style":"primary"}]
    ]}

def _dep_list_docs(status=None, user_id=None, txid=None, limit=20):
    if not db: return []
    try:
        if txid:
            d=db.collection("deposit_requests").document(_dep_key(txid)).get()
            return [d] if d.exists else []

        # Do not depend on a Firestore composite/indexed order_by here.
        # Read the requests, filter them, then sort locally so Pending works
        # even when older deposit documents are missing/using a different field.
        docs=list(db.collection("deposit_requests").stream())
        out=[]
        for d in docs:
            x=d.to_dict() or {}
            if status and str(x.get("status","pending")).lower()!=str(status).lower():
                continue
            if user_id is not None and str(x.get("user_id"))!=str(user_id):
                continue
            out.append(d)
        out.sort(key=lambda d: float((d.to_dict() or {}).get("created_at", 0) or 0), reverse=True)
        return out[:limit]
    except Exception as e:
        print(f"❌ Deposit list error: {e}")
        return []

def deposit_list_keyboard(status=None, user_id=None, txid=None):
    docs=_dep_list_docs(status,user_id,txid)
    rows=[]
    for d in docs:
        x=d.to_dict() or {}; st=x.get("status","pending"); icon={"pending":"⏳","approved":"✅","rejected":"❌"}.get(st,"📌")
        rows.append([{"text":f"{icon} ৳{float(x.get('amount',0)):g} • {x.get('method','')} • {str(x.get('transaction_id',''))[:18]}","callback_data":f"dep_view_{d.id}","style":"primary"}])
    if not rows: rows.append([{"text":"📭 No requests found","callback_data":"dummy_alert","style":"danger"}])
    rows.append([{"text":"⬅️ Back","callback_data":"dep_requests","style":"primary"}])
    return {"inline_keyboard":rows}

def _dep_request_text(x):
    status=x.get("status","Pending").title()
    return render_body_text(
        "💰 <b>DEPOSIT REQUEST</b>\n\n"
        f"👤 User Name: <b>{html.escape(str(x.get('username') or 'Unknown'))}</b>\n"
        f"🆔 User ID: <code>{x.get('user_id')}</code>\n\n"
        f"💳 Method: <b>{html.escape(str(x.get('method')))}</b>\n"
        f"💵 Amount: <b>৳{float(x.get('amount',0)):g}</b>\n"
        f"🧾 Transaction ID: <code>{html.escape(str(x.get('transaction_id')))}</code>\n\n"
        f"📅 Date: {html.escape(str(x.get('date','')))}\n"
        f"⏰ Time: {html.escape(str(x.get('time','')))}\n\n"
        f"📊 Status: <b>{status}</b>"
    )

def deposit_request_keyboard(doc_id, status):
    # Admin Panel is for viewing/searching only. Approve/Reject are handled
    # from the forwarded deposit request in the admin group.
    return {"inline_keyboard":[[{"text":f"📊 {status.title()}","callback_data":"dummy_alert","style":"primary"}],[{"text":"⬅️ Back","callback_data":"dep_requests","style":"primary"}]]}

def _dep_create(uid, method, amount, txid):
    """Create a deposit with a Firestore document ID derived from TXID.
    This makes TXID uniqueness deterministic and uses a transaction for the race-sensitive create.
    Exception: TXID containing @gmail.com may be submitted unlimited times."""
    if not db: return False, "database_unavailable", None
    tx=_dep_norm_txid(txid)
    if not tx: return False, "invalid_txid", None
    # Gmail-style TXID => unique doc each time (unlimited submits)
    if "@gmail.com" in str(txid or "").lower() or "@GMAIL.COM" in tx:
        key = _dep_key(tx + "|" + str(uid) + "|" + str(time.time()) + "|" + uuid.uuid4().hex[:8])
    else:
        key=_dep_key(tx)
    ref=db.collection("deposit_requests").document(key)
    user=get_user(uid)
    username=user.get("username") or ""
    now=datetime.now(); data={
        "user_id":uid,"username":username,"method":method,"amount":float(amount),"transaction_id":tx,
        "status":"pending","created_at":time.time(),"date":now.strftime("%Y-%m-%d"),"time":now.strftime("%I:%M %p"),
        "admin_id":None,"rejection_reason":"",
        "approval_code":uuid.uuid4().hex[:10]
    }
    try:
        transaction=db.transaction()
        @firestore.transactional
        def create_in_txn(txn):
            snap=ref.get(transaction=txn)
            if snap.exists:
                return False
            txn.create(ref,data)
            return True
        ok=create_in_txn(transaction)
        return (True,"created",key) if ok else (False,"duplicate",None)
    except Exception as e:
        # A deterministic TXID doc id still protects uniqueness even if a transaction helper is unavailable.
        try:
            if ref.get().exists: return False,"duplicate",None
            ref.create(data); return True,"created",key
        except Exception as e2:
            return (False,"duplicate",None) if ref.get().exists else (False,"database_error",None)

def _dep_find_by_approval_code(code):
    """Resolve the short callback token to its Firestore request document."""
    if not db:
        return None, None
    try:
        docs = db.collection("deposit_requests").where("approval_code", "==", str(code)).limit(1).stream()
        for doc in docs:
            return doc.id, (doc.to_dict() or {})
    except Exception as e:
        print(f"deposit approval lookup error: {e}")
    return None, None


def _dep_group_keyboard(code):
    return {"inline_keyboard": [[
        {"text": "✅ Accept", "callback_data": f"depga_{code}", "style": "success"},
        {"text": "❌ Reject", "callback_data": f"depgr_{code}", "style": "danger"}
    ]]}


def _dep_approve(doc_id, admin_id):
    if not db: return False,None,"database_unavailable"
    ref=db.collection("deposit_requests").document(doc_id)
    try:
        transaction=db.transaction()
        @firestore.transactional
        def approve(txn):
            snap=ref.get(transaction=txn)
            if not snap.exists: return None,"not_found"
            x=snap.to_dict() or {}
            if x.get("status")!="pending": return x,"already_processed"
            uref=db.collection("users").document(str(x["user_id"]))
            usnap=uref.get(transaction=txn)
            if not usnap.exists: return x,"user_not_found"
            txn.update(uref,{"balance":firestore.Increment(float(x["amount"])),"deposit_balance":firestore.Increment(float(x["amount"]))})
            txn.update(ref,{"status":"approved","admin_id":admin_id,"approved_at":time.time()})
            return x,"approved"
        result = approve(transaction)
        x, status = result
        # Keep the in-memory user cache synchronized with the Firestore balance.
        # Profile reads get_user() first, so without this an approved deposit can
        # be in Firestore while the Profile still shows the old balance (e.g. 0).
        if status == "approved" and x:
            uid = int(x["user_id"])
            amount = float(x.get("amount", 0) or 0)
            if uid in user_cache:
                user_cache[uid]["balance"] = float(user_cache[uid].get("balance", 0) or 0) + amount
                user_cache[uid]["deposit_balance"] = float(user_cache[uid].get("deposit_balance", 0) or 0) + amount
            referral_on_deposit(uid, amount)
        return x, status
    except Exception as e:
        return None,"error"

def _dep_reject(doc_id, admin_id, reason=""):
    if not db: return False,None,"database_unavailable"
    ref=db.collection("deposit_requests").document(doc_id)
    try:
        transaction=db.transaction()
        @firestore.transactional
        def reject(txn):
            snap=ref.get(transaction=txn)
            if not snap.exists: return None,"not_found"
            x=snap.to_dict() or {}
            if x.get("status")!="pending": return x,"already_processed"
            txn.update(ref,{"status":"rejected","admin_id":admin_id,"rejection_reason":reason,"rejected_at":time.time()})
            return x,"rejected"
        return (*reject(transaction),)
    except Exception:
        return None,"error"



# ==========================================
# Message & Callback Handlers (Product only)
# ==========================================

def finish_promo_create(admin_id, product_name):
    td = temp_data.get(admin_id) or {}
    code = td.get("promo_code")
    if not code:
        user_states.pop(admin_id, None); return
    cfg = {"type": td.get("promo_type"), "value": float(td.get("promo_value") or 0),
           "max_uses": int(td.get("promo_limit") or 0), "used_by": [], "product": product_name, "active": True,
           "created_at": int(time.time())}
    bot_settings.setdefault("promo_codes", {})[code] = cfg
    save_db(); save_local_db(force=True)
    user_states.pop(admin_id, None); temp_data.pop(admin_id, None)
    send_message(admin_id, render_body_text("✅ Redeem Code তৈরি হয়েছে\n\n" + promo_code_text(code, cfg)), reply_markup=promo_admin_keyboard())

def handle_message(msg):
    chat = msg.get("chat", {})
    chat_id = chat.get("id")
    chat_type = chat.get("type", "private")
    if chat_type != "private":
        return
    user = msg.get("from", {})
    uid = user.get("id")
    if not uid:
        return
    register_user_local(uid)
    _ctx.uid = uid
    if is_user_banned(uid):
        send_message(chat_id, render_body_text("❌ You are banned."))
        return

    # Force join gate (admins skip)
    text_peek = (msg.get("text") or "").strip()
    if not is_admin(uid) and not text_peek.startswith("/start"):
        ok_fj, missing = check_force_join(uid)
        if not ok_fj:
            send_message(chat_id, render_body_text(
                "🔒 <b>Force Join Required</b>\n\nবট ব্যবহার করতে নিচের চ্যানেলগুলোতে জয়েন করুন:"
            ), reply_markup=force_join_keyboard(missing))
            return

    text = (msg.get("text") or "").strip()
    _raw_text = text
    # Map button labels
    text = {
        "🛒 Buy Product": "BUY_PRODUCT",
        "🛒 প্রোডাক্ট কিনুন": "BUY_PRODUCT",
        "🎁 Referral": "REFERRAL",
        "🎁 রেফারেল": "REFERRAL",
        "💎 Deposit": "DEPOSIT",
        "👤 PROFILE": "PROFILE",
        "💸 WITHDRAWAL": "WITHDRAWAL",
        "🔑 Mail OTP": "MAIL_OTP",
        "🔐 2FA": "GEN_2FA",
        "☎️ SUPPORT": "SUPPORT",
        "⬅️ Back": "STORE_BACK",
        "🔒 Buy Proxy": "BUY_PROXY",
        "📧 Buy Mail": "BUY_MAIL",
        "🛡️ Buy VPN": "BUY_VPN",
        "🤖 Meta AI": "BUY_META",
        "🛍️ SELL24 Store": "BUY_SELL24",
        "🌐 Buy Proxy": "BUY_PROXY",
        "🤖 Buy Meta AI": "BUY_META",
        "🛡️ Get 2FA": "GEN_2FA",
        "🛡️ Get Mail otp": "MAIL_OTP",
        "👤 My Profile": "PROFILE",
        "🎁 Referral": "REFERRAL",
        "🛡️ Get Code": "GET_CODE",
        "☎️ Support": "SUPPORT",
        "🎟️ Redeem Code": "REDEEM_CODE",
        "🛠 Admin Panel": "Admin Panel",
        "/admin": "Admin Panel",
    }.get(text, text)
    text = _MENU_LABEL_MAP.get(text, text)

    state = user_states.get(chat_id)
    # A menu button or /command pressed while waiting for a 2FA key / Mail OTP token
    # must open that menu item, not be read as the key.
    if state in ("awaiting_mail_otp_token", "awaiting_2fa_key") and (text != _raw_text or text.startswith("/")):
        user_states.pop(chat_id, None)
        state = None

    # --- State machine ---
    if state == "awaiting_mail_otp_token" and text and not text.startswith("/"):
        parts = [x.strip() for x in text.split("|")]
        if len(parts) < 3:
            send_message(chat_id, render_body_text("❌ Format: <code>email|pass|refresh_token|client_id</code>"), reply_markup=main_menu(chat_id))
            return
        email, password, refresh_token = parts[0], parts[1], parts[2]
        client_id = parts[3] if len(parts) > 3 else "9e5f94bc-e8a4-4e73-b8be-63364c29d753"
        _mail_otp_sessions[str(chat_id)] = {"email": email, "password": password, "refresh_token": refresh_token, "client_id": client_id}
        user_states.pop(chat_id, None)
        otp_result = fetch_outlook_otp(email, password, refresh_token, client_id)
        if otp_result.get("success"):
            code = otp_result.get("code") or "N/A"
            kb = {"inline_keyboard": [
                [{"text": f"📋 OTP {code}", "copy_text": {"text": str(code)}, "style": "success"}],
                [{"text": f"📧 {email}", "copy_text": {"text": str(email)}, "style": "primary"}],
                [{"text": "🔄 Refresh", "callback_data": "mail_otp_refresh", "style": "primary"}],
            ]}
            send_message(chat_id, render_body_text(f"✅ OTP <code>{html.escape(str(code))}</code>\n📧 <code>{html.escape(email)}</code>"), reply_markup=kb)
        else:
            send_message(chat_id, render_body_text(f"❌ {html.escape(str(otp_result.get('error') or '')[:200])}"), reply_markup=_mail_otp_result_kb())
        return

    if state == "awaiting_2fa_key" and text and not text.startswith("/"):
        raw_key = text.strip()
        label, secret_part = "", raw_key
        if "|" in raw_key:
            bits = [x.strip() for x in raw_key.split("|", 1)]
            if len(bits) == 2 and bits[0] and bits[1]:
                label, secret_part = bits[0][:40], bits[1]
        ok, result = generate_2fa_code(secret_part)
        user_states.pop(chat_id, None)
        if not ok:
            send_message(chat_id, render_body_text(f"❌ {html.escape(str(result))}"), reply_markup=main_menu(chat_id))
            return
        code = str(result.get("code") or "")
        remaining = int(result.get("remaining") or 0)
        secret = str(result.get("secret") or "")
        _2fa_sessions[str(chat_id)] = {"secret": secret, "label": label}
        kb = _2fa_result_kb(code)
        send_message(chat_id, render_body_text(_2fa_result_text(code, remaining, label)), reply_markup=kb)
        return

    if state == "wait_proxy_csv" and "document" in msg:
        doc = msg["document"]
        fn = doc.get("file_name") or "stock.csv"
        if not fn.lower().endswith((".csv", ".txt")):
            send_message(chat_id, render_body_text("❌ CSV/TXT only."))
            return
        file_id = doc.get("file_id")
        fmeta = api_call("getFile", {"file_id": file_id})
        fpath = (fmeta.get("result") or {}).get("file_path")
        if not fpath:
            send_message(chat_id, render_body_text("❌ File download failed."))
            return
        try:
            content = tg_session.get(f"{FILE_URL}{fpath}", timeout=30).text
        except Exception as e:
            send_message(chat_id, render_body_text(f"❌ Download error: {e}"))
            return
        name = (temp_data.get(chat_id) or {}).get("product")
        if not name or name not in store_products():
            send_message(chat_id, render_body_text("❌ Product session expired."))
            user_states.pop(chat_id, None)
            return
        added, columns = ingest_product_csv(name, content)
        save_db()
        user_states.pop(chat_id, None)
        col_txt = ", ".join(columns) if columns else "raw"
        send_message(chat_id, render_body_text(
            f"✅ Stock added to <b>{html.escape(name)}</b>\n"
            f"📦 Added: <b>{added}</b>\n🧩 Columns: <code>{html.escape(col_txt)}</code>\n"
            f"📊 Total: <b>{len(store_products()[name].get('stock', []))}</b>"
        ), reply_markup=main_menu(chat_id))
        return

    if state == "wait_store_custom_qty" and text:
        try:
            q = max(1, int(text.strip()))
        except Exception:
            send_message(chat_id, render_body_text("❌ Invalid quantity. শুধু সংখ্যা পাঠান।"), reply_markup=get_cancel_kb())
            return
        name = (temp_data.get(chat_id) or {}).get("product")
        old_msg_id = (temp_data.get(chat_id) or {}).get("product_detail_msg_id")
        user_states.pop(chat_id, None)
        if not name or name not in store_products():
            send_message(chat_id, render_body_text("❌ Product not found. আবার Buy Product থেকে চেষ্টা করুন।"), reply_markup=main_menu(chat_id))
            return
        max_q, stock, bal, price = _max_buy_qty(chat_id, name)
        if max_q <= 0:
            send_message(chat_id, render_body_text("❌ Stock নেই বা ব্যালেন্স কম।"), reply_markup=main_menu(chat_id))
            return
        if q > max_q:
            q = max_q
            send_message(chat_id, render_body_text(
                f"⚠️ Max কিনতে পারবেন <b>{max_q}</b> পিস। Quantity সেট: <b>{q}</b>"
            ))
        td = temp_data.setdefault(chat_id, {})
        td["qty"] = q
        td["product"] = name
        show_store_product(chat_id, None, name, q)
        if old_msg_id:
            try:
                delete_message(chat_id, old_msg_id)
            except Exception:
                pass
        return

    if state == "wait_for_um_bal_uid" and text and is_admin(chat_id):
        if not text.isdigit():
            send_message(chat_id, render_body_text("❌ Numeric User ID required."), reply_markup=get_cancel_kb())
            return
        target_uid = int(text)
        u = get_user(target_uid)
        temp_data[chat_id] = {"target_uid": target_uid}
        user_states[chat_id] = "wait_for_um_bal_amt"
        send_message(chat_id, render_body_text(
            f"✅ User <code>{target_uid}</code>\n💰 Balance: {float(u.get('balance',0)):g} ৳\n💎 Deposit: {float(u.get('deposit_balance',0)):g} ৳\n\n"
            f"Amount পাঠান (ADD: 50 / REMOVE: -50):"
        ), reply_markup=get_cancel_kb())
        return

    if state == "wait_for_um_bal_amt" and text and is_admin(chat_id):
        try:
            amt = float(text.strip())
        except Exception:
            send_message(chat_id, render_body_text("❌ Invalid amount."), reply_markup=get_cancel_kb())
            return
        target_uid = temp_data.get(chat_id, {}).get("target_uid")
        if not target_uid:
            user_states.pop(chat_id, None)
            return
        update_balance(target_uid, amt)
        update_deposit_balance(target_uid, amt)
        user_states.pop(chat_id, None)
        temp_data.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"✅ Balance updated for {target_uid}: {amt:g} ৳ (Deposit)"), reply_markup=main_menu(chat_id))
        try:
            send_message(target_uid, render_body_text(f"🔔 Admin balance adjust: <b>{amt:g} ৳</b>\n💎 Deposit Balance updated."))
        except Exception:
            pass
        return

    if state in ("wait_ref_bonus", "wait_ref_percent") and text and is_admin(chat_id):
        try:
            val = float(text.strip())
            if val < 0 or (state == "wait_ref_percent" and val > 100):
                raise ValueError
        except Exception:
            send_message(chat_id, render_body_text("❌ Invalid number."), reply_markup=get_cancel_kb())
            return
        bot_settings["ref_join_bonus" if state == "wait_ref_bonus" else "ref_deposit_percent"] = val
        save_db()
        save_local_db(force=True)
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text("✅ Updated.\n\n" + referral_settings_text()), reply_markup=referral_settings_keyboard())
        return

    if state == "wait_usdt_rate" and text and is_admin(chat_id):
        try:
            val = float(text.strip())
            if val < 0:
                raise ValueError
        except Exception:
            send_message(chat_id, render_body_text("❌ Invalid number."), reply_markup=get_cancel_kb())
            return
        bot_settings["usdt_rate"] = val
        save_db()
        save_local_db(force=True)
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text("✅ Updated.\n\n" + usdt_settings_text()), reply_markup=usdt_settings_keyboard())
        return

    if state == "wait_redeem_code" and text:
        user_states.pop(chat_id, None)
        ok, result = apply_redeem_code(chat_id, text)
        send_message(chat_id, render_body_text(result), reply_markup=main_menu(chat_id))
        return

    if state == "wait_promo_code" and text and is_admin(chat_id):
        code = re.sub(r"[^A-Za-z0-9_-]", "", text.strip()).upper()[:32]
        if len(code) < 3:
            send_message(chat_id, render_body_text("❌ Code কমপক্ষে ৩ অক্ষরের হতে হবে।"), reply_markup=get_cancel_kb()); return
        if code in bot_settings.setdefault("promo_codes", {}):
            send_message(chat_id, render_body_text("❌ এই কোড আগে থেকেই আছে। অন্য কোড দিন।"), reply_markup=get_cancel_kb()); return
        temp_data[chat_id] = {"promo_code": code}
        user_states[chat_id] = "wait_promo_type"
        send_message(chat_id, render_body_text(f"🎟️ Code: <b>{html.escape(code)}</b>\nDiscount type বেছে নিন:"), reply_markup={"inline_keyboard":[
            [{"text":"🌍 All products %","callback_data":"promo_type_percent_all"}],
            [{"text":"📦 One product %","callback_data":"promo_type_percent_product"}],
            [{"text":"💰 Balance bonus ৳","callback_data":"promo_type_balance"}],
            [{"text":"🎁 Free product quantity","callback_data":"promo_type_free_product"}],
            [{"text":"❌ Cancel","callback_data":"cancel_state"}]]})
        return

    if state == "wait_promo_value" and text and is_admin(chat_id):
        try:
            val = float(text.strip())
            kind = (temp_data.get(chat_id) or {}).get("promo_type")
            if val <= 0 or (kind in ("percent_all", "percent_product") and val > 100) or (kind == "free_product" and not val.is_integer()): raise ValueError
        except Exception:
            send_message(chat_id, render_body_text("❌ সঠিক positive value দিন (percentage 1-100, free qty পূর্ণ সংখ্যা)।"), reply_markup=get_cancel_kb()); return
        temp_data[chat_id]["promo_value"] = val
        user_states[chat_id] = "wait_promo_limit"
        send_message(chat_id, render_body_text("👥 সর্বোচ্চ কতজন এই code ব্যবহার করতে পারবে? সংখ্যা দিন:"), reply_markup=get_cancel_kb())
        return

    if state == "wait_promo_limit" and text and is_admin(chat_id):
        try:
            limit = int(text.strip())
            if limit < 1: raise ValueError
        except Exception:
            send_message(chat_id, render_body_text("❌ ব্যবহারকারীর সংখ্যা ১ বা তার বেশি দিন।"), reply_markup=get_cancel_kb()); return
        temp_data[chat_id]["promo_limit"] = limit
        kind = temp_data[chat_id].get("promo_type")
        if kind in ("percent_product", "free_product"):
            user_states[chat_id] = "wait_promo_product"
            names = list(store_products().keys())
            if not names:
                send_message(chat_id, render_body_text("❌ আগে Product তৈরি করুন।"), reply_markup=main_menu(chat_id)); user_states.pop(chat_id, None); return
            rows = [[{"text": n[:50], "callback_data": "promo_product_" + str(i)}] for i, n in enumerate(names[:40])]
            rows.append([{"text":"❌ Cancel","callback_data":"cancel_state"}])
            temp_data[chat_id]["promo_products"] = names[:40]
            send_message(chat_id, render_body_text("📦 কোন Product-এর জন্য code হবে?"), reply_markup={"inline_keyboard":rows})
        else:
            finish_promo_create(chat_id, None)
        return

    if state == "wait_promo_product" and text and is_admin(chat_id):
        name = text.strip()
        if name not in store_products():
            send_message(chat_id, render_body_text("❌ Product name মেলেনি। তালিকার বাটন ব্যবহার করুন।"), reply_markup=get_cancel_kb()); return
        finish_promo_create(chat_id, name)
        return

    if state == "wait_dep_amount" and text:
        try:
            amount = float(text.strip())
            method = (temp_data.get(chat_id) or {}).get("method") or ""
            mn, mx = _dep_method_limits(method)
            if amount < mn or amount > mx:
                raise ValueError
            temp_data[chat_id]["amount"] = amount
            user_states[chat_id] = "wait_dep_txid"
            send_message(chat_id, render_body_text("🧾 <b>Transaction ID দিন:</b>"), reply_markup=get_cancel_kb())
        except Exception:
            method = (temp_data.get(chat_id) or {}).get("method") or ""
            mn, mx = _dep_method_limits(method)
            send_message(chat_id, render_body_text(f"❌ Amount must be ৳{mn:g} – ৳{mx:g}"), reply_markup=get_cancel_kb())
        return

    if state == "wait_dep_txid" and text:
        method = temp_data[chat_id].get("method")
        amount = float(temp_data[chat_id].get("amount", 0))
        ok, reason, dep_doc_key = _dep_create(chat_id, method, amount, text.strip())
        if not ok:
            if reason == "duplicate":
                send_message(chat_id, render_body_text("❌ এই Transaction ID ইতিমধ্যে ব্যবহার হয়েছে।"), reply_markup=get_cancel_kb())
            else:
                send_message(chat_id, render_body_text("❌ Deposit create ব্যর্থ।"), reply_markup=get_cancel_kb())
            return
        user_states.pop(chat_id, None)
        temp_data.pop(chat_id, None)
        deposit_group = str(bot_settings.get("deposit_group") or "").strip()
        send_message(chat_id, render_body_text("✅ Deposit request submitted. Admin group থেকে review করা হবে।"), reply_markup=main_menu(chat_id))
        if deposit_group and re.fullmatch(r"-100\d+", deposit_group):
            try:
                # Fetch the newly created request so the group receives the exact
                # stored transaction details and a compact, safe callback token.
                doc_key = dep_doc_key
                dep_doc = db.collection("deposit_requests").document(doc_key).get() if db and doc_key else None
                dep_data = (dep_doc.to_dict() or {}) if dep_doc and dep_doc.exists else {
                    "user_id": chat_id, "username": get_user(chat_id).get("username") or "",
                    "method": method, "amount": amount, "transaction_id": text.strip(),
                    "date": datetime.now().strftime("%Y-%m-%d"), "time": datetime.now().strftime("%I:%M %p"),
                    "status": "pending", "approval_code": ""
                }
                code = dep_data.get("approval_code")
                if code:
                    send_message(int(deposit_group), _dep_request_text(dep_data), reply_markup=_dep_group_keyboard(code))
                else:
                    send_message(OWNER_ID, render_body_text("⚠️ Deposit request created, but group approval token was missing. Check Admin Panel → Deposit Requests."))
            except Exception as e:
                print(f"deposit group forward error: {e}")
                send_message(OWNER_ID, render_body_text("⚠️ Deposit request group forward failed. Check the Admin Group ID and bot permissions."))
        else:
            send_message(OWNER_ID, render_body_text("⚠️ Deposit Admin Group is not configured. Set it in Admin Panel before approving new deposits."))
        return

    if state == "wait_for_new_product_name" and text and is_admin(chat_id):
        name = text.strip()[:80]
        cat = (temp_data.get(chat_id) or {}).get("category") or "IP-PROXY"
        user_states[chat_id] = "wait_for_new_product_price"
        temp_data[chat_id] = {"category": cat, "name": name}
        send_message(chat_id, render_body_text(f"💰 Price for <b>{html.escape(name)}</b> (৳):"), reply_markup=get_cancel_kb())
        return

    if state == "wait_for_new_product_price" and text and is_admin(chat_id):
        try:
            price = float(text.strip())
        except Exception:
            send_message(chat_id, render_body_text("❌ Invalid price."), reply_markup=get_cancel_kb())
            return
        td = temp_data.get(chat_id) or {}
        name, cat = td.get("name"), td.get("category") or "IP-PROXY"
        store_products()[name] = {"category": cat, "price": price, "stock": [], "columns": []}
        save_db()
        user_states[chat_id] = "wait_proxy_csv"
        temp_data[chat_id] = {"product": name}
        send_message(chat_id, render_body_text(
            f"✅ Product created: <b>{html.escape(name)}</b> | {price:g}৳\n\n{csv_upload_hint(cat)}"
        ), reply_markup=get_cancel_kb())
        return

    # --- New admin state handlers ---
    if state == "wait_deposit_group" and text and is_admin(chat_id):
        value = text.strip()
        if not re.fullmatch(r"-100\d+", value):
            send_message(chat_id, render_body_text("❌ সঠিক Supergroup ID দিন (যেমন: -1001234567890)। @username বা invite link নয়।"), reply_markup=get_cancel_kb())
            return
        bot_settings["deposit_group"] = value
        save_db()
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text(
            f"✅ Deposit Admin Group set: <code>{html.escape(value)}</code>\nবটকে গ্রুপে যোগ করে message পাঠানোর permission দিন। Accept/Reject চাপতে Telegram-এ তোমার user ID bot-এর Admin list-এ থাকতে হবে।"
        ), reply_markup=main_menu(chat_id))
        return

    if state == "wait_support_link" and text and is_admin(chat_id):
        bot_settings["support_link"] = text.strip()
        save_db()
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"✅ Support link set:\n<code>{html.escape(text.strip())}</code>"), reply_markup=main_menu(chat_id))
        return

    if state == "wait_purchase_log_channel" and text and is_admin(chat_id):
        value = text.strip()
        # Accept @channel, numeric chat ID (-100...), or a public t.me link.
        m = re.fullmatch(r"https?://t\.me/([A-Za-z0-9_]+)(?:/)?", value)
        if m:
            value = "@" + m.group(1)
        if not (value.startswith("@") and re.fullmatch(r"@[A-Za-z0-9_]{5,}", value)) and not re.fullmatch(r"-100\d+", value):
            send_message(chat_id, render_body_text("❌ ভুল চ্যানেল। @channelusername, -100... ID অথবা https://t.me/channelusername পাঠান।"), reply_markup=get_cancel_kb())
            return
        bot_settings["purchase_log_channel"] = value
        save_db()
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"✅ Purchase log channel set: <code>{html.escape(value)}</code>\nবটকে ওই চ্যানেলে Admin করে message পাঠানোর permission দিন।"), reply_markup=main_menu(chat_id))
        return

    if state == "wait_broadcast" and text and is_admin(chat_id):
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text("📢 Broadcasting… please wait."))
        sent = 0
        failed = 0
        uids = set(all_known_users)
        uids.update(str(k) for k in user_cache.keys())
        if db:
            try:
                for d in db.collection("users").stream():
                    uids.add(str(d.id))
            except Exception:
                pass
        for uid_s in list(uids):
            try:
                uid_i = int(uid_s)
                if is_user_banned(uid_i):
                    continue
                r = send_message(uid_i, render_body_text(text))
                if r.get("ok"):
                    sent += 1
                else:
                    failed += 1
            except Exception:
                failed += 1
            time.sleep(0.05)
        send_message(chat_id, render_body_text(f"✅ Broadcast done.\nSent: <b>{sent}</b>\nFailed: <b>{failed}</b>"), reply_markup=main_menu(chat_id))
        return

    if state == "wait_um_ban" and text and is_admin(chat_id):
        if not text.strip().isdigit():
            send_message(chat_id, render_body_text("❌ Numeric User ID required."), reply_markup=get_cancel_kb())
            return
        target = int(text.strip())
        if is_admin(target):
            send_message(chat_id, render_body_text("❌ Cannot ban an admin."), reply_markup=main_menu(chat_id))
            user_states.pop(chat_id, None)
            return
        get_user(target)["banned"] = True
        user_banned_cache[target] = {"banned": True, "time": time.time()}
        if db:
            bg(lambda: db.collection("users").document(str(target)).set({"banned": True}, merge=True))
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"🚫 Banned <code>{target}</code>"), reply_markup=main_menu(chat_id))
        try:
            send_message(target, render_body_text("🚫 You have been banned."))
        except Exception:
            pass
        return

    if state == "wait_um_unban" and text and is_admin(chat_id):
        if not text.strip().isdigit():
            send_message(chat_id, render_body_text("❌ Numeric User ID required."), reply_markup=get_cancel_kb())
            return
        target = int(text.strip())
        get_user(target)["banned"] = False
        user_banned_cache[target] = {"banned": False, "time": time.time()}
        if db:
            bg(lambda: db.collection("users").document(str(target)).set({"banned": False}, merge=True))
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"✅ Unbanned <code>{target}</code>"), reply_markup=main_menu(chat_id))
        return

    if state == "wait_um_delete" and text and is_admin(chat_id):
        if not text.strip().isdigit():
            send_message(chat_id, render_body_text("❌ Numeric User ID required."), reply_markup=get_cancel_kb())
            return
        target = int(text.strip())
        if is_admin(target):
            send_message(chat_id, render_body_text("❌ Cannot delete an admin."), reply_markup=main_menu(chat_id))
            user_states.pop(chat_id, None)
            return
        user_cache.pop(target, None)
        user_banned_cache.pop(target, None)
        all_known_users.discard(str(target))
        if db:
            try:
                db.collection("users").document(str(target)).delete()
            except Exception as e:
                send_message(chat_id, render_body_text(f"❌ Firestore delete error: {e}"), reply_markup=main_menu(chat_id))
                user_states.pop(chat_id, None)
                return
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"🗑 Deleted user <code>{target}</code> from Firestore"), reply_markup=main_menu(chat_id))
        return

    if state == "wait_adm_add" and text and is_admin(chat_id):
        if not text.strip().isdigit():
            send_message(chat_id, render_body_text("❌ Numeric User ID required."), reply_markup=get_cancel_kb())
            return
        target = int(text.strip())
        admins = bot_settings.setdefault("admins", [])
        if target not in admins:
            admins.append(target)
            save_db()
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"✅ Admin added: <code>{target}</code>"), reply_markup=main_menu(chat_id))
        return

    if state == "wait_adm_remove" and text and is_admin(chat_id):
        if not text.strip().isdigit():
            send_message(chat_id, render_body_text("❌ Numeric User ID required."), reply_markup=get_cancel_kb())
            return
        target = int(text.strip())
        if target == OWNER_ID:
            send_message(chat_id, render_body_text("❌ Cannot remove OWNER."), reply_markup=main_menu(chat_id))
            user_states.pop(chat_id, None)
            return
        admins = bot_settings.setdefault("admins", [])
        if target in admins:
            admins.remove(target)
            save_db()
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"✅ Admin removed: <code>{target}</code>"), reply_markup=main_menu(chat_id))
        return

    if state == "wait_fj_add" and text and is_admin(chat_id):
        parts = [p.strip() for p in text.split("|")]
        cid = parts[0]
        link = parts[1] if len(parts) > 1 else cid
        title = parts[2] if len(parts) > 2 else cid
        chs = list(_fj_channels())
        chs.append({"id": cid, "link": link, "title": title})
        bot_settings["fj_channels"] = chs
        save_db()
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"✅ Channel added: <code>{html.escape(cid)}</code>"), reply_markup=main_menu(chat_id))
        return

    if state == "wait_buy_limit" and text and is_admin(chat_id):
        name = (temp_data.get(chat_id) or {}).get("product")
        try:
            parts = text.strip().split()
            minutes = int(parts[0])
            max_qty = int(parts[1]) if len(parts) > 1 else 0
        except Exception:
            send_message(chat_id, render_body_text("❌ Format: <code>minutes max_qty</code>"), reply_markup=get_cancel_kb())
            return
        limits = bot_settings.setdefault("product_buy_limits", {})
        if minutes <= 0 or max_qty <= 0:
            limits.pop(name, None)
            msg = f"✅ Limit removed for <b>{html.escape(str(name))}</b>"
        else:
            limits[name] = {"minutes": minutes, "max_qty": max_qty}
            msg = f"✅ Limit set: <b>{max_qty}</b> pcs / <b>{minutes}</b> min for <b>{html.escape(str(name))}</b>"
        save_db()
        user_states.pop(chat_id, None)
        temp_data.pop(chat_id, None)
        send_message(chat_id, render_body_text(msg), reply_markup=main_menu(chat_id))
        return

    if state == "wait_edit_price" and text and is_admin(chat_id):
        name = (temp_data.get(chat_id) or {}).get("product")
        try:
            price = float(text.strip())
        except Exception:
            send_message(chat_id, render_body_text("❌ Invalid price."), reply_markup=get_cancel_kb())
            return
        if name in store_products():
            store_products()[name]["price"] = price
            save_db()
            send_message(chat_id, render_body_text(f"✅ Price updated: <b>{html.escape(str(name))}</b> = ৳{price:g}"), reply_markup=main_menu(chat_id))
        else:
            send_message(chat_id, render_body_text("❌ Product not found."), reply_markup=main_menu(chat_id))
        user_states.pop(chat_id, None)
        temp_data.pop(chat_id, None)
        return

    if state == "wait_dep_min" and text and is_admin(chat_id):
        try:
            bot_settings["deposit_min"] = float(text.strip())
            save_db()
            send_message(chat_id, render_body_text(f"✅ Min deposit: ৳{bot_settings['deposit_min']:g}"), reply_markup=main_menu(chat_id))
        except Exception:
            send_message(chat_id, render_body_text("❌ Invalid number."), reply_markup=get_cancel_kb())
            return
        user_states.pop(chat_id, None)
        return

    if state == "wait_dep_max" and text and is_admin(chat_id):
        try:
            bot_settings["deposit_max"] = float(text.strip())
            save_db()
            send_message(chat_id, render_body_text(f"✅ Max deposit: ৳{bot_settings['deposit_max']:g}"), reply_markup=main_menu(chat_id))
        except Exception:
            send_message(chat_id, render_body_text("❌ Invalid number."), reply_markup=get_cancel_kb())
            return
        user_states.pop(chat_id, None)
        return

    if state == "wait_dep_number" and text and is_admin(chat_id):
        method = (temp_data.get(chat_id) or {}).get("method")
        methods = _deposit_methods()
        if method in methods:
            methods[method]["number"] = text.strip()
            save_db()
        user_states.pop(chat_id, None)
        temp_data.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"✅ {html.escape(str(method))} number set."), reply_markup=main_menu(chat_id))
        return

    if state == "wait_dep_rules" and text and is_admin(chat_id):
        method = (temp_data.get(chat_id) or {}).get("method")
        methods = _deposit_methods()
        if method in methods:
            methods[method]["rules"] = text.strip()
            save_db()
        user_states.pop(chat_id, None)
        temp_data.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"✅ {html.escape(str(method))} rules set."), reply_markup=main_menu(chat_id))
        return

    if state == "wait_dep_add_method" and text and is_admin(chat_id):
        name = text.strip()[:40]
        methods = _deposit_methods()
        if name and name not in methods:
            methods[name] = {"number": "", "on": True, "photo": "", "rules": "", "min": 0, "max": 0}
            save_db()
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"✅ Method added: <b>{html.escape(name)}</b>"), reply_markup=main_menu(chat_id))
        return

    if state == "wait_dep_method_limit" and text and is_admin(chat_id):
        method = (temp_data.get(chat_id) or {}).get("method")
        try:
            parts = text.strip().split()
            mn = float(parts[0])
            mx = float(parts[1]) if len(parts) > 1 else 0
        except Exception:
            send_message(chat_id, render_body_text("❌ Format: <code>min max</code>"), reply_markup=get_cancel_kb())
            return
        methods = _deposit_methods()
        if method in methods:
            methods[method]["min"] = mn
            methods[method]["max"] = mx
            save_db()
        user_states.pop(chat_id, None)
        temp_data.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"✅ {html.escape(str(method))} limit: ৳{mn:g} – ৳{mx:g}"), reply_markup=main_menu(chat_id))
        return

    if state == "wait_dep_search_txid" and text and is_admin(chat_id):
        user_states.pop(chat_id, None)
        kb = deposit_list_keyboard(txid=text.strip())
        send_message(chat_id, render_body_text(f"🔍 TXID search: <code>{html.escape(text.strip())}</code>"), reply_markup=kb)
        return

    if state == "wait_dep_search_uid" and text and is_admin(chat_id):
        user_states.pop(chat_id, None)
        if not text.strip().isdigit():
            send_message(chat_id, render_body_text("❌ Numeric ID"), reply_markup=main_menu(chat_id))
            return
        kb = deposit_list_keyboard(user_id=int(text.strip()))
        send_message(chat_id, render_body_text(f"🔍 User deposits: <code>{text.strip()}</code>"), reply_markup=kb)
        return

    if state == "wait_mkvpn_price" and text and is_admin(chat_id):
        pid = (temp_data.get(chat_id) or {}).get("mk_pid")
        try:
            price = float(text.strip())
        except Exception:
            send_message(chat_id, render_body_text("❌ Invalid price."), reply_markup=get_cancel_kb())
            return
        if not pid:
            send_message(chat_id, render_body_text("❌ Product ID missing. Open the price list again."), reply_markup=main_menu(chat_id))
            return
        overrides = bot_settings.setdefault("mailkini_price_overrides", {})
        overrides[str(pid)] = max(0.0, price)
        save_db()
        user_states.pop(chat_id, None)
        temp_data.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"✅ VPN price set: ৳{price:g}"), reply_markup=main_menu(chat_id))
        return

    if state == "wait_s24_price" and text and is_admin(chat_id):
        pid = (temp_data.get(chat_id) or {}).get("s24_pid")
        try:
            price = float(text.strip())
        except Exception:
            send_message(chat_id, render_body_text("❌ Invalid price."), reply_markup=get_cancel_kb())
            return
        if not pid:
            send_message(chat_id, render_body_text("❌ Product ID missing. Open the price list again."), reply_markup=main_menu(chat_id))
            return
        overrides = bot_settings.setdefault("sell24_price_overrides", {})
        if price <= 0:
            overrides.pop(str(pid), None)  # Reset to API price + global markup.
        else:
            overrides[str(pid)] = price
        save_db()
        user_states.pop(chat_id, None)
        temp_data.pop(chat_id, None)
        send_message(chat_id, render_body_text("✅ SELL24 price updated."), reply_markup=main_menu(chat_id))
        return

    if state == "wait_s24_markup" and text and is_admin(chat_id):
        try:
            val = float(text.strip())
        except Exception:
            send_message(chat_id, render_body_text("❌ Invalid number."), reply_markup=get_cancel_kb())
            return
        bot_settings["sell24_markup_percent"] = max(0.0, val)
        save_db()
        user_states.pop(chat_id, None)
        send_message(chat_id, render_body_text(f"✅ Markup: {bot_settings['sell24_markup_percent']:g}%"), reply_markup=main_menu(chat_id))
        return

    if state and state.startswith("wait_") and text == "Cancel":
        user_states.pop(chat_id, None)
        temp_data.pop(chat_id, None)
        send_message(chat_id, render_body_text("Cancelled."), reply_markup=main_menu(chat_id))
        return

    # --- Commands ---
    if text.startswith("/start") or text == "STORE_BACK":
        is_new_user = text.startswith("/start") and not _user_exists(chat_id)
        get_user(chat_id)
        if is_new_user:
            handle_referral_join(chat_id, text)
        send_message(chat_id, render_body_text(t("welcome", chat_id)), reply_markup=main_menu(chat_id))
        return

    if text == "BUY_PRODUCT" or text == "BUY PRODUCT":
        if not bot_settings.get("buy_product_on", True):
            send_message(chat_id, render_body_text("🔴 Store is OFF."))
            return
        send_message(chat_id, render_body_text("🛒 <b>Buy Product</b>\nক্যাটাগরি বেছে নিন:"), reply_markup=store_main_keyboard())
        return

    if text == "BUY_PROXY":
        send_message(chat_id, render_body_text("🔒 <b>Buy Proxy</b>"), reply_markup=store_category_keyboard("IP-PROXY", chat_id))
        return
    if text == "BUY_MAIL":
        send_message(chat_id, render_body_text("📧 <b>Buy Mail</b>"), reply_markup=store_category_keyboard("TRUSTED MAIL", chat_id))
        return
    if text == "BUY_VPN":
        # Prefer MailKini VPN if available
        try:
            show_mailkini_vpn_store(chat_id, None)
        except Exception:
            send_message(chat_id, render_body_text("🛡️ <b>Buy VPN</b>"), reply_markup=store_category_keyboard("PREMIUM VPN", chat_id))
        return
    if text == "BUY_META":
        send_message(chat_id, render_body_text("🤖 <b>Meta AI</b>"), reply_markup=store_category_keyboard("META AI", chat_id))
        return
    if text == "BUY_SELL24":
        try:
            show_sell24_store(chat_id, None, force=False)
        except Exception as e:
            send_message(chat_id, render_body_text("❌ প্রোডাক্ট লোড করা যাচ্ছে না। কিছুক্ষণ পর আবার চেষ্টা করুন।"))
        return

    if text == "GET_CODE":
        send_message(chat_id, render_body_text(t("get_code", chat_id)), reply_markup=get_code_menu())
        return

    if text == "REFERRAL":
        u = get_user(chat_id)
        if not bot_settings.get("ref_on", True):
            send_message(chat_id, render_body_text("🔴 Referral বর্তমানে বন্ধ আছে।"), reply_markup=main_menu(chat_id))
            return
        link = f"https://t.me/{BOT_USERNAME}?start=ref_{chat_id}" if BOT_USERNAME else "—"
        bonus = float(bot_settings.get("ref_join_bonus", 5) or 0)
        pct = float(bot_settings.get("ref_deposit_percent", 10) or 0)
        send_message(chat_id, render_body_text(
            "🎁 <b>REFERRAL</b>\n\n"
            f"🔗 Your link:\n<code>{html.escape(link)}</code>\n\n"
            f"👥 Referred: <b>{int(u.get('ref_count', 0) or 0)}</b>\n"
            f"💰 Earned: <b>{float(u.get('referral_balance', 0) or 0):g} ৳</b>\n\n"
            f"✅ প্রতি জয়েনে <b>{bonus:g} ৳</b> বোনাস\n"
            f"✅ রেফার করা ইউজারের প্রতি ডিপোজিটে <b>{pct:g}%</b> কমিশন"
        ), reply_markup=main_menu(chat_id))
        return

    if text == "MAIL_OTP":
        user_states[chat_id] = "awaiting_mail_otp_token"
        send_message(chat_id, render_body_text(
            "🔑 <b>Mail OTP</b>\n\n<code>email|pass|refresh_token|client_id</code> পাঠান:"
        ), reply_markup=get_cancel_kb())
        return

    if text == "GEN_2FA":
        user_states[chat_id] = "awaiting_2fa_key"
        send_message(chat_id, render_body_text(
            "🔐 <b>2FA Generator</b>\n\nSecret key পাঠান (optional: <code>Label|SECRET</code>):"
        ), reply_markup=get_cancel_kb())
        return

    if text == "PROFILE":
        send_message(chat_id, render_body_text(profile_text(chat_id)), reply_markup=profile_keyboard(chat_id))
        return

    if text == "DEPOSIT":
        if not bot_settings.get("deposit_on", True):
            send_message(chat_id, render_body_text("🔴 Deposit OFF."))
            return
        send_message(chat_id, render_body_text(t("deposit_title", chat_id)), reply_markup=deposit_user_keyboard())
        return

    if text == "WITHDRAWAL":
        if not bot_settings.get("withdraw_on", True):
            send_message(chat_id, render_body_text("🔴 Withdrawals disabled."))
            return
        u = get_user(chat_id)
        bal = float(u.get("balance", 0) or 0)
        kb = []
        for m in bot_settings.get("w_methods", []):
            kb.append([{"text": m, "callback_data": f"sel_wm_{m}", "style": "primary"}])
        kb.append([{"text": "Close", "callback_data": "close_msg", "style": "danger"}])
        send_message(chat_id, render_body_text(
            f"💸 <b>WITHDRAWAL</b>\n💰 Balance: <b>{bal:g} ৳</b>\n🔐 Min: {bot_settings.get('min_withdraw', 30)} ৳\n\nMethod select:"
        ), reply_markup={"inline_keyboard": kb})
        return

    if text == "SUPPORT":
        link = bot_settings.get("support_link") or "https://t.me/"
        send_message(chat_id, render_body_text(f"{t('support', chat_id)}: {html.escape(link)}"), reply_markup=main_menu(chat_id))
        return

    if text == "REDEEM_CODE":
        user_states[chat_id] = "wait_redeem_code"
        send_message(chat_id, render_body_text("🎟️ আপনার Redeem Code পাঠান:"), reply_markup=get_cancel_kb())
        return

    if text == "Admin Panel" and is_admin(chat_id):
        send_message(chat_id, render_body_text("🕹 <b>Admin Panel</b>"), reply_markup=admin_panel_keyboard())
        return

    # ignore unknown


def handle_callback(call):
    try:
        _handle_callback_inner(call)
    except Exception as e:
        print(f"callback error: {e}")
        try:
            answer_callback(call.get("id", ""), f"Error: {str(e)[:80]}", show_alert=True)
        except Exception:
            pass


def _handle_callback_inner(call):
    data = call.get("data") or ""
    msg = call.get("message") or {}
    chat = msg.get("chat") or {}
    chat_id = chat.get("id")
    msg_id = msg.get("message_id")
    if not chat_id:
        return
    _ctx.uid = chat_id

    # Deposit Accept/Reject buttons are used inside the configured admin group.
    # Authorize the actual clicking user, not the group chat ID.
    if data.startswith("depga_") or data.startswith("depgr_"):
        actor_id = (call.get("from") or {}).get("id")
        configured_group = str(bot_settings.get("deposit_group") or "").strip()
        if not is_admin(actor_id):
            answer_callback(call["id"], "Only bot admins can process deposits.", show_alert=True)
            return
        if str(chat_id) != configured_group:
            answer_callback(call["id"], "This is not the configured deposit admin group.", show_alert=True)
            return
        code = data[6:] if data.startswith("depga_") else data[6:]
        doc_id, dep_data = _dep_find_by_approval_code(code)
        if not doc_id or not dep_data:
            answer_callback(call["id"], "Deposit request not found.", show_alert=True)
            return
        if dep_data.get("status") != "pending":
            answer_callback(call["id"], f"Already {dep_data.get('status')}.", show_alert=True)
            return
        if data.startswith("depga_"):
            result, status = _dep_approve(doc_id, actor_id)
            if status == "approved":
                uid = int(result.get("user_id"))
                send_message(uid, render_body_text(f"✅ তোমার ৳{float(result.get('amount', 0)):g} Deposit approved হয়েছে। Balance update করা হয়েছে।"))
                final_text = _dep_request_text({**result, "status": "approved"}) + f"\n\n✅ Approved by: <code>{actor_id}</code>"
                edit_message(chat_id, msg_id, final_text)
                answer_callback(call["id"], "Deposit approved.")
            else:
                answer_callback(call["id"], f"Could not approve: {status}", show_alert=True)
            return
        else:
            result, status = _dep_reject(doc_id, actor_id)
            if status == "rejected":
                uid = int(result.get("user_id"))
                send_message(uid, render_body_text(f"❌ তোমার ৳{float(result.get('amount', 0)):g} Deposit request reject করা হয়েছে। প্রয়োজনে Admin-এর সাথে যোগাযোগ করো।"))
                final_text = _dep_request_text({**result, "status": "rejected"}) + f"\n\n❌ Rejected by: <code>{actor_id}</code>"
                edit_message(chat_id, msg_id, final_text)
                answer_callback(call["id"], "Deposit rejected.")
            else:
                answer_callback(call["id"], f"Could not reject: {status}", show_alert=True)
            return

    if is_user_banned(chat_id) and not is_admin(chat_id):
        answer_callback(call["id"], "Banned", show_alert=True)
        return

    if not is_admin(chat_id) and data not in ("fj_recheck", "close_msg", "cancel_state"):
        ok_fj, missing = check_force_join(chat_id)
        if not ok_fj:
            answer_callback(call["id"], "Join required channels first", show_alert=True)
            try:
                edit_message(chat_id, msg_id, render_body_text(
                    "🔒 <b>Force Join Required</b>\n\nবট ব্যবহার করতে চ্যানেলে জয়েন করুন:"
                ), reply_markup=force_join_keyboard(missing))
            except Exception:
                send_message(chat_id, render_body_text(
                    "🔒 <b>Force Join Required</b>\n\nবট ব্যবহার করতে চ্যানেলে জয়েন করুন:"
                ), reply_markup=force_join_keyboard(missing))
            return

    if data == "close_msg" or data == "close_store":
        try:
            delete_message(chat_id, msg_id)
        except Exception:
            pass
        answer_callback(call["id"])
        return

    if data == "cancel_state":
        user_states.pop(chat_id, None)
        temp_data.pop(chat_id, None)
        edit_message(chat_id, msg_id, render_body_text("Cancelled."), reply_markup={"inline_keyboard": [[{"text": "Close", "callback_data": "close_msg"}]]})
        answer_callback(call["id"])
        return

    if data == "promo_admin" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("🎟️ <b>Redeem Code Manager</b>"), reply_markup=promo_admin_keyboard()); answer_callback(call["id"]); return
    if data == "promo_create" and is_admin(chat_id):
        user_states[chat_id] = "wait_promo_code"
        temp_data[chat_id] = {}
        edit_message(chat_id, msg_id, render_body_text("📝 নতুন Redeem Code লিখুন (যেমন: SAVE2):"), reply_markup=get_cancel_kb()); answer_callback(call["id"]); return
    if data == "promo_list" and is_admin(chat_id):
        codes = bot_settings.get("promo_codes") or {}
        body = "🎟️ <b>Redeem Codes</b>\n\n" + ("\n\n".join(promo_code_text(c, v) for c, v in list(codes.items())[-25:]) if codes else "কোনো code নেই।")
        edit_message(chat_id, msg_id, render_body_text(body), reply_markup=promo_admin_keyboard()); answer_callback(call["id"]); return
    if data.startswith("promo_type_") and is_admin(chat_id):
        kind = data.replace("promo_type_", "", 1)
        if kind not in ("percent_all", "percent_product", "balance", "free_product"):
            answer_callback(call["id"], "Invalid type", show_alert=True); return
        temp_data.setdefault(chat_id, {})["promo_type"] = kind
        user_states[chat_id] = "wait_promo_value"
        prompt = "কত শতাংশ ছাড়? (1-100)" if kind.startswith("percent") else ("কত টাকা balance bonus?" if kind == "balance" else "কত পিস ফ্রি পাবেন?")
        edit_message(chat_id, msg_id, render_body_text(prompt), reply_markup=get_cancel_kb()); answer_callback(call["id"]); return
    if data.startswith("promo_product_") and is_admin(chat_id):
        try: idx = int(data.rsplit("_", 1)[1]); name = (temp_data.get(chat_id) or {}).get("promo_products", [])[idx]
        except Exception: answer_callback(call["id"], "Product not found", show_alert=True); return
        finish_promo_create(chat_id, name); answer_callback(call["id"]); return

    if data == "mail_otp_refresh":
        sess = _mail_otp_sessions.get(str(chat_id))
        if not sess:
            answer_callback(call["id"], "Session expired", show_alert=True)
            return
        answer_callback(call["id"], "🔄")
        otp_result = fetch_outlook_otp(sess.get("email", ""), sess.get("password", ""), sess.get("refresh_token", ""), sess.get("client_id", ""))
        if otp_result.get("success"):
            code = otp_result.get("code") or "N/A"
            email = sess.get("email", "")
            kb = {"inline_keyboard": [
                [{"text": f"📋 OTP {code}", "copy_text": {"text": str(code)}, "style": "success"}],
                [{"text": f"📧 {email}", "copy_text": {"text": str(email)}, "style": "primary"}],
                [{"text": "🔄 Refresh", "callback_data": "mail_otp_refresh", "style": "primary"}],
            ]}
            edit_message(chat_id, msg_id, render_body_text(f"✅ OTP <code>{html.escape(str(code))}</code>\n📧 <code>{html.escape(email)}</code>"), reply_markup=kb)
        else:
            edit_message(chat_id, msg_id, render_body_text(f"❌ {html.escape(str(otp_result.get('error') or '')[:200])}"), reply_markup=_mail_otp_result_kb())
        return

    if data == "2fa_refresh":
        sess = _2fa_sessions.get(str(chat_id))
        if not sess or not sess.get("secret"):
            answer_callback(call["id"], "Session expired. ➕ New Key দিন।", show_alert=True)
            return
        ok, result = generate_2fa_code(sess.get("secret"))
        if not ok:
            answer_callback(call["id"], str(result)[:120], show_alert=True)
            return
        code = str(result.get("code") or "")
        remaining = int(result.get("remaining") or 0)
        label = str(sess.get("label") or "")
        answer_callback(call["id"], f"🔄 {code}")
        edit_message(
            chat_id, msg_id,
            render_body_text(_2fa_result_text(code, remaining, label)),
            reply_markup=_2fa_result_kb(code),
        )
        return

    if data == "2fa_new_key":
        _2fa_sessions.pop(str(chat_id), None)
        user_states[chat_id] = "awaiting_2fa_key"
        answer_callback(call["id"])
        edit_message(
            chat_id, msg_id,
            render_body_text("🔐 <b>2FA Generator</b>\n\nSecret key পাঠান (optional: <code>Label|SECRET</code>):"),
            reply_markup=get_cancel_kb(),
        )
        return

    # Store categories
    if data.startswith("store_cat_"):
        cat = data.replace("store_cat_", "", 1)
        edit_message(chat_id, msg_id, render_body_text(f"{category_icon(cat)} <b>{category_title(cat)}</b>"), reply_markup=store_category_keyboard(cat, chat_id))
        answer_callback(call["id"])
        return

    if data.startswith("store_view_"):
        name = data.replace("store_view_", "", 1)
        show_store_product(chat_id, msg_id, name, 1)
        answer_callback(call["id"])
        return

    if data.startswith("qty_plus_") or data.startswith("qty_minus_"):
        plus = data.startswith("qty_plus_")
        name = data.split("_", 2)[-1]
        q = int((temp_data.get(chat_id) or {}).get("qty", 1) or 1)
        max_q, stock, bal, price = _max_buy_qty(chat_id, name)
        if plus:
            q = min(q + 1, max_q) if max_q else q
        else:
            q = max(1, q - 1)
        temp_data.setdefault(chat_id, {})["qty"] = q
        show_store_product(chat_id, msg_id, name, q)
        answer_callback(call["id"])
        return

    if data.startswith("buy_confirm_"):
        name = data.replace("buy_confirm_", "", 1)
        p = store_products().get(name)
        saved_td = temp_data.get(chat_id) or {}
        try:
            q = max(1, int(saved_td.get("qty", 1) or 1))
        except Exception:
            q = 1
        if not p:
            answer_callback(call["id"], "❌ Product not found", show_alert=True)
            return
        ok_rl, rl_msg = check_buy_rate_limit(chat_id, name, q)
        if not ok_rl:
            answer_callback(call["id"], rl_msg, show_alert=True)
            return
        price = float(p.get("price", 0) or 0)
        total, promo_saving, used_promo = promo_discount(chat_id, name, q, price)
        bal = float(get_user(chat_id).get("balance", 0) or 0)
        if bal < total:
            answer_callback(call["id"], f"❌ Need {fmt_money(total, chat_id)}, have {fmt_money(bal, chat_id)}", show_alert=True)
            return
        stock = p.get("stock", []) or []
        if len(stock) < q:
            answer_callback(call["id"], "❌ Not enough stock", show_alert=True)
            return
        # Ask delivery format — charge only after user picks Message or File
        td = temp_data.setdefault(chat_id, {})
        td["qty"] = q
        td["product"] = name
        td["pending_buy"] = {"name": name, "qty": q, "total": total}
        choose_text = (
            f"🛒 <b>{html.escape(name)}</b>\n"
            f"🔢 Qty: <b>{q}</b>\n"
            f"💰 Total: <b>{fmt_money(total, chat_id)}</b>\n"
            + (f"🎟️ Promo: <b>-{fmt_money(promo_saving, chat_id)}</b>\n" if promo_saving > 0 else "")
            + "\n📦 ডেলিভারি ফরম্যাট বেছে নিন:"
        )
        kb = {"inline_keyboard": [
            [{"text": "💬 Message", "callback_data": "buy_mode_msg", "style": "primary"},
             {"text": "📄 File (CSV)", "callback_data": "buy_mode_file", "style": "success"}],
            [{"text": "❌ Cancel", "callback_data": "close_store", "style": "danger"}],
        ]}
        edit_message(chat_id, msg_id, render_body_text(choose_text), reply_markup=kb)
        answer_callback(call["id"])
        return

    if data in ("buy_mode_msg", "buy_mode_file"):
        mode = "msg" if data == "buy_mode_msg" else "file"
        td = temp_data.get(chat_id) or {}
        pending = td.get("pending_buy") or {}
        name = pending.get("name") or td.get("product")
        try:
            q = max(1, int(pending.get("qty") or td.get("qty") or 1))
        except Exception:
            q = 1
        p = store_products().get(name) if name else None
        if not p or not name:
            answer_callback(call["id"], "❌ Order expired. আবার চেষ্টা করুন।", show_alert=True)
            return
        ok_rl, rl_msg = check_buy_rate_limit(chat_id, name, q)
        if not ok_rl:
            answer_callback(call["id"], rl_msg, show_alert=True)
            return
        price = float(p.get("price", 0) or 0)
        total, promo_saving, used_promo = promo_discount(chat_id, name, q, price)
        bal = float(get_user(chat_id).get("balance", 0) or 0)
        if bal < total:
            answer_callback(call["id"], f"❌ Need {fmt_money(total, chat_id)}, have {fmt_money(bal, chat_id)}", show_alert=True)
            return
        stock = p.get("stock", []) or []
        if len(stock) < q:
            answer_callback(call["id"], "❌ Not enough stock", show_alert=True)
            return
        delivered = stock[:q]
        p["stock"] = stock[q:]
        update_balance(chat_id, -total)
        if used_promo:
            get_user(chat_id)["active_promo"] = None
            if db:
                bg(lambda: db.collection("users").document(str(chat_id)).set({"active_promo": None}, merge=True))
        record_buy_rate(chat_id, name, q)
        u = get_user(chat_id)
        u["total_orders"] = int(u.get("total_orders", 0)) + 1
        if db:
            try:
                db.collection("users").document(str(chat_id)).set({"total_orders": firestore.Increment(1)}, merge=True)
            except Exception:
                pass
        save_db()
        temp_data.pop(chat_id, None)
        user_states.pop(chat_id, None)
        answer_callback(call["id"], "✅ Order Successful!")
        safe_name = re.sub(r"[^\w\-]+", "_", str(name))[:40] or "product"
        order_id = "ORD-" + uuid.uuid4().hex[:6].upper()
        buyer_from = call.get("from") or {}
        buyer_name = " ".join(
            str(x).strip() for x in [buyer_from.get("first_name"), buyer_from.get("last_name")] if x
        ).strip() or str(buyer_from.get("username") or chat_id)
        log_channel = str(bot_settings.get("purchase_log_channel") or "").strip()
        if log_channel:
            try:
                total_bdt = float(total or 0)
                log_text = (
                    "💎 <b>NEW ORDER COMPLETED</b>\n"
                    "━━━━━━━━━━━━━━━━━━━━\n"
                    f"📦 Product: {html.escape(str(name))}\n"
                    f"💎 Quantity: {q} Pieces\n"
                    f"💎 Total Price: {total_bdt:g} BDT\n"
                    "💎 Status: Successful\n"
                    f"💎 Order ID: #{order_id}\n"
                    f"💎 Buyer: {html.escape(buyer_name)}"
                )
                result = send_message(log_channel, log_text)
                if not result.get("ok"):
                    print(f"⚠️ Purchase log channel send failed: {result}")
            except Exception as log_error:
                print(f"⚠️ Purchase log channel error: {log_error}")
        if mode == "msg":
            body, copy_kb, _oid = build_delivery(name, p, delivered, total)
            edit_message(chat_id, msg_id, render_body_text(body), reply_markup={"inline_keyboard": copy_kb} if copy_kb else None)
            send_message(chat_id, render_body_text("🏠 Main Menu"), reply_markup=main_menu(chat_id))
        else:
            edit_message(chat_id, msg_id, render_body_text(
                f"✅ Delivery!\n🧾 <code>{order_id}</code>\n📦 {html.escape(name)} x{q}\n💎 {fmt_money(total, chat_id)}\n📎 CSV attached."
            ))
            send_document(chat_id, f"{safe_name}_{q}pcs.csv", delivery_csv_text(p, delivered))
            send_message(chat_id, render_body_text("🏠 Main Menu"), reply_markup=main_menu(chat_id))
        return

    # Deposit method select — show configured payment details and rules first.
    if data.startswith("dep_method_"):
        method = data.replace("dep_method_", "", 1)
        methods = _deposit_methods()
        cfg = methods.get(method) or {}
        if not cfg or not cfg.get("on", True):
            answer_callback(call["id"], "এই পেমেন্ট মেথডটি এখন বন্ধ।", show_alert=True)
            return

        temp_data[chat_id] = {"method": method}
        user_states[chat_id] = "wait_dep_amount"
        mn, mx = _dep_method_limits(method)
        number = str(cfg.get("number") or "").strip()
        rules = str(cfg.get("rules") or "").strip()

        details = [
            f"{_dep_method_icon(method)} <b>{html.escape(method)} Payment</b>",
            "",
            f"📱 Payment Number: <code>{html.escape(number)}</code>" if number else "⚠️ এই মেথডের পেমেন্ট নাম্বার এখনো সেট করা হয়নি।",
        ]
        if rules:
            details.extend(["", "📝 <b>Payment Rules:</b>", html.escape(rules)])
        details.extend(["", f"💰 Amount পাঠান (৳{mn:g} – ৳{mx:g}):"])
        edit_message(chat_id, msg_id, render_body_text("\n".join(details)), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "deposit":
        edit_message(chat_id, msg_id, render_body_text("💎 Deposit method:"), reply_markup=deposit_user_keyboard())
        answer_callback(call["id"])
        return

    if data == "pf_back":
        edit_message(chat_id, msg_id, render_body_text(profile_text(chat_id)), reply_markup=profile_keyboard(chat_id))
        answer_callback(call["id"])
        return

    if data == "pf_lang":
        cur = get_lang(chat_id)
        kb = {"inline_keyboard": [
            [{"text": ("✅ " if cur == "en" else "") + "English", "callback_data": "pf_lang_en", "style": "primary"},
             {"text": ("✅ " if cur == "bn" else "") + "বাংলা", "callback_data": "pf_lang_bn", "style": "primary"}],
            [{"text": t("back", chat_id), "callback_data": "pf_back", "style": "danger"}],
        ]}
        edit_message(chat_id, msg_id, render_body_text(t("choose_lang", chat_id)), reply_markup=kb)
        answer_callback(call["id"])
        return

    if data in ("pf_lang_en", "pf_lang_bn"):
        set_user_pref(chat_id, "lang", "bn" if data.endswith("bn") else "en")
        edit_message(chat_id, msg_id, render_body_text(profile_text(chat_id)), reply_markup=profile_keyboard(chat_id))
        answer_callback(call["id"])
        # reply-keyboard labels only change when a new keyboard is sent
        send_message(chat_id, render_body_text(t("lang_changed", chat_id)), reply_markup=main_menu(chat_id))
        return

    if data == "pf_cur":
        cur = get_currency(chat_id)
        kb = {"inline_keyboard": [
            [{"text": ("✅ " if cur == "BDT" else "") + "BDT ৳", "callback_data": "pf_cur_bdt", "style": "primary"},
             {"text": ("✅ " if cur == "USDT" else "") + "USDT", "callback_data": "pf_cur_usdt", "style": "primary"}],
            [{"text": t("back", chat_id), "callback_data": "pf_back", "style": "danger"}],
        ]}
        edit_message(chat_id, msg_id, render_body_text(t("choose_cur", chat_id)), reply_markup=kb)
        answer_callback(call["id"])
        return

    if data in ("pf_cur_bdt", "pf_cur_usdt"):
        want_usdt = data.endswith("usdt")
        if want_usdt and float(bot_settings.get("usdt_rate", 0) or 0) <= 0:
            answer_callback(call["id"], t("usdt_not_set", chat_id), show_alert=True)
            return
        set_user_pref(chat_id, "currency", "USDT" if want_usdt else "BDT")
        edit_message(chat_id, msg_id, render_body_text(profile_text(chat_id)), reply_markup=profile_keyboard(chat_id))
        answer_callback(call["id"], t("cur_changed", chat_id))
        return

    if data == "store_my_balance":
        u = get_user(chat_id)
        answer_callback(call["id"], f"Balance: {fmt_money(u.get('balance', 0), chat_id)}", show_alert=True)
        return

    # Admin
    if data == "proxy_manage" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("🌐 <b>Product Management</b>"), reply_markup=proxy_admin_keyboard())
        answer_callback(call["id"])
        return

    if data == "proxy_add_product" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("Select category for new product:"), reply_markup={
            "inline_keyboard": [
                [{"text": "🔒 Proxy", "callback_data": "padd_cat_IP-PROXY", "style": "success"}],
                [{"text": "📧 Mail", "callback_data": "padd_cat_TRUSTED MAIL", "style": "success"}],
                [{"text": "🛡️ VPN", "callback_data": "padd_cat_PREMIUM VPN", "style": "success"}],
                [{"text": "🤖 Meta AI", "callback_data": "padd_cat_META AI", "style": "success"}],
                [{"text": "⬅️ Back", "callback_data": "proxy_manage", "style": "primary"}],
            ]
        })
        answer_callback(call["id"])
        return

    if data.startswith("padd_cat_") and is_admin(chat_id):
        cat = data.replace("padd_cat_", "", 1)
        user_states[chat_id] = "wait_for_new_product_name"
        temp_data[chat_id] = {"category": cat}
        edit_message(chat_id, msg_id, render_body_text(f"📝 Product name for <b>{html.escape(category_title(cat))}</b>:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "proxy_upload_csv" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("Select product to upload stock:"), reply_markup=proxy_picker("pup", None))
        answer_callback(call["id"])
        return

    if data.startswith("pup_") and is_admin(chat_id):
        name = data.replace("pup_", "", 1)
        if name not in store_products():
            answer_callback(call["id"], "Not found", show_alert=True)
            return
        user_states[chat_id] = "wait_proxy_csv"
        temp_data[chat_id] = {"product": name}
        cat = store_products()[name].get("category", "")
        edit_message(chat_id, msg_id, render_body_text(f"📤 Upload CSV for <b>{html.escape(name)}</b>\n\n{csv_upload_hint(cat)}"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "admin_home" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("🕹 <b>Admin Panel</b>"), reply_markup=admin_panel_keyboard())
        answer_callback(call["id"])
        return

    if data == "ref_settings" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text(referral_settings_text()), reply_markup=referral_settings_keyboard())
        answer_callback(call["id"])
        return

    if data == "ref_toggle" and is_admin(chat_id):
        bot_settings["ref_on"] = not bot_settings.get("ref_on", True)
        save_db()
        save_local_db(force=True)
        edit_message(chat_id, msg_id, render_body_text(referral_settings_text()), reply_markup=referral_settings_keyboard())
        answer_callback(call["id"], "ON" if bot_settings["ref_on"] else "OFF")
        return

    if data in ("ref_set_bonus", "ref_set_percent") and is_admin(chat_id):
        user_states[chat_id] = "wait_ref_bonus" if data == "ref_set_bonus" else "wait_ref_percent"
        prompt = "🎁 নতুন Join Bonus (৳) পাঠান:" if data == "ref_set_bonus" else "💸 নতুন Deposit Commission (%) পাঠান (0–100):"
        edit_message(chat_id, msg_id, render_body_text(prompt), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "cur_settings" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text(usdt_settings_text()), reply_markup=usdt_settings_keyboard())
        answer_callback(call["id"])
        return

    if data == "cur_set_rate" and is_admin(chat_id):
        user_states[chat_id] = "wait_usdt_rate"
        edit_message(chat_id, msg_id, render_body_text("💱 1 USDT = কত টাকা (BDT)? সংখ্যা পাঠান (বন্ধ করতে 0):"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "um_manage_balance" and is_admin(chat_id):
        user_states[chat_id] = "wait_for_um_bal_uid"
        edit_message(chat_id, msg_id, render_body_text("📝 User ID পাঠান (Manage Balance):"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "deposit_settings" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("💳 <b>Deposit Settings</b>"), reply_markup=deposit_settings_keyboard())
        answer_callback(call["id"])
        return

    if data == "deposit_requests" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("📋 <b>Deposit Requests</b>"), reply_markup=deposit_requests_keyboard())
        answer_callback(call["id"])
        return

    if data == "sell24_settings" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("🛍️ <b>SELL24 Settings</b>"), reply_markup=sell24_settings_keyboard())
        answer_callback(call["id"])
        return

    # SELL24 buy shortcuts
    if data.startswith("s24_view_"):
        key = data.replace("s24_view_", "", 1)
        sell24_product_detail(chat_id, msg_id, key, 1)
        answer_callback(call["id"])
        return

    if data.startswith("s24_buy_"):
        key = data.replace("s24_buy_", "", 1)
        qty = int((temp_data.get(chat_id) or {}).get("s24_qty", 1) or 1)
        try:
            sell24_buy_one(chat_id, msg_id, key, qty)
        except Exception as e:
            answer_callback(call["id"], str(e)[:100], show_alert=True)
        return

    # ========== FIXED / NEW ADMIN HANDLERS ==========
    if data == "back_to_admin" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("🕹 <b>Admin Panel</b>"), reply_markup=admin_panel_keyboard())
        answer_callback(call["id"])
        return

    if data == "proxy_menu_upload" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("📤 <b>Upload Stock</b>\nক্যাটাগরি বেছে নিন:"), reply_markup=proxy_upload_keyboard())
        answer_callback(call["id"])
        return

    if data.startswith("proxy_up_") and is_admin(chat_id):
        cat = data.replace("proxy_up_", "", 1)
        user_states[chat_id] = "wait_for_new_product_name"
        temp_data[chat_id] = {"category": cat}
        edit_message(chat_id, msg_id, render_body_text(
            f"📝 Product name for <b>{html.escape(category_title(cat))}</b>:\n"
            f"(নতুন প্রোডাক্ট তৈরি হবে, তারপর CSV আপলোড)"
        ), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "proxy_menu_delete" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("🗑️ <b>Delete Product</b>\nক্যাটাগরি বেছে নিন:"), reply_markup=proxy_delete_keyboard())
        answer_callback(call["id"])
        return

    if data.startswith("proxy_delcat_") and is_admin(chat_id):
        cat = data.replace("proxy_delcat_", "", 1)
        edit_message(chat_id, msg_id, render_body_text(f"🗑️ Delete from <b>{html.escape(category_title(cat))}</b>:"),
                     reply_markup=proxy_picker("pdel", cat))
        answer_callback(call["id"])
        return

    if data.startswith("pdel_") and is_admin(chat_id):
        name = data.replace("pdel_", "", 1)
        if name in store_products():
            del store_products()[name]
            # also clear buy limit
            limits = bot_settings.setdefault("product_buy_limits", {})
            limits.pop(name, None)
            save_db()
            answer_callback(call["id"], f"Deleted {name}", show_alert=True)
            edit_message(chat_id, msg_id, render_body_text(f"✅ Deleted: <b>{html.escape(name)}</b>"),
                         reply_markup=proxy_delete_keyboard())
        else:
            answer_callback(call["id"], "Not found", show_alert=True)
        return

    if data == "proxy_menu_mailkini" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("🛡️ <b>MailKini Settings</b>"), reply_markup=proxy_mailkini_keyboard())
        answer_callback(call["id"])
        return

    if data == "proxy_menu_stock" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("📦 <b>Stock Update</b>"), reply_markup=proxy_stock_keyboard())
        answer_callback(call["id"])
        return

    if data == "proxy_menu_deposit" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("💰 <b>Deposit</b>"), reply_markup=deposit_proxy_keyboard())
        answer_callback(call["id"])
        return

    if data == "proxy_toggle" and is_admin(chat_id):
        bot_settings["buy_product_on"] = not bot_settings.get("buy_product_on", True)
        save_db()
        edit_message(chat_id, msg_id, render_body_text("📦 <b>Stock Update</b>"), reply_markup=proxy_stock_keyboard())
        answer_callback(call["id"], "ON" if bot_settings["buy_product_on"] else "OFF")
        return

    if data == "proxy_edit_price" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("✏️ Select product to edit price:"), reply_markup=proxy_picker("peditprice", None))
        answer_callback(call["id"])
        return

    if data.startswith("peditprice_") and is_admin(chat_id):
        name = data.replace("peditprice_", "", 1)
        if name not in store_products():
            answer_callback(call["id"], "Not found", show_alert=True)
            return
        user_states[chat_id] = "wait_edit_price"
        temp_data[chat_id] = {"product": name}
        cur = float(store_products()[name].get("price", 0) or 0)
        edit_message(chat_id, msg_id, render_body_text(
            f"💰 Current price of <b>{html.escape(name)}</b>: ৳{cur:g}\nনতুন দাম পাঠান:"
        ), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "proxy_unused_stock" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("📥 Select product to download unused stock:"), reply_markup=proxy_picker("pdlstock", None))
        answer_callback(call["id"])
        return

    if data.startswith("pdlstock_") and is_admin(chat_id):
        name = data.replace("pdlstock_", "", 1)
        p = store_products().get(name)
        if not p:
            answer_callback(call["id"], "Not found", show_alert=True)
            return
        stock = p.get("stock") or []
        if not stock:
            answer_callback(call["id"], "Empty stock", show_alert=True)
            return
        answer_callback(call["id"], "Sending…")
        send_document(chat_id, f"{re.sub(r'[^a-zA-Z0-9_-]+', '_', name)[:40]}_stock.csv", delivery_csv_text(p, stock))
        return

    # Buy rate limit
    if data == "proxy_buy_limit" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text(
            "⏱ <b>Buy Limit</b>\nপ্রোডাক্ট সিলেক্ট করুন (প্রতি ইউজার কত মিনিটে কত পিস):"
        ), reply_markup=proxy_picker("plimit", None))
        answer_callback(call["id"])
        return

    if data.startswith("plimit_") and is_admin(chat_id):
        name = data.replace("plimit_", "", 1)
        if name not in store_products():
            answer_callback(call["id"], "Not found", show_alert=True)
            return
        mins, maxq = _product_limit_cfg(name)
        user_states[chat_id] = "wait_buy_limit"
        temp_data[chat_id] = {"product": name}
        edit_message(chat_id, msg_id, render_body_text(
            f"⏱ Limit for <b>{html.escape(name)}</b>\n"
            f"Current: <b>{maxq or 0}</b> pcs / <b>{mins or 0}</b> min\n\n"
            f"ফরম্যাট: <code>minutes max_qty</code>\n"
            f"উদাহরণ: <code>5 20</code> = ৫ মিনিটে ২০ পিস\n"
            f"বন্ধ করতে: <code>0 0</code>"
        ), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    # Deposit toggles / settings handlers
    if data == "dep_toggle" and is_admin(chat_id):
        bot_settings["deposit_on"] = not bot_settings.get("deposit_on", True)
        save_db()
        edit_message(chat_id, msg_id, render_body_text("💳 <b>Deposit Settings</b>"), reply_markup=deposit_settings_keyboard())
        answer_callback(call["id"], "ON" if bot_settings["deposit_on"] else "OFF")
        return

    if data == "dep_set_min" and is_admin(chat_id):
        user_states[chat_id] = "wait_dep_min"
        edit_message(chat_id, msg_id, render_body_text("💰 Default Min Deposit (৳) পাঠান:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "dep_set_max" and is_admin(chat_id):
        user_states[chat_id] = "wait_dep_max"
        edit_message(chat_id, msg_id, render_body_text("💰 Default Max Deposit (৳) পাঠান:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data.startswith("dep_tog_") and is_admin(chat_id):
        method = data.replace("dep_tog_", "", 1)
        methods = _deposit_methods()
        if method in methods:
            methods[method]["on"] = not methods[method].get("on", True)
            save_db()
        edit_message(chat_id, msg_id, render_body_text("💳 <b>Deposit Settings</b>"), reply_markup=deposit_settings_keyboard())
        answer_callback(call["id"])
        return

    if data.startswith("dep_num_") and is_admin(chat_id):
        method = data.replace("dep_num_", "", 1)
        user_states[chat_id] = "wait_dep_number"
        temp_data[chat_id] = {"method": method}
        edit_message(chat_id, msg_id, render_body_text(f"📱 {html.escape(method)} নাম্বার পাঠান:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data.startswith("dep_rules_") and is_admin(chat_id):
        method = data.replace("dep_rules_", "", 1)
        user_states[chat_id] = "wait_dep_rules"
        temp_data[chat_id] = {"method": method}
        edit_message(chat_id, msg_id, render_body_text(f"📝 {html.escape(method)} rules পাঠান:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data.startswith("dep_del_") and is_admin(chat_id):
        method = data.replace("dep_del_", "", 1)
        methods = _deposit_methods()
        if method in methods:
            del methods[method]
            save_db()
        edit_message(chat_id, msg_id, render_body_text("💳 <b>Deposit Settings</b>"), reply_markup=deposit_settings_keyboard())
        answer_callback(call["id"], "Deleted")
        return

    if data == "dep_add_method" and is_admin(chat_id):
        user_states[chat_id] = "wait_dep_add_method"
        edit_message(chat_id, msg_id, render_body_text("➕ নতুন পেমেন্ট মেথডের নাম পাঠান (যেমন: Upay):"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data.startswith("dep_lim_") and is_admin(chat_id):
        method = data.replace("dep_lim_", "", 1)
        user_states[chat_id] = "wait_dep_method_limit"
        temp_data[chat_id] = {"method": method}
        mn, mx = _dep_method_limits(method)
        edit_message(chat_id, msg_id, render_body_text(
            f"💰 {html.escape(method)} limit\nCurrent: ৳{mn:g} – ৳{mx:g}\n"
            f"ফরম্যাট: <code>min max</code>\nউদাহরণ: <code>50 5000</code>\n0 0 = global default"
        ), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "dep_requests" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("📋 <b>Deposit Requests</b>"), reply_markup=deposit_requests_keyboard())
        answer_callback(call["id"])
        return

    if data == "dep_settings" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("💳 <b>Deposit Settings</b>"), reply_markup=deposit_settings_keyboard())
        answer_callback(call["id"])
        return

    if data.startswith("dep_list_") and is_admin(chat_id):
        st = data.replace("dep_list_", "", 1)
        st = None if st == "all" else st
        edit_message(chat_id, msg_id, render_body_text(f"📋 Deposit: <b>{(st or 'all').title()}</b>"),
                     reply_markup=deposit_list_keyboard(status=st))
        answer_callback(call["id"])
        return

    if data.startswith("dep_view_") and is_admin(chat_id):
        doc_id = data.replace("dep_view_", "", 1)
        if db:
            d = db.collection("deposit_requests").document(doc_id).get()
            if d.exists:
                x = d.to_dict() or {}
                edit_message(chat_id, msg_id, _dep_request_text(x), reply_markup=deposit_request_keyboard(doc_id, x.get("status", "pending")))
            else:
                answer_callback(call["id"], "Not found", show_alert=True)
                return
        answer_callback(call["id"])
        return

    if data == "dep_search_txid" and is_admin(chat_id):
        user_states[chat_id] = "wait_dep_search_txid"
        edit_message(chat_id, msg_id, render_body_text("🔍 TXID পাঠান:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "dep_search_uid" and is_admin(chat_id):
        user_states[chat_id] = "wait_dep_search_uid"
        edit_message(chat_id, msg_id, render_body_text("🔍 User ID পাঠান:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "set_deposit_group" and is_admin(chat_id):
        user_states[chat_id] = "wait_deposit_group"
        current = bot_settings.get("deposit_group") or "Not set"
        edit_message(chat_id, msg_id, render_body_text(
            f"💰 <b>Deposit Admin Group</b>\nCurrent: <code>{html.escape(str(current))}</code>\n\nAdmin group-এর numeric Supergroup ID পাঠান (সাধারণত -100 দিয়ে শুরু)। বটকে গ্রুপে যোগ করে message পাঠানোর permission দিন।"
        ), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    # Support link
    if data == "set_support_link" and is_admin(chat_id):
        user_states[chat_id] = "wait_support_link"
        cur = bot_settings.get("support_link") or ""
        edit_message(chat_id, msg_id, render_body_text(
            f"☎️ Current: <code>{html.escape(cur)}</code>\n\nনতুন support link পাঠান:"
        ), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "set_purchase_log_channel" and is_admin(chat_id):
        user_states[chat_id] = "wait_purchase_log_channel"
        current = bot_settings.get("purchase_log_channel") or "Not set"
        edit_message(chat_id, msg_id, render_body_text(
            f"🧾 <b>Purchase Log Channel</b>\nCurrent: <code>{html.escape(str(current))}</code>\n\nচ্যানেলের @username, -100... ID অথবা public t.me link পাঠান।\nবটকে চ্যানেলে Admin করে Post Messages permission দিন।"
        ), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    # Broadcast
    if data == "bc_start" and is_admin(chat_id):
        user_states[chat_id] = "wait_broadcast"
        edit_message(chat_id, msg_id, render_body_text(
            "📢 <b>Broadcast</b>\n\nসব ইউজারকে যে মেসেজ পাঠাবেন সেটা লিখুন (HTML ok):"
        ), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    # User management panel
    if data == "um_panel" and is_admin(chat_id):
        kb = {"inline_keyboard": [
            [{"text": "💰 Manage Balance", "callback_data": "um_manage_balance", "style": "primary"}],
            [{"text": "🚫 Ban User", "callback_data": "um_ban", "style": "danger"},
             {"text": "✅ Unban User", "callback_data": "um_unban", "style": "success"}],
            [{"text": "🗑 Delete User (Firestore)", "callback_data": "um_delete", "style": "danger"}],
            [{"text": "⬅️ Back", "callback_data": "admin_home", "style": "primary"}],
        ]}
        edit_message(chat_id, msg_id, render_body_text("👤 <b>User Management</b>"), reply_markup=kb)
        answer_callback(call["id"])
        return

    if data == "um_ban" and is_admin(chat_id):
        user_states[chat_id] = "wait_um_ban"
        edit_message(chat_id, msg_id, render_body_text("🚫 Ban করতে User ID পাঠান:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "um_unban" and is_admin(chat_id):
        user_states[chat_id] = "wait_um_unban"
        edit_message(chat_id, msg_id, render_body_text("✅ Unban করতে User ID পাঠান:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "um_delete" and is_admin(chat_id):
        user_states[chat_id] = "wait_um_delete"
        edit_message(chat_id, msg_id, render_body_text(
            "🗑 <b>Delete User</b>\nFirestore থেকে ইউজার ডিলিট হবে। User ID পাঠান:"
        ), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    # Admin management
    if data == "adm_mgmt" and is_admin(chat_id):
        admins = bot_settings.get("admins") or []
        lines = ["👮 <b>Admin Management</b>\n"]
        for a in admins:
            lines.append(f"• <code>{a}</code>")
        kb = {"inline_keyboard": [
            [{"text": "➕ Add Admin", "callback_data": "adm_add", "style": "success"}],
            [{"text": "➖ Remove Admin", "callback_data": "adm_remove", "style": "danger"}],
            [{"text": "⬅️ Back", "callback_data": "admin_home", "style": "primary"}],
        ]}
        edit_message(chat_id, msg_id, render_body_text("\n".join(lines)), reply_markup=kb)
        answer_callback(call["id"])
        return

    if data == "adm_add" and is_admin(chat_id):
        user_states[chat_id] = "wait_adm_add"
        edit_message(chat_id, msg_id, render_body_text("➕ নতুন Admin এর User ID পাঠান:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "adm_remove" and is_admin(chat_id):
        user_states[chat_id] = "wait_adm_remove"
        edit_message(chat_id, msg_id, render_body_text("➖ রিমুভ করতে Admin User ID পাঠান:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    # Force Join settings
    if data == "fj_settings" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text(force_join_settings_text()), reply_markup=force_join_settings_keyboard())
        answer_callback(call["id"])
        return

    if data == "fj_toggle" and is_admin(chat_id):
        bot_settings["fj_on"] = not bot_settings.get("fj_on", False)
        save_db()
        edit_message(chat_id, msg_id, render_body_text(force_join_settings_text()), reply_markup=force_join_settings_keyboard())
        answer_callback(call["id"], "ON" if bot_settings["fj_on"] else "OFF")
        return

    if data == "fj_add" and is_admin(chat_id):
        user_states[chat_id] = "wait_fj_add"
        edit_message(chat_id, msg_id, render_body_text(
            "➕ Channel যোগ করুন\n\n"
            "ফরম্যাট:\n<code>@channel_username</code>\n"
            "বা: <code>-100xxxxxxxxxx|https://t.me/+invite</code>\n"
            "বা: <code>@channel|https://t.me/channel|Title</code>"
        ), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data.startswith("fj_del_") and is_admin(chat_id):
        try:
            idx = int(data.replace("fj_del_", "", 1))
            chs = list(_fj_channels())
            if 0 <= idx < len(chs):
                chs.pop(idx)
                bot_settings["fj_channels"] = chs
                save_db()
        except Exception:
            pass
        edit_message(chat_id, msg_id, render_body_text(force_join_settings_text()), reply_markup=force_join_settings_keyboard())
        answer_callback(call["id"], "Removed")
        return

    if data == "fj_recheck":
        ok_fj, missing = check_force_join(chat_id)
        if ok_fj:
            edit_message(chat_id, msg_id, render_body_text("✅ সব চ্যানেলে জয়েন করা আছে। এখন বট ব্যবহার করতে পারেন।"))
            send_message(chat_id, render_body_text(t("welcome", chat_id)), reply_markup=main_menu(chat_id))
        else:
            edit_message(chat_id, msg_id, render_body_text(
                "❌ এখনো সব চ্যানেলে জয়েন করেননি। নিচের বাটনগুলোতে জয়েন করুন:"
            ), reply_markup=force_join_keyboard(missing))
        answer_callback(call["id"])
        return

    # MailKini handlers (basic)
    if data == "mkvpn_visibility_toggle" and is_admin(chat_id):
        bot_settings["mailkini_vpn_visible"] = not bot_settings.get("mailkini_vpn_visible", True)
        save_db()
        edit_message(chat_id, msg_id, render_body_text("🛡️ <b>MailKini Settings</b>"), reply_markup=proxy_mailkini_keyboard())
        answer_callback(call["id"])
        return

    if data == "mkvpn_price_list" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("🛡️ <b>VPN Price</b>"), reply_markup=mailkini_price_picker())
        answer_callback(call["id"])
        return

    if data.startswith("mkvpn_price_") and is_admin(chat_id):
        pid = data.replace("mkvpn_price_", "", 1)
        user_states[chat_id] = "wait_mkvpn_price"
        temp_data[chat_id] = {"mk_pid": pid}
        edit_message(chat_id, msg_id, render_body_text(f"💰 VPN product <code>{html.escape(pid)}</code> এর নতুন দাম (৳) পাঠান:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "mkvpn_hide_list" and is_admin(chat_id):
        try:
            products = mailkini_vpn_products(force=False)
        except Exception:
            products = []
        edit_message(chat_id, msg_id, render_body_text("👁️ Hide VPN Items"), reply_markup=mailkini_vpn_hide_keyboard(products))
        answer_callback(call["id"])
        return

    if data.startswith("mkvpn_hide_tog_") and is_admin(chat_id):
        pid = data.replace("mkvpn_hide_tog_", "", 1)
        hidden = bot_settings.setdefault("mailkini_hidden_vpn_ids", [])
        if pid in hidden:
            hidden.remove(pid)
        else:
            hidden.append(pid)
        save_db()
        try:
            products = mailkini_vpn_products(force=False)
        except Exception:
            products = []
        edit_message(chat_id, msg_id, render_body_text("👁️ Hide VPN Items"), reply_markup=mailkini_vpn_hide_keyboard(products))
        answer_callback(call["id"])
        return

    if data == "mkproxy_add_list" and is_admin(chat_id):
        try:
            products = mailkini_proxy_products(force=True)
        except Exception as e:
            products = []
            answer_callback(call["id"], str(e)[:80], show_alert=True)
        edit_message(chat_id, msg_id, render_body_text("➕ MailKini Proxy Add"), reply_markup=mailkini_proxy_add_keyboard(products))
        answer_callback(call["id"])
        return

    if data == "mkproxy_del_list" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("🗑️ Delete MailKini Proxy"), reply_markup=mailkini_proxy_del_keyboard())
        answer_callback(call["id"])
        return

    # SELL24 extra toggles
    if data == "sell24_toggle" and is_admin(chat_id):
        bot_settings["sell24_enabled"] = not bot_settings.get("sell24_enabled", False)
        save_db()
        edit_message(chat_id, msg_id, render_body_text("🛍️ <b>SELL24 Settings</b>"), reply_markup=sell24_settings_keyboard())
        answer_callback(call["id"])
        return

    if data == "sell24_visibility_toggle" and is_admin(chat_id):
        bot_settings["sell24_store_visible"] = not bot_settings.get("sell24_store_visible", True)
        save_db()
        edit_message(chat_id, msg_id, render_body_text("🛍️ <b>SELL24 Settings</b>"), reply_markup=sell24_settings_keyboard())
        answer_callback(call["id"])
        return

    if data == "s24_add_menu" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("➕ SELL24 Add Product — category:"), reply_markup=sell24_add_category_keyboard())
        answer_callback(call["id"])
        return

    if data.startswith("s24_add_cat_") and is_admin(chat_id):
        cat = data.replace("s24_add_cat_", "", 1)
        edit_message(chat_id, msg_id, render_body_text(f"➕ Add from <b>{html.escape(cat)}</b>:"), reply_markup=sell24_add_list_keyboard(cat))
        answer_callback(call["id"])
        return

    if data.startswith("s24_add_pick_") and is_admin(chat_id):
        pid = data.replace("s24_add_pick_", "", 1)
        added = bot_settings.setdefault("sell24_added_products", {})
        if isinstance(added, list):
            added = {str(x): {} for x in added}
            bot_settings["sell24_added_products"] = added
        if pid in added:
            del added[pid]
            answer_callback(call["id"], "Removed")
        else:
            name = pid
            try:
                found = False
                for p in sell24_products(force=False):
                    if str(p.get("id") or p.get("slug") or "") == pid:
                        name = str(p.get("name") or pid)
                        found = True
                        break
                if not found and pid.startswith("svc:"):
                    service_type = pid.split(":")[1]
                    for p in sell24_service_variants(service_type, force=False):
                        if str(p.get("id")) == pid:
                            name = str(p.get("name") or pid)
                            break
            except Exception:
                pass
            added[pid] = {"name": name}
            answer_callback(call["id"], "Added")
        save_db()
        return

    if data == "s24_del_list" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("🗑️ Delete SELL24 Product"), reply_markup=sell24_delete_list_keyboard())
        answer_callback(call["id"])
        return

    if data.startswith("s24_del_do_") and is_admin(chat_id):
        pid = data.replace("s24_del_do_", "", 1)
        added = bot_settings.setdefault("sell24_added_products", {})
        if isinstance(added, dict):
            added.pop(pid, None)
        save_db()
        edit_message(chat_id, msg_id, render_body_text("🗑️ Delete SELL24 Product"), reply_markup=sell24_delete_list_keyboard())
        answer_callback(call["id"], "Deleted")
        return

    if data == "s24_price_list" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("💰 SELL24 Prices"), reply_markup=sell24_price_picker())
        answer_callback(call["id"])
        return

    if data.startswith("s24_price_") and is_admin(chat_id):
        pid = data.replace("s24_price_", "", 1)
        user_states[chat_id] = "wait_s24_price"
        temp_data[chat_id] = {"s24_pid": pid}
        edit_message(chat_id, msg_id, render_body_text(f"💰 Price for <code>{html.escape(pid)}</code> (৳) পাঠান (0 = use markup):"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "s24_hide_list" and is_admin(chat_id):
        edit_message(chat_id, msg_id, render_body_text("👁️ Hide SELL24 Products"), reply_markup=sell24_hide_keyboard())
        answer_callback(call["id"])
        return

    if data.startswith("s24_hide_tog_") and is_admin(chat_id):
        pid = data.replace("s24_hide_tog_", "", 1)
        hidden = bot_settings.setdefault("sell24_hidden_products", [])
        if pid in [str(x) for x in hidden]:
            bot_settings["sell24_hidden_products"] = [x for x in hidden if str(x) != pid]
        else:
            hidden.append(pid)
        save_db()
        edit_message(chat_id, msg_id, render_body_text("👁️ Hide SELL24 Products"), reply_markup=sell24_hide_keyboard())
        answer_callback(call["id"])
        return

    if data == "s24_markup_set" and is_admin(chat_id):
        user_states[chat_id] = "wait_s24_markup"
        cur = float(bot_settings.get("sell24_markup_percent", 10) or 0)
        edit_message(chat_id, msg_id, render_body_text(f"📊 Current markup: {cur:g}%\nনতুন % পাঠান:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data == "buy_product":
        edit_message(chat_id, msg_id, render_body_text("🛒 <b>Buy Product</b>"), reply_markup=store_inline_keyboard())
        answer_callback(call["id"])
        return

    if data.startswith("store_product_"):
        name = data.replace("store_product_", "", 1)
        temp_data.setdefault(chat_id, {})["qty"] = 1
        temp_data[chat_id]["product"] = name
        temp_data[chat_id]["product_detail_msg_id"] = msg_id
        show_store_product(chat_id, msg_id, name, 1)
        answer_callback(call["id"])
        return

    if data.startswith("qty_inc_") or data.startswith("qty_dec_"):
        name = data.split("_", 2)[-1]
        q = int((temp_data.get(chat_id) or {}).get("qty", 1) or 1)
        max_q, stock, bal, price = _max_buy_qty(chat_id, name)
        if data.startswith("qty_inc_"):
            q = min(q + 1, max_q) if max_q else q + 1
        else:
            q = max(1, q - 1)
        temp_data.setdefault(chat_id, {})["qty"] = q
        show_store_product(chat_id, msg_id, name, q)
        answer_callback(call["id"])
        return

    if data.startswith("qty_custom_"):
        name = data.replace("qty_custom_", "", 1)
        user_states[chat_id] = "wait_store_custom_qty"
        temp_data.setdefault(chat_id, {})["product"] = name
        temp_data[chat_id]["product_detail_msg_id"] = msg_id
        edit_message(chat_id, msg_id, render_body_text("✏️ Quantity পাঠান:"), reply_markup=get_cancel_kb())
        answer_callback(call["id"])
        return

    if data.startswith("s24_product_"):
        key = data.replace("s24_product_", "", 1)
        try:
            sell24_product_detail(chat_id, msg_id, key, 1)
        except Exception as e:
            answer_callback(call["id"], str(e)[:100], show_alert=True)
            return
        answer_callback(call["id"])
        return

    if data == "s24_store_refresh":
        show_sell24_store(chat_id, msg_id, force=True)
        answer_callback(call["id"])
        return

    if data.startswith("s24_qty_inc_") or data.startswith("s24_qty_dec_"):
        pid = data.split("_", 3)[-1]
        q = int((temp_data.get(chat_id) or {}).get("s24_qty", 1) or 1)
        if "inc" in data:
            q += 1
        else:
            q = max(1, q - 1)
        try:
            sell24_product_detail(chat_id, msg_id, pid, q)
        except Exception as e:
            answer_callback(call["id"], str(e)[:80], show_alert=True)
            return
        answer_callback(call["id"])
        return

    if data == "dummy_alert":
        answer_callback(call["id"])
        return

    answer_callback(call["id"])


def start_health_server():
    """Tiny web server so Render 'Web Service' sees an open port (also usable for uptime pings)."""
    try:
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
        port = int(os.getenv("PORT", "10000"))

        class _Health(BaseHTTPRequestHandler):
            def _ok(self, body=True):
                self.send_response(200)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.end_headers()
                if body:
                    self.wfile.write(b"OK")
            def do_GET(self):
                self._ok()
            def do_HEAD(self):
                self._ok(body=False)
            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("0.0.0.0", port), _Health)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f"🌐 Health server on port {port}")
    except Exception as e:
        print(f"⚠️ Health server not started: {e}")
    threading.Thread(target=_keep_alive, daemon=True).start()

def _keep_alive():
    """Render free Web Services sleep after ~15 min without incoming traffic.
    Ping our own public URL (Render sets RENDER_EXTERNAL_URL) so the bot stays awake."""
    url = os.getenv("RENDER_EXTERNAL_URL", "").strip()
    if not url:
        return
    try:
        every = max(1.0, float(os.getenv("KEEPALIVE_SECONDS", "300")))
    except ValueError:
        every = 300.0
    print(f"♻️ Keep-alive ping every {every:g}s -> {url}")
    time.sleep(min(60.0, every))
    while True:
        try:
            requests.get(url, timeout=15)
        except Exception:
            pass
        time.sleep(every)

def main():
    global BOT_USERNAME
    start_health_server()
    res = api_call("getMe", timeout=10)
    if res.get("ok"):
        BOT_USERNAME = res["result"]["username"]
    print(f"🛒 Product Store Bot starting... @{BOT_USERNAME}")
    executor = ThreadPoolExecutor(max_workers=64)
    offset = None
    fails = 0
    while True:
        try:
            payload = {"timeout": 25, "limit": 100, "allowed_updates": ["message", "callback_query"]}
            if offset is not None:
                payload["offset"] = offset
            updates = api_call("getUpdates", payload, timeout=40)
            if not updates or not updates.get("ok"):
                fails += 1
                time.sleep(min(0.5 * fails, 5))      # back off instead of hammering Telegram
                continue
            fails = 0
            for update in updates.get("result", []):
                offset = update["update_id"] + 1
                if "callback_query" in update:
                    executor.submit(handle_callback, update["callback_query"])
                elif "message" in update:
                    executor.submit(handle_message, update["message"])
        except Exception as e:
            print(f"⚠️ Polling error: {e}")
            time.sleep(1)

if __name__ == "__main__":
    main()
