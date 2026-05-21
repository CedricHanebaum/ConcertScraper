#!/usr/bin/env python3
"""Quick health check: is Ollama running, is the model loaded, and does it return valid JSON?

Run from the project root:
    python tests/smoke_test_ollama.py

Exit code 0 = all checks pass. Exit code 1 = something is wrong.
"""

import json
import sys

import requests

OLLAMA_BASE = "http://localhost:11434"
OLLAMA_CHAT_URL = f"{OLLAMA_BASE}/api/chat"
MODEL = "llama3.2:3b"

CHECKS = []


def check(label):
    def decorator(fn):
        CHECKS.append((label, fn))
        return fn
    return decorator


@check("Ollama process reachable")
def check_reachable():
    try:
        r = requests.get(f"{OLLAMA_BASE}/api/tags", timeout=5)
        r.raise_for_status()
        return True, None
    except Exception as exc:
        return False, str(exc)


@check(f"Model '{MODEL}' available")
def check_model():
    try:
        r = requests.get(f"{OLLAMA_BASE}/api/tags", timeout=5)
        r.raise_for_status()
    except Exception as exc:
        return False, f"Could not reach Ollama: {exc}"
    models = [m["name"] for m in r.json().get("models", [])]
    # Accept both "llama3.2:1b" and "llama3.2:1b-instruct-q4_K_M" etc.
    base = MODEL.split(":")[0]
    if MODEL in models or any(m.startswith(base) for m in models):
        return True, None
    return False, f"Not found. Available models: {models or '(none)'}"


@check("Model returns valid JSON object via chat API with format:json")
def check_json_response():
    prompt = 'Return the JSON object {"status": "ok"}. No explanation.'
    try:
        resp = requests.post(
            OLLAMA_CHAT_URL,
            json={
                "model": MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "format": "json",
            },
            timeout=60,
        )
        resp.raise_for_status()
    except Exception as exc:
        return False, str(exc)
    raw = resp.json().get("message", {}).get("content", "").strip()
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return False, f"Expected a dict, got {type(parsed).__name__}: {raw!r}"
        return True, f"response: {parsed}"
    except json.JSONDecodeError as exc:
        return False, f"JSON decode error: {exc}. Raw: {raw!r}"


@check("Model classifies German concert events into object schema")
def check_domain_prompt():
    payload = json.dumps([
        {"id": "0", "title": "Beethoven Sinfonie Nr. 5", "additional_info": []},
        {"id": "1", "title": "Hausführung durch die Philharmonie", "additional_info": []},
    ], ensure_ascii=False)
    prompt = (
        'Classify each concert hall event as "concert" or "non-concert". '
        "Non-concerts include guided tours (Führung, Hausführung). "
        "Return a JSON object where each key is the event id and the value is "
        '"concert" or "non-concert".\n\n'
        f"Input:\n{payload}"
    )
    try:
        resp = requests.post(
            OLLAMA_CHAT_URL,
            json={
                "model": MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "stream": False,
                "format": "json",
            },
            timeout=90,
        )
        resp.raise_for_status()
    except Exception as exc:
        return False, str(exc)
    raw = resp.json().get("message", {}).get("content", "").strip()
    try:
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return False, f"Expected a dict, got {type(parsed).__name__}: {raw!r}"
        correct = parsed.get("0") == "concert" and parsed.get("1") == "non-concert"
        hint = " (correct)" if correct else f" (note: expected {{\"0\": \"concert\", \"1\": \"non-concert\"}}, got {parsed})"
        return True, f"response: {parsed}{hint}"
    except json.JSONDecodeError as exc:
        return False, f"JSON decode error: {exc}. Raw: {raw!r}"


def main():
    print("=== Ollama Smoke Test ===\n")
    passed = 0
    for label, fn in CHECKS:
        ok, detail = fn()
        status = "PASS" if ok else "FAIL"
        print(f"[{status}] {label}")
        if detail:
            print(f"       {detail}")
        if ok:
            passed += 1

    print(f"\n{passed}/{len(CHECKS)} checks passed")
    sys.exit(0 if passed == len(CHECKS) else 1)


if __name__ == "__main__":
    main()
