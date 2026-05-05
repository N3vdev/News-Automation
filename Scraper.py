"""
News Tracker — Dynamic Scraper v2

Flow:
  0. Load job.json (topic, columns, start_date) + config.json (API key, settings)
  1. AI generates targeted search queries from the topic
  2. OpenAI web search executes all queries → URLs + titles
  3. URL dedup (hashset) + filter already in Excel
  4. OpenAI fetches each URL → full text + publish date
  5. Hard date filter — drop anything outside the date range
  6. Relevance pre-filter — cheap AI call on title + snippet
  7. Full AI extraction — dynamic JSON using user-defined columns
  8. Fuzzy dedup — within run + vs existing Excel rows
  9. Write to Excel — columns built from job config
     Raw articles written to txt throughout
"""

import json
import logging
import os
import re
import time
from datetime import datetime, date, timedelta
from pathlib import Path

import requests
import lxml.html
import openpyxl
from dateutil import parser as dateutil_parser
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
from rapidfuzz import fuzz
from openai import OpenAI

_HTTP_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0 Safari/537.36"
    )
}

JOB_FILE      = "job.json"
CONFIG_FILE   = "config.json"
RUN_ID        = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
MAX_ARTICLES  = 5
UI_LOG_FILE   = "current_run.log"  # current run only — read by the admin panel UI


# ══════════════════════════════════════════════════════════════════════════════
# LOAD
# ══════════════════════════════════════════════════════════════════════════════

def load_job() -> dict:
    # When launched from the admin panel the job is passed via env var — no file needed
    env_job = os.environ.get("SCRAPER_JOB")
    if env_job:
        return json.loads(env_job)
    # Fallback for manual runs: read job.json
    p = Path(JOB_FILE)
    if not p.exists():
        raise FileNotFoundError(f"{JOB_FILE} not found. Start a run from the admin panel.")
    with open(p, encoding="utf-8") as f:
        return json.load(f)

def load_config() -> dict:
    for attempt in range(6):
        try:
            with open(CONFIG_FILE, encoding="utf-8") as f:
                return json.load(f)
        except (PermissionError, OSError):
            if attempt == 5:
                raise
            time.sleep(0.2)


# ══════════════════════════════════════════════════════════════════════════════
# LOGGING
# ══════════════════════════════════════════════════════════════════════════════

def setup_logging(log_file: str, ui_log_file: str) -> logging.Logger:
    logger = logging.getLogger("tracker")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    logger.propagate = False

    fmt = logging.Formatter("%(asctime)s [%(levelname)-8s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")

    # Full history log — appends forever, DEBUG level, never cleared
    fh = logging.FileHandler(log_file, mode="a", encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)
    logger.addHandler(fh)

    # UI log — overwrites on each run, INFO level only (no debug noise)
    uh = logging.FileHandler(ui_log_file, mode="w", encoding="utf-8")
    uh.setLevel(logging.INFO)
    uh.setFormatter(fmt)
    logger.addHandler(uh)

    # Console — INFO level
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(fmt)
    logger.addHandler(ch)

    return logger


# ══════════════════════════════════════════════════════════════════════════════
# HELPERS
# ══════════════════════════════════════════════════════════════════════════════

_token_totals = {"prompt": 0, "completion": 0, "calls": 0}

def log_tokens(log, label: str, usage) -> None:
    """Log token usage from an OpenAI response in a consistent, scannable format."""
    if not usage:
        return
    p, c, t = usage.prompt_tokens, usage.completion_tokens, usage.total_tokens
    _token_totals["prompt"]     += p
    _token_totals["completion"] += c
    _token_totals["calls"]      += 1
    log.info(f"[TOKENS] {label:<28} →  {p:>6,} in + {c:>5,} out = {t:>7,} total")

def label_to_key(label: str) -> str:
    """'Project Name (USD)' → 'project_name_usd'"""
    key = label.lower().strip()
    key = re.sub(r"[^a-z0-9\s]", "", key)
    key = re.sub(r"\s+", "_", key)
    return key.strip("_")

def val(v):
    return v if v not in (None, "", "null", "Null", "NULL", "none", "None") else "Unspecified"

def _domain(url: str) -> str:
    """Extract bare hostname without www. prefix."""
    try:
        from urllib.parse import urlparse
        return urlparse(url).netloc.lower().lstrip("www.")
    except Exception:
        return ""

def _decode_gnews_url(url: str, log) -> str | None:
    """Decode a Google News redirect URL (news.google.com/rss/articles/CB...) to
    the actual article URL using gnewsdecoder. Returns the real URL, the original
    URL unchanged if it isn't a Google News redirect, or None if decoding fails."""
    if "news.google.com" not in url:
        return url
    try:
        from googlenewsdecoder import gnewsdecoder as _gnd
        result = _gnd(url)
        if result.get("status"):
            decoded = (result.get("decoded_url") or "").strip()
            if decoded and decoded != url:
                log.debug(f"    ↳ GNews decoded: {decoded[:80]}")
                return decoded
        log.debug(f"    ↳ gnewsdecoder: no decoded URL for {url[:60]}")
    except Exception as e:
        log.debug(f"    ↳ gnewsdecoder error: {e}")
    return None  # caller should skip this article


def recency_filter_for(start_dt: date) -> str:
    days = (date.today() - start_dt).days
    if days <= 1:  return "day"
    if days <= 7:  return "week"
    if days <= 30: return "month"
    return "year"

def chunk_date_range(start_dt: date, end_dt: date, chunk_days: int = 90) -> list:
    """Split a date range into chunks of ~chunk_days (default quarterly).
    Returns a list of (chunk_start, chunk_end) tuples covering the full range."""
    if (end_dt - start_dt).days <= chunk_days:
        return [(start_dt, end_dt)]
    chunks = []
    cur = start_dt
    while cur <= end_dt:
        chunk_end = min(cur + timedelta(days=chunk_days - 1), end_dt)
        chunks.append((cur, chunk_end))
        cur = chunk_end + timedelta(days=1)
    return chunks

def generate_excel_filename(topic: str, run_id: str) -> str:
    """Derive a short meaningful filename from the topic prompt."""
    stop = {
        "search","find","get","fetch","about","for","on","in","at","to","from",
        "with","by","a","an","the","of","and","or","is","are","was","were",
        "news","articles","article","posts","reports","recent","latest","new",
    }
    words = re.sub(r"[^a-zA-Z0-9\s]", "", topic.lower()).split()
    meaningful = [w.capitalize() for w in words if w not in stop][:4]
    name = "_".join(meaningful) if meaningful else "News_Tracker"
    return f"{name}_{run_id}.xlsx"


# ══════════════════════════════════════════════════════════════════════════════
# PRE-STEP — ENRICH COLUMN DESCRIPTIONS
# ══════════════════════════════════════════════════════════════════════════════

def enrich_column_descriptions(topic: str, columns: list, client: OpenAI, model: str, log) -> list:
    """
    Generate a precise extraction instruction for every column.
    - No description → write an instruction from the column name alone.
    - Has description → treat it as a mandatory output format rule and expand it into a
      full instruction with a worked example so the extraction AI cannot misapply it.
    Result is stored back into col["description"] and used verbatim in the extraction prompt.
    """
    log.info(f"  Generating extraction instructions for {len(columns)} column(s)...")

    col_data = [
        {"name": c["name"], "description": (c.get("description") or "").strip()}
        for c in columns
    ]

    prompt = f"""You are configuring a data extraction system for news articles about:
"{topic}"

For each column write a single precise extraction instruction for an AI extractor.

Rules:
- If "description" is empty: write a 1-2 sentence instruction covering what to extract and that "Unspecified" should be used when absent.
- If "description" is provided: it is a MANDATORY output format requirement. Write an instruction that:
  1. States clearly what value to extract from the article
  2. States the required output format as a strict, non-negotiable rule (use the description verbatim)
  3. Includes a short worked example that shows the format in action
  4. States to write "Unspecified" if the value is completely absent from the article

Examples:
- name: "Company Name", description: "" → "Extract the primary company or organisation behind the project. Standardise abbreviations (e.g. 'bp' → 'BP', 'shell' → 'Shell'). Write 'Unspecified' if not mentioned."
- name: "Project Cost in USD", description: "in millions with 2 decimals" → "Extract the total project cost or investment amount in USD. Return as millions rounded to 2 decimal places (e.g. $1.2 billion → 1200.00, $450 million → 450.00, $75 million → 75.00). Write 'Unspecified' if no cost is mentioned."
- name: "Project Status", description: "one of: Announced / Under Construction / Operational / Cancelled" → "Extract the current project stage. Must be exactly one of: Announced, Under Construction, Operational, or Cancelled — no other values allowed. Infer from context if not stated explicitly (e.g. 'groundbreaking' → Under Construction, 'now producing' → Operational). Write 'Unspecified' only if truly impossible to determine."
- name: "Capacity (MW)", description: "integer only" → "Extract the project's power or production capacity in megawatts. Return as a whole number with no decimals or units (e.g. 500, 1200). Write 'Unspecified' if not mentioned."

Columns (topic: {topic}):
{json.dumps(col_data, indent=2)}

Return a JSON object where each key is exactly the column name and the value is the complete instruction string."""

    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
        )
        log_tokens(log, "Column Enrichment", resp.usage)
        inst_map = json.loads(resp.choices[0].message.content)

        enriched = []
        for col in columns:
            instruction = (inst_map.get(col["name"]) or "").strip()
            if instruction:
                log.info(f"  [{col['name']}] → {instruction[:120]}")
                enriched.append({**col, "description": instruction})
            else:
                log.warning(f"  [{col['name']}] → no instruction generated, using column name")
                enriched.append(col)
        return enriched

    except Exception as e:
        log.warning(f"  Column enrichment failed: {e} — using column names as-is")
        return columns


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 0 — GENERATE SEARCH QUERIES
# ══════════════════════════════════════════════════════════════════════════════

