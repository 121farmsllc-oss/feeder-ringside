#!/usr/bin/env python3
"""Update market_averages.json with current USDA AMS feeder cattle auction averages.

Standard library + poppler's `pdftotext` only. Reads the latest USDA AMS Livestock,
Poultry & Grain Market News "Livestock Weighted Average Report" PDFs published at
https://www.ams.usda.gov/mnreports/ams_<id>.pdf (public, no key needed).

Beef-breed steers / heifers (Medium and Large 1, Per Cwt / Actual Wt):
  Same markets and method as the Sep 18, 2026 baseline: Joplin MO, Oklahoma City OK,
  Russell IA, Knoxville IA, Bassett NE, Kearney NE, Ogallala NE, Beaver OK,
  Torrington WY, Sioux Falls SD. Within each market, lots are head-weighted by
  weight band; then a simple (equal-weight) average across markets.
  Lots flagged Unweaned, Fleshy, Fancy, Value Added, Spayed, Full, Thin Fleshed,
  Replacement or NHTC are left out. Only each market's latest posted report is used,
  and only if it is no more than BEEF_MAX_AGE_DAYS old.

Holstein / dairy steers (Dairy Steers Large 3, Per Cwt / Actual Wt):
  USDA AMS dairy feeder sales: East Tennessee Livestock Center Graded Holstein Steer
  Sale (AMS_2072, monthly) and Centennial Livestock Monthly Dairy Feeder Sale,
  Fort Collins CO (AMS_1898). Same head-weighted-within-market, equal-across-markets
  method. Reports up to HOLSTEIN_MAX_AGE_DAYS old are used (these sales are monthly).
  A band with no qualifying lots is written as null (shown as N/A).
  Holstein feeder heifers: N/A (kept null, as before).

Never invents prices: if fewer than MIN_BEEF_MARKETS beef markets are retrieved, or
fewer than MIN_BEEF_BANDS beef steer bands can be filled, the existing
market_averages.json is left unchanged and the script exits 2.

Usage: python3 scripts/update_market_averages.py [--out market_averages.json] [--dry-run]
       [--today YYYY-MM-DD] [--pdf-dir DIR]   (DIR = use already-downloaded <id>.pdf files)
Exit code 0 = written or unchanged, 2 = no usable data (existing file left alone).
"""
import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.request
from zoneinfo import ZoneInfo

CT = ZoneInfo("America/Chicago")
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36"
URL = "https://www.ams.usda.gov/mnreports/ams_{id}.pdf"

BEEF_MARKETS = [
    ("1245", "Joplin MO"), ("1280", "OKC OK"), ("2159", "Russell IA"), ("2151", "Knoxville IA"),
    ("1852", "Bassett NE"), ("1848", "Kearney NE"), ("1850", "Ogallala NE"), ("3794", "Beaver OK"),
    ("2103", "Torrington WY"), ("2026", "Sioux Falls SD"),
]
MIDWEST = {"Russell IA", "Knoxville IA", "Sioux Falls SD"}
HOLSTEIN_MARKETS = [
    ("2072", "East TN graded Holstein"), ("1898", "Centennial CO dairy feeder"),
]
BANDS = [(300, 400), (400, 500), (500, 600), (600, 700), (700, 800), (800, 900), (900, 1000)]
BAND_KEYS = [f"{lo}-{hi}" for lo, hi in BANDS]
EXCLUDE_FLAGS = ("unweaned", "fleshy", "fancy", "value added", "spayed", "full", "thin fleshed",
                 "replacement", "nhtc")
