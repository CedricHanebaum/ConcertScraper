"""LLM-assisted event enrichment via a local Ollama instance.

Three sequential tasks applied to the event list:
  1. Filter non-concert events (guided tours, school concerts, panels, etc.)
  2. Split combined 'Performer – Program Title' strings into artist + title
  3. Detect status markers (cancelled, sold_out, postponed)

Each task is independent: failure of one does not abort the others.
All tasks degrade gracefully — on any error the events are returned unchanged.

Usage:
    from enrichment.ollama import enrich
    events = enrich(events)  # safe to call even if Ollama is not running
"""

import json
import logging

import requests

log = logging.getLogger(__name__)

OLLAMA_URL = "http://localhost:11434/api/generate"
MODEL = "llama3.2:1b"

_FILTER_PROMPT = """\
You are classifying concert hall events. Given the JSON array below, return a \
JSON array of "id" string values for events that are NOT musical performances \
(e.g. guided tours, building visits, children's workshops, school concerts, \
panel discussions, administrative entries). \
Return only the JSON array with no explanation and no markdown fences.

Events:
{payload}"""

_SPLIT_PROMPT = """\
You are extracting structured data from concert event titles. For each event \
in the JSON array below, determine if the "title" field contains a performer \
name and a program/concert title combined, separated by a dash or em-dash \
(e.g. "Anne-Sophie Mutter – Liebeserklärungen"). If so, split them. \
If the text before the dash is a composer name rather than a performer \
(e.g. "Brahms – Ein deutsches Requiem"), do NOT split — leave artist as null. \
Return a JSON array of objects with "id", "artist" (string or null), and \
"title" (the cleaned program title). \
Return only the JSON array with no explanation and no markdown fences.

Events:
{payload}"""

_STATUS_PROMPT = """\
You are detecting special status markers in concert event data. For each event \
in the JSON array below, detect if the title or additional_info signals a \
special event status. Return a JSON array of objects with "id" and "status". \
"status" must be one of: "cancelled", "sold_out", "postponed", or null. \
Return only the JSON array with no explanation and no markdown fences.

Events:
{payload}"""


def enrich(events: list[dict]) -> list[dict]:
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


def _call_ollama(prompt: str) -> object:
    resp = requests.post(
        OLLAMA_URL,
        json={"model": MODEL, "prompt": prompt, "stream": False},
        timeout=120,
    )
    resp.raise_for_status()
    raw = resp.json()["response"].strip()
    # Strip markdown code fences that some models add (```json ... ```)
    if raw.startswith("```"):
        lines = raw.split("\n")
        raw = "\n".join(lines[1:])
        if raw.rstrip().endswith("```"):
            raw = raw[: raw.rstrip().rfind("```")]
    return json.loads(raw.strip())


def _filter_non_concerts(events: list[dict]) -> list[dict]:
    for i, e in enumerate(events):
        e["_id"] = str(i)
    try:
        payload = [
            {"id": e["_id"], "title": e["title"], "additional_info": e.get("additional_info", [])}
            for e in events
        ]
        excluded_ids = set(_call_ollama(_FILTER_PROMPT.format(payload=json.dumps(payload, ensure_ascii=False))))
        result = [e for e in events if e["_id"] not in excluded_ids]
    finally:
        for e in events:
            e.pop("_id", None)
    return result


def _split_artist_title(events: list[dict]) -> list[dict]:
    for i, e in enumerate(events):
        e["_id"] = str(i)
    try:
        payload = [
            {"id": e["_id"], "title": e["title"], "artist": e.get("artist")}
            for e in events
        ]
        splits = {
            item["id"]: item
            for item in _call_ollama(_SPLIT_PROMPT.format(payload=json.dumps(payload, ensure_ascii=False)))
        }
        for e in events:
            if e["_id"] in splits:
                s = splits[e["_id"]]
                e["artist"] = s.get("artist")
                e["title"] = s.get("title", e["title"])
    finally:
        for e in events:
            e.pop("_id", None)
    return events


def _detect_status(events: list[dict]) -> list[dict]:
    for i, e in enumerate(events):
        e["_id"] = str(i)
    try:
        payload = [
            {"id": e["_id"], "title": e["title"], "additional_info": e.get("additional_info", [])}
            for e in events
        ]
        statuses = {
            item["id"]: item.get("status")
            for item in _call_ollama(_STATUS_PROMPT.format(payload=json.dumps(payload, ensure_ascii=False)))
        }
        for e in events:
            e["status"] = statuses.get(e["_id"])
    finally:
        for e in events:
            e.pop("_id", None)
    return events
