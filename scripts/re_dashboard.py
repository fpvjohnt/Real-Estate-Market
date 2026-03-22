"""
re_dashboard.py — Step 7
Generate a fully self-contained dark-mode HTML dashboard.
No external CSS/JS dependencies. Pure HTML + inline CSS + inline SVG.
Auto-refreshes every 5 minutes.
"""

import sys
import json
import math
import os
from datetime import datetime
from pathlib import Path

# Force UTF-8 stdout on Windows (handles emoji in print statements)
if sys.stdout.encoding and sys.stdout.encoding.lower() not in ("utf-8", "utf8"):
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent
SIGNALS_JSON = BASE_DIR / "output" / "re_signals.json"
ALERTS_JSON = BASE_DIR / "output" / "re_alerts.json"
FRED_JSON = BASE_DIR / "data" / "fred_rates.json"
DASHBOARD_HTML = BASE_DIR / "output" / "re_dashboard.html"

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

# City groupings for map filter & KPI cards
ZIP_CITY = {
    "92562": "Murrieta",
    "92563": "Murrieta",
    "92590": "Temecula",
    "92591": "Temecula",
    "92592": "Temecula",
    "92584": "Menifee",
    "92585": "Menifee",
    "92586": "Menifee",
    "92595": "Wildomar",
}

# Approximate centroid lat/lng for each ZIP (used for map markers)
ZIP_COORDS = {
    "92562": (33.5539, -117.2302),
    "92563": (33.5692, -117.1745),
    "92590": (33.5235, -117.1489),
    "92591": (33.4926, -117.1353),
    "92592": (33.4749, -117.0627),
    "92584": (33.6902, -117.1534),
    "92585": (33.7326, -117.1484),
    "92586": (33.7131, -117.2003),
    "92595": (33.5987, -117.2770),
}

SIGNAL_COLORS = {
    "STRONG BUY WINDOW": ("#1a6b2a", "#4ade80"),   # bg, text
    "BUY WINDOW":        ("#1f5c2a", "#86efac"),
    "NEUTRAL":           ("#3a3a3a", "#9ca3af"),
    "WATCH":             ("#6b4100", "#fb923c"),
    "COOLING":           ("#7a1c1c", "#f87171"),
    "STRONG COOLING":    ("#4a0e0e", "#ef4444"),
}

BADGE_COLORS = {
    "Strong Add": ("#1a6b2a", "#4ade80"),
    "Add":        ("#1f5c2a", "#86efac"),
    "Hold":       ("#3a3a3a", "#9ca3af"),
    "Review":     ("#6b4100", "#fb923c"),
    "Reduce":     ("#7a1c1c", "#f87171"),
}

PRIORITY_COLORS = {
    "HIGH": "#ef4444",
    "MED":  "#f59e0b",
    "LOW":  "#22c55e",
}

PRIORITY_EMOJI = {
    "HIGH": "🔴",
    "MED":  "🟡",
    "LOW":  "🟢",
}


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def fmt_price(val) -> str:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return "N/A"
    return f"${float(val):,.0f}"


def fmt_pct(val, decimals=1) -> str:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return "N/A"
    return f"{float(val):.{decimals}f}%"


def fmt_num(val, decimals=0) -> str:
    if val is None or (isinstance(val, float) and math.isnan(val)):
        return "N/A"
    if decimals == 0:
        return f"{float(val):,.0f}"
    return f"{float(val):,.{decimals}f}"


def trend_arrow(val) -> str:
    if val is None:
        return ""
    try:
        v = float(val)
        if v > 0.5:
            return '<span style="color:#4ade80">↑</span>'
        elif v < -0.5:
            return '<span style="color:#ef4444">↓</span>'
        else:
            return '<span style="color:#9ca3af">→</span>'
    except Exception:
        return ""


def direction_arrow(direction: str) -> str:
    return {"up": "↑", "down": "↓", "flat": "→"}.get(direction, "→")


def signal_badge(signal: str) -> str:
    bg, fg = SIGNAL_COLORS.get(signal, ("#3a3a3a", "#9ca3af"))
    return (
        f'<span style="background:{bg};color:{fg};padding:3px 8px;'
        f'border-radius:4px;font-size:0.75rem;font-weight:700;white-space:nowrap">{signal}</span>'
    )


def size_badge(badge: str) -> str:
    bg, fg = BADGE_COLORS.get(badge, ("#3a3a3a", "#9ca3af"))
    return (
        f'<span style="background:{bg};color:{fg};padding:3px 8px;'
        f'border-radius:4px;font-size:0.75rem;font-weight:700">{badge}</span>'
    )


def compute_investment_analysis(price: float, beds, home_type: str, mortgage_rate_pct: float) -> dict:
    """
    Compute buy-to-rent investment metrics for a single listing.
    Returns dict with mortgage, estimated rent, cash flow, yield, verdict.
    Rental estimates are based on Murrieta / Temecula SW Riverside County market.
    """
    if not price or price <= 0:
        return {}

    down = price * 0.20
    loan = price * 0.80

    # Monthly mortgage payment (30-year fixed amortisation)
    r = mortgage_rate_pct / 100 / 12
    n = 360
    mortgage = loan * r * (1 + r) ** n / ((1 + r) ** n - 1) if r > 0 else loan / n

    # Property tax (~1.10% CA) + homeowner's insurance (~0.35%) = 1.45% annual / 12
    tax_ins = price * 0.0145 / 12

    # Estimated market rent by bedroom count (Murrieta/Temecula 2025 comps)
    bed_key = min(5, max(0, int(beds) if beds else 2))
    base_rent_map = {0: 1500, 1: 1750, 2: 2100, 3: 2500, 4: 2900, 5: 3300}
    est_rent = base_rent_map.get(bed_key, 2100)

    # Adjust by property type
    ht = (home_type or "").lower()
    if "manufactured" in ht:
        est_rent = int(est_rent * 0.82)
    elif "condo" in ht or "townhouse" in ht:
        est_rent = int(est_rent * 0.93)

    # Vacancy allowance (5%) + maintenance reserve (1% of value / 12)
    vacancy    = est_rent * 0.05
    maint      = price * 0.01 / 12

    total_cost = mortgage + tax_ins + vacancy + maint
    cash_flow  = est_rent - total_cost
    gross_yield = (est_rent * 12) / price * 100

    # Verdict
    if cash_flow >= 300:
        verdict, v_color, v_bg = "CASH FLOW+", "#4ade80", "#1a4731"
    elif cash_flow >= 0:
        verdict, v_color, v_bg = "BREAK EVEN", "#86efac", "#1f5c2a"
    elif cash_flow >= -400:
        verdict, v_color, v_bg = "SLIGHT NEG",  "#f59e0b", "#4a3000"
    else:
        verdict, v_color, v_bg = "NEG. FLOW",   "#ef4444", "#4a1010"

    return {
        "down":        down,
        "loan":        loan,
        "mortgage":    mortgage,
        "tax_ins":     tax_ins,
        "est_rent":    est_rent,
        "vacancy":     vacancy,
        "maint":       maint,
        "total_cost":  total_cost,
        "cash_flow":   cash_flow,
        "gross_yield": gross_yield,
        "verdict":     verdict,
        "v_color":     v_color,
        "v_bg":        v_bg,
    }


