"""
scanner.py — فحص الموقع وقياس المشاكل الفعلية (بدون متصفح).
لا يذكر إلا ما قاسه فعلًا.
"""
import re
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

HEADERS = {"User-Agent": "Mozilla/5.0 (AgentScan)"}
EMAIL_RE = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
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


def scan(url, hint_email=""):
    """يعيد {"email": ..., "issues": [...]} أو None إذا تعذّر الفحص."""
    print(f"🔍 فحص: {url}")
    try:
        start = time.time()
        res = requests.get(url, timeout=(6, 15), headers=HEADERS)
        elapsed = time.time() - start
        res.raise_for_status()
    except Exception as e:
        print(f"   تعذر الفحص: {e}")
        return None

    html = res.text
    soup = BeautifulSoup(html, "html.parser")
    issues = []

    if elapsed > 3:
        issues.append({"title": "بطء في التحميل",
                       "detail": f"استغرق تحميل الصفحة الرئيسية حوالي {elapsed:.1f} ثانية"})
    if not res.url.startswith("https://"):
        issues.append({"title": "الموقع بدون HTTPS",
                       "detail": "المتصفح يعرض تحذير (غير آمن) للزائر"})
    if not soup.find("meta", attrs={"name": "viewport"}):
        issues.append({"title": "غير مهيأ للجوال",
                       "detail": "لا يوجد إعداد عرض للجوال في الصفحة"})
    if not soup.select('a[href^="tel:"]'):
        issues.append({"title": "لا يوجد زر اتصال",
                       "detail": "لا يوجد رابط اتصال مباشر في الصفحة الرئيسية"})
    if not soup.find("meta", attrs={"name": "description"}):
        issues.append({"title": "لا يوجد وصف للبحث",
                       "detail": "الصفحة بلا وصف يظهر في نتائج Google"})
    no_alt = [i for i in soup.find_all("img") if not (i.get("alt") or "").strip()]
    if len(no_alt) >= 3:
        issues.append({"title": "صور بدون نص بديل",
                       "detail": f"{len(no_alt)} صور بلا وصف، وهذا يضعف الظهور في البحث"})

    email_addr = hint_email or extract_email(soup, html) or _contact_page_email(soup, res.url)
    return {"email": email_addr, "issues": issues}
