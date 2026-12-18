# Housing market dashboard for Southwest Riverside County

A Python pipeline combines housing data from Redfin and mortgage rates from FRED to compare prices, inventory and selling times in Murrieta and Temecula. It stores observations in DuckDB, generates forecasts with Prophet and produces an HTML dashboard.

**[View the saved dashboard source](output/re_dashboard.html) · [Inspect the market signals](output/re_signals.json) · [Follow the pipeline](scripts/run_re.py)**

For a quick review, download the repository and open `output/re_dashboard.html` in your browser. The saved dashboard is a snapshot. See [Running the Platform](#running-the-platform) to rebuild it with new data. Forecasts are estimates and AI commentary is optional.

## ZIP Code Coverage

| ZIP Code | Area Name           | City      |
|----------|---------------------|-----------|
| 92562    | Murrieta West       | Murrieta  |
| 92563    | Murrieta East       | Murrieta  |
| 92590    | Temecula West       | Temecula  |
| 92591    | Temecula Central    | Temecula  |
| 92592    | Temecula Wine Country | Temecula |

---

## Data Sources

### 1. Redfin Public CSV (Free, No Account Required)

Step-by-step instructions to download the data:

1. Go to: **https://www.redfin.com/news/data-center/**
2. Scroll to **"Download the data"** section
3. Under **Geography**, select **"Zip Code"**
4. Under **Data Type**, select **"Market Tracker"** (weekly metrics)
5. Click **"Download All"** or filter by state → California
6. The file downloads as a `.tsv` (tab-separated) or `.csv` file
7. Place the downloaded file(s) in: `data/redfin_raw/`

You can place multiple Redfin CSV/TSV files in that folder — the ingestion script
will process all of them and deduplicate automatically.

**Expected columns in Redfin files:**
- `region` (zip code), `period_end`, `median_sale_price`, `median_days_on_market`,
  `sale_to_list_ratio`, `homes_sold`, `percent_homes_with_price_drops`,
  `inventory`, `new_listings`

---

### 2. FRED Mortgage Rate (Free, No API Key Required)

The script fetches the 30-year fixed mortgage rate series (`MORTGAGE30US`) directly
from the FRED public CSV endpoint — no registration needed.

URL used:
```
https://fred.stlouisfed.org/graph/fredgraph.csv?id=MORTGAGE30US
```

If you want a FRED API key for higher rate limits:
1. Go to: **https://fred.stlouisfed.org/docs/api/api_key.html**
2. Create a free account
3. Request an API key (approved instantly)

The platform works without a FRED API key — the public CSV endpoint is used directly.

---

### 3. Anthropic Claude AI Commentary (Optional)

The `re_insights.py` script uses Claude to generate plain-English market commentary.

To enable AI commentary:
1. Obtain an API key from **https://console.anthropic.com/**
2. Set the environment variable:

**Windows (Command Prompt):**
```cmd
set ANTHROPIC_API_KEY=YOUR_API_KEY
```

**Windows (PowerShell):**
```powershell
$env:ANTHROPIC_API_KEY = "YOUR_API_KEY"
```

**Permanent (Windows System Environment Variables):**
- Open System Properties → Advanced → Environment Variables
- Add new User variable: `ANTHROPIC_API_KEY` = your key

If `ANTHROPIC_API_KEY` is not set, the platform runs normally — AI sections
display placeholder text instead.

---

## Installation

```bash
# Create and activate a virtual environment (recommended)
python -m venv venv
venv\Scripts\activate       # Windows
# source venv/bin/activate  # Mac/Linux

# Install dependencies
pip install -r requirements.txt
```

**Note on Prophet:** Prophet requires `pystan` or `cmdstanpy`. If installation fails:
```bash
pip install prophet --no-build-isolation
# or
conda install -c conda-forge prophet
```

---

## Running the Platform

```bash
# Full pipeline (all 7 steps)
python scripts/run_re.py

# Skip FRED fetch (use cached mortgage data)
python scripts/run_re.py --skip-fred

# Regenerate dashboard only (no data fetch)
python scripts/run_re.py --dash-only

# Quiet mode (suppress verbose output)
python scripts/run_re.py --quiet
```

---

## Output Files

| File | Description |
|------|-------------|
| `output/re_dashboard.html` | Self-contained dark-mode HTML dashboard |
| `output/re_signals.json` | Market signals, forecasts, AI commentary |
| `output/re_alerts.json` | Active threshold alerts |
| `data/fred_rates.json` | Cached mortgage rate history |
| `data/real_estate.db` | DuckDB database (all raw + derived data) |
| `snapshots/` | Dated copies of dashboard + signals on each run |

Open `output/re_dashboard.html` in any browser — no server required.

---

## Pipeline Steps

| Step | Script | Description |
|------|--------|-------------|
| 1 | `ingest_redfin.py` | Load Redfin CSVs → DuckDB |
| 2 | `ingest_fred.py` | Fetch FRED mortgage rates → DuckDB + JSON |
| 3 | `market_metrics.py` | Compute signals, conviction scores |
| 4 | `re_forecast.py` | Prophet 90-day price forecasts |
| 5 | `market_alerts.py` | Generate threshold alerts |
| 6 | `re_insights.py` | Claude AI commentary |
| 7 | `re_dashboard.py` | Render HTML dashboard |

---

## Project Structure

```
real_estate_agent/
├── data/
│   ├── redfin_raw/          ← Place Redfin CSV/TSV files here
│   ├── fred_rates.json      ← Cached mortgage rate history
│   └── real_estate.db       ← DuckDB database
├── scripts/
│   ├── ingest_redfin.py
│   ├── ingest_fred.py
│   ├── market_metrics.py
│   ├── re_forecast.py
│   ├── market_alerts.py
│   ├── re_insights.py
│   ├── re_dashboard.py
│   └── run_re.py
├── output/
│   ├── re_signals.json
│   ├── re_alerts.json
│   └── re_dashboard.html
├── snapshots/
├── requirements.txt
└── README.md
```

---

## Troubleshooting

**No data in dashboard:** Ensure you have placed Redfin CSV files in `data/redfin_raw/`
and the files contain rows for the target ZIP codes (92562, 92563, 92590, 92591, 92592).

**Prophet install errors:** Try `conda install -c conda-forge prophet` or see
https://facebook.github.io/prophet/docs/installation.html

**FRED fetch fails:** The tool will use cached `data/fred_rates.json` if available,
or continue with a placeholder rate.

**Dashboard looks empty:** Run the full pipeline first: `python scripts/run_re.py`
