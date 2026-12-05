"""
bot.py — منسّق الوكيل (جهاد AI / AgentScan).
يعمل مرة واحدة ثم ينتهي. GitHub Actions يكرره تلقائيًا.

1) يرد على من راسلهم  2) يكتشف أنشطة جديدة ويفحصها  3) يراسلها
الوضع الافتراضي: مسودات فقط (SEND_EMAILS=0).
لإيقاف الوكيل فورًا: أنشئ ملفًا باسم PAUSE في المستودع.
"""
import json
import os
import smtplib
import sys
import time
from datetime import date

import discovery
import mailer
import messages
import scanner
import tg

SEND_EMAILS = os.getenv("SEND_EMAILS") == "1"
INBOX_ONLY = os.getenv("INBOX_ONLY") == "1"   # تشغيل خفيف: الردود فقط
SELF_TEST = os.getenv("SELF_TEST") == "1"     # رسالة تجريبية إلى بريدك أنت
MAX_NEW = int(os.getenv("MAX_NEW_PER_RUN", "5"))
MAX_SCAN = int(os.getenv("MAX_SCAN_PER_RUN", "25"))
DAILY_CAP = int(os.getenv("DAILY_CAP", "15"))
MIN_ISSUE_SCORE = int(os.getenv("MIN_ISSUE_SCORE", "4"))   # خطيرة=3، متوسطة=2، ثانوية=1
REQUIRE_SUBSTANTIVE = os.getenv("REQUIRE_SUBSTANTIVE", "1") == "1"   # لا رسالة من ملاحظات ثانوية فقط
BUDGET_SEC = int(os.getenv("RUN_BUDGET_MIN", "12")) * 60
AREA_NAME = os.getenv("AREA_NAME", "Beirut")
AREA_ISO = os.getenv("AREA_ISO", "")

STATE_FILE = "state.json"
STOP_WORDS = ("إيقاف", "ايقاف", "stop", "unsubscribe", "لا أريد", "لا اريد",
              "not interested", "remove me", "no thanks")
HANDOFF_WORDS = ("عقد", "شكوى", "فاتورة", "استرجاع", "contract", "invoice", "refund")


def load_state():
    state = {}
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, encoding="utf-8") as f:
            state = json.load(f)
    state.setdefault("contacted", {})
    state.setdefault("optout", [])
    state.setdefault("seen", [])
    state.setdefault("daily", {})
    return state


def save_state(state):
    keep = sorted(state["daily"])[-7:]
    state["daily"] = {d: state["daily"][d] for d in keep}
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


# ---------- الردود ----------
UNLINKED_REPLY = ("مرحبا! أنا جهاد AI، مساعد ذكي من منصة AgentScan. "
                  "لأتمكن من مساعدتك، افتح رابط تلغرام الموجود في رسالتنا الإلكترونية.\n\n"
                  "Hello! I'm Jihad AI from AgentScan. Please open the Telegram link "
                  "from our email so I can help you.")


def has_test(state):
    return any(v.get("test") for v in state["contacted"].values())


def persist(state):
    """نحفظ الحالة دائمًا (حتى لا تتكرر قراءة رسائل تلغرام القديمة). وضع المسودات لا يغيّر
    قائمة الأنشطة المفحوصة، فحفظه آمن."""
    return True


def converse(state, addr, body, send, label):
    """يعالج رسالة من صاحب نشاط (بريد أو تلغرام) ويرد عبر الدالة send."""
    info = state["contacted"][addr]
    low = body.lower()
    live = SEND_EMAILS or info.get("test")   # الاختبار الذاتي يرد فعليًا حتى في وضع المسودات

    if any(w in low for w in STOP_WORDS):
        if addr not in state["optout"]:
            state["optout"].append(addr)
        mailer.notify_owner(f"🛑 {info['name']} طلب الإيقاف ({label}). لن نراسله مجددًا.")
        return

    info["history"].append({"from": "owner", "text": body})

    if any(w in low for w in HANDOFF_WORDS):
        mailer.notify_owner(f"⚠️ {info['name']} ({label}) يحتاج إنسانًا:\n{body[:500]}")
        return

    try:
        reply = messages.generate_reply(info, messages.detect_lang(body))
    except Exception as e:
        print(f"❌ فشل توليد الرد: {e}")
        return

    if live:
        send(reply)
        info["history"].append({"from": "agent", "text": reply})
        mailer.notify_owner(f"💬 [{label}] {info['name']} ردّ وأجاب الوكيل.\n"
                            f"رده: {body[:300]}\nالرد: {reply[:300]}")
    else:
        print(f"\n📝 مسودة رد [{label}] على {info['name']}:\n{reply}\n")


