"""
ingest_redfin.py — Step 1
Scan data/redfin_raw/ for all CSV/TSV files, normalize columns,
and load into DuckDB table: redfin_market_data (idempotent, dedup-safe).
"""

import sys
import os
from pathlib import Path

import pandas as pd
import duckdb

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "real_estate.db"
REDFIN_RAW_DIR = BASE_DIR / "data" / "redfin_raw"

TARGET_ZIPS = {"92562", "92563", "92590", "92591", "92592",
               "92584", "92585", "92586", "92595"}
TARGET_ZIPS_LIST = ["92562", "92563", "92590", "92591", "92592",
                    "92584", "92585", "92586", "92595"]

# County-level ingestion: Redfin county_market_tracker
COUNTY_TARGET    = "riverside"   # case-insensitive match in REGION column
COUNTY_STATE     = "CA"
# property_type_id -1 = "All Residential" (avoids double-counting by type)
COUNTY_PROP_TYPE_ID = -1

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

# Maps possible Redfin column names → our standard names
COLUMN_ALIASES = {
    # ZIP-level files
    "region":                          "zip_code",
    "region_name":                     "zip_code",
    "zipcode":                         "zip_code",
    "zip":                             "zip_code",
    "zip_code":                        "zip_code",
    "period_end":                      "period_end",
    "period end":                      "period_end",
    "median_sale_price":               "median_sale_price",
    "median sale price":               "median_sale_price",
    "median_list_price":               "median_sale_price",
    "median_days_on_market":           "median_dom",
    "median days on market":           "median_dom",
    "median_dom":                      "median_dom",
    "sale_to_list_ratio":              "sale_to_list_ratio",
    "sale_to_list":                    "sale_to_list_ratio",
    "avg_sale_to_list":                "sale_to_list_ratio",
    "homes_sold":                      "homes_sold",
    "homes sold":                      "homes_sold",
    "percent_homes_with_price_drops":  "price_drops_pct",
    "pct_homes_price_drop":            "price_drops_pct",
    "price_drops_pct":                 "price_drops_pct",
    "price_drops":                     "price_drops_pct",  # county file uses PRICE_DROPS
    "inventory":                       "inventory",
    "active_listings":                 "inventory",
    "new_listings":                    "new_listings",
    "new listings":                    "new_listings",
}

REQUIRED_COLS = {"zip_code", "period_end"}
DATA_COLS = [
    "median_sale_price", "median_dom", "sale_to_list_ratio",
    "homes_sold", "price_drops_pct", "inventory", "new_listings",
]