def build_css() -> str:
    return """
    <style>
      *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }
      :root {
        --bg:      #0d0f14;
        --bg2:     #151820;
        --bg3:     #1e2230;
        --border:  #2a2f3d;
        --text:    #e2e8f0;
        --muted:   #64748b;
        --accent:  #3b82f6;
        --green:   #4ade80;
        --red:     #ef4444;
        --yellow:  #f59e0b;
        --font:    'Segoe UI', system-ui, -apple-system, sans-serif;
      }
      body {
        background: var(--bg);
        color: var(--text);
        font-family: var(--font);
        font-size: 14px;
        line-height: 1.5;
        min-height: 100vh;
        padding: 0 0 60px 0;
      }
      a { color: var(--accent); text-decoration: none; }
      /* Header */
      .header {
        background: var(--bg2);
        border-bottom: 1px solid var(--border);
        padding: 20px 32px;
        display: flex;
        align-items: center;
        justify-content: space-between;
        flex-wrap: wrap;
        gap: 12px;
      }
      .header h1 {
        font-size: 1.4rem;
        font-weight: 700;
        color: #fff;
        letter-spacing: -0.3px;
      }
      .header-meta { font-size: 0.82rem; color: var(--muted); }
      .rate-badge {
        background: var(--bg3);
        border: 1px solid var(--border);
        border-radius: 8px;
        padding: 8px 16px;
        font-size: 0.88rem;
        font-weight: 600;
        color: var(--text);
        white-space: nowrap;
      }
      /* Main layout */
      .container { max-width: 1400px; margin: 0 auto; padding: 24px 32px; }
      /* KPI Cards */
      .kpi-row {
        display: grid;
        grid-template-columns: repeat(5, 1fr);
        gap: 16px;
        margin-bottom: 24px;
      }
      @media (max-width: 1100px) { .kpi-row { grid-template-columns: repeat(3, 1fr); } }
      @media (max-width: 700px)  { .kpi-row { grid-template-columns: repeat(2, 1fr); } }
      .kpi-card {
        background: var(--bg2);
        border: 1px solid var(--border);
        border-radius: 10px;
        padding: 18px 20px;
      }
      .kpi-label { font-size: 0.75rem; color: var(--muted); text-transform: uppercase; letter-spacing: 0.5px; margin-bottom: 6px; }
      .kpi-value { font-size: 1.5rem; font-weight: 700; color: #fff; line-height: 1.1; }
      .kpi-sub   { font-size: 0.8rem; color: var(--muted); margin-top: 4px; }
      .kpi-up    { color: var(--green); }
      .kpi-down  { color: var(--red); }
      /* Section headers */
      .section-title {
        font-size: 0.85rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.8px;
        color: var(--muted);
        margin-bottom: 14px;
        padding-bottom: 8px;
        border-bottom: 1px solid var(--border);
      }
      /* Alerts Panel */
      .alerts-panel {
        background: var(--bg2);
        border: 1px solid var(--border);
        border-radius: 10px;
        padding: 20px;
        margin-bottom: 24px;
      }
      .alert-item {
        display: flex;
        align-items: flex-start;
        gap: 10px;
        padding: 10px 0;
        border-bottom: 1px solid var(--border);
      }
      .alert-item:last-child { border-bottom: none; }
      .alert-dot {
        width: 10px; height: 10px;
        border-radius: 50%;
        flex-shrink: 0;
        margin-top: 4px;
      }
      .alert-meta { font-size: 0.78rem; color: var(--muted); margin-bottom: 2px; }
      .alert-msg  { font-size: 0.88rem; color: var(--text); }
      .alert-type { font-weight: 700; font-size: 0.78rem; }
      .no-alerts  { color: var(--muted); font-style: italic; padding: 12px 0; }
      /* Signal Table */
      .signal-table-wrap {
        background: var(--bg2);
        border: 1px solid var(--border);
        border-radius: 10px;
        overflow: hidden;
        margin-bottom: 24px;
        overflow-x: auto;
      }
      table { width: 100%; border-collapse: collapse; min-width: 900px; }
      th {
        background: var(--bg3);
        color: var(--muted);
        font-size: 0.72rem;
        font-weight: 700;
        text-transform: uppercase;
        letter-spacing: 0.5px;
        padding: 10px 14px;
        text-align: left;
        border-bottom: 1px solid var(--border);
        white-space: nowrap;
      }
      td {
        padding: 11px 14px;
        border-bottom: 1px solid var(--border);
        font-size: 0.87rem;
        vertical-align: middle;
        white-space: nowrap;
      }
      tr:last-child td { border-bottom: none; }
      tr:hover td { background: rgba(59,130,246,0.04); }
      /* Neighborhood Cards */
      .cards-grid {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(300px, 1fr));
        gap: 16px;
        margin-bottom: 24px;
      }
      .nb-card {
        background: var(--bg2);
        border: 1px solid var(--border);
        border-radius: 10px;
        padding: 20px;
        display: flex;
        flex-direction: column;
        gap: 10px;
      }
      .nb-card-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        gap: 8px;
        flex-wrap: wrap;
      }
      .nb-card-title { font-size: 1.05rem; font-weight: 700; color: #fff; }
      .nb-card-zip   { font-size: 0.78rem; color: var(--muted); }
      .nb-metric-row {
        display: flex;
        justify-content: space-between;
        align-items: center;
        padding: 5px 0;
        border-bottom: 1px solid var(--border);
        font-size: 0.84rem;
      }
      .nb-metric-row:last-child { border-bottom: none; }
      .nb-label { color: var(--muted); }
      .nb-value { font-weight: 600; color: var(--text); text-align: right; }
      .nb-commentary {
        background: var(--bg3);
        border-radius: 6px;
        padding: 12px;
        font-size: 0.82rem;
        color: #a0aec0;
        line-height: 1.6;
        margin-top: 4px;
        font-style: italic;
      }
      /* Forecast section */
      .forecast-section {
        background: var(--bg2);
        border: 1px solid var(--border);
        border-radius: 10px;
        padding: 20px;
        margin-bottom: 24px;
      }
      .forecast-zip-block { margin-bottom: 24px; }
      .forecast-zip-block:last-child { margin-bottom: 0; }
      .forecast-zip-title { font-size: 0.95rem; font-weight: 700; color: #fff; margin-bottom: 12px; }
      .forecast-bars { display: flex; gap: 16px; align-items: flex-end; }
      .fc-bar-group { display: flex; flex-direction: column; align-items: center; gap: 4px; flex: 1; }
      .fc-bar-label { font-size: 0.72rem; color: var(--muted); text-transform: uppercase; }
      .fc-bar-value { font-size: 0.8rem; font-weight: 600; color: var(--text); }
      .fc-bar-outer {
        width: 100%;
        background: var(--bg3);
        border-radius: 4px;
        overflow: hidden;
        position: relative;
        height: 80px;
      }
      .fc-bar-inner {
        position: absolute;
        bottom: 0;
        left: 0; right: 0;
        background: var(--accent);
        border-radius: 4px 4px 0 0;
        transition: height 0.3s ease;
      }
      .fc-bar-range {
        background: rgba(59,130,246,0.18);
        position: absolute;
        bottom: 0;
        left: 0; right: 0;
        border-radius: 4px 4px 0 0;
      }
      .fc-note { font-size: 0.78rem; color: var(--muted); margin-top: 8px; }
      /* Area comparison */
      .comparison-table {
        background: var(--bg2);
        border: 1px solid var(--border);
        border-radius: 10px;
        overflow: hidden;
        margin-bottom: 24px;
        overflow-x: auto;
      }
      /* Sparkline */
      .sparkline-row {
        display: flex;
        align-items: center;
        gap: 8px;
        margin-top: 8px;
      }
      .sparkline-label { font-size: 0.75rem; color: var(--muted); width: 80px; flex-shrink: 0; }
      .sparkline-svg { flex: 1; height: 32px; }
      .spark-val { font-size: 0.75rem; color: var(--muted); width: 50px; text-align: right; flex-shrink: 0; }
      /* Budget Watch Panel */
      /* ─── Budget Watch Panel ─────────────────────────────────────── */
      .budget-panel {
        background: var(--bg2);
        border: 2px solid #854d0e;
        border-radius: 10px;
        padding: 20px;
        margin-bottom: 24px;
      }
      .budget-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        flex-wrap: wrap;
        gap: 12px;
        margin-bottom: 14px;
      }
      .budget-title {
        font-size: 1rem;
        font-weight: 700;
        color: #fbbf24;
        display: flex;
        align-items: center;
        gap: 8px;
      }
      .budget-count-badge {
        background: #854d0e;
        color: #fef08a;
        font-size: 0.75rem;
        font-weight: 700;
        padding: 2px 10px;
        border-radius: 12px;
      }
      /* ZIP filter tabs */
      .budget-tabs {
        display: flex;
        flex-wrap: wrap;
        gap: 6px;
        margin-bottom: 16px;
      }
      .budget-tab {
        background: #1a1e2a;
        border: 1px solid #854d0e;
        border-radius: 6px;
        color: #94a3b8;
        cursor: pointer;
        font-size: 0.78rem;
        font-weight: 600;
        padding: 5px 12px;
        transition: background 0.15s, color 0.15s;
      }
      .budget-tab:hover { background: #2a2f3d; color: #e2e8f0; }
      .budget-tab-active { background: #854d0e !important; color: #fef08a !important; }
      .budget-tab-count {
        background: rgba(0,0,0,0.35);
        border-radius: 8px;
        display: inline-block;
        font-size: 0.7rem;
        margin-left: 4px;
        padding: 0 5px;
      }
      /* ZIP sections & type breakdown */
      .budget-zip-section { margin-bottom: 18px; }
      .budget-zip-label {
        font-size: 0.78rem;
        font-weight: 700;
        color: #f59e0b;
        text-transform: uppercase;
        letter-spacing: 0.5px;
        margin-bottom: 10px;
        padding-bottom: 6px;
        border-bottom: 1px solid #854d0e;
      }
      .budget-type-breakdown {
        display: flex;
        flex-wrap: wrap;
        gap: 6px;
        margin-bottom: 14px;
        padding-bottom: 10px;
        border-bottom: 1px solid #854d0e;
      }
      .budget-type-chip {
        font-size: 0.72rem;
        font-weight: 700;
        padding: 3px 9px;
        border-radius: 12px;
        white-space: nowrap;
      }
      /* Listing cards */
      .budget-card {
        background: #1a1e2a;
        border: 1px solid #2a2f3d;
        border-radius: 8px;
        margin-bottom: 10px;
        overflow: hidden;
      }
      .budget-card-top {
        display: flex;
        align-items: center;
        justify-content: space-between;
        padding: 10px 14px 4px;
        gap: 12px;
      }
      .budget-card-addr {
        color: #e2e8f0;
        font-weight: 600;
        font-size: 0.88rem;
        text-decoration: none;
        flex: 1;
        min-width: 0;
      }
      .budget-card-addr:hover { color: #60a5fa; text-decoration: underline; }
      .budget-card-price {
        color: #fbbf24;
        font-weight: 700;
        font-size: 1.05rem;
        white-space: nowrap;
      }
      .budget-card-meta {
        padding: 4px 14px 10px;
        font-size: 0.78rem;
        color: #94a3b8;
        display: flex;
        align-items: center;
        gap: 8px;
        flex-wrap: wrap;
      }
      .budget-type-tag {
        font-size: 0.68rem;
        font-weight: 700;
        padding: 2px 7px;
        border-radius: 4px;
        white-space: nowrap;
      }
      .budget-dom { color: #64748b; font-size: 0.75rem; }
      .budget-empty { color: #64748b; font-style: italic; font-size: 0.84rem; padding: 10px 2px; }
      /* Investment analysis panel (inside each card) */
      .invest-panel {
        background: #0f1118;
        border-top: 1px solid #2a2f3d;
        padding: 12px 14px;
      }
      .invest-grid {
        display: grid;
        grid-template-columns: repeat(3, 1fr);
        gap: 8px 16px;
        margin-bottom: 10px;
      }
      .invest-item { display: flex; flex-direction: column; }
      .invest-lbl {
        font-size: 0.66rem;
        color: #64748b;
        text-transform: uppercase;
        letter-spacing: 0.4px;
        margin-bottom: 2px;
      }
      .invest-val { font-size: 0.84rem; font-weight: 600; color: #e2e8f0; }
      .invest-rent { color: #4ade80 !important; }
      .invest-verdict-row {
        display: flex;
        align-items: center;
        gap: 10px;
        flex-wrap: wrap;
      }
      .invest-verdict {
        font-size: 0.72rem;
        font-weight: 700;
        padding: 3px 10px;
        border-radius: 4px;
        white-space: nowrap;
        letter-spacing: 0.5px;
      }
      .invest-note { font-size: 0.68rem; color: #475569; }
      @media (max-width: 700px) {
        .invest-grid { grid-template-columns: repeat(2, 1fr); }
      }
      /* ─── Map Section ────────────────────────────────────────────── */
      .map-section {
        background: var(--bg2);
        border: 1px solid var(--border);
        border-radius: 10px;
        padding: 20px;
        margin-bottom: 24px;
      }
      .map-controls {
        display: flex;
        align-items: center;
        gap: 10px;
        flex-wrap: wrap;
        margin-bottom: 14px;
      }
      .map-filter-btn {
        background: #1a1e2a;
        border: 1px solid var(--border);
        border-radius: 6px;
        color: #94a3b8;
        cursor: pointer;
        font-size: 0.78rem;
        font-weight: 600;
        padding: 5px 14px;
        transition: background 0.15s, color 0.15s;
      }
      .map-filter-btn:hover { background: #2a2f3d; color: #e2e8f0; }
      .map-filter-btn.active { background: #3b82f6; color: #fff; border-color: #3b82f6; }
      #re-map {
        width: 100%;
        height: 440px;
        border-radius: 8px;
        border: 1px solid var(--border);
        background: #1a1e2a;
      }
      .map-legend {
        display: flex;
        gap: 18px;
        flex-wrap: wrap;
        margin-top: 10px;
        font-size: 0.75rem;
        color: var(--muted);
      }
      .map-legend-item { display: flex; align-items: center; gap: 6px; }
      .map-dot {
        width: 12px; height: 12px;
        border-radius: 50%;
        display: inline-block;
        flex-shrink: 0;
      }
      /* Leaflet popup overrides for dark theme */
      .leaflet-popup-content-wrapper {
        background: #1e2230 !important;
        color: #e2e8f0 !important;
        border: 1px solid #3b82f6 !important;
        border-radius: 8px !important;
        box-shadow: 0 4px 20px rgba(0,0,0,0.6) !important;
      }
      .leaflet-popup-tip { background: #1e2230 !important; }
      .leaflet-popup-content { margin: 12px 16px !important; }
      .map-popup-price { font-size: 1.1rem; font-weight: 700; color: #fbbf24; }
      .map-popup-addr  { font-size: 0.82rem; color: #94a3b8; margin: 2px 0 6px; }
      .map-popup-row   { font-size: 0.78rem; color: #cbd5e1; margin: 2px 0; }
      .map-popup-verdict {
        display: inline-block;
        font-size: 0.7rem;
        font-weight: 700;
        padding: 2px 8px;
        border-radius: 4px;
        margin-top: 6px;
      }
      .map-popup-links { margin-top: 8px; display: flex; gap: 8px; }
      .map-popup-links a {
        font-size: 0.75rem;
        padding: 3px 10px;
        border-radius: 4px;
        background: #2a3044;
        color: #60a5fa;
        text-decoration: none;
      }
      .map-popup-links a:hover { background: #3b82f6; color: #fff; }
      /* Footer */
      .footer-section {
        background: var(--bg2);
        border: 1px solid var(--border);
        border-radius: 10px;
        padding: 24px;
      }
      .footer-summary {
        font-size: 0.88rem;
        color: #94a3b8;
        line-height: 1.75;
        margin: 16px 0;
        padding: 16px;
        background: var(--bg3);
        border-radius: 8px;
        border-left: 3px solid var(--accent);
      }
      .sources {
        font-size: 0.75rem;
        color: var(--muted);
        margin-top: 16px;
        line-height: 1.8;
      }
    </style>
    """


