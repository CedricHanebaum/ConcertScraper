#!/usr/bin/env python3
"""Unit tests for src/enrichment/ollama.py — structural (not usefulness) failures.

All tests mock the HTTP layer; no Ollama instance required.
Run from the project root:
    python -m pytest tests/test_ollama.py -v
    # or directly:
    python tests/test_ollama.py
"""

import copy
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import requests as _requests
from enrichment.ollama import (
    _detect_status,
    _filter_non_concerts,
    _split_artist_title,
    enrich,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _event(eval_id, title, artist=None, additional_info=None):
    return {
        "_eval_id": eval_id,
        "venue": "Test Venue",
        "date_start": "2026-06-01T20:00:00",
        "title": title,
        "artist": artist,
        "url": None,
        "additional_info": additional_info or [],
        "program": [],
    }


def _mock_post(response_data):
    """Return a context-manager-compatible mock that patches requests.post."""
    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = {"response": json.dumps(response_data, ensure_ascii=False)}
    return patch("enrichment.ollama.requests.post", return_value=mock_resp)


def _mock_post_raw(raw_text):
    """Mock returning an arbitrary string as the model response (for error cases)."""
    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = {"response": raw_text}
    return patch("enrichment.ollama.requests.post", return_value=mock_resp)


# ---------------------------------------------------------------------------
# Graceful degradation
# ---------------------------------------------------------------------------

class TestGracefulDegradation(unittest.TestCase):

    def test_connection_refused_returns_events_unchanged(self):
        with patch("enrichment.ollama.requests.post", side_effect=_requests.exceptions.ConnectionError("refused")):
            events = [_event("0", "Beethoven Sinfonie Nr. 5")]
            result = enrich(copy.deepcopy(events))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["title"], "Beethoven Sinfonie Nr. 5")

    def test_timeout_returns_events_unchanged(self):
        with patch("enrichment.ollama.requests.post", side_effect=_requests.exceptions.Timeout()):
            events = [_event("0", "Mahler Sinfonie Nr. 2")]
            result = enrich(copy.deepcopy(events))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["title"], "Mahler Sinfonie Nr. 2")

    def test_malformed_json_returns_events_unchanged(self):
        with _mock_post_raw("Sorry, I cannot help with that."):
            events = [_event("0", "Brahms Requiem")]
            result = enrich(copy.deepcopy(events))
        self.assertEqual(len(result), 1)

    def test_wrong_schema_object_instead_of_array(self):
        with _mock_post_raw('{"error": "unexpected format"}'):
            events = [_event("0", "Brahms Requiem")]
            result = enrich(copy.deepcopy(events))
        self.assertEqual(len(result), 1)

    def test_http_500_returns_events_unchanged(self):
        mock_resp = MagicMock()
        mock_resp.raise_for_status.side_effect = _requests.exceptions.HTTPError("500 Server Error")
        with patch("enrichment.ollama.requests.post", return_value=mock_resp):
            events = [_event("0", "Beethoven")]
            result = enrich(copy.deepcopy(events))
        self.assertEqual(len(result), 1)

    def test_partial_failure_filter_ok_others_fail(self):
        """If split and status tasks fail, filter result still survives."""
        call_count = [0]

        def side_effect(*args, **kwargs):
            call_count[0] += 1
            if call_count[0] == 1:
                # filter task succeeds — return empty exclusion list
                mock = MagicMock()
                mock.raise_for_status = MagicMock()
                mock.json.return_value = {"response": "[]"}
                return mock
            # split and status tasks fail
            raise _requests.exceptions.ConnectionError("refused")

        with patch("enrichment.ollama.requests.post", side_effect=side_effect):
            events = [_event("0", "Beethoven Sinfonie Nr. 5")]
            result = enrich(copy.deepcopy(events))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["title"], "Beethoven Sinfonie Nr. 5")

    def test_no_internal_id_leaked_on_failure(self):
        with patch("enrichment.ollama.requests.post", side_effect=_requests.exceptions.ConnectionError()):
            events = [_event("0", "Beethoven")]
            result = enrich(copy.deepcopy(events))
        self.assertNotIn("_id", result[0])

    def test_empty_event_list(self):
        with patch("enrichment.ollama.requests.post") as mock_post:
            result = enrich([])
        mock_post.assert_not_called()
        self.assertEqual(result, [])


