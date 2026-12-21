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
}

FS_KEYS = [
    "admins", "withdraw_on", "min_withdraw", "buy_product_on", "store_products",
    "mailkini_price_overrides", "sell24_enabled", "sell24_store_visible",
    "sell24_markup_percent", "sell24_hidden_products", "sell24_price_overrides",
    "sell24_added_products", "deposit_on", "deposit_min", "deposit_max",
    "deposit_methods", "w_methods", "w_group", "fj_on", "fj_channels", "support_link",
    "ref_on", "ref_join_bonus", "ref_deposit_percent", "usdt_rate",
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

def send_message(chat_id, text, reply_markup=None, parse_mode="HTML"):
    payload = {"chat_id": chat_id, "text": text, "parse_mode": parse_mode, "disable_web_page_preview": True}
    if reply_markup:
        payload["reply_markup"] = reply_markup
    return api_call("sendMessage", payload)

def edit_message(chat_id, message_id, text, reply_markup=None, parse_mode="HTML"):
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

def register_user_local(uid):
    uid_str = str(uid)
    if uid_str not in all_known_users:
        all_known_users.add(uid_str)

_USER_DEFAULTS = {"balance": 0.0, "deposit_balance": 0.0, "reward_balance": 0.0,
                  "referral_balance": 0.0, "total_orders": 0, "banned": False}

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
    "BUY_PROXY": ("🌐 Buy Proxy", "🌐 প্রক্সি কিনুন"),
    "BUY_VPN":   ("🛡️ Buy VPN", "🛡️ ভিপিএন কিনুন"),
    "BUY_META":  ("🤖 Buy Meta AI", "🤖 মেটা এআই কিনুন"),
    "BUY_MAIL":  ("📧 Buy Mail", "📧 মেইল কিনুন"),
    "PROFILE":   ("👤 My Profile", "👤 আমার প্রোফাইল"),
    "DEPOSIT":   ("💎 Deposit", "💎 ডিপোজিট"),
    "GEN_2FA":   ("🛡️ Get 2FA", "🛡️ 2FA নিন"),
    "MAIL_OTP":  ("🛡️ Get Mail otp", "🛡️ মেইল OTP নিন"),
    "GET_CODE":  ("🛡️ Get Code", "🛡️ কোড নিন"),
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
        [{"text": M("BUY_PROXY"), "style": "primary"}, {"text": M("BUY_VPN"), "style": "success"}],
        [{"text": M("BUY_META"), "style": "success"}, {"text": M("BUY_MAIL"), "style": "success"}],
        [{"text": M("PROFILE"), "style": "primary"}, {"text": M("DEPOSIT"), "style": "primary"}],
        [{"text": M("GEN_2FA"), "style": "primary"}, {"text": M("MAIL_OTP"), "style": "primary"}],
        [{"text": M("GET_CODE"), "style": "danger"}, {"text": M("SUPPORT"), "style": "primary"}],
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
        [{"text": "🌐 Product Management", "callback_data": "proxy_manage", "style": "success"}],
        [{"text": "💰 Manage Balance", "callback_data": "um_manage_balance", "style": "primary"}],
        [{"text": "💳 Deposit Settings", "callback_data": "deposit_settings", "style": "primary"}],
        [{"text": "📋 Deposit Requests", "callback_data": "deposit_requests", "style": "success"}],
        [{"text": "🛍️ SELL24 Settings", "callback_data": "sell24_settings", "style": "primary"}],
        [{"text": "🎁 Referral Settings", "callback_data": "ref_settings", "style": "primary"}],
        [{"text": "💱 USDT Price", "callback_data": "cur_settings", "style": "primary"}],
        [{"text": "Close", "callback_data": "close_msg", "style": "danger"}],
    ]}




def record_daily_stat(user_id, stat_key, amount=1):
    return

def custom_button_rows(key):
    return []

