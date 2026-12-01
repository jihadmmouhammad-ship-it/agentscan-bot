import os, time, smtplib, imaplib, email, requests, re, sys
from email.mime.text import MIMEText
from email.utils import formataddr
from bs4 import BeautifulSoup
from openai import OpenAI

# --- الإعدادات ---
SMTP_USER = os.getenv("SMTP_USER")
SMTP_PASS = os.getenv("SMTP_PASS")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
AGENT_TELEGRAM = "@jihad_ai_2_bot"
AGENT_EMAIL = SMTP_USER

ai_client = OpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY else None
email_regex = r'[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}'

# --- 1. المسح الخفيف (بدون متصفح) ---
def scan_company(url):
    print(f"🔍 جاري فحص: {url}...")
    try:
        headers = {'User-Agent': 'Mozilla/5.0'}
        res = requests.get(url, timeout=10, headers=headers)
        soup = BeautifulSoup(res.text, 'html.parser')
        
        title = soup.title.string if soup.title else "بدون عنوان"
        emails = re.findall(email_regex, res.text)
        found_email = emails[0] if emails else None
        
        return found_email
    except Exception as e:
        print(f"خطأ بالمسح: {e}")
        return None

# --- 2. إرسال إيميل أولي ---
def send_initial_email(to_email, company_name):
    if not to_email: return
    subject = f"تقرير مسح رقمي سريع — {company_name}"
    body = f"""مرحباً فريق {company_name}،
أنا جهاد آي من منصة AgentScan. قمنا بمسح رقمي لموقعكم، ولاحظنا بعض النقاط التقنية التي قد تؤثر على تواجدكم الرقمي.

لإعادة الاتصال بنا:
البريد: {AGENT_EMAIL}
تلغرام: {AGENT_TELEGRAM}

معك جهاد."""
    try:
        msg = MIMEText(body, "plain", "utf-8")
        msg["Subject"], msg["From"], msg["To"] = subject, formataddr(("AgentScan", SMTP_USER)), to_email
        with smtplib.SMTP("smtp.gmail.com", 587) as server:
            server.starttls()
            server.login(SMTP_USER, SMTP_PASS)
            server.send_message(msg)
        print(f"✅ تم إرسال إيميل إلى: {company_name}")
    except Exception as e:
        print(f"❌ فشل إرسال الإيميل: {e}")

# --- 3. قراءة الردود والرد الذكي (IMAP) ---
def check_inbox():
    print("📬 جاري فحص صندوق الوارد...")
    try:
        mail = imaplib.IMAP4_SSL("imap.gmail.com")
        mail.login(SMTP_USER, SMTP_PASS)
        mail.select("inbox")
        
        # البحث عن الإيميلات غير المقروءة
        status, messages = mail.search(None, 'UNSEEN')
        if status != 'OK': return

        for num in messages[0].split():
            typ, data = mail.fetch(num, '(RFC822)')
            for response_part in data:
                if isinstance(response_part, tuple):
                    msg = email.message_from_bytes(response_part[1])
                    from_email = email.utils.parseaddr(msg['From'])[1]
                    subject = msg['Subject']
                    
                    # استخراج النص
                    body = ""
                    if msg.is_multipart():
                        for part in msg.walk():
                            if part.get_content_type() == "text/plain":
                                body = part.get_payload(decode=True).decode()
                                break
                    else:
                        body = msg.get_payload(decode=True).decode()
                    
                    print(f"📩 رد جديد من: {from_email}")
                    
                    # الرد باستخدام الذكاء الاصطناعي
                    if ai_client:
                        prompt = f"""
                        أنت "جهاد آي" من AgentScan. الزبون رد عليك برسالة تقول:
                        "{body[:500]}"
                        
                        قواعد صارمة:
                        1. ممنوع تماماً ذكر أسعار.
                        2. أسلوبك مقنع ودافئ.
                        3. اطلب منه تسجيل الدخول للموقع لاختيار الباقة.
                        4. اختم بعبارة "معك جهاد."
                        """
                        try:
                            ai_res = ai_client.chat.completions.create(
                                model="gpt-4o-mini",
                                messages=[{"role": "user", "content": prompt}]
                            )
                            reply_text = ai_res.choices[0].message.content
                            
                            # إرسال الرد
                            reply_msg = MIMEText(reply_text, "plain", "utf-8")
                            reply_msg["Subject"] = f"Re: {subject}"
                            reply_msg["From"] = formataddr(("AgentScan", SMTP_USER))
                            reply_msg["To"] = from_email
                            
                            with smtplib.SMTP("smtp.gmail.com", 587) as server:
                                server.starttls()
                                server.login(SMTP_USER, SMTP_PASS)
                                server.send_message(reply_msg)
                            print(f"✅ تم الرد الذكي على: {from_email}")
                        except Exception as e:
                            print(f"❌ فشل الرد الذكي: {e}")
                    
        mail.logout()
    except Exception as e:
        print(f"خطأ بصندوق الوارد: {e}")

# --- 4. الدورة الأساسية (24/7) ---
if __name__ == "__main__":
    print("🚀 الوكيل بدأ العمل 24/7...")
    
    # قائمة تجريبية (ممكن نستبدلها بقراءة من ملف)
    companies = [
        {"name": "Spinneys Lebanon", "url": "https://spinneyslebanon.com"},
        {"name": "Carrefour Lebanon", "url": "https://carrefour.com.lb"}
    ]
    
    while True:
        # 1. المسح والإرسال
        for comp in companies:
            found_email = scan_company(comp["url"])
            if found_email:
                send_initial_email(found_email, comp["name"])
            time.sleep(10)
            
        # 2. فحص الردود
        check_inbox()
        
        # 3. النوم لمدة ساعة قبل الدورة الجديدة
        print("⏳ انتظار ساعة قبل الدورة القادمة...")
        time.sleep(3600)