def dedup_queries(queries: list, threshold: int = 80) -> list:
    """Remove queries that are too similar to one already kept."""
    kept = []
    for q in queries:
        if not any(fuzz.token_sort_ratio(q, k) >= threshold for k in kept):
            kept.append(q)
    return kept


def generate_queries(topic: str, start_dt: date, end_dt: date, client: OpenAI, model: str, log) -> list:
    days = (end_dt - start_dt).days
    time_hint = (
        f"The date range is {start_dt} to {end_dt} ({days} days). "
        + ("Break queries by year or quarter for broader coverage." if days > 60 else "")
    )

    prompt = f"""You are generating search queries to find news articles that match the user's intent.

User intent: "{topic}"

{time_hint}

Step 1: Identify the CONTENT TYPE the user wants (e.g., "project announcements", "funding rounds", "policy decisions", "plant commissionings").
Step 2: Generate 12-15 DIVERSE queries. Each query must target that content type.

STRICT FORMAT RULES — violations will break the search:
- Queries must be plain natural-language phrases, 4-9 words each.
- Do NOT include dates, years, date ranges, or date operators (e.g. do NOT write "2026-04-27..2026-05-01" or "after:2026-04-27" or "announced 2026").
- Do NOT use quotation marks, boolean operators (AND/OR), or any search syntax inside the query strings.
- Every query must be meaningfully different — vary by: region (Europe / Asia / Middle East / US / Australia / Africa), company type (startup / utility / oil major / government), action verb (announced / commissioned / breaks ground / inaugurates / launches / greenlights / approved), sector (ammonia / steel / transport / export hub).
- Do NOT generate analysis, opinion, or explainer queries ("challenges facing X", "what is X", "outlook for X").

Good example queries for "green hydrogen project announcements":
- "startup announces green hydrogen plant Europe"
- "utility commissions green hydrogen facility Asia"
- "oil major breaks ground hydrogen project Middle East"
- "government greenlights green hydrogen export hub"
- "company inaugurates green hydrogen ammonia plant"

Return a JSON object with key "queries" containing an array of 12-15 strings."""

    log.info("  Calling AI to generate search queries...")
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
        )
        log_tokens(log, "Query Generation", resp.usage)
        data = json.loads(resp.choices[0].message.content)
        queries = data.get("queries", [])
        if not isinstance(queries, list):
            queries = list(data.values())[0]

        before = len(queries)
        queries = dedup_queries(queries)
        log.info(f"  Generated {before} queries → {len(queries)} after dedup")
        return queries
    except Exception as e:
        log.error(f"  Query generation failed: {e}")
        return [topic, f"{topic} news", f"{topic} announcement"]


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 1 — OPENAI WEB SEARCH
# ══════════════════════════════════════════════════════════════════════════════

def search_articles(queries: list, client: OpenAI, log, start_dt: date = None) -> list:
    all_articles = []
    seen_urls: set = set()
    total = len(queries)
    failed = 0

    # Map date window to OpenAI's built-in recency filter (applied server-side)
    days_back = (date.today() - start_dt).days if start_dt else 365
    if days_back <= 7:
        recency = "week"
    elif days_back <= 31:
        recency = "month"
    else:
        recency = "year"

    date_hint = ""
    if start_dt:
        date_hint = f" Only include articles published between {start_dt.strftime('%B %d, %Y')} and today."

    log.info(f"  Executing {total} queries (recency={recency}, from {start_dt})...")

    for i, query in enumerate(queries, 1):
        log.info(f'  [{i}/{total}] "{query[:75]}"')

        try:
            resp = client.chat.completions.create(
                model="gpt-4o-mini-search-preview",
                web_search_options={},
                messages=[
                    {
                        "role": "user",
                        "content": (
                            f"Search the web for news articles about: {query}.{date_hint}"
                            f" Return the title and URL of every relevant news article you find."
                            f" Include only real news sources — no forums, social media, or aggregators."
                        ),
                    }
                ],
            )

            msg = resp.choices[0].message

            # ── Debug: see raw response structure ─────────────────────────
            log.debug(f"         content[:300]  : {str(msg.content)[:300]}")
            log.debug(f"         annotations    : {getattr(msg, 'annotations', 'NONE')}")
            log.debug(f"         choice keys    : {list(resp.choices[0].model_dump().keys())}")

            count = 0

            # ── Method 1: annotations on the message object ────────────────
            annotations = getattr(msg, "annotations", None) or []
            for ann in annotations:
                url = getattr(ann, "url", None)
                title = getattr(ann, "title", "")

                if url and url not in seen_urls:
                    seen_urls.add(url)
                    all_articles.append(
                        {
                            "url": url,
                            "title": title,
                            "query": query,
                            "publish_date": None,
                            "full_text": None,
                        }
                    )
                    count += 1
                    log.info(f"           ↳ {(title or url)[:100]}")

            # ── Method 2: annotations nested inside content blocks ─────────
            if count == 0:
                content = msg.content
                if isinstance(content, list):
                    for block in content:
                        block_annotations = getattr(block, "annotations", None) or []
                        for ann in block_annotations:
                            url = getattr(ann, "url", None)
                            title = getattr(ann, "title", "")

                            if url and url not in seen_urls:
                                seen_urls.add(url)
                                all_articles.append(
                                    {
                                        "url": url,
                                        "title": title,
                                        "query": query,
                                        "publish_date": None,
                                        "full_text": None,
                                    }
                                )
                                count += 1
                                log.info(f"           ↳ {(title or url)[:100]}")

            # ── Method 3: regex parse URLs from text content ───────────────
            if count == 0:
                text_content = msg.content if isinstance(msg.content, str) else ""
                if text_content:
                    urls_found = re.findall(r'https?://[^\s\)\]\'"<>]+', text_content)

                    for url in urls_found:
                        url = url.rstrip(".,;:")

                        if url not in seen_urls and "openai.com" not in url:
                            seen_urls.add(url)
                            all_articles.append(
                                {
                                    "url": url,
                                    "title": "",
                                    "query": query,
                                    "publish_date": None,
                                    "full_text": None,
                                }
                            )
                            count += 1
                            log.info(f"           ↳ {url[:100]}")

            # ── Method 4: check model_dump for any url_citation objects ────
            if count == 0:
                try:
                    dump = resp.model_dump()
                    dump_str = json.dumps(dump)

                    urls_in_dump = re.findall(r'"url"\s*:\s*"(https?://[^"]+)"', dump_str)
                    titles_in_dump = re.findall(r'"title"\s*:\s*"([^"]+)"', dump_str)

                    for j, url in enumerate(urls_in_dump):
                        if url not in seen_urls and "openai.com" not in url:
                            seen_urls.add(url)

                            title = titles_in_dump[j] if j < len(titles_in_dump) else ""

                            all_articles.append(
                                {
                                    "url": url,
                                    "title": title,
                                    "query": query,
                                    "publish_date": None,
                                    "full_text": None,
                                }
                            )
                            count += 1
                            log.info(f"           ↳ {(title or url)[:100]}")

                except Exception as dump_err:
                    log.debug(f"         model_dump parse failed: {dump_err}")

            # ── Final fallback logging ─────────────────────────────────────
            if count == 0:
                if i <= 3:
                    try:
                        log.info(
                            f"         FULL DUMP: {json.dumps(resp.model_dump())[:1000]}"
                        )
                    except Exception:
                        log.info("         FULL DUMP failed to serialize")

            log.info(f"         → {count} new URL(s)")
            time.sleep(0.5)

        except Exception as e:
            log.error(f"         → Search failed: {type(e).__name__}: {e}")
            failed += 1

    log.info(f"  Phase 1A complete. Unique URLs collected: {len(all_articles)}")
    if not all_articles and failed:
        log.error(f"[ERROR] Phase 1A: {failed}/{total} queries failed — 0 URLs collected. Check API key quota.")

    # Tag source and apply dev cap
    for art in all_articles:
        art["source"] = "openai"
    if MAX_ARTICLES:
        all_articles = all_articles[:MAX_ARTICLES]
        log.info(f"  OpenAI dev cap applied: {MAX_ARTICLES} URLs max")

    return all_articles


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 1B+C — GNEWS SEARCH
# ══════════════════════════════════════════════════════════════════════════════