BEEF_MAX_AGE_DAYS = 21
HOLSTEIN_MAX_AGE_DAYS = 45
MIN_BEEF_MARKETS = 4
MIN_BEEF_BANDS = 5
MON = ["", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def fetch_pdf(rid, pdf_dir=None):
    if pdf_dir:
        p = os.path.join(pdf_dir, f"{rid}.pdf")
        return open(p, "rb").read() if os.path.exists(p) else None
    req = urllib.request.Request(URL.format(id=rid), headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        data = r.read()
    return data if data[:4] == b"%PDF" else None


def pdf_text(data):
    with tempfile.NamedTemporaryFile(suffix=".pdf") as f:
        f.write(data)
        f.flush()
        out = subprocess.run(["pdftotext", "-layout", f.name, "-"], capture_output=True, timeout=60)
    if out.returncode != 0:
        raise RuntimeError("pdftotext failed")
    return out.stdout.decode("utf-8", "replace")


def report_date(text):
    m = re.search(r"Weighted Average Report for\s+(\d{1,2})/(\d{1,2})/(\d{4})(?:\s*-\s*(\d{1,2})/(\d{1,2})/(\d{4}))?",
                  text)
    if not m:
        return None
    if m.group(4):
        return dt.date(int(m.group(6)), int(m.group(4)), int(m.group(5)))
    return dt.date(int(m.group(3)), int(m.group(1)), int(m.group(2)))


SECTION_RE = re.compile(r"^\s*([A-Z][A-Z/ ]+?)\s+-\s+(.+?)\s+\((Per [^)]+)\)\s*$")
ROW_RE = re.compile(r"^\s*(\d[\d,]*)\s+(\d+(?:\s*-\s*\d+)?)\s+(\d+)\s+([\d.,]+(?:\s*-\s*[\d.,]+)?)\s+([\d,]+\.\d+)\s*(.*?)\s*$")


def parse_sections(text):
    """Return {(class, grade): [rows]} where a row is dict(head, wt, price, flag)."""
    sections, cur = {}, None
    for line in text.splitlines():
        m = SECTION_RE.match(line)
        if m and "Head" not in line:
            cls, grade, unit = m.group(1).strip(), m.group(2).strip(), m.group(3)
            cur = (cls, grade) if unit.startswith("Per Cwt") else None
            if cur:
                sections.setdefault(cur, [])
            continue
        if re.match(r"^\s*(FEEDER CATTLE|SLAUGHTER CATTLE|REPLACEMENT CATTLE|Please Note)", line):
            if not line.strip().startswith("FEEDER"):
                cur = None
            continue
        if cur is None:
            continue
        r = ROW_RE.match(line)
        if not r:
            continue
        try:
            head = int(r.group(1).replace(",", ""))
            wt = int(r.group(3))
            price = float(r.group(5).replace(",", ""))
        except ValueError:
            continue
        if head <= 0 or not (100 <= wt <= 1600) or not (50 <= price <= 1500):
            continue
        sections[cur].append({"head": head, "wt": wt, "price": price, "flag": r.group(6).strip()})
    return sections


def band_of(wt):
    for lo, hi in BANDS:
        last = hi == BANDS[-1][1]
        if lo <= wt < hi or (last and wt == hi):
            return f"{lo}-{hi}"
    return None


def market_bands(rows, exclude_flags=True):
    acc = {}
    used = 0
    for r in rows:
        flag = r["flag"].lower()
        if exclude_flags and any(f in flag for f in EXCLUDE_FLAGS):
            continue
        b = band_of(r["wt"])
        if not b:
            continue
        a = acc.setdefault(b, [0, 0.0])
        a[0] += r["head"]
        a[1] += r["head"] * r["price"]
        used += r["head"]
    return {b: v[1] / v[0] for b, v in acc.items() if v[0] > 0}, used


def load_market(rid, name, pdf_dir):
    try:
        data = fetch_pdf(rid, pdf_dir)
        if not data:
            return {"id": rid, "name": name, "error": "no PDF"}
        text = pdf_text(data)
        d = report_date(text)
        title = next((l.strip() for l in text.splitlines() if l.strip()), "")
        return {"id": rid, "name": name, "date": d, "title": title, "sections": parse_sections(text)}
    except Exception as e:  # network, parse, pdftotext
        return {"id": rid, "name": name, "error": f"{type(e).__name__}: {e}"}


def avg_across(markets, key):
    """markets: list of (name, bands dict). Returns per-band stats."""
    out = {}
    for b in BAND_KEYS:
        vals = [(nm, m[b]) for nm, m in markets if b in m]
        if not vals:
            out[b] = None
            continue
        prices = [v for _, v in vals]
        out[b] = {"avg": round(sum(prices) / len(prices), 2), "min": round(min(prices), 2),
                  "max": round(max(prices), 2), "n": len(prices),
                  "markets": [nm for nm, _ in vals],
                  "flag": "THIN" if len(prices) < 2 else ""}
    return out


def series(stats):
    return {b: (stats[b]["avg"] if stats[b] else None) for b in BAND_KEYS}


def fmt_md(d):
    return f"{MON[d.month]} {d.day}"


def week_label(d0, d1):
    if d0 == d1:
        return f"{fmt_md(d1)}, {d1.year}"
    if d0.month == d1.month:
        return f"{MON[d0.month]} {d0.day}\u2013{d1.day}, {d1.year}"
    if d0.year == d1.year:
        return f"{fmt_md(d0)}\u2013{fmt_md(d1)}, {d1.year}"
    return f"{fmt_md(d0)}, {d0.year}\u2013{fmt_md(d1)}, {d1.year}"


def main():
    ap = argparse.ArgumentParser()
    here = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    ap.add_argument("--out", default=os.path.join(here, "market_averages.json"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--today")
    ap.add_argument("--pdf-dir")
    a = ap.parse_args()
    today = dt.date.fromisoformat(a.today) if a.today else dt.datetime.now(CT).date()

    notes, sources = [], []
    beef = {"steer": [], "heifer": []}
    midwest = {"steer": [], "heifer": []}
    beef_dates = []
    for rid, name in BEEF_MARKETS:
        m = load_market(rid, name, a.pdf_dir)
        if m.get("error") or not m.get("date"):
            notes.append(f"{name} (AMS_{rid}): not retrieved ({m.get('error', 'no report date')})")
            continue
        age = (today - m["date"]).days
        if age > BEEF_MAX_AGE_DAYS or age < -1:
            notes.append(f"{name} (AMS_{rid}): latest report {m['date']} is {age} days old; skipped")
            continue
        s, _ = market_bands(m["sections"].get(("STEERS", "Medium and Large 1"), []))
        h, _ = market_bands(m["sections"].get(("HEIFERS", "Medium and Large 1"), []))
        if not s and not h:
            notes.append(f"{name} (AMS_{rid}): no Medium and Large 1 feeder rows found; skipped")
            continue
        beef["steer"].append((name, s))
        beef["heifer"].append((name, h))
        if name in MIDWEST:
            midwest["steer"].append((name, s))
            midwest["heifer"].append((name, h))
        beef_dates.append(m["date"])
        sources.append({"id": f"AMS_{rid}", "market": name, "title": m["title"], "date": m["date"].isoformat(),
                        "class": "beef"})

    hol = []
    hol_dates = []
    for rid, name in HOLSTEIN_MARKETS:
        m = load_market(rid, name, a.pdf_dir)
        if m.get("error") or not m.get("date"):
            notes.append(f"{name} (AMS_{rid}): not retrieved ({m.get('error', 'no report date')})")
            continue
        age = (today - m["date"]).days
        if age > HOLSTEIN_MAX_AGE_DAYS or age < -1:
            notes.append(f"{name} (AMS_{rid}): latest report {m['date']} is {age} days old; skipped")
            continue
        s, _ = market_bands(m["sections"].get(("DAIRY STEERS", "Large 3"), []))
        if not s:
            notes.append(f"{name} (AMS_{rid}): no Dairy Steers Large 3 rows found; skipped")
            continue
        hol.append((name, s))
        hol_dates.append(m["date"])
        sources.append({"id": f"AMS_{rid}", "market": name, "title": m["title"], "date": m["date"].isoformat(),
                        "class": "holstein"})

    bs = avg_across(beef["steer"], "steer")
    bh = avg_across(beef["heifer"], "heifer")
    hs = avg_across(hol, "holstein") if hol else {b: None for b in BAND_KEYS}
    filled = sum(1 for b in BAND_KEYS if bs[b])
    if len(beef_dates) < MIN_BEEF_MARKETS or filled < MIN_BEEF_BANDS:
        print(f"No usable USDA data: {len(beef_dates)} beef markets, {filled} steer bands. "
              f"{a.out} left unchanged.", file=sys.stderr)
        for n_ in notes:
            print("  " + n_, file=sys.stderr)
        return 2

    for b in BAND_KEYS:
        if not hs[b]:
            notes.append(f"Holstein steers {b}: no recent USDA Dairy Steers Large 3 lots; shown as N/A")
    if not hol:
        notes.append("Holstein steers: no recent USDA dairy feeder reports; all bands N/A")

    all_dates = beef_dates + hol_dates
    d0, d1 = min(all_dates), max(all_dates)
    beef_lbl = week_label(min(beef_dates), max(beef_dates))
    hol_lbl = week_label(min(hol_dates), max(hol_dates)) if hol_dates else "none"
    beef_names = ", ".join(f"{nm} {d.strftime('%-m/%-d')}" for (nm, _), d in
                           zip(beef["steer"], beef_dates))
    hol_names = ", ".join(f"{s['market']} {dt.date.fromisoformat(s['date']).strftime('%-m/%-d')}"
                          for s in sources if s["class"] == "holstein")
    footnote = (f"USDA AMS auction reports. Beef Med/Lg 1 ({beef_lbl}): {beef_names}. "
                f"Holstein/dairy steers Large 3 ({hol_lbl}): {hol_names or 'no recent USDA report'}. "
                "Head-weighted within each market, then averaged across markets. "
                "Holstein feeder heifers N/A. Not financial advice.")
    skipped = [n_ for n_ in notes if "skipped" in n_ or "not retrieved" in n_]
    if skipped:
        footnote += " Skipped: " + "; ".join(skipped) + "."

    payload = {
        "schema": 1,
        "marketAveragesAsOf": d1.isoformat(),
        "asOf": d1.isoformat(),
        "weekLabel": week_label(d0, d1),
        "beefWeekLabel": beef_lbl,
        "holsteinWeekLabel": hol_lbl,
        "grade": "Beef Med/Lg 1 \u00b7 Holstein dairy steers Large 3",
        "source": "USDA AMS Livestock, Poultry & Grain Market News auction reports",
        "sourceShort": "USDA AMS auction reports",
        "generatedAt": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
        "footnote": footnote,
        "bands": [{"band": f"{lo}-{hi}", "lo": lo, "hi": hi} for lo, hi in BANDS],
        "beef": {"steer": series(bs), "heifer": series(bh)},
        "holstein": {"steer": series(hs), "heifer": None},
        "midwest": {"steer": series(avg_across(midwest["steer"], "steer")),
                    "heifer": series(avg_across(midwest["heifer"], "heifer"))},
        "detail": {"beefSteer": bs, "beefHeifer": bh, "holsteinSteer": hs},
        "sources": sources,
        "notes": notes,
    }

    # Keep generatedAt stable when nothing else changed, so weekly runs don't churn the file.
    old = None
    try:
        with open(a.out) as f:
            old = json.load(f)
    except Exception:
        pass
    if old:
        strip = lambda d: {k: v for k, v in d.items() if k != "generatedAt"}
        if strip(old) == strip(payload):
            print(f"unchanged (asOf {payload['asOf']})")
            return 0
        # Never replace newer data with older data.
        if str(old.get("asOf") or old.get("marketAveragesAsOf") or "") > payload["asOf"]:
            print(f"existing file is newer ({old.get('asOf')}); not overwriting with {payload['asOf']}")
            return 0

    print(json.dumps({k: payload[k] for k in ("asOf", "weekLabel", "beef", "holstein")}, indent=1))
    for n_ in notes:
        print("note:", n_)
    if a.dry_run:
        return 0
    tmp = a.out + ".tmp"
    with open(tmp, "w") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, a.out)
    print(f"wrote {a.out} (asOf {payload['asOf']})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
