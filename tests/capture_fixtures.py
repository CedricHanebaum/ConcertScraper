#!/usr/bin/env python3
"""Captures real scraped events to tests/fixtures/raw_events.json for offline inspection.

Makes real HTTP requests to all four venue websites. Use this to refresh the
snapshot after scraper changes, or to build an ad-hoc dataset for manually
labeling new ground-truth entries.

Run from the project root:
    python tests/capture_fixtures.py

Output: tests/fixtures/raw_events.json
        tests/fixtures/raw_events_sample.json  (first 5 events per venue)
"""

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from scrapers.colognephilharmonic import scrape as scrape_cologne
from scrapers.konzerthaus_dortmund import scrape as scrape_konzerthaus_dortmund
from scrapers.philharmonie_essen import scrape as scrape_philharmonie_essen
from scrapers.tonhalle_dusseldorf import scrape as scrape_tonhalle

OUT_DIR = Path(__file__).parent / "fixtures"
SCRAPERS = [
    ("Cologne Philharmonic", scrape_cologne),
    ("Tonhalle Düsseldorf", scrape_tonhalle),
    ("Philharmonie Essen", scrape_philharmonie_essen),
    ("Konzerthaus Dortmund", scrape_konzerthaus_dortmund),
]


def _clean(event: dict) -> dict:
    """Remove private/temporary keys that shouldn't be serialized."""
    return {k: v for k, v in event.items() if not k.startswith("_")}


def main():
    OUT_DIR.mkdir(exist_ok=True)
    all_events = []
    sample_events = []

    print("Scraping events (this makes real HTTP requests)...\n")
    for name, scraper in SCRAPERS:
        try:
            events = scraper()
            cleaned = [_clean(e) for e in events]
            print(f"  {name}: {len(cleaned)} events")
            all_events.extend(cleaned)
            sample_events.extend(cleaned[:5])
        except Exception as exc:
            print(f"  {name}: FAILED — {exc}")

    all_path = OUT_DIR / "raw_events.json"
    sample_path = OUT_DIR / "raw_events_sample.json"

    all_path.write_text(json.dumps(all_events, ensure_ascii=False, indent=2), encoding="utf-8")
    sample_path.write_text(json.dumps(sample_events, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"\nSaved {len(all_events)} events → {all_path}")
    print(f"Saved {len(sample_events)} sample events → {sample_path}")
    print("\nTo inspect interesting events for ground-truth labeling:")
    print("  python -c \"import json; [print(e['title']) for e in json.load(open('tests/fixtures/raw_events.json'))]\"")


if __name__ == "__main__":
    main()
