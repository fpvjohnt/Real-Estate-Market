"""
ingest_zillow.py — Step 2
Fetch live Zillow listing data via PullAPI "Zillow Scraper API" on RapidAPI.

Confirmed working API config:
  Host:     zillow-scraper-api.p.rapidapi.com
  Endpoint: GET /zillow/search
  Params:   location=<zip>, status=forSale | recentlySold

Response shape (confirmed):
  {
    "success": true,
    "data": {
      "total_results": N,
      "listings": [
        {
          "zpid", "address", "city", "state", "zipcode",
          "price",           -- list price (forSale) or sold price (recentlySold)
          "bedrooms", "bathrooms", "living_area_sqft",
          "home_type", "listing_status",
          "days_on_zillow",
          "image_url", "detail_url"
        }
      ]
    }
  }

Stores results in:
  zillow_market_data    -- one row per (zip_code, period_end)
  redfin_market_data    -- backfilled when no Redfin CSV row exists

Idempotent — safe to run multiple times.
"""

import sys
import os
import json
import time
import datetime
import statistics
from pathlib import Path
from typing import Optional

# Force UTF-8 stdout on Windows
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import requests
import pandas as pd
import duckdb

# ── Load .env ─────────────────────────────────────────────────────────────────
try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:
    pass

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH  = BASE_DIR / "data" / "real_estate.db"

TARGET_ZIPS = ["92562", "92563", "92590", "92591", "92592",
               "92584", "92585", "92586", "92595"]

ZIP_NAMES = {
    "92562": "Murrieta West",
    "92563": "Murrieta East",
    "92590": "Temecula West",
    "92591": "Temecula Central",
    "92592": "Temecula Wine Country",
    "92584": "Menifee East",
    "92585": "Menifee North",
    "92586": "Sun City (Menifee)",
    "92595": "Wildomar",
}

# ── Confirmed API config ──────────────────────────────────────────────────────
API_HOST    = "zillow-scraper-api.p.rapidapi.com"
SEARCH_EP   = "/zillow/search"
RATE_DELAY      = 4.0   # seconds between each request (respect free-tier limits)
ZIP_PAUSE       = 8.0   # extra pause between ZIP codes
RATE_429_PAUSE  = 30.0  # long pause when rate-limited before retrying
MAX_RETRIES     = 2
TIMEOUT         = 25


# ─────────────────────────────────────────────────────────────────────────────
# DB setup
# ─────────────────────────────────────────────────────────────────────────────

