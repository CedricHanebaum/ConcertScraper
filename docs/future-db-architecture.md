# Future Improvement: Database-Backed Architecture

Currently the app scrapes all venues on every page request. This doc describes a refactor to decouple scraping from serving: a periodic scraper populates a SQLite database, and the web app reads from it.

## Motivation

- Page loads are slow because all venues are scraped live on every request.
- Scraping and serving are independent concerns that shouldn't share a process.
- A persistent store enables future features (history, change detection, subscriptions).

## Proposed Architecture

```
src/
  db.py              # SQLite schema + connection helpers
  scraper_runner.py  # Standalone script: runs all scrapers → writes to DB
  app.py             # Flask web app: reads from DB only, no scraping
  scrapers/          # Unchanged
```

**Data flow (current):** HTTP request → scrape all venues → render page

**Data flow (proposed):** cron → `scraper_runner.py` → SQLite; HTTP request → read SQLite → render page

## Design Decisions

**Database:** SQLite — file-based, zero setup, appropriate for a single-machine deploy.

**Scheduler:** System cron (Linux/macOS) or Windows Task Scheduler. `scraper_runner.py` is a plain Python script with no long-running process required.

**Upsert strategy:** Full replace per venue — each scraper run deletes all rows for that venue and re-inserts fresh results. Simple and correct as long as the delete+insert runs inside a single transaction (so a failed mid-run scrape doesn't leave the venue empty).

## Key Implementation Notes

- `db.py` owns the schema and the connection. Both `scraper_runner.py` and `app.py` import it.
- All scrapers in `src/scrapers/` are **unchanged** — they still return the same event dict list.
- `app.py` replaces `main.py`. The `collect_events()` call at request time is replaced with a simple `SELECT * FROM events ORDER BY date_start`.
- `program` and `additional_info` (both `list[str]`) should be stored as JSON strings and deserialized on read.
- The delete+insert per venue must be wrapped in a transaction to prevent a partial scrape from clearing data without replacing it.

## Schema

```sql
CREATE TABLE events (
    id             INTEGER PRIMARY KEY,
    venue          TEXT NOT NULL,
    date_start     TEXT NOT NULL,   -- ISO 8601 UTC
    artist         TEXT,
    title          TEXT NOT NULL,
    url            TEXT,
    additional_info TEXT,           -- JSON array
    program        TEXT,            -- JSON array of "Composer: Piece" strings
    scraped_at     TEXT NOT NULL    -- ISO 8601 UTC, set by scraper_runner.py
);

CREATE INDEX idx_events_date ON events(date_start);
CREATE INDEX idx_events_venue ON events(venue);
```

## Cron Example

```cron
# Run scraper every 6 hours
0 */6 * * * cd /path/to/ConcertScraper && python src/scraper_runner.py >> logs/scraper.log 2>&1
```
