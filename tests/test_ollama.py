#!/usr/bin/env python3
"""Unit tests for src/enrichment/ollama.py — structural (not usefulness) failures.

All tests mock the HTTP layer; no Ollama instance required.
Run from the project root:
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
    """Mock requests.post returning a valid chat-API JSON response."""
    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = {
        "message": {"content": json.dumps(response_data, ensure_ascii=False)}
    }
    return patch("enrichment.ollama.requests.post", return_value=mock_resp)


def _mock_post_raw(raw_text):
    """Mock returning an arbitrary string as the model's message content."""
    mock_resp = MagicMock()
    mock_resp.raise_for_status = MagicMock()
    mock_resp.json.return_value = {"message": {"content": raw_text}}
    return patch("enrichment.ollama.requests.post", return_value=mock_resp)


# ---------------------------------------------------------------------------
# Graceful degradation
# ---------------------------------------------------------------------------

class TestGracefulDegradation(unittest.TestCase):

    def test_connection_refused_returns_events_unchanged(self):
        with patch("enrichment.ollama.requests.post",
                   side_effect=_requests.exceptions.ConnectionError("refused")):
            events = [_event("0", "Beethoven Sinfonie Nr. 5")]
            result = enrich(copy.deepcopy(events))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["title"], "Beethoven Sinfonie Nr. 5")

    def test_timeout_returns_events_unchanged(self):
        with patch("enrichment.ollama.requests.post",
                   side_effect=_requests.exceptions.Timeout()):
            events = [_event("0", "Mahler Sinfonie Nr. 2")]
            result = enrich(copy.deepcopy(events))
        self.assertEqual(len(result), 1)

    def test_malformed_json_returns_events_unchanged(self):
        with _mock_post_raw("Sorry, I cannot help with that."):
            events = [_event("0", "Brahms Requiem")]
            result = enrich(copy.deepcopy(events))
        self.assertEqual(len(result), 1)

    def test_array_instead_of_object_returns_events_unchanged(self):
        """If LLM returns a JSON array instead of the expected object, degrade."""
        with _mock_post_raw("[]"):
            events = [_event("0", "Brahms Requiem")]
            result = enrich(copy.deepcopy(events))
        self.assertEqual(len(result), 1)

    def test_http_500_returns_events_unchanged(self):
        mock_resp = MagicMock()
        mock_resp.raise_for_status.side_effect = _requests.exceptions.HTTPError("500")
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
                mock = MagicMock()
                mock.raise_for_status = MagicMock()
                mock.json.return_value = {"message": {"content": '{"non_concerts": []}'}}
                return mock
            raise _requests.exceptions.ConnectionError("refused")

        with patch("enrichment.ollama.requests.post", side_effect=side_effect):
            events = [_event("0", "Beethoven Sinfonie Nr. 5")]
            result = enrich(copy.deepcopy(events))
        self.assertEqual(len(result), 1)

    def test_no_internal_id_leaked_on_failure(self):
        with patch("enrichment.ollama.requests.post",
                   side_effect=_requests.exceptions.ConnectionError()):
            events = [_event("0", "Beethoven")]
            result = enrich(copy.deepcopy(events))
        self.assertNotIn("_id", result[0])

    def test_empty_event_list(self):
        with patch("enrichment.ollama.requests.post") as mock_post:
            result = enrich([])
        mock_post.assert_not_called()
        self.assertEqual(result, [])


# ---------------------------------------------------------------------------
# Filter task
# ---------------------------------------------------------------------------

class TestFilterTask(unittest.TestCase):
    # Response schema: {"non_concerts": ["<id>", ...]}

    def test_removes_non_concerts(self):
        events = [
            _event("e0", "Beethoven Sinfonie Nr. 5"),
            _event("e1", "Hausführung"),
            _event("e2", "Schulkonzert"),
        ]
        with _mock_post({"non_concerts": ["1", "2"]}):
            result = _filter_non_concerts(copy.deepcopy(events))
        titles = [e["title"] for e in result]
        self.assertIn("Beethoven Sinfonie Nr. 5", titles)
        self.assertNotIn("Hausführung", titles)
        self.assertNotIn("Schulkonzert", titles)

    def test_all_concerts_keeps_all(self):
        events = [_event("e0", "Beethoven"), _event("e1", "Brahms")]
        with _mock_post({"non_concerts": []}):
            result = _filter_non_concerts(copy.deepcopy(events))
        self.assertEqual(len(result), 2)

    def test_exclude_all_events(self):
        events = [_event("e0", "Tour"), _event("e1", "Panel")]
        with _mock_post({"non_concerts": ["0", "1"]}):
            result = _filter_non_concerts(copy.deepcopy(events))
        self.assertEqual(result, [])

    def test_no_internal_id_in_result(self):
        events = [_event("e0", "Beethoven")]
        with _mock_post({"non_concerts": []}):
            result = _filter_non_concerts(copy.deepcopy(events))
        self.assertNotIn("_id", result[0])

    def test_eval_id_preserved(self):
        events = [_event("e0", "Beethoven"), _event("e1", "Tour")]
        with _mock_post({"non_concerts": ["1"]}):
            result = _filter_non_concerts(copy.deepcopy(events))
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["_eval_id"], "e0")

    def test_unknown_id_in_response_is_ignored(self):
        """LLM hallucinating an id not in the payload should not crash."""
        events = [_event("e0", "Beethoven")]
        with _mock_post({"non_concerts": ["99"]}):
            result = _filter_non_concerts(copy.deepcopy(events))
        self.assertEqual(len(result), 1)


