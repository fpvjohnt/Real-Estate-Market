"""
ingest_fred.py — Step 2
Fetch 30-year fixed mortgage rate from FRED public CSV endpoint,
store in DuckDB table: mortgage_rates, and cache to data/fred_rates.json.
"""

import sys
import json
import os
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import requests
import duckdb

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "real_estate.db"
FRED_JSON_PATH = BASE_DIR / "data" / "fred_rates.json"

FRED_PUBLIC_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=MORTGAGE30US"
FRED_API_URL    = "https://api.stlouisfed.org/fred/series/observations"
REQUEST_TIMEOUT = 20  # seconds
TREND_WINDOW_DAYS = 90


def create_table(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS mortgage_rates (
            date        DATE    NOT NULL PRIMARY KEY,
            rate_pct    DOUBLE  NOT NULL
        )
    """)


def fetch_fred_csv(quiet: bool = False) -> pd.DataFrame | None:
    """Download FRED mortgage rate data and return DataFrame with [date, rate_pct] columns.

    Tries the authenticated FRED API first (when FRED_API_KEY is set), then falls
    back to the public fredgraph.csv endpoint.  Handles both column conventions:
      - FRED API CSV:    realtime_start, realtime_end, date, value
      - Public CSV:      DATE, MORTGAGE30US   (or lowercase variants)
    """
    from io import StringIO
    from dotenv import load_dotenv
    load_dotenv(BASE_DIR / ".env")
    api_key = os.getenv("FRED_API_KEY", "").strip()

    # ── Try authenticated FRED API endpoint (JSON) ───────────────
    if api_key:
        url = (
            f"{FRED_API_URL}?series_id=MORTGAGE30US"
            f"&api_key={api_key}&file_type=json"
        )
        if not quiet:
            print(f"   Fetching FRED API (authenticated): MORTGAGE30US")
        try:
            resp = requests.get(url, timeout=REQUEST_TIMEOUT)
            resp.raise_for_status()
            data = resp.json()
            observations = data.get("observations", [])
            if observations:
                records = [
                    {"date": o["date"], "rate_pct": o["value"]}
                    for o in observations
                    if o.get("value", ".") != "."  # FRED uses "." for missing
                ]
                df = pd.DataFrame(records)
                df["date"] = pd.to_datetime(df["date"], errors="coerce")
                df = df.dropna(subset=["date"])
                df["rate_pct"] = pd.to_numeric(df["rate_pct"], errors="coerce")
                df = df.dropna(subset=["rate_pct"])
                df["date"] = df["date"].dt.date
                df = df.sort_values("date")
                if not quiet:
                    print(f"   ✅ Got {len(df)} rate observations from FRED API")
                return df
        except Exception as exc:
            if not quiet:
                print(f"   ⚠  FRED API fetch failed: {exc} — trying public CSV …")

    # ── Fallback: public fredgraph.csv (no key required) ─────────
    if not quiet:
        print(f"   Fetching public CSV: {FRED_PUBLIC_URL}")
    try:
        resp = requests.get(FRED_PUBLIC_URL, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        df = pd.read_csv(StringIO(resp.text))
        # Normalise: strip whitespace, remove BOM, lowercase
        df.columns = [c.strip().lower().lstrip("\ufeff") for c in df.columns]
        # Public CSV returns: date, mortgage30us
        col_map = {}
        for c in df.columns:
            if c in ("date",):
                pass  # already correct
            elif "mortgage" in c or c == "value":
                col_map[c] = "rate_pct"
        if col_map:
            df = df.rename(columns=col_map)

        if "date" not in df.columns:
            print(f"   ⚠  FRED CSV: unexpected columns: {list(df.columns)}")
            return None

        df["date"] = pd.to_datetime(df["date"], errors="coerce")
        df = df.dropna(subset=["date"])
        df["rate_pct"] = pd.to_numeric(df["rate_pct"], errors="coerce")
        df = df.dropna(subset=["rate_pct"])
        df["date"] = df["date"].dt.date
        df = df.sort_values("date")
        if not quiet:
            print(f"   ✅ Got {len(df)} rate observations from public CSV")
        return df

    except requests.exceptions.RequestException as exc:
        print(f"   ⚠  FRED public CSV fetch failed: {exc}")
        return None


def load_cached_fred() -> pd.DataFrame | None:
    """Load previously cached rates from fred_rates.json."""
    if not FRED_JSON_PATH.exists():
        return None
    try:
        with open(FRED_JSON_PATH, encoding="utf-8") as f:
            data = json.load(f)
        records = data.get("history", [])
        if not records:
            return None
        df = pd.DataFrame(records)
        df["date"] = pd.to_datetime(df["date"]).dt.date
        df["rate_pct"] = pd.to_numeric(df["rate_pct"], errors="coerce")
        df = df.dropna()
        return df.sort_values("date")
    except Exception as exc:
        print(f"   ⚠  Could not load cached FRED data: {exc}")
        return None


def upsert_rates(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> int:
    """Insert new rate rows into DuckDB, skip existing dates."""
    con.register("_fred_staging", df)
    con.execute("""
        INSERT INTO mortgage_rates (date, rate_pct)
        SELECT CAST(s.date AS DATE), s.rate_pct
        FROM _fred_staging s
        WHERE NOT EXISTS (
            SELECT 1 FROM mortgage_rates m
            WHERE m.date = CAST(s.date AS DATE)
        )
    """)
    con.unregister("_fred_staging")

    count = con.execute("SELECT COUNT(*) FROM mortgage_rates").fetchone()[0]
    return count


def compute_trend(df: pd.DataFrame, window_days: int = TREND_WINDOW_DAYS) -> str:
    """Return 'rising', 'falling', or 'stable' based on recent rate movement."""
    if df is None or df.empty or len(df) < 4:
        return "unknown"

    cutoff = df["date"].max() - timedelta(days=window_days)
    recent = df[df["date"] >= cutoff].copy()
    if len(recent) < 4:
        recent = df.tail(8).copy()

    if len(recent) < 2:
        return "unknown"

    first_rate = recent.iloc[0]["rate_pct"]
    last_rate = recent.iloc[-1]["rate_pct"]
    delta = last_rate - first_rate

    if delta > 0.25:
        return "rising"
    elif delta < -0.25:
        return "falling"
    else:
        return "stable"


def save_json(df: pd.DataFrame) -> None:
    """Cache the full rate history as fred_rates.json."""
    os.makedirs(FRED_JSON_PATH.parent, exist_ok=True)
    latest = df.iloc[-1]
    history = [
        {"date": str(row["date"]), "rate_pct": round(float(row["rate_pct"]), 3)}
        for _, row in df.iterrows()
    ]
    payload = {
        "fetched_at": datetime.utcnow().isoformat() + "Z",
        "latest_date": str(latest["date"]),
        "latest_rate": round(float(latest["rate_pct"]), 3),
        "trend_90d": compute_trend(df),
        "history": history,
    }
    with open(FRED_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


def ingest_fred(skip: bool = False, quiet: bool = False) -> dict:
    os.makedirs(BASE_DIR / "data", exist_ok=True)
    con = duckdb.connect(str(DB_PATH))
    create_table(con)

    df = None

    if not skip:
        df = fetch_fred_csv(quiet=quiet)

    if df is None:
        if not quiet:
            print("   Falling back to cached fred_rates.json …")
        df = load_cached_fred()

    if df is None:
        # Use a placeholder rate so the pipeline doesn't crash
        today = datetime.today().date()
        df = pd.DataFrame([{"date": today, "rate_pct": 7.00}])
        print("   ⚠  No FRED data available — using placeholder rate 7.00%")

    total_rows = upsert_rates(con, df)
    save_json(df)

    latest_rate = float(df.iloc[-1]["rate_pct"])
    latest_date = str(df.iloc[-1]["date"])
    trend = compute_trend(df)

    trend_arrow = {"rising": "↑", "falling": "↓", "stable": "→"}.get(trend, "?")

    con.close()

    print(f"\n✅ FRED ingestion complete")
    print(f"   Latest rate: {latest_rate:.2f}% as of {latest_date}")
    print(f"   90-day trend: {trend_arrow} {trend.upper()}")
    print(f"   Total rate rows in DB: {total_rows}")

    return {
        "latest_rate": latest_rate,
        "latest_date": latest_date,
        "trend": trend,
        "total_rows": total_rows,
    }


if __name__ == "__main__":
    skip = "--skip-fred" in sys.argv
    quiet = "--quiet" in sys.argv
    ingest_fred(skip=skip, quiet=quiet)