def build_header(signals_data: dict, fred_data: dict) -> str:
    now_str = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
    rate = fred_data.get("latest_rate", signals_data.get("mortgage_rate", 7.0))
    trend = fred_data.get("trend_90d", "stable")
    trend_icon = {"rising": "↑", "falling": "↓", "stable": "→"}.get(trend, "→")
    trend_color = {"rising": "#ef4444", "falling": "#4ade80", "stable": "#9ca3af"}.get(trend, "#9ca3af")

    return f"""
    <div class="header">
      <div>
        <h1>RE Market Intelligence — Murrieta / Temecula / Menifee / Wildomar</h1>
        <div class="header-meta">Southwest Riverside County · ZIP codes 92562, 92563, 92590, 92591, 92592, 92584, 92585, 92586, 92595</div>
      </div>
      <div style="display:flex;gap:16px;align-items:center;flex-wrap:wrap">
        <div class="header-meta">Updated: {now_str}</div>
        <div class="rate-badge">
          30yr Fixed: <strong>{rate:.2f}%</strong>
          <span style="color:{trend_color};margin-left:4px">{trend_icon} {trend.title()}</span>
        </div>
      </div>
    </div>
    """


def build_kpi_cards(signals_data: dict, alerts_data: dict) -> str:
    zips = signals_data.get("zips", {})

    # Murrieta ZIPs: 92562, 92563
    murrieta_prices = [
        z["metrics"].get("median_sale_price")
        for z in zips.values()
        if z["zip_code"] in ("92562", "92563") and z["metrics"].get("median_sale_price")
    ]
    murrieta_avg = sum(murrieta_prices) / len(murrieta_prices) if murrieta_prices else None

    murrieta_mom = [
        z["derived"].get("price_momentum_4w_pct")
        for z in zips.values()
        if z["zip_code"] in ("92562", "92563") and z["derived"].get("price_momentum_4w_pct") is not None
    ]
    murrieta_mom_avg = sum(murrieta_mom) / len(murrieta_mom) if murrieta_mom else None

    # Temecula ZIPs: 92590, 92591, 92592
    temecula_prices = [
        z["metrics"].get("median_sale_price")
        for z in zips.values()
        if z["zip_code"] in ("92590", "92591", "92592") and z["metrics"].get("median_sale_price")
    ]
    temecula_avg = sum(temecula_prices) / len(temecula_prices) if temecula_prices else None

    temecula_mom = [
        z["derived"].get("price_momentum_4w_pct")
        for z in zips.values()
        if z["zip_code"] in ("92590", "92591", "92592") and z["derived"].get("price_momentum_4w_pct") is not None
    ]
    temecula_mom_avg = sum(temecula_mom) / len(temecula_mom) if temecula_mom else None

    # Avg DOM
    all_dom = [
        z["metrics"].get("median_dom")
        for z in zips.values()
        if z["metrics"].get("median_dom") is not None
    ]
    avg_dom = sum(all_dom) / len(all_dom) if all_dom else None

    # Budget listings (≤ $450K)
    total_budget = sum(z.get("budget_listings_count", 0) for z in zips.values())

    # Alerts count
    alert_count = alerts_data.get("summary", {}).get("total", 0)
    high_count = alerts_data.get("summary", {}).get("high", 0)

    # Market regime from conviction scores
    convictions = [z.get("conviction_score", 50) for z in zips.values()]
    avg_conviction = sum(convictions) / len(convictions) if convictions else 50
    if avg_conviction >= 65:
        regime = "Seller's Market"
        regime_color = "#ef4444"
    elif avg_conviction >= 45:
        regime = "Neutral Market"
        regime_color = "#9ca3af"
    else:
        regime = "Buyer's Market"
        regime_color = "#4ade80"

    def mom_html(val):
        if val is None:
            return '<span style="color:#9ca3af">N/A</span>'
        color = "#4ade80" if val >= 0 else "#ef4444"
        arrow = "↑" if val >= 0 else "↓"
        return f'<span style="color:{color}">{arrow} {abs(val):.1f}% MoM</span>'

    def alert_color():
        if high_count > 0:
            return "#ef4444"
        elif alert_count > 0:
            return "#f59e0b"
        return "#4ade80"

    budget_color = "#fbbf24" if total_budget > 0 else "#64748b"
    budget_sub = "condos/mfg ≤ $450K" if total_budget > 0 else "none in tracked ZIPs"

    return f"""
    <div class="kpi-row" style="grid-template-columns:repeat(6,1fr)">
      <div class="kpi-card">
        <div class="kpi-label">Murrieta Median Price</div>
        <div class="kpi-value">{fmt_price(murrieta_avg)}</div>
        <div class="kpi-sub">{mom_html(murrieta_mom_avg)}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Temecula Median Price</div>
        <div class="kpi-value">{fmt_price(temecula_avg)}</div>
        <div class="kpi-sub">{mom_html(temecula_mom_avg)}</div>
      </div>
      <div class="kpi-card" style="border-color:#854d0e">
        <div class="kpi-label" style="color:#f59e0b">🏢 Condos &amp; Mfg ≤ $450K</div>
        <div class="kpi-value" style="color:{budget_color}">{total_budget}</div>
        <div class="kpi-sub" style="color:var(--muted)">{budget_sub}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Avg Days on Market</div>
        <div class="kpi-value">{fmt_num(avg_dom, 0) if avg_dom else "N/A"}</div>
        <div class="kpi-sub" style="color:var(--muted)">combined avg across all ZIPs</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Active Alerts</div>
        <div class="kpi-value" style="color:{alert_color()}">{alert_count}</div>
        <div class="kpi-sub" style="color:var(--muted)">{high_count} high priority</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">Market Regime</div>
        <div class="kpi-value" style="color:{regime_color};font-size:1.1rem">{regime}</div>
        <div class="kpi-sub" style="color:var(--muted)">avg conviction: {avg_conviction:.0f}/100</div>
      </div>
    </div>
    """


