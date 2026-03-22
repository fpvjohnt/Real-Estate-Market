"""
market_alerts.py — Step 5
Read from market_signals + re_forecasts + mortgage_rates tables.
Generate threshold-based alerts and save to output/re_alerts.json.
"""

import sys
import json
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
ALERTS_JSON = BASE_DIR / "output" / "re_alerts.json"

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

# Budget filter
BUDGET_CAP = 450_000   # John's max purchase price

# Alert thresholds
PRICE_DROP_JUMP_THRESHOLD = 5.0        # % jump in price cuts over 2 weeks
INVENTORY_SURGE_THRESHOLD = 20.0       # % month-over-month inventory increase
DOM_THRESHOLD = 30                     # days on market crossing this level
RATE_THRESHOLD = 7.0                   # 30yr rate crossing this level (%)
FORECAST_MOVE_THRESHOLD = 5.0         # % forecast move in 90 days
STL_HOT_THRESHOLD = 1.00              # sale-to-list ratio threshold for hot market


def get_signals(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Fetch latest market signal per ZIP from market_signals."""
    try:
        df = con.execute("""
            SELECT DISTINCT ON (zip_code) *
            FROM market_signals
            ORDER BY zip_code, computed_at DESC
        """).fetchdf()
        return df
    except Exception:
        return pd.DataFrame()


def get_forecasts(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Fetch latest forecast per ZIP from re_forecasts."""
    try:
        df = con.execute("""
            SELECT DISTINCT ON (zip_code) *
            FROM re_forecasts
            ORDER BY zip_code, forecast_date DESC
        """).fetchdf()
        return df
    except Exception:
        return pd.DataFrame()


def get_latest_rate(con: duckdb.DuckDBPyConnection) -> float:
    """Get the most recent mortgage rate."""
    try:
        result = con.execute("""
            SELECT rate_pct FROM mortgage_rates
            ORDER BY date DESC LIMIT 1
        """).fetchone()
        return float(result[0]) if result else 7.0
    except Exception:
        return 7.0


def get_historical_signals(con: duckdb.DuckDBPyConnection, zip_code: str, n: int = 4) -> pd.DataFrame:
    """Get last N signal snapshots for trend analysis."""
    try:
        df = con.execute("""
            SELECT *
            FROM market_signals
            WHERE zip_code = ?
            ORDER BY computed_at DESC
            LIMIT ?
        """, [zip_code, n]).fetchdf()
        return df.sort_values("computed_at")
    except Exception:
        return pd.DataFrame()


def get_historical_redfin(con: duckdb.DuckDBPyConnection, zip_code: str, weeks: int = 8) -> pd.DataFrame:
    """Get recent Redfin data for trend checks."""
    try:
        df = con.execute("""
            SELECT *
            FROM redfin_market_data
            WHERE zip_code = ?
            ORDER BY period_end DESC
            LIMIT ?
        """, [zip_code, weeks]).fetchdf()
        return df.sort_values("period_end")
    except Exception:
        return pd.DataFrame()


def make_alert(
    priority: str,
    zip_code: str,
    alert_type: str,
    message: str,
) -> dict:
    return {
        "priority": priority,
        "zip_code": zip_code,
        "area_name": ZIP_NAMES.get(zip_code, "Unknown"),
        "alert_type": alert_type,
        "message": message,
        "triggered_at": datetime.utcnow().isoformat() + "Z",
    }


def check_price_drop_acceleration(
    con: duckdb.DuckDBPyConnection, zip_code: str, current_cuts: float
) -> dict | None:
    """🔴 HIGH — PRICE DROP ACCELERATION: price_cuts jumped >5% in 2 weeks."""
    if math.isnan(current_cuts):
        return None

    hist = get_historical_redfin(con, zip_code, weeks=4)
    if len(hist) < 2:
        return None

    older_cuts = hist.iloc[-2]["price_drops_pct"]
    if pd.isna(older_cuts):
        return None

    jump = current_cuts - float(older_cuts)
    if jump > PRICE_DROP_JUMP_THRESHOLD:
        return make_alert(
            "HIGH",
            zip_code,
            "PRICE DROP ACCELERATION",
            f"Price cuts jumped +{jump:.1f}% in 2 weeks (now {current_cuts:.1f}% of listings with cuts).",
        )
    return None


def check_inventory_surge(
    con: duckdb.DuckDBPyConnection, zip_code: str, current_inv: float
) -> dict | None:
    """🔴 HIGH — INVENTORY SURGE: active listings up >20% month-over-month."""
    if math.isnan(current_inv) or current_inv <= 0:
        return None

    hist = get_historical_redfin(con, zip_code, weeks=8)
    if len(hist) < 4:
        return None

    older_inv = hist.iloc[-4]["inventory"]
    if pd.isna(older_inv) or float(older_inv) <= 0:
        return None

    pct_change = (current_inv - float(older_inv)) / float(older_inv) * 100
    if pct_change > INVENTORY_SURGE_THRESHOLD:
        return make_alert(
            "HIGH",
            zip_code,
            "INVENTORY SURGE",
            f"Active inventory up {pct_change:.1f}% month-over-month ({int(float(older_inv))} → {int(current_inv)} listings).",
        )
    return None


def check_dom_expanding(zip_code: str, dom: float, dom_trend: str) -> dict | None:
    """🟡 MED — DOM EXPANDING: days on market crossing 30-day threshold."""
    if math.isnan(dom):
        return None
    if dom > DOM_THRESHOLD and dom_trend == "expanding":
        return make_alert(
            "MED",
            zip_code,
            "DOM EXPANDING",
            f"Days on market is {dom:.0f} days (>{DOM_THRESHOLD}) and trending higher — buyer demand softening.",
        )
    return None


def check_rate_impact(zip_code: str, rate: float) -> dict | None:
    """🟡 MED — RATE IMPACT: 30yr mortgage crossed 7% threshold."""
    if rate >= RATE_THRESHOLD:
        return make_alert(
            "MED",
            zip_code,
            "RATE IMPACT",
            f"30-year fixed rate is {rate:.2f}% (>={RATE_THRESHOLD:.1f}%) — affordability constraints limiting buyer pool.",
        )
    return None


def check_large_forecast_move(zip_code: str, pct_change_90d: float | None) -> dict | None:
    """🟡 MED — LARGE MOVE FORECAST: Prophet forecasts >5% move in 90 days."""
    if pct_change_90d is None or math.isnan(pct_change_90d):
        return None
    if abs(pct_change_90d) > FORECAST_MOVE_THRESHOLD:
        direction = "increase" if pct_change_90d > 0 else "decline"
        return make_alert(
            "MED",
            zip_code,
            "LARGE MOVE FORECAST",
            f"Prophet model forecasts a {abs(pct_change_90d):.1f}% price {direction} over the next 90 days.",
        )
    return None


def check_buy_window(
    zip_code: str,
    inv_pressure: str,
    dom_trend: str,
    dom: float,
    cut_accel: float,
) -> dict | None:
    """🟢 LOW — BUY WINDOW OPENING: inventory high + DOM long + price cuts peaking."""
    conditions_met = 0
    if inv_pressure == "high":
        conditions_met += 1
    if dom_trend == "expanding" or (not math.isnan(dom) and dom > 25):
        conditions_met += 1
    if not math.isnan(cut_accel) and cut_accel <= 0:
        conditions_met += 1

    if conditions_met >= 2:
        return make_alert(
            "LOW",
            zip_code,
            "BUY WINDOW OPENING",
            f"High inventory, elevated DOM ({dom:.0f} days), and stabilizing price cuts suggest a buyer-favorable window.",
        )
    return None


def check_budget_listings(
    zip_code: str, budget_count: int, signal: str, budget_listings: list
) -> dict | None:
    """🔴 HIGH — BUDGET HOME AVAILABLE: listing ≤ $450K in a buy-signal ZIP."""
    if budget_count == 0:
        return None
    buy_signals = ("STRONG BUY WINDOW", "BUY WINDOW", "NEUTRAL")
    if signal not in buy_signals:
        return None

    cheapest = min(budget_listings, key=lambda x: x.get("price", 999_999))
    price_s = f"${cheapest['price']:,}"
    beds = cheapest.get("beds")
    baths = cheapest.get("baths")
    sqft = cheapest.get("sqft")
    details = ""
    if beds:
        details += f"{beds}bd"
    if baths:
        details += f"/{baths}ba"
    if sqft:
        details += f" · {sqft:,} sqft"
    details_s = f" ({details.strip()})" if details else ""

    return make_alert(
        "HIGH",
        zip_code,
        "BUDGET HOME AVAILABLE",
        f"{budget_count} active listing{'s' if budget_count != 1 else ''} at or under "
        f"$450K in {ZIP_NAMES.get(zip_code, zip_code)}. "
        f"Cheapest: {price_s}{details_s} — {signal} market signal.",
    )


def check_market_heating(zip_code: str, stl: float, dom_trend: str) -> dict | None:
    """🟢 LOW — MARKET HEATING: sale-to-list ratio rising above 100%."""
    if math.isnan(stl):
        return None
    if stl >= STL_HOT_THRESHOLD and dom_trend == "tightening":
        return make_alert(
            "LOW",
            zip_code,
            "MARKET HEATING",
            f"Sale-to-list ratio at {stl*100:.1f}% (≥100%) with tightening DOM — sellers gaining leverage.",
        )
    return None


def generate_alerts(quiet: bool = False) -> list[dict]:
    from pathlib import Path
    import os
    os.makedirs(ALERTS_JSON.parent, exist_ok=True)

    con = duckdb.connect(str(DB_PATH))

    signals_df = get_signals(con)
    forecasts_df = get_forecasts(con)
    latest_rate = get_latest_rate(con)

    if signals_df.empty:
        print("⚠  No market signals found. Run market_metrics.py first.")
        con.close()
        return []

    # Build forecast lookup
    fc_lookup = {}
    if not forecasts_df.empty:
        for _, row in forecasts_df.iterrows():
            fc_lookup[row["zip_code"]] = row

    alerts = []

    # ── Budget listings lookup from signals JSON ─────────────────────────────
    budget_lookup: dict[str, dict] = {}
    try:
        signals_json_path = BASE_DIR / "output" / "re_signals.json"
        if signals_json_path.exists():
            import json as _json
            with open(signals_json_path, encoding="utf-8") as _f:
                _sdata = _json.load(_f)
            for _z, _zdata in _sdata.get("zips", {}).items():
                budget_lookup[_z] = {
                    "count": _zdata.get("budget_listings_count", 0),
                    "listings": _zdata.get("budget_listings", []),
                    "signal": _zdata.get("market_signal", "NEUTRAL"),
                }
    except Exception:
        pass

    # Check rate impact once (applies to all ZIPs)
    rate_alert_added = False

    for _, sig in signals_df.iterrows():
        zip_code = str(sig["zip_code"])
        dom = float(sig["median_dom"]) if pd.notna(sig["median_dom"]) else float("nan")
        inv = float(sig["inventory"]) if pd.notna(sig["inventory"]) else float("nan")
        cuts = float(sig["price_drops_pct"]) if pd.notna(sig["price_drops_pct"]) else float("nan")
        stl = float(sig["sale_to_list_ratio"]) if pd.notna(sig["sale_to_list_ratio"]) else float("nan")
        dom_trend = str(sig.get("dom_trend", "stable"))
        inv_pressure = str(sig.get("inventory_pressure", "medium"))
        cut_accel = float(sig["price_cut_acceleration"]) if pd.notna(sig.get("price_cut_acceleration")) else float("nan")
        market_signal = str(sig.get("market_signal", "NEUTRAL"))

        fc = fc_lookup.get(zip_code)
        pct_change_90d = float(fc["pct_change_90d"]) if fc is not None and pd.notna(fc.get("pct_change_90d")) else None

        # 🔴 BUDGET HOME AVAILABLE (highest priority — this is what we're hunting)
        bdata = budget_lookup.get(zip_code, {})
        a = check_budget_listings(zip_code, bdata.get("count", 0), market_signal, bdata.get("listings", []))
        if a:
            alerts.append(a)

        # RED alerts
        a = check_price_drop_acceleration(con, zip_code, cuts)
        if a:
            alerts.append(a)

        a = check_inventory_surge(con, zip_code, inv)
        if a:
            alerts.append(a)

        # YELLOW alerts
        a = check_dom_expanding(zip_code, dom, dom_trend)
        if a:
            alerts.append(a)

        # Rate impact: add once for the first ZIP to avoid duplicate messages
        if not rate_alert_added:
            a = check_rate_impact(zip_code, latest_rate)
            if a:
                # Make it market-wide instead of ZIP-specific
                a["zip_code"] = "ALL"
                a["area_name"] = "Market-Wide"
                a["message"] = f"30-year fixed rate is {latest_rate:.2f}% — affordability constraints limiting buyer pool across all ZIPs."
                alerts.append(a)
                rate_alert_added = True

        a = check_large_forecast_move(zip_code, pct_change_90d)
        if a:
            alerts.append(a)

        # GREEN alerts
        a = check_buy_window(zip_code, inv_pressure, dom_trend, dom, cut_accel)
        if a:
            alerts.append(a)

        a = check_market_heating(zip_code, stl, dom_trend)
        if a:
            alerts.append(a)

    con.close()

    # Sort: HIGH first, then MED, then LOW
    priority_order = {"HIGH": 0, "MED": 1, "LOW": 2}
    alerts.sort(key=lambda x: priority_order.get(x["priority"], 3))

    high_count = sum(1 for a in alerts if a["priority"] == "HIGH")
    med_count = sum(1 for a in alerts if a["priority"] == "MED")
    low_count = sum(1 for a in alerts if a["priority"] == "LOW")

    output = {
        "generated_at": datetime.utcnow().isoformat() + "Z",
        "summary": {
            "total": len(alerts),
            "high": high_count,
            "med": med_count,
            "low": low_count,
        },
        "alerts": alerts,
    }

    with open(ALERTS_JSON, "w", encoding="utf-8") as f:
        json.dump(output, f, indent=2)

    print(f"\n✅ Alert generation complete")
    print(f"   {len(alerts)} total — {high_count} high · {med_count} med · {low_count} low")
    print(f"   Saved to: {ALERTS_JSON}")

    return alerts


if __name__ == "__main__":
    quiet = "--quiet" in sys.argv
    generate_alerts(quiet=quiet)
