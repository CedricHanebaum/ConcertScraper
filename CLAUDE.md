# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the Application

```bash
cd src
python main.py
```

Starts a Flask dev server at `http://127.0.0.1:5000` and opens the browser automatically. Runs in debug mode (auto-reloads on changes).

## Dependencies

Install with:
```bash
pip install flask requests beautifulsoup4
```

No `requirements.txt` exists yet — these are the required packages based on imports.

## Architecture

A Flask app that scrapes concert events from multiple German venues and displays them in a sortable table.

**Data flow:** Request to `/` → `collect_events()` in `main.py` calls each scraper → aggregates results → normalizes dates to UTC → sorts chronologically → renders `index.html`.

### Scrapers (`src/scrapers/`)

Each scraper exposes a single `scrape()` function returning a list of event dicts.

| Scraper | Venue | Method |
|---|---|---|
| `colognephilharmonic.py` | Kölner Philharmonie | BeautifulSoup HTML parsing |
| `tonhalle_dusseldorf.py` | Tonhalle Düsseldorf | JSON API (`/api/events`) |
| `philharmonie_essen.py` | Philharmonie Essen | BeautifulSoup HTML parsing |

**Event dict schema:**
```python
{
    "venue": str,
    "date_start": str,        # ISO 8601 UTC
    "artist": str | None,
    "title": str,
    "url": str | None,
    "additional_info": list[str],
    "program": list[str],     # "Composer: Piece" strings, fetched from detail pages
}
```

Main adds computed display fields: `_dt`, `date_display` (DD.MM.YYYY HH:MM), `date_sort` (unix timestamp).

### Adding a New Scraper

1. Create `src/scrapers/<venue_name>.py` with a `scrape()` function returning the event dict schema above.
2. Import and call it in `collect_events()` in `src/main.py`.

All scrapers follow the same two-phase pattern:
- **Phase 1**: Fetch the listing page and build a list of event dicts with `"program": []` and a temporary `_detail_url` / `_link` key pointing to each event's detail page.
- **Phase 2**: Fetch all detail pages in parallel with `ThreadPoolExecutor(max_workers=8)`, populate `program`, then remove the temporary key before returning.

Filter out non-concert events (Karneval, guided tours, children's concerts, etc.) — see `philharmonie_essen.py`'s `_is_non_concert()` helper for a reusable pattern.

## Future Improvement: Database-Backed Architecture

See [`docs/future-db-architecture.md`](docs/future-db-architecture.md) for the full design.

Decouple scraping from serving: a periodic scraper populates a SQLite database, and the web app reads from it instead of scraping on every request. Scheduled via system cron; full replace per venue inside a transaction.

## Future Improvement: LLM-Assisted Event Enrichment (Ollama)

Several data quality problems in scrapers are hard to solve robustly with string matching, because source wording is inconsistent and changes over time:

- **Filtering non-concert events** — guided tours, venue tours, and similar non-performance events appear alongside concerts in API responses. String matching on titles is fragile.
- **Splitting title into artist + concert title** — some sources return a combined string (e.g. `"Anne-Sophie Mutter – Liebeserklärungen"`), others separate them, others mix the two roles in unpredictable ways.
- **Detecting event status** — cancelled or sold-out markers are embedded in titles or subtitles in varying formats.

A locally-running LLM via [Ollama](https://ollama.com) could handle all of these as a post-processing step after scraping. Ollama runs as a local HTTP server with no API key required.

### Suggested approach

Add an optional `src/enrichment/ollama.py` module that scrapers (or `collect_events()`) can call. It accepts a list of raw event dicts and returns enriched versions. Key design decisions:

- **Batch all events in one prompt** — not one call per event. Send the full list as JSON and ask for a JSON response. This keeps latency to a few seconds even for hundreds of events.
- **Graceful degradation** — if Ollama is not running (`ConnectionRefusedError`), skip enrichment silently and return events as-is. The scraper must work without Ollama.
- **Stable model target** — pin a specific model (e.g. `llama3.2:1b` or `qwen2.5:0.5b`). Smaller models are fast enough for classification and field extraction on simple structured data.

### Example tasks and prompts

**Filter non-concert events** — return IDs to exclude:
```
Given these concert venue events as JSON, return a JSON array of `id` values
for events that are NOT performances (e.g. guided tours, building visits,
lecture series, administrative entries). Return only the array, no explanation.
```

**Split artist from title** — return structured fields:
```
For each event, determine if the `title` field contains both a performer name
and a concert/program title combined. If so, split them. Return a JSON array
of objects with `id`, `artist` (or null), and `title` (cleaned program title).
Return only the array, no explanation.
```

**Detect event status** — return status per ID:
```
For each event, detect if the title or subtitle signals a special status
(cancelled, sold out, postponed, etc.). Return a JSON array of objects with
`id` and `status` ("cancelled" | "sold_out" | "postponed" | null).
Return only the array, no explanation.
```

### Dependencies

```bash
# Ollama itself: https://ollama.com/download
ollama pull llama3.2:1b   # or qwen2.5:0.5b for a smaller model
# No additional Python packages needed — uses requests (already a dependency)
```