# ---------------------------------------------------------------------------
# Markdown fence stripping
# ---------------------------------------------------------------------------

class TestMarkdownFenceStripping(unittest.TestCase):

    def test_strips_json_code_fence(self):
        """Model wraps response in ```json ... ``` — should still parse."""
        raw = "```json\n[\"1\", \"2\"]\n```"
        with _mock_post_raw(raw):
            events = [_event("0", "Concert"), _event("1", "Tour"), _event("2", "Panel")]
            result = _filter_non_concerts(copy.deepcopy(events))
        # Events with _id "1" and "2" should be excluded
        titles = [e["title"] for e in result]
        self.assertIn("Concert", titles)
        self.assertNotIn("Tour", titles)
        self.assertNotIn("Panel", titles)

    def test_strips_plain_code_fence(self):
        raw = "```\n[\"0\"]\n```"
        with _mock_post_raw(raw):
            events = [_event("e0", "Non-concert"), _event("e1", "Concert")]
            result = _filter_non_concerts(copy.deepcopy(events))
        titles = [e["title"] for e in result]
        self.assertNotIn("Non-concert", titles)
        self.assertIn("Concert", titles)


# ---------------------------------------------------------------------------
# Filter task
# ---------------------------------------------------------------------------

class TestFilterTask(unittest.TestCase):

    def test_removes_excluded_events(self):
        events = [
            _event("e0", "Beethoven Sinfonie Nr. 5"),
            _event("e1", "Hausführung"),
            _event("e2", "Schulkonzert"),
        ]
        with _mock_post(["1", "2"]):
            result = _filter_non_concerts(copy.deepcopy(events))
        titles = [e["title"] for e in result]
        self.assertIn("Beethoven Sinfonie Nr. 5", titles)
        self.assertNotIn("Hausführung", titles)
        self.assertNotIn("Schulkonzert", titles)

    def test_empty_exclusion_list_keeps_all(self):
        events = [_event("e0", "Beethoven"), _event("e1", "Brahms")]
        with _mock_post([]):
            result = _filter_non_concerts(copy.deepcopy(events))
        self.assertEqual(len(result), 2)

    def test_exclude_all_events(self):
        events = [_event("e0", "Tour"), _event("e1", "Panel")]
        with _mock_post(["0", "1"]):
            result = _filter_non_concerts(copy.deepcopy(events))
        self.assertEqual(result, [])

    def test_no_internal_id_in_result(self):
        events = [_event("e0", "Beethoven")]
        with _mock_post([]):
            result = _filter_non_concerts(copy.deepcopy(events))
        self.assertNotIn("_id", result[0])

    def test_eval_id_preserved(self):
        events = [_event("e0", "Beethoven"), _event("e1", "Tour")]
        with _mock_post(["1"]):
            result = _filter_non_concerts(copy.deepcopy(events))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["_eval_id"], "e0")

    def test_unknown_id_in_response_is_ignored(self):
        """LLM hallucinating an id not in the payload should not crash."""
        events = [_event("e0", "Beethoven")]
        with _mock_post(["99", "100"]):
            result = _filter_non_concerts(copy.deepcopy(events))
        self.assertEqual(len(result), 1)


# ---------------------------------------------------------------------------
# Split task
# ---------------------------------------------------------------------------