def gnews_search_articles(
    queries: list, topic: str, sourcelist: list,
    start_dt: date, end_dt: date, log,
) -> list:
    """Query Google News via the gnews library. Runs standard queries + one
    per trusted domain (topic + site:domain). Returns deduplicated articles."""
    try:
        from gnews import GNews
    except ImportError:
        log.warning("  GNews not installed — run: pip install gnews")
        return []

    gn = GNews(
        language="en",
        max_results=25,
        start_date=(start_dt.year, start_dt.month, start_dt.day),
        end_date=(end_dt.year,   end_dt.month,   end_dt.day),
    )

    # Standard queries + one per trusted domain (Option A: topic + site:domain)
    all_queries = list(queries)
    for dom in sourcelist:
        all_queries.append(f"{topic} site:{dom}")

    all_articles: list = []
    seen_urls:    set  = set()
    total = len(all_queries)

    for i, query in enumerate(all_queries, 1):
        label = f"[source: {query.split('site:')[-1]}]" if "site:" in query else f'"{query[:65]}"'
        log.info(f"  [{i}/{total}] GNews {label}")
        try:
            results = gn.get_news(query) or []
        except Exception as e:
            log.warning(f"  GNews error: {e}")
            results = []

        new_count = 0
        for art in results:
            # Store the raw GNews redirect URL — decoded lazily before scraping
            raw_url = (art.get("url") or "").strip()
            if not raw_url or raw_url in seen_urls:
                continue
            seen_urls.add(raw_url)

            pub_date = None
            dt_str = art.get("published date", "")
            if dt_str:
                try:
                    pub_date = dateutil_parser.parse(dt_str, ignoretz=True).date()
                except Exception:
                    pass

            # Drop articles with a known date that falls outside the requested range
            if pub_date and (pub_date < start_dt or pub_date > end_dt):
                log.debug(f"    ↷ GNews date {pub_date} out of range — skipping")
                continue

            all_articles.append({
                "url":          raw_url,
                "title":        (art.get("title") or "").strip(),
                "query":        query,
                "publish_date": pub_date,
                "full_text":    None,
                "source":       "gnews",
            })
            new_count += 1
            log.info(f"    ↳ {(art.get('title') or raw_url)[:90]}")

        log.info(f"  → {len(results)} returned, {new_count} new (total: {len(all_articles)})")
        time.sleep(1.0)

    log.info(f"  Phase 1B+C complete. GNews URLs collected: {len(all_articles)}")
    return all_articles


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 1D — GDELT SEARCH
# ══════════════════════════════════════════════════════════════════════════════

def gdelt_search_articles(queries: list, start_dt: date, end_dt: date, log) -> list:
    """Query GDELT Doc API for each query with retry on 429."""
    GDELT_URL    = "https://api.gdeltproject.org/api/v2/doc/doc"
    RETRY_DELAYS = [5, 15, 30]
    start_str    = start_dt.strftime("%Y%m%d") + "000000"
    end_str      = end_dt.strftime("%Y%m%d")   + "235959"

    all_articles: list = []
    seen_urls:    set  = set()
    total = len(queries)

    for i, query in enumerate(queries, 1):
        log.info(f'  [{i}/{total}] GDELT "{query[:70]}"')
        params = {
            "query":         query,
            "mode":          "artlist",
            "format":        "json",
            "maxrecords":    250,
            "startdatetime": start_str,
            "enddatetime":   end_str,
            "sort":          "DateDesc",
        }

        attempts = [0] + list(RETRY_DELAYS)
        results  = []
        for attempt_idx, wait in enumerate(attempts):
            if wait:
                log.info(f"  ⏳ Rate-limited — retrying in {wait}s...")
                time.sleep(wait)
            try:
                resp = requests.get(GDELT_URL, params=params, timeout=30)
                if resp.status_code == 429:
                    if attempt_idx < len(RETRY_DELAYS):
                        continue
                    log.warning(f"  GDELT: still rate-limited after retries — skipping query")
                    break
                if resp.status_code != 200:
                    log.warning(f"  GDELT: HTTP {resp.status_code} — skipping query")
                    break
                results = resp.json().get("articles", [])
                break
            except Exception as e:
                log.warning(f"  GDELT error: {e}")
                break

        new_count = 0
        for art in results:
            url = (art.get("url") or "").strip()
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)

            pub_date = None
            dt = art.get("seendate", "")
            try:
                pub_date = datetime.strptime(dt[:8], "%Y%m%d").date() if dt else None
            except Exception:
                pass

            # Drop articles with a known date that falls outside the requested range
            if pub_date and (pub_date < start_dt or pub_date > end_dt):
                continue

            all_articles.append({
                "url":          url,
                "title":        (art.get("title") or "").strip(),
                "query":        query,
                "publish_date": pub_date,
                "full_text":    None,
                "source":       "gdelt",
            })
            new_count += 1

        log.info(f"  → {len(results)} returned, {new_count} new (total: {len(all_articles)})")
        time.sleep(3.0)

    log.info(f"  Phase 1D complete. GDELT URLs collected: {len(all_articles)}")
    return all_articles


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 1E — DOMAIN BLOCKLIST FILTER
# ══════════════════════════════════════════════════════════════════════════════

def filter_blocked_domains(articles: list, blocklist: set, log) -> list:
    filtered = [a for a in articles if _domain(a["url"]) not in blocklist]
    removed  = len(articles) - len(filtered)
    if removed:
        log.info(f"  Domain blocklist: removed {removed} article(s) from blocked domains")
    return filtered


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 1F — TITLE FUZZY DEDUP
# ══════════════════════════════════════════════════════════════════════════════

def title_fuzzy_dedup(articles: list, threshold: int = 85, log=None) -> list:
    """Remove near-duplicate titles keeping the first occurrence.
    Since articles are ordered OpenAI > GNews > GDELT, the first occurrence
    is always the highest-priority source."""
    kept:         list = []
    kept_titles:  list = []

    for art in articles:
        title = (art.get("title") or "").strip()
        if not title or len(title) < 10:
            kept.append(art)
            continue
        if any(fuzz.token_sort_ratio(title, kt) >= threshold for kt in kept_titles):
            continue
        kept.append(art)
        kept_titles.append(title)

    removed = len(articles) - len(kept)
    if removed and log:
        log.info(f"  Title fuzzy dedup: removed {removed} near-duplicate title(s)")
    return kept


# ══════════════════════════════════════════════════════════════════════════════
# PRE-FILTER — DATE (from URL) + TITLE RELEVANCE (batched AI)
# ══════════════════════════════════════════════════════════════════════════════

def date_filter(articles: list, start_dt: date, end_dt: date, log) -> list:
    """
    Stage 1 pre-filter — free, instant, no AI.
    Priority: known date (GNews/GDELT) → URL pattern → no date (pass through).
    """
    passed = []
    dropped = 0
    for art in articles:
        known_date = art.get("publish_date")
        if known_date:
            if known_date < start_dt or known_date > end_dt:
                dropped += 1
                continue
            passed.append(art)
            continue
        url_date = _date_from_url(art["url"])
        if url_date:
            if url_date < start_dt or url_date > end_dt:
                dropped += 1
                continue
            art["publish_date"] = url_date
        passed.append(art)

    if dropped:
        log.info(f"  [Pre-filter] Date: removed {dropped} out-of-range → {len(passed)} remain")
    return passed


TITLE_BATCH_SIZE = 50