def handle_reply(state, r):
    subject = r["subject"] if r["subject"].lower().startswith("re:") else f"Re: {r['subject']}"
    converse(state, r["sender"], r["body"],
             lambda t: mailer.send_email(r["sender"], subject, t), "بريد")


def handle_telegram(state, m):
    chat_id, text = m["chat_id"], m["text"].strip()
    links = state.setdefault("tg_links", {})
    addr = links.get(str(chat_id))

    if text.startswith("/start"):
        parts = text.split(maxsplit=1)
        code = parts[1].strip() if len(parts) > 1 else ""
        found = next((a for a, v in state["contacted"].items() if code and v.get("code") == code), None)
        if found:
            links[str(chat_id)] = addr = found
            text = "مرحبا" if state["contacted"][found].get("lang", "ar") == "ar" else "Hello"
        elif addr:
            text = "مرحبا"

    if not addr or addr not in state["contacted"]:
        if m.get("is_admin"):
            return   # رسالة منك للبوت، وليست من صاحب نشاط
        if SEND_EMAILS:
            tg.send(chat_id, UNLINKED_REPLY)
        else:
            print(f"\n📝 مسودة رد تلغرام لشخص غير معروف:\n{UNLINKED_REPLY}\n")
        mailer.notify_owner(f"📩 رسالة تلغرام من شخص غير معروف ({m['name']}): {text[:200]}")
        return

    converse(state, addr, text, lambda t: tg.send(chat_id, t), "تلغرام")


def process_replies(state):
    known = set(state["contacted"])
    if not known:
        return
    print("📬 فحص الردود...")
    history = state.setdefault("mail_seen", [])
    seen = set(history)
    before = set(seen)
    replies = mailer.fetch_replies(known, seen)
    state["mail_seen"] = (history + sorted(seen - before))[-600:]   # نتذكر ما فُحص حتى لو كان مقروءًا
    # رسائل الشخص الواحد تُدمج وتُجاب مرة واحدة
    by_sender = {}
    for r in replies:
        by_sender.setdefault(r["sender"], []).append(r)
    for sender, rs in by_sender.items():
        texts = []
        for r in rs:
            if r["body"] not in texts:
                texts.append(r["body"])
        handle_reply(state, {"sender": sender, "subject": rs[-1]["subject"], "body": "\n".join(texts)})


def process_telegram(state):
    """يقرأ رسائل تلغرام الجديدة. رسائل الشخص الواحد تُدمج وتُجاب مرة واحدة،
    فلا يتلقى عدة ردود متشابهة إن كتب أكثر من رسالة وهو ينتظر."""
    updates = tg.fetch_updates(state)
    if updates:
        print(f"✈️ {len(updates)} رسالة جديدة على تلغرام")
    links = state.setdefault("tg_links", {})

    by_chat = {}
    for m in updates:
        by_chat.setdefault(m["chat_id"], []).append(m)

    for chat_id, msgs in by_chat.items():
        # 1) الربط عبر /start كود
        had_start = False
        for m in msgs:
            if m["text"].startswith("/start"):
                had_start = True
                parts = m["text"].split(maxsplit=1)
                code = parts[1].strip() if len(parts) > 1 else ""
                found = next((a for a, v in state["contacted"].items()
                              if code and v.get("code") == code), None)
                if found:
                    links[str(chat_id)] = found

        # 2) نصوص الشخص بلا تكرار، مدموجة في رسالة واحدة
        texts = []
        for m in msgs:
            t = m["text"].strip()
            if t and not t.startswith("/start") and t not in texts:
                texts.append(t)
        addr = links.get(str(chat_id))
        if texts:
            text = "\n".join(texts)
        elif had_start and addr in state["contacted"]:
            text = "مرحبا" if state["contacted"][addr].get("lang", "ar") == "ar" else "Hello"
        else:
            text = "/start"   # شخص غير معروف: يتلقى تعريفًا واحدًا

        handle_telegram(state, {"chat_id": chat_id, "text": text,
                                "name": msgs[0].get("name", ""),
                                "is_admin": msgs[0].get("is_admin", False)})