def build_alerts_panel(alerts_data: dict) -> str:
    alerts = alerts_data.get("alerts", [])
    summary = alerts_data.get("summary", {"total": 0, "high": 0, "med": 0, "low": 0})

    if not alerts:
        alerts_html = '<div class="no-alerts">No active alerts at this time.</div>'
    else:
        rows = []
        for a in alerts:
            pri = a.get("priority", "LOW")
            color = PRIORITY_COLORS.get(pri, "#9ca3af")
            emoji = PRIORITY_EMOJI.get(pri, "⚪")
            zip_label = a.get("zip_code", "")
            area = a.get("area_name", "")
            atype = a.get("alert_type", "")
            msg = a.get("message", "")
            zip_display = f"{zip_label} · {area}" if zip_label and area else (zip_label or area)
            rows.append(f"""
            <div class="alert-item">
              <div class="alert-dot" style="background:{color}"></div>
              <div>
                <div class="alert-meta">{emoji} <span class="alert-type" style="color:{color}">{pri}</span> &nbsp;·&nbsp; {zip_display} &nbsp;·&nbsp; {atype}</div>
                <div class="alert-msg">{msg}</div>
              </div>
            </div>""")
        alerts_html = "\n".join(rows)

    total = summary.get("total", 0)
    high = summary.get("high", 0)
    med = summary.get("med", 0)
    low = summary.get("low", 0)
    summary_text = f"{total} total — <span style='color:#ef4444'>{high} high</span> · <span style='color:#f59e0b'>{med} med</span> · <span style='color:#22c55e'>{low} low</span>"

    return f"""
    <div class="alerts-panel">
      <div class="section-title">
        Watchlist Alerts &nbsp;
        <span style="font-size:0.8rem;font-weight:400;color:var(--muted)">{summary_text}</span>
      </div>
      {alerts_html}
    </div>
    """


def build_signal_table(signals_data: dict) -> str:
    zips = signals_data.get("zips", {})
    if not zips:
        return '<div style="color:var(--muted);padding:20px">No signal data available.</div>'

    # Sort by conviction descending
    sorted_zips = sorted(zips.values(), key=lambda z: z.get("conviction_score", 0), reverse=True)

    rows = []
    for z in sorted_zips:
        zip_code = z.get("zip_code", "")
        area = z.get("area_name", ZIP_NAMES.get(zip_code, ""))
        signal = z.get("market_signal", "NEUTRAL")
        badge = z.get("size_badge", "Hold")
        conviction = z.get("conviction_score", 0)
        m = z.get("metrics", {})
        d = z.get("derived", {})
        fc = z.get("forecast") or {}

        price = m.get("median_sale_price")
        dom = m.get("median_dom")
        cuts = m.get("price_drops_pct")
        inv = m.get("inventory")
        fc90 = fc.get("forecast_90d")
        pct_90 = fc.get("pct_change_90d")
        trend_dir = fc.get("trend_direction", "flat")
        mom = d.get("price_momentum_4w_pct")

        # Conviction bar
        conv_color = "#4ade80" if conviction >= 65 else ("#f59e0b" if conviction >= 45 else "#ef4444")
        conv_bar = f"""
        <div style="display:flex;align-items:center;gap:6px">
          <div style="width:60px;height:6px;background:#2a2f3d;border-radius:3px;overflow:hidden">
            <div style="width:{conviction}%;height:100%;background:{conv_color};border-radius:3px"></div>
          </div>
          <span style="font-size:0.82rem;font-weight:600;color:{conv_color}">{conviction:.0f}</span>
        </div>"""

        # Price with momentum
        if price:
            mom_str = ""
            if mom is not None:
                m_color = "#4ade80" if mom >= 0 else "#ef4444"
                m_arrow = "↑" if mom >= 0 else "↓"
                mom_str = f' <span style="color:{m_color};font-size:0.75rem">{m_arrow}{abs(mom):.1f}%</span>'
            price_html = f"{fmt_price(price)}{mom_str}"
        else:
            price_html = "N/A"

        # Forecast 90d
        if fc90 and pct_90 is not None:
            fc_color = "#4ade80" if pct_90 >= 0 else "#ef4444"
            fc_arrow = direction_arrow(trend_dir)
            fc_html = f'{fmt_price(fc90)} <span style="color:{fc_color};font-size:0.75rem">{fc_arrow}{abs(pct_90):.1f}%</span>'
        elif fc90:
            fc_html = fmt_price(fc90)
        else:
            fc_html = '<span style="color:var(--muted)">—</span>'

        # DOM with trend arrow
        dom_trend = d.get("dom_trend", "stable")
        dom_color = {"tightening": "#4ade80", "stable": "#9ca3af", "expanding": "#f59e0b"}.get(dom_trend, "#9ca3af")
        dom_icon = {"tightening": "↓", "stable": "→", "expanding": "↑"}.get(dom_trend, "→")
        dom_html = f'{fmt_num(dom)} <span style="color:{dom_color}">{dom_icon}</span>' if dom else "N/A"

        rows.append(f"""
        <tr>
          <td style="font-weight:700;color:#fff">{zip_code}</td>
          <td style="color:var(--muted)">{area}</td>
          <td>{signal_badge(signal)}</td>
          <td>{size_badge(badge)}</td>
          <td>{conv_bar}</td>
          <td>{price_html}</td>
          <td>{dom_html}</td>
          <td>{fmt_pct(cuts) if cuts is not None else "N/A"}</td>
          <td>{fmt_num(inv) if inv else "N/A"}</td>
          <td>{fc_html}</td>
          <td style="color:var(--muted)">{direction_arrow(trend_dir)}</td>
        </tr>""")

    return f"""
    <div class="signal-table-wrap">
      <div style="padding:16px 20px 0">
        <div class="section-title">Ranked Market Signal Table</div>
      </div>
      <table>
        <thead>
          <tr>
            <th>ZIP</th>
            <th>Area</th>
            <th>Signal</th>
            <th>Position</th>
            <th>Conviction</th>
            <th>Median Price</th>
            <th>DOM</th>
            <th>Price Cuts</th>
            <th>Inventory</th>
            <th>Forecast 90d</th>
            <th>Trend</th>
          </tr>
        </thead>
        <tbody>
          {"".join(rows)}
        </tbody>
      </table>
    </div>
    """


def build_neighborhood_cards(signals_data: dict) -> str:
    zips = signals_data.get("zips", {})
    if not zips:
        return ""

    sorted_zips = sorted(zips.values(), key=lambda z: z.get("conviction_score", 0), reverse=True)
    cards = []

    for z in sorted_zips:
        zip_code = z.get("zip_code", "")
        area = z.get("area_name", ZIP_NAMES.get(zip_code, ""))
        signal = z.get("market_signal", "NEUTRAL")
        conviction = z.get("conviction_score", 0)
        m = z.get("metrics", {})
        d = z.get("derived", {})
        fc = z.get("forecast") or {}
        rate = z.get("mortgage_rate", 7.0)
        commentary = z.get("ai_commentary", "")

        price = m.get("median_sale_price")
        dom = m.get("median_dom")
        stl = m.get("sale_to_list_ratio")
        inv = m.get("inventory")
        cuts = m.get("price_drops_pct")
        mom = d.get("price_momentum_4w_pct")
        dom_trend = d.get("dom_trend", "stable")

        fc90 = fc.get("forecast_90d")
        pct_90 = fc.get("pct_change_90d")
        lower = fc.get("lower_bound_90d")
        upper = fc.get("upper_bound_90d")
        trend_dir = fc.get("trend_direction", "flat")

        # Price + MoM
        price_html = fmt_price(price)
        if mom is not None:
            m_color = "#4ade80" if mom >= 0 else "#ef4444"
            m_arrow = "↑" if mom >= 0 else "↓"
            mom_html = f'<span style="color:{m_color}">{m_arrow} {abs(mom):.1f}%</span>'
        else:
            mom_html = ""

        # DOM trend color
        dom_color = {"tightening": "#4ade80", "stable": "#9ca3af", "expanding": "#f59e0b"}.get(dom_trend, "#9ca3af")
        dom_icon = {"tightening": "↓", "stable": "→", "expanding": "↑"}.get(dom_trend, "→")

        # Conviction bar
        conv_color = "#4ade80" if conviction >= 65 else ("#f59e0b" if conviction >= 45 else "#ef4444")

        # STL display
        stl_pct = f"{stl*100:.1f}%" if stl is not None else "N/A"
        stl_color = "#4ade80" if stl and stl >= 1.0 else ("#f59e0b" if stl and stl >= 0.97 else "#ef4444")

        # Forecast
        if fc90 and pct_90 is not None:
            fc_color = "#4ade80" if pct_90 >= 0 else "#ef4444"
            fc_arrow = direction_arrow(trend_dir)
            fc_html = f'{fmt_price(fc90)} <span style="color:{fc_color}">({fc_arrow} {pct_90:+.1f}%)</span>'
            range_html = f'{fmt_price(lower)} – {fmt_price(upper)}' if lower and upper else "N/A"
        else:
            fc_html = "N/A"
            range_html = "N/A"

        commentary_html = f'<div class="nb-commentary">{commentary}</div>' if commentary else ""

        cards.append(f"""
        <div class="nb-card">
          <div class="nb-card-header">
            <div>
              <div class="nb-card-title">{area}</div>
              <div class="nb-card-zip">ZIP {zip_code}</div>
            </div>
            {signal_badge(signal)}
          </div>
          <div style="margin:4px 0 8px">
            <div style="display:flex;align-items:center;gap:6px;margin-bottom:4px">
              <div style="width:100%;height:5px;background:#2a2f3d;border-radius:3px;overflow:hidden">
                <div style="width:{conviction}%;height:100%;background:{conv_color};border-radius:3px"></div>
              </div>
              <span style="font-size:0.78rem;color:{conv_color};white-space:nowrap">{conviction:.0f}/100</span>
            </div>
            <div style="font-size:0.72rem;color:var(--muted)">conviction score</div>
          </div>
          <div class="nb-metric-row">
            <span class="nb-label">Median Sale Price</span>
            <span class="nb-value">{price_html} {mom_html}</span>
          </div>
          <div class="nb-metric-row">
            <span class="nb-label">Days on Market</span>
            <span class="nb-value" style="color:{dom_color}">{fmt_num(dom)} {dom_icon}</span>
          </div>
          <div class="nb-metric-row">
            <span class="nb-label">Sale-to-List Ratio</span>
            <span class="nb-value" style="color:{stl_color}">{stl_pct}</span>
          </div>
          <div class="nb-metric-row">
            <span class="nb-label">Active Inventory</span>
            <span class="nb-value">{fmt_num(inv) if inv else "N/A"}</span>
          </div>
          <div class="nb-metric-row">
            <span class="nb-label">Price Cuts</span>
            <span class="nb-value">{fmt_pct(cuts) if cuts is not None else "N/A"}</span>
          </div>
          <div class="nb-metric-row">
            <span class="nb-label">90-Day Forecast</span>
            <span class="nb-value">{fc_html}</span>
          </div>
          <div class="nb-metric-row">
            <span class="nb-label">Forecast Range</span>
            <span class="nb-value" style="color:var(--muted);font-size:0.8rem">{range_html}</span>
          </div>
          <div class="nb-metric-row">
            <span class="nb-label">30yr Rate</span>
            <span class="nb-value" style="color:var(--muted)">{rate:.2f}%</span>
          </div>
          {commentary_html}
        </div>""")

    return f"""
    <div class="section-title">Neighborhood Cards</div>
    <div class="cards-grid">{"".join(cards)}</div>
    """


