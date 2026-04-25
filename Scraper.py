"""
Green Hydrogen Project Tracker — Weekly Scraper

Flow per article:
  1. Fetch Google News RSS results for each keyword
  2. Decode Google News redirect URL → real article URL (googlenewsdecoder)
  3. Extract full article text (trafilatura → requests fallback)
  4. Send text to AI provider for structured extraction
  5. Write result immediately to Excel (live, one row at a time)

All configuration lives in config.json — no hardcoded defaults here.
"""

import json
import logging
import re
import time
from datetime import datetime
from pathlib import Path
from playwright.sync_api import sync_playwright

import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
import requests
import trafilatura
from gnews import GNews
from googlenewsdecoder import gnewsdecoder


# ─── Constants ────────────────────────────────────────────────────────────────
CONFIG_FILE = "config.json"
RUN_ID = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")


# ══════════════════════════════════════════════════════════════════════════════
# CONFIG
# ══════════════════════════════════════════════════════════════════════════════

def load_config() -> dict:
    cfg_path = Path(CONFIG_FILE)
    if not cfg_path.exists():
        raise FileNotFoundError(
            f"Config file '{CONFIG_FILE}' not found. "
            "Please create it before running the scraper."
        )
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)

    required_keys = [
        "ai_provider", "ai_api_key", "ai_model", "excel_file", "excel_sheet_name",
        "excel_title", "raw_article_file", "log_file", "keywords",
        "max_articles_per_keyword", "days_back", "request_delay_seconds",
        "prompt_schema", "excel_columns", "country_to_region",
        "max_article_text_chars", "min_article_text_chars", "min_fallback_text_chars",
    ]
    missing = [k for k in required_keys if k not in cfg]
    if missing:
        raise KeyError(f"Missing required config keys: {missing}")

    return cfg


# LOGGING
# ═══════════════════════════════════════

def setup_logging(log_file: str) -> logging.Logger:
    """
    Append-mode logging — never clears previous runs.
    Each run is separated by a clear header with RUN_ID.
    """
    logger = logging.getLogger("gh_tracker")
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    logger.propagate = False
    fmt = logging.Formatter("%(asctime)s [%(levelname)-8s] %(message)s", datefmt="%Y-%m-%d %H:%M:%S")

    # File handler — append mode
    fh = logging.FileHandler(log_file, mode="a", encoding="utf-8")
    fh.setLevel(logging.DEBUG)
    fh.setFormatter(fmt)

    # Console handler — INFO and above only
    ch = logging.StreamHandler()
    ch.setLevel(logging.INFO)
    ch.setFormatter(fmt)

    logger.addHandler(fh)
    logger.addHandler(ch)

    return logger


def write_raw_article(cfg: dict, art: dict, text: str, status: str, extra_info: dict = None):
    """
    Append a full article entry to raw_articles.txt — never overwrites old entries.
    Includes all relevant metadata and extracted content for debugging.
    """
    raw_file = cfg["raw_article_file"]
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    with open(raw_file, "a", encoding="utf-8") as f:
        f.write("\n")
        f.write("╔" + "═" * 78 + "╗\n")
        f.write(f"║  RUN        : {RUN_ID:<62} ║\n")
        f.write(f"║  TIMESTAMP  : {now:<62} ║\n")
        f.write(f"║  STATUS     : {status:<62} ║\n")
        f.write("╚" + "═" * 78 + "╝\n")
        f.write(f"  TITLE      : {art.get('title', 'N/A')}\n")
        f.write(f"  SOURCE     : {art.get('source', 'N/A')}\n")
        f.write(f"  KEYWORD    : {art.get('keyword', 'N/A')}\n")
        f.write(f"  PUBLISHED  : {art.get('published', 'N/A')}\n")
        f.write(f"  RAW URL    : {art.get('raw_url', 'N/A')}\n")
        f.write(f"  REAL URL   : {art.get('real_url', 'N/A')}\n")

        if extra_info:
            f.write("  ── Extra Info ─────────────────────────────────────────────────────\n")
            for k, v in extra_info.items():
                f.write(f"  {k:<12}: {v}\n")

        if text:
            char_count = len(text)
            word_count = len(text.split())
            f.write(f"\n  ── Article Text ({char_count:,} chars | {word_count:,} words) ──────────────────────\n")
            f.write(text[:5000])
            if char_count > 5000:
                f.write(f"\n\n  ... [truncated — {char_count - 5000:,} more chars not shown] ...\n")
        else:
            f.write("\n  ── Article Text ────────────────────────────────────────────────────\n")
            f.write("  [NO TEXT EXTRACTED]\n")

        f.write("\n" + "─" * 80 + "\n")


