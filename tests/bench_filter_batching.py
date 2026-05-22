#!/usr/bin/env python3
"""Benchmark filter strategies: per-event vs fixed batch sizes.

Compares _filter_non_concerts (per-event, current default) against
_filter_non_concerts_batched with batch sizes 10, 20, 50.

For each strategy reports:
  - Wall-clock time on live data
  - Number of Ollama API calls (via module-level counter)
  - Kept / filtered counts
  - Ground truth accuracy on labeled fixture

Also prints a disagreement table showing events where strategies differ.

Run from the project root:
    python tests/bench_filter_batching.py               # use cached raw_events.json
    python tests/bench_filter_batching.py --fresh       # re-scrape from all venues
    python tests/bench_filter_batching.py --venue tonhalle
    python tests/bench_filter_batching.py --strategies per_event batch_20
"""

import argparse
import copy
import json
import sys
import time
import unittest.mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import enrichment.ollama as _ollama_mod
from enrichment.ollama import (
    _filter_non_concerts,
    _filter_non_concerts_batched,
)

FIXTURE_DIR = Path(__file__).parent / "fixtures"
RAW_EVENTS_PATH = FIXTURE_DIR / "raw_events.json"
GROUND_TRUTH_PATH = FIXTURE_DIR / "ground_truth.json"

VENUE_SCRAPERS = {
    "cologne": ("Cologne Philharmonic", "scrapers.colognephilharmonic", "scrape"),
    "tonhalle": ("Tonhalle Düsseldorf", "scrapers.tonhalle_dusseldorf", "scrape"),
    "essen": ("Philharmonie Essen", "scrapers.philharmonie_essen", "scrape"),
    "dortmund": ("Konzerthaus Dortmund", "scrapers.konzerthaus_dortmund", "scrape"),
}

BATCH_SIZES = [10, 20, 50]


# ---------------------------------------------------------------------------
# Instrumented caller that counts Ollama API calls
# ---------------------------------------------------------------------------

_call_count = 0


def _make_counting_wrapper(real_fn):
    def wrapper(prompt):
        global _call_count
        _call_count += 1
        return real_fn(prompt)
    return wrapper


def _reset():
    global _call_count
    _call_count = 0


# ---------------------------------------------------------------------------
# Event loading
# ---------------------------------------------------------------------------

def _scrape_venues(venue_filter=None):
    import importlib
    events = []
    targets = (
        {k: v for k, v in VENUE_SCRAPERS.items() if k == venue_filter}
        if venue_filter
        else VENUE_SCRAPERS
    )
    for key, (name, module_path, fn_name) in targets.items():
        try:
            mod = importlib.import_module(module_path)
            result = getattr(mod, fn_name)()
            cleaned = [{k: v for k, v in e.items() if not k.startswith("_")} for e in result]
            print(f"  {name}: {len(cleaned)} events")
            events.extend(cleaned)
        except Exception as exc:
            print(f"  {name}: FAILED — {exc}")
    return events


def _load_or_scrape(args):
    if args.fresh or args.venue:
        print("Scraping live data...\n")
        return _scrape_venues(venue_filter=args.venue)
    if RAW_EVENTS_PATH.exists():
        events = json.loads(RAW_EVENTS_PATH.read_text(encoding="utf-8"))
        print(f"Loaded {len(events)} events from cache: {RAW_EVENTS_PATH}\n")
        return events
    print("No cache found, scraping...\n")
    return _scrape_venues()


# ---------------------------------------------------------------------------
# Ground truth evaluation
# ---------------------------------------------------------------------------

def _run_gt(filter_fn):
    """Runs filter_fn on the labeled fixture. Returns (correct, total, rows)."""
    if not GROUND_TRUTH_PATH.exists():
        return None, None, []

    data = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
    cases = data["filter_task"]
    events = copy.deepcopy(cases["events"])
    expected_filtered = set(cases["expected_filtered_ids"])
    all_ids = {e["_eval_id"] for e in events}

    # Keep eval IDs as a regular field so _filter_non_concerts doesn't strip them
    for e in events:
        e["_tmp_id"] = e["_eval_id"]

    kept = filter_fn(events)
    kept_ids = {e["_tmp_id"] for e in kept}
    filtered_ids = all_ids - kept_ids

    correct = 0
    rows = []
    for e in cases["events"]:
        eid = e["_eval_id"]
        expected = "FILTER" if eid in expected_filtered else "KEEP"
        got = "FILTER" if eid in filtered_ids else "KEEP"
        ok = expected == got
        if ok:
            correct += 1
        rows.append((eid, e["title"][:46], expected, got, "OK" if ok else "WRONG"))

    return correct, len(all_ids), rows


# ---------------------------------------------------------------------------
# Single strategy runner
# ---------------------------------------------------------------------------

def _event_key(e):
    return (e.get("venue", ""), e.get("title", ""))


