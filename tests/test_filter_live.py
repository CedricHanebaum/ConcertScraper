#!/usr/bin/env python3
"""Live filter validation: runs the per-event Ollama filter on real scraped data.

Prints which events are kept vs. filtered so you can inspect quality manually.
Also runs the labeled ground-truth cases as a built-in sanity check.

Run from the project root:
    python tests/test_filter_live.py                 # use cached raw_events.json
    python tests/test_filter_live.py --fresh         # re-scrape from all venues
    python tests/test_filter_live.py --venue tonhalle  # one venue only (fresh scrape)

Requires Ollama running with the configured model.
"""

import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from enrichment.ollama import _filter_non_concerts

FIXTURE_DIR = Path(__file__).parent / "fixtures"
RAW_EVENTS_PATH = FIXTURE_DIR / "raw_events.json"
GROUND_TRUTH_PATH = FIXTURE_DIR / "ground_truth.json"

VENUE_SCRAPERS = {
    "cologne": ("Cologne Philharmonic", "scrapers.colognephilharmonic", "scrape"),
    "tonhalle": ("Tonhalle Düsseldorf", "scrapers.tonhalle_dusseldorf", "scrape"),
    "essen": ("Philharmonie Essen", "scrapers.philharmonie_essen", "scrape"),
    "dortmund": ("Konzerthaus Dortmund", "scrapers.konzerthaus_dortmund", "scrape"),
}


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
            scraper = getattr(mod, fn_name)
            result = scraper()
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
    print("No cache found, scraping live data...\n")
    return _scrape_venues()


def _run_ground_truth_check():
    if not GROUND_TRUTH_PATH.exists():
        print("  (ground truth fixture not found, skipping)\n")
        return

    import copy
    data = json.loads(GROUND_TRUTH_PATH.read_text(encoding="utf-8"))
    cases = data["filter_task"]
    events = copy.deepcopy(cases["events"])
    expected_filtered = set(cases["expected_filtered_ids"])
    expected_kept = set(cases["expected_kept_ids"])
    all_ids = {e["_eval_id"] for e in events}

    # _filter_non_concerts strips private keys — keep _eval_id as a regular field
    for e in events:
        e["_tmp_eval_id"] = e["_eval_id"]

    kept = _filter_non_concerts(events)
    kept_ids = {e["_tmp_eval_id"] for e in kept}
    filtered_ids = {e["_tmp_eval_id"] for e in events if e["_tmp_eval_id"] not in kept_ids}

    correct = 0
    total = len(all_ids)
    rows = []
    for e in cases["events"]:
        eid = e["_eval_id"]
        expected = "FILTER" if eid in expected_filtered else "KEEP"
        got = "FILTER" if eid in filtered_ids else "KEEP"
        ok = expected == got
        if ok:
            correct += 1
        rows.append((eid, e["title"][:50], expected, got, "OK" if ok else "WRONG"))

    print("--- Ground Truth Check ---")
    for eid, title, expected, got, status in rows:
        print(f"  {eid}  {title:<52}  expected={expected:<6}  got={got:<6}  {status}")
    print(f"\n  Ground truth: {correct}/{total} correct\n")


def main():
    parser = argparse.ArgumentParser(description="Live Ollama filter validation")
    parser.add_argument("--fresh", action="store_true", help="Re-scrape instead of using cache")
    parser.add_argument("--venue", choices=list(VENUE_SCRAPERS), help="Scrape one venue only")
    args = parser.parse_args()

    print("=== Live Filter Test ===\n")

    events = _load_or_scrape(args)
    if not events:
        print("No events loaded. Exiting.")
        sys.exit(1)

    print(f"Total events to classify: {len(events)}\n")
    print("Running per-event Ollama filter (8 workers)...")
    t0 = time.time()
    kept = _filter_non_concerts(events)
    elapsed = time.time() - t0

    filtered = [e for e in events if e not in kept]

    print(f"Done in {elapsed:.1f}s\n")
    print("--- Results ---")
    print(f"  Total     : {len(events)}")
    print(f"  Kept      : {len(kept)}")
    print(f"  Filtered  : {len(filtered)}\n")

    print("--- Kept ---")
    for e in sorted(kept, key=lambda e: e.get("venue", "")):
        print(f"  [{e.get('venue', '?')}]  {e.get('title', '')}")

    print()
    print("--- Filtered Out ---")
    if filtered:
        for e in sorted(filtered, key=lambda e: e.get("venue", "")):
            print(f"  [{e.get('venue', '?')}]  {e.get('title', '')}")
    else:
        print("  (none)")

    print()
    print("--- Ground Truth Sanity Check ---\n")
    _run_ground_truth_check()


if __name__ == "__main__":
    main()