def title_relevance_batch(articles: list, topic: str, start_dt: date, end_dt: date,
                           client: OpenAI, model: str, log) -> list:
    """
    Stage 2 pre-filter — one AI call for up to TITLE_BATCH_SIZE titles.
    Returns the subset of articles the AI judges relevant.
    Safe to call with any batch size; falls back to keeping all on error.
    """
    if not articles:
        return []

    numbered = "\n".join(
        f"{i + 1}. {(art.get('title') or art['url'])[:120]}"
        for i, art in enumerate(articles)
    )

    prompt = f"""You are a strict relevance filter for news article titles.

User intent: "{topic}"
Date range: {start_dt} to {end_dt}

CRITICAL: The user wants articles that SPECIFICALLY match their stated intent — not general articles about the subject area.
- First identify the CONTENT TYPE the user wants (e.g. announcements, funding, policy, accidents, launches).
- KEEP only titles that clearly describe that specific content type.
- DISCARD everything else — even if it mentions the right subject area.

DISCARD only these categories (be conservative — only obvious mismatches):
- Pure opinion / commentary ("why X matters", "the case for X")
- Pure explainers / background ("what is X", "how X works", "a guide to X")
- General market outlook with no specific project event ("X industry in 2025", "state of X")
- Listicles or rankings with no specific project news ("top 10 X companies")

KEEP if:
- The title describes or could describe a specific real-world event matching the user's content type
- The title is ambiguous or short — give benefit of the doubt and keep it (we verify content later)
- Example for "green hydrogen project announcements": KEEP "Shell announces $2bn hydrogen plant" | KEEP "Green hydrogen milestone in Rotterdam" | DISCARD "Green hydrogen: the fuel of the future?" | DISCARD "Challenges facing the hydrogen economy"

Return a JSON object with key "relevant" containing the list of article numbers to KEEP (integers). When in doubt, keep it.

Article titles:
{numbered}"""

    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            timeout=60,
        )
        log_tokens(log, "Pre-filter (title batch)", resp.usage)
        data = json.loads(resp.choices[0].message.content)
        keep_nums = set(data.get("relevant", []))

        if not keep_nums:
            log.warning("  Title pre-filter batch: AI returned empty — keeping all")
            return articles

        kept = [art for i, art in enumerate(articles, 1) if i in keep_nums]
        log.info(f"  [Pre-filter] Title: {len(kept)}/{len(articles)} kept")
        return kept

    except Exception as e:
        log.warning(f"  Title pre-filter batch failed ({e}) — keeping all {len(articles)}")
        return articles


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 2 — OPENAI ARTICLE FETCH + DATE EXTRACTION
# ══════════════════════════════════════════════════════════════════════════════

_MONTHS = (
    r"(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?"
    r"|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)

def _date_from_url(url: str) -> date | None:
    # Strip query string first so it doesn't interfere with patterns
    clean = url.split("?")[0].split("#")[0]

    # Full date: /YYYY/MM/DD/ or /YYYY-MM-DD (separators can be / or -)
    m = re.search(r"[/\-](\d{4})[/\-](0[1-9]|1[0-2])[/\-](0[1-9]|[12]\d|3[01])(?:[/\-]|$)", clean)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except Exception:
            pass

    # YYYYMMDD run together at end of slug (e.g. wa.gov.au: /Article-Title--20250818)
    m = re.search(r"[/\-](20\d{2})(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])$", clean)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except Exception:
            pass

    # /YYYY-MM/ style (e.g. strabag.com: /group/2025-09/article-slug)
    m = re.search(r"/(\d{4})-(0[1-9]|1[0-2])/", clean)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), 1)
        except Exception:
            pass

    # /YYYY/MM-YYYY/ style (e.g. h2-tech.com: /2025/06-2025/)
    m = re.search(r"/(\d{4})/(0[1-9]|1[0-2])-\d{4}/", clean)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), 1)
        except Exception:
            pass

    # Year+month only: /YYYY/MM/ with no day following
    m = re.search(r"/(\d{4})/(0[1-9]|1[0-2])/(?:[^0-9]|$)", clean)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), 1)
        except Exception:
            pass

    return None


def _date_from_text(text: str, max_chars: int = 8000) -> date | None:
    """
    Scan article text for a publication date.
    Searches up to max_chars (default 8 000) — enough to cover navigation
    preamble on full-page text dumps while still catching bylines deep in
    the article body.
    """
    snippet = text[:max_chars]

    # ISO: 2026-04-30
    m = re.search(r'\b(20\d{2})-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])\b', snippet)
    if m:
        try: return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except Exception: pass

    # "April 30, 2026"  or  "Apr 30, 2026"
    m = re.search(rf'{_MONTHS}\s+(\d{{1,2}}),?\s+(20\d{{2}})', snippet, re.IGNORECASE)
    if m:
        for fmt in ("%B %d %Y", "%b %d %Y"):
            try: return datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", fmt).date()
            except Exception: pass

    # "30 April 2026"  or  "30 Apr 2026"
    m = re.search(rf'(\d{{1,2}})\s+{_MONTHS}\s+(20\d{{2}})', snippet, re.IGNORECASE)
    if m:
        for fmt in ("%d %B %Y", "%d %b %Y"):
            try: return datetime.strptime(f"{m.group(1)} {m.group(2)} {m.group(3)}", fmt).date()
            except Exception: pass

    # European dot/slash: 22.05.2023  30/04/2026  (DD.MM.YYYY or DD/MM/YYYY)
    m = re.search(r'(?<!\d)(\d{1,2})[./](\d{1,2})[./](20\d{2})(?!\d)', snippet)
    if m:
        d1, d2, yr = int(m.group(1)), int(m.group(2)), int(m.group(3))
        try:
            if d1 > 12:
                return date(yr, d2, d1)   # must be DD/MM
            return date(yr, d2, d1)       # assume DD/MM
        except Exception: pass

    return None


def _extract_date_from_html(tree) -> date | None:
    """Pull publish date from JSON-LD, OG tags, and common meta tags."""
    # JSON-LD structured data
    for script in tree.cssselect('script[type="application/ld+json"]'):
        try:
            ld = json.loads(script.text_content())
            if isinstance(ld, list):
                ld = ld[0]
            raw = ld.get("datePublished") or ld.get("dateModified") or ""
            if raw:
                return datetime.strptime(raw[:10], "%Y-%m-%d").date()
        except Exception:
            pass

    # Meta / OG tags
    candidates = [
        'meta[property="article:published_time"]',
        'meta[name="article:published_time"]',
        'meta[name="publication_date"]',
        'meta[name="publish-date"]',
        'meta[name="publishdate"]',
        'meta[name="date"]',
        'meta[name="DC.date"]',
        'meta[name="dcterms.created"]',
        'meta[name="dcterms.date"]',
        'meta[property="og:published_time"]',
        'meta[property="og:article:published_time"]',
        'meta[itemprop="datePublished"]',
        'meta[itemprop="dateCreated"]',
        'time[itemprop="datePublished"]',
        'time[itemprop="dateCreated"]',
        'time[datetime]',
        '[itemprop="datePublished"]',
    ]
    for sel in candidates:
        els = tree.cssselect(sel)
        if not els:
            continue
        raw = els[0].get("content") or els[0].get("datetime") or ""
        if raw:
            try:
                return datetime.strptime(raw[:10], "%Y-%m-%d").date()
            except Exception:
                pass

    # Class/element-based date elements (covers CMS sites without meta tags)
    class_selectors = [
        '[class*="published"]', '[class*="post-date"]', '[class*="entry-date"]',
        '[class*="article-date"]', '[class*="news-date"]', '[class*="pub-date"]',
        '[class*="timestamp"]', '[class*="byline"]', '[class*="dateline"]',
        'span[class*="date"]', 'div[class*="date"]', 'p[class*="date"]',
    ]
    for sel in class_selectors:
        try:
            els = tree.cssselect(sel)
        except Exception:
            continue
        for el in els[:3]:
            raw = (el.get("datetime") or el.get("content") or el.text_content() or "").strip()
            if raw:
                d = _date_from_text(raw[:120])
                if d:
                    return d

    return None


def _extract_text_from_html(tree) -> str:
    """Extract clean article body text using a priority cascade."""
    # 1. <article> tag
    for tag in ("article", "main"):
        els = tree.cssselect(tag)
        if els:
            paras = els[0].cssselect("p")
            txt = " ".join(p.text_content() for p in paras if len(p.text_content().strip()) > 40)
            if len(txt) > 300:
                return txt

    # 2. Biggest cluster of <p> tags inside any div
    best, best_len = "", 0
    for div in tree.cssselect("div"):
        paras = div.cssselect("p")
        txt = " ".join(p.text_content() for p in paras if len(p.text_content().strip()) > 40)
        if len(txt) > best_len:
            best, best_len = txt, len(txt)
    if best_len > 300:
        return best

    # 3. All <p> tags on the page
    all_p = " ".join(
        p.text_content() for p in tree.cssselect("p")
        if len(p.text_content().strip()) > 40
    )
    return all_p


def _fetch_via_playwright(url: str, min_chars: int, log) -> tuple:
    """
    Full-page fetch using a headless browser — extracts BOTH text and date.
    Used as last resort when static scrapers (newspaper4k + lxml) fail.
    Returns (text | None, date | None). Silently returns (None, None) if
    playwright is not installed or times out.
    """
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return None, None

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(headless=True)
            page    = browser.new_page()
            page.set_extra_http_headers({"User-Agent": _HTTP_HEADERS["User-Agent"]})
            page.goto(url, wait_until="domcontentloaded", timeout=20_000)
            page.wait_for_timeout(2500)   # let JS hydrate the DOM
            html = page.content()
            browser.close()

        tree     = lxml.html.fromstring(html)
        pub_date = _extract_date_from_html(tree)
        if not pub_date:
            pub_date = _date_from_url(url)
        if not pub_date:
            # Scan full page text — navigation preamble can push date past 3 000 chars
            pub_date = _date_from_text(tree.text_content(), max_chars=12000)

        text = re.sub(r"\s+", " ", _extract_text_from_html(tree)).strip()
        if not text or len(text) < min_chars:
            # fallback: grab all paragraph text from JS-rendered DOM
            text = re.sub(r"\s+", " ",
                " ".join(p.text_content() for p in tree.cssselect("p")
                         if len(p.text_content().strip()) > 30)
            ).strip()

        if pub_date:
            log.debug(f"  │  date via Playwright: {pub_date}")
        if text and len(text) >= min_chars:
            log.info(f"  │  → playwright | {len(text):,} chars | date={pub_date}")
            return text, pub_date

        log.debug(f"  │  [playwright] page rendered but text too short ({len(text)} chars)")
        return None, pub_date

    except Exception as e:
        log.debug(f"  │  [playwright] {type(e).__name__}: {e}")
        return None, None


