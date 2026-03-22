"""
re_forecast.py — Step 4
Use Prophet to forecast median_sale_price per ZIP code (90-day horizon).
Includes 30-year mortgage rate as an external regressor.
Saves forecasts to DuckDB re_forecasts table and updates re_signals.json.
"""

import sys
import json
import warnings
import math
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import duckdb

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "data" / "real_estate.db"
SIGNALS_JSON = BASE_DIR / "output" / "re_signals.json"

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

MIN_ROWS_FOR_PROPHET = 8  # minimum data points needed


def create_table(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("""
        CREATE TABLE IF NOT EXISTS re_forecasts (
            zip_code          VARCHAR  NOT NULL,
            forecast_date     TIMESTAMP NOT NULL,
            current_price     DOUBLE,
            forecast_30d      DOUBLE,
            forecast_60d      DOUBLE,
            forecast_90d      DOUBLE,
            lower_bound_90d   DOUBLE,
            upper_bound_90d   DOUBLE,
            trend_direction   VARCHAR,
            pct_change_90d    DOUBLE,
            PRIMARY KEY (zip_code, forecast_date)
        )
    """)


def get_mortgage_rates(con: duckdb.DuckDBPyConnection) -> pd.DataFrame:
    """Fetch mortgage rate history for use as regressor."""
    try:
        df = con.execute("""
            SELECT date AS ds, rate_pct AS mortgage_rate
            FROM mortgage_rates
            ORDER BY date ASC
        """).fetchdf()
        df["ds"] = pd.to_datetime(df["ds"])
        return df
    except Exception:
        return pd.DataFrame(columns=["ds", "mortgage_rate"])


def get_price_history(con: duckdb.DuckDBPyConnection, zip_code: str) -> pd.DataFrame:
    """Fetch weekly price history for a ZIP from redfin_market_data."""
    df = con.execute("""
        SELECT
            CAST(period_end AS DATE) AS ds,
            median_sale_price AS y
        FROM redfin_market_data
        WHERE zip_code = ?
          AND median_sale_price IS NOT NULL
          AND median_sale_price > 0
        ORDER BY period_end ASC
    """, [zip_code]).fetchdf()
    df["ds"] = pd.to_datetime(df["ds"])
    return df


def forecast_zip(
    zip_code: str,
    price_df: pd.DataFrame,
    rate_df: pd.DataFrame,
    quiet: bool = False,
) -> dict | None:
    """Run Prophet forecast for one ZIP code; return forecast dict or None."""
    try:
        from prophet import Prophet
    except ImportError:
        print("   ❌ Prophet not installed. Run: pip install prophet")
        return None

    if len(price_df) < MIN_ROWS_FOR_PROPHET:
        if not quiet:
            print(f"   ⚠  ZIP {zip_code}: only {len(price_df)} data points — need {MIN_ROWS_FOR_PROPHET}. Skipping forecast.")
        return None

    # Merge mortgage rate as regressor
    df = price_df.copy().sort_values("ds")

    has_regressor = False
    if not rate_df.empty:
        df = pd.merge_asof(
            df.sort_values("ds"),
            rate_df.sort_values("ds"),
            on="ds",
            direction="backward",
            tolerance=pd.Timedelta("14 days"),
        )
        if "mortgage_rate" in df.columns and df["mortgage_rate"].notna().sum() >= MIN_ROWS_FOR_PROPHET:
            df["mortgage_rate"] = df["mortgage_rate"].ffill().bfill()
            has_regressor = True

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")

        if has_regressor:
            model = Prophet(
                weekly_seasonality=False,
                daily_seasonality=False,
                yearly_seasonality=True,
                changepoint_prior_scale=0.05,
                interval_width=0.80,
            )
            model.add_regressor("mortgage_rate")
        else:
            model = Prophet(
                weekly_seasonality=False,
                daily_seasonality=False,
                yearly_seasonality=True,
                changepoint_prior_scale=0.05,
                interval_width=0.80,
            )

        fit_df = df[["ds", "y"] + (["mortgage_rate"] if has_regressor else [])].dropna()

        if len(fit_df) < MIN_ROWS_FOR_PROPHET:
            return None

        model.fit(fit_df)

        # Build future dataframe: 90 days ahead in weekly increments
        last_date = fit_df["ds"].max()
        future_dates = pd.date_range(
            start=last_date + timedelta(weeks=1),
            periods=13,  # 13 weeks ≈ 90 days
            freq="W",
        )
        future = pd.DataFrame({"ds": future_dates})

        if has_regressor:
            # Carry forward the last known mortgage rate for future periods
            last_rate = fit_df["mortgage_rate"].iloc[-1]
            future["mortgage_rate"] = last_rate

        forecast = model.predict(future)

    current_price = float(fit_df["y"].iloc[-1])

    def get_nearest(target_days: int) -> tuple[float, float, float]:
        target_date = last_date + timedelta(days=target_days)
        nearest = forecast.iloc[(forecast["ds"] - target_date).abs().argsort()[:1]]
        if nearest.empty:
            return current_price, current_price, current_price
        return (
            float(nearest["yhat"].iloc[0]),
            float(nearest["yhat_lower"].iloc[0]),
            float(nearest["yhat_upper"].iloc[0]),
        )

    yhat_30, _, _ = get_nearest(30)
    yhat_60, _, _ = get_nearest(60)
    yhat_90, lower_90, upper_90 = get_nearest(90)

    pct_change_90d = (
        round((yhat_90 - current_price) / current_price * 100, 2)
        if current_price > 0 else 0.0
    )

    if pct_change_90d > 1.5:
        trend_direction = "up"
    elif pct_change_90d < -1.5:
        trend_direction = "down"
    else:
        trend_direction = "flat"

    return {
        "zip_code": zip_code,
        "current_price": round(current_price, 0),
        "forecast_30d": round(yhat_30, 0),
        "forecast_60d": round(yhat_60, 0),
        "forecast_90d": round(yhat_90, 0),
        "lower_bound_90d": round(lower_90, 0),
        "upper_bound_90d": round(upper_90, 0),
        "pct_change_90d": pct_change_90d,
        "trend_direction": trend_direction,
        "data_points": len(fit_df),
    }


def run_forecasts(quiet: bool = False) -> dict:
    con = duckdb.connect(str(DB_PATH))
    create_table(con)

    row_count = con.execute("SELECT COUNT(*) FROM redfin_market_data").fetchone()[0]
    if row_count == 0:
        print("⚠  No Redfin data found. Run ingest_redfin.py first.")
        con.close()
        return {}

    rate_df = get_mortgage_rates(con)
    now = datetime.utcnow()
    results = {}

    for zip_code in TARGET_ZIPS:
        price_df = get_price_history(con, zip_code)
        if price_df.empty:
            if not quiet:
                print(f"   ⚠  No price data for ZIP {zip_code}")
            continue

        if not quiet:
            print(f"   Forecasting ZIP {zip_code} ({ZIP_NAMES.get(zip_code)}) — {len(price_df)} data points …")

        fc = forecast_zip(zip_code, price_df, rate_df, quiet=quiet)
        if fc is None:
            continue

        results[zip_code] = fc

        # Upsert into re_forecasts table
        con.execute("""
            INSERT INTO re_forecasts VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (zip_code, forecast_date) DO UPDATE SET
                current_price = excluded.current_price,
                forecast_30d = excluded.forecast_30d,
                forecast_60d = excluded.forecast_60d,
                forecast_90d = excluded.forecast_90d,
                lower_bound_90d = excluded.lower_bound_90d,
                upper_bound_90d = excluded.upper_bound_90d,
                trend_direction = excluded.trend_direction,
                pct_change_90d = excluded.pct_change_90d
        """, [
            zip_code, now,
            fc["current_price"], fc["forecast_30d"], fc["forecast_60d"], fc["forecast_90d"],
            fc["lower_bound_90d"], fc["upper_bound_90d"], fc["trend_direction"], fc["pct_change_90d"],
        ])

        if not quiet:
            direction_arrow = {"up": "↑", "down": "↓", "flat": "→"}.get(fc["trend_direction"], "")
            print(
                f"      Current: ${fc['current_price']:,.0f} → "
                f"90d: ${fc['forecast_90d']:,.0f} "
                f"({fc['pct_change_90d']:+.1f}%) {direction_arrow}"
            )

    con.close()

    # Update re_signals.json with forecast data
    if SIGNALS_JSON.exists():
        try:
            with open(SIGNALS_JSON, encoding="utf-8") as f:
                signals_data = json.load(f)

            for zip_code, fc in results.items():
                if zip_code in signals_data.get("zips", {}):
                    signals_data["zips"][zip_code]["forecast"] = {
                        "current_price": fc["current_price"],
                        "forecast_30d": fc["forecast_30d"],
                        "forecast_60d": fc["forecast_60d"],
                        "forecast_90d": fc["forecast_90d"],
                        "lower_bound_90d": fc["lower_bound_90d"],
                        "upper_bound_90d": fc["upper_bound_90d"],
                        "pct_change_90d": fc["pct_change_90d"],
                        "trend_direction": fc["trend_direction"],
                    }

            signals_data["forecast_updated_at"] = now.isoformat() + "Z"

            with open(SIGNALS_JSON, "w", encoding="utf-8") as f:
                json.dump(signals_data, f, indent=2)
        except Exception as exc:
            print(f"   ⚠  Could not update re_signals.json: {exc}")

    print(f"\n✅ Forecasts complete for {len(results)} ZIP codes")
    return results


if __name__ == "__main__":
    quiet = "--quiet" in sys.argv
    run_forecasts(quiet=quiet)