# ---------- الاختبار الذاتي ----------
def self_test(state):
    """يرسل رسالة حقيقية إلى بريدك أنت لتجرّب بنفسك رابط تلغرام والرد على البريد."""
    addr = (mailer.SMTP_USER or "").lower()
    lang = "en" if os.getenv("SELF_TEST_LANG", "ar") == "en" else "ar"
    biz = {"name": "Test Bakery" if lang == "en" else "مخبز التجربة",
           "type": "bakery", "url": "https://example.com", "email": addr}
    issues = [
        {"title": "لا توجد وسيلة اتصال ظاهرة", "severity": "high",
         "detail": "لم نجد رقم هاتف أو بريدًا أو واتساب أو نموذج تواصل في الصفحة الرئيسية"},
        {"title": "لا يوجد وصف للبحث", "severity": "low",
         "detail": "الصفحة بلا وصف يظهر في نتائج Google"},
    ]
    link = tg.lead_link(addr)
    msg = messages.generate_first_message(biz, issues, lang, link)
    if not msg:
        print("❌ فشل توليد الرسالة التجريبية")
        mailer.notify_owner("❌ فشل توليد الرسالة التجريبية (خدمة الذكاء الاصطناعي)")
        return False
    try:
        mailer.send_email(addr, "[TEST] " + msg["subject"], msg["body"])
    except smtplib.SMTPAuthenticationError:
        err = ("رفض Gmail الدخول. السر SMTP_PASS يجب أن يكون «كلمة مرور التطبيق» (App Password) "
               "من 16 حرفًا بلا مسافات، والسر SMTP_USER عنوان Gmail كاملًا، "
               "ويجب أن يكون التحقق بخطوتين مفعّلًا في حساب Google.")
        print("❌", err)
        mailer.notify_owner("❌ فشل الاختبار الذاتي: " + err)
        return False
    except Exception as e:
        print(f"❌ فشل إرسال البريد التجريبي: {type(e).__name__}: {e}")
        mailer.notify_owner(f"❌ فشل إرسال البريد التجريبي: {type(e).__name__}")
        return False
    state["contacted"][addr] = {
        "name": biz["name"], "url": biz["url"], "date": date.today().isoformat(),
        "lang": msg["lang"], "issues": issues, "code": tg.lead_code(addr),
        "tg_link": link, "test": True,
        "history": [{"from": "agent", "text": msg["body"]}],
    }
    mailer.notify_owner("🧪 أُرسلت رسالة تجريبية إلى بريدك. افتحها، واضغط رابط تلغرام، "
                        "ثم جرّب الرد عليها بالبريد أيضًا. سيجيبك الوكيل في التشغيل التالي "
                        "(حتى 30 دقيقة).")
    print(f"🧪 تم إرسال رسالة تجريبية إلى {addr}")
    return True


