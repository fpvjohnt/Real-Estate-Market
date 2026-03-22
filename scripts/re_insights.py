"""
re_insights.py — Step 6
Use Anthropic Claude API to generate plain-English market commentary.
Produces a 3-sentence advisory per ZIP and a 5-sentence overall summary.
If ANTHROPIC_API_KEY is not set, inserts placeholder text and continues.
"""

import sys
import json
import os
from datetime import datetime
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
SIGNALS_JSON = BASE_DIR / "output" / "re_signals.json"
ALERTS_JSON = BASE_DIR / "output" / "re_alerts.json"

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

PLACEHOLDER_ZIP = (
    "Market data for this area is being monitored. "
    "Set ANTHROPIC_API_KEY to enable AI-powered commentary. "
    "Check signals and metrics in the table above for current conditions."
)

PLACEHOLDER_SUMMARY = (
    "Southwest Riverside County market intelligence is active and tracking key signals. "
    "Set ANTHROPIC_API_KEY to enable AI-generated market summaries. "
    "Murrieta and Temecula continue to be monitored across all five ZIP codes. "
    "Review the signals table and alerts panel for current market conditions. "
    "Forecasts are updated on each pipeline run using the latest available data."
)


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def format_zip_context(zip_code: str, sig: dict, alerts: list[dict]) -> str:
    """Build a concise text summary of one ZIP's data for the prompt."""
    area = sig.get("area_name", ZIP_NAMES.get(zip_code, zip_code))
    metrics = sig.get("metrics", {})
    derived = sig.get("derived", {})
    forecast = sig.get("forecast") or {}
    conviction = sig.get("conviction_score", "N/A")
    signal = sig.get("market_signal", "NEUTRAL")
    rate = sig.get("mortgage_rate", 7.0)

    price = metrics.get("median_sale_price")
    dom = metrics.get("median_dom")
    stl = metrics.get("sale_to_list_ratio")
    cuts = metrics.get("price_drops_pct")
    inv = metrics.get("inventory")
    momentum = derived.get("price_momentum_4w_pct")
    dom_trend = derived.get("dom_trend", "stable")
    inv_pressure = derived.get("inventory_pressure", "medium")

    fc_90d = forecast.get("forecast_90d")
    pct_change = forecast.get("pct_change_90d")
    trend_dir = forecast.get("trend_direction", "flat")

    # Filter alerts for this ZIP
    zip_alerts = [a for a in alerts if a.get("zip_code") in (zip_code, "ALL")]
    alert_summary = "; ".join(f"{a['alert_type']}: {a['message']}" for a in zip_alerts[:3]) or "No active alerts"

    lines = [
        f"ZIP: {zip_code} — {area}",
        f"Market Signal: {signal} (Conviction: {conviction}/100)",
        f"Median Sale Price: ${price:,.0f}" if price else "Median Sale Price: N/A",
        f"Days on Market: {dom:.0f} ({dom_trend})" if dom else "Days on Market: N/A",
        f"Sale-to-List Ratio: {stl*100:.1f}%" if stl else "Sale-to-List Ratio: N/A",
        f"Active Inventory: {int(inv)}" if inv else "Active Inventory: N/A",
        f"Price Cuts: {cuts:.1f}% of listings" if cuts is not None else "Price Cuts: N/A",
        f"4-Week Price Momentum: {momentum:+.1f}%" if momentum is not None else "",
        f"Inventory Pressure: {inv_pressure}",
        f"90-Day Forecast: ${fc_90d:,.0f} ({pct_change:+.1f}%, {trend_dir})" if fc_90d else "90-Day Forecast: N/A",
        f"30-Year Mortgage Rate: {rate:.2f}%",
        f"Active Alerts: {alert_summary}",
    ]
    return "\n".join(l for l in lines if l)