# ---------------------------------------------------------------------------
# Split task
# ---------------------------------------------------------------------------

class TestSplitTask(unittest.TestCase):
    # The split task calls the LLM once per event that contains a dash.
    # The LLM returns {"0": <performer_name_or_null>}.
    # Title computation is done in code, not by the LLM.

    def test_splits_performer_from_title(self):
        events = [_event("e0", "Anne-Sophie Mutter – Liebeserklärungen")]
        with _mock_post({"0": "Anne-Sophie Mutter"}):
            result = _split_artist_title(copy.deepcopy(events))
        self.assertEqual(result[0]["artist"], "Anne-Sophie Mutter")
        self.assertEqual(result[0]["title"], "Liebeserklärungen")

    def test_null_artist_for_no_split(self):
        """Event with no dash: LLM is never called; artist stays None."""
        events = [_event("e0", "Brahms Requiem")]
        with patch("enrichment.ollama.requests.post") as mock_post:
            result = _split_artist_title(copy.deepcopy(events))
        mock_post.assert_not_called()
        self.assertIsNone(result[0]["artist"])
        self.assertEqual(result[0]["title"], "Brahms Requiem")

    def test_string_null_normalised_to_none(self):
        """Model sometimes emits the string 'null' instead of JSON null."""
        events = [_event("e0", "Unknown – Brahms Requiem")]
        with _mock_post({"0": "null"}):
            result = _split_artist_title(copy.deepcopy(events))
        self.assertIsNone(result[0]["artist"])

    def test_multiple_events_correct_mapping(self):
        """Event with dash gets split; event without dash is left unchanged."""
        events = [
            _event("e0", "Lang Lang – Chopin und Liszt"),
            _event("e1", "Mahler Sinfonie Nr. 2"),
        ]
        # Only "Lang Lang" event has a dash, so LLM is called once.
        with _mock_post({"0": "Lang Lang"}):
            result = _split_artist_title(copy.deepcopy(events))
        self.assertEqual(result[0]["artist"], "Lang Lang")
        self.assertEqual(result[0]["title"], "Chopin und Liszt")
        self.assertIsNone(result[1]["artist"])

    def test_no_internal_id_in_result(self):
        """No _id field should be visible on events without a dash."""
        events = [_event("e0", "Beethoven")]
        with patch("enrichment.ollama.requests.post") as mock_post:
            result = _split_artist_title(copy.deepcopy(events))
        self.assertNotIn("_id", result[0])

    def test_no_dash_skips_llm_call(self):
        """Events without a dash must not trigger an LLM call."""
        events = [_event("e0", "Beethoven"), _event("e1", "Brahms")]
        with patch("enrichment.ollama.requests.post") as mock_post:
            result = _split_artist_title(copy.deepcopy(events))
        mock_post.assert_not_called()
        self.assertEqual(len(result), 2)
        self.assertEqual(result[1]["title"], "Brahms")


# ---------------------------------------------------------------------------
# Status task
# ---------------------------------------------------------------------------

class TestStatusTask(unittest.TestCase):

    def test_detects_cancelled(self):
        events = [_event("e0", "ABGESAGT – Brahms Konzert")]
        with _mock_post({"0": "cancelled"}):
            result = _detect_status(copy.deepcopy(events))
        self.assertEqual(result[0]["status"], "cancelled")

    def test_detects_sold_out(self):
        events = [_event("e0", "Beethoven Konzert – AUSVERKAUFT")]
        with _mock_post({"0": "sold_out"}):
            result = _detect_status(copy.deepcopy(events))
        self.assertEqual(result[0]["status"], "sold_out")

    def test_detects_postponed(self):
        events = [_event("e0", "Brahms", additional_info=["VERSCHOBEN auf 15.09.2026"])]
        with _mock_post({"0": "postponed"}):
            result = _detect_status(copy.deepcopy(events))
        self.assertEqual(result[0]["status"], "postponed")

    def test_null_status_for_normal_event(self):
        events = [_event("e0", "Mahler Sinfonie Nr. 2")]
        with _mock_post({"0": None}):
            result = _detect_status(copy.deepcopy(events))
        self.assertIsNone(result[0]["status"])

    def test_string_null_normalised_to_none(self):
        events = [_event("e0", "Bruckner")]
        with _mock_post({"0": "null"}):
            result = _detect_status(copy.deepcopy(events))
        self.assertIsNone(result[0]["status"])

    def test_status_field_present_even_when_null(self):
        events = [_event("e0", "Bruckner")]
        with _mock_post({"0": None}):
            result = _detect_status(copy.deepcopy(events))
        self.assertIn("status", result[0])

    def test_no_internal_id_in_result(self):
        events = [_event("e0", "Beethoven")]
        with _mock_post({"0": None}):
            result = _detect_status(copy.deepcopy(events))
        self.assertNotIn("_id", result[0])

    def test_multiple_events_correct_mapping(self):
        events = [
            _event("e0", "ABGESAGT – Brahms"),
            _event("e1", "Mahler Sinfonie Nr. 2"),
            _event("e2", "Beethoven – AUSVERKAUFT"),
        ]
        with _mock_post({"0": "cancelled", "1": None, "2": "sold_out"}):
            result = _detect_status(copy.deepcopy(events))
        self.assertEqual(result[0]["status"], "cancelled")
        self.assertIsNone(result[1]["status"])
        self.assertEqual(result[2]["status"], "sold_out")


if __name__ == "__main__":
    unittest.main(verbosity=2)
