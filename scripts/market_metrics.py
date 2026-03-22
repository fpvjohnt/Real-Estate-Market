"""
market_metrics.py — Step 3
Compute derived market metrics and conviction scores per ZIP code.
Reads from DuckDB redfin_market_data + mortgage_rates.
Writes to DuckDB market_signals and output/re_signals.json.
"""

import sys
import json
import os
import math
from datetime import datetime
from pathlib import Path

# Force UTF-8 stdout on Windows (handles emoji in print statements)
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

import pandas as pd
import duckdb

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "real_estate.db"
SIGNALS_JSON = BASE_DIR / "output" / "re_signals.json"

TARGET_ZIPS = ["92562", "92563", "92590", "92591", "92592",
               "92584", "92585", "92586", "92595"]

# ── Budget filter ─────────────────────────────────────────────────────────────
BUDGET_CAP = 450_000   # John's max purchase price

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

# Signal thresholds
SIGNAL_THRESHOLDS = {
    "STRONG BUY WINDOW": 75,
    "BUY WINDOW":        60,
    "NEUTRAL":           45,
    "WATCH":             30,
    "COOLING":           15,
    "STRONG COOLING":    0,
}

# Size badge based on conviction
SIZE_BADGE_THRESHOLDS = {
    "Strong Add": 75,
    "Add":        60,
    "Hold":       45,
    "Review":     30,
    "Reduce":     0,
}


