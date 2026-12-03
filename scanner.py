
"""
scanner.py — فحص الموقع وقياس المشاكل الفعلية (بدون متصفح).
لا يذكر إلا ما قاسه فعلًا.
"""
import os
import re
import time
from urllib.parse import urljoin, urlparse

import requests
import urllib3
from bs4 import BeautifulSoup

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

HEADERS = {"User-Agent": "Mozilla/5.0 (AgentScan)"}
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
FREE_MAIL = ("gmail.com", "hotmail.com", "yahoo.com", "outlook.com", "live.com",
             "icloud.com", "protonmail.com", "msn.com")
STRICT_EMAIL_DOMAIN = os.getenv("STRICT_EMAIL_DOMAIN", "1") == "1"
PHONE_RE = re.compile(r"(?:\+|00)?\d[\d\s\-().]{6,}\d")
BAD_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".css", ".js")


def extract_email(soup, html):
    for a in soup.select('a[href^="mailto:"]'):
        addr = a["href"][7:].split("?")[0].strip().lower()
        if EMAIL_RE.fullmatch(addr):
            return addr
    for m in EMAIL_RE.findall(html):
        m = m.lower()
        if m.endswith(BAD_EXT) or "@2x" in m or "example" in m or "sentry" in m:
            continue
        return m
    return None


def _contact_page_email(soup, base):
    for a in soup.find_all("a", href=True):
        label = (a.get_text() or "").lower() + a["href"].lower()
        if "contact" in label or "اتصل" in label or "تواصل" in label:
            link = urljoin(base, a["href"])
            if link.startswith("http") and link != base:
                try:
                    r = requests.get(link, timeout=(6, 10), headers=HEADERS)
                    return extract_email(BeautifulSoup(r.text, "html.parser"), r.text)
                except Exception:
                    return None
    return None


def detect_lang(text, fallback="ar"):
    """'ar' إذا كان معظم الحروف عربية، وإلا 'en'."""
    letters = [c for c in text if c.isalpha()]
    if len(letters) < 40:
        return fallback
    ar = sum(1 for c in letters if "\u0600" <= c <= "\u06FF")
    return "ar" if ar / len(letters) >= 0.3 else "en"


def page_lang(soup):
    html_tag = soup.find("html")
    attr = ((html_tag.get("lang") if html_tag else "") or "").lower()
    fallback = "ar" if attr.startswith("ar") else "en"   # الوسم وحده قد يكون خاطئًا، فالمحتوى أولًا
    return detect_lang(soup.get_text(" ", strip=True)[:4000], fallback)


def has_contact_signal(soup, text):
    """هل في الصفحة وسيلة اتصال ظاهرة: رابط اتصال/بريد/واتساب/نموذج/رقم هاتف؟"""
    if soup.select('a[href^="tel:"], a[href^="mailto:"], a[href*="wa.me"], '
                   'a[href*="whatsapp"], a[href*="contact"], form'):
        return True
    for m in PHONE_RE.finditer(text):
        if 7 <= len(re.sub(r"\D", "", m.group())) <= 13:
            return True
    return False


def same_org(email_addr, site_url):
    """هل البريد يخص نفس نطاق الموقع (أو بريد مجاني عام)؟ يمنع مراسلة وكالة التصميم بالخطأ."""
    ed = email_addr.split("@")[-1].lower()
    sd = urlparse(site_url).netloc.lower().split(":")[0]
    sd = sd[4:] if sd.startswith("www.") else sd
    if ed in FREE_MAIL:
        return True
    return ed == sd or ed.endswith("." + sd) or sd.endswith("." + ed)


def scan(url, hint_email=""):
    """يعيد {"email": ..., "issues": [...]} أو None إذا تعذّر الفحص."""
    print(f"🔍 فحص: {url}")
    ssl_problem = False
    try:
        start = time.time()
        try:
            res = requests.get(url, timeout=(6, 15), headers=HEADERS)
        except requests.exceptions.SSLError:
            # شهادة منتهية أو غير صالحة: مشكلة حقيقية يراها الزائر، نكمل الفحص بدون تحقق
            ssl_problem = True
            start = time.time()
            res = requests.get(url, timeout=(6, 15), headers=HEADERS, verify=False)
        elapsed = time.time() - start
        res.raise_for_status()
    except Exception as e:
        print(f"   تعذر الفحص: {e}")
        return None

    html = res.text
    soup = BeautifulSoup(html, "html.parser")
    issues = []

    if ssl_problem:
        issues.append({"title": "شهادة الأمان (SSL) منتهية أو غير صالحة", "severity": "high",
                       "detail": "المتصفح يعرض تحذيرًا أمنيًا للزائر قبل أن يدخل الموقع"})
    elif not res.url.startswith("https://"):
        issues.append({"title": "الموقع بدون HTTPS", "severity": "high",
                       "detail": "المتصفح يعرض تحذير (غير آمن) للزائر"})
    # الفحص يجري من خادم خارج لبنان، فنرفع الحد ونذكر ذلك في النص ليكون الادعاء صادقًا
    if elapsed > 6:
        issues.append({"title": "بطء استجابة الصفحة الرئيسية", "severity": "high",
                       "detail": f"في اختبارنا من خادم خارجي احتاجت الصفحة الرئيسية حوالي {elapsed:.1f} ثانية للاستجابة"})
    if not soup.find("meta", attrs={"name": "viewport"}):
        issues.append({"title": "غير مهيأ للجوال", "severity": "high",
                       "detail": "لا يوجد إعداد عرض للجوال في الصفحة"})
    text = soup.get_text(" ", strip=True)
    # صفحة شبه فارغة = غالبًا تُبنى بـ JavaScript ولا نراها بدون متصفح، فلا نحكم على محتواها
    js_heavy = len(text) < 300

    if not js_heavy:
        if not has_contact_signal(soup, text):
            issues.append({"title": "لا توجد وسيلة اتصال ظاهرة", "severity": "high",
                           "detail": "لم نجد رقم هاتف أو بريدًا أو واتساب أو نموذج تواصل في الصفحة الرئيسية"})
        if not soup.find("meta", attrs={"name": "description"}):
            issues.append({"title": "لا يوجد وصف للبحث", "severity": "low",
                           "detail": "الصفحة بلا وصف يظهر في نتائج Google"})
        no_alt = [i for i in soup.find_all("img") if not (i.get("alt") or "").strip()]
        if len(no_alt) >= 3:
            issues.append({"title": "صور بدون نص بديل", "severity": "low",
                           "detail": f"{len(no_alt)} صور بلا وصف، وهذا يضعف الظهور في البحث"})

    issues.sort(key=lambda i: i.get("severity") != "high")

    if hint_email:
        email_addr = hint_email          # بريد موثّق في OpenStreetMap
    else:
        email_addr = extract_email(soup, html) or _contact_page_email(soup, res.url)
        if email_addr and STRICT_EMAIL_DOMAIN and not same_org(email_addr, res.url):
            print(f"   بريد من نطاق مختلف ({email_addr})، تخطّي")
            email_addr = None
    return {"email": email_addr, "issues": issues, "lang": page_lang(soup)}