def scrape_article(url: str, cfg: dict, log) -> tuple:
    """
    Extract article text + publish date.
    Primary: newspaper4k (purpose-built for news, handles most CMS formats).
    Fallback: requests + lxml (manual cascade).
    Returns (text | None, date | None).
    """
    import warnings
    min_chars = cfg.get("min_article_text_chars", 300)

    # ── Primary: newspaper4k ───────────────────────────────────────────────
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from newspaper import Article as NewsArticle

        art = NewsArticle(url, fetch_images=False, request_timeout=15,
                          browser_user_agent=_HTTP_HEADERS["User-Agent"])
        art.download()
        art.parse()

        text = (art.text or "").strip()
        pub_date = art.publish_date.date() if art.publish_date else None
        if pub_date:
            log.debug(f"  │  date via newspaper4k: {pub_date}")

        # Step 1: URL pattern
        if not pub_date:
            pub_date = _date_from_url(url)
            if pub_date:
                log.debug(f"  │  date via URL pattern: {pub_date}")

        # Step 2: scan newspaper4k's extracted body text
        if not pub_date and text:
            pub_date = _date_from_text(text)
            if pub_date:
                log.debug(f"  │  date via body text: {pub_date}")

        # Step 3: scan the FULL raw HTML — meta tags, JSON-LD, class-based elements
        if not pub_date and art.html:
            try:
                tree = lxml.html.fromstring(art.html)
                pub_date = _extract_date_from_html(tree)
                if pub_date:
                    log.debug(f"  │  date via HTML meta/class: {pub_date}")
                if not pub_date:
                    full_text = tree.text_content()
                    pub_date  = _date_from_text(full_text, max_chars=12000)
                    if pub_date:
                        log.debug(f"  │  date via full page text: {pub_date}")
            except Exception:
                pass

        if not pub_date:
            log.debug(f"  │  date unknown — no date signal found in any source")

        if text and len(text) >= min_chars:
            log.debug(f"  │  [newspaper4k] {len(text):,} chars | date={pub_date}")
            return text, pub_date

        log.debug(f"  │  [newspaper4k] only {len(text)} chars — lxml fallback")

    except Exception as e:
        log.debug(f"  │  [newspaper4k] {type(e).__name__}: {e} — lxml fallback")

    # ── Fallback: requests + lxml ──────────────────────────────────────────
    for attempt in range(2):
        try:
            r = requests.get(url, headers=_HTTP_HEADERS, timeout=15)
            r.raise_for_status()
            html = r.text

            tree = lxml.html.fromstring(html)
            tree.make_links_absolute(url)

            pub_date = _extract_date_from_html(tree) or _date_from_url(url)
            text     = re.sub(r"\s+", " ", _extract_text_from_html(tree)).strip()

            if not pub_date and text:
                pub_date = _date_from_text(text)

            if text and len(text) >= min_chars:
                log.debug(f"  │  [lxml] {len(text):,} chars | date={pub_date}")
                return text, pub_date

            # lxml got too little text — Playwright as full fallback
            log.debug(f"  │  [lxml] only {len(text)} chars — trying Playwright")
            pw_text, pw_date = _fetch_via_playwright(url, min_chars, log)
            if pw_text:
                return pw_text, pw_date or pub_date or _date_from_url(url)

            return None, pub_date or _date_from_url(url)

        except requests.exceptions.Timeout:
            log.debug(f"  │  [lxml] Timeout (attempt {attempt+1})")
        except Exception as e:
            log.debug(f"  │  [lxml] {type(e).__name__}: {e}")
            break

    # Static scrapers both failed — last attempt with Playwright
    pw_text, pw_date = _fetch_via_playwright(url, min_chars, log)
    if pw_text:
        return pw_text, pw_date or _date_from_url(url)

    return None, _date_from_url(url)


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 3 — RELEVANCE PRE-FILTER
# ══════════════════════════════════════════════════════════════════════════════

def is_relevant(title: str, snippet: str, topic: str, client: OpenAI, model: str, log) -> bool:
    prompt = f"""User intent: "{topic}"

Article title: {title}
Article snippet: {snippet[:400]}

TASK: Does this article report a specific, real-world event that matches the user's intent?

If the user's intent mentions "announcements" or "projects", accept ANY of these concrete event types as a match:
- A company announcing, launching, commissioning, inaugurating, or breaking ground on a project
- A funding decision, FID (Final Investment Decision), or contract award for a project
- A government or authority approving or commissioning a facility

Answer YES if:
- The article reports one of the above events and the subject area matches the user's intent.

Answer NO only if:
- The article is purely opinion, analysis, an explainer, a market overview, or a roundup with no specific project event.
- The subject area is clearly unrelated to the user's intent.

Answer with one word: yes or no."""
    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=5,
            timeout=45,
        )
        log_tokens(log, "Relevance check", resp.usage)
        return resp.choices[0].message.content.strip().lower().startswith("y")
    except Exception as e:
        log.debug(f"  │  [RELEVANCE] Check failed: {e} — defaulting to keep")
        return True


# ══════════════════════════════════════════════════════════════════════════════
# AI DATE EXTRACTION — last resort when all static methods fail
# ══════════════════════════════════════════════════════════════════════════════

def extract_date_with_ai(title: str, text: str, client: OpenAI, model: str, log) -> date | None:
    """
    Ask the AI to find the article's PUBLISH DATE from its content.
    Only called for articles that passed the relevance check but still have no date,
    so we don't waste tokens on irrelevant articles.
    """
    prompt = f"""Find the PUBLISH DATE of this article — the date when this specific article was published online.

Rules:
- I need when THIS ARTICLE was published, NOT when the project/event it describes occurred.
- Look for: "Published:", "Posted:", "Date:", bylines, or any standalone date near the top.
- Recognised formats: YYYY-MM-DD, DD.MM.YYYY (e.g. 22.05.2023), DD/MM/YYYY, "May 22 2023", "22 May 2023", etc.
- A date like "22.05.2023" means day 22, month 05, year 2023 → return "2023-05-22".
- If the article gives NO indication of when it was published, return null.

Article title: {title}

Article text (first 500 chars):
{text[:500]}

Return ONLY a JSON object: {{"publish_date": "YYYY-MM-DD"}} or {{"publish_date": null}}"""

    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            max_tokens=30,
            timeout=45,
        )
        log_tokens(log, "Date (AI)", resp.usage)
        data = json.loads(resp.choices[0].message.content)
        raw  = str(data.get("publish_date") or "").strip()
        if raw and raw.lower() not in ("null", "none", "unknown", ""):
            return datetime.strptime(raw[:10], "%Y-%m-%d").date()
    except Exception as e:
        log.debug(f"  │  [AI date] {type(e).__name__}: {e}")
    return None


# ══════════════════════════════════════════════════════════════════════════════
# PHASE 4 — AI EXTRACTION (dynamic columns)
# ══════════════════════════════════════════════════════════════════════════════

def build_extraction_prompt(topic: str, columns: list, url: str, title: str, text: str) -> str:
    field_lines = []
    for col in columns:
        key         = label_to_key(col["name"])
        instruction = (col.get("description") or "").strip()
        if not instruction:
            instruction = f'Extract {col["name"]} from this article. Write "Unspecified" if not found.'
        field_lines.append(f'  "{key}":\n    {instruction}')

    fields_block = "\n\n".join(field_lines)

    return f"""You are a data extraction assistant. Read the article below and fill in every field exactly as instructed.

Topic: {topic}

Return a JSON object with EXACTLY these keys. Follow each field's instruction precisely — including any format or unit requirements:

{fields_block}

  "is_relevant": true unless this article is COMPLETELY unrelated to {topic} (e.g. wrong industry, wrong subject). If the article covers any aspect of the topic — even partially — set true.

Critical rules:
- Every key must be present — never omit one.
- Format and unit requirements are non-negotiable — convert, reformat, or calculate as needed to satisfy them.
- Only extract values explicitly stated in the article — do not guess or invent.
- Return raw JSON only. No markdown, no code fences, no explanation.

Article URL: {url}
Article Title: {title}

Article Text:
{text}"""