def create_table(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS redfin_market_data (
            zip_code          VARCHAR NOT NULL,
            period_end        DATE    NOT NULL,
            median_sale_price DOUBLE,
            median_dom        DOUBLE,
            sale_to_list_ratio DOUBLE,
            homes_sold        DOUBLE,
            price_drops_pct   DOUBLE,
            inventory         DOUBLE,
            new_listings      DOUBLE,
            PRIMARY KEY (zip_code, period_end)
        )
    """)


def normalize_dataframe(df: pd.DataFrame, filename: str) -> pd.DataFrame | None:
    """Lowercase column names and apply COLUMN_ALIASES mapping."""
    df.columns = [c.lower().strip().replace(" ", "_") for c in df.columns]

    rename_map = {}
    for col in df.columns:
        if col in COLUMN_ALIASES:
            target = COLUMN_ALIASES[col]
            if col != target:
                rename_map[col] = target

    df = df.rename(columns=rename_map)

    # Verify required columns are present
    missing = REQUIRED_COLS - set(df.columns)
    if missing:
        print(f"   ⚠  Skipping {filename} — missing columns: {missing}")
        return None

    return df


def clean_dataframe(df: pd.DataFrame) -> pd.DataFrame:
    """Extract zip codes, filter to targets, coerce numeric types."""
    # Extract 5-digit zip from strings like "Zip Code: 92562" or "92562"
    df["zip_code"] = (
        df["zip_code"]
        .astype(str)
        .str.extract(r"(\d{5})", expand=False)
    )

    df = df[df["zip_code"].isin(TARGET_ZIPS)].copy()
    if df.empty:
        return df

    # Parse date
    df["period_end"] = pd.to_datetime(df["period_end"], errors="coerce")
    df = df.dropna(subset=["period_end"])
    df["period_end"] = df["period_end"].dt.date

    # Add any missing data columns as NaN
    for col in DATA_COLS:
        if col not in df.columns:
            df[col] = float("nan")

    # Clean and coerce numeric columns
    for col in DATA_COLS:
        if df[col].dtype == object:
            df[col] = (
                df[col]
                .astype(str)
                .str.replace(r"[$%,\s]", "", regex=True)
                .replace("nan", float("nan"))
            )
        df[col] = pd.to_numeric(df[col], errors="coerce")

    # Normalize sale_to_list_ratio: Redfin sometimes stores as 99.5 instead of 0.995
    if "sale_to_list_ratio" in df.columns:
        mask = df["sale_to_list_ratio"] > 2
        df.loc[mask, "sale_to_list_ratio"] = df.loc[mask, "sale_to_list_ratio"] / 100

    return df


def read_csv_flexible(filepath: Path) -> pd.DataFrame:
    """Try TSV first (Redfin default), fall back to CSV."""
    try:
        df = pd.read_csv(filepath, sep="\t", encoding="utf-8", low_memory=False)
        if df.shape[1] >= 5:
            return df
    except Exception:
        pass

    try:
        df = pd.read_csv(filepath, sep=",", encoding="utf-8", low_memory=False)
        return df
    except Exception:
        pass

    # Last resort: latin-1 encoding
    return pd.read_csv(filepath, sep="\t", encoding="latin-1", low_memory=False)


def upsert_dataframe(con: duckdb.DuckDBPyConnection, df: pd.DataFrame) -> int:
    """Insert rows not already in the table; return count of new rows inserted."""
    if df.empty:
        return 0

    keep_cols = ["zip_code", "period_end"] + DATA_COLS
    df = df[[c for c in keep_cols if c in df.columns]].copy()

    # Fill missing data cols
    for col in DATA_COLS:
        if col not in df.columns:
            df[col] = float("nan")

    # Register as a temp view and insert with WHERE NOT EXISTS
    con.register("_ingest_staging", df)
    result = con.execute("""
        INSERT INTO redfin_market_data
            (zip_code, period_end, median_sale_price, median_dom, sale_to_list_ratio,
             homes_sold, price_drops_pct, inventory, new_listings)
        SELECT
            s.zip_code,
            CAST(s.period_end AS DATE),
            s.median_sale_price,
            s.median_dom,
            s.sale_to_list_ratio,
            s.homes_sold,
            s.price_drops_pct,
            s.inventory,
            s.new_listings
        FROM _ingest_staging s
        WHERE NOT EXISTS (
            SELECT 1 FROM redfin_market_data r
            WHERE r.zip_code = s.zip_code
              AND r.period_end = CAST(s.period_end AS DATE)
        )
    """)
    con.unregister("_ingest_staging")

    return result.fetchone()[0] if result else 0


def is_county_file(df: pd.DataFrame) -> bool:
    """Return True if this DataFrame came from Redfin's county_market_tracker."""
    cols = {c.lower().strip() for c in df.columns}
    return "region_type" in cols or "region_type_id" in cols


def process_county_file(raw_df: pd.DataFrame, filename: str, quiet: bool = False) -> pd.DataFrame | None:
    """
    Handle Redfin county_market_tracker files.

    Filters to:  Riverside County, CA  ·  All Residential (property_type_id = -1)
    Fans out each county row → one row per target ZIP (so market_metrics can use it).
    Properly converts column formats:
      - PRICE_DROPS is a fraction (0.14) → multiply × 100 to store as pct (14.0)
      - AVG_SALE_TO_LIST is already decimal (0.997)
      - MEDIAN_DOM is already numeric
    """
    # Normalise column names
    raw_df.columns = [c.strip('"').lower().strip() for c in raw_df.columns]

    # Check for required county columns
    if "region" not in raw_df.columns or "period_end" not in raw_df.columns:
        if not quiet:
            print(f"   ⚠  {filename}: county file missing required columns — skipping")
        return None

    # Filter: Riverside County, CA, All Residential
    mask = (
        raw_df["region"].str.lower().str.contains(COUNTY_TARGET, na=False)
        & (raw_df.get("state_code", pd.Series(["CA"] * len(raw_df))) == COUNTY_STATE)
    )
    if "property_type_id" in raw_df.columns:
        mask &= raw_df["property_type_id"].astype(str) == str(COUNTY_PROP_TYPE_ID)

    county_df = raw_df[mask].copy()

    if county_df.empty:
        if not quiet:
            print(f"   ⚠  {filename}: no Riverside County / All Residential rows found")
        return None

    if not quiet:
        print(f"      Found {len(county_df)} Riverside County rows → fanning out to {len(TARGET_ZIPS_LIST)} ZIPs")

    # Parse period_end
    county_df["period_end"] = pd.to_datetime(county_df["period_end"], errors="coerce")
    county_df = county_df.dropna(subset=["period_end"])
    county_df["period_end"] = county_df["period_end"].dt.date

    # County-specific column mapping (avoids duplicates from generic COLUMN_ALIASES)
    # The county file has BOTH median_sale_price AND median_list_price — keep sale price only
    COUNTY_COL_MAP = {
        "avg_sale_to_list": "sale_to_list_ratio",
        "price_drops":      "price_drops_pct",
    }
    # Only rename if the TARGET doesn't already exist (prevents duplicate columns)
    safe_rename = {}
    for src, dst in COUNTY_COL_MAP.items():
        if src in county_df.columns and dst not in county_df.columns:
            safe_rename[src] = dst
    county_df = county_df.rename(columns=safe_rename)

    # Ensure all data columns exist
    for col in DATA_COLS:
        if col not in county_df.columns:
            county_df[col] = float("nan")

    # Convert numeric
    for col in DATA_COLS:
        if county_df[col].dtype == object:
            county_df[col] = (
                county_df[col].astype(str)
                .str.replace(r"[$%,\s\"']", "", regex=True)
                .replace({"nan": float("nan"), "na": float("nan"), ".": float("nan"), "": float("nan")})
            )
        county_df[col] = pd.to_numeric(county_df[col], errors="coerce")

    # PRICE_DROPS in county file is a fraction (0.14 = 14%) — convert to percent
    if "price_drops_pct" in county_df.columns:
        mask_small = county_df["price_drops_pct"] <= 1.0
        county_df.loc[mask_small, "price_drops_pct"] = (
            county_df.loc[mask_small, "price_drops_pct"] * 100
        )

    # AVG_SALE_TO_LIST: already decimal (0.997); normalize >2 values just in case
    if "sale_to_list_ratio" in county_df.columns:
        mask_big = county_df["sale_to_list_ratio"] > 2
        county_df.loc[mask_big, "sale_to_list_ratio"] = (
            county_df.loc[mask_big, "sale_to_list_ratio"] / 100
        )

    # Keep only needed columns
    keep_cols = ["period_end"] + DATA_COLS
    county_df = county_df[[c for c in keep_cols if c in county_df.columns]].copy()

    # Fan out: each county row → one row per target ZIP
    frames = []
    for zip_code in TARGET_ZIPS_LIST:
        z_df = county_df.copy()
        z_df["zip_code"] = zip_code
        frames.append(z_df)

    out_df = pd.concat(frames, ignore_index=True)
    return out_df


def ingest_redfin(quiet: bool = False) -> dict:
    os.makedirs(REDFIN_RAW_DIR, exist_ok=True)

    csv_files = (
        list(REDFIN_RAW_DIR.glob("*.csv"))
        + list(REDFIN_RAW_DIR.glob("*.tsv"))
        + list(REDFIN_RAW_DIR.glob("*.txt"))
        + list(REDFIN_RAW_DIR.glob("*.tsv*"))   # handles .tsv000, .tsv001, etc.
    )
    # Deduplicate (glob patterns can overlap)
    seen = set()
    csv_files = [f for f in csv_files if not (f in seen or seen.add(f))]

    if not csv_files:
        print("⚠  No CSV/TSV files found in data/redfin_raw/")
        print("   Download Redfin Zip Code market data from:")
        print("   https://www.redfin.com/news/data-center/")
        print("   Place the downloaded file(s) in: data/redfin_raw/")
        return {"rows_loaded": 0, "zip_counts": {}}

    con = duckdb.connect(str(DB_PATH))
    create_table(con)

    total_inserted = 0
    zip_counts: dict[str, int] = {}

    for csv_file in sorted(csv_files):
        if not quiet:
            print(f"   Processing: {csv_file.name}")
        try:
            raw_df = read_csv_flexible(csv_file)

            # ── Route: county-level vs ZIP-level file ─────────────────
            if is_county_file(raw_df):
                if not quiet:
                    print(f"      Detected county-level file — filtering Riverside County, CA")
                clean_df = process_county_file(raw_df, csv_file.name, quiet=quiet)
                if clean_df is None or clean_df.empty:
                    continue
            else:
                norm_df = normalize_dataframe(raw_df, csv_file.name)
                if norm_df is None:
                    continue
                clean_df = clean_dataframe(norm_df)
                if clean_df.empty:
                    if not quiet:
                        print(f"      No rows for target ZIPs in {csv_file.name}")
                    continue

            n_inserted = upsert_dataframe(con, clean_df)
            total_inserted += n_inserted

            # Tally per-zip counts
            for z in clean_df["zip_code"].dropna().unique():
                zip_counts[z] = zip_counts.get(z, 0) + len(
                    clean_df[clean_df["zip_code"] == z]
                )

            if not quiet:
                print(f"      → {n_inserted} new rows inserted")

        except Exception as exc:
            print(f"   ❌ Error processing {csv_file.name}: {exc}")

    # Print final per-zip summary from DB
    summary = con.execute("""
        SELECT zip_code, COUNT(*) as cnt
        FROM redfin_market_data
        GROUP BY zip_code
        ORDER BY zip_code
    """).fetchdf()

    con.close()

    print("\n✅ Redfin ingestion complete")
    print(f"   New rows inserted this run: {total_inserted}")
    print("   Total rows in DB by ZIP:")
    for _, row in summary.iterrows():
        name = ZIP_NAMES.get(row["zip_code"], "Unknown")
        print(f"     {row['zip_code']} ({name}): {int(row['cnt'])} rows")

    return {"rows_loaded": total_inserted, "zip_counts": summary.set_index("zip_code")["cnt"].to_dict()}


if __name__ == "__main__":
    quiet = "--quiet" in sys.argv
    ingest_redfin(quiet=quiet)
