"""LLM-assisted event enrichment via a local Ollama instance.

Three sequential tasks applied to the event list:
  1. Filter non-concert events (guided tours, school concerts, panels, etc.)
  2. Split combined 'Performer - Program Title' strings into artist + title
  3. Detect status markers (cancelled, sold_out, postponed)

Each task is independent: failure of one does not abort the others.
All tasks degrade gracefully -- on any error the events are returned unchanged.

Usage:
    from enrichment.ollama import enrich
    events = enrich(events)  # safe to call even if Ollama is not running
"""

import json
import logging
from concurrent.futures import ThreadPoolExecutor

import requests

log = logging.getLogger(__name__)

OLLAMA_URL = "http://localhost:11434/api/chat"
MODEL = "llama3.2:3b"

# Per-event binary classification prompt.
# Response schema: {"is_concert": true} or {"is_concert": false}
_FILTER_PROMPT_PER_EVENT = """\
You are classifying events at a classical music concert hall.
Decide if this event is a standard concert open to general audiences.

Return false for:
- Guided tours, building tours, backstage visits (Führung, Hausfuehrung, Backstage)
- Lectures, talks, readings (Vortrag, Lesung, Podiumsdiskussion)
- Panel discussions, workshops
- School or class concerts (Schulkonzert, für Grundschulen, Schulveranstaltung)
- Baby or toddler events (für 0-2 Jahre, für Kleinkinder, Babykonzert)
- Children's concerts (Kinderkonzert, für KITAs, für Kindergärten)
- Administrative or placeholder entries

Return true for:
- Orchestral concerts, chamber music, recitals, opera, choral works
- Jazz, world music, contemporary, pop concerts at the venue
- Named series like Silvesterkonzert, Neujahrskonzert, Abonnementkonzert

Respond with JSON only: {{"is_concert": true}} or {{"is_concert": false}}

Title: {title}
Additional info: {additional_info}"""

# Targeted prompt for titles that already contain the word "Konzert".
# The model only needs to check for the narrow override condition.
_FILTER_PROMPT_KONZERT = """\
This event title contains the word "Konzert".
Return false ONLY if it is explicitly a concert for school classes, children, or babies \
(e.g. Schulkonzert, Kinderkonzert, Babykonzert, für KITAs, für Grundschulen, für 0-2 Jahre).
Otherwise return true.

Respond with JSON only: {{"is_concert": true}} or {{"is_concert": false}}

Title: {title}
Additional info: {additional_info}"""

# Response schema: {"<id>": <performer_name_or_null>, ...}
# Title splitting is done in code to avoid LLM text corruption.
_SPLIT_PROMPT = """\
Some concert titles combine a performing artist with the program name using a dash: \
"Performer - Program Title". Identify the performing artist for each event.

Rules:
1. Performing artists are soloists, conductors, or ensembles \
(e.g. "Anne-Sophie Mutter", "Lang Lang", "Yuja Wang").
2. Composer names (Brahms, Beethoven, Mahler, Bruckner, Bach, Schubert, etc.) \
are NOT performing artists -- return null for those.
3. If the title has no dash, return null.
4. null means JSON null, not the string "null".

Return a JSON object mapping each id to the performer name string, or null.
Format: {{"<id>": <performer_name_string_or_null>}}
Every id from the input must be a key.

Input:
{payload}"""

# Response schema: {"<id>": "cancelled" | "sold_out" | "postponed" | null, ...}
_STATUS_PROMPT = """\
Check each concert event for German status markers. \
Look in both "title" and "additional_info" fields.

Marker mapping:
- ABGESAGT or Abgesagt anywhere in title -> "cancelled"
- AUSVERKAUFT or Ausverkauft anywhere in title -> "sold_out"
- VERSCHOBEN or Verschoben in title or additional_info -> "postponed"
- No marker found -> null (JSON null, not the string "null")

Return a JSON object. Every id from the input must be a key.
Format: {{"<id>": "cancelled" | "sold_out" | "postponed" | null}}

Input:
{payload}"""


