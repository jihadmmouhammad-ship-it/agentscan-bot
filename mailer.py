"""
mailer.py — الإرسال، قراءة الردود، وتنبيه تلغرام.
"""
import email
import imaplib
import os
import re
import smtplib
from email.header import decode_header, make_header
from email.mime.text import MIMEText
from email.utils import formataddr, parseaddr

import requests

SMTP_USER = os.getenv("SMTP_USER")
SMTP_PASS = os.getenv("SMTP_PASS")


def _clean_token(raw):
    """ينظّف التوكن من المسافات وعلامات الاقتباس وأي نص حوله."""
    raw = (raw or "").strip().strip("\"'")
    m = re.search(r"\d{6,}:[A-Za-z0-9_-]{20,}", raw)
    return m.group(0) if m else raw


def _clean_chat(raw):
    """يستخرج رقم الحساب فقط، حتى لو كُتب معه 'Id:' أو مسافات."""
    raw = (raw or "").strip()
    m = re.search(r"-?\d{5,}", raw)
    return m.group(0) if m else raw


TG_TOKEN = _clean_token(os.getenv("TELEGRAM_BOT_TOKEN"))
TG_CHAT = _clean_chat(os.getenv("TELEGRAM_CHAT_ID"))


def send_email(to_email, subject, body):
    msg = MIMEText(body, "plain", "utf-8")
    msg["Subject"] = subject
    msg["From"] = formataddr(("AgentScan", SMTP_USER))
    msg["To"] = to_email
    msg["X-AgentScan"] = "1"   # لتمييز رسائلنا عن ردود أصحاب الأنشطة
    with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as server:
        server.starttls()
        server.login(SMTP_USER, SMTP_PASS)
        server.send_message(msg)


def _diagnose():
    """يطبع معلومات آمنة (بدون كشف الأسرار) تحدد سبب فشل تلغرام."""
    try:
        g = requests.get(f"https://api.telegram.org/bot{TG_TOKEN}/getMe", timeout=10).json()
        if g.get("ok"):
            print(f"   ℹ️ التوكن يخص البوت: @{g['result'].get('username')}")
        else:
            print("   ℹ️ التوكن غير صالح (تحقق من السر TELEGRAM_BOT_TOKEN)")
    except Exception as e:
        print(f"   ℹ️ تعذر فحص التوكن: {type(e).__name__}")
    n = len(TG_CHAT)
    masked = (TG_CHAT[:2] + "…" + TG_CHAT[-2:]) if n > 4 else "؟"
    print(f"   ℹ️ الرقم المستخدم: {masked} ({n} خانة؛ الطبيعي 9 إلى 10)")
    print("   ℹ️ تأكد أنك ضغطت Start في هذا البوت من الحساب صاحب هذا الرقم")


def notify_owner(text):
    """ينبّهك على تلغرام. يطبع سبب الفشل في السجل إن لم يصل."""
    print("🔔", text)
    if not (TG_TOKEN and TG_CHAT):
        print("   ⚠️ تلغرام غير مفعّل: أضف السرّين TELEGRAM_BOT_TOKEN و TELEGRAM_CHAT_ID")
        return
    try:
        r = requests.post(f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage",
                          json={"chat_id": TG_CHAT, "text": text[:4000]}, timeout=15)
        if r.status_code != 200:
            print(f"   ⚠️ تلغرام رفض الرسالة ({r.status_code}): {r.text[:150]}")
            _diagnose()
    except Exception as e:
        print(f"   ⚠️ فشل تنبيه تلغرام: {type(e).__name__}")


def _get_body(msg):
    parts = msg.walk() if msg.is_multipart() else [msg]
    for part in parts:
        if part.get_content_type() == "text/plain":
            payload = part.get_payload(decode=True)
            if payload:
                return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
    return ""


def _strip_quotes(text):
    out = []
    for line in text.splitlines():
        if line.startswith(">") or re.match(r"^(On .+ wrote:|في .+ كتب)", line):
            break
        out.append(line)
    return "\n".join(out).strip()


def _is_auto(msg):
    return msg.get("Auto-Submitted", "no").lower() != "no" or \
        msg.get("Precedence", "").lower() in ("bulk", "junk", "auto_reply")


def fetch_replies(known_senders, mark_seen):
    """يقرأ الرسائل غير المقروءة من الأنشطة التي راسلناها فقط. غيرها يبقى كما هو."""
    replies = []
    try:
        mail = imaplib.IMAP4_SSL("imap.gmail.com")
        mail.login(SMTP_USER, SMTP_PASS)
        mail.select("inbox")
        status, data = mail.search(None, "UNSEEN")
        if status != "OK":
            return replies
        for num in data[0].split():
            typ, parts = mail.fetch(num, "(BODY.PEEK[])")
            raw = next((p[1] for p in parts if isinstance(p, tuple)), None)
            if raw is None:
                continue
            msg = email.message_from_bytes(raw)
            sender = parseaddr(msg["From"])[1].lower()
            if sender not in known_senders:
                continue
            if msg.get("X-AgentScan"):
                # رسالة أرسلها الوكيل نفسه (مثل الاختبار الذاتي): لا نردّ عليها
                if mark_seen:
                    mail.store(num, "+FLAGS", "\\Seen")
                continue
            if mark_seen:
                mail.store(num, "+FLAGS", "\\Seen")
            if _is_auto(msg):
                continue
            try:
                subject = str(make_header(decode_header(msg["Subject"] or "")))
            except Exception:
                subject = msg["Subject"] or ""
            body = _strip_quotes(_get_body(msg))[:1000]
            if body:
                replies.append({"sender": sender, "subject": subject, "body": body})
        mail.logout()
    except Exception as e:
        print(f"خطأ بصندوق الوارد: {e}")
    return replies
