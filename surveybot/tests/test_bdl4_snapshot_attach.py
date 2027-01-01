from __future__ import annotations

"""Tests BDL-4 ter : rattachement du HTML du snapshot au dossier de collecte.

Contexte : dans page_snapshot.snapshot_if_enabled, la collecte d'extraction
(JSON léger) est écrite AVANT le snapshot (dom_body.html, etc.). Sans ce patch,
un dossier de collecte n'a donc jamais le HTML de la page, alors que le
snapshot de la MÊME page le capture au même moment, dans un dossier séparé.
`_attach_snapshot_body_html` copie ce fichier déjà écrit (aucune nouvelle
capture navigateur) dans le dossier de collecte une fois le snapshot produit.

Aucun navigateur réel : `dump_page_snapshot` est remplacé par un double qui
écrit un dossier de snapshot minimal (dom_body.html inclus), exactement ce que
la fonction réelle produit pour ce fichier précis.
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
    def __init__(self, url: str = "https://example.test/survey") -> None:
        self.url = url


_BLOCK = {"itype": "radio", "question": "Q", "target_id": "t1", "options": ["A", "B"],
          "min_select": 1, "max_select": 1}

_BODY_HTML = "<body><div style=\"display:none\">masqué</div><p>visible</p></body>"


def _fake_dump_page_snapshot_factory(snap_root: Path, body_html=_BODY_HTML, write_body=True):
    """Double de dump_page_snapshot : écrit un dossier de snapshot minimal et
    réaliste pour ce test (dom_body.html inclus, comme la fonction réelle)."""

    def _fake(driver, *, reason, question_blocks=None, **kwargs):
        folder = snap_root / f"snap_{reason}"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "meta.json").write_text("{}", encoding="utf-8")
        if write_body:
            (folder / "dom_body.html").write_text(body_html, encoding="utf-8")
        return str(folder)

    return _fake


class SnapshotAttachTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.extract_root = Path(self._tmp.name) / "bdl_collect_extraction"
        self.snap_root = Path(self._tmp.name) / "snapshots"
        failure_recorder._extract_count_by_root.clear()
        failure_recorder._extract_cap_logged.clear()
        patcher = patch.dict(
            os.environ,
            {"SURVEY_BDL_EXTRACT_COLLECT_DIR": str(self.extract_root), "SURVEY_SNAPSHOT": "1"},
            clear=False,
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def _extract_dirs(self) -> list[Path]:
        return sorted(p for p in self.extract_root.iterdir() if p.is_dir()) if self.extract_root.is_dir() else []

    # ── (a) snapshot produit -> HTML copié dans le dossier de collecte ───────

    def test_snapshot_html_is_copied_into_extraction_folder(self) -> None:
        with patch("Survey.page_snapshot.dump_page_snapshot", _fake_dump_page_snapshot_factory(self.snap_root)):
            result = page_snapshot.snapshot_if_enabled(
                FakeDriver(), reason="after_dom_analyze", question_blocks=[_BLOCK]
            )

        dirs = self._extract_dirs()
        self.assertEqual(len(dirs), 1)
        copy_path = dirs[0] / "snapshot_dom_body.html"
        self.assertTrue(copy_path.is_file())
        self.assertEqual(copy_path.read_text(encoding="utf-8"), _BODY_HTML)
        # Le retour de snapshot_if_enabled (dossier de snapshot) est inchangé.
        self.assertTrue(result.endswith("snap_after_dom_analyze"))

    # ── (e) page à 0 bloc -> copie présente quand le snapshot est produit ────

    def test_zero_block_page_gets_snapshot_html_too(self) -> None:
        with patch("Survey.page_snapshot.dump_page_snapshot", _fake_dump_page_snapshot_factory(self.snap_root)):
            page_snapshot.snapshot_if_enabled(FakeDriver(), reason="after_dom_analyze", question_blocks=[])

        dirs = self._extract_dirs()
        self.assertEqual(len(dirs), 1)
        payload = json.loads((dirs[0] / "extraction_pass.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["blocks_total"], 0)
        self.assertTrue((dirs[0] / "snapshot_dom_body.html").is_file())

    # ── (b) snapshot non produit -> dossier de collecte inchangé, pas d'erreur ─

    def test_snapshot_disabled_leaves_collection_folder_unchanged(self) -> None:
        with patch.dict(os.environ, {"SURVEY_SNAPSHOT": "0"}):
            result = page_snapshot.snapshot_if_enabled(
                FakeDriver(), reason="after_dom_analyze", question_blocks=[_BLOCK]
            )

        self.assertIsNone(result)
        dirs = self._extract_dirs()
        self.assertEqual(len(dirs), 1)
        names = {p.name for p in dirs[0].iterdir()}
        self.assertEqual(names, {"meta.json", "extraction_pass.json"})

    def test_snapshot_produced_without_dom_body_file_leaves_collection_unchanged(self) -> None:
        # Snapshot produit mais dom_body.html absent (échec interne déjà absorbé
        # par dump_page_snapshot) : rien à copier, aucune erreur.
        fake = _fake_dump_page_snapshot_factory(self.snap_root, write_body=False)
        with patch("Survey.page_snapshot.dump_page_snapshot", fake):
            result = page_snapshot.snapshot_if_enabled(
                FakeDriver(), reason="after_dom_analyze", question_blocks=[_BLOCK]
            )

        self.assertIsNotNone(result)
        dirs = self._extract_dirs()
        names = {p.name for p in dirs[0].iterdir()}
        self.assertEqual(names, {"meta.json", "extraction_pass.json"})

    # ── (c) erreur lors de la copie -> aucun impact sur le retour ────────────

    def test_copy_error_is_absorbed_and_return_value_unchanged(self) -> None:
        fake = _fake_dump_page_snapshot_factory(self.snap_root)
        with patch("Survey.page_snapshot.dump_page_snapshot", fake), \
                patch("Survey.page_snapshot.Path.write_bytes", side_effect=OSError("disk full")):
            result = page_snapshot.snapshot_if_enabled(
                FakeDriver(), reason="after_dom_analyze", question_blocks=[_BLOCK]
            )

        self.assertTrue(result.endswith("snap_after_dom_analyze"))
        dirs = self._extract_dirs()
        names = {p.name for p in dirs[0].iterdir()}
        self.assertEqual(names, {"meta.json", "extraction_pass.json"})

    def test_attach_helper_never_raises_directly(self) -> None:
        # Unité directe de l'aide, au-delà du chemin passant par snapshot_if_enabled.
        try:
            page_snapshot._attach_snapshot_body_html(None, None)
            page_snapshot._attach_snapshot_body_html("x", None)
            page_snapshot._attach_snapshot_body_html(None, "y")
            page_snapshot._attach_snapshot_body_html("/does/not/exist", "/also/not/exist")
        except Exception as exc:  # pragma: no cover
            self.fail(f"_attach_snapshot_body_html a levé {type(exc).__name__}: {exc}")

    # ── (d) ancien dossier sans copie -> lecture inchangée ───────────────────

    def test_old_folder_without_copy_still_valid(self) -> None:
        with patch.dict(os.environ, {"SURVEY_SNAPSHOT": "0"}):
            page_snapshot.snapshot_if_enabled(FakeDriver(), reason="after_dom_analyze", question_blocks=[_BLOCK])
        dirs = self._extract_dirs()
        self.assertFalse((dirs[0] / "snapshot_dom_body.html").exists())
        payload = json.loads((dirs[0] / "extraction_pass.json").read_text(encoding="utf-8"))
        self.assertEqual(payload["blocks_total"], 1)

    # ── (f) page collectée mais non échantillonnée -> aucune copie orpheline ─

    def test_not_sampled_page_gets_no_orphan_copy_or_error(self) -> None:
        with patch("Survey.page_snapshot.dump_page_snapshot", _fake_dump_page_snapshot_factory(self.snap_root)), \
                patch("Survey.failure_recorder.bdl_extract_sample_tick", return_value=False):
            result = page_snapshot.snapshot_if_enabled(
                FakeDriver(), reason="after_dom_analyze", question_blocks=[_BLOCK]
            )

        # Snapshot toujours produit (indépendant de l'échantillonnage) ; aucune
        # collecte (non échantillonnée) -> aucun dossier de collecte du tout,
        # donc aucune copie orpheline possible.
        self.assertTrue(result.endswith("snap_after_dom_analyze"))
        self.assertEqual(self._extract_dirs(), [])


if __name__ == "__main__":
    unittest.main()
