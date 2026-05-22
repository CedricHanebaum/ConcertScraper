# Ollama Enrichment — Status Summary

*Last updated: 2026-05-22*

## What Was Built

A post-scraping enrichment pipeline in `src/enrichment/ollama.py` that applies three sequential LLM tasks to the scraped event list:

1. **Filter** — identify and remove non-concert events (guided tours, school concerts, panels, etc.)
2. **Split** — separate combined "Performer – Program Title" strings into `artist` + `title` fields
3. **Status** — detect German cancellation/sold-out/postponement markers (`ABGESAGT`, `AUSVERKAUFT`, `VERSCHOBEN`)

Supporting infrastructure:
- `tests/test_ollama.py` — 28 structural unit tests (all passing), mocked HTTP, no Ollama required
- `tests/smoke_test_ollama.py` — 4 live health checks against a running Ollama instance
- `tests/eval_ollama.py` — quality evaluation against labeled ground truth
- `tests/fixtures/ground_truth.json` — 8 filter cases, 5 split cases, 6 status cases
- `scripts/setup.sh` / `scripts/teardown.sh` — deployment and teardown scripts
- Model: `llama3.2:3b` (upgraded from 1b mid-session)

## Ground Truth Eval Results (Passing)

| Task   | Metric    | Score | Threshold | Result |
|--------|-----------|-------|-----------|--------|
| Filter | Recall    | 100%  | ≥ 80%     | PASS   |
| Filter | Precision | 100%  | ≥ 70%     | PASS   |
| Split  | Accuracy  | 100%  | ≥ 80%     | PASS   |
| Status | Recall    | 100%  | ≥ 80%     | PASS   |

## What Was Tried (Prompt Engineering Journey)

### Model selection

- **llama3.2:1b** — too small. Returned `{}` for batch prompts, hallucinated wrong field names, produced "Abgesagt" for every status event regardless of content.
- **llama3.2:3b** — acceptable quality for the ground truth cases after prompt tuning.

### Prompt iterations

**Filter:**
- v1: Free-form "which are not concerts?" — missed Schulkonzert, misclassified Silvesterkonzert
- v2: Added explicit example block with X/Y/Z IDs — example IDs bled into the output dict
- Final: Removed examples, explicit "Exclude these / Keep these" lists

**Split:**
- v1: Batch processing, full `{"artist": ..., "title": ...}` response per event — returned `{}` non-deterministically for batches containing `»«` guillemet characters in one event's title
- v2: Per-event calls to avoid batch failures; LLM reproduces title text — reproduced titles were corrupted (hallucinated chars, `–` → `-`, `»«` → `""`)
- Final: Per-event calls; LLM returns **only the performer name** (`{"0": "Anne-Sophie Mutter"}`); **title is computed in code** by stripping the performer prefix from the original string using Python string ops

**Status:**
- v1: Example block with X/Y/Z IDs — model echoed X/Y/Z keys into output alongside real IDs
- v2: Removed examples, explicit German→English marker mapping
- Final: Added `temperature=0` for determinism (model was non-deterministically missing ABGESAGT)

### Key technical discoveries

