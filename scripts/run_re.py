"""
run_re.py — Orchestrator
Runs all 8 pipeline steps in dependency order.
Flags:
  --skip-fred    skip mortgage rate fetch (use cached)
  --skip-zillow  skip Zillow API fetch (use existing DB data)
  --dash-only    regenerate dashboard from existing data only
  --quiet        suppress verbose per-step output
"""

import sys
import os
import time
import shutil
import argparse
from datetime import datetime
from pathlib import Path

# Force UTF-8 stdout on Windows so Unicode characters don't crash
if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    import io
    sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

BASE_DIR = Path(__file__).resolve().parent.parent

# Ensure output and snapshots directories exist before any imports
for d in ["output", "snapshots", "data/redfin_raw"]:
    os.makedirs(BASE_DIR / d, exist_ok=True)

# Add scripts dir to path so steps can be imported directly
sys.path.insert(0, str(Path(__file__).resolve().parent))


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Real Estate Intelligence Tool — Pipeline Orchestrator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python scripts/run_re.py                   # full pipeline
  python scripts/run_re.py --skip-zillow     # skip Zillow (quota exhausted — use DB data)
  python scripts/run_re.py --skip-fred       # skip mortgage rate fetch
  python scripts/run_re.py --dash-only       # regenerate dashboard only
  python scripts/run_re.py --quiet           # suppress verbose output
        """,
    )
    parser.add_argument("--skip-fred",   action="store_true", help="Skip FRED mortgage rate fetch")
    parser.add_argument("--skip-zillow", action="store_true", help="Skip Zillow API fetch (use existing DB data)")
    parser.add_argument("--dash-only",   action="store_true", help="Only regenerate dashboard (skip all data steps)")
    parser.add_argument("--quiet",       action="store_true", help="Suppress verbose output")
    return parser.parse_args()


def banner(msg: str) -> None:
    width = 60
    print(f"\n{'━' * width}")
    print(f"  {msg}")
    print(f"{'━' * width}")


def step_header(step: int, name: str, total: int = 8) -> None:
    print(f"\n[Step {step}/{total}] {name}")
    print(f"{'─' * 50}")


def run_step(
    step_num: int,
    step_name: str,
    func,
    *args,
    **kwargs,
) -> tuple[bool, float, object]:
    """Run a pipeline step, return (success, elapsed_seconds, result)."""
    step_header(step_num, step_name)
    t0 = time.time()
    try:
        result = func(*args, **kwargs)
        elapsed = time.time() - t0
        print(f"  ⏱  Elapsed: {elapsed:.1f}s")
        return True, elapsed, result
    except Exception as exc:
        elapsed = time.time() - t0
        print(f"\n  ❌ STEP FAILED: {exc}")
        import traceback
        traceback.print_exc()
        print(f"  ⏱  Elapsed before failure: {elapsed:.1f}s")
        return False, elapsed, None


def save_snapshots(run_ts: str) -> None:
    """Copy current output files to snapshots/ with date prefix."""
    snapshots_dir = BASE_DIR / "snapshots"
    outputs = {
        BASE_DIR / "output" / "re_dashboard.html": f"re_dashboard_{run_ts}.html",
        BASE_DIR / "output" / "re_signals.json":   f"re_signals_{run_ts}.json",
        BASE_DIR / "output" / "re_alerts.json":    f"re_alerts_{run_ts}.json",
    }
    saved = []
    for src, dst_name in outputs.items():
        if src.exists():
            dst = snapshots_dir / dst_name
            try:
                shutil.copy2(str(src), str(dst))
                saved.append(dst_name)
            except Exception as exc:
                print(f"  ⚠  Could not save snapshot {dst_name}: {exc}")
    if saved:
        print(f"\n  📁 Snapshots saved to snapshots/")
        for name in saved:
            print(f"     {name}")


def main() -> None:
    args = parse_args()
    quiet = args.quiet
    run_ts = datetime.now().strftime("%Y%m%d_%H%M%S")

    banner("Real Estate Intelligence Tool")
    print(f"  Target: Murrieta, Temecula, Menifee & Wildomar, CA")
    print(f"  ZIPs:   92562, 92563, 92590, 92591, 92592, 92584, 92585, 92586, 92595")
    print(f"  Run:    {run_ts}")
    if args.dash_only:
        print(f"  Mode:   Dashboard-only (skipping data steps)")
    else:
        skips = []
        if args.skip_fred:   skips.append("FRED")
        if args.skip_zillow: skips.append("Zillow")
        skip_str = f" — skipping {', '.join(skips)}" if skips else ""
        print(f"  Mode:   Full pipeline{skip_str}")

    pipeline_start = time.time()
    step_times: list[tuple[str, float, bool]] = []
    errors: list[str] = []

    # ──────────────────────────────────────────────────────
    # Dashboard-only mode: jump straight to step 7
    # ──────────────────────────────────────────────────────
    if args.dash_only:
        from re_dashboard import build_dashboard
        ok, elapsed, _ = run_step(8, "Dashboard Generation", build_dashboard, quiet=quiet)
        step_times.append(("Dashboard", elapsed, ok))
        if not ok:
            errors.append("Dashboard")
    else:
        # ── Step 1: Ingest Redfin ──────────────────────────
        from ingest_redfin import ingest_redfin
        ok, elapsed, result = run_step(1, "Ingest Redfin CSVs", ingest_redfin, quiet=quiet)
        step_times.append(("Ingest Redfin", elapsed, ok))
        if not ok:
            errors.append("Ingest Redfin")

        # ── Step 1.5: Ingest Zillow (RapidAPI) ────────────
        if args.skip_zillow:
            print("\n[Step 2/8] Ingest Zillow (RapidAPI)")
            print("─" * 50)
            print("  Skipped (--skip-zillow) — using existing DB data")
            step_times.append(("Ingest Zillow", 0.0, True))
        else:
            from ingest_zillow import ingest_zillow
            ok, elapsed, result = run_step(
                2, "Ingest Zillow (RapidAPI)", ingest_zillow, quiet=quiet
            )
            step_times.append(("Ingest Zillow", elapsed, ok))
            if not ok:
                print("  ⚠  Zillow step failed — continuing with existing DB data.")

        # ── Step 2: Ingest FRED ───────────────────────────
        from ingest_fred import ingest_fred
        ok, elapsed, result = run_step(
            3, "Ingest FRED Mortgage Rates",
            ingest_fred,
            skip=args.skip_fred,
            quiet=quiet,
        )
        step_times.append(("Ingest FRED", elapsed, ok))
        if not ok:
            errors.append("Ingest FRED")

        # ── Step 3: Market Metrics ────────────────────────
        from market_metrics import compute_metrics
        ok, elapsed, result = run_step(4, "Compute Market Metrics", compute_metrics, quiet=quiet)
        step_times.append(("Market Metrics", elapsed, ok))
        if not ok:
            errors.append("Market Metrics")
            print("  ⚠  Cannot continue — market metrics required for downstream steps.")
            # Still attempt dashboard with whatever data exists
        else:
            # ── Step 4: Prophet Forecasts ─────────────────
            from re_forecast import run_forecasts
            ok, elapsed, result = run_step(5, "Prophet Price Forecasts", run_forecasts, quiet=quiet)
            step_times.append(("Forecasts", elapsed, ok))
            if not ok:
                errors.append("Forecasts")
                print("  ⚠  Forecast step failed — continuing without forecasts.")

            # ── Step 5: Market Alerts ─────────────────────
            from market_alerts import generate_alerts
            ok, elapsed, result = run_step(6, "Generate Market Alerts", generate_alerts, quiet=quiet)
            step_times.append(("Alerts", elapsed, ok))
            if not ok:
                errors.append("Alerts")

            # ── Step 6: AI Insights ───────────────────────
            from re_insights import run_insights
            ok, elapsed, result = run_step(7, "AI Market Insights (Claude)", run_insights, quiet=quiet)
            step_times.append(("AI Insights", elapsed, ok))
            if not ok:
                errors.append("AI Insights")

        # ── Step 7: Dashboard ─────────────────────────────
        from re_dashboard import build_dashboard
        ok, elapsed, _ = run_step(8, "Dashboard Generation", build_dashboard, quiet=quiet)
        step_times.append(("Dashboard", elapsed, ok))
        if not ok:
            errors.append("Dashboard")

    # ── Save snapshots ─────────────────────────────────────
    save_snapshots(run_ts)

    # ── Final summary ──────────────────────────────────────
    total_elapsed = time.time() - pipeline_start
    banner("Pipeline Complete")
    print(f"\n  Step timing:")
    for name, elapsed, ok in step_times:
        status = "✅" if ok else "❌"
        print(f"    {status} {name:<22} {elapsed:>6.1f}s")

    print(f"\n  Total elapsed: {total_elapsed:.1f}s")

    if errors:
        print(f"\n  ⚠  Steps with errors: {', '.join(errors)}")
        print(f"  Check error output above for details.")
    else:
        print(f"\n  ✅ All steps completed successfully.")

    dash_path = BASE_DIR / "output" / "re_dashboard.html"
    if dash_path.exists():
        print(f"\n  📊 Dashboard: {dash_path}")
        print(f"  Open in any browser — no server required.")

    signals_path = BASE_DIR / "output" / "re_signals.json"
    if signals_path.exists():
        print(f"  📄 Signals:   {signals_path}")

    alerts_path = BASE_DIR / "output" / "re_alerts.json"
    if alerts_path.exists():
        print(f"  🔔 Alerts:    {alerts_path}")

    print()

    # Exit with error code if critical steps failed
    if "Dashboard" in errors or ("Market Metrics" in errors and not args.dash_only):
        sys.exit(1)


if __name__ == "__main__":
    main()