def extract_with_ai(article: dict, topic: str, columns: list, client: OpenAI, cfg: dict) -> tuple:
    text = (article.get("full_text") or "").strip()
    if not text:
        return None, "No text available"

    truncated = text[:cfg.get("max_article_text_chars", 8000)]
    prompt = build_extraction_prompt(topic, columns, article["url"], article.get("title", ""), truncated)

    try:
        resp = client.chat.completions.create(
            model=cfg.get("ai_model", "gpt-4o-mini"),
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
            timeout=90,
        )
        raw  = resp.choices[0].message.content.strip()

        # Strip accidental markdown fences
        if raw.startswith("```"):
            raw = re.sub(r"^```[a-z]*\n?", "", raw)
            raw = re.sub(r"\n?```$", "", raw)

        data = json.loads(raw)

        # Guarantee every column key is present — fill gaps the AI skipped
        for col in columns:
            key = label_to_key(col["name"])
            if key not in data or data[key] in (None, "", "null", "none"):
                data[key] = "Unspecified"

        _log = logging.getLogger("tracker")
        log_tokens(_log, "Extraction", resp.usage)

        # Log extracted column values at INFO so they show in the UI
        for col in columns:
            key = label_to_key(col["name"])
            extracted_val = str(data.get(key, "MISSING"))[:80]
            _log.info(f"  │  [{col['name']}] → {extracted_val}")

        if not data.get("is_relevant", True):
            return None, "AI: not relevant to topic"
        return data, None

    except json.JSONDecodeError as e:
        return None, f"AI returned invalid JSON: {e}"
    except Exception as e:
        return None, f"AI error: {type(e).__name__}: {e}"


# ══════════════════════════════════════════════════════════════════════════════
# DEDUP
# ══════════════════════════════════════════════════════════════════════════════

def make_fingerprint(data: dict, columns: list) -> str:
    parts = []
    for col in columns[:5]:
        v = str(data.get(label_to_key(col["name"]), "") or "").lower().strip()
        if v and v != "unspecified":
            parts.append(v)
    return " ".join(parts)

def is_duplicate(fp: str, seen: list, threshold: int = 85) -> bool:
    if not fp:
        return False
    return any(fuzz.token_sort_ratio(fp, s) >= threshold for s in seen)


# ══════════════════════════════════════════════════════════════════════════════
# EXCEL
# ══════════════════════════════════════════════════════════════════════════════

PREFIX_COLS = ["#"]
SUFFIX_COLS = ["Article URL", "Date Published", "Date Added"]

def all_excel_cols(columns: list) -> list:
    return PREFIX_COLS + [c["name"] for c in columns] + SUFFIX_COLS


