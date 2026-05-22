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
- `tests/test_filter_live.py` — live validation and batch size comparison tool (see below)
- `tests/fixtures/ground_truth.json` — 8 filter cases, 5 split cases, 6 status cases
- `scripts/setup.sh` / `scripts/teardown.sh` — deployment and teardown scripts
- Model: `llama3.2:3b`
- Scrapers: Cologne Philharmonic, Tonhalle Düsseldorf, Philharmonie Essen, Konzerthaus Dortmund

## Filter — Current Approach and Accuracy

### Approach

The filter uses **per-event binary classification** with parallel execution (8 workers via `ThreadPoolExecutor`). Each event gets its own LLM call and the model returns `{"is_concert": true/false}`.

Two optimisations layer on top:

1. **Program pre-filter** — events with a non-empty `program` list are confirmed concerts (the program was fetched from the detail page only for real performances). These skip the LLM entirely.

2. **Konzert-routing** — if `"konzert"` appears in the title, a shorter targeted prompt is used. Its only task is to rule out the narrow exception case (Schulkonzert, Kinderkonzert, Babykonzert). This avoids the general prompt's tendency to over-filter anything with unfamiliar secondary words alongside "Konzert".

### Why Per-Event Over Batching

The initial implementation used batch classification (all events in one prompt). This was replaced because:
- The 3b model returns `{}` non-deterministically on large payloads
- Typographic guillemet characters (`»«`) caused the model to abandon entire batches
- A single bad event in a batch affected all others
- Per-event isolates failures gracefully (defaults to keep=True on any error)

### Accuracy — Live Data Review (Tonhalle Düsseldorf, 341 events)

Manual review of the full filtered and kept lists from a live scrape. True ground truth: ~161 events should be filtered, ~180 should be kept.

| Error type | Count | Examples |
|---|---|---|
| False positives (wrongly filtered) | 14 | Valentinskonzert, Skyline Konzert IV, Relaxed Performance ×5, Martin Kohlstedt, Höhner ×2 |
| False negatives (wrongly kept) | 9 | Atze Schröder, Bastian Pastewka, Ferdinand von Schirach ×2, MOOD WALK, Robert Schumann Vortrag, Timon Krause |

**Per-event accuracy: 93.3%** (318/341 correct)

Notable false positive patterns: relaxed/accessible concert formats (Barrierearmes Konzert), informal outdoor concert series (Skyline Konzert), pop/folk concerts with unfamiliar artist names.

Notable false negative patterns: comedian/author shows where the artist is not well-known as such ("Vortrag" in the title was still kept — known prompt gap), art/performance events that don't signal non-concert clearly in the title.

## Batch Size Comparison — Experiment and Rejection

### What Was Tested

A comparison was run to determine whether fixed-size batching could recover speed at acceptable accuracy cost. Batch classification uses a single unified prompt returning `{"<id>": true/false}` for all events in the batch. Test infrastructure lives in `tests/test_filter_live.py --compare` and is deliberately kept out of `src/enrichment/` since it was exploratory.

Batch sizes tested: 10, 20, 50, 100. Same program pre-filter applied. Batches parallelised with up to 8 workers.

### Results (Tonhalle Düsseldorf, 341 events, manual accuracy review)

| Mode | Time | Speed | Filtered | FP | FN | Errors | Accuracy |
|---|---|---|---|---|---|---|---|
| per-event | 51.5s | 6.6/s | 166 | 14 | 9 | 23 | **93.3%** |
| batch-10 | 28.2s | 12.1/s | 137 | 8 | 32 | 40 | **88.3%** |
| batch-20 | 28.6s | 11.9/s | 139 | 8 | 30 | 38 | **88.9%** |
| batch-50 | 30.0s | 11.4/s | 133 | 8 | 36 | 44 | **87.1%** |
| batch-100 | 24.4s | 14.0/s | 55 | 2 | 108 | 110 | **67.7%** |

FP = events removed that are true concerts. FN = events kept that are true non-concerts.

### Why Batching Was Rejected

**Speed gains are modest and plateau.** Batch-10 through batch-50 all take 28–30s. Larger batches take longer per call — Ollama inference time scales with payload size, roughly cancelling out the reduced call count. Per-event already parallelises 8 calls at once, so the call overhead advantage of batching is narrow.

**Accuracy drops are unacceptable.** The best batch result (batch-20, 88.9%) is 4.4 percentage points below per-event. At 341 events that represents ~15 extra errors per run. The misses are systematic: batch models fail on structurally similar events that appear repeatedly (children's week series, multi-instance programs, events with genre cues the model doesn't recognise in context). The per-event konzert-routing prompt also cannot be applied per-batch without splitting the batch, which eliminates most of the speed benefit.