def build_forecast_chart_section(signals_data: dict) -> str:
    zips = signals_data.get("zips", {})
    if not any(z.get("forecast") for z in zips.values()):
        return ""

    blocks = []
    for zip_code, z in sorted(zips.items()):
        fc = z.get("forecast")
        if not fc:
            continue

        area = z.get("area_name", ZIP_NAMES.get(zip_code, ""))
        current = fc.get("current_price", 0)
        f30 = fc.get("forecast_30d", current)
        f60 = fc.get("forecast_60d", current)
        f90 = fc.get("forecast_90d", current)
        lower = fc.get("lower_bound_90d", f90 * 0.96)
        upper = fc.get("upper_bound_90d", f90 * 1.04)
        pct_change = fc.get("pct_change_90d", 0)
        trend_dir = fc.get("trend_direction", "flat")

        # Compute bar heights as % of max for visual scale
        all_vals = [v for v in [current, f30, f60, f90, upper] if v and v > 0]
        if not all_vals:
            continue
        max_val = max(all_vals)
        min_val = min(current * 0.94, lower or current * 0.94)
        val_range = max(max_val - min_val, 1)

        def bar_height(val):
            if not val:
                return 10
            return max(5, min(95, int((val - min_val) / val_range * 80 + 10)))

        current_h = bar_height(current)
        f30_h = bar_height(f30)
        f60_h = bar_height(f60)
        f90_h = bar_height(f90)
        lower_h = bar_height(lower)
        upper_h = bar_height(upper)

        fc_color = "#4ade80" if pct_change >= 0 else "#ef4444"
        trend_icon = direction_arrow(trend_dir)

        # SVG inline forecast visualization
        svg_w = 400
        svg_h = 120
        bar_w = 50
        padding = 30

        def x_pos(idx):
            return padding + idx * (svg_w - 2 * padding) // 3

        def y_pos(val):
            if not val:
                return svg_h - 20
            pct = (val - min_val) / val_range
            return int(svg_h - 20 - pct * (svg_h - 40))

        # Points for line
        p0 = (x_pos(0), y_pos(current))
        p1 = (x_pos(1), y_pos(f30))
        p2 = (x_pos(2), y_pos(f60))
        p3 = (svg_w - padding, y_pos(f90))

        lower_y = y_pos(lower)
        upper_y = y_pos(upper)

        line_color = "#4ade80" if pct_change >= 0 else "#ef4444"
        band_opacity = "0.12"

        svg = f"""
        <svg width="100%" viewBox="0 0 {svg_w} {svg_h}" preserveAspectRatio="xMidYMid meet"
             style="overflow:visible;max-width:500px">
          <defs>
            <linearGradient id="bandGrad_{zip_code}" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stop-color="{line_color}" stop-opacity="{band_opacity}"/>
              <stop offset="100%" stop-color="{line_color}" stop-opacity="0.02"/>
            </linearGradient>
          </defs>
          <!-- Confidence band -->
          <polygon
            points="{p0[0]},{upper_y} {p3[0]},{upper_y} {p3[0]},{lower_y} {p0[0]},{lower_y}"
            fill="url(#bandGrad_{zip_code})" stroke="none"/>
          <!-- Grid lines -->
          <line x1="{padding}" y1="10" x2="{padding}" y2="{svg_h-20}" stroke="#2a2f3d" stroke-width="1"/>
          <line x1="{p1[0]}" y1="10" x2="{p1[0]}" y2="{svg_h-20}" stroke="#2a2f3d" stroke-width="1" stroke-dasharray="3"/>
          <line x1="{p2[0]}" y1="10" x2="{p2[0]}" y2="{svg_h-20}" stroke="#2a2f3d" stroke-width="1" stroke-dasharray="3"/>
          <line x1="{p3[0]}" y1="10" x2="{p3[0]}" y2="{svg_h-20}" stroke="#2a2f3d" stroke-width="1"/>
          <!-- Forecast line -->
          <polyline
            points="{p0[0]},{p0[1]} {p1[0]},{p1[1]} {p2[0]},{p2[1]} {p3[0]},{p3[1]}"
            fill="none" stroke="{line_color}" stroke-width="2" stroke-linejoin="round"/>
          <!-- Data points -->
          <circle cx="{p0[0]}" cy="{p0[1]}" r="4" fill="{line_color}" opacity="0.8"/>
          <circle cx="{p1[0]}" cy="{p1[1]}" r="3" fill="{line_color}" opacity="0.6"/>
          <circle cx="{p2[0]}" cy="{p2[1]}" r="3" fill="{line_color}" opacity="0.6"/>
          <circle cx="{p3[0]}" cy="{p3[1]}" r="4" fill="{line_color}"/>
          <!-- Labels -->
          <text x="{p0[0]}" y="{svg_h-6}" font-size="9" fill="#64748b" text-anchor="middle">Now</text>
          <text x="{p1[0]}" y="{svg_h-6}" font-size="9" fill="#64748b" text-anchor="middle">30d</text>
          <text x="{p2[0]}" y="{svg_h-6}" font-size="9" fill="#64748b" text-anchor="middle">60d</text>
          <text x="{p3[0]}" y="{svg_h-6}" font-size="9" fill="#64748b" text-anchor="middle">90d</text>
          <!-- Price labels -->
          <text x="{p0[0]}" y="{p0[1]-8}" font-size="9" fill="#94a3b8" text-anchor="middle">{fmt_price(current)}</text>
          <text x="{p3[0]}" y="{p3[1]-8}" font-size="9" fill="{line_color}" text-anchor="middle">{fmt_price(f90)}</text>
        </svg>"""

        blocks.append(f"""
        <div class="forecast-zip-block">
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:8px;flex-wrap:wrap;gap:8px">
            <div class="forecast-zip-title">{zip_code} — {area}</div>
            <div style="font-size:0.82rem;color:{fc_color}">
              {trend_icon} {pct_change:+.1f}% in 90 days &nbsp;|&nbsp;
              Range: {fmt_price(lower)} – {fmt_price(upper)}
            </div>
          </div>
          <div style="padding:8px 0">{svg}</div>
          <div class="fc-note">Confidence band = 80% prediction interval. Based on {fc.get("data_points", "?")} weekly observations.</div>
        </div>""")

    if not blocks:
        return ""

    return f"""
    <div class="forecast-section">
      <div class="section-title">Prophet Forecast Charts — 90-Day Price Outlook</div>
      {"".join(blocks)}
    </div>
    """