def _plain(text):
    # Replace typographic chars that confuse small LLMs in JSON payloads.
    return (
        text
        .replace("«", "'")   # left-pointing double angle quotation mark: <<
        .replace("»", "'")   # right-pointing double angle quotation mark: >>
        .replace("“", "'")   # left double quotation mark
        .replace("”", "'")   # right double quotation mark
    )


def enrich(events):
    """Enrich events with LLM assistance. Returns events unchanged on any failure."""
    if not events:
        return events
    try:
        events = _filter_non_concerts(events)
    except Exception as exc:
        log.warning("ollama filter task failed: %s", exc)
    try:
        events = _split_artist_title(events)
    except Exception as exc:
        log.warning("ollama split task failed: %s", exc)
    try:
        events = _detect_status(events)
    except Exception as exc:
        log.warning("ollama status task failed: %s", exc)
    return events


def _call_ollama(prompt):
    resp = requests.post(
        OLLAMA_URL,
        json={
            "model": MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "stream": False,
            "format": "json",
            "options": {"temperature": 0},
        },
        timeout=120,
    )
    resp.raise_for_status()
    raw = resp.json()["message"]["content"].strip()
    return json.loads(raw)


def _classify_one(event):
    """Returns True if the event is a concert. Defaults to True on any error."""
    try:
        title = _plain(event["title"])
        additional_info = json.dumps(event.get("additional_info", []), ensure_ascii=False)
        if "konzert" in title.lower():
            prompt = _FILTER_PROMPT_KONZERT.format(title=title, additional_info=additional_info)
        else:
            prompt = _FILTER_PROMPT_PER_EVENT.format(title=title, additional_info=additional_info)
            program = event.get("program", [])
            if program:
                prompt += f"\nProgram: {json.dumps(program, ensure_ascii=False)}"
        result = _call_ollama(prompt)
        return bool(result.get("is_concert", True))
    except Exception as exc:
        log.warning("ollama filter for %r failed: %s", event.get("title", ""), exc)
        return True


def _filter_non_concerts(events):
    # Events with a populated program are confirmed concerts — skip the LLM.
    needs_classify = [e for e in events if not e.get("program")]

    with ThreadPoolExecutor(max_workers=8) as pool:
        keep_flags = list(pool.map(_classify_one, needs_classify))
    llm_kept = {id(e) for e, keep in zip(needs_classify, keep_flags) if keep}

    return [e for e in events if e.get("program") or id(e) in llm_kept]


def _split_artist_title(events):
    # Process one event at a time: the 3b model gives up (returns {}) on larger batches.
    for e in events:
        if " – " not in e["title"] and " — " not in e["title"] and " - " not in e["title"]:
            continue  # skip events with no dash at all — nothing to split
        payload = json.dumps([{"id": "0", "title": _plain(e["title"])}], ensure_ascii=False)
        try:
            result = _call_ollama(_SPLIT_PROMPT.format(payload=payload))
            artist = result.get("0")
            if artist == "null":
                artist = None
            if not artist:
                continue
            # Compute title by stripping the artist prefix from the original.
            # Avoids trusting the LLM to reproduce title text exactly.
            original = e["title"]
            for sep in (" – ", " — ", " - "):
                prefix = artist + sep
                if original.startswith(prefix):
                    e["artist"] = artist
                    e["title"] = original[len(prefix):]
                    break
            else:
                e["artist"] = artist  # couldn't locate separator; keep original title
        except Exception as exc:
            log.warning("ollama split for %r failed: %s", e.get("title", ""), exc)
    return events


def _detect_status(events):
    for i, e in enumerate(events):
        e["_id"] = str(i)
    try:
        payload = [
            {"id": e["_id"], "title": _plain(e["title"]), "additional_info": e.get("additional_info", [])}
            for e in events
        ]
        statuses = _call_ollama(
            _STATUS_PROMPT.format(payload=json.dumps(payload, ensure_ascii=False))
        )
        for e in events:
            status = statuses.get(e["_id"])
            if status == "null":  # guard: model sometimes emits the string "null"
                status = None
            e["status"] = status
    finally:
        for e in events:
            e.pop("_id", None)
    return events