def generate_zip_commentary(client, zip_code: str, context_text: str) -> str:
    """Call Claude to generate a 3-sentence advisory for one ZIP."""
    prompt = f"""You are a knowledgeable local real estate analyst covering Southwest Riverside County, California.

Based on the following market data for ZIP code {zip_code}, write a 3-sentence market advisory in plain English.
Write like you are advising a real buyer or investor — be specific, direct, and helpful.
No fluff, no disclaimers, no "please consult a professional". Just clear market insight.

{context_text}

Write exactly 3 sentences. Focus on: (1) current market conditions, (2) what the data signals for buyers/sellers right now, (3) what to watch in the next 60-90 days."""

    response = client.messages.create(
        model="claude-3-5-sonnet-20241022",
        max_tokens=256,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text.strip()


def generate_overall_summary(client, all_contexts: str, alerts: list[dict]) -> str:
    """Call Claude to generate a 5-sentence overall market summary."""
    high_alerts = [a for a in alerts if a.get("priority") == "HIGH"]
    alert_note = ""
    if high_alerts:
        alert_note = f"\n\nHIGH PRIORITY ALERTS ACTIVE:\n" + "\n".join(
            f"- {a['alert_type']} ({a['area_name']}): {a['message']}" for a in high_alerts[:3]
        )

    prompt = f"""You are a senior real estate market analyst covering Murrieta and Temecula, California (Southwest Riverside County).

Based on the following market data across 5 ZIP codes, write a 5-sentence overall market summary in plain English.
Write for a sophisticated buyer, investor, or real estate professional. Be direct and specific.
No disclaimers. No "please consult a professional." Just clear, actionable market intelligence.

{all_contexts}
{alert_note}

Write exactly 5 sentences covering: (1) overall market regime, (2) key divergences between Murrieta and Temecula, (3) the impact of current mortgage rates, (4) what the 90-day forecasts suggest, (5) the single most important thing to watch right now."""

    response = client.messages.create(
        model="claude-3-5-sonnet-20241022",
        max_tokens=400,
        messages=[{"role": "user", "content": prompt}],
    )
    return response.content[0].text.strip()


def run_insights(quiet: bool = False) -> dict:
    signals_data = load_json(SIGNALS_JSON)
    alerts_data = load_json(ALERTS_JSON)

    if not signals_data:
        print("⚠  No signals data found. Run market_metrics.py first.")
        return {}

    zips = signals_data.get("zips", {})
    alerts = alerts_data.get("alerts", [])

    api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()

    if not api_key:
        print("   ℹ  ANTHROPIC_API_KEY not set — using placeholder commentary")
        for zip_code in zips:
            zips[zip_code]["ai_commentary"] = PLACEHOLDER_ZIP
        signals_data["market_summary"] = PLACEHOLDER_SUMMARY
        with open(SIGNALS_JSON, "w", encoding="utf-8") as f:
            json.dump(signals_data, f, indent=2)
        print("\n✅ Insights step complete (placeholder mode — no API key)")
        return {"mode": "placeholder"}

    # Initialize Anthropic client
    try:
        import anthropic
        client = anthropic.Anthropic(api_key=api_key)
    except ImportError:
        print("   ❌ anthropic package not installed. Run: pip install anthropic")
        for zip_code in zips:
            zips[zip_code]["ai_commentary"] = PLACEHOLDER_ZIP
        signals_data["market_summary"] = PLACEHOLDER_SUMMARY
        with open(SIGNALS_JSON, "w", encoding="utf-8") as f:
            json.dump(signals_data, f, indent=2)
        return {"mode": "placeholder_no_package"}

    commentary_results = {}
    all_contexts = []

    for zip_code, sig in zips.items():
        if not quiet:
            print(f"   Generating commentary for ZIP {zip_code} ({sig.get('area_name', '')}) …")
        try:
            context_text = format_zip_context(zip_code, sig, alerts)
            all_contexts.append(context_text)
            commentary = generate_zip_commentary(client, zip_code, context_text)
            zips[zip_code]["ai_commentary"] = commentary
            commentary_results[zip_code] = commentary
            if not quiet:
                print(f"      ✓ Commentary generated ({len(commentary)} chars)")
        except Exception as exc:
            print(f"      ⚠  Commentary failed for {zip_code}: {exc}")
            zips[zip_code]["ai_commentary"] = PLACEHOLDER_ZIP
            commentary_results[zip_code] = PLACEHOLDER_ZIP

    # Generate overall market summary
    if not quiet:
        print("   Generating overall market summary …")
    try:
        combined_context = "\n\n---\n\n".join(all_contexts)
        market_summary = generate_overall_summary(client, combined_context, alerts)
        signals_data["market_summary"] = market_summary
        if not quiet:
            print(f"   ✓ Market summary generated ({len(market_summary)} chars)")
    except Exception as exc:
        print(f"   ⚠  Market summary failed: {exc}")
        signals_data["market_summary"] = PLACEHOLDER_SUMMARY

    signals_data["insights_updated_at"] = datetime.utcnow().isoformat() + "Z"

    with open(SIGNALS_JSON, "w", encoding="utf-8") as f:
        json.dump(signals_data, f, indent=2)

    print(f"\n✅ AI insights complete — commentary generated for {len(commentary_results)} ZIP codes")
    print(f"   Saved to: {SIGNALS_JSON}")

    return {"mode": "claude", "zips_processed": len(commentary_results)}


if __name__ == "__main__":
    quiet = "--quiet" in sys.argv
    run_insights(quiet=quiet)