def create_table(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS market_signals (
            zip_code              VARCHAR NOT NULL,
            computed_at           TIMESTAMP NOT NULL,
            latest_period         DATE,
            median_sale_price     DOUBLE,
            median_dom            DOUBLE,
            sale_to_list_ratio    DOUBLE,
            inventory             DOUBLE,
            price_drops_pct       DOUBLE,
            homes_sold            DOUBLE,
            new_listings          DOUBLE,
            price_momentum_4w     DOUBLE,
            dom_trend             VARCHAR,
            inventory_pressure    VARCHAR,
            price_cut_acceleration DOUBLE,
            sale_to_list_signal   VARCHAR,
            affordability_index   DOUBLE,
            conviction_score      DOUBLE,
            market_signal         VARCHAR,
            size_badge            VARCHAR,
            mortgage_rate         DOUBLE,
            PRIMARY KEY (zip_code, computed_at)
        )
    """)


def get_mortgage_rate(con: duckdb.DuckDBPyConnection) -> float:
    """Fetch the most recent mortgage rate from DB."""
    try:
        result = con.execute("""
            SELECT rate_pct FROM mortgage_rates
            ORDER BY date DESC LIMIT 1
        """).fetchone()
        return float(result[0]) if result else 7.0
    except Exception:
        return 7.0


def monthly_payment(principal: float, annual_rate_pct: float, years: int = 30) -> float:
    """Compute monthly mortgage payment."""
    if annual_rate_pct <= 0 or principal <= 0:
        return float("nan")
    r = annual_rate_pct / 100 / 12
    n = years * 12
    if r == 0:
        return principal / n
    return principal * r * (1 + r) ** n / ((1 + r) ** n - 1)


def compute_affordability_index(median_price: float, rate_pct: float) -> float:
    """
    Affordability index: ratio of a baseline payment to current payment.
    Higher = more affordable. Baseline: $500k at 6.5%.
    """
    if math.isnan(median_price) or median_price <= 0:
        return float("nan")
    loan = median_price * 0.80  # 20% down
    payment = monthly_payment(loan, rate_pct)
    if math.isnan(payment) or payment <= 0:
        return float("nan")
    baseline_payment = monthly_payment(400_000 * 0.80, 6.5)
    return round(baseline_payment / payment * 100, 2)


def compute_price_momentum(df_zip: pd.DataFrame) -> float:
    """% change in median price over last 4 data points (~4 weeks)."""
    prices = df_zip.sort_values("period_end")["median_sale_price"].dropna()
    if len(prices) < 2:
        return 0.0
    recent = prices.iloc[-1]
    older = prices.iloc[-min(4, len(prices))]
    if older == 0:
        return 0.0
    return round((recent - older) / older * 100, 4)


def compute_dom_trend(df_zip: pd.DataFrame) -> str:
    """Direction of days-on-market over last 4 data points."""
    doms = df_zip.sort_values("period_end")["median_dom"].dropna()
    if len(doms) < 2:
        return "stable"
    recent = doms.tail(4)
    if len(recent) < 2:
        return "stable"
    delta = recent.iloc[-1] - recent.iloc[0]
    if delta < -1:
        return "tightening"
    elif delta > 1:
        return "expanding"
    else:
        return "stable"


def compute_inventory_pressure(df_zip: pd.DataFrame) -> str:
    """Inventory vs 6-month average: low / medium / high."""
    inv = df_zip.sort_values("period_end")["inventory"].dropna()
    if len(inv) < 2:
        return "medium"
    six_month = inv.tail(26)  # ~26 weeks = 6 months
    avg = six_month.mean()
    current = inv.iloc[-1]
    if avg == 0:
        return "medium"
    ratio = current / avg
    if ratio < 0.80:
        return "low"
    elif ratio > 1.20:
        return "high"
    else:
        return "medium"


def compute_price_cut_acceleration(df_zip: pd.DataFrame) -> float:
    """Rate of change in price_drops_pct over last 2 data points."""
    cuts = df_zip.sort_values("period_end")["price_drops_pct"].dropna()
    if len(cuts) < 2:
        return 0.0
    return round(float(cuts.iloc[-1] - cuts.iloc[-2]), 4)


def compute_sale_to_list_signal(current_stl: float) -> str:
    """Interpret sale-to-list ratio."""
    if math.isnan(current_stl):
        return "neutral"
    if current_stl >= 1.00:
        return "hot"
    elif current_stl >= 0.97:
        return "warm"
    else:
        return "soft"


def score_metric(value: float, low_bad: float, low_good: float,
                 high_good: float, high_bad: float, invert: bool = False) -> float:
    """
    Map a metric value to a 0–100 score.
    Between low_bad and low_good: ramp up from 0 to 50.
    Between low_good and high_good: plateau at 100.
    Between high_good and high_bad: ramp down from 100 to 0.
    invert=True flips good/bad direction.
    """
    if invert:
        value = low_bad + high_bad - value
        low_bad, low_good, high_good, high_bad = (
            low_bad, low_bad + (high_bad - high_good),
            low_bad + (high_bad - low_good),
            high_bad,
        )

    if value <= low_bad:
        return 0.0
    if value <= low_good:
        return 50.0 * (value - low_bad) / max(low_good - low_bad, 1e-9)
    if value <= high_good:
        return 100.0
    if value <= high_bad:
        return 100.0 - 50.0 * (value - high_good) / max(high_bad - high_good, 1e-9)
    return 50.0


def compute_conviction(
    price_momentum: float,
    dom_trend: str,
    inventory_pressure: str,
    price_cut_accel: float,
    stl_signal: str,
    affordability: float,
) -> float:
    """
    Weighted conviction score 0–100.
    Higher = more bullish (better entry opportunity for buyers).
    """
    scores = {}

    # 1. Price momentum: moderate positive = best entry (not runaway)
    # -5% to +2% is sweet spot; >5% reduces affordability
    scores["momentum"] = score_metric(price_momentum, -15, -2, 3, 10)

    # 2. DOM trend: tightening market = bullish signal
    scores["dom"] = {"tightening": 80, "stable": 55, "expanding": 25}.get(dom_trend, 50)

    # 3. Inventory pressure: low inventory = bullish for market direction
    scores["inventory"] = {"low": 80, "medium": 55, "high": 30}.get(inventory_pressure, 50)

    # 4. Price cut acceleration: falling cuts = bullish (market firming up)
    # Negative accel (cuts decreasing) = good
    scores["cut_accel"] = score_metric(-price_cut_accel, -10, -1, 1, 10)

    # 5. Sale-to-list: hot = bullish
    scores["stl"] = {"hot": 85, "warm": 60, "soft": 25, "neutral": 50}.get(stl_signal, 50)

    # 6. Affordability: higher = better
    if math.isnan(affordability):
        scores["afford"] = 50
    else:
        scores["afford"] = min(100, max(0, affordability))

    # Weights
    weights = {
        "momentum":  0.20,
        "dom":       0.20,
        "inventory": 0.15,
        "cut_accel": 0.15,
        "stl":       0.20,
        "afford":    0.10,
    }

    conviction = sum(scores[k] * weights[k] for k in weights)
    return round(conviction, 2)


def signal_from_conviction(conviction: float) -> str:
    """Map conviction score to market signal label."""
    if conviction >= 75:
        return "STRONG BUY WINDOW"
    elif conviction >= 60:
        return "BUY WINDOW"
    elif conviction >= 45:
        return "NEUTRAL"
    elif conviction >= 30:
        return "WATCH"
    elif conviction >= 15:
        return "COOLING"
    else:
        return "STRONG COOLING"


def size_badge_from_conviction(conviction: float) -> str:
    if conviction >= 75:
        return "Strong Add"
    elif conviction >= 60:
        return "Add"
    elif conviction >= 45:
        return "Hold"
    elif conviction >= 30:
        return "Review"
    else:
        return "Reduce"


def compute_metrics(quiet: bool = False) -> dict:
    os.makedirs(SIGNALS_JSON.parent, exist_ok=True)
    con = duckdb.connect(str(DB_PATH))
    create_table(con)

    # Check if redfin data exists
    count = con.execute("SELECT COUNT(*) FROM redfin_market_data").fetchone()[0]
    if count == 0:
        print("⚠  No Redfin data in database. Run ingest_redfin.py first.")
        con.close()
        return {}

    mortgage_rate = get_mortgage_rate(con)
    now = datetime.utcnow()
    signals = {}

    for zip_code in TARGET_ZIPS:
        df_zip = con.execute("""
            SELECT *
            FROM redfin_market_data
            WHERE zip_code = ?
            ORDER BY period_end ASC
        """, [zip_code]).fetchdf()

        if df_zip.empty:
            if not quiet:
                print(f"   ⚠  No data for ZIP {zip_code} — skipping")
            continue

        latest = df_zip.iloc[-1]
        latest_period = str(latest["period_end"])

        # Raw latest values
        med_price = float(latest["median_sale_price"]) if pd.notna(latest["median_sale_price"]) else float("nan")
        med_dom = float(latest["median_dom"]) if pd.notna(latest["median_dom"]) else float("nan")
        stl = float(latest["sale_to_list_ratio"]) if pd.notna(latest["sale_to_list_ratio"]) else float("nan")
        inventory = float(latest["inventory"]) if pd.notna(latest["inventory"]) else float("nan")
        price_cuts = float(latest["price_drops_pct"]) if pd.notna(latest["price_drops_pct"]) else float("nan")
        homes_sold = float(latest["homes_sold"]) if pd.notna(latest["homes_sold"]) else float("nan")
        new_listings = float(latest["new_listings"]) if pd.notna(latest["new_listings"]) else float("nan")

        # Derived metrics
        price_momentum = compute_price_momentum(df_zip)
        dom_trend = compute_dom_trend(df_zip)
        inv_pressure = compute_inventory_pressure(df_zip)
        cut_accel = compute_price_cut_acceleration(df_zip)
        stl_signal = compute_sale_to_list_signal(stl)
        affordability = compute_affordability_index(med_price, mortgage_rate)

        conviction = compute_conviction(
            price_momentum, dom_trend, inv_pressure, cut_accel, stl_signal, affordability
        )
        signal = signal_from_conviction(conviction)
        badge = size_badge_from_conviction(conviction)

        # Upsert into market_signals
        con.execute("""
            INSERT INTO market_signals VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (zip_code, computed_at) DO UPDATE SET
                latest_period = excluded.latest_period,
                conviction_score = excluded.conviction_score,
                market_signal = excluded.market_signal
        """, [
            zip_code, now, latest_period,
            med_price, med_dom, stl, inventory, price_cuts, homes_sold, new_listings,
            price_momentum, dom_trend, inv_pressure, cut_accel, stl_signal,
            affordability, conviction, signal, badge, mortgage_rate,
        ])

        # ── Budget listings: Condos + Manufactured Homes ≤ $450K only ──
        # Strictly filtered to the two property types John is targeting.
        BUDGET_HOME_TYPE_LABELS = {
            "SINGLE_FAMILY":    "Single Family",
            "CONDO":            "Condo",
            "TOWNHOUSE":        "Townhouse",
            "MANUFACTURED":     "Manufactured",
            "MULTI_FAMILY":     "Multi-Family",
            "APARTMENT":        "Apartment",
            "LOT":              "Lot/Land",
        }
        # Zillow returns various spellings — catch all condo/manufactured variants
        BUDGET_TYPE_FILTER = (
            "UPPER(COALESCE(l.home_type,'')) LIKE '%CONDO%' "
            "OR UPPER(COALESCE(l.home_type,'')) LIKE '%MANUFACTURED%'"
        )
        try:
            budget_rows = con.execute(f"""
                SELECT l.address, l.price, l.bedrooms, l.bathrooms,
                       l.living_area_sqft, l.home_type, l.days_on_zillow, l.zpid
                FROM zillow_listings l
                INNER JOIN (
                    SELECT zpid, MAX(fetched_date) AS latest_date
                    FROM zillow_listings
                    WHERE zip_code = ?
                    GROUP BY zpid
                ) latest ON l.zpid = latest.zpid AND l.fetched_date = latest.latest_date
                WHERE l.zip_code = ?
                  AND l.price > 0
                  AND l.price <= ?
                  AND LOWER(COALESCE(l.listing_status, '')) NOT LIKE '%sold%'
                  AND ({BUDGET_TYPE_FILTER})
                ORDER BY l.price ASC
            """, [zip_code, zip_code, BUDGET_CAP]).fetchdf()
            budget_count = len(budget_rows)
            budget_listings = []
            type_counts: dict[str, int] = {}
            for _, r in budget_rows.iterrows():
                raw_type = str(r["home_type"]) if pd.notna(r["home_type"]) else "OTHER"
                friendly_type = BUDGET_HOME_TYPE_LABELS.get(raw_type.upper(), raw_type.replace("_", " ").title())
                type_counts[friendly_type] = type_counts.get(friendly_type, 0) + 1
                budget_listings.append({
                    "address":    str(r["address"]),
                    "price":      int(r["price"]),
                    "beds":       int(r["bedrooms"]) if pd.notna(r["bedrooms"]) else None,
                    "baths":      float(r["bathrooms"]) if pd.notna(r["bathrooms"]) else None,
                    "sqft":       int(r["living_area_sqft"]) if pd.notna(r["living_area_sqft"]) else None,
                    "home_type":  friendly_type,
                    "home_type_raw": raw_type,
                    "dom":        int(r["days_on_zillow"]) if pd.notna(r["days_on_zillow"]) else None,
                    "zpid":       str(r["zpid"]) if pd.notna(r["zpid"]) else None,
                })
        except Exception as _budget_err:
            if not quiet:
                print(f"   ⚠  Budget query error for {zip_code}: {_budget_err}")
            budget_count = 0
            budget_listings = []
            type_counts = {}

        signals[zip_code] = {
            "zip_code": zip_code,
            "area_name": ZIP_NAMES.get(zip_code, "Unknown"),
            "latest_period": latest_period,
            "computed_at": now.isoformat() + "Z",
            "metrics": {
                "median_sale_price": round(med_price, 0) if not math.isnan(med_price) else None,
                "median_dom": round(med_dom, 1) if not math.isnan(med_dom) else None,
                "sale_to_list_ratio": round(stl, 4) if not math.isnan(stl) else None,
                "inventory": round(inventory, 0) if not math.isnan(inventory) else None,
                "price_drops_pct": round(price_cuts, 2) if not math.isnan(price_cuts) else None,
                "homes_sold": round(homes_sold, 0) if not math.isnan(homes_sold) else None,
                "new_listings": round(new_listings, 0) if not math.isnan(new_listings) else None,
            },
            "derived": {
                "price_momentum_4w_pct": price_momentum,
                "dom_trend": dom_trend,
                "inventory_pressure": inv_pressure,
                "price_cut_acceleration": cut_accel,
                "sale_to_list_signal": stl_signal,
                "affordability_index": round(affordability, 2) if not math.isnan(affordability) else None,
            },
            "conviction_score": conviction,
            "market_signal": signal,
            "size_badge": badge,
            "mortgage_rate": mortgage_rate,
            "ai_commentary": None,
            "forecast": None,
            "budget_cap": BUDGET_CAP,
            "budget_listings_count": budget_count,
            "budget_listings": budget_listings,
            "budget_by_type": type_counts,
        }

        if not quiet:
            print(f"   {zip_code} ({ZIP_NAMES.get(zip_code)}): {signal} | conviction={conviction}")

    con.close()

    # Load existing signals.json to preserve forecasts and AI commentary
    existing = {}
    if SIGNALS_JSON.exists():
        try:
            with open(SIGNALS_JSON, encoding="utf-8") as f:
                existing = json.load(f)
        except Exception:
            pass

    # Merge: preserve forecast and ai_commentary from previous runs
    for zip_code, sig in signals.items():
        if zip_code in existing:
            if sig["forecast"] is None and existing[zip_code].get("forecast"):
                sig["forecast"] = existing[zip_code]["forecast"]
            if sig["ai_commentary"] is None and existing[zip_code].get("ai_commentary"):
                sig["ai_commentary"] = existing[zip_code]["ai_commentary"]

    output = {
        "generated_at": now.isoformat() + "Z",
        "mortgage_rate": mortgage_rate,
        "zips": signals,
        "market_summary": existing.get("market_summary", None),
    }

    with open(SIGNALS_JSON, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)

    print(f"\n✅ Market metrics computed for {len(signals)} ZIP codes")
    print(f"   Mortgage rate used: {mortgage_rate:.2f}%")
    print(f"   Signals saved to: {SIGNALS_JSON}")

    return signals


if __name__ == "__main__":
    quiet = "--quiet" in sys.argv
    compute_metrics(quiet=quiet)