**Batch-100 is non-functional.** Keeps 286/341 events including the explicitly-labelled guided tour "Von Sternen zu Stars – Guided tour through the Tonhalle". At 100 events per prompt the 3b model effectively gives up classifying and defaults to keeping everything.

**Conclusion:** For llama3.2:3b, the per-event approach is both more accurate and only modestly slower. If throughput becomes a real concern, the right lever is a faster or more capable model, not batching.

## Prompt Engineering Journey

### Model Selection

- **llama3.2:1b** — too small. Returned `{}` for batch prompts, hallucinated wrong field names, produced "Abgesagt" for every status event regardless of content.
- **llama3.2:3b** — acceptable quality for the filter task after per-event refactoring and prompt tuning.

### Filter Prompt Iterations

- **v1 (batch, free-form)** — "which are not concerts?" — missed Schulkonzert, misclassified Silvesterkonzert
- **v2 (batch with examples)** — example IDs bled into the output dict
- **v3 (per-event, single unified prompt)** — regressed on events containing "Konzert" with unfamiliar secondary words (Festkonzert, Weihnachtskonzert, Überraschungskonzert wrongly filtered)
- **Final (per-event, two-prompt routing)** — konzert-path uses a narrow override prompt; non-konzert path uses the full general prompt. Eliminated the "Konzert + unknown word" regressions while preserving general accuracy.

### Key Technical Discoveries

- `»«` guillemets in a payload (e.g. Mahler title "»Auferstehung«") caused llama3.2:3b to return `{}` for the entire batch. Added `_plain()` helper to normalise typographic quotes before sending payloads.
- `temperature=0` is not strictly deterministic with GPU floating-point; the same prompt can return `{}` on one call and correct output on the next. Per-event processing reduces this risk — a single failed call affects only one event.
- Events with a non-empty `program` field are proof of a concert (populated by the detail-page scraper for real performance events only). Skipping LLM for these saves time and eliminates false positives from opaque artist names.

## Known Remaining Issues

### Filter gaps (per-event, 93.3%)

**False positives** — events correctly classified as concerts by a human but wrongly filtered:
- Relaxed/accessible concert formats (Barrierearmes Konzert, Relaxed Performance für Familien) — no signal in the prompt
- Informal outdoor series (Skyline Konzert) — "Skyline" confuses the model
- Pop/folk concerts where the artist is unknown to the model (Höhner, Martin Kohlstedt)

**False negatives** — non-concert events that slip through:
- Comedy/author shows where the persona is not recognised as such ("Schroeder geht ins Konzert" filtered as intro series but "Florian Schroeder – Schluss jetzt!" kept as a concert)
- Events with "Vortrag" or "Talk" in the subtitle rather than the title (the model reads the title field; subtitle is in `additional_info` which is passed but less weighted)
- Art/performance hybrids without clear non-concert keywords

### Split hallucinations (not addressed this session)

The `_split_artist_title` task has known quality issues documented from an earlier session. Not worked on per the user's instruction to focus only on the filter.

- Hallucinated artist names: model invents "Anne-Sophie Mutter" for ambiguous titles
- Composer names not always rejected (Ravel, Strawinsky returned as artist)
- Reversed format ("Program – Artist") not handled; code only strips artist from the start

### Cologne Philharmonic scraper (separate issue)

Pre-existing data quality problems unrelated to enrichment:
- `artist` field pre-populated with pipe-separated concatenated values
- Some event titles are UI text accidentally captured ("Favorit hinzufügen")

### Enrichment not wired into `main.py`

`collect_events()` still returns raw unfiltered events. `enrich(events)` from `src/enrichment/ollama.py` needs to be called after aggregating events, and enriched fields need to be exposed in `index.html`.

## Suggested Next Steps

1. **Wire enrichment into `main.py`** — call `enrich(events)` in `collect_events()`, expose `artist` and `status` fields in the template.
2. **Fix split hallucinations** — simplest fix: only accept an artist name if it appears as a literal substring of the original title. Eliminates all "Anne-Sophie Mutter" fabrications.
3. **Address Cologne scraper data quality** — rewrite scraper before enrichment is meaningful for that venue.
4. **Expand filter prompt for known false negatives** — add `Vortrag`, `Lesung`, `Relaxed Performance` (keep), and comedian name patterns.
