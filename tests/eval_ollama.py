#!/usr/bin/env python3
"""Evaluates Ollama enrichment quality against the labeled ground-truth fixture.

Requires Ollama running with the configured model. Tests usefulness, not just
correctness — i.e., whether the LLM answers are actually right.

Run from the project root:
    python tests/eval_ollama.py

Exit code 0 = all tasks meet their quality thresholds.
Exit code 1 = at least one task failed or errored.

Thresholds (conservative — tune as the model improves):
    Filter: recall >= 0.80, precision >= 0.70
    Split:  accuracy >= 0.80  (exact match on both artist and title)
    Status: recall >= 0.80  (on non-null statuses)
"""

import copy
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from enrichment.ollama import _detect_status, _filter_non_concerts, _split_artist_title

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "ground_truth.json"

FILTER_RECALL_THRESHOLD = 0.80
FILTER_PRECISION_THRESHOLD = 0.70
SPLIT_ACCURACY_THRESHOLD = 0.80
STATUS_RECALL_THRESHOLD = 0.80


# ---------------------------------------------------------------------------
# Task evaluators
# ---------------------------------------------------------------------------

def evaluate_filter(cases: dict) -> bool:
    events = copy.deepcopy(cases["events"])
    all_ids = {e["_eval_id"] for e in events}
    expected_filtered = set(cases["expected_filtered_ids"])
    expected_kept = set(cases["expected_kept_ids"])

    result = _filter_non_concerts(events)
    kept_ids = {e["_eval_id"] for e in result}
    filtered_ids = all_ids - kept_ids

    tp = len(filtered_ids & expected_filtered)   # correctly excluded non-concerts
    fp = len(filtered_ids & expected_kept)        # wrongly excluded real concerts
    fn = len(expected_filtered - filtered_ids)    # non-concerts we missed

    precision = tp / (tp + fp) if (tp + fp) > 0 else 1.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 1.0

    print("--- Filter Task ---")
    print(f"  Non-concerts in fixture : {len(expected_filtered)}")
    print(f"  Real concerts in fixture: {len(expected_kept)}")
    print(f"  LLM filtered            : {len(filtered_ids)}  {sorted(filtered_ids)}")
    print(f"  True positives          : {tp}")
    print(f"  False positives         : {fp}  {sorted(filtered_ids & expected_kept) or '(none)'}")
    print(f"  False negatives         : {fn}  {sorted(expected_filtered - filtered_ids) or '(none)'}")
    print(f"  Precision : {precision:.0%}  (threshold >= {FILTER_PRECISION_THRESHOLD:.0%})")
    print(f"  Recall    : {recall:.0%}  (threshold >= {FILTER_RECALL_THRESHOLD:.0%})")

    passed = precision >= FILTER_PRECISION_THRESHOLD and recall >= FILTER_RECALL_THRESHOLD
    print(f"  => {'PASS' if passed else 'FAIL'}")
    return passed


def evaluate_split(cases: dict) -> bool:
    events = copy.deepcopy(cases["events"])
    expected_by_id = {e["_eval_id"]: e for e in cases["expected"]}

    result = _split_artist_title(events)
    result_by_id = {e["_eval_id"]: e for e in result}

    total = len(expected_by_id)
    correct = 0
    failures = []

    for eval_id, exp in expected_by_id.items():
        got = result_by_id.get(eval_id)
        if got is None:
            failures.append(f"  [{eval_id}] MISSING from output")
            continue
        artist_ok = got.get("artist") == exp.get("artist")
        title_ok = got.get("title") == exp.get("title")
        if artist_ok and title_ok:
            correct += 1
        else:
            failures.append(f"  [{eval_id}] title={exp['title']!r}")
            if not artist_ok:
                failures.append(f"           artist  expected={exp['artist']!r}  got={got.get('artist')!r}")
            if not title_ok:
                failures.append(f"           title   expected={exp['title']!r}  got={got.get('title')!r}")

    accuracy = correct / total if total > 0 else 1.0

    print("\n--- Artist/Title Split Task ---")
    print(f"  Events   : {total}")
    print(f"  Correct  : {correct}/{total}")
    print(f"  Accuracy : {accuracy:.0%}  (threshold >= {SPLIT_ACCURACY_THRESHOLD:.0%})")
    for line in failures:
        print(line)

    passed = accuracy >= SPLIT_ACCURACY_THRESHOLD
    print(f"  => {'PASS' if passed else 'FAIL'}")
    return passed


def evaluate_status(cases: dict) -> bool:
    events = copy.deepcopy(cases["events"])
    expected_by_id = {e["_eval_id"]: e.get("status") for e in cases["expected"]}

    result = _detect_status(events)
    result_by_id = {e["_eval_id"]: e.get("status") for e in result}

    non_null_expected = {k: v for k, v in expected_by_id.items() if v is not None}
    total_non_null = len(non_null_expected)
    tp = sum(1 for k, v in non_null_expected.items() if result_by_id.get(k) == v)
    fp = sum(1 for k, v in result_by_id.items() if v is not None and expected_by_id.get(k) is None)

    failures = []
    for eval_id, exp_status in expected_by_id.items():
        got_status = result_by_id.get(eval_id)
        if got_status != exp_status:
            failures.append(f"  [{eval_id}] expected={exp_status!r}  got={got_status!r}")

    recall = tp / total_non_null if total_non_null > 0 else 1.0

    print("\n--- Status Detection Task ---")
    print(f"  Events with non-null status: {total_non_null}")
    print(f"  Correctly detected         : {tp}/{total_non_null}")
    print(f"  False positives            : {fp}")
    print(f"  Recall : {recall:.0%}  (threshold >= {STATUS_RECALL_THRESHOLD:.0%})")
    for line in failures:
        print(line)

    passed = recall >= STATUS_RECALL_THRESHOLD
    print(f"  => {'PASS' if passed else 'FAIL'}")
    return passed


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    print("=== Ollama Enrichment Quality Evaluation ===")
    print(f"Fixture: {FIXTURE_PATH}\n")

    try:
        data = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
    except FileNotFoundError:
        print(f"ERROR: fixture not found at {FIXTURE_PATH}")
        sys.exit(1)

    results = []

    for task_name, evaluator, key in [
        ("filter_task", evaluate_filter, "filter_task"),
        ("split_task", evaluate_split, "split_task"),
        ("status_task", evaluate_status, "status_task"),
    ]:
        try:
            results.append(evaluator(data[key]))
        except Exception as exc:
            print(f"\n--- {key} ---")
            print(f"  ERROR: {exc}")
            print(f"  => FAIL")
            results.append(False)

    overall = all(results)
    print(f"\n{'=' * 44}")
    print(f"OVERALL: {'PASS' if overall else 'FAIL'}  ({sum(results)}/{len(results)} tasks passed)")
    sys.exit(0 if overall else 1)


if __name__ == "__main__":
    main()
