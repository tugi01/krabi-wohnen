#!/usr/bin/env python3
"""Kampfsport-Gyms aus Overture Maps -> site/data/gyms.json  (einmalig von Hand, nicht im täglichen Ablauf).

  uv run --with duckdb python scraper/gyms.py --country TH [--dtv]
  uv run --with duckdb python scraper/gyms.py --country VN

Warum: OpenStreetMap kennt in ganz Thailand nur rund 150 Muay-Thai-Gyms. Overture Maps (Orte von Meta, Foursquare,
Microsoft, offene Lizenz CDLA Permissive 2.0 / Apache 2.0) kennt etwa zehnmal so viele. Die App legt diese Liste über die
Orte aus OpenStreetMap (Dubletten < 80 m fallen in der App weg) und rechnet den Weg zum nächsten Gym selbst.

Auswahl  Name nennt die Sportart (Muay Thai, Boxen, Kickboxen, MMA) oder Overture führt den Ort als Boxschule.
         Hotels, Läden, Stadien, Fanseiten und Wettseiten fallen weg. Nur Orte mit Vertrauenswert >= 0,5.
Sportart aus dem Namen: Muay Thai, Kickboxen, Boxen, MMA, BJJ (BJJ allein reicht nicht).
--dtv    (nur Thailand) Jede eigene Internetseite eines Gyms wird EINMAL geladen (Startseite, höchstens eine
         Unterseite „Visa“). Nennt sie das Destination Thailand Visa, bekommt das Gym dtv = Adresse dieser Seite.
         Dazu die Gyms aus scraper/gyms-dtv-seed.json (von Hand gepflegt, je mit der Seite des Gyms als Beleg).
         Weist ein Server den Abruf ab (Verbindung getrennt, 403), wird nichts umgangen: das Gym bleibt ungeprüft,
         außer die Vorgabe trägt "belegt" (Seite auf anderem Weg gelesen, mit Datum).
         Das ist die Aussage des Gyms, keine amtliche Zulassung. Eine amtliche Liste gibt es nicht.
         Gyms, die nur eine Facebook-Seite haben, werden nicht geprüft (Facebook verbietet automatisches Auslesen).

Ausgabe  {"generated","country","source","count","dtv", "gyms":[[lat,lng,name,sport,web,dtv]]}
"""
import argparse
import concurrent.futures as cf
import html
import json
import math
import os
import re
import subprocess
import sys
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RELEASE = "2026-11-18.0"
BOX = {"TH": (97.0, 106.0, 5.0, 21.0), "VN": (102.0, 110.0, 8.0, 23.6)}
SPORTCAT = {"boxing_class", "boxing_gym", "muay_thai_club", "kickboxing_club"}
OKBASIC = {None, "sport_or_recreation_club", "sport_or_fitness_facility", "gym", "sports_and_recreation", "sport_league",
           "fitness_studio", "fitness_trainer", "school", "educational_service", "education",
           "community_or_social_organization", "organization"}
BAD = re.compile(r"hotel|resort|hostel|shop|store|restaurant|\bbar\b|cafe|coffee|stadium|สนามมวย|เวทีมวย|ร้าน|อุปกรณ์|equipment"
                 r"|massage|\bspa\b|\btv\b|news|magazine|ข่าว|fan ?club|แฟนคลับ|ทีเด็ด|วิเคราะห์|ตู้มวย|ถ่ายทอด|เซียน|มวยหู|มวยตู้"
                 r"|khách sạn|nhà hàng|quán|cửa hàng|dụng cụ|găng|bao cát", re.I)
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
NOT_OWN_SITE = re.compile(r"facebook\.|fb\.(com|me)|instagram\.|line\.me|lin\.ee|linktr\.ee|tiktok\.|youtube\.|youtu\.be|twitter\.|x\.com"
                          r"|google\.|goo\.gl|wa\.me|whatsapp|tripadvisor|booking\.com|agoda|airbnb|shopee|lazada|wongnai|zalo\.me", re.I)