def create_tables(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS zillow_market_data (
            zip_code              VARCHAR  NOT NULL,
            period_end            DATE     NOT NULL,
            -- For-sale stats
            active_count          INTEGER,
            median_list_price     DOUBLE,
            avg_list_price        DOUBLE,
            min_list_price        DOUBLE,
            max_list_price        DOUBLE,
            avg_dom               DOUBLE,
            median_dom            DOUBLE,
            -- Sold stats (90-day window)
            sold_count_90d        INTEGER,
            median_sold_price     DOUBLE,
            -- Derived
            sale_to_list_ratio    DOUBLE,   -- median_sold / median_list
            -- Counts
            single_family_count   INTEGER,
            condo_count           INTEGER,
            -- Metadata
            raw_json              VARCHAR,
            fetched_at            TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (zip_code, period_end)
        )
    """)

    # Individual listings table — one row per listing per fetch date
    # Used by Budget Watch to surface condos, manufactured homes, etc. ≤ $450K
    con.execute("""
        CREATE TABLE IF NOT EXISTS zillow_listings (
            zpid              VARCHAR  NOT NULL,
            zip_code          VARCHAR  NOT NULL,
            fetched_date      DATE     NOT NULL,
            address           VARCHAR,
            city              VARCHAR,
            price             DOUBLE,
            bedrooms          INTEGER,
            bathrooms         DOUBLE,
            living_area_sqft  INTEGER,
            home_type         VARCHAR,
            listing_status    VARCHAR,
            days_on_zillow    INTEGER,
            detail_url        VARCHAR,
            PRIMARY KEY (zpid, fetched_date)
        )
    """)

    con.execute("""
        CREATE TABLE IF NOT EXISTS redfin_market_data (
            zip_code              VARCHAR  NOT NULL,
            period_end            DATE     NOT NULL,
            median_sale_price     DOUBLE,
            median_dom            DOUBLE,
            sale_to_list_ratio    DOUBLE,
            homes_sold            DOUBLE,
            price_drops_pct       DOUBLE,
            inventory             DOUBLE,
            new_listings          DOUBLE,
            PRIMARY KEY (zip_code, period_end)
        )
    """)


# ─────────────────────────────────────────────────────────────────────────────
# API helpers
# ─────────────────────────────────────────────────────────────────────────────

def get_api_key() -> Optional[str]:
    key = os.environ.get("RAPIDAPI_KEY", "").strip()
    if not key or len(key) < 20:
        return None
    return key


def api_headers(api_key: str) -> dict:
    return {
        "X-RapidAPI-Key":  api_key,
        "X-RapidAPI-Host": API_HOST,
        "Accept":          "application/json",
    }


def fetch_listings(zip_code: str, status: str, api_key: str,
                   max_price: Optional[int] = None,
                   home_type: Optional[str] = None) -> Optional[dict]:
    """
    GET /zillow/search?location=<zip>&status=<status>[&maxPrice=N][&homeType=X]
    status:    "forSale" | "recentlySold"
    max_price: optional price ceiling (used for budget search pass)
    home_type: optional type filter e.g. "CONDO" or "MANUFACTURED" (budget pass)
    Returns parsed JSON or None on failure.
    """
    url    = f"https://{API_HOST}{SEARCH_EP}"
    params: dict = {"location": zip_code, "status": status}
    if max_price:
        params["maxPrice"] = max_price
    if home_type:
        params["homeType"] = home_type
    hdrs   = api_headers(api_key)

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            resp = requests.get(url, params=params, headers=hdrs, timeout=TIMEOUT)

            if resp.status_code == 200:
                data = resp.json()
                if data.get("success") is False:
                    print(f"      API error: {data.get('error', 'unknown')}")
                    return None
                return data

            if resp.status_code == 429:
                print(f"      Rate limited — waiting {RATE_429_PAUSE}s before retry …")
                time.sleep(RATE_429_PAUSE)
                continue

            if resp.status_code in (401, 403):
                print(f"      Auth error {resp.status_code} — check RAPIDAPI_KEY")
                return None

            print(f"      HTTP {resp.status_code}: {resp.text[:200]}")
            return None

        except requests.exceptions.Timeout:
            print(f"      Timeout (attempt {attempt})")
            time.sleep(2 ** attempt)
        except Exception as exc:
            print(f"      Request error: {exc}")
            return None

    return None


# ─────────────────────────────────────────────────────────────────────────────
# Parse confirmed API response shape
# ─────────────────────────────────────────────────────────────────────────────

def extract_listings(response: dict) -> list[dict]:
    """Extract the listings array from the confirmed response shape."""
    if not response:
        return []
    data = response.get("data", {})
    if isinstance(data, dict):
        return data.get("listings", [])
    return []


def get_total_results(response: dict) -> int:
    """Extract total_results count from response."""
    data = response.get("data", {})
    if isinstance(data, dict):
        return data.get("total_results", 0)
    return 0


def safe_median(vals: list) -> Optional[float]:
    clean = [v for v in vals if v is not None and isinstance(v, (int, float)) and v > 0]
    return statistics.median(clean) if clean else None


def safe_mean(vals: list) -> Optional[float]:
    clean = [v for v in vals if v is not None and isinstance(v, (int, float)) and v > 0]
    return round(statistics.mean(clean), 2) if clean else None


def aggregate_for_sale(response: dict) -> dict:
    """Compute stats from forSale listings."""
    listings  = extract_listings(response)
    total     = get_total_results(response)  # use API total, not just page count

    prices = []
    doms   = []
    sf_count    = 0
    condo_count = 0

    for p in listings:
        price = p.get("price")
        if price and isinstance(price, (int, float)) and price > 50_000:
            prices.append(float(price))

        dom = p.get("days_on_zillow")
        if dom is not None and isinstance(dom, (int, float)) and 0 <= dom <= 999:
            doms.append(float(dom))

        htype = (p.get("home_type") or "").upper()
        if "SINGLE" in htype or "TOWNHOUSE" in htype:
            sf_count += 1
        elif "CONDO" in htype or "APARTMENT" in htype:
            condo_count += 1

    return {
        "active_count":      total or len(listings),
        "median_list_price": safe_median(prices),
        "avg_list_price":    safe_mean(prices),
        "min_list_price":    min(prices) if prices else None,
        "max_list_price":    max(prices) if prices else None,
        "avg_dom":           safe_mean(doms),
        "median_dom":        safe_median(doms),
        "single_family_count": sf_count,
        "condo_count":       condo_count,
    }


def aggregate_sold(response: dict) -> dict:
    """Compute stats from recentlySold listings."""
    listings = extract_listings(response)
    total    = get_total_results(response)

    prices = []
    doms   = []

    for p in listings:
        price = p.get("price")
        if price and isinstance(price, (int, float)) and price > 50_000:
            prices.append(float(price))

        dom = p.get("days_on_zillow")
        if dom is not None and isinstance(dom, (int, float)) and 0 <= dom <= 999:
            doms.append(float(dom))

    return {
        "sold_count_90d":    total or len(listings),
        "median_sold_price": safe_median(prices),
        "avg_dom_sold":      safe_mean(doms),
    }


# ─────────────────────────────────────────────────────────────────────────────
# Individual listing storage
# ─────────────────────────────────────────────────────────────────────────────

def save_individual_listings(
    con:          duckdb.DuckDBPyConnection,
    zip_code:     str,
    fetched_date: datetime.date,
    response:     dict,
) -> int:
    """
    Save every individual listing from a Zillow API response into zillow_listings.
    Returns count of new rows inserted.
    """
    listings = extract_listings(response)
    if not listings:
        return 0

    inserted = 0
    for p in listings:
        zpid = str(p.get("zpid", "")).strip()
        if not zpid:
            continue

        price = p.get("price")
        if price and isinstance(price, (int, float)):
            price = float(price)
        else:
            price = None

        beds  = p.get("bedrooms")
        baths = p.get("bathrooms")
        sqft  = p.get("living_area_sqft") or p.get("livingArea")
        dom   = p.get("days_on_zillow") or p.get("daysOnZillow")

        try:
            con.execute("""
                INSERT INTO zillow_listings
                    (zpid, zip_code, fetched_date, address, city,
                     price, bedrooms, bathrooms, living_area_sqft,
                     home_type, listing_status, days_on_zillow, detail_url)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT (zpid, fetched_date) DO UPDATE SET
                    price           = excluded.price,
                    days_on_zillow  = excluded.days_on_zillow,
                    listing_status  = excluded.listing_status
            """, [
                zpid,
                zip_code,
                fetched_date,
                str(p.get("address", "") or ""),
                str(p.get("city", "") or ""),
                price,
                int(beds)   if beds  is not None else None,
                float(baths) if baths is not None else None,
                int(sqft)   if sqft  is not None else None,
                str(p.get("home_type", "") or ""),
                str(p.get("listing_status", "For Sale") or "For Sale"),
                int(dom)    if dom   is not None else None,
                str(p.get("detail_url", "") or ""),
            ])
            inserted += 1
        except Exception:
            pass

    return inserted


# ─────────────────────────────────────────────────────────────────────────────
# DB upserts
# ─────────────────────────────────────────────────────────────────────────────

def upsert_zillow(
    con:        duckdb.DuckDBPyConnection,
    zip_code:   str,
    period_end: datetime.date,
    sale:       dict,
    sold:       dict,
    raw_json:   str,
) -> None:
    con.execute(
        "DELETE FROM zillow_market_data WHERE zip_code = ? AND period_end = ?",
        [zip_code, period_end]
    )

    # Compute sale-to-list ratio: sold_median / list_median
    stl = None
    med_sold = sold.get("median_sold_price")
    med_list = sale.get("median_list_price")
    if med_sold and med_list and med_list > 0:
        ratio = med_sold / med_list
        if 0.70 <= ratio <= 1.30:
            stl = round(ratio, 4)

    con.execute("""
        INSERT INTO zillow_market_data (
            zip_code, period_end,
            active_count, median_list_price, avg_list_price,
            min_list_price, max_list_price,
            avg_dom, median_dom,
            sold_count_90d, median_sold_price,
            sale_to_list_ratio,
            single_family_count, condo_count,
            raw_json, fetched_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
    """, [
        zip_code,           period_end,
        sale.get("active_count"),
        sale.get("median_list_price"),
        sale.get("avg_list_price"),
        sale.get("min_list_price"),
        sale.get("max_list_price"),
        sale.get("avg_dom"),
        sale.get("median_dom"),
        sold.get("sold_count_90d"),
        sold.get("median_sold_price"),
        stl,
        sale.get("single_family_count"),
        sale.get("condo_count"),
        raw_json,
    ])


def backfill_redfin(
    con:        duckdb.DuckDBPyConnection,
    zip_code:   str,
    period_end: datetime.date,
    sale:       dict,
    sold:       dict,
) -> bool:
    """Insert into redfin_market_data only if no row already exists there."""
    exists = con.execute(
        "SELECT COUNT(*) FROM redfin_market_data WHERE zip_code = ? AND period_end = ?",
        [zip_code, period_end]
    ).fetchone()[0]

    if exists:
        return False

    med_sold = sold.get("median_sold_price")
    med_list = sale.get("median_list_price")
    stl = None
    if med_sold and med_list and med_list > 0:
        r = med_sold / med_list
        if 0.70 <= r <= 1.30:
            stl = round(r, 4)

    con.execute("""
        INSERT INTO redfin_market_data
            (zip_code, period_end, median_sale_price, median_dom,
             sale_to_list_ratio, homes_sold, price_drops_pct, inventory, new_listings)
        VALUES (?,?,?,?,?,?,?,?,?)
    """, [
        zip_code,
        period_end,
        med_sold or med_list,          # best available price
        sale.get("median_dom"),
        stl,
        sold.get("sold_count_90d"),
        None,                          # price_drops_pct not available from this API
        sale.get("active_count"),
        None,                          # new_listings not available from this API
    ])
    return True


# ─────────────────────────────────────────────────────────────────────────────
# Main
# ─────────────────────────────────────────────────────────────────────────────

def ingest_zillow(quiet: bool = False) -> dict:
    api_key = get_api_key()
    if not api_key:
        print("WARNING: RAPIDAPI_KEY not set — skipping Zillow ingestion.")
        print("   Add your full key to .env:  RAPIDAPI_KEY=xxxxxxxxxxxxxxxxxxxx")
        return {"status": "skipped", "reason": "no_api_key", "zips_fetched": 0}

    os.makedirs(BASE_DIR / "data", exist_ok=True)
    con = duckdb.connect(str(DB_PATH))
    create_tables(con)

    today      = datetime.date.today()
    period_end = today - datetime.timedelta(days=(today.weekday() + 1) % 7)

    if not quiet:
        print(f"   Host:        {API_HOST}")
        print(f"   Endpoint:    {SEARCH_EP}")
        print(f"   Period end:  {period_end}")
        print(f"   Target ZIPs: {', '.join(TARGET_ZIPS)}")
        print()

    summary = {
        "status":            "ok",
        "period_end":        str(period_end),
        "zips_fetched":      0,
        "zips_failed":       0,
        "total_active":      0,
        "total_sold_90d":    0,
        "redfin_rows_added": 0,
        "per_zip":           {},
    }

    for zip_code in TARGET_ZIPS:
        name = ZIP_NAMES.get(zip_code, zip_code)
        if not quiet:
            print(f"   [{zip_code}] {name}")

        # ── 1. For-sale listings (market-wide) ────────────────────────────
        if not quiet:
            print(f"      Fetching forSale listings (market-wide) …")
        sale_resp = fetch_listings(zip_code, "forSale", api_key)
        time.sleep(RATE_DELAY)

        if not sale_resp:
            print(f"      No response — skipping {zip_code}")
            summary["zips_failed"] += 1
            summary["per_zip"][zip_code] = {"status": "failed", "reason": "no_sale_data"}
            continue

        # Save all individual for-sale listings
        n_listings = save_individual_listings(con, zip_code, period_end, sale_resp)
        if not quiet:
            print(f"      Saved {n_listings} individual listings to zillow_listings")

        # ── 2. Budget pass: Condos + Manufactured ≤ $450K ────────────────
        # Two targeted API calls so the API's homeType filter does the heavy
        # lifting before we even save rows — no single-family results wasted.
        BUDGET_CAP    = 450_000
        BUDGET_TYPES  = [("CONDO", "condos"), ("MANUFACTURED", "manufactured homes")]
        total_budget  = 0
        for api_type, label in BUDGET_TYPES:
            if not quiet:
                print(f"      Fetching budget {label} (≤ ${BUDGET_CAP:,}) …")
            b_resp = fetch_listings(zip_code, "forSale", api_key,
                                    max_price=BUDGET_CAP, home_type=api_type)
            time.sleep(RATE_DELAY)
            if b_resp:
                n_b = save_individual_listings(con, zip_code, period_end, b_resp)
                cnt = len(extract_listings(b_resp))
                total_budget += cnt
                if not quiet:
                    print(f"        → {cnt} {label} found ({n_b} new saved)")
            else:
                if not quiet:
                    print(f"        → No data for {label} (API may not support homeType filter)")
        if not quiet and total_budget == 0:
            print(f"      ℹ  No budget listings found — will rely on post-filter in market_metrics")

        # ── 3. Recently sold listings ──────────────────────────────────────
        if not quiet:
            print(f"      Fetching recentlySold listings …")
        sold_resp = fetch_listings(zip_code, "recentlySold", api_key)
        time.sleep(RATE_DELAY)

        # ── Aggregate market stats ─────────────────────────────────────────
        sale_stats = aggregate_for_sale(sale_resp)
        sold_stats = aggregate_sold(sold_resp) if sold_resp else {}

        # ── Print per-ZIP summary ──────────────────────────────────────────
        if not quiet:
            p    = sale_stats.get("median_list_price")
            dom  = sale_stats.get("median_dom")
            sp   = sold_stats.get("median_sold_price")
            stl  = None
            if p and sp and p > 0:
                r = sp / p
                stl = r if 0.70 <= r <= 1.30 else None

            p_s   = ("$" + f"{p:,.0f}")  if p   else "N/A"
            sp_s  = ("$" + f"{sp:,.0f}") if sp  else "N/A"
            dom_s = f"{dom:.0f}d"         if dom else "N/A"
            stl_s = f"{stl:.3f}"          if stl else "N/A"

            print(f"      Active: {sale_stats.get('active_count', 0):>4} | "
                  f"List: {p_s} | Sold: {sp_s} | "
                  f"DOM: {dom_s} | Sale/List: {stl_s}")

        # ── Save aggregate + raw JSON ──────────────────────────────────────
        raw_blob = json.dumps(
            {"sale": sale_resp, "sold": sold_resp or {}}, default=str
        )[:60_000]

        upsert_zillow(con, zip_code, period_end, sale_stats, sold_stats, raw_blob)
        added = backfill_redfin(con, zip_code, period_end, sale_stats, sold_stats)

        # Pause between ZIP codes to respect API rate limits
        if zip_code != TARGET_ZIPS[-1]:
            if not quiet:
                print(f"      Pausing {ZIP_PAUSE}s before next ZIP …")
            time.sleep(ZIP_PAUSE)

        summary["zips_fetched"]      += 1
        summary["total_active"]      += sale_stats.get("active_count") or 0
        summary["total_sold_90d"]    += sold_stats.get("sold_count_90d") or 0
        summary["redfin_rows_added"] += 1 if added else 0
        summary["per_zip"][zip_code]  = {
            "status":            "ok",
            "active_count":      sale_stats.get("active_count"),
            "median_list_price": sale_stats.get("median_list_price"),
            "median_dom":        sale_stats.get("median_dom"),
            "sold_count_90d":    sold_stats.get("sold_count_90d"),
            "median_sold_price": sold_stats.get("median_sold_price"),
        }

    con.commit()
    con.close()

    # ── Final summary ──────────────────────────────────────────────────────────
    print("\nZillow ingestion complete")
    print(f"   ZIPs fetched:           {summary['zips_fetched']}/{len(TARGET_ZIPS)}")
    print(f"   Total active listings:  {summary['total_active']}")
    print(f"   Total sold (90d):       {summary['total_sold_90d']}")
    print(f"   Rows added to redfin_market_data: {summary['redfin_rows_added']}")

    print("\n   Per-ZIP:")
    for z, stats in summary["per_zip"].items():
        n = ZIP_NAMES.get(z, z)
        if stats.get("status") == "failed":
            print(f"     FAIL {z} ({n}): {stats.get('reason')}")
        else:
            p   = stats.get("median_list_price")
            d   = stats.get("median_dom")
            p_s = ("$" + f"{p:,.0f}") if p else "N/A"
            d_s = f"{d:.0f}d" if d else "N/A"
            print(f"     OK   {z} ({n}): "
                  f"{stats.get('active_count', 0)} active | "
                  f"Median {p_s} | DOM {d_s}")

    return summary


if __name__ == "__main__":
    quiet  = "--quiet" in sys.argv
    result = ingest_zillow(quiet=quiet)
    if result.get("status") == "failed":
        sys.exit(1)
