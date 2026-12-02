"""
discovery.py — اكتشاف الأنشطة تلقائيًا من OpenStreetMap (مجاني وبدون مفتاح).

لتفادي ازدحام خوادم Overpass:
- استعلام صغير لكل نوع نشاط بدل استعلام واحد ضخم.
- أربعة خوادم احتياطية.
- النتائج تُحفظ في candidates.json وتُستخدم 14 يومًا، فلا نكرر الطلب كل تشغيل.
- إن فشل كل شيء: يستخدم النسخة القديمة، ثم companies.csv (اختياري).
"""
import csv
import json
import os
import random
import re
import time
from urllib.parse import urlparse

import requests

OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
CACHE_FILE = "candidates.json"
CSV_FILE = "companies.csv"          # اختياري: name,url,type
CACHE_DAYS = 14
DISCOVERY_BUDGET_SEC = 180

TYPES = [
    ("amenity", "restaurant"), ("amenity", "cafe"), ("amenity", "fast_food"),
    ("shop", "bakery"), ("shop", "pastry"), ("shop", "supermarket"), ("shop", "convenience"),
]
SOCIAL = ("facebook.com", "instagram.com", "wa.me", "linktr.ee", "tiktok.com",
          "twitter.com", "x.com", "youtube.com", "google.com", "goo.gl", "linkedin.com",
          "zomato.com", "tripadvisor.", "talabat.com", "ubereats.com", "deliveroo.",
          "yelp.com", "foursquare.com", "booking.com", "wikipedia.org", "wikidata.org",
          "menulog.", "opentable.", "glovoapp.com", "toters.com")
EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")
HEADERS = {"User-Agent": "AgentScan/1.0 (contact via GitHub)"}


def _area_clause(area_name, area_iso):
    if area_iso:
        return f'area["ISO3166-1"="{area_iso}"][admin_level=2]->.a;'
    return f'area["name:en"="{area_name.replace(chr(34), "")}"]->.a;'


def _query(area, key, value):
    return f"""[out:json][timeout:40];
{area}
(
  nwr["{key}"="{value}"]["website"](area.a);
  nwr["{key}"="{value}"]["contact:website"](area.a);
);
out tags 300;"""


_fails = {}      # عدد إخفاقات كل خادم في هذا التشغيل
_last_good = None


def _fetch(query, deadline):
    """يجرب الخوادم (الناجح أولًا، ويتخطى ما فشل مرتين). يعيد العناصر أو None."""
    global _last_good
    urls = sorted(OVERPASS_URLS, key=lambda u: u != _last_good)
    for url in urls:
        if time.time() > deadline:
            return None
        if _fails.get(url, 0) >= 2:
            continue
        host = urlparse(url).netloc
        try:
            r = requests.post(url, data={"data": query}, headers=HEADERS, timeout=(10, 50))
            if r.status_code == 200:
                _last_good = url
                return r.json().get("elements", [])
            print(f"   {host} -> {r.status_code}")
        except Exception as e:
            print(f"   {host} فشل: {type(e).__name__}")
        _fails[url] = _fails.get(url, 0) + 1
    return None


def _blocked(url):
    host = urlparse(url).netloc.lower()
    return (not host) or any(s in host for s in SOCIAL)


def _to_business(tags):
    if tags.get("brand") or tags.get("brand:wikidata"):
        return None  # سلاسل كبرى
    site = (tags.get("website") or tags.get("contact:website") or "").strip()
    if not site:
        return None
    if not site.startswith("http"):
        site = "https://" + site
    if _blocked(site):
        return None
    name = tags.get("name:ar") or tags.get("name") or tags.get("name:en")
    if not name:
        return None
    mail = (tags.get("email") or tags.get("contact:email") or "").strip().lower()
    return {
        "name": name,
        "url": site,
        "type": tags.get("amenity") or tags.get("shop") or "",
        "email": mail if EMAIL_RE.match(mail) else "",
    }


# ---------- الذاكرة المؤقتة ----------
def _load_cache(area_key, allow_stale):
    if not os.path.exists(CACHE_FILE):
        return None
    try:
        with open(CACHE_FILE, encoding="utf-8") as f:
            data = json.load(f)
    except Exception:
        return None
    if data.get("area") != area_key or not data.get("items"):
        return None
    age_days = (time.time() - data.get("time", 0)) / 86400
    if age_days > CACHE_DAYS and not allow_stale:
        return None
    return data["items"]


def _save_cache(area_key, items):
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump({"area": area_key, "time": time.time(), "items": items},
                  f, ensure_ascii=False)


def _from_csv():
    if not os.path.exists(CSV_FILE):
        return []
    with open(CSV_FILE, encoding="utf-8") as f:
        return [{"name": r["name"], "url": r["url"],
                 "type": r.get("type", ""), "email": ""} for r in csv.DictReader(f)]


# ---------- الواجهة ----------
def discover(area_name="Beirut", area_iso=""):
    area_key = area_iso or area_name

    items = _load_cache(area_key, allow_stale=False)
    items = [i for i in (items or []) if not _blocked(i["url"])]
    if items:
        print(f"📦 استخدام النتائج المحفوظة ({len(items)} نشاط)")
        random.shuffle(items)
        return items

    print("🌍 جلب الأنشطة من OpenStreetMap...")
    area = _area_clause(area_name, area_iso)
    deadline = time.time() + DISCOVERY_BUDGET_SEC
    found, seen = [], set()

    types = TYPES[:]
    random.shuffle(types)
    for key, value in types:
        if time.time() > deadline:
            print("انتهت مهلة الاكتشاف.")
            break
        print(f"⏳ {key}={value}")
        elements = _fetch(_query(area, key, value), deadline)
        if elements is None:
            continue
        for el in elements:
            biz = _to_business(el.get("tags", {}))
            if biz and biz["url"] not in seen:
                seen.add(biz["url"])
                found.append(biz)
        time.sleep(2)

    if found:
        _save_cache(area_key, found)
        print(f"✅ حُفظ {len(found)} نشاط")
        random.shuffle(found)
        return found

    print("❌ كل الخوادم فشلت. أجرّب النسخة القديمة ثم الملف اليدوي.")
    items = _load_cache(area_key, allow_stale=True) or _from_csv()
    random.shuffle(items)
    return items