RX_DTV = re.compile(r"\bDTV\b|destination thailand visa", re.I)


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def sports(name):
    s = []
    if re.search(r"muay|(?<!ห)มวย|thai ?boxing|quyền thái", name, re.I):
        s.append("Muay Thai")
    if re.search(r"kick[- ]?box", name, re.I):
        s.append("Kickboxen")
    if re.search(r"(?<!thai )(?<!thai)(?<!kick)(?<!kick-)(?<!kick )boxing|\bboxe?\b|quyền anh|มวยสากล", name, re.I):
        s.append("Boxen")
    if re.search(r"\bmma\b|mixed martial", name, re.I):
        s.append("MMA")
    if re.search(r"jiu|\bbjj\b", name, re.I):
        s.append("BJJ")
    return s


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def overture(country, cache):
    if os.path.exists(cache):
        return json.load(open(cache, encoding="utf-8"))
    import duckdb
    x0, x1, y0, y1 = BOX[country]
    con = duckdb.connect()
    con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    src = f"s3://overturemaps-us-west-2/release/{RELEASE}/theme=places/type=place/*"
    log("Overture wird gelesen (rund eine Minute) …")
    rows = con.execute(f"""
      SELECT names.primary, taxonomy.primary, basic_category, confidence, websites,
             (bbox.ymin+bbox.ymax)/2, (bbox.xmin+bbox.xmax)/2, operating_status
      FROM read_parquet('{src}', hive_partitioning=1)
      WHERE bbox.xmin BETWEEN {x0} AND {x1} AND bbox.ymin BETWEEN {y0} AND {y1} AND addresses[1].country = '{country}'
        AND (regexp_matches(coalesce(taxonomy.primary,''), 'martial|boxing|muay|kickbox|mma')
          OR regexp_matches(lower(coalesce(names.primary,'')), 'muay|boxing|kick[- ]?box|มวย|mma|quyền|boxe'))
    """).fetchall()
    out = [dict(name=r[0], cat=r[1], basic=r[2], conf=r[3], web=r[4] or [], lat=r[5], lng=r[6], status=r[7]) for r in rows]
    json.dump(out, open(cache, "w", encoding="utf-8"), ensure_ascii=False)
    return out


def select(rows, country):
    out = []
    for r in rows:
        n = (r["name"] or "").strip()
        if not n or BAD.search(n) or (r["conf"] or 0) < 0.5 or r.get("status") in ("closed", "permanently_closed"):
            continue
        s = sports(n)
        if r["cat"] in SPORTCAT and not s:
            s = ["Muay Thai" if country == "TH" else "Boxen"]
        if not [x for x in s if x != "BJJ"]:
            continue
        if not (r["cat"] in SPORTCAT or r["cat"] == "martial_arts_club" or r["basic"] in OKBASIC):
            continue
        web = next((w for w in r["web"] if w and not NOT_OWN_SITE.search(w)), None)
        out.append(dict(name=re.sub(r"\s+", " ", n), lat=round(r["lat"], 5), lng=round(r["lng"], 5), sport=s, web=web, conf=r["conf"]))
    # Dubletten: derselbe Ort mehrfach (< 60 m) -> der mit dem höheren Vertrauenswert bleibt, Internetseite wird übernommen
    out.sort(key=lambda g: -g["conf"])
    grid, keep = {}, []
    for g in out:
        k = (int(g["lat"] * 100), int(g["lng"] * 100))
        dup = next((o for dy in (-1, 0, 1) for dx in (-1, 0, 1) for o in grid.get((k[0] + dy, k[1] + dx), []) if km((g["lat"], g["lng"]), (o["lat"], o["lng"])) < 0.06), None)
        if dup:
            dup["web"] = dup["web"] or g["web"]
            dup["sport"] += [x for x in g["sport"] if x not in dup["sport"]]
            continue
        grid.setdefault(k, []).append(g)
        keep.append(g)
    return keep


def get(url, _retry=False):
    try:
        r = subprocess.run(["curl", "-sL", "-m", "25", "--max-filesize", "4000000", "-A", UA, "-w", "\n%{http_code} %{url_effective}", url],
                           capture_output=True, timeout=40)
        body = r.stdout.decode("utf-8", "replace")
        page, _, tail = body.rpartition("\n")
        code, _, final = tail.partition(" ")
        if code in ("000", "502", "503") and not _retry:      # ein zweiter Versuch, über https
            return get(re.sub(r"^http://", "https://", url), True)
        return (page if code == "200" else ""), final or url, code
    except Exception as e:  # noqa: BLE001
        return "", url, str(e)[:40]


def text_of(page):
    page = re.sub(r"<(script|style|noscript)[\s\S]*?</\1>", " ", page, flags=re.I)
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", page)))


def dtv_check(url):
    """-> (Adresse der DTV-Seite | None, Beleg, Status)"""
    if not re.match(r"https?://", url):
        url = "http://" + url
    page, final, code = get(url)
    if not page:
        return None, "", code
    host = urlparse(final).netloc
    links = [(urljoin(final, html.unescape(h)), text_of(t)) for h, t in re.findall(r'<a\b[^>]*?href="([^"#]+)"[^>]*>([\s\S]*?)</a>', page)]
    own = [(h, t) for h, t in links if urlparse(h).netloc.replace("www.", "") == host.replace("www.", "")]
    for h, t in own:
        if re.search(r"dtv|destination-thailand-visa", h, re.I) or RX_DTV.search(t):
            return h, f"Link „{t.strip()[:60]}“", code
    txt = text_of(page)
    m = RX_DTV.search(txt)
    if m:
        return final, txt[max(0, m.start() - 70):m.end() + 90].strip(), code
    visa = next((h for h, t in own if re.search(r"visa", h + " " + t, re.I)), None)
    if visa:
        p2, f2, c2 = get(visa)
        t2 = text_of(p2)
        m = RX_DTV.search(t2)
        if m:
            return f2, t2[max(0, m.start() - 70):m.end() + 90].strip(), c2
    return None, "", code