# STEP 1 — FETCH GOOGLE NEWS ARTICLES

def fetch_articles(cfg: dict, log: logging.Logger) -> list:
    """Return deduplicated list of article dicts from Google News."""
    gn = GNews(
        language="en",
        period=f"{cfg['days_back']}d",
        max_results=cfg["max_articles_per_keyword"],
    )
    seen_titles: set = set()
    articles: list = []

    total_keywords = len(cfg["keywords"])
    log.info(f"Searching Google News for {total_keywords} keywords | "
             f"Max {cfg['max_articles_per_keyword']} articles each | "
             f"Last {cfg['days_back']} day(s)")
    log.info("")

    for idx, kw in enumerate(cfg["keywords"], start=1):
        log.info(f"  [{idx}/{total_keywords}] Searching: \"{kw}\"")
        try:
            results = gn.get_news(kw)
            found = 0
            dupes = 0
            for r in results:
                title = r.get("title", "").strip()
                raw_url = r.get("url", "").strip()
                if not raw_url or not title:
                    continue
                norm_title = title.lower()
                if norm_title in seen_titles:
                    dupes += 1
                    continue
                seen_titles.add(norm_title)
                articles.append({
                    "raw_url": raw_url,
                    "title": title,
                    "published": r.get("published date", ""),
                    "source": r.get("publisher", {}).get("title", ""),
                    "keyword": kw,
                })
                found += 1
            log.info(f"         → Found {found} new article(s), {dupes} duplicate(s) skipped")
        except Exception as e:
            log.error(f"         → SEARCH FAILED: {e}")

    log.info("")
    log.info(f"Search complete. Total unique articles to process: {len(articles)}")
    return articles



# STEP 2 — DECODE GOOGLE NEWS URL

def decode_url(raw_url: str) -> tuple[str, str | None]:
    if "news.google.com" not in raw_url:
        return raw_url, None
    try:
        result = gnewsdecoder(raw_url)
        if result.get("status") and result.get("decoded_url"):
            return result["decoded_url"], None
        msg = result.get("message", "No decoded_url returned")
        return raw_url, f"Decoder returned no URL: {msg}"
    except Exception as e:
        return raw_url, f"googlenewsdecoder exception: {e}"


# EXTRACT FULL ARTICLE TEXT

def extract_text(url: str, cfg: dict, log: logging.Logger = None) -> tuple[str | None, str | None, str]:
    if "news.google.com" in url or "google.com/url" in url:
        return None, "URL is still a Google redirect — decoding failed earlier", "none"

    min_chars = cfg["min_article_text_chars"]
    min_fallback = cfg["min_fallback_text_chars"]

    JS_SIGNALS = ["navigator.userAgent", "RocketLazy", "addEventListener(", "window.onload", "DOMContentLoaded"]

    # ── Method 1: Playwright ───────────────────────────────────────────────────────────
    browser = None
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.set_extra_http_headers({
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
            })
            page.goto(url, timeout=30000, wait_until="domcontentloaded")
            page.wait_for_timeout(2000)  # allow JS to finish rendering
            text = page.inner_text("body")
            browser.close()
            browser = None
            text = re.sub(r"\s+", " ", text).strip()
            if text and len(text) > min_chars:
                return text, None, "playwright"
            if log:
                log.debug(f"  │  [PLAYWRIGHT] Got {len(text)} chars — below min_chars threshold, falling through")
    except Exception as e:
        if browser:
            try:
                browser.close()
            except Exception:
                pass
        if log:
            log.warning(f"  │  [PLAYWRIGHT] Failed: {type(e).__name__}: {e}")

    # ── Method 2: Trafilatura ─────────────────────────────────────────────────────
    try:
        downloaded = trafilatura.fetch_url(url)
        if downloaded:
            text = trafilatura.extract(
                downloaded,
                include_comments=False,
                include_tables=False,
                favor_recall=True,
            )
            js_hits = sum(1 for s in JS_SIGNALS if text and s in text)
            if text and len(text) > min_chars and js_hits < 2:
                return text.strip(), None, "trafilatura"
            if log:
                log.debug(f"  │  [TRAFILATURA] Returned {len(text) if text else 0} chars or too many JS signals — falling through")
        else:
            if log:
                log.debug(f"  │  [TRAFILATURA] fetch_url returned nothing (likely 403/blocked)")
    except Exception as e:
        if log:
            log.warning(f"  │  [TRAFILATURA] Failed: {type(e).__name__}: {e}")

    # ── Method 3: Requests fallback ───────────────────────────────────────────
    try:
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/122.0.0.0 Safari/537.36"
            )
        }
        res = requests.get(url, headers=headers, timeout=15)
        if res.status_code == 200:
            text = re.sub(r"<[^>]+>", " ", res.text)
            text = re.sub(r"\s+", " ", text).strip()
            if len(text) > min_fallback:
                return text, None, "requests-fallback"
            return None, f"Fallback text too short ({len(text)} chars)", "requests-fallback"
        return None, f"HTTP {res.status_code} returned from {url}", "requests-fallback"
    except Exception as e:
        return None, f"Text extraction exception: {type(e).__name__}: {e}", "none"


