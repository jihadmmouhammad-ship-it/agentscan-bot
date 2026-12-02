"""
discovery.py — اكتشاف الأنشطة تلقائيًا من OpenStreetMap (مجاني وبدون مفتاح).
يجلب المطاعم والمقاهي والمخابز والسوبرماركتات التي لها موقع إلكتروني في منطقة معينة.
"""
import random
import re
import time
from urllib.parse import urlparse

import requests

# أضفنا سيرفرات احتياطية جديدة
OVERPASS_URLS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
]
SOCIAL = ("facebook.com", "instagram.com", "wa.me", "linktr.ee", "tiktok.com",
          "twitter.com", "x.com", "youtube.com", "google.com", "goo.gl", "linkedin.com")
EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")


def _query(area_name, area_iso):
    if area_iso:
        area = f'area["ISO3166-1"="{area_iso}"][admin_level=2]->.a;'
    else:
        area = f'area["name:en"="{area_name.replace(chr(34), "")}"]->.a;'
    return f"""[out:json][timeout:90];
{area}
(
  nwr["amenity"~"^(restaurant|cafe|fast_food)$"]["website"](area.a);
  nwr["amenity"~"^(restaurant|cafe|fast_food)$"]["contact:website"](area.a);
  nwr["shop"~"^(bakery|pastry|supermarket|convenience)$"]["website"](area.a);
  nwr["shop"~"^(bakery|pastry|supermarket|convenience)$"]["contact:website"](area.a);
);
out tags 1000;"""


def discover(area_name="Beirut", area_iso=""):
    query = _query(area_name, area_iso)
    data = None
    for url in OVERPASS_URLS:
        try:
            print(f"⏳ محاولة الاتصال بـ: {url}")
            # قللنا وقت الانتظار لـ 60 ثانية بدل 120 عشان ما يعلق
            r = requests.post(url, data={"data": query},
                              headers={"User-Agent": "AgentScan/1.0"}, timeout=60)
            if r.status_code == 200:
                data = r.json()
                print("✅ تم جلب البيانات بنجاح!")
                break
            print(f"Overpass {url} -> {r.status_code}")
        except Exception as e:
            print(f"Overpass {url} فشل: {e}")
        
        time.sleep(2) # ننتظر ثانيتين قبل تجربة السيرفر التالي
    
    if not data:
        print("❌ كل السيرفرات فشلت في الاستجابة.")
        return []

    found, seen = [], set()
    for el in data.get("elements", []):
        tags = el.get("tags", {})
        if tags.get("brand") or tags.get("brand:wikidata"):
            continue  # سلاسل كبرى، خارج الفئة المستهدفة
        site = (tags.get("website") or tags.get("contact:website") or "").strip()
        if not site:
            continue
        if not site.startswith("http"):
            site = "https://" + site
        host = urlparse(site).netloc.lower()
        if not host or any(s in host for s in SOCIAL) or site in seen:
            continue
        name = tags.get("name:ar") or tags.get("name") or tags.get("name:en")
        if not name:
            continue
        seen.add(site)
        mail = (tags.get("email") or tags.get("contact:email") or "").strip().lower()
        found.append({
            "name": name,
            "url": site,
            "type": tags.get("amenity") or tags.get("shop") or "",
            "email": mail if EMAIL_RE.match(mail) else "",
        })
    random.shuffle(found)
    return found
