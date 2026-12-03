"""
bot.py — منسّق الوكيل (جهاد AI / AgentScan).
يعمل مرة واحدة ثم ينتهي. GitHub Actions يكرره تلقائيًا.

1) يرد على من راسلهم  2) يكتشف أنشطة جديدة ويفحصها  3) يراسلها
الوضع الافتراضي: مسودات فقط (SEND_EMAILS=0).
لإيقاف الوكيل فورًا: أنشئ ملفًا باسم PAUSE في المستودع.
"""
import json
import os
import sys
import time
from datetime import date

import discovery
import mailer
import messages
import scanner

SEND_EMAILS = os.getenv("SEND_EMAILS") == "1"
MAX_NEW = int(os.getenv("MAX_NEW_PER_RUN", "5"))
MAX_SCAN = int(os.getenv("MAX_SCAN_PER_RUN", "25"))
DAILY_CAP = int(os.getenv("DAILY_CAP", "15"))
MIN_MINOR_ISSUES = int(os.getenv("MIN_ISSUES_IF_NO_STRONG", "2"))   # بدون مشكلة خطيرة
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
def handle_reply(state, r):
    info = state["contacted"][r["sender"]]
    body, low = r["body"], r["body"].lower()

    if any(w in low for w in STOP_WORDS):
        if r["sender"] not in state["optout"]:
            state["optout"].append(r["sender"])
        mailer.notify_owner(f"🛑 {info['name']} طلب الإيقاف. لن نراسله مجددًا.")
        return

    info["history"].append({"from": "owner", "text": body})

    if any(w in low for w in HANDOFF_WORDS):
        mailer.notify_owner(f"⚠️ {info['name']} ({r['sender']}) يحتاج إنسانًا:\n{body[:500]}")
        return

    try:
        reply = messages.generate_reply(info, messages.detect_lang(body))
    except Exception as e:
        print(f"❌ فشل توليد الرد: {e}")
        return

    subject = r["subject"] if r["subject"].lower().startswith("re:") else f"Re: {r['subject']}"
    if SEND_EMAILS:
        mailer.send_email(r["sender"], subject, reply)
        info["history"].append({"from": "agent", "text": reply})
        mailer.notify_owner(f"💬 {info['name']} ردّ وأجاب الوكيل.\nرده: {body[:300]}\nالرد: {reply[:300]}")
    else:
        print(f"\n📝 مسودة رد إلى {r['sender']}:\n{reply}\n")


def process_replies(state):
    known = set(state["contacted"])
    if not known:
        return
    print("📬 فحص الردود...")
    for r in mailer.fetch_replies(known, mark_seen=SEND_EMAILS):
        handle_reply(state, r)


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
        state["seen"].append(biz["url"])
        result = scanner.scan(biz["url"], biz["email"])
        if not result or not result["email"]:
            continue
        addr = result["email"]
        if addr in state["contacted"] or addr in state["optout"]:
            continue

        issues = result["issues"]
        strong = any(i.get("severity") == "high" for i in issues)
        if not strong and len(issues) < MIN_MINOR_ISSUES:
            print("   ملاحظات ضعيفة فقط، لا نراسله")
            continue

        msg = messages.generate_first_message(biz, issues, result.get("lang", "ar"))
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
        sys.exit("⏸️ الوكيل متوقف (ملف PAUSE موجود).")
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

    process_replies(state)
    if SEND_EMAILS:
        save_state(state)

    scanned, handled = outreach(state, deadline)
    if SEND_EMAILS:
        save_state(state)
    else:
        # في وضع المسودات: ملخص على تلغرام، وهو أيضًا اختبار أن الربط يعمل
        mailer.notify_owner(f"✅ تشغيل AgentScan (وضع المسودات)\n"
                            f"فُحص {scanned} نشاط، وجُهّزت {handled} رسالة. لم يُرسل أي بريد.")
    print("انتهى التشغيل.")