def build_area_comparison(signals_data: dict) -> str:
    zips = signals_data.get("zips", {})
    if not zips:
        return ""

    def area_stats(zip_list: list[str]) -> dict:
        area_zips = [zips[z] for z in zip_list if z in zips]
        if not area_zips:
            return {}

        convictions = [z.get("conviction_score", 0) for z in area_zips]
        prices = [z["metrics"].get("median_sale_price") for z in area_zips if z["metrics"].get("median_sale_price")]
        doms = [z["metrics"].get("median_dom") for z in area_zips if z["metrics"].get("median_dom")]
        strong_buy = sum(1 for z in area_zips if z.get("market_signal") in ("STRONG BUY WINDOW", "BUY WINDOW"))
        cooling = sum(1 for z in area_zips if z.get("market_signal") in ("COOLING", "STRONG COOLING"))

        # Affordability index average
        affords = [z["derived"].get("affordability_index") for z in area_zips if z["derived"].get("affordability_index")]

        return {
            "avg_conviction": round(sum(convictions) / len(convictions), 1) if convictions else None,
            "avg_price": round(sum(prices) / len(prices), 0) if prices else None,
            "avg_dom": round(sum(doms) / len(doms), 1) if doms else None,
            "strong_buy": strong_buy,
            "cooling": cooling,
            "avg_affordability": round(sum(affords) / len(affords), 1) if affords else None,
        }

    murrieta = area_stats(["92562", "92563"])
    temecula = area_stats(["92590", "92591", "92592"])
    menifee_wildomar = area_stats(["92584", "92585", "92586", "92595"])

    def stat_cell(val, fmt_fn=str, up_is_good=True, compare=None):
        if val is None:
            return '<td style="color:var(--muted);text-align:right">N/A</td>'
        formatted = fmt_fn(val)
        if compare is not None:
            if val > compare:
                color = "#4ade80" if up_is_good else "#ef4444"
            elif val < compare:
                color = "#ef4444" if up_is_good else "#4ade80"
            else:
                color = "#9ca3af"
            return f'<td style="text-align:right;color:{color};font-weight:600">{formatted}</td>'
        return f'<td style="text-align:right">{formatted}</td>'

    rows_data = [
        ("Avg Conviction Score", "avg_conviction", lambda v: f"{v:.1f}/100", True),
        ("Avg Median Price", "avg_price", fmt_price, None),
        ("Avg Days on Market", "avg_dom", lambda v: f"{v:.1f} days", False),
        ("Buy Signals", "strong_buy", str, True),
        ("Cooling Signals", "cooling", str, False),
        ("Avg Affordability Index", "avg_affordability", lambda v: f"{v:.1f}", True),
    ]

    table_rows = []
    for label, key, fmt_fn, up_is_good in rows_data:
        m_val = murrieta.get(key)
        t_val = temecula.get(key)
        mw_val = menifee_wildomar.get(key)
        m_compare = t_val if up_is_good is not None else None
        t_compare = m_val if up_is_good is not None else None
        mw_compare = m_val if up_is_good is not None else None
        table_rows.append(f"""
        <tr>
          <td style="color:var(--muted)">{label}</td>
          {stat_cell(m_val, fmt_fn, up_is_good, m_compare)}
          {stat_cell(t_val, fmt_fn, up_is_good, t_compare)}
          {stat_cell(mw_val, fmt_fn, up_is_good, mw_compare)}
        </tr>""")

    return f"""
    <div class="comparison-table">
      <div style="padding:16px 20px 0">
        <div class="section-title">Sector Summary — Murrieta vs Temecula vs Menifee &amp; Wildomar</div>
      </div>
      <table style="min-width:auto">
        <thead>
          <tr>
            <th>Metric</th>
            <th style="text-align:right">Murrieta<br><span style="font-weight:400;font-size:0.7rem">(92562, 92563)</span></th>
            <th style="text-align:right">Temecula<br><span style="font-weight:400;font-size:0.7rem">(92590, 92591, 92592)</span></th>
            <th style="text-align:right">Menifee &amp; Wildomar<br><span style="font-weight:400;font-size:0.7rem">(92584, 92585, 92586, 92595)</span></th>
          </tr>
        </thead>
        <tbody>{"".join(table_rows)}</tbody>
      </table>
    </div>
    """


def build_sparkline(rates_history: list[dict], weeks: int = 8) -> str:
    """Build an inline SVG sparkline from rate history."""
    if not rates_history or len(rates_history) < 2:
        return ""

    recent = rates_history[-weeks:]
    values = [float(r["rate_pct"]) for r in recent if r.get("rate_pct")]
    dates = [r.get("date", "") for r in recent]

    if len(values) < 2:
        return ""

    min_v = min(values) - 0.1
    max_v = max(values) + 0.1
    v_range = max(max_v - min_v, 0.01)

    w, h = 200, 32
    n = len(values)
    pts = []
    for i, v in enumerate(values):
        x = int(i / (n - 1) * w)
        y = int(h - (v - min_v) / v_range * h)
        pts.append(f"{x},{y}")

    trend_color = "#ef4444" if values[-1] > values[0] else "#4ade80"
    last_date = dates[-1] if dates else ""
    last_val = values[-1]

    return f"""
    <div class="sparkline-row">
      <div class="sparkline-label">30yr Rate</div>
      <svg class="sparkline-svg" viewBox="0 0 {w} {h}" preserveAspectRatio="none">
        <polyline points="{' '.join(pts)}" fill="none" stroke="{trend_color}" stroke-width="2" stroke-linejoin="round"/>
        <circle cx="{int((n-1)/(n-1)*w)}" cy="{int(h - (last_val - min_v)/v_range*h)}" r="3" fill="{trend_color}"/>
      </svg>
      <div class="spark-val">{last_val:.2f}%</div>
    </div>
    <div style="font-size:0.72rem;color:var(--muted);margin-top:2px;margin-left:88px">
      {dates[0] if dates else ""} – {last_date} (last {len(values)} weeks)
    </div>
    """


BUDGET_CAP = 450_000


def build_budget_watch_panel(signals_data: dict) -> str:
    """
    Budget Watch panel with:
      · ZIP filter tabs (All / per-ZIP)
      · Investment analysis per listing (mortgage, est. rent, cash flow, verdict)
    """
    zips            = signals_data.get("zips", {})
    mortgage_rate   = float(signals_data.get("mortgage_rate", 7.0))
    sorted_zips     = sorted(zips.values(), key=lambda z: z.get("conviction_score", 0), reverse=True)
    total_budget_count = sum(z.get("budget_listings_count", 0) for z in zips.values())

    TYPE_COLORS = {
        "Single Family": ("#1e3a5f", "#60a5fa"),
        "Condo":         ("#3b1f5e", "#c084fc"),
        "Townhouse":     ("#1a4731", "#4ade80"),
        "Manufactured":  ("#4a2c00", "#fb923c"),
        "Multi-Family":  ("#1e3a5f", "#38bdf8"),
        "Apartment":     ("#3a1a40", "#e879f9"),
    }
    DEFAULT_TYPE_COLOR = ("#2a2a2a", "#9ca3af")

    def type_tag(ht: str) -> str:
        bg, fg = TYPE_COLORS.get(ht, DEFAULT_TYPE_COLOR)
        return f'<span class="budget-type-tag" style="background:{bg};color:{fg}">{ht}</span>'

    def type_chip(ht: str, cnt: int) -> str:
        bg, fg = TYPE_COLORS.get(ht, DEFAULT_TYPE_COLOR)
        return f'<span class="budget-type-chip" style="background:{bg};color:{fg}">{ht}: {cnt}</span>'

    # Global type breakdown across all ZIPs
    global_types: dict[str, int] = {}
    for z in zips.values():
        for t, c in z.get("budget_by_type", {}).items():
            global_types[t] = global_types.get(t, 0) + c

    type_chips_html = ""
    if global_types:
        type_chips_html = (
            '<div class="budget-type-breakdown">'
            + "".join(type_chip(t, c) for t, c in sorted(global_types.items(), key=lambda x: -x[1]))
            + "</div>"
        )

    # ── ZIP filter tabs ───────────────────────────────────────────────────────
    tabs_html = '<div class="budget-tabs">'
    tabs_html += (
        f'<button class="budget-tab budget-tab-active" onclick="budgetFilter(\'all\',this)">'
        f'All ZIPs <span class="budget-tab-count">{total_budget_count}</span></button>'
    )
    for z in sorted_zips:
        zc   = z.get("zip_code", "")
        zn   = z.get("area_name", ZIP_NAMES.get(zc, zc))
        zcnt = z.get("budget_listings_count", 0)
        short = zn.split()[-1] if zn else zc   # "West", "East", etc.
        tabs_html += (
            f'<button class="budget-tab" onclick="budgetFilter(\'{zc}\',this)">'
            f'{zc} · {short} <span class="budget-tab-count">{zcnt}</span></button>'
        )
    tabs_html += "</div>"

    # ── Listing cards per ZIP ─────────────────────────────────────────────────
    zip_sections = []
    for z in sorted_zips:
        zip_code = z.get("zip_code", "")
        area     = z.get("area_name", ZIP_NAMES.get(zip_code, ""))
        signal   = z.get("market_signal", "NEUTRAL")
        listings = z.get("budget_listings", [])
        count    = z.get("budget_listings_count", 0)

        sig_bg, sig_fg = SIGNAL_COLORS.get(signal, ("#3a3a3a", "#9ca3af"))
        sig_badge = (
            f'<span style="background:{sig_bg};color:{sig_fg};padding:2px 8px;'
            f'border-radius:4px;font-size:0.72rem;font-weight:700">{signal}</span>'
        )

        if count == 0:
            cards_html = (
                f'<div class="budget-empty">No condos or manufactured homes ≤ ${BUDGET_CAP:,} '
                'found — run Zillow API to refresh.</div>'
            )
        else:
            cards = []
            for listing in listings:
                price     = listing.get("price", 0)
                address   = listing.get("address", "Unknown address")
                beds      = listing.get("beds")
                baths     = listing.get("baths")
                sqft      = listing.get("sqft")
                dom       = listing.get("dom")
                home_type = listing.get("home_type", "Other")
                zpid      = listing.get("zpid")

                beds_s  = f"{beds} bd"        if beds  else "—"
                baths_s = f"{baths:.1f} ba"   if baths else "—"
                sqft_s  = f"{sqft:,} sqft"    if sqft  else "—"
                dom_s   = f"{dom}d on market" if dom is not None else ""

                zillow_url = f"https://www.zillow.com/homes/{zpid}_zpid/" if zpid else ""
                maps_url   = f"https://maps.google.com/?q={address.replace(' ', '+')},+{zip_code}"
                addr_html  = (
                    f'<a href="{zillow_url}" target="_blank" class="budget-card-addr">{address}</a>'
                    if zillow_url
                    else f'<span class="budget-card-addr">{address}</span>'
                )
                quick_links = (
                    f'<div style="padding:6px 14px 10px;display:flex;gap:8px;border-top:1px solid #2a2f3d">'
                    f'{"<a href=\"" + zillow_url + "\" target=\"_blank\" style=\"font-size:0.72rem;padding:3px 10px;border-radius:4px;background:#1e3a5f;color:#60a5fa;text-decoration:none\">Zillow ↗</a>" if zillow_url else ""}'
                    f'<a href="{maps_url}" target="_blank" style="font-size:0.72rem;padding:3px 10px;border-radius:4px;background:#1a3a2a;color:#4ade80;text-decoration:none">📍 Google Maps ↗</a>'
                    f'</div>'
                )

                # ── Investment analysis ───────────────────────────────────────
                inv = compute_investment_analysis(price, beds, home_type, mortgage_rate)
                if inv:
                    cf     = inv["cash_flow"]
                    cf_color = inv["v_color"]
                    cf_sign  = "+" if cf >= 0 else "-"
                    cf_s     = f"{cf_sign}${abs(cf):,.0f}/mo"
                    invest_html = f"""
                  <div class="invest-panel">
                    <div class="invest-grid">
                      <div class="invest-item">
                        <span class="invest-lbl">Down Payment (20%)</span>
                        <span class="invest-val">${inv['down']:,.0f}</span>
                      </div>
                      <div class="invest-item">
                        <span class="invest-lbl">Monthly Mortgage</span>
                        <span class="invest-val">${inv['mortgage']:,.0f}/mo</span>
                      </div>
                      <div class="invest-item">
                        <span class="invest-lbl">Tax + Insurance</span>
                        <span class="invest-val">${inv['tax_ins']:,.0f}/mo</span>
                      </div>
                      <div class="invest-item">
                        <span class="invest-lbl">Est. Market Rent</span>
                        <span class="invest-val invest-rent">${inv['est_rent']:,}/mo</span>
                      </div>
                      <div class="invest-item">
                        <span class="invest-lbl">Gross Rental Yield</span>
                        <span class="invest-val">{inv['gross_yield']:.1f}%</span>
                      </div>
                      <div class="invest-item">
                        <span class="invest-lbl">Net Cash Flow</span>
                        <span class="invest-val" style="color:{cf_color};font-size:0.95rem;font-weight:700">{cf_s}</span>
                      </div>
                    </div>
                    <div class="invest-verdict-row">
                      <span class="invest-verdict" style="background:{inv['v_bg']};color:{inv['v_color']}">{inv['verdict']}</span>
                      <span class="invest-note">@ {mortgage_rate:.2f}% rate · 20% down · 5% vacancy · 1% maintenance reserve</span>
                    </div>
                  </div>"""
                else:
                    invest_html = ""

                cards.append(f"""
              <div class="budget-card">
                <div class="budget-card-top">
                  {addr_html}
                  <span class="budget-card-price">${price:,}</span>
                </div>
                <div class="budget-card-meta">
                  {type_tag(home_type)}
                  {beds_s} · {baths_s} · {sqft_s}
                  {f'<span class="budget-dom">{dom_s}</span>' if dom_s else ''}
                </div>
                {invest_html}
                {quick_links}
              </div>""")
            cards_html = "".join(cards)

        zip_sections.append(f"""
        <div class="budget-zip-section" data-zip="{zip_code}">
          <div class="budget-zip-label">
            {zip_code} — {area} &nbsp; {sig_badge}
            &nbsp;<span style="color:#94a3b8;font-weight:400;text-transform:none">
              {count} listing{'s' if count != 1 else ''} ≤ ${BUDGET_CAP:,}
            </span>
          </div>
          {cards_html}
        </div>""")

    # ── JS for tab filtering ──────────────────────────────────────────────────
    js = """<script>
function budgetFilter(zip, btn) {
  document.querySelectorAll('.budget-tab').forEach(function(b) {
    b.classList.remove('budget-tab-active');
  });
  btn.classList.add('budget-tab-active');
  document.querySelectorAll('.budget-zip-section').forEach(function(sec) {
    sec.style.display = (zip === 'all' || sec.dataset.zip === zip) ? '' : 'none';
  });
}
</script>"""

    # Always show tabs and ZIP sections (empty message per ZIP if no listings)
    if total_budget_count == 0:
        no_data_note = (
            '<div style="color:#64748b;font-style:italic;padding:10px 0 4px;font-size:0.82rem">'
            'Watching for <strong style="color:#c084fc">Condos</strong> and '
            '<strong style="color:#fb923c">Manufactured Homes</strong> '
            f'at or under ${BUDGET_CAP:,} across all 5 ZIPs. '
            'Run <code style="background:#1e2230;padding:1px 5px;border-radius:3px">'
            'python scripts\\run_re.py --skip-fred</code> to pull live Zillow data.'
            '</div>'
        )
        panel_body = type_chips_html + tabs_html + no_data_note + "".join(zip_sections)
    else:
        panel_body = type_chips_html + tabs_html + "".join(zip_sections)

    return f"""
    {js}
    <div class="budget-panel">
      <div class="budget-header">
        <div class="budget-title">
          🏢 Budget Watch — Condos &amp; Manufactured Homes · ${BUDGET_CAP:,} or Under
        </div>
        <span class="budget-count-badge">{total_budget_count} active listing{'s' if total_budget_count != 1 else ''}</span>
      </div>
      {panel_body}
    </div>
    """