def forward_button_rows(group):
    return []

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
    """মূল স্টোর মেনু: আগের সব ক্যাটাগরি থাকবে; শুধু VPN MailKini থেকে আসবে।"""
    return {
        "keyboard": [
            [{"text": "🔒 Buy Proxy", "style": "success"}, {"text": "📧 Buy Mail", "style": "success"}],
            [{"text": "🔑 Mail OTP", "style": "primary"}, {"text": "🔐 2FA", "style": "primary"}],
            [{"text": "🛡️ Buy VPN", "style": "success"}, {"text": "🤖 Meta AI", "style": "success"}],
            [{"text": "💎 Deposit", "style": "primary"}, {"text": "⬅️ Back", "style": "danger"}],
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
        return True, {"code": code, "remaining": remaining, "secret": cleaned}
    except Exception as e:
        return False, f"Could not generate code: {str(e)[:120]}"

def _2fa_result_kb(code=None):
    rows = []
    if code:
        rows.append([{"text": f"📋 {code}", "copy_text": {"text": str(code)}, "style": "success"}])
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
    base = float(product.get("final_price", product.get("base_price", 0)) or 0)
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
            if product.get("is_available") is False:
                continue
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
    rows = []
    try:
        products = sell24_products(force=False)
    except Exception:
        products = []
    overrides = bot_settings.setdefault("sell24_price_overrides", {})
    added = sell24_added_ids()
    pool = [p for p in products if str(p.get("id") or p.get("slug") or "") in added] if added else products
    for p in pool[:40]:
        pid = str(p.get("id") or p.get("slug") or "")
        if not pid:
            continue
        name = str(p.get("name") or "Product")
        api_base = float(p.get("final_price", p.get("base_price", 0)) or 0)
        current = sell24_user_price(p)
        mark = "✏️ " if pid in overrides else ""
        rows.append([{
            "text": f"{mark}{name[:26]} | ৳{current:g} (API {api_base:g})",
            "callback_data": f"s24_price_{pid}",
            "style": "primary"
        }])
    if not rows:
        rows.append([{"text": "📦 First Add Product, then set price", "callback_data": "s24_add_menu", "style": "danger"}])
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
    for p in products[:35]:
        pid = str(p.get("id") or p.get("slug") or "")
        if pid.startswith("svc:"):
            continue
        if not pid or not p.get("is_available", True):
            continue
        if not sell24_is_user_visible(pid):
            continue
        name = str(p.get("name") or "Product")
        st = p.get("stock")
        if p.get("service_type") == "proxy" and (st is None or int(st or 0) <= 0):
            stock_text = "Infinity"
        elif st is None:
            stock_text = "Infinity"
        else:
            stock_text = str(st)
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
    if str(product_key).startswith("svc:"):
        raise RuntimeError("SELL24 Special Services catalog is available, but its purchase endpoint/request format is not in the supplied documentation. Purchase is disabled to prevent an incorrect order.")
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
    is_proxy_inf = (product.get("service_type") == "proxy" and (raw_stock is None or int(raw_stock or 0) <= 0))
    stock = 0 if is_proxy_inf else int(raw_stock or 0)
    qty = max(1, int(qty or 1))
    if stock > 0:
        qty = min(qty, stock)
    temp = temp_data.get(chat_id) or {}
    temp["s24_qty"] = qty
    temp["s24_pid"] = pid
    temp_data[chat_id] = temp
    stock_label = "Infinity" if is_proxy_inf else str(stock)
    body = (
        f"🛍️ <b>{html.escape(str(product.get('name') or 'Product'))}</b>\n"
        f"📂 Category: {html.escape(str(product.get('category') or product.get('service_type') or 'Other'))}\n"
        f"💰 Rate: <b>{fmt_money(unit, chat_id)}</b> (প্রতি পিস)\n"
        f"📦 Stock: <b>{stock_label}</b>\n"
    )
    if feat_text:
        body += f"ℹ️ {html.escape(feat_text)}\n"
    body += f"\n🔢 Quantity: <b>{qty}</b>\n💵 Total: <b>{fmt_money(unit * qty, chat_id)}</b>\n\nপরিমাণ ঠিক করে Confirm চাপুন।"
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
    if not product.get("is_available", True) or not sell24_is_user_visible(pid):
        raise RuntimeError("Product is unavailable")
    raw_stock = product.get("stock")
    is_proxy_inf = (product.get("service_type") == "proxy" and (raw_stock is None or int(raw_stock or 0) <= 0))
    stock = 0 if is_proxy_inf else int(raw_stock or 0)
    quantity = max(1, int(quantity or 1))
    if (not is_proxy_inf) and stock > 0 and quantity > stock:
        raise RuntimeError(f"Stock only {stock}. Reduce quantity.")
    unit = sell24_user_price(product)
    total = unit * quantity
    user = get_user(chat_id)
    if float((user or {}).get("balance", 0) or 0) < total:
        raise RuntimeError(f"Insufficient bot balance. Need {fmt_money(total, chat_id)}")
    update_balance(chat_id, -total)
    try:
        result = sell24_request("POST", "/products/buy", payload={"slug": str(product.get("slug") or product.get("id")), "quantity": quantity})
    except Exception:
        update_balance(chat_id, total)
        raise
    payload = result.get("data") if isinstance(result.get("data"), dict) else result
    if not isinstance(payload, dict):
        payload = result if isinstance(result, dict) else {}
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
    order_code = payload.get("order_code") or payload.get("order_id") or result.get("order_code") or "N/A"
    product_name = payload.get("product_name") or result.get("product_name") or product.get("name") or "Product"
    status = payload.get("status") or result.get("status") or "processing"
    body = (
        "✅ <b>SELL24 Order Completed</b>\n"
        f"📦 {html.escape(str(product_name))}\n"
        f"🧾 Order: <code>{html.escape(str(order_code))}</code>\n"
        f"🔢 Qty: <b>{quantity}</b>\n"
        f"💰 Paid: {fmt_money(total, chat_id)}"
    )
    if delivered_text or lines:
        body += "\n\n📎 Delivery data is attached as CSV only (text blocked)."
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

def mailkini_vpn_store_keyboard(products):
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
            markup = mailkini_vpn_store_keyboard(products)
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
        for product in mailkini_vpn_products(force=False):
            pid = str(product.get("id"))
            price = mailkini_product_price(product)
            rows.append([{"text": f"✏️ {str(product.get('name','VPN'))[:28]} | ৳{price:g}",
                          "callback_data": f"mkvpn_price_{pid}", "style": "primary"}])
    except Exception:
        rows.append([{"text":"❌ API unavailable","callback_data":"dummy_alert","style":"danger"}])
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
        charge = min(float(customer_total), unit_price * delivered_count)
        # Full customer amount was reserved when MailKini accepted the order.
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

def store_category_keyboard(category):
    """Combined list: local inventory and matching external provider stock."""
    rows = []
    icon = category_icon(category)
    for name, p in sorted(store_products().items(), key=lambda x: x[0].lower()):
        if p.get("category") != category:
            continue
        local_stock = len(p.get("stock", []) or [])
        is_mk = bool(p.get("mailkini_id"))
        if local_stock <= 0 and not is_mk:
            continue
        price = float(p.get("price", 0) or 0)
        size = product_size_label(name)
        if is_mk and local_stock <= 0:
            mk = p.get("mailkini_stock")
            stock_label = "∞" if mk is None else str(mk)
        else:
            stock_label = str(local_stock)
        if size:
            label = f"{icon} {name} | {size} | {fmt_money(price)} | Stock: {stock_label}"
        else:
            label = f"{icon} {name} | {fmt_money(price)} | Stock: {stock_label}"
        rows.append([{"text": label, "callback_data": f"store_product_{name}", "style": "success"}])

    # Add matching SELL24 items into the same category list; no separate store button.
    if bot_settings.get("sell24_enabled", False) and bot_settings.get("sell24_store_visible", True):
        try:
            for product in sell24_products():
                pid = str(product.get("id") or product.get("slug") or "")
                if not pid or not product.get("is_available", True):
                    continue
                if not sell24_is_user_visible(pid):
                    continue
                if not _sell24_matches_store_category(product, category):
                    continue
                pname = str(product.get("name") or "Product")
                st = product.get("stock")
                if (product.get("service_type") == "proxy" or category == "IP-PROXY") and (st is None or int(st or 0) <= 0):
                    stock = "Infinity"
                elif st is None:
                    stock = "Infinity"
                else:
                    stock = st
                rows.append([{"text": f"{icon} {pname[:28]} | {fmt_money(sell24_user_price(product))} | Stock: {stock}",
                              "callback_data": f"s24_product_{pid}", "style": "success"}])
        except Exception as exc:
            # Preserve the user's existing/local catalog even if the supplier API is unavailable.
            print(f"SELL24 category sync unavailable ({category}): {exc}")
    if not rows:
        rows.append([{"text": "❌ Out of Stock", "callback_data": "dummy_alert", "style": "danger"}])
    rows.append([{"text": "⬅️ Back", "callback_data": "buy_product", "style": "danger"}])
    return {"inline_keyboard": rows}

def _max_buy_qty(chat_id, name):
    p = store_products().get(name) or {}
    price = float(p.get("price", 0) or 0)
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
    price = float(p.get("price", 0) or 0)
    total = price * qty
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
        f"━━━━━━━━━━━━━━━━\n"
        f"⬇️ নিচের বাটন দিয়ে Quantity বাছুন\n"
        f"<i>১–৫ পিস = মেসেজ + কপি বাটন · ৬+ = CSV ফাইল</i>"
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
    edit_message(chat_id, msg_id, render_body_text(text), reply_markup={"inline_keyboard": kb})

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
         