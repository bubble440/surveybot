from __future__ import annotations

"""Tests BDL-4 bis : collecte d'extraction sur sortie anticipée de l'analyse de page.

Contexte du bug : certains chemins de survey_executor.py (abandon DOM-only pour
options cliquables sans texte, ou pour question ouverte à image intégrée) quittent
l'analyse de page AVANT d'atteindre le seul appel existant à
page_snapshot.snapshot_if_enabled(reason="after_dom_analyze"). Une page dont
l'extraction produit 0 bloc et qui sort par un de ces chemins n'était donc jamais
collectée. `page_snapshot.collect_extraction_if_enabled` est le point d'entrée
additif qui comble cet angle mort ; ces tests couvrent uniquement ce point
d'entrée et `failure_recorder.record_collected_extraction` (exit_reason), jamais
les fonctions de détection/abandon elles-mêmes (hors périmètre, non modifiées).

Aucun navigateur réel : `driver` est un double exposant seulement `.url`.
"""

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import Survey.failure_recorder as failure_recorder
import Survey.page_snapshot as page_snapshot


class FakeDriver:
    def __init__(self, url: str = "https://example.test/survey?sid=1") -> None:
        self.url = url


_BLOCK = {"itype": "radio", "question": "Q", "target_id": "t1", "options": ["A", "B"],
          "min_select": 1, "max_select": 1}


class CollectExtractionIfEnabledTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "bdl_collect_extraction"
        failure_recorder._extract_count_by_root.clear()
        failure_recorder._extract_cap_logged.clear()
        patcher = patch.dict(os.environ, {"SURVEY_BDL_EXTRACT_COLLECT_DIR": str(self.root)}, clear=False)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _dirs(self) -> list[Path]:
        return sorted(p for p in self.root.iterdir() if p.is_dir()) if self.root.is_dir() else []

    def _payload(self, folder: Path) -> dict:
        return json.loads((folder / "extraction_pass.json").read_text(encoding="utf-8"))

    # ── (a) page à 0 bloc, sortie anticipée -> collectée avec sa raison ──────

    def test_zero_block_early_exit_is_collected_with_exit_reason(self) -> None:
        driver = FakeDriver()
        page_snapshot.collect_extraction_if_enabled(
            driver, [], exit_reason="image_only_inputs:restarted"
        )
        dirs = self._dirs()
        self.assertEqual(len(dirs), 1)
        payload = self._payload(dirs[0])
        self.assertEqual(payload["blocks_total"], 0)
        self.assertEqual(payload["blocks"], [])
        self.assertEqual(payload["exit_reason"], "image_only_inputs:restarted")

    def test_general_and_fine_reason_are_both_kept_separately(self) -> None:
        # La raison générale (famille du détecteur) et la raison fine (motif
        # précis établi par le détecteur, ex. visible dans les logs
        # [DOM_ONLY_ABORT] detector_match reason=...) sont deux champs distincts :
        # ni l'un ni l'autre n'efface son pendant dans le corpus.
        driver = FakeDriver()
        page_snapshot.collect_extraction_if_enabled(
            driver,
            [],
            exit_reason="image_only_inputs:restarted",
            exit_reason_detail="image_only_clickable_options",
        )
        payload = self._payload(self._dirs()[0])
        self.assertEqual(payload["exit_reason"], "image_only_inputs:restarted")
        self.assertEqual(payload["exit_reason_detail"], "image_only_clickable_options")

    def test_fine_reason_absent_when_not_provided(self) -> None:
        # Non-régression : le chemin open_text_embedded_image (raison fine
        # constante, déjà entièrement contenue dans exit_reason) ne fournit pas
        # exit_reason_detail -> comportement inchangé, champ absent.
        driver = FakeDriver()
        page_snapshot.collect_extraction_if_enabled(
            driver, [], exit_reason="open_text_embedded_image:restarted"
        )
        payload = self._payload(self._dirs()[0])
        self.assertNotIn("exit_reason_detail", payload)

    # ── (b) même page (même clé) analysée deux fois de suite -> une collecte ─

    def test_same_page_analyzed_twice_in_a_row_collects_once(self) -> None:
        driver = FakeDriver()
        for _ in range(3):
            page_snapshot.collect_extraction_if_enabled(
                driver, [], exit_reason="image_only_inputs:restarted"
            )
        self.assertEqual(len(self._dirs()), 1)

    def test_different_exit_reason_is_collected_again(self) -> None:
        driver = FakeDriver()
        page_snapshot.collect_extraction_if_enabled(driver, [], exit_reason="image_only_inputs:restarted")
        page_snapshot.collect_extraction_if_enabled(driver, [], exit_reason="image_only_inputs:budget_exhausted")
        self.assertEqual(len(self._dirs()), 2)

    def test_different_url_is_collected_again(self) -> None:
        page_snapshot.collect_extraction_if_enabled(
            FakeDriver("https://example.test/survey?sid=1"), [], exit_reason="image_only_inputs:restarted"
        )
        page_snapshot.collect_extraction_if_enabled(
            FakeDriver("https://example.test/survey?sid=2"), [], exit_reason="image_only_inputs:restarted"
        )
        self.assertEqual(len(self._dirs()), 2)

    def test_different_driver_instances_do_not_share_dedup_state(self) -> None:
        # Deux instances driver (même URL) : la dédup est scopée au driver, pas globale.
        page_snapshot.collect_extraction_if_enabled(FakeDriver(), [], exit_reason="image_only_inputs:restarted")
        page_snapshot.collect_extraction_if_enabled(FakeDriver(), [], exit_reason="image_only_inputs:restarted")
        self.assertEqual(len(self._dirs()), 2)

    # ── (c) page avec blocs, chemin normal inchangé, une seule collecte ──────

    def test_normal_path_with_blocks_is_collected_once_without_exit_reason(self) -> None:
        driver = FakeDriver()
        page_snapshot.snapshot_if_enabled(driver, reason="after_dom_analyze", question_blocks=[_BLOCK])
        dirs = self._dirs()
        self.assertEqual(len(dirs), 1)
        payload = self._payload(dirs[0])
        self.assertEqual(payload["blocks_total"], 1)
        self.assertNotIn("exit_reason", payload)

    def test_flag_off_collects_nothing(self) -> None:
        with patch.dict(os.environ, {"SURVEY_BDL_EXTRACT_COLLECT": "0"}):
            page_snapshot.collect_extraction_if_enabled(
                FakeDriver(), [], exit_reason="image_only_inputs:restarted"
            )
        self.assertEqual(self._dirs(), [])

    # ── (d) erreur de collecte absorbée silencieusement ──────────────────────

    def test_write_error_is_absorbed_and_raises_nothing(self) -> None:
        blocker = Path(self._tmp.name) / "not_a_dir"
        blocker.write_text("x", encoding="utf-8")
        with patch.dict(os.environ, {"SURVEY_BDL_EXTRACT_COLLECT_DIR": str(blocker)}):
            try:
                page_snapshot.collect_extraction_if_enabled(
                    FakeDriver(), [], exit_reason="image_only_inputs:restarted"
                )
            except Exception as exc:  # pragma: no cover - ne doit jamais arriver
                self.fail(f"collect_extraction_if_enabled a levé {type(exc).__name__}: {exc}")

    def test_url_attribute_raising_is_absorbed(self) -> None:
        class BrokenUrlDriver:
            @property
            def url(self):
                raise RuntimeError("boom")

        try:
            page_snapshot.collect_extraction_if_enabled(
                BrokenUrlDriver(), [], exit_reason="image_only_inputs:restarted"
            )
        except Exception as exc:  # pragma: no cover
            self.fail(f"collect_extraction_if_enabled a levé {type(exc).__name__}: {exc}")
        # L'URL est indisponible mais la collecte doit quand même avoir lieu.
        self.assertEqual(len(self._dirs()), 1)