- `»«` guillemets in a payload (e.g. Mahler title "»Auferstehung«") caused llama3.2:3b to return `{}` for the entire batch — even with the guillemet event removed from the batch's answer, the model gave up. Added `_plain()` helper to normalize typographic quotes to `'` before sending payloads.
- `temperature=0` is not strictly deterministic with GPU floating-point; the same prompt can return `{}` on one call and correct output on the next. Per-event processing reduced this risk for split.
- The filter task correctly uses `{"non_concerts": [...]}` wrapper schema (not a flat dict), which avoids the example-ID bleeding issue that affects the status schema.

## Live Testing Results (Tonhalle Düsseldorf, 341 events)

Ran enrichment on real scraped data. Several quality issues emerged that the ground truth fixtures did not cover:

### Split — quality issues

**Hallucinated artist names.** For events with ambiguous or non-performer titles, the LLM invented "Anne-Sophie Mutter" as the artist:
```
'Traumbilder – Szenische Konzert-Lesung'         → artist='Anne-Sophie Mutter'  (WRONG)
'MOOD WALK – im Rahmen des Art:walk Festival'     → artist='Anne-Sophie Mutter'  (WRONG)
'Junior-Sternzeichen – Symphoniekonzerte...'      → artist='Anne-Sophie Mutter'  (WRONG)
'Liedstadt - The Erlkings – The Erlkings'         → artist='Anne-Sophie Mutter'  (WRONG)
```
Root cause: with temperature=0 the model converges on a confident-sounding artist name from its training data when the title pattern is ambiguous. "Anne-Sophie Mutter" is a well-known artist associated with the Tonhalle.

**Composer names not always rejected.** "Ravel – JSO der Tonhalle" → `artist='Ravel'`. Ravel is a composer, should be `null`. The 3b model doesn't reliably know all composer names.

**Reversed format not handled.** "Strawinsky - Der Feuervogel – David Reiland und Alexander Gadjiev" — the conductor/soloist is at the END after the last `–`. The code only strips the artist from the START of the title; when the artist appears at the end, the prefix match fails, falls through to the `else` branch, sets `artist` but leaves `title` unchanged.

**Complex multi-segment titles.** "Mendelssohn - Vision String & Danish String Quartet" — the title already contains a `-` separator (Composer - EnsembleName). LLM treated the whole string as the artist. Prefix match found no match, `else` branch set artist but left title unchanged (so both fields hold the same string).

### Filter — gaps

The filter correctly handles the standard types from the fixture (Führung, Schulkonzert, Kinderkonzert, Panel). Tonhalle uses non-standard terminology for some non-concerts that the prompt doesn't cover:
- `'Robert Schumann im Musiktheater – Vortrag'` (lecture — "Vortrag" not in prompt)
- `'Himmelblau für 0-2 Jahre'` (baby concert — no "Kinderkonzert" keyword)
- `'Für Grundschulen - »Die Kleine Hexe«'` (school event — not matching "Schulkonzert")
- `'Für KITAs: Sterntaler'` (kindergarten event)

These were not removed by the filter.

### Status — OK

No events flagged. Expected for a normal scrape window with no cancellations.

### Cologne Philharmonic — scraper bugs (separate issue)

The Cologne Philharmonic scraper has pre-existing data quality problems unrelated to enrichment:
- The `artist` field is already pre-populated with pipe-separated strings like `"U29-Ticket | Slava Chestiglazov | ... | WDR Sinfonieorchester"` (probably all performers concatenated)
- Some event titles are `'Favorit hinzufügen'` ("Add to favorites" — UI text accidentally captured)
- Some titles are just speaker/host names like `'Carola Kärcher'`

The scraper needs a rewrite before enrichment is meaningful for that venue.

## What Is Not Done Yet

1. **Enrichment not wired into `main.py`** — `collect_events()` still scrapes and returns raw events. Need to call `enrich(events)` in `collect_events()` after aggregating, and expose enriched fields in `index.html`.

2. **Split hallucination fix** — Options:
   - Add a validation step: only accept the artist if it literally appears as a substring of the original title
   - Expand the "these are composers" list in the prompt
   - Lower confidence threshold: instruct the model to prefer `null` when uncertain

3. **Reversed format ("Program – Artist")** — Code currently only handles `"Artist – Program"`. Need to also handle `"Program – Artist"` where the LLM identifies an artist name that appears at the END of the title.

4. **Filter prompt expansion** — Add `Vortrag`, `Lesung`, `Führung für KITAs`, and other Tonhalle-specific non-concert keywords. Consider making the filter more semantic ("is this a musical performance?") rather than keyword-based.

5. **Cologne Philharmonic scraper rewrite** — Separate task.

## Next Session Suggested Starting Point

Fix the split hallucination first — it's the most visible quality problem. The simplest fix: **only accept an artist if the candidate name is a literal substring of the original title**. This single validation in code would eliminate all the "Anne-Sophie Mutter" hallucinations since that name doesn't appear in those titles. Then tackle the reversed format and filter gaps.
