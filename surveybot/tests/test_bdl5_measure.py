from __future__ import annotations

"""Tests de l'outil de mesure BDL-5 v2 étape 3 (corpus synthétique, sans navigateur)."""

import ast
import csv
import json
import tempfile
import unittest
from pathlib import Path

from tools.bdl5_measure import (
    MIN_SAMPLE_FOR_SIGNIFICANCE,
    build_report,
    build_worklist_rows,
    cmd_worklist,
    load_corpus,
    read_annotations_file,
    record_key,
    validate_annotations,
)

import tools.bdl5_measure as bdl5_measure


def _click(mode="normal", caller="try_click_navigation_cta", signals=(), marker_status="ok",
           host="a.example", raised=None, **extra) -> dict:
    rec = {
        "v": "1", "kind": "click", "fn": "_click_with_intercept", "caller": caller, "mode": mode,
        "returned": True, "raised": raised, "marker_status": marker_status,
        "signals_changed": list(signals),
        "target": {"tag": "div", "id": "next", "name": "", "className": "", "text": "Suivant"},
        "marker_before": {"url": f"https://{host}/p1", "txt": "Q1", "qNodes": 3, "notifSig": "", "progGridSig": None},
        "marker_after": {"url": f"https://{host}/p2", "txt": "Q2", "qNodes": 4, "notifSig": "", "progGridSig": None},
        "page_before": {"url": f"https://{host}/p1", "doc": "1"},
        "page_after": {"url": f"https://{host}/p2", "doc": "2"},
        "ts": "2026-11-17T10:00:00", "pid": 1,
    }
    rec.update(extra)
    return rec


def _entry(outcome="unobserved_path", **extra) -> dict:
    rec = {"v": "1", "kind": "entry", "fn": "try_click_qps_skip_to_survey", "outcome": outcome,
           "mode": "normal", "clicks_observed": 0, "t_start": 1.0, "duration_ms": 5,
           "ts": "2026-11-17T10:00:00", "pid": 1}
    rec.update(extra)
    return rec


def _write_jsonl(root: Path, name: str, lines) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / name
    path.write_text("\n".join(json.dumps(line) if not isinstance(line, str) else line for line in lines) + "\n",
                     encoding="utf-8")
    return path


def _write_annotations(path: Path, rows: list) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["key", "truth", "transition_type", "note"], delimiter=";")
        w.writeheader()
        w.writerows(rows)


class CorpusLoadingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "corpus"

    def test_duplicate_click_across_files_counted_once(self):
        rec = _click(signals=["doc"])
        _write_jsonl(self.root, "f1.jsonl", [rec])
        _write_jsonl(self.root, "f2.jsonl", [rec])
        corpus = load_corpus(self.root)
        self.assertEqual(len(corpus["clicks"]), 1)
        self.assertEqual(corpus["duplicates_ignored"], 1)
        self.assertEqual(len(corpus["duplicate_clicks"]), 1)
        self.assertEqual(len(corpus["duplicate_clicks"][0]["locations"]), 2)

    def test_coverage_record_counted_separately_from_clicks(self):
        _write_jsonl(self.root, "f1.jsonl", [_click(), _entry(), _entry(outcome="no_click")])
        corpus = load_corpus(self.root)
        self.assertEqual(len(corpus["clicks"]), 1)
        self.assertEqual(corpus["coverage_total"], 2)
        self.assertEqual(corpus["coverage"], {"unobserved_path": 1, "no_click": 1})

    def test_invalid_json_line_counted_not_fatal(self):
        _write_jsonl(self.root, "f1.jsonl", [_click(), "{not json", ""])
        corpus = load_corpus(self.root)
        self.assertEqual(len(corpus["clicks"]), 1)
        self.assertEqual(corpus["invalid_lines"], 1)

    def test_non_dict_json_line_counted_as_invalid(self):
        _write_jsonl(self.root, "f1.jsonl", [_click(), "[1, 2, 3]", "42"])
        corpus = load_corpus(self.root)
        self.assertEqual(corpus["invalid_lines"], 2)

    def test_empty_file_tolerated(self):
        self.root.mkdir(parents=True)
        (self.root / "empty.jsonl").write_text("", encoding="utf-8")
        corpus = load_corpus(self.root)
        self.assertEqual(corpus["clicks"], {})
        self.assertEqual(corpus["invalid_lines"], 0)

    def test_missing_root_tolerated(self):
        corpus = load_corpus(self.root)  # jamais créé
        self.assertEqual(corpus["files"], [])
        self.assertEqual(corpus["clicks"], {})

    def test_unknown_kind_counted_separately(self):
        _write_jsonl(self.root, "f1.jsonl", [{"v": "1", "kind": "mystery"}])
        corpus = load_corpus(self.root)
        self.assertEqual(corpus["other_kind"], {"mystery": 1})


