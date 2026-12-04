"""
discovery.py — اكتشاف الأنشطة تلقائيًا من OpenStreetMap (مجاني وبدون مفتاح).

مصمم لخوادم Overpass المزدحمة:
- استعلام صغير لكل نوع نشاط، ضمن مربع جغرافي (أخف بكثير من البحث بالاسم).
- التقدم يُحفظ في candidates.json: كل تشغيل يكمل الأنواع الناقصة فقط،
  فحتى لو فشلت الخوادم اليوم يكتمل العمل خلال عدة تشغيلات.
- الأنشطة المجمّعة تُستخدم فورًا ولو كان الجمع جزئيًا.
- بعد اكتمال كل الأنواع يُعاد التحديث كل 14 يومًا.
- احتياطي أخير: ملف companies.csv (اختياري).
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
REFRESH_DAYS = 14
DISCOVERY_BUDGET_SEC = 240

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
HEADERS = {"User-Agent": "AgentScan/1.0 (github.com agentscan-bot)"}

_fails = {}
_last_good = None


# ---------- النطاق الجغرافي ----------
def _area_clause(area_name, area_iso):
    if area_iso:
        return f'area["ISO3166-1"="{area_iso}"][admin_level=2]->.a;'
    return f'area["name:en"="{area_name.replace(chr(34), "")}"]->.a;'


MAX_BBOX_SPAN = 0.15   # درجة ≈ 16 كم: نكتفي بقلب المدينة بدل المحافظة كلها


def _clamp_bbox(bbox, max_span=MAX_BBOX_SPAN):
    """يقص المربع الكبير حول مركزه. الصيغة: 'جنوب,غرب,شمال,شرق'."""
    try:
        s_, w, n, e = [float(x) for x in bbox.split(",")]
    except Exception:
        return bbox
    half = max_span / 2
    if n - s_ > max_span:
        c = (s_ + n) / 2
        s_, n = c - half, c + half
    if e - w > max_span:
        c = (w + e) / 2
        w, e = c - half, c + half
    return f"{s_:.5f},{w:.5f},{n:.5f},{e:.5f}"


def _bbox_for(area_name, area_iso, cache, allow_env=True):
    """مربع جغرافي 'جنوب,غرب,شمال,شرق'. يعيد None لاستخدام البحث بالمنطقة."""
    env = os.getenv("AREA_BBOX", "").strip()
    if env and allow_env:
        return env
    if area_iso:
        return None
    if cache.get("bbox"):
        cache["bbox"] = _clamp_bbox(cache["bbox"])
        return cache["bbox"]
    params = {"q": area_name, "format": "jsonv2", "limit": 1, "featuretype": "settlement"}
    country = os.getenv("AREA_COUNTRY", "lb").strip()   # يمنع الخلط بين مدن بنفس الاسم
    if country:
        params["countrycodes"] = country
    try:
        r = requests.get("https://nominatim.openstreetmap.org/search",
                         params=params, headers=HEADERS, timeout=20)
        data = r.json()
        if data:
            s_, n, w, e = data[0]["boundingbox"]
            cache["bbox"] = _clamp_bbox(f"{s_},{w},{n},{e}")
            print(f"📍 المربع الجغرافي لـ {area_name}: {cache['bbox']}")
            return cache["bbox"]
    except Exception as e:
        print(f"   تعذر تحديد الموقع الجغرافي: {type(e).__name__}")
    return None


def _query(key, value, bbox, area):
    head, flt = ("", f"({bbox})") if bbox else (area, "(area.a)")
    return f"""[out:json][timeout:25];
{head}
(
  nwr["{key}"="{value}"]["website"]{flt};
  nwr["{key}"="{value}"]["contact:website"]{flt};
);
out tags 300;"""


# ---------- الجلب ----------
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
            r = requests.post(url, data={"data": query}, headers=HEADERS, timeout=(10, 35))
            if r.status_code == 200:
                _last_good = url
                return r.json().get("elements", [])
            print(f"   {host} -> {r.status_code}")
        except Exception as e:
            print(f"   {host} فشل: {type(e).__name__}")
        _fails[url] = _fails.get(url, 0) + 1
    return None


def _host(url):
    h = urlparse(url).netloc.lower().split(":")[0]
    return h[4:] if h.startswith("www.") else h


def _dedupe_hosts(items):
    seen, out = set(), []
    for i in items:
        h = _host(i["url"])
        if h not in seen:
            seen.add(h)
            out.append(i)
    return out


CHAIN_KEYWORDS = ("spinneys", "carrefour", "starbucks", "mcdonald", "kfc", "burger king",
                  "pizza hut", "domino", "hardee", "subway", "costa coffee", "tim hortons",
                  "dunkin", "papa john", "eataly", "ikea", "lulu hyper", "monoprix")


def _is_chain(name, url):
    """سلاسل كبرى خارج الفئة المستهدفة (الأنشطة الصغيرة والمتوسطة)."""
    name = (name or "").lower()
    host = urlparse(url).netloc.lower()
    return any(k in name or k.replace(" ", "") in host for k in CHAIN_KEYWORDS)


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
    if _is_chain(name, site):
        return None
    mail = (tags.get("email") or tags.get("contact:email") or "").strip().lower()
    return {
        "name": name,
        "url": site,
        "type": tags.get("amenity") or tags.get("shop") or "",
        "email": mail if EMAIL_RE.match(mail) else "",
    }


# ---------- الذاكرة المحفوظة (لكل مدينة قسم مستقل) ----------
def _load_all():
    data = {}
    if os.path.exists(CACHE_FILE):
        try:
            with open(CACHE_FILE, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            data = {}
    if "areas" not in data:
        # تحويل الصيغة القديمة (منطقة واحدة) إلى الصيغة الجديدة
        old = data.get("area")
        keep = {k: data[k] for k in ("items", "types_done", "complete_time", "bbox") if k in data}
        data = {"areas": {old: keep} if old else {}}
    return data


def _save_all(data):
    with open(CACHE_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def _from_csv():
    if not os.path.exists(CSV_FILE):
        return []
    with open(CSV_FILE, encoding="utf-8") as f:
        return [{"name": r["name"], "url": r["url"],
                 "type": r.get("type", ""), "email": ""} for r in csv.DictReader(f)]


def _has_pending(cache):
    labels = [f"{k}={v}" for k, v in TYPES]
    done = cache.get("types_done", [])
    if all(l in done for l in labels):
        ct = cache.get("complete_time", 0)
        return bool(ct) and (time.time() - ct) / 86400 > REFRESH_DAYS
    return True


def _discover_area(area, is_iso, cache, deadline, allow_env, can_fetch=True):
    """يجمع أنشطة مدينة واحدة، ويكمل الأنواع الناقصة فقط. يعيد قائمة أنشطتها."""
    cache.setdefault("items", [])
    cache.setdefault("types_done", [])
    cache.setdefault("complete_time", 0)
    labels = [f"{k}={v}" for k, v in TYPES]

    complete = all(l in cache["types_done"] for l in labels)
    if complete and cache["complete_time"] and \
            (time.time() - cache["complete_time"]) / 86400 > REFRESH_DAYS:
        cache["types_done"], cache["complete_time"] = [], 0

    pending = [(k, v) for k, v in TYPES if f"{k}={v}" not in cache["types_done"]]
    items = _dedupe_hosts([i for i in cache["items"]
                           if not _blocked(i["url"]) and not _is_chain(i["name"], i["url"])])
    seen = {_host(i["url"]) for i in items}

    if pending and not can_fetch:
        print(f"⏭️ {area}: دورها في تشغيل لاحق ({len(items)} نشاط محفوظ)")
    elif pending:
        cache["attempts"] = cache.get("attempts", 0) + 1
        print(f"🌍 {area}: جلب الأنشطة ({len(pending)} نوع متبقٍ)...")
        bbox = None if is_iso else _bbox_for(area, "", cache, allow_env)
        clause = _area_clause("" if is_iso else area, area if is_iso else "")
        random.shuffle(pending)
        for key, value in pending:
            if time.time() > deadline:
                print("انتهت مهلة الاكتشاف، سنكمل في التشغيل القادم.")
                break
            print(f"⏳ {area}: {key}={value}")
            elements = _fetch(_query(key, value, bbox, clause), deadline)
            if elements is None:
                continue
            for el in elements:
                biz = _to_business(el.get("tags", {}))
                if biz and _host(biz["url"]) not in seen:
                    seen.add(_host(biz["url"]))
                    items.append(biz)
            cache["types_done"].append(f"{key}={value}")
            time.sleep(2)
        if all(l in cache["types_done"] for l in labels) and not cache["complete_time"]:
            cache["complete_time"] = time.time()
        print(f"💾 {area}: {len(items)} نشاط ({len(cache['types_done'])}/{len(TYPES)} أنواع)")
    cache["items"] = items
    return items


# ---------- الواجهة ----------
def discover(area_names="Beirut", area_iso=""):
    """area_names: مدينة أو عدة مدن مفصولة بفاصلة، مثل: Beirut,Tripoli,Sidon"""
    data = _load_all()
    if area_iso:
        targets = [(area_iso, True)]
    else:
        targets = [(a.strip(), False) for a in area_names.split(",") if a.strip()] or [("Beirut", False)]

    deadline = time.time() + DISCOVERY_BUDGET_SEC
    for area, _ in targets:
        data["areas"].setdefault(area, {})

    # نجلب مدينة واحدة فقط في كل تشغيل: الأقل محاولات أولًا، فلا تُحرم مدينة بسبب تعثّر أخرى
    candidates = [a for a, _ in targets if _has_pending(data["areas"][a])]
    target = min(candidates, key=lambda a: data["areas"][a].get("attempts", 0)) if candidates else None

    merged = []
    for area, is_iso in targets:
        merged += _discover_area(area, is_iso, data["areas"][area], deadline,
                                 allow_env=len(targets) == 1, can_fetch=(area == target))
    _save_all(data)

    merged = _dedupe_hosts(merged)
    if not merged:
        print("❌ لا نتائج. أجرّب الملف اليدوي companies.csv")
        merged = _from_csv()
    print(f"🧭 المجموع: {len(merged)} نشاط في {len(targets)} منطقة")
    random.shuffle(merged)
    return merged

