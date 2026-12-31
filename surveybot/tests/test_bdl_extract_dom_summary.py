from __future__ import annotations

"""Tests synthétiques BDL-4 étape 5 : résumé DOM additif de la collecte d'extraction.

Aucun navigateur réel : `driver` est un double exposant seulement `.url` et
`.evaluate()`. On teste la fonction de collecte (`_collect_dom_interactive_summary`)
et son branchement dans `record_collected_extraction` (clé "dom_summary" du JSON
persisté), jamais l'oracle lui-même (couvert par tests/test_extraction_oracle.py).
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import Survey.failure_recorder as failure_recorder


class FakeDriver:
    url = "https://example.test/survey"

    def __init__(self, evaluate_result=None, evaluate_exc=None):
        self._evaluate_result = evaluate_result
        self._evaluate_exc = evaluate_exc
        self.evaluate_calls = 0

    def evaluate(self, _js):
        self.evaluate_calls += 1
        if self._evaluate_exc is not None:
            raise self._evaluate_exc
        return self._evaluate_result


class DriverWithoutEvaluate:
    url = "https://example.test/survey"


_BLOCK = {"itype": "text", "question": "Q", "target_id": "t1", "options": [],
          "min_select": 1, "max_select": 1}


class CollectDomInteractiveSummaryTests(unittest.TestCase):
    def test_valid_result_is_kept(self) -> None:
        driver = FakeDriver(evaluate_result={"text_like_count": 11, "radio_group_count": 0, "capped": False})
        out = failure_recorder._collect_dom_interactive_summary(driver)
        self.assertEqual(out, {"text_like_count": 11, "radio_group_count": 0})

    def test_missing_evaluate_method_returns_none(self) -> None:
        self.assertIsNone(failure_recorder._collect_dom_interactive_summary(DriverWithoutEvaluate()))

    def test_evaluate_exception_returns_none(self) -> None:
        driver = FakeDriver(evaluate_exc=RuntimeError("boom"))
        self.assertIsNone(failure_recorder._collect_dom_interactive_summary(driver))

    def test_non_dict_result_returns_none(self) -> None:
        driver = FakeDriver(evaluate_result="not a dict")
        self.assertIsNone(failure_recorder._collect_dom_interactive_summary(driver))

    def test_invalid_field_values_are_dropped(self) -> None:
        driver = FakeDriver(evaluate_result={"text_like_count": -1, "radio_group_count": True})
        self.assertIsNone(failure_recorder._collect_dom_interactive_summary(driver))

    def test_partial_valid_fields_are_kept(self) -> None:
        driver = FakeDriver(evaluate_result={"text_like_count": 3, "radio_group_count": "oops"})
        self.assertEqual(failure_recorder._collect_dom_interactive_summary(driver), {"text_like_count": 3})

    def test_capped_result_still_kept(self) -> None:
        # Budget de boucle dépassé côté JS : le résumé (tronqué) reste utilisable.
        driver = FakeDriver(evaluate_result={"text_like_count": 5, "radio_group_count": 1, "capped": True})
        out = failure_recorder._collect_dom_interactive_summary(driver)
        self.assertEqual(out, {"text_like_count": 5, "radio_group_count": 1})


class RecordCollectedExtractionDomSummaryTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "bdl_collect_extraction"
        failure_recorder._extract_count_by_root.clear()
        failure_recorder._extract_cap_logged.clear()
        patcher = patch.dict(os.environ, {"SURVEY_BDL_EXTRACT_COLLECT_DIR": str(self.root)}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _written_payload(self) -> dict:
        folders = sorted(self.root.iterdir())
        self.assertEqual(len(folders), 1)
        return json.loads((folders[0] / "extraction_pass.json").read_text(encoding="utf-8"))

    def test_dom_summary_persisted_when_available(self) -> None:
        driver = FakeDriver(evaluate_result={"text_like_count": 11, "radio_group_count": 0})
        failure_recorder.record_collected_extraction(driver, question_blocks=[_BLOCK])
        payload = self._written_payload()
        self.assertEqual(payload["dom_summary"], {"text_like_count": 11, "radio_group_count": 0})
        # Branché avant l'oracle : le signal v3 peut se déclencher sur ce même payload.
        self.assertEqual(payload["oracle"]["blocks"][0]["verdict"], "SUSPECTED")
        self.assertIn("dom_interactive_controls_uncovered", payload["oracle"]["blocks"][0]["signals"])

    def test_dom_summary_absent_when_collection_fails(self) -> None:
        driver = FakeDriver(evaluate_exc=RuntimeError("boom"))
        failure_recorder.record_collected_extraction(driver, question_blocks=[_BLOCK])
        payload = self._written_payload()
        self.assertNotIn("dom_summary", payload)
        # Comportement inchangé sans résumé DOM.
        self.assertEqual(payload["oracle"]["blocks"][0]["verdict"], "PASS")

    def test_dom_summary_absent_without_evaluate_method(self) -> None:
        failure_recorder.record_collected_extraction(DriverWithoutEvaluate(), question_blocks=[_BLOCK])
        payload = self._written_payload()
        self.assertNotIn("dom_summary", payload)


if __name__ == "__main__":
    unittest.main()