class RecordKeyTests(unittest.TestCase):
    def test_key_independent_of_dict_key_order(self):
        rec = _click(signals=["doc"])
        reordered = dict(reversed(list(rec.items())))
        self.assertEqual(record_key(rec), record_key(reordered))

    def test_key_differs_for_different_content(self):
        self.assertNotEqual(record_key(_click(signals=["doc"])), record_key(_click(signals=["txt"])))


class AnnotationValidationTests(unittest.TestCase):
    def test_unknown_key_is_rejected(self):
        valid, rejected = validate_annotations([{"key": "ghost", "truth": "clic_rate"}], known_keys=set())
        self.assertEqual(valid, [])
        self.assertEqual(rejected, [{"key": "ghost", "reason": "unknown_key"}])

    def test_invalid_truth_is_rejected(self):
        valid, rejected = validate_annotations([{"key": "k1", "truth": "peut-etre"}], known_keys={"k1"})
        self.assertEqual(valid, [])
        self.assertEqual(rejected, [{"key": "k1", "reason": "invalid_truth", "truth": "peut-etre"}])

    def test_invalid_transition_type_is_rejected(self):
        rows = [{"key": "k1", "truth": "clic_reussi", "transition_type": "téléportation"}]
        valid, rejected = validate_annotations(rows, known_keys={"k1"})
        self.assertEqual(valid, [])
        self.assertEqual(rejected[0]["reason"], "invalid_transition_type")

    def test_valid_annotation_is_accepted(self):
        rows = [{"key": "k1", "truth": "clic_rate", "transition_type": "clic_normal", "note": "vu en prod"}]
        valid, rejected = validate_annotations(rows, known_keys={"k1"})
        self.assertEqual(rejected, [])
        self.assertEqual(valid, [{"key": "k1", "truth": "clic_rate", "transition_type": "clic_normal", "note": "vu en prod"}])

    def test_missing_key_is_rejected(self):
        valid, rejected = validate_annotations([{"truth": "clic_rate"}], known_keys=set())
        self.assertEqual(rejected, [{"key": "", "reason": "missing_key"}])


class AnnotationFileReadingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "ann.csv"

    def test_missing_file_is_tolerated(self):
        self.assertEqual(read_annotations_file(self.path), [])

    def test_empty_file_is_tolerated(self):
        self.path.write_text("", encoding="utf-8")
        self.assertEqual(read_annotations_file(self.path), [])

    def test_header_only_file_is_tolerated(self):
        _write_annotations(self.path, [])
        self.assertEqual(read_annotations_file(self.path), [])


class ConfrontationMatrixTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "corpus"
        self.ann = Path(self._tmp.name) / "ann.csv"

    def _build(self, records: dict, truths: dict):
        """records : {label: click_record} ; truths : {label: truth}."""
        keys = {label: record_key(rec) for label, rec in records.items()}
        _write_jsonl(self.root, "f1.jsonl", list(records.values()))
        _write_annotations(self.ann, [{"key": keys[label], "truth": truth, "transition_type": "", "note": ""}
                                       for label, truth in truths.items()])
        return build_report(self.root, self.ann)

    def test_matrix_covers_every_cell(self):
        records = {
            # PASS (signal fort) + truth clic_rate -> faux négatif.
            "fn": _click(signals=["doc"], host="fn.example"),
            # INCONCLUSIVE (aucun signal, marqueur non fiable) + truth clic_rate -> abstention.
            "abst": _click(signals=[], marker_status="both_empty", host="abst.example"),
            # SUSPECTED (aucun signal, marqueur ok) + truth clic_rate -> vrai positif.
            "tp": _click(signals=[], marker_status="ok", host="tp.example"),
            # SUSPECTED (aucun signal, marqueur ok) + truth clic_reussi -> faux positif.
            "fp": _click(signals=[], marker_status="ok", host="fp.example"),
            # PASS, truth hors_perimetre -> exclu des métriques.
            "hp": _click(signals=["doc"], host="hp.example"),
        }
        truths = {
            "fn": "clic_rate", "abst": "clic_rate", "tp": "clic_rate",
            "fp": "clic_reussi", "hp": "hors_perimetre",
        }
        rep = self._build(records, truths)
        cf = rep["confrontation"]
        self.assertEqual(cf["false_negative"], 1)
        self.assertEqual(cf["abstentions_on_clic_rate"], 1)
        self.assertEqual(cf["true_positive"], 1)
        self.assertEqual(cf["false_positive"], 1)
        self.assertEqual(cf["excluded_from_metrics"], {"hors_perimetre": 1})
        self.assertEqual(cf["confronted_total"], 4)  # hp exclu
        self.assertEqual(cf["precision"], 0.5)   # tp=1, fp=1
        self.assertEqual(cf["recall"], 0.5)      # tp=1, fn=1
        self.assertEqual(len(cf["false_negatives"]), 1)
        self.assertEqual(len(cf["abstentions_on_clic_rate_items"]), 1)
        self.assertEqual(len(cf["false_positives"]), 1)


class SignificanceWarningTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "corpus"
        self.ann = Path(self._tmp.name) / "ann.csv"

    def test_small_sample_is_flagged_not_significant(self):
        rec = _click(signals=["doc"])
        key = record_key(rec)
        _write_jsonl(self.root, "f1.jsonl", [rec])
        _write_annotations(self.ann, [{"key": key, "truth": "clic_reussi", "transition_type": "", "note": ""}])
        rep = build_report(self.root, self.ann)
        self.assertLess(rep["confrontation"]["confronted_total"], MIN_SAMPLE_FOR_SIGNIFICANCE)
        self.assertFalse(rep["confrontation"]["significant"])

    def test_large_enough_sample_is_not_flagged(self):
        records = [_click(signals=["doc"], host=f"h{i}.example") for i in range(MIN_SAMPLE_FOR_SIGNIFICANCE)]
        _write_jsonl(self.root, "f1.jsonl", records)
        rows = [{"key": record_key(r), "truth": "clic_reussi", "transition_type": "", "note": ""} for r in records]
        _write_annotations(self.ann, rows)
        rep = build_report(self.root, self.ann)
        self.assertEqual(rep["confrontation"]["confronted_total"], MIN_SAMPLE_FOR_SIGNIFICANCE)
        self.assertTrue(rep["confrontation"]["significant"])


class WorklistTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "corpus"
        self.ann = Path(self._tmp.name) / "ann.csv"
        self.out = Path(self._tmp.name) / "worklist.csv"

    def test_worklist_excludes_annotated_records(self):
        rec_a, rec_b = _click(signals=["doc"], host="a.example"), _click(signals=["doc"], host="b.example")
        _write_jsonl(self.root, "f1.jsonl", [rec_a, rec_b])
        _write_annotations(self.ann, [{"key": record_key(rec_a), "truth": "clic_reussi", "transition_type": "", "note": ""}])
        rows = build_worklist_rows(self.root, self.ann)
        self.assertEqual([r["key"] for r in rows], [record_key(rec_b)])

    def test_worklist_pass_sample_is_deterministic(self):
        records = [_click(signals=["doc"], host=f"h{i}.example") for i in range(5)]
        _write_jsonl(self.root, "f1.jsonl", records)
        rep1 = build_report(self.root, self.ann)
        rep2 = build_report(self.root, self.ann)
        self.assertEqual([it["key"] for it in rep1["review"]["pass_sample"]],
                          [it["key"] for it in rep2["review"]["pass_sample"]])
        self.assertEqual([it["key"] for it in rep1["review"]["pass_sample"]],
                          sorted(record_key(r) for r in records)[:rep1["review"]["pass_sample_size"]])

    def test_cmd_worklist_writes_csv_file(self):
        rec = _click(signals=["doc"])
        _write_jsonl(self.root, "f1.jsonl", [rec])
        self.assertEqual(cmd_worklist(self.root, self.ann, self.out), 0)
        self.assertTrue(self.out.is_file())
        rows = list(csv.DictReader(self.out.read_text(encoding="utf-8-sig").splitlines(), delimiter=";"))
        self.assertEqual(rows[0]["key"], record_key(rec))
        self.assertEqual(rows[0]["verdict"], "PASS")


class AnnotationCoverageTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "corpus"
        self.ann = Path(self._tmp.name) / "ann.csv"

    def test_missing_families_reported_when_only_one_truth_present(self):
        rec = _click(signals=["doc"])
        _write_jsonl(self.root, "f1.jsonl", [rec])
        _write_annotations(self.ann, [{"key": record_key(rec), "truth": "clic_reussi", "transition_type": "", "note": ""}])
        rep = build_report(self.root, self.ann)
        missing = rep["annotation_coverage"]["missing_families"]
        self.assertIn("aucun clic_rate annoté", missing)
        self.assertIn("aucun hors_perimetre annoté", missing)
        self.assertIn("aucun indetermine annoté", missing)
        self.assertNotIn("aucun clic_reussi annoté", missing)


class RejectedAnnotationsSurfaceTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "corpus"
        self.ann = Path(self._tmp.name) / "ann.csv"

    def test_rejected_annotations_are_listed_not_silently_dropped(self):
        rec = _click(signals=["doc"])
        _write_jsonl(self.root, "f1.jsonl", [rec])
        _write_annotations(self.ann, [
            {"key": "does-not-exist", "truth": "clic_rate", "transition_type": "", "note": ""},
            {"key": record_key(rec), "truth": "pas-dans-le-vocabulaire", "transition_type": "", "note": ""},
        ])
        rep = build_report(self.root, self.ann)
        reasons = {r["reason"] for r in rep["rejected_annotations"]}
        self.assertEqual(reasons, {"unknown_key", "invalid_truth"})


class PurityPropertyTests(unittest.TestCase):
    def test_module_imports_no_browser_or_cta_handler(self):
        source = Path(bdl5_measure.__file__).read_text(encoding="utf-8")
        tree = ast.parse(source)
        imported = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported += [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                imported.append(node.module)
        for name in imported:
            lowered = name.lower()
            self.assertNotIn("playwright", lowered)
            self.assertNotIn("selenium", lowered)
            self.assertNotIn("cta_handler", lowered)


if __name__ == "__main__":
    unittest.main()


class AnnotateCommandTests(unittest.TestCase):
    def test_annotate_merges_filled_truth_and_rejects_invalid(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "corpus"
            root.mkdir()
            recs = [_click(signals=("txt", "qNodes"), host="a.example"),
                    _click(signals=("doc",), host="b.example")]
            (root / "cta_events_1.jsonl").write_text(
                "\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
            ann = Path(td) / "ann.csv"
            wl = Path(td) / "wl.csv"
            bdl5_measure.cmd_worklist(root, ann, wl)
            rows = read_annotations_file(wl)
            self.assertEqual(len(rows), 2)
            rows[0]["truth"] = "clic_reussi"
            rows[1]["truth"] = "n_importe_quoi"
            with wl.open("w", encoding="utf-8-sig", newline="") as fh:
                w = csv.DictWriter(fh, fieldnames=list(rows[0]), delimiter=";")
                w.writeheader()
                w.writerows(rows)
            self.assertEqual(bdl5_measure.cmd_annotate(root, ann, wl), 0)
            saved = read_annotations_file(ann)
            self.assertEqual([r["key"] for r in saved], [rows[0]["key"]])
            self.assertEqual(saved[0]["truth"], "clic_reussi")
            # Relance : idempotent, le worklist n'est pas modifié.
            self.assertEqual(bdl5_measure.cmd_annotate(root, ann, wl), 0)
            self.assertEqual(len(read_annotations_file(ann)), 1)

    def test_annotate_without_worklist_returns_error(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(
                bdl5_measure.cmd_annotate(Path(td), Path(td) / "a.csv", Path(td) / "missing.csv"), 1)