# ══════════════════════════════════════════════════════════════════════════════
# STEP 4 — AI EXTRACTION (provider-agnostic)
# ══════════════════════════════════════════════════════════════════════════════

def build_prompt(cfg: dict, url: str, title: str, text: str) -> str:
    """
    Assemble the extraction prompt from the structured prompt_schema in config.
    Changing persona, fields, rules, or output format only requires editing config.json.
    """
    schema = cfg["prompt_schema"]

    # Header: persona + task
    lines = [
        schema["persona"],
        "",
        f"Task: {schema['task']}",
        "",
    ]

    # Output instructions
    lines.append("Output instructions:")
    for instruction in schema["output_instructions"]:
        lines.append(f"- {instruction}")
    lines.append("")

    # JSON field definitions — build the schema the model must return
    lines.append("Return a JSON object with exactly these keys:")
    lines.append("{")
    fields = schema["fields"]
    for i, field in enumerate(fields):
        comma = "," if i < len(fields) - 1 else ""
        lines.append(f'  "{field["key"]}": "{field["description"]}"{comma}')
    lines.append("}")
    lines.append("")

    # Extraction rules
    lines.append("Critical rules:")
    for rule in schema["rules"]:
        lines.append(f"- {rule}")
    lines.append("")

    # Article content
    article_block = schema["article_template"].format(
        url=url, title=title, text=text
    )
    lines.append(article_block)

    return "\n".join(lines)


def init_ai_client(cfg: dict):
    """
    Initialise and return the correct AI client based on ai_provider in config.
    Supported: 'mistral', 'openai'
    """
    provider = cfg["ai_provider"].lower()
    api_key = cfg["ai_api_key"]

    if provider == "mistral":
        from mistralai.client import Mistral
        return Mistral(api_key=api_key)

    if provider == "openai":
        from openai import OpenAI
        return OpenAI(api_key=api_key)

    raise ValueError(f"Unsupported ai_provider: '{provider}'. Use 'mistral' or 'openai'.")


def call_ai(client, cfg: dict, prompt: str) -> str:
    """
    Send prompt to whichever AI provider is configured and return the raw text response.
    """
    provider = cfg["ai_provider"].lower()
    model = cfg["ai_model"]

    if provider == "mistral":
        response = client.chat.complete(
            model=model,
            messages=[{"role": "user", "content": prompt}],
        )
        return response.choices[0].message.content.strip()

    if provider == "openai":
        response = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            response_format={"type": "json_object"},
        )
        return response.choices[0].message.content.strip()

    raise ValueError(f"Unsupported ai_provider: '{provider}'.")