class RecordCollectedExtractionExitReasonTests(unittest.TestCase):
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

    def test_exit_reason_default_is_absent(self) -> None:
        # Non-régression : l'appelant historique (sans exit_reason) est inchangé.
        failure_recorder.record_collected_extraction(FakeDriver(), question_blocks=[])
        payload = self._written_payload()
        self.assertNotIn("exit_reason", payload)
        self.assertEqual(payload["blocks_total"], 0)

    def test_exit_reason_is_persisted_when_provided(self) -> None:
        failure_recorder.record_collected_extraction(
            FakeDriver(), question_blocks=[], exit_reason="open_text_embedded_image:budget_exhausted"
        )
        payload = self._written_payload()
        self.assertEqual(payload["exit_reason"], "open_text_embedded_image:budget_exhausted")

    def test_exit_reason_detail_is_persisted_separately_from_exit_reason(self) -> None:
        failure_recorder.record_collected_extraction(
            FakeDriver(),
            question_blocks=[],
            exit_reason="image_only_inputs:restarted",
            exit_reason_detail="image_only_clickable_options",
        )
        payload = self._written_payload()
        self.assertEqual(payload["exit_reason"], "image_only_inputs:restarted")
        self.assertEqual(payload["exit_reason_detail"], "image_only_clickable_options")

    def test_no_block_level_oracle_verdict_invented_for_zero_block_page(self) -> None:
        failure_recorder.record_collected_extraction(
            FakeDriver(), question_blocks=[], exit_reason="image_only_inputs:restarted"
        )
        payload = self._written_payload()
        self.assertEqual(payload["oracle"]["blocks"], [])

    def test_page_level_oracle_verdict_is_suspected_when_exit_reason_present(self) -> None:
        failure_recorder.record_collected_extraction(
            FakeDriver(), question_blocks=[], exit_reason="image_only_inputs:restarted"
        )
        payload = self._written_payload()
        self.assertEqual(payload["oracle"]["page_verdict"], {"verdict": "SUSPECTED", "signals": ["zero_block_exit_reason"]})

    def test_no_oracle_page_verdict_without_exit_reason(self) -> None:
        # Page à 0 bloc légitime (chargement/fin) : comportement actuel inchangé.
        failure_recorder.record_collected_extraction(FakeDriver(), question_blocks=[])
        payload = self._written_payload()
        self.assertNotIn("page_verdict", payload["oracle"])


if __name__ == "__main__":
    unittest.main()