# ---------- الاكتشاف والمراسلة ----------
def outreach(state, deadline):
    today = date.today().isoformat()
    sent_today = state["daily"].get(today, 0)
    if SEND_EMAILS and sent_today >= DAILY_CAP:
        print("بلغنا الحد اليومي للإرسال.")
        return 0, 0

    businesses = discovery.discover(AREA_NAME, AREA_ISO)
    print(f"🧭 عُثر على {len(businesses)} نشاط في {AREA_ISO or AREA_NAME}")

    scanned = handled = ai_errors = 0
    for biz in businesses:
        if time.time() > deadline or scanned >= MAX_SCAN or handled >= MAX_NEW:
            break
        if SEND_EMAILS and sent_today >= DAILY_CAP:
            break
        if biz["url"] in state["seen"]:
            continue

        scanned += 1
        if SEND_EMAILS:
            state["seen"].append(biz["url"])
        result = scanner.scan(biz["url"], biz["email"], biz.get("type", ""))
        if not result or not result["email"]:
            continue
        addr = result["email"]
        if addr in state["contacted"] or addr in state["optout"]:
            continue

        issues = result["issues"]
        weights = {"high": 3, "medium": 2, "low": 1}
        severities = [i.get("severity") for i in issues]
        score = sum(weights.get(sv, 1) for sv in severities)
        # مشكلة خطيرة واحدة تكفي (شهادة منتهية، بلا HTTPS، غير مهيأ للجوال، لا وسيلة اتصال...).
        # غير ذلك: نحتاج نقاطًا كافية، ومشكلة متوسطة على الأقل (لا رسالة من تفاصيل ثانوية فقط).
        if "high" not in severities:
            if score < MIN_ISSUE_SCORE:
                print(f"   ملاحظات ضعيفة (نقاطها {score})، لا نراسله")
                continue
            if REQUIRE_SUBSTANTIVE and "medium" not in severities:
                print("   ملاحظات ثانوية فقط، لا نراسله")
                continue

        tg_link = tg.lead_link(addr)
        msg = messages.generate_first_message(biz, issues, result.get("lang", "ar"), tg_link)
        if not msg:
            if messages.LAST_ERROR:
                # فشلت الخدمة وليس الموقع: نعيده للقائمة ليُعاد لاحقًا
                if biz["url"] in state["seen"]:
                    state["seen"].remove(biz["url"])
                ai_errors += 1
                if ai_errors >= 3:
                    print("⛔ خدمة الذكاء الاصطناعي غير متاحة الآن. سنكمل في التشغيل القادم.")
                    break
            continue
        ai_errors = 0

        handled += 1
        if SEND_EMAILS:
            try:
                mailer.send_email(addr, msg["subject"], msg["body"])
            except Exception as e:
                print(f"❌ فشل الإرسال إلى {addr}: {e}")
                continue
            state["contacted"][addr] = {
                "name": biz["name"], "url": biz["url"],
                "date": today, "lang": msg["lang"], "issues": result["issues"][:3],
                "code": tg.lead_code(addr), "tg_link": tg_link,
                "history": [{"from": "agent", "text": msg["body"]}],
            }
            sent_today += 1
            state["daily"][today] = sent_today
            mailer.notify_owner(f"📤 أُرسلت رسالة إلى {biz['name']} ({addr})\n"
                                f"{msg['subject']}")
            time.sleep(30)
        else:
            print(f"\n📝 مسودة [{msg['lang']}] إلى {biz['name']} ({addr})\nالعنوان: {msg['subject']}\n{msg['body']}\n")

    print(f"تم فحص {scanned} نشاط، ومعالجة {handled}.")
    return scanned, handled


if __name__ == "__main__":
    if os.path.exists("PAUSE"):
        print("⏸️ الوكيل متوقف (ملف PAUSE موجود).")
        sys.exit(0)
    for var in ("SMTP_USER", "SMTP_PASS"):
        if not os.getenv(var):
            sys.exit(f"المتغير {var} غير مضبوط")
    if not (os.getenv("GEMINI_API_KEY") or os.getenv("OPENAI_API_KEY")):
        sys.exit("لا يوجد مفتاح ذكاء اصطناعي: اضبط GEMINI_API_KEY أو OPENAI_API_KEY")

    print("🚀 وضع الإرسال الفعلي" if SEND_EMAILS else "📝 وضع المسودات: لن يُرسل أي بريد")
    deadline = time.time() + BUDGET_SEC
    state = load_state()
    if not os.path.exists(STATE_FILE):
        save_state(state)   # يضمن وجود الملف حتى يحفظ git الملفين معًا

    if SELF_TEST:
        ok = self_test(state)
        save_state(state)
        print("انتهى الاختبار الذاتي." if ok else "فشل الاختبار الذاتي.")
        sys.exit(0 if ok else 1)

    process_replies(state)
    process_telegram(state)
    if persist(state):
        save_state(state)
    if INBOX_ONLY:
        print("📬 تشغيل الصندوق فقط: تمت معالجة الردود.")
        sys.exit(0)

    scanned, handled = outreach(state, deadline)
    if persist(state):
        save_state(state)
    if not SEND_EMAILS:
        # في وضع المسودات: ملخص على تلغرام، وهو أيضًا اختبار أن الربط يعمل
        mailer.notify_owner(f"✅ تشغيل AgentScan (وضع المسودات)\n"
                            f"فُحص {scanned} نشاط، وجُهّزت {handled} رسالة. لم يُرسل أي بريد.")
    print("انتهى التشغيل.")