class TestSplitTask(unittest.TestCase):

    def test_splits_performer_from_title(self):
        events = [_event("e0", "Anne-Sophie Mutter – Liebeserklärungen")]
        llm = [{"id": "0", "artist": "Anne-Sophie Mutter", "title": "Liebeserklärungen"}]
        with _mock_post(llm):
            result = _split_artist_title(copy.deepcopy(events))
        self.assertEqual(result[0]["artist"], "Anne-Sophie Mutter")
        self.assertEqual(result[0]["title"], "Liebeserklärungen")

    def test_null_artist_for_no_split(self):
        events = [_event("e0", "Brahms Requiem")]
        llm = [{"id": "0", "artist": None, "title": "Brahms Requiem"}]
        with _mock_post(llm):
            result = _split_artist_title(copy.deepcopy(events))
        self.assertIsNone(result[0]["artist"])
        self.assertEqual(result[0]["title"], "Brahms Requiem")

    def test_multiple_events_correct_mapping(self):
        events = [
            _event("e0", "Lang Lang – Chopin und Liszt"),
            _event("e1", "Mahler Sinfonie Nr. 2"),
        ]
        llm = [
            {"id": "0", "artist": "Lang Lang", "title": "Chopin und Liszt"},
            {"id": "1", "artist": None, "title": "Mahler Sinfonie Nr. 2"},
        ]
        with _mock_post(llm):
            result = _split_artist_title(copy.deepcopy(events))
        self.assertEqual(result[0]["artist"], "Lang Lang")
        self.assertIsNone(result[1]["artist"])

    def test_no_internal_id_in_result(self):
        events = [_event("e0", "Beethoven")]
        llm = [{"id": "0", "artist": None, "title": "Beethoven"}]
        with _mock_post(llm):
            result = _split_artist_title(copy.deepcopy(events))
        self.assertNotIn("_id", result[0])

    def test_missing_id_in_llm_response_leaves_event_unchanged(self):
        """LLM omitting an event from the response should not crash or corrupt."""
        events = [_event("e0", "Beethoven"), _event("e1", "Brahms")]
        llm = [{"id": "0", "artist": None, "title": "Beethoven"}]  # id "1" missing
        with _mock_post(llm):
            result = _split_artist_title(copy.deepcopy(events))
        self.assertEqual(len(result), 2)
        self.assertEqual(result[1]["title"], "Brahms")


# ---------------------------------------------------------------------------
# Status task
# ---------------------------------------------------------------------------

class TestStatusTask(unittest.TestCase):

    def test_detects_cancelled(self):
        events = [_event("e0", "ABGESAGT – Brahms Konzert")]
        llm = [{"id": "0", "status": "cancelled"}]
        with _mock_post(llm):
            result = _detect_status(copy.deepcopy(events))
        self.assertEqual(result[0]["status"], "cancelled")

    def test_detects_sold_out(self):
        events = [_event("e0", "Beethoven Konzert – AUSVERKAUFT")]
        llm = [{"id": "0", "status": "sold_out"}]
        with _mock_post(llm):
            result = _detect_status(copy.deepcopy(events))
        self.assertEqual(result[0]["status"], "sold_out")

    def test_detects_postponed(self):
        events = [_event("e0", "Brahms", additional_info=["VERSCHOBEN auf 15.09.2026"])]
        llm = [{"id": "0", "status": "postponed"}]
        with _mock_post(llm):
            result = _detect_status(copy.deepcopy(events))
        self.assertEqual(result[0]["status"], "postponed")

    def test_null_status_for_normal_event(self):
        events = [_event("e0", "Mahler Sinfonie Nr. 2")]
        llm = [{"id": "0", "status": None}]
        with _mock_post(llm):
            result = _detect_status(copy.deepcopy(events))
        self.assertIsNone(result[0]["status"])

    def test_status_field_added_even_when_null(self):
        events = [_event("e0", "Bruckner")]
        llm = [{"id": "0", "status": None}]
        with _mock_post(llm):
            result = _detect_status(copy.deepcopy(events))
        self.assertIn("status", result[0])

    def test_no_internal_id_in_result(self):
        events = [_event("e0", "Beethoven")]
        llm = [{"id": "0", "status": None}]
        with _mock_post(llm):
            result = _detect_status(copy.deepcopy(events))
        self.assertNotIn("_id", result[0])

    def test_multiple_events_correct_mapping(self):
        events = [
            _event("e0", "ABGESAGT – Brahms"),
            _event("e1", "Mahler Sinfonie Nr. 2"),
            _event("e2", "Beethoven – AUSVERKAUFT"),
        ]
        llm = [
            {"id": "0", "status": "cancelled"},
            {"id": "1", "status": None},
            {"id": "2", "status": "sold_out"},
        ]
        with _mock_post(llm):
            result = _detect_status(copy.deepcopy(events))
        self.assertEqual(result[0]["status"], "cancelled")
        self.assertIsNone(result[1]["status"])
        self.assertEqual(result[2]["status"], "sold_out")


if __name__ == "__main__":
    unittest.main(verbosity=2)
