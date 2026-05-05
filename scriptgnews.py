"""
Google News test script — standalone, does not touch the main app.
Queries Google News for green hydrogen project announcements by companies
over the last 3 months.
Saves results to gnews_test_results.txt

Run: pip install gnews
     python scriptgnews.py
"""

import time
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse
from gnews import GNews

# ── Config ────────────────────────────────────────────────────────────────────
OUTPUT_FILE = "gnews_test_results.txt"
MAX_RESULTS = 100        # per query
DELAY_SECS  = 2.0        # between queries to avoid rate limiting
DAYS_BACK   = 90

END_DT   = datetime.now(timezone.utc).replace(tzinfo=None)
START_DT = END_DT - timedelta(days=DAYS_BACK)

# Queries — focused on company project announcements
QUERIES = [
    "green hydrogen project announced company",
    "green hydrogen plant construction company announced",
    "green hydrogen facility investment company",
    "green hydrogen electrolyzer company project",
    "green hydrogen production company award",
    "green hydrogen company groundbreaking inauguration",
    "green hydrogen company contract signed project",
    "renewable hydrogen company project announcement",
    "green hydrogen final investment decision company",
    "hydrogen electrolyzer company commissioned announced",
    "green hydrogen company expansion new plant",
    "green hydrogen project funding company",
]

# ── Helpers ───────────────────────────────────────────────────────────────────
def log(msg: str, fh=None):
    ts  = datetime.now().strftime("%H:%M:%S")
    out = f"[{ts}] {msg}"
    print(out)
    if fh:
        fh.write(out + "\n")
        fh.flush()

def domain(url: str) -> str:
    try:
        return urlparse(url).netloc.replace("www.", "")
    except Exception:
        return url

def parse_date(date_str: str) -> str:
    """Normalise gnews date string to YYYY-MM-DD."""
    if not date_str:
        return "unknown"
    for fmt in ("%a, %d %b %Y %H:%M:%S %Z", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d"):
        try:
            return datetime.strptime(date_str, fmt).strftime("%Y-%m-%d")
        except ValueError:
            pass
    return date_str[:10] if len(date_str) >= 10 else "unknown"


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    gn = GNews(
        language="en",
        max_results=MAX_RESULTS,
        start_date=(START_DT.year, START_DT.month, START_DT.day),
        end_date=(END_DT.year,   END_DT.month,   END_DT.day),
    )

    with open(OUTPUT_FILE, "w", encoding="utf-8") as f:

        def lg(msg): log(msg, f)

        lg("=" * 70)
        lg("GOOGLE NEWS TEST — Green Hydrogen Project Announcements by Companies")
        lg(f"Date range : {START_DT.strftime('%Y-%m-%d')} → {END_DT.strftime('%Y-%m-%d')}")
        lg(f"Queries    : {len(QUERIES)}")
        lg(f"Output     : {OUTPUT_FILE}")
        lg("=" * 70)
        f.write("\n")

        all_articles: list[dict] = []
        seen_urls: set[str]      = set()

        for i, query in enumerate(QUERIES, 1):
            lg(f"\n[{i}/{len(QUERIES)}] Query: \"{query}\"")
            try:
                results = gn.get_news(query)
            except Exception as e:
                lg(f"  ✗ Error: {e}")
                results = []

            new_count = 0
            for art in results or []:
                url = art.get("url", "").strip()
                if not url or url in seen_urls:
                    continue
                seen_urls.add(url)
                all_articles.append({
                    "url":         url,
                    "title":       art.get("title", "(no title)").strip(),
                    "date":        parse_date(art.get("published date", "")),
                    "description": art.get("description", "").strip(),
                    "publisher":   art.get("publisher", {}).get("title", ""),
                    "domain":      domain(url),
                    "query":       query,
                })
                new_count += 1

            lg(f"  → {len(results or [])} returned, {new_count} new (total so far: {len(all_articles)})")

            if i < len(QUERIES):
                time.sleep(DELAY_SECS)

        # ── Full results ──────────────────────────────────────────────────────
        f.write("\n")
        lg("=" * 70)
        lg(f"FULL RESULTS — {len(all_articles)} unique articles")
        lg("=" * 70)
        f.write("\n")

        all_articles.sort(key=lambda x: x["date"], reverse=True)

        for idx, art in enumerate(all_articles, 1):
            block = (
                f"[{idx:03d}] {art['date']}  |  {art['publisher'] or art['domain']}\n"
                f"      Title : {art['title']}\n"
                f"      Desc  : {art['description'][:120]}{'...' if len(art['description']) > 120 else ''}\n"
                f"      URL   : {art['url']}\n"
                f"      Query : {art['query']}\n"
            )
            f.write(block + "\n")
            print(block, end="")

        # ── Titles only ───────────────────────────────────────────────────────
        sep = "=" * 70
        title_header = f"\n{sep}\nTITLES ONLY ({len(all_articles)} articles)\n{sep}\n"
        f.write(title_header)
        print(title_header, end="")
        for idx, art in enumerate(all_articles, 1):
            line = f"{idx:03d}. [{art['date']}] {art['title']}"
            f.write(line + "\n")
            print(line)

        # ── Summary ───────────────────────────────────────────────────────────
        f.write("\n")
        lg("\n" + "=" * 70)
        lg("SUMMARY")
        lg("=" * 70)

        publisher_counts: dict[str, int] = {}
        for art in all_articles:
            key = art["publisher"] or art["domain"]
            publisher_counts[key] = publisher_counts.get(key, 0) + 1
        top_publishers = sorted(publisher_counts.items(), key=lambda x: x[1], reverse=True)[:15]

        lg(f"\nTotal unique articles : {len(all_articles)}")
        lg(f"Date window          : {DAYS_BACK} days")
        lg(f"Queries run          : {len(QUERIES)}")

        lg("\nTop 15 publishers:")
        for pub, cnt in top_publishers:
            lg(f"  {cnt:4d}  {pub}")

        month_counts: dict[str, int] = {}
        for art in all_articles:
            ym = art["date"][:7] if len(art["date"]) >= 7 else "unknown"
            month_counts[ym] = month_counts.get(ym, 0) + 1

        lg("\nArticles by month:")
        for ym in sorted(month_counts.keys(), reverse=True):
            lg(f"  {ym}  →  {month_counts[ym]}")

        lg(f"\nDone. Full results saved to: {OUTPUT_FILE}")
        lg("=" * 70)


if __name__ == "__main__":
    main()