def extract_with_ai(
    article: dict, client, cfg: dict
) -> tuple[dict | None, str | None]:
    """
    Build prompt from schema, send to AI provider, parse structured JSON response.
    Returns (project_data, error_message). error_message is None on success.
    """
    text = article.get("full_text", "")
    if not text:
        return None, "No article text available to send to AI"

    truncated = text[: cfg["max_article_text_chars"]]

    prompt = build_prompt(
        cfg=cfg,
        url=article["real_url"],
        title=article["title"],
        text=truncated,
    )

    raw = ""
    provider = cfg["ai_provider"].lower()
    try:
        raw = call_ai(client, cfg, prompt)
        raw = re.sub(r"^```json\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)

        data = json.loads(raw)

        if not data.get("is_green_hydrogen_project", True):
            return None, "AI determined this is NOT a green hydrogen project"

        if val(data.get("company")) == "Unspecified" and val(data.get("project_name")) == "Unspecified":
            return None, "AI could not identify a company or project name — skipping"

        return data, None

    except json.JSONDecodeError as e:
        snippet = raw[:300].replace("\n", " ")
        return None, (
            f"AI returned invalid JSON — JSONDecodeError: {e}\n"
            f"          Raw response snippet: {snippet}"
        )
    except Exception as e:
        return None, f"AI API error ({provider}) — {type(e).__name__}: {e}"


# ══════════════════════════════════════════════════════════════════════════════
# STEP 5 — EXCEL HELPERS & LIVE WRITE
# ══════════════════════════════════════════════════════════════════════════════

def infer_region(country: str, country_to_region: dict) -> str:
    if not country:
        return "Unspecified"
    for k, v in country_to_region.items():
        if k.lower() in country.lower():
            return v
    return "Unspecified"


def val(v):
    return v if v not in (None, "", "null", "Null", "NULL") else "Unspecified"


def num(v):
    if v in (None, "", "null"):
        return None
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


def build_row(proj: dict, article_url: str, project_id: str, cfg: dict) -> dict:
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    country = proj.get("country") or "Unspecified"
    region = infer_region(country, cfg["country_to_region"])
    src = article_url

    return {
        "Project ID": project_id,
        "Project Name": val(proj.get("project_name")),
        "Project Website": proj.get("project_website") or "N/A",
        "Company": val(proj.get("company")),
        "Partners": val(proj.get("partners")),
        "Partners Source": src,
        "Country": val(country),
        "Region": region,
        "Location": val(proj.get("location")),
        "Location Source": src,
        "Latitude": num(proj.get("latitude")),
        "Longitude": num(proj.get("longitude")),
        "Type": val(proj.get("type")),
        "Total Project Cost (USD Million)": num(proj.get("total_project_cost_usd_million")),
        "Total Project Cost Source": src,
        "Project Status": val(proj.get("project_status")),
        "Announcement": val(proj.get("announcement_quarter_year")),
        "Commercial Operation Year": num(proj.get("commercial_operation_year")),
        "Commercial Operation Year Source": src,
        "Production Technology": val(proj.get("production_technology")),
        "Production Technology Source": src,
        "Electrolyzer Capacity in Megawatt (MW)": num(proj.get("electrolyzer_capacity_mw")),
        "Electrolyzer Capacity Source": src,
        "Power Feedstock": val(proj.get("power_feedstock")),
        "Power Feedstock Source": src,
        "Reported Green Hydrogen Capacity in Million Tonnes Per Annum (Mtpa)": num(proj.get("green_h2_capacity_mtpa")),
        "Reported Green Hydrogen Capacity Source": src,
        "Final Product": val(proj.get("final_product")),
        "Final Product Source": src,
        "Final Product Capacity": num(proj.get("final_product_capacity")),
        "Units": val(proj.get("final_product_capacity_units")),
        "Final Product Capacity Source": src,
        "Technology Vendor": val(proj.get("technology_vendor")),
        "Technology Vendor Source": src,
        "Offtaker": val(proj.get("offtaker")),
        "Offtaker Source": src,
        "Comments": proj.get("comments") or "-",
        "Article URL": article_url,
        "Last Updated": now,
    }


def ensure_excel_exists(cfg: dict, log: logging.Logger):
    excel_file = cfg["excel_file"]
    if Path(excel_file).exists():
        log.info(f"Excel file found: {excel_file}")
        return

    log.info(f"Excel file not found — creating new file: {excel_file}")
    columns = cfg["excel_columns"]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = cfg["excel_sheet_name"]

    last_col = get_column_letter(len(columns))
    ws.merge_cells(f"A1:{last_col}1")
    ws["A1"] = cfg["excel_title"]
    ws["A1"].font = Font(bold=True, size=13)
    ws["A1"].alignment = Alignment(horizontal="center")

    header_fill = PatternFill("solid", start_color="1F4E79", end_color="1F4E79")
    header_font = Font(bold=True, color="FFFFFF", size=9)

    for col_idx, col_name in enumerate(columns, start=1):
        cell = ws.cell(row=2, column=col_idx, value=col_name)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", wrap_text=True)
        ws.column_dimensions[get_column_letter(col_idx)].width = 20

    ws.row_dimensions[2].height = 40
    ws.freeze_panes = "A3"
    wb.save(excel_file)
    log.info(f"Excel file created with {len(columns)} columns.")


def get_excel_state(cfg: dict) -> tuple[dict, int, set, int]:
    excel_file = cfg["excel_file"]
    wb = openpyxl.load_workbook(excel_file)
    ws = wb[cfg["excel_sheet_name"]]

    header_row = None
    for row in ws.iter_rows():
        for cell in row:
            if str(cell.value).strip() == "Project ID":
                header_row = cell.row
                break
        if header_row:
            break

    if not header_row:
        raise RuntimeError("Cannot find 'Project ID' header in Excel file")

    col_map = {
        str(cell.value).strip(): cell.column
        for cell in ws[header_row]
        if cell.value
    }

    last_row = header_row
    existing_urls: set = set()
    url_col = col_map.get("Article URL")

    for row in ws.iter_rows(min_row=header_row + 1):
        if any(cell.value for cell in row):
            last_row = row[0].row
            if url_col:
                url_val = ws.cell(row=row[0].row, column=url_col).value
                if url_val:
                    existing_urls.add(str(url_val).strip())

    pid_col = col_map.get("Project ID")
    nums = []
    if pid_col:
        for row in ws.iter_rows(min_row=header_row + 1):
            v = ws.cell(row=row[0].row, column=pid_col).value
            if v:
                m = re.match(r"P(\d+)", str(v).strip())
                if m:
                    nums.append(int(m.group(1)))

    wb.close()
    return col_map, last_row + 1, existing_urls, max(nums) + 1 if nums else 1


def append_row_to_excel(row_dict: dict, row_num: int, col_map: dict, cfg: dict):
    excel_file = cfg["excel_file"]
    columns = cfg["excel_columns"]

    wb = openpyxl.load_workbook(excel_file)
    ws = wb[cfg["excel_sheet_name"]]

    for col_name, value in row_dict.items():
        col_idx = col_map.get(col_name)
        if col_idx:
            ws.cell(row=row_num, column=col_idx, value=value)

    data_row_num = row_num - 2
    if data_row_num % 2 == 0:
        fill = PatternFill("solid", start_color="DCE6F1", end_color="DCE6F1")
        for col_idx in range(1, len(columns) + 1):
            ws.cell(row=row_num, column=col_idx).fill = fill

    wb.save(excel_file)
    wb.close()


# ══════════════════════════════════════════════════════════════════════════════
# MAIN RUNNER
# ══════════════════════════════════════════════════════════════════════════════

def run():
    cfg = load_config()
    log = setup_logging(cfg["log_file"])

    # ── Run header (appended to existing log file) ─────────────────────────
    log.info("")
    log.info("▓" * 70)
    log.info(f"  GREEN HYDROGEN TRACKER — NEW RUN STARTED")
    log.info(f"  Run ID   : {RUN_ID}")
    log.info(f"  Provider : {cfg['ai_provider'].upper()}")
    log.info(f"  Model    : {cfg['ai_model']}")
    log.info(f"  Keywords : {len(cfg['keywords'])} keywords configured")
    log.info(f"  Period   : Last {cfg['days_back']} day(s)")
    log.info(f"  Max Arts : {cfg['max_articles_per_keyword']} per keyword")
    log.info(f"  Excel    : {cfg['excel_file']}")
    log.info("▓" * 70)

    # ── API key check ──────────────────────────────────────────────────────
    if not cfg["ai_api_key"]:
        log.error("FATAL: ai_api_key is empty in config.json. Exiting.")
        return

    # ── Init AI client ─────────────────────────────────────────────────────
    try:
        client = init_ai_client(cfg)
        log.info(f"AI client initialized successfully ({cfg['ai_provider'].upper()}).")
    except Exception as e:
        log.error(f"FATAL: Could not initialize AI client: {e}")
        return

    # ── Prepare Excel ──────────────────────────────────────────────────────
    log.info("")
    log.info("── Excel Setup ─────────────────────────────────────────────────────")
    ensure_excel_exists(cfg, log)
    col_map, next_row, existing_urls, next_pid_num = get_excel_state(cfg)
    log.info(f"  Next data row    : {next_row}")
    log.info(f"  Next Project ID  : P{next_pid_num}")
    log.info(f"  Known URLs (dedup): {len(existing_urls)} already in Excel")

    # ── Write raw_articles.txt run header (append mode) ───────────────────
    raw_file = cfg["raw_article_file"]
    with open(raw_file, "a", encoding="utf-8") as f:
        f.write("\n\n")
        f.write("█" * 80 + "\n")
        f.write(f"  NEW RUN: {RUN_ID}\n")
        f.write(f"  Provider: {cfg['ai_provider'].upper()}\n")
        f.write(f"  Model  : {cfg['ai_model']}\n")
        f.write(f"  Period : Last {cfg['days_back']} day(s)\n")
        f.write("█" * 80 + "\n\n")

    # ── Step 1: Fetch articles ─────────────────────────────────────────────
    log.info("")
    log.info("── Step 1: Fetching Articles from Google News ──────────────────────")
    articles = fetch_articles(cfg, log)

    stats = {
        "added": 0,
        "skipped_dup": 0,
        "skipped_notext": 0,
        "skipped_notgh": 0,
        "errors": 0,
    }

    # ── Per-article pipeline ───────────────────────────────────────────────
    log.info("")
    log.info("── Step 2-5: Processing Articles ───────────────────────────────────")

    for i, art in enumerate(articles, start=1):
        log.info("")
        log.info(f"  ┌─ Article {i} of {len(articles)} {'─' * 40}")
        log.info(f"  │  Title   : {art['title'][:75]}")
        log.info(f"  │  Source  : {art['source']}")
        log.info(f"  │  Keyword : {art['keyword']}")
        log.info(f"  │  Published: {art.get('published', 'N/A')}")

        # ── Step 2: Decode URL ─────────────────────────────────────────────
        real_url, decode_err = decode_url(art["raw_url"])
        if decode_err:
            log.warning(f"  │  [URL] Decode failed: {decode_err}")
            log.warning(f"  │  [URL] Falling back to raw URL")
        else:
            log.info(f"  │  [URL] Decoded OK → {real_url[:70]}")

        art["real_url"] = real_url

        # Dedup check
        if real_url in existing_urls:
            log.info(f"  └─ [SKIP] URL already exists in Excel — skipping duplicate")
            stats["skipped_dup"] += 1
            write_raw_article(cfg, art, "", "SKIPPED — Duplicate URL")
            continue
        existing_urls.add(real_url)

        # ── Step 3: Extract article text ───────────────────────────────────
        time.sleep(cfg["request_delay_seconds"])
        text, text_err, method = extract_text(real_url, cfg, log)

        if text_err or not text:
            reason = text_err or "No text returned"
            log.error(f"  │  [TEXT] Extraction FAILED ({method}): {reason}")
            log.info(f"  └─ [SKIP] Article skipped — could not extract text")
            stats["skipped_notext"] += 1
            stats["errors"] += 1
            write_raw_article(cfg, art, "", f"FAILED — Text extraction error: {reason}")
            continue

        log.info(f"  │  [TEXT] Extracted {len(text):,} chars via {method}")
        art["full_text"] = text

        # ── Step 4: AI extraction ─────────────────────────────────────────
        time.sleep(cfg["request_delay_seconds"])
        log.info(f"  │  [AI]   Sending to AI ({cfg['ai_model']})...")
        proj, ai_err = extract_with_ai(art, client, cfg)

        if ai_err:
            if "NOT a green hydrogen project" in ai_err:
                log.info(f"  │  [AI]   {ai_err}")
                log.info(f"  └─ [SKIP] Not a green hydrogen article")
                stats["skipped_notgh"] += 1
                write_raw_article(cfg, art, text, "SKIPPED — Not a green hydrogen project")
            else:
                log.error(f"  │  [AI]   Error: {ai_err}")
                log.info(f"  └─ [SKIP] Article skipped due to AI error")
                stats["errors"] += 1
                write_raw_article(cfg, art, text, f"ERROR — AI: {ai_err}")
            continue

        log.info(f"  │  [AI]   Extraction successful:")
        log.info(f"  │         Project : {proj.get('project_name', 'N/A')}")
        log.info(f"  │         Company : {proj.get('company', 'N/A')}")
        log.info(f"  │         Country : {proj.get('country', 'N/A')}")
        log.info(f"  │         Status  : {proj.get('project_status', 'N/A')}")
        log.info(f"  │         Product : {proj.get('final_product', 'N/A')}")

        # ── Step 5: Write to Excel ─────────────────────────────────────────
        pid = f"P{next_pid_num}"
        next_pid_num += 1
        row_dict = build_row(proj, real_url, pid, cfg)

        try:
            append_row_to_excel(row_dict, next_row, col_map, cfg)
            log.info(f"  └─ [EXCEL] ✓ Written as {pid} at row {next_row}: {row_dict['Project Name']}")
            next_row += 1
            stats["added"] += 1
            write_raw_article(cfg, art, text, f"ADDED TO EXCEL — {pid}", extra_info={
                "Project ID": pid,
                "Project":    proj.get("project_name", "N/A"),
                "Company":    proj.get("company", "N/A"),
                "Country":    proj.get("country", "N/A"),
                "Status":     proj.get("project_status", "N/A"),
                "Product":    proj.get("final_product", "N/A"),
                "Capacity":   f"{proj.get('green_h2_capacity_mtpa', 'N/A')} Mtpa",
                "Cost USD M": proj.get("total_project_cost_usd_million", "N/A"),
            })
        except Exception as e:
            log.error(f"  └─ [EXCEL] WRITE FAILED: {type(e).__name__}: {e}")
            stats["errors"] += 1
            write_raw_article(cfg, art, text, f"ERROR — Excel write failed: {e}")

    # ── Final Summary ──────────────────────────────────────────────────────
    log.info("")
    log.info("▓" * 70)
    log.info(f"  RUN COMPLETE — {RUN_ID}")
    log.info(f"  {'Articles found':<28}: {len(articles)}")
    log.info(f"  {'New rows added to Excel':<28}: {stats['added']}")
    log.info(f"  {'Skipped (duplicate URL)':<28}: {stats['skipped_dup']}")
    log.info(f"  {'Skipped (no text)':<28}: {stats['skipped_notext']}")
    log.info(f"  {'Skipped (not green H2)':<28}: {stats['skipped_notgh']}")
    log.info(f"  {'Errors':<28}: {stats['errors']}")
    log.info(f"  {'Excel file':<28}: {cfg['excel_file']}")
    log.info(f"  {'Log file':<28}: {cfg['log_file']}")
    log.info(f"  {'Raw articles file':<28}: {cfg['raw_article_file']}")
    log.info("▓" * 70)
    log.info("")

    # Also write summary to raw_articles.txt
    with open(cfg["raw_article_file"], "a", encoding="utf-8") as f:
        f.write("\n" + "█" * 80 + "\n")
        f.write(f"  RUN SUMMARY: {RUN_ID}\n")
        f.write(f"  Articles found       : {len(articles)}\n")
        f.write(f"  Added to Excel       : {stats['added']}\n")
        f.write(f"  Skipped (dup)        : {stats['skipped_dup']}\n")
        f.write(f"  Skipped (no text)    : {stats['skipped_notext']}\n")
        f.write(f"  Skipped (not GH)     : {stats['skipped_notgh']}\n")
        f.write(f"  Errors               : {stats['errors']}\n")
        f.write("█" * 80 + "\n\n")


if __name__ == "__main__":
    run()