"""
tg.py — قناة تلغرام لأصحاب الأنشطة، بدون أي خادم خارجي.
الاستقبال عبر getUpdates (يُفحص في كل تشغيل)، والرد عبر sendMessage.
كل رسالة بريد تحمل رابطًا خاصًا بالنشاط: t.me/<البوت>?start=<كود>
فحين يضغطه صاحب النشاط يعرف الوكيل من هو وما مشاكل موقعه.
"""
import hashlib
import json
import os

import requests

from mailer import TG_CHAT, TG_TOKEN

API = "https://api.telegram.org/bot{}/{}"
_username = None


def bot_username():
    global _username
    if _username is None:
        _username = os.getenv("TELEGRAM_BOT_USERNAME", "").lstrip("@")
        if not _username and TG_TOKEN:
            try:
                r = requests.get(API.format(TG_TOKEN, "getMe"), timeout=10).json()
                if r.get("ok"):
                    _username = r["result"].get("username", "")
            except Exception:
                pass
        _username = _username or ""
    return _username


def lead_code(addr):
    return hashlib.sha1(addr.lower().encode()).hexdigest()[:10]


def lead_link(addr):
    user = bot_username()
    return f"https://t.me/{user}?start={lead_code(addr)}" if user else ""


def send(chat_id, text):
    try:
        r = requests.post(API.format(TG_TOKEN, "sendMessage"),
                          json={"chat_id": chat_id, "text": text[:4000]}, timeout=15)
        if r.status_code != 200:
            print(f"   ⚠️ تعذر الرد على تلغرام ({r.status_code}): {r.text[:120]}")
        return r.status_code == 200
    except Exception as e:
        print(f"   ⚠️ فشل الرد على تلغرام: {type(e).__name__}")
        return False


def fetch_updates(state):
    """يعيد رسائل الأشخاص الجديدة (ويتجاهل رسائلك أنت)."""
    if not TG_TOKEN:
        return []
    try:
        r = requests.get(API.format(TG_TOKEN, "getUpdates"),
                         params={"offset": state.get("tg_offset", 0), "timeout": 0,
                                 "allowed_updates": json.dumps(["message"])},
                         timeout=20)
    except Exception as e:
        print(f"   ⚠️ تعذر قراءة تلغرام: {type(e).__name__}")
        return []
    if r.status_code == 409:
        print("   ⚠️ هذا البوت مربوط بـ webhook في خادم آخر، فلا يمكن قراءة رسائله هنا. "
              "استخدم بوتًا غير مربوط بأي خادم لـ AgentScan.")
        return []
    if r.status_code != 200:
        print(f"   ⚠️ تلغرام رد {r.status_code}: {r.text[:120]}")
        return []

    out = []
    for upd in r.json().get("result", []):
        state["tg_offset"] = upd["update_id"] + 1
        msg = upd.get("message") or {}
        chat = msg.get("chat", {})
        if chat.get("type") != "private" or not msg.get("text"):
            continue
        if str(chat.get("id")) == str(TG_CHAT):
            continue   # رسائلك أنت للبوت
        out.append({"chat_id": chat["id"], "text": msg["text"],
                    "name": chat.get("first_name", "")})
    return out