def ensure_excel_exists(job: dict, cfg: dict, log):
    excel_file = cfg.get("excel_file", "output.xlsx")
    if Path(excel_file).exists():
        log.info(f"  Excel found: {excel_file}")
        return

    log.info(f"  Creating Excel: {excel_file}")
    cols = all_excel_cols(job["columns"])
    wb   = openpyxl.Workbook()
    ws   = wb.active
    ws.title = cfg.get("excel_sheet_name", "Data")

    last_col = get_column_letter(len(cols))
    ws.merge_cells(f"A1:{last_col}1")
    ws["A1"] = job.get("topic", "News Tracker")[:80]
    ws["A1"].font      = Font(bold=True, size=13)
    ws["A1"].alignment = Alignment(horizontal="center")

    hfill = PatternFill("solid", start_color="1F4E79", end_color="1F4E79")
    hfont = Font(bold=True, color="FFFFFF", size=9)
    for idx, name in enumerate(cols, 1):
        cell = ws.cell(row=2, column=idx, value=name)
        cell.fill      = hfill
        cell.font      = hfont
        cell.alignment = Alignment(horizontal="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(idx)].width = 22

    ws.row_dimensions[2].height = 40
    ws.freeze_panes = "A3"
    wb.save(excel_file)
    log.info(f"  Created with {len(cols)} columns")


def get_excel_state(job: dict, cfg: dict) -> tuple:
    """Returns (col_map, next_row, existing_urls, existing_fingerprints)"""
    excel_file = cfg.get("excel_file", "output.xlsx")
    wb = openpyxl.load_workbook(excel_file)
    ws = wb[cfg.get("excel_sheet_name", "Data")]

    header_row = None
    for row in ws.iter_rows():
        for cell in row:
            if cell.value == "#":
                header_row = cell.row
                break
        if header_row:
            break
    if not header_row:
        wb.close()
        raise RuntimeError("Cannot find header row (looking for '#' column)")

    col_map = {str(c.value).strip(): c.column for c in ws[header_row] if c.value}

    last_row = header_row
    existing_urls: set = set()
    existing_fps:  list = []
    url_col = col_map.get("Article URL")

    for row in ws.iter_rows(min_row=header_row + 1):
        if any(c.value for c in row):
            last_row = row[0].row
            if url_col:
                v = ws.cell(row=row[0].row, column=url_col).value
                if v:
                    existing_urls.add(str(v).strip())
            parts = []
            for col in job["columns"][:5]:
                ci = col_map.get(col["name"])
                if ci:
                    v = ws.cell(row=row[0].row, column=ci).value
                    if v and str(v).strip().lower() not in ("unspecified", ""):
                        parts.append(str(v).strip().lower())
            if parts:
                existing_fps.append(" ".join(parts))

    wb.close()
    return col_map, last_row + 1, existing_urls, existing_fps


def append_row_to_excel(data: dict, article: dict, row_num: int, col_map: dict, job: dict, cfg: dict, counter: int):
    excel_file = cfg.get("excel_file", "output.xlsx")
    cols = all_excel_cols(job["columns"])
    wb   = openpyxl.load_workbook(excel_file)
    ws   = wb[cfg.get("excel_sheet_name", "Data")]

    row = {"#": counter}
    for col in job["columns"]:
        row[col["name"]] = val(data.get(label_to_key(col["name"])))
    row["Article URL"]    = article["url"]
    row["Date Published"] = str(article.get("publish_date") or "Unknown")
    row["Date Added"]     = datetime.now().strftime("%Y-%m-%d %H:%M")

    for col_name, value in row.items():
        ci = col_map.get(col_name)
        if ci:
            ws.cell(row=row_num, column=ci, value=value)

    if (row_num - 2) % 2 == 0:
        fill = PatternFill("solid", start_color="DCE6F1", end_color="DCE6F1")
        for ci in range(1, len(cols) + 1):
            ws.cell(row=row_num, column=ci).fill = fill

    wb.save(excel_file)
    wb.close()


# ══════════════════════════════════════════════════════════════════════════════
# RAW ARTICLES TXT
# ══════════════════════════════════════════════════════════════════════════════

def write_raw_article(cfg: dict, article: dict, text: str, status: str, extra: dict = None):
    raw_file = cfg.get("raw_article_file", "raw_articles.txt")
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(raw_file, "a", encoding="utf-8") as f:
        f.write("\n")
        f.write("╔" + "═" * 78 + "╗\n")
        f.write(f"║  RUN       : {RUN_ID:<63}║\n")
        f.write(f"║  TIME      : {now:<63}║\n")
        f.write(f"║  STATUS    : {status:<63}║\n")
        f.write("╚" + "═" * 78 + "╝\n")
        f.write(f"  TITLE     : {article.get('title', 'N/A')}\n")
        f.write(f"  URL       : {article.get('url', 'N/A')}\n")
        f.write(f"  PUBLISHED : {article.get('publish_date', 'N/A')}\n")
        f.write(f"  QUERY     : {article.get('query', 'N/A')}\n")
        if extra:
            f.write("  ── Extracted ──────────────────────────────────────────────────────\n")
            for k, v in extra.items():
                f.write(f"  {k:<18}: {v}\n")
        if text:
            chars = len(text)
            f.write(f"\n  ── Text ({chars:,} chars) ──────────────────────────────────────────────\n")
            f.write(text[:4000])
            if chars > 4000:
                f.write(f"\n  ... [{chars - 4000:,} more chars] ...\n")
        else:
            f.write("\n  [NO TEXT]\n")
        f.write("\n" + "─" * 80 + "\n")


# ══════════════════════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════════════════════

def run():
    _token_totals["prompt"] = _token_totals["completion"] = _token_totals["calls"] = 0

    job = load_job()
    cfg = load_config()
    log = setup_logging(cfg.get("log_file", "run_log.txt"), UI_LOG_FILE)

    topic    = job["topic"]
    columns  = job["columns"]
    start_dt = datetime.strptime(job["start_date"], "%Y-%m-%d").date()
    end_dt   = datetime.strptime(job["end_date"], "%Y-%m-%d").date() if job.get("end_date") else date.today()
    threshold = cfg.get("duplicate_detection", {}).get("fuzzy_match_threshold", 85)
    delay     = cfg.get("request_delay_seconds", 1)

    log.info("")
    log.info("▓" * 70)
    log.info("  NEWS TRACKER — RUN STARTED")
    log.info(f"  Run ID  : {RUN_ID}")
    log.info(f"  Topic   : {topic}")
    log.info(f"  Columns : {len(columns)} defined")
    log.info(f"  Range   : {start_dt} → {end_dt}  ({(end_dt - start_dt).days} days)")
    log.info(f"  Model   : {cfg.get('ai_model', 'gpt-4o-mini')}")
    log.info("▓" * 70)

    # ── Source toggles + domain lists ─────────────────────────────────────
    use_openai_search = cfg.get("use_openai_search", True)
    use_gnews         = cfg.get("use_gnews",  False)
    use_gdelt         = cfg.get("use_gdelt",  False)
    blocklist         = set(cfg.get("domain_blocklist",  []))
    sourcelist        = cfg.get("domain_sourcelist", [])

    if not any([use_openai_search, use_gnews, use_gdelt]):
        log.error("FATAL: All search sources disabled. Enable at least one in Settings → Search Sources.")
        return

    # Conflict check — domain in both lists
    conflicts = [d for d in sourcelist if d in blocklist]
    if conflicts:
        log.warning(f"  ⚠ Domain conflict: {', '.join(conflicts)} in both blocklist and sourcelist — blocklist wins")

    openai_key = os.environ.get("OPENAI_API_KEY") or cfg.get("openai_api_key", "")

    if not openai_key:
        log.error("FATAL: OPENAI_API_KEY not set. Add it via Settings → API Keys in the admin panel.")
        return

    ai_client     = OpenAI(api_key=openai_key)
    search_client = OpenAI(api_key=openai_key) if use_openai_search else None

    sources_enabled = ", ".join(filter(None, [
        "OpenAI" if use_openai_search else None,
        "GNews"  if use_gnews         else None,
        "GDELT"  if use_gdelt         else None,
    ]))
    log.info(f"  AI model    : {cfg.get('ai_model', 'gpt-4o-mini')}")
    log.info(f"  Web search  : {sources_enabled}")

    # ── Enrich column descriptions ─────────────────────────────────────────
    log.info("")
    log.info("── Pre-step: Column Description Enrichment ─────────────────────────")
    columns = enrich_column_descriptions(topic, columns, ai_client, cfg.get("ai_model", "gpt-4o-mini"), log)
    job = {**job, "columns": columns}   # keep job in sync for Excel headers

    # ── Generate Excel filename from topic ─────────────────────────────────
    excel_name = generate_excel_filename(topic, RUN_ID)
    cfg = {**cfg, "excel_file": excel_name}
    log.info(f"  Output file : {excel_name}")

    # ── Excel setup (always a fresh file per run) ──────────────────────────
    log.info("")
    log.info("── Excel Setup ─────────────────────────────────────────────────────")
    ensure_excel_exists(job, cfg, log)
    col_map, next_row, existing_urls, existing_fps = get_excel_state(job, cfg)
    log.info(f"  Next row    : {next_row}")

    # ── Raw article file header ────────────────────────────────────────────
    raw_file = cfg.get("raw_article_file", "raw_articles.txt")
    with open(raw_file, "a", encoding="utf-8") as f:
        f.write("\n\n" + "█" * 80 + "\n")
        f.write(f"  RUN    : {RUN_ID}\n")
        f.write(f"  Topic  : {topic}\n")
        f.write(f"  Range  : {start_dt} → {end_dt}\n")
        f.write("█" * 80 + "\n\n")

    # ── Phase 0: Generate queries ONCE for the full topic ─────────────────
    log.info("")
    log.info("── Phase 0: Generating Search Queries ──────────────────────────────")
    queries = generate_queries(topic, start_dt, end_dt, ai_client, cfg.get("ai_model", "gpt-4o-mini"), log)

    # ── Chunk the date range ───────────────────────────────────────────────
    chunks       = chunk_date_range(start_dt, end_dt)
    total_chunks = len(chunks)
    if total_chunks > 1:
        log.info(f"  Date range split into {total_chunks} quarter-chunks")
    else:
        log.info(f"  Date range fits in a single chunk (≤ 90 days)")

    stats = {
        "urls_collected": 0, "scraped": 0, "relevant": 0,
        "added": 0,
        "skipped_no_text": 0, "skipped_date": 0,
        "skipped_relevance": 0, "skipped_ai": 0,
        "skipped_dedup": 0, "errors": 0,
    }
    counter = next_row - 3   # first article written gets #1

    # ── Per-chunk loop ─────────────────────────────────────────────────────
    for chunk_i, (chunk_start, chunk_end) in enumerate(chunks, 1):
        log.info("")
        log.info(f"── Chunk {chunk_i}/{total_chunks}: {chunk_start} → {chunk_end} " + "─" * 30)

        # ── Phase 1: URL collection for this chunk ─────────────────────────
        openai_articles: list = []
        gnews_articles:  list = []
        gdelt_articles:  list = []

        if use_openai_search:
            log.info("── Phase 1A: OpenAI Web Search ─────────────────────────────────────")
            try:
                openai_articles = search_articles(queries, search_client, log, start_dt=chunk_start)
            except Exception as e:
                log.error(f"[ERROR] Phase 1A: crashed — {type(e).__name__}: {e}")
                openai_articles = []

        if use_gnews:
            log.info("")
            log.info("── Phase 1B+C: GNews Search ────────────────────────────────────────")
            try:
                gnews_articles = gnews_search_articles(queries, topic, sourcelist, chunk_start, chunk_end, log)
            except Exception as e:
                log.error(f"[ERROR] Phase 1B+C: crashed — {type(e).__name__}: {e}")
                gnews_articles = []

        if use_gdelt:
            log.info("")
            log.info("── Phase 1D: GDELT Search ──────────────────────────────────────────")
            try:
                gdelt_articles = gdelt_search_articles(queries, chunk_start, chunk_end, log)
            except Exception as e:
                log.error(f"[ERROR] Phase 1D: crashed — {type(e).__name__}: {e}")
                gdelt_articles = []

        # Combine — OpenAI first so title dedup keeps highest-priority source
        chunk_articles = openai_articles + gnews_articles + gdelt_articles
        log.info(f"[PROGRESS] Collected  OpenAI={len(openai_articles)}  GNews={len(gnews_articles)}  GDELT={len(gdelt_articles)}  →  {len(chunk_articles)} total")
        stats["urls_collected"] += len(chunk_articles)

        # Skip URLs already written (grows across chunks and runs)
        before = len(chunk_articles)
        chunk_articles = [a for a in chunk_articles if a["url"] not in existing_urls]
        if before > len(chunk_articles):
            log.info(f"[PROGRESS] Already in Excel: {before - len(chunk_articles)} removed  →  {len(chunk_articles)} remain")

        if not chunk_articles:
            log.info("  No new URLs in this chunk — skipping to next")
            continue

        # Blocklist filter
        if blocklist:
            before_bl = len(chunk_articles)
            chunk_articles = filter_blocked_domains(chunk_articles, blocklist, log)
            if len(chunk_articles) < before_bl:
                log.info(f"[PROGRESS] Blocklist: {before_bl - len(chunk_articles)} removed  →  {len(chunk_articles)} remain")

        # Title fuzzy dedup (OpenAI > GNews > GDELT priority preserved)
        before_dd = len(chunk_articles)
        chunk_articles = title_fuzzy_dedup(chunk_articles, threshold=85, log=log)
        if len(chunk_articles) < before_dd:
            log.info(f"[PROGRESS] Title dedup: {before_dd - len(chunk_articles)} removed  →  {len(chunk_articles)} remain")

        # Stage 1 pre-filter: date (free, instant)
        log.info("")
        log.info("── Pre-filter: Date ────────────────────────────────────────────────")
        chunk_articles = date_filter(chunk_articles, chunk_start, chunk_end, log)

        if not chunk_articles:
            log.info("  All articles date-filtered — skipping to next chunk")
            continue

        log.info(f"[PROGRESS] Pre-filter cleared: {len(chunk_articles)} article(s) enter title batching")

        # ── Stage 2 pre-filter + processing: pipelined in batches ──────────
        total_in_chunk  = len(chunk_articles)
        total_batches   = (total_in_chunk + TITLE_BATCH_SIZE - 1) // TITLE_BATCH_SIZE

        for batch_num in range(total_batches):
            batch_start_idx = batch_num * TITLE_BATCH_SIZE
            batch = chunk_articles[batch_start_idx : batch_start_idx + TITLE_BATCH_SIZE]

            log.info("")
            log.info(f"── Batch {batch_num + 1}/{total_batches}  ({len(batch)} titles — title relevance) ──────────────")

            # Stage 2: title relevance AI call for this batch only
            passing = title_relevance_batch(
                batch, topic, chunk_start, chunk_end,
                ai_client, cfg.get("ai_model", "gpt-4o-mini"), log,
            )

            if not passing:
                log.info("  No articles passed title relevance in this batch — next batch")
                continue

            log.info(f"── Processing Articles ({len(passing)} from this batch) ───────────────────")

            # Process each passing article immediately — don't wait for other batches
            batch_total = len(passing)
            for batch_art_i, art in enumerate(passing, 1):
                log.info("")
                log.info(f"  ┌─ [{batch_art_i}/{batch_total}] {(art.get('title') or art['url'])[:70]}")
                log.info(f"  │  URL: {art['url'][:72]}")
                time.sleep(delay)

                # Decode GNews redirect URL lazily — only now that the article passed all filters
                if "news.google.com" in art["url"]:
                    decoded = _decode_gnews_url(art["url"], log)
                    if decoded is None:
                        log.info("  └─ [SKIP] Could not decode GNews redirect URL")
                        stats["skipped"] = stats.get("skipped", 0) + 1
                        log.info(f"[PROGRESS] Article {batch_art_i}/{batch_total}")
                        continue
                    art["url"] = decoded
                    if art["url"] in existing_urls:
                        log.info("  └─ [SKIP] Already in Excel (after URL decode)")
                        log.info(f"[PROGRESS] Article {batch_art_i}/{batch_total}")
                        continue
                    log.info(f"  │  Decoded → {art['url'][:72]}")

                # Step 1: Fetch
                text, pub_date = scrape_article(art["url"], cfg, log)

                if not text:
                    log.info("  └─ [SKIP] No text extracted")
                    write_raw_article(cfg, art, "", "SKIP — no text")
                    stats["skipped_no_text"] += 1
                    log.info(f"[PROGRESS] Article {batch_art_i}/{batch_total}")
                    continue

                # Early date drop — confirmed date outside full run range
                if pub_date and (pub_date < start_dt or pub_date > end_dt):
                    log.info(f"  └─ [SKIP] Out of range: {pub_date}")
                    write_raw_article(cfg, art, text, f"SKIP — out of range ({pub_date})")
                    stats["skipped_date"] += 1
                    log.info(f"[PROGRESS] Article {batch_art_i}/{batch_total}")
                    continue

                log.info(f"  │  {len(text):,} chars | {pub_date or 'date unknown'}")
                art["full_text"]    = text
                art["publish_date"] = pub_date
                stats["scraped"] += 1

                # Step 2: Relevance check
                if not is_relevant(art.get("title", ""), text[:400], topic, ai_client, cfg.get("ai_model", "gpt-4o-mini"), log):
                    log.info("  └─ [SKIP] Not relevant to topic")
                    write_raw_article(cfg, art, text, "SKIP — not relevant")
                    stats["skipped_relevance"] += 1
                    log.info(f"[PROGRESS] Article {batch_art_i}/{batch_total}")
                    continue

                stats["relevant"] += 1

                # Step 2b: AI date extraction — only for relevant articles with unknown date
                if not pub_date:
                    log.info("  │  Date unknown — asking AI to find publish date...")
                    pub_date = extract_date_with_ai(
                        art.get("title", ""), text, ai_client, cfg.get("ai_model", "gpt-4o-mini"), log
                    )
                    if pub_date:
                        log.info(f"  │  AI publish date: {pub_date}")
                        art["publish_date"] = pub_date
                        if pub_date < start_dt or pub_date > end_dt:
                            log.info(f"  └─ [SKIP] Out of range (AI date): {pub_date}")
                            write_raw_article(cfg, art, text, f"SKIP — out of range ({pub_date})")
                            stats["skipped_date"] += 1
                            log.info(f"[PROGRESS] Article {batch_art_i}/{batch_total}")
                            continue
                    else:
                        log.info("  │  AI could not determine date — proceeding")

                # Step 3: AI extraction
                data, err = extract_with_ai(art, topic, columns, ai_client, cfg)

                if err:
                    log.info(f"  └─ [SKIP] {err}")
                    stats["skipped_ai"] += 1
                    write_raw_article(cfg, art, text, f"SKIP — {err}")
                    log.info(f"[PROGRESS] Article {batch_art_i}/{batch_total}")
                    continue

                # Step 4: Fuzzy dedup
                fp = make_fingerprint(data, columns)
                if is_duplicate(fp, existing_fps, threshold):
                    log.info("  └─ [SKIP] Duplicate match in Excel")
                    stats["skipped_dedup"] += 1
                    write_raw_article(cfg, art, text, "SKIP — duplicate")
                    log.info(f"[PROGRESS] Article {batch_art_i}/{batch_total}")
                    continue

                if fp:
                    existing_fps.append(fp)

                # Step 5: Write to Excel immediately
                counter += 1
                try:
                    append_row_to_excel(data, art, next_row, col_map, job, cfg, counter)
                    next_row += 1
                    existing_urls.add(art["url"])   # prevents re-processing in later chunks
                    stats["added"] += 1
                    extra = {col["name"]: val(data.get(label_to_key(col["name"]))) for col in columns[:6]}
                    log.info(f"  └─ [EXCEL] ✓ Row #{counter} written")
                    write_raw_article(cfg, art, text, f"ADDED — row {counter}", extra=extra)
                except Exception as e:
                    log.error(f"  └─ [EXCEL] Write failed: {type(e).__name__}: {e}")
                    stats["errors"] += 1

                log.info(f"[PROGRESS] Article {batch_art_i}/{batch_total}")

    # ── Summary ────────────────────────────────────────────────────────────
    total_tok = _token_totals["prompt"] + _token_totals["completion"]
    est_cost  = total_tok / 1_000_000 * 0.40   # rough blended rate $/1M tokens
    log.info("")
    log.info("── Token Usage Summary ─────────────────────────────────────────────")
    log.info(f"[TOKENS] {'AI calls':<28} →  {_token_totals['calls']:>6,}")
    log.info(f"[TOKENS] {'Total prompt tokens':<28} →  {_token_totals['prompt']:>6,}")
    log.info(f"[TOKENS] {'Total completion tokens':<28} →  {_token_totals['completion']:>6,}")
    log.info(f"[TOKENS] {'Grand total tokens':<28} →  {total_tok:>6,}")
    log.info(f"[TOKENS] {'Estimated cost':<28} →  ~${est_cost:.4f}")

    log.info("")
    log.info("▓" * 70)
    log.info(f"  RUN COMPLETE — {RUN_ID}")
    log.info(f"  {'Chunks processed':<28}: {total_chunks}")
    log.info(f"  {'URLs collected':<28}: {stats['urls_collected']}")
    log.info(f"  {'Scraped with text':<28}: {stats['scraped']}")
    log.info(f"  {'Relevant':<28}: {stats['relevant']}")
    log.info(f"  {'Added to Excel':<28}: {stats['added']}")
    log.info(f"  {'Skipped (no text)':<28}: {stats['skipped_no_text']}")
    log.info(f"  {'Skipped (out of range)':<28}: {stats['skipped_date']}")
    log.info(f"  {'Skipped (not relevant)':<28}: {stats['skipped_relevance']}")
    log.info(f"  {'Skipped (AI error)':<28}: {stats['skipped_ai']}")
    log.info(f"  {'Skipped (duplicate)':<28}: {stats['skipped_dedup']}")
    log.info(f"  {'Errors':<28}: {stats['errors']}")
    log.info("▓" * 70)
    log.info("")

    with open(raw_file, "a", encoding="utf-8") as f:
        f.write("\n" + "█" * 80 + "\n")
        f.write(f"  SUMMARY: {RUN_ID}\n")
        f.write(f"  Chunks          : {total_chunks}\n")
        f.write(f"  URLs collected  : {stats['urls_collected']}\n")
        f.write(f"  Scraped         : {stats['scraped']}\n")
        f.write(f"  Relevant        : {stats['relevant']}\n")
        f.write(f"  Added to Excel  : {stats['added']}\n")
        f.write(f"  Skipped (AI)    : {stats['skipped_ai']}\n")
        f.write(f"  Skipped (dedup) : {stats['skipped_dedup']}\n")
        f.write(f"  Errors          : {stats['errors']}\n")
        f.write("█" * 80 + "\n\n")


if __name__ == "__main__":
    try:
        run()
    except Exception as e:
        import traceback
        cfg_log = "run_log.txt"
        try:
            cfg_log = __import__("json").load(open(CONFIG_FILE)).get("log_file", cfg_log)
        except Exception:
            pass
        msg = f"FATAL CRASH: {type(e).__name__}: {e}\n{traceback.format_exc()}"
        print(msg)
        try:
            with open(cfg_log, "a", encoding="utf-8") as f:
                f.write(f"\n{msg}\n")
        except Exception:
            pass
        # Write to UI log so the admin panel shows the crash
        try:
            ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            with open(UI_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"{ts} [ERROR   ] FATAL: {type(e).__name__}: {e}\n")
                f.write(f"{ts} [ERROR   ] {traceback.format_exc().splitlines()[-2]}\n")
        except Exception:
            pass
        raise