def run_strategy(label, filter_fn, live_events):
    """Run one strategy on live_events + ground truth. Returns result dict."""
    real_call_ollama = _ollama_mod._call_ollama
    counting = _make_counting_wrapper(real_call_ollama)

    _reset()
    events_copy = copy.deepcopy(live_events)

    with unittest.mock.patch.object(_ollama_mod, "_call_ollama", counting):
        t0 = time.time()
        kept = filter_fn(events_copy)
        elapsed = time.time() - t0
        api_calls_live = _call_count

        # Ground truth (counted separately — reset first)
        _reset()
        gt_correct, gt_total, gt_rows = _run_gt(filter_fn)
        api_calls_gt = _call_count

    kept_keys = {_event_key(e) for e in kept}
    filtered_keys = {_event_key(e) for e in events_copy if _event_key(e) not in kept_keys}

    return {
        "label": label,
        "elapsed": elapsed,
        "api_calls": api_calls_live,
        "api_calls_gt": api_calls_gt,
        "kept": len(kept),
        "filtered": len(filtered_keys),
        "filtered_keys": filtered_keys,
        "gt_correct": gt_correct,
        "gt_total": gt_total,
        "gt_rows": gt_rows,
    }


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def _print_gt_rows(rows):
    for eid, title, expected, got, status in rows:
        mark = "  " if status == "OK" else "* "
        print(f"    {mark}{eid}  {title:<48}  {expected:<6} → {got:<6}  {status}")


def _print_summary(results):
    print("\n" + "=" * 82)
    print("SUMMARY")
    print("=" * 82)
    hdr = f"{'Strategy':<14}  {'Time':>7}  {'API calls':>10}  {'Kept':>6}  {'Filtered':>8}  {'GT':>6}"
    print(hdr)
    print("-" * len(hdr))
    for r in results:
        gt = f"{r['gt_correct']}/{r['gt_total']}" if r["gt_total"] else "N/A"
        print(
            f"{r['label']:<14}  {r['elapsed']:>6.1f}s  {r['api_calls']:>10}  "
            f"{r['kept']:>6}  {r['filtered']:>8}  {gt:>6}"
        )


def _print_disagreements(results, live_events):
    if len(results) < 2:
        return

    all_filtered = set().union(*(r["filtered_keys"] for r in results))
    disagreements = [
        key for key in sorted(all_filtered)
        if not all(key in r["filtered_keys"] for r in results)
        and not all(key not in r["filtered_keys"] for r in results)
    ]

    print(f"\n--- Disagreements ({len(disagreements)} events where strategies differ) ---")
    if not disagreements:
        print("  (all strategies agree on every event)")
        return

    labels = [r["label"] for r in results]
    header = f"  {'Venue':<24}  {'Title':<44}  " + "  ".join(f"{l:<10}" for l in labels)
    print(header)
    print("  " + "-" * (len(header) - 2))
    for venue, title in disagreements:
        decisions = []
        for r in results:
            decisions.append("FILTER" if (venue, title) in r["filtered_keys"] else "KEEP  ")
        print(f"  {venue:<24}  {title:<44}  " + "  ".join(decisions))


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="Benchmark filter strategies")
    parser.add_argument("--fresh", action="store_true")
    parser.add_argument("--venue", choices=list(VENUE_SCRAPERS))
    all_strategy_names = ["per_event"] + [f"batch_{b}" for b in BATCH_SIZES]
    parser.add_argument(
        "--strategies",
        nargs="+",
        choices=all_strategy_names,
        default=all_strategy_names,
    )
    args = parser.parse_args()

    print("=== Filter Strategy Benchmark ===\n")

    live_events = _load_or_scrape(args)
    if not live_events:
        print("No events loaded. Exiting.")
        sys.exit(1)

    needs_llm = sum(1 for e in live_events if not e.get("program"))
    print(f"Total events      : {len(live_events)}")
    print(f"Pre-filtered (has program) : {len(live_events) - needs_llm}")
    print(f"To classify via LLM       : {needs_llm}\n")

    strategy_fns = []
    if "per_event" in args.strategies:
        strategy_fns.append(("per_event", _filter_non_concerts))
    for b in BATCH_SIZES:
        label = f"batch_{b}"
        if label in args.strategies:
            strategy_fns.append((label, lambda evts, b=b: _filter_non_concerts_batched(evts, b)))

    results = []
    for label, fn in strategy_fns:
        print(f"--- {label} ---")
        r = run_strategy(label, fn, live_events)
        print(f"  Time     : {r['elapsed']:.1f}s")
        print(f"  API calls: {r['api_calls']}  (live data)  |  {r['api_calls_gt']}  (ground truth)")
        print(f"  Kept     : {r['kept']}  |  Filtered: {r['filtered']}")
        if r["gt_total"]:
            print(f"  GT score : {r['gt_correct']}/{r['gt_total']}")
            _print_gt_rows(r["gt_rows"])
        print()
        results.append(r)

    _print_summary(results)
    _print_disagreements(results, live_events)


if __name__ == "__main__":
    main()
