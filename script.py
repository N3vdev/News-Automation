"""
GDELT test script — standalone, does not touch the main app.
Queries GDELT for green hydrogen company announcements over the last 1 year.
Saves results to gdelt_test_results.txt

Run: python script.py
"""

import requests
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

# ── Config ────────────────────────────────────────────────────────────────────
OUTPUT_FILE  = "gdelt_test_results.txt"
MAX_RECORDS  = 250          # GDELT max per call
DELAY_SECS   = 3.0         # polite delay between queries
RETRY_DELAYS = [5, 15, 30] # backoff on 429: wait this many seconds then retry
DAYS_BACK    = 90

# Date range
END_DT   = datetime.now(timezone.utc).replace(tzinfo=None)
START_DT = END_DT - timedelta(days=DAYS_BACK)
START_STR = START_DT.strftime("%Y%m%d%H%M%S")
END_STR   = END_DT.strftime("%Y%m%d%H%M%S")

# Queries — focused on company project announcements, last 3 months
QUERIES = [
    '"green hydrogen" project announced company',
    '"green hydrogen" project launches company',
    '"green hydrogen" plant construction company announced',
    '"green hydrogen" facility company investment announced',
    '"green hydrogen" electrolyzer company project',
    '"green hydrogen" production company project award',
    '"green hydrogen" company groundbreaking inauguration',
    '"green hydrogen" company contract signed project',
    '"renewable hydrogen" company project announcement',
    '"green hydrogen" company "final investment decision"',
    '"hydrogen" electrolyzer company commissioned announced',
    '"green hydrogen" company expansion new plant',
]

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"

# ── Helpers ───────────────────────────────────────────────────────────────────
def log(msg: str, file_handle=None):
    ts  = datetime.now().strftime("%H:%M:%S")
    out = f"[{ts}] {msg}"
    print(out)
    if file_handle:
        file_handle.write(out + "\n")
        file_handle.flush()

def domain(url: str) -> str:
    try:
        return urlparse(url).netloc.replace("www.", "")
    except Exception:
        return url

def fetch_gdelt(query: str, log_fn) -> list[dict]:
    """Query GDELT Doc API and return list of {url, title, date, domain}.
    Retries on 429 with exponential backoff."""
    params = {
        "query":         query,
        "mode":          "artlist",
        "format":        "json",
        "maxrecords":    MAX_RECORDS,
        "startdatetime": START_STR,
        "enddatetime":   END_STR,
        "sort":          "DateDesc",
    }

    attempts = [0] + list(RETRY_DELAYS)  # attempt 0 = first try, then retries
    for attempt_idx, wait in enumerate(attempts):
        if wait:
            log_fn(f"  ⏳ Rate-limited — waiting {wait}s before retry {attempt_idx}/{len(RETRY_DELAYS)} ...")
            time.sleep(wait)
        try:
            resp = requests.get(GDELT_URL, params=params, timeout=30)

            if resp.status_code == 429:
                if attempt_idx < len(RETRY_DELAYS):
                    continue  # will sleep on next loop iteration
                log_fn(f"  ✗ Still rate-limited after {len(RETRY_DELAYS)} retries — skipping query")
                return []

            if resp.status_code != 200:
                log_fn(f"  ✗ HTTP {resp.status_code} — skipping query")
                return []

            data     = resp.json()
            articles = data.get("articles", [])
            results  = []
            for art in articles:
                url   = art.get("url", "").strip()
                title = art.get("title", "").strip()
                dt    = art.get("seendate", "")  # format: YYYYMMDDTHHMMSSZ
                pub_date = None
                try:
                    pub_date = datetime.strptime(dt[:8], "%Y%m%d").strftime("%Y-%m-%d")
                except Exception:
                    pass

                if url:
                    results.append({
                        "url":    url,
                        "title":  title or "(no title)",
                        "date":   pub_date or "unknown",
                        "domain": domain(url),
                        "query":  query,
                    })
            return results

        except requests.exceptions.Timeout:
            log_fn(f"  ✗ Timeout — skipping query")
            return []
        except Exception as e:
            log_fn(f"  ✗ Error: {e}")
            return []

    return []


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:

        def lg(msg): log(msg, f)

        lg("=" * 70)
        lg("GDELT TEST — Green Hydrogen Project Announcements by Companies (Last 3 Months)")
        lg(f"Date range : {START_DT.strftime('%Y-%m-%d')} → {END_DT.strftime('%Y-%m-%d')}")
        lg(f"Queries    : {len(QUERIES)}")
        lg(f"Output     : {OUTPUT_FILE}")
        lg("=" * 70)
        f.write("\n")

        all_articles: list[dict] = []
        seen_urls: set[str]      = set()

        for i, query in enumerate(QUERIES, 1):
            lg(f"\n[{i}/{len(QUERIES)}] Query: \"{query}\"")

            results = fetch_gdelt(query, lg)
            new_count = 0

            for art in results:
                if art["url"] in seen_urls:
                    continue
                seen_urls.add(art["url"])
                all_articles.append(art)
                new_count += 1

            lg(f"  → {len(results)} returned, {new_count} new (total so far: {len(all_articles)})")

            if i < len(QUERIES):
                time.sleep(DELAY_SECS)

        # ── Results ──────────────────────────────────────────────────────────
        f.write("\n")
        lg("=" * 70)
        lg(f"RESULTS — {len(all_articles)} unique articles")
        lg("=" * 70)
        f.write("\n")

        # Group by date (newest first)
        all_articles.sort(key=lambda x: x["date"], reverse=True)

        for idx, art in enumerate(all_articles, 1):
            block = (
                f"[{idx:03d}] {art['date']}  |  {art['domain']}\n"
                f"      Title : {art['title']}\n"
                f"      URL   : {art['url']}\n"
                f"      Query : {art['query']}\n"
            )
            f.write(block + "\n")
            print(block, end="")

        # ── Titles only ───────────────────────────────────────────────────────
        f.write("\n")
        separator = "=" * 70
        title_header = f"{separator}\nTITLES ONLY ({len(all_articles)} articles)\n{separator}\n"
        f.write(title_header)
        print("\n" + title_header, end="")
        for idx, art in enumerate(all_articles, 1):
            line = f"{idx:03d}. [{art['date']}] {art['title']}"
            f.write(line + "\n")
            print(line)
        f.write("\n")
        print()

        # ── Summary ───────────────────────────────────────────────────────────
        f.write("\n")
        lg("=" * 70)
        lg("SUMMARY")
        lg("=" * 70)

        # By domain (top sources)
        domain_counts: dict[str, int] = {}
        for art in all_articles:
            domain_counts[art["domain"]] = domain_counts.get(art["domain"], 0) + 1
        top_domains = sorted(domain_counts.items(), key=lambda x: x[1], reverse=True)[:15]

        lg(f"\nTotal unique articles : {len(all_articles)}")
        lg(f"Date window          : {DAYS_BACK} days")
        lg(f"Queries run          : {len(QUERIES)}")

        lg("\nTop 15 sources:")
        for dom, cnt in top_domains:
            lg(f"  {cnt:4d}  {dom}")

        # By year/month
        month_counts: dict[str, int] = {}
        for art in all_articles:
            ym = art["date"][:7] if art["date"] != "unknown" else "unknown"
            month_counts[ym] = month_counts.get(ym, 0) + 1

        lg("\nArticles by month:")
        for ym in sorted(month_counts.keys(), reverse=True):
            lg(f"  {ym}  →  {month_counts[ym]}")

        lg(f"\nDone. Full results saved to: {OUTPUT_FILE}")
        lg("=" * 70)


if __name__ == "__main__":
    main()