def add_dtv(gyms, report):
    todo = [g for g in gyms if g["web"]]
    log(f"DTV: {len(todo)} eigene Internetseiten von {len(gyms)} Gyms werden einmal geladen")
    rep = []
    # Ergebnisse bleiben gemerkt: eine Seite, die einmal geantwortet hat, wird nicht noch einmal geladen.
    # Nur Seiten ohne Antwort (Zeitüberschreitung, 5xx) kommen beim nächsten Lauf wieder dran.
    memo_file = os.path.join(ROOT, "scraper", ".gyms-dtv-memo.json")
    memo = json.load(open(memo_file, encoding="utf-8")) if os.path.exists(memo_file) else {}

    def check(url):
        if url in memo and memo[url][2] in ("200", "404", "403", "400"):
            return memo[url]
        memo[url] = list(dtv_check(url))
        return memo[url]

    with cf.ThreadPoolExecutor(4) as ex:       # jede Seite gehört einem anderen Gym: je Seite nur ein Abruf
        for g, (u, why, code) in zip(todo, ex.map(lambda g: check(g["web"]), todo)):
            rep.append(dict(name=g["name"], web=g["web"], code=code, dtv=u, why=why))
            if u:
                g["dtv"] = u
    seed_file = os.path.join(ROOT, "scraper", "gyms-dtv-seed.json")
    if os.path.exists(seed_file):
        for s in json.load(open(seed_file, encoding="utf-8")):
            host = lambda x: urlparse(x or "").netloc.replace("www.", "")
            if any(g.get("dtv") and host(s["dtv"]) in (host(g["dtv"]), host(g["web"])) for g in gyms):
                continue                       # dieses Gym ist über seine eigene Seite schon erkannt
            u, why, code = (s["dtv"], s["belegt"], "von Hand") if s.get("belegt") else check(s["dtv"])
            ok = bool(u) or (code == "200" and bool(re.search(r"dtv|destination-thailand-visa", s["dtv"], re.I)))
            rep.append(dict(name=s["name"], web=s["dtv"], code=code, dtv=u or (s["dtv"] if ok else None), why="Vorgabe: " + (why or "Adresse nennt DTV"), seed=True))
            if not ok:
                log("  Vorgabe ohne Beleg, übersprungen:", s["name"], code)
                continue
            near = min(gyms, key=lambda g: km((g["lat"], g["lng"]), (s["lat"], s["lng"])))
            if km((near["lat"], near["lng"]), (s["lat"], s["lng"])) < 0.15:
                near.setdefault("dtv", u or s["dtv"])
                near["web"] = near["web"] or s.get("web")
            else:
                gyms.append(dict(name=s["name"], lat=round(s["lat"], 5), lng=round(s["lng"], 5), sport=["Muay Thai"], web=s.get("web"), dtv=u or s["dtv"], conf=1))
    json.dump(memo, open(memo_file, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(rep, open(report, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    log(f"DTV: {sum(1 for g in gyms if g.get('dtv'))} Gyms nennen das DTV, Bericht {report}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--country", required=True, choices=sorted(BOX))
    ap.add_argument("--dtv", action="store_true")
    ap.add_argument("--out", default=os.path.join(ROOT, "site", "data", "gyms.json"))
    ap.add_argument("--cache", default="")
    a = ap.parse_args()
    tmp = os.environ.get("TMPDIR", "/tmp")
    rows = overture(a.country, a.cache or os.path.join(tmp, f"overture-gyms-{a.country}-{RELEASE}.json"))
    gyms = select(rows, a.country)
    log(f"{a.country}: {len(rows)} Treffer in Overture, {len(gyms)} Gyms nach Auswahl, {sum(1 for g in gyms if g['web'])} mit eigener Internetseite")
    if a.dtv:
        add_dtv(gyms, os.path.join(tmp, f"gyms-dtv-report-{a.country}.json"))
    gyms.sort(key=lambda g: (g["lat"], g["lng"]))
    out = {"generated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M+00:00"), "country": a.country,
           "source": f"Overture Maps {RELEASE} (Meta, Foursquare, Microsoft)", "count": len(gyms),
           "dtv": sum(1 for g in gyms if g.get("dtv")),
           "gyms": [[g["lat"], g["lng"], g["name"], ", ".join(g["sport"]), g["web"] or "", g.get("dtv") or ""] for g in gyms]}
    with open(a.out, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    log(f"geschrieben: {a.out} ({os.path.getsize(a.out)} Bytes)")


if __name__ == "__main__":
    main()