def build_map_section(signals_data: dict) -> str:
    """
    Interactive Leaflet map (OpenStreetMap tiles, no API key needed).
    Shows:
      · ZIP area markers with signal / median price popup
      · Budget listing markers (gold pins) with address + investment verdict
      · Filter buttons: All Areas | Murrieta | Temecula | Budget Listings
    """
    zips          = signals_data.get("zips", {})
    mortgage_rate = float(signals_data.get("mortgage_rate", 7.0))

    SIGNAL_MARKER_COLOR = {
        "STRONG BUY WINDOW": "#4ade80",
        "BUY WINDOW":        "#86efac",
        "NEUTRAL":           "#9ca3af",
        "WATCH":             "#fb923c",
        "COOLING":           "#f87171",
        "STRONG COOLING":    "#ef4444",
    }

    # ── Build JS arrays for map data ─────────────────────────────────────────
    # ZIP area markers
    zip_markers_js = []
    for zc, (lat, lng) in ZIP_COORDS.items():
        z      = zips.get(zc, {})
        name   = ZIP_NAMES.get(zc, zc)
        signal = z.get("market_signal", "N/A")
        conv   = z.get("conviction_score", 0)
        price  = z.get("metrics", {}).get("median_sale_price")
        dom    = z.get("metrics", {}).get("median_dom")
        price_s = f"${price:,.0f}" if price else "N/A"
        dom_s   = f"{dom:.0f} days" if dom else "N/A"
        color   = SIGNAL_MARKER_COLOR.get(signal, "#9ca3af")
        city    = ZIP_CITY.get(zc, "Other")
        zip_markers_js.append(
            f'{{lat:{lat},lng:{lng},zip:"{zc}",name:"{name}",city:"{city}",'
            f'signal:"{signal}",conv:{conv},price:"{price_s}",dom:"{dom_s}",color:"{color}"}}'
        )

    # Budget listing markers
    listing_markers_js = []
    for zc, (lat_base, lng_base) in ZIP_COORDS.items():
        z        = zips.get(zc, {})
        listings = z.get("budget_listings", [])
        for i, lst in enumerate(listings):
            price     = lst.get("price", 0)
            address   = (lst.get("address") or "Unknown").replace('"', "'")
            beds      = lst.get("beds")
            baths     = lst.get("baths")
            sqft      = lst.get("sqft")
            home_type = lst.get("home_type", "Other")
            dom       = lst.get("dom")
            zpid      = lst.get("zpid", "")
            city      = ZIP_CITY.get(zc, "Other")

            # Scatter pins slightly so they don't all overlap
            import math as _math
            angle = (i / max(len(listings), 1)) * 2 * _math.pi
            lat   = lat_base + 0.005 * _math.sin(angle)
            lng   = lng_base + 0.005 * _math.cos(angle)

            beds_s  = f"{beds} bd"      if beds  else "—"
            baths_s = f"{baths:.1f} ba" if baths else "—"
            sqft_s  = f"{sqft:,} sqft"  if sqft  else ""
            dom_s   = f"{dom}d"         if dom is not None else ""

            inv = compute_investment_analysis(price, beds, home_type, mortgage_rate)
            cf_s    = ""
            verdict = ""
            v_color = "#9ca3af"
            v_bg    = "#2a2a2a"
            if inv:
                cf  = inv["cash_flow"]
                cf_s    = f"{'+'if cf>=0 else '-'}${abs(cf):,.0f}/mo cash flow"
                verdict = inv["verdict"]
                v_color = inv["v_color"]
                v_bg    = inv["v_bg"]

            zillow_url = f"https://www.zillow.com/homes/{zpid}_zpid/" if zpid else ""
            maps_url   = f"https://maps.google.com/?q={address.replace(' ', '+')},+{zc}"

            listing_markers_js.append(
                f'{{lat:{lat:.5f},lng:{lng:.5f},zip:"{zc}",city:"{city}",'
                f'price:"${price:,}",addr:"{address}",beds:"{beds_s}",'
                f'baths:"{baths_s}",sqft:"{sqft_s}",type:"{home_type}",'
                f'dom:"{dom_s}",cf:"{cf_s}",verdict:"{verdict}",'
                f'vcolor:"{v_color}",vbg:"{v_bg}",'
                f'zillowUrl:"{zillow_url}",mapsUrl:"{maps_url}"}}'
            )

    zip_markers_json    = "[" + ",".join(zip_markers_js)    + "]"
    listing_markers_json = "[" + ",".join(listing_markers_js) + "]"

    budget_count = sum(z.get("budget_listings_count", 0) for z in zips.values())

    return f"""
    <div class="map-section">
      <div class="section-title">📍 Area Map — Murrieta · Temecula · Menifee · Wildomar</div>
      <div class="map-controls">
        <button class="map-filter-btn active" id="mapbtn-all"       onclick="mapFilter('all')">All Areas</button>
        <button class="map-filter-btn"         id="mapbtn-murrieta" onclick="mapFilter('Murrieta')">Murrieta (92562, 92563)</button>
        <button class="map-filter-btn"         id="mapbtn-temecula" onclick="mapFilter('Temecula')">Temecula (92590–92592)</button>
        <button class="map-filter-btn"         id="mapbtn-menifee"  onclick="mapFilter('Menifee')">Menifee (92584–92586)</button>
        <button class="map-filter-btn"         id="mapbtn-wildomar" onclick="mapFilter('Wildomar')">Wildomar (92595)</button>
        <button class="map-filter-btn"         id="mapbtn-listings" onclick="mapFilter('listings')">
          💰 Budget Listings <span style="background:rgba(0,0,0,0.3);border-radius:8px;padding:0 5px;font-size:0.7rem">{budget_count}</span>
        </button>
      </div>
      <div id="re-map"></div>
      <div class="map-legend">
        <span class="map-legend-item"><span class="map-dot" style="background:#4ade80"></span>Strong Buy Window</span>
        <span class="map-legend-item"><span class="map-dot" style="background:#86efac"></span>Buy Window</span>
        <span class="map-legend-item"><span class="map-dot" style="background:#9ca3af"></span>Neutral</span>
        <span class="map-legend-item"><span class="map-dot" style="background:#fb923c"></span>Watch</span>
        <span class="map-legend-item"><span class="map-dot" style="background:#fbbf24"></span>💰 Budget Listing ≤ $450K</span>
        <span style="color:#475569;margin-left:auto">Tiles © OpenStreetMap contributors</span>
      </div>
    </div>

    <!-- Leaflet map library (OpenStreetMap — no API key required) -->
    <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"/>
    <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
    <script>
    (function() {{
      var zipData     = {zip_markers_json};
      var lstData     = {listing_markers_json};
      var zipLayers   = [];
      var lstLayers   = [];
      var currentFilter = 'all';

      // Init map centred between Murrieta and Temecula
      var map = L.map('re-map', {{zoomControl:true}}).setView([33.530, -117.175], 12);
      L.tileLayer('https://{{s}}.tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png', {{
        maxZoom: 18,
        attribution: '© OpenStreetMap'
      }}).addTo(map);

      // ── ZIP area markers ──────────────────────────────────────────────────
      function makeZipIcon(color) {{
        return L.divIcon({{
          className: '',
          html: '<div style="width:20px;height:20px;border-radius:50%;background:' + color +
                ';border:3px solid #fff;box-shadow:0 2px 8px rgba(0,0,0,0.6)"></div>',
          iconSize: [20,20], iconAnchor: [10,10]
        }});
      }}

      zipData.forEach(function(z) {{
        var popup = '<div style="min-width:180px">' +
          '<div style="font-weight:700;font-size:1rem;color:#fff">' + z.name + '</div>' +
          '<div style="font-size:0.75rem;color:#94a3b8;margin:2px 0 8px">ZIP ' + z.zip + ' · ' + z.city + '</div>' +
          '<div class="map-popup-row">📊 Signal: <strong style="color:' + z.color + '">' + z.signal + '</strong></div>' +
          '<div class="map-popup-row">💯 Conviction: ' + z.conv + '/100</div>' +
          '<div class="map-popup-row">💵 Median Price: ' + z.price + '</div>' +
          '<div class="map-popup-row">📅 Days on Market: ' + z.dom + '</div>' +
          '</div>';
        var marker = L.marker([z.lat, z.lng], {{icon: makeZipIcon(z.color), zIndexOffset: 100}})
          .bindPopup(popup, {{maxWidth:240}});
        marker._city = z.city;
        marker._type = 'zip';
        zipLayers.push(marker);
        marker.addTo(map);
      }});

      // ── Budget listing markers ────────────────────────────────────────────
      function makeListingIcon() {{
        return L.divIcon({{
          className: '',
          html: '<div style="background:#fbbf24;color:#000;font-size:10px;font-weight:700;' +
                'padding:3px 5px;border-radius:4px;white-space:nowrap;box-shadow:0 2px 8px rgba(0,0,0,0.7);' +
                'border:2px solid #fff">💰</div>',
          iconSize: [28,22], iconAnchor: [14,11]
        }});
      }}

      lstData.forEach(function(l) {{
        var verdictHtml = l.verdict
          ? '<span class="map-popup-verdict" style="background:' + l.vbg + ';color:' + l.vcolor + '">' + l.verdict + '</span>'
          : '';
        var linksHtml = '<div class="map-popup-links">' +
          (l.zillowUrl ? '<a href="' + l.zillowUrl + '" target="_blank">Zillow ↗</a>' : '') +
          '<a href="' + l.mapsUrl + '" target="_blank">Google Maps ↗</a>' +
          '</div>';
        var popup = '<div style="min-width:210px">' +
          '<div class="map-popup-price">' + l.price + '</div>' +
          '<div class="map-popup-addr">' + l.addr + '</div>' +
          '<div class="map-popup-row">' + l.type + ' · ' + l.beds + ' · ' + l.baths +
            (l.sqft ? ' · ' + l.sqft : '') +
            (l.dom  ? ' · ' + l.dom + ' on mkt' : '') + '</div>' +
          (l.cf ? '<div class="map-popup-row" style="margin-top:4px">' + l.cf + '</div>' : '') +
          verdictHtml + linksHtml +
          '</div>';
        var marker = L.marker([l.lat, l.lng], {{icon: makeListingIcon(), zIndexOffset: 500}})
          .bindPopup(popup, {{maxWidth:260}});
        marker._city = l.city;
        marker._type = 'listing';
        lstLayers.push(marker);
        marker.addTo(map);
      }});

      // ── Filter function ───────────────────────────────────────────────────
      window.mapFilter = function(filter) {{
        currentFilter = filter;
        document.querySelectorAll('.map-filter-btn').forEach(function(b) {{
          b.classList.remove('active');
        }});
        document.getElementById('mapbtn-' + (filter==='all'?'all':filter==='Murrieta'?'murrieta':filter==='Temecula'?'temecula':'listings')).classList.add('active');

        var allLayers = zipLayers.concat(lstLayers);
        allLayers.forEach(function(m) {{
          var show = false;
          if (filter === 'all') {{
            show = true;
          }} else if (filter === 'listings') {{
            show = m._type === 'listing';
          }} else {{
            show = m._city === filter;
          }}
          if (show) {{ if (!map.hasLayer(m)) map.addLayer(m); }}
          else      {{ if (map.hasLayer(m))  map.removeLayer(m); }}
        }});

        // Re-fit bounds to visible markers
        var visible = allLayers.filter(function(m) {{ return map.hasLayer(m); }});
        if (visible.length) {{
          var group = L.featureGroup(visible);
          map.fitBounds(group.getBounds().pad(0.15));
        }}
      }};
    }})();
    </script>
    """


def build_footer(signals_data: dict, fred_data: dict) -> str:
    rates_history = fred_data.get("history", [])
    # Use weekly samples (every ~5 entries for ~8 weeks display)
    if len(rates_history) > 40:
        step = max(1, len(rates_history) // 40)
        sampled = rates_history[::step][-8:]
    else:
        sampled = rates_history[-8:]

    sparkline = build_sparkline(sampled, weeks=8)
    market_summary = signals_data.get("market_summary", "")
    summary_html = f'<div class="footer-summary">{market_summary}</div>' if market_summary else ""

    return f"""
    <div class="footer-section">
      <div class="section-title">Market Context</div>
      {sparkline}
      {summary_html}
      <div class="sources">
        <strong>Data Sources:</strong><br>
        · Redfin Market Tracker — <a href="https://www.redfin.com/news/data-center/" target="_blank">redfin.com/news/data-center</a> (weekly ZIP-level data)<br>
        · FRED MORTGAGE30US — <a href="https://fred.stlouisfed.org/series/MORTGAGE30US" target="_blank">fred.stlouisfed.org</a> (30-year fixed rate, weekly)<br>
        · AI Commentary — Anthropic Claude claude-3-5-sonnet (optional, requires API key)<br>
        · Forecasts — Facebook Prophet with mortgage rate regressor<br>
        · Coverage: Murrieta (92562, 92563), Temecula (92590, 92591, 92592), Menifee (92584, 92585, 92586) &amp; Wildomar (92595), Southwest Riverside County, CA
      </div>
    </div>
    """


def build_dashboard(quiet: bool = False) -> str:
    os.makedirs(DASHBOARD_HTML.parent, exist_ok=True)

    signals_data = load_json(SIGNALS_JSON)
    alerts_data = load_json(ALERTS_JSON)
    fred_data = load_json(FRED_JSON)

    if not signals_data:
        # Build a minimal "no data" page
        signals_data = {"zips": {}, "mortgage_rate": 7.0}

    css             = build_css()
    header          = build_header(signals_data, fred_data)
    kpi_cards       = build_kpi_cards(signals_data, alerts_data)
    budget_panel    = build_budget_watch_panel(signals_data)
    map_section     = build_map_section(signals_data)
    alerts_panel    = build_alerts_panel(alerts_data)
    signal_table    = build_signal_table(signals_data)
    nb_cards        = build_neighborhood_cards(signals_data)
    forecast_charts = build_forecast_chart_section(signals_data)
    comparison      = build_area_comparison(signals_data)
    footer          = build_footer(signals_data, fred_data)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta http-equiv="refresh" content="300">
  <title>RE Market Intelligence — Murrieta / Temecula</title>
  {css}
</head>
<body>
  {header}
  <div class="container">
    {kpi_cards}
    {budget_panel}
    {map_section}
    {alerts_panel}
    {signal_table}
    <div style="margin-bottom:24px">
      {nb_cards}
    </div>
    {forecast_charts}
    {comparison}
    {footer}
  </div>
</body>
</html>"""

    with open(DASHBOARD_HTML, "w", encoding="utf-8") as f:
        f.write(html)

    size_kb = DASHBOARD_HTML.stat().st_size // 1024

    print(f"\n✅ Dashboard generated: {DASHBOARD_HTML}")
    print(f"   File size: {size_kb} KB")
    print(f"   Open in browser: {DASHBOARD_HTML}")

    return str(DASHBOARD_HTML)


if __name__ == "__main__":
    quiet = "--quiet" in sys.argv
    build_dashboard(quiet=quiet)
