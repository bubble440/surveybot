from __future__ import annotations

"""Tests synthétiques de l'oracle d'extraction BDL-4 (étape 3, sans navigateur)."""

import unittest

from Survey.extraction_oracle import (
    BUG_CONFIRMED, INCONCLUSIVE, PASS, SUSPECTED, ZERO_BLOCK_EXIT_SIGNAL,
    evaluate_extraction_pass,
)


def _block(itype="radio", options=("A", "B"), **extra) -> dict:
    b = {"itype": itype, "question": "Q", "target_id": "t1", "options": list(options),
         "options_count": len(options), "min_select": 0, "max_select": 0}
    b.update(extra)
    return b


def _one(block: dict) -> dict:
    return evaluate_extraction_pass({"blocks": [block]})["blocks"][0]


class ExtractionOracleTests(unittest.TestCase):
    def test_healthy_radio_passes(self) -> None:
        self.assertEqual(_one(_block())["verdict"], PASS)

    def test_empty_options_radio_and_checkbox_confirmed(self) -> None:
        for itype in ("radio", "checkbox"):
            r = _one(_block(itype, options=()))
            self.assertEqual((r["verdict"], r["signals"]), (BUG_CONFIRMED, ["choice_without_options"]))

    def test_dropdown_empty_options_abstains(self) -> None:
        r = _one(_block("dropdown", options=()))
        self.assertEqual((r["verdict"], r["reason"]), (INCONCLUSIVE, "unsupported_itype"))

    def test_non_serializable_options_not_flagged_empty(self) -> None:
        # Collecte : options non scalaires écartées -> liste vide mais options_count > 0.
        r = _one(_block("radio", options=(), options_count=3))
        self.assertNotEqual(r["verdict"], BUG_CONFIRMED)

    def test_min_greater_than_max_confirmed(self) -> None:
        r = _one(_block("checkbox", options=("A", "B", "C"), min_select=3, max_select=2))
        self.assertEqual(r["verdict"], BUG_CONFIRMED)
        self.assertIn("invalid_selection_limits", r["signals"])

    def test_checkbox_max_exceeds_options_confirmed(self) -> None:
        r = _one(_block("checkbox", options=("A", "B"), max_select=5))
        self.assertEqual((r["verdict"], r["signals"]), (BUG_CONFIRMED, ["max_select_exceeds_options"]))

    def test_checkbox_max_exceeds_abstained_when_options_truncated(self) -> None:
        r = _one(_block("checkbox", options=("A", "B"), options_count=150, max_select=120))
        self.assertEqual(r["verdict"], PASS)

    def test_radio_max_select_gt_1_suspected(self) -> None:
        self.assertEqual(_one(_block("radio", max_select=2))["verdict"], SUSPECTED)

    def test_duplicate_options_suspected_after_normalization(self) -> None:
        r = _one(_block("radio", options=("Oui", " oui ")))
        self.assertEqual((r["verdict"], r["signals"]), (SUSPECTED, ["duplicate_options"]))

    def test_text_with_options_suspected_and_clean_text_passes(self) -> None:
        self.assertEqual(_one(_block("text", options=("A",)))["verdict"], SUSPECTED)
        self.assertEqual(_one(_block("textarea", options=()))["verdict"], PASS)

    def test_strongest_verdict_wins(self) -> None:
        r = _one(_block("radio", options=("A", "a"), min_select=3, max_select=2))
        self.assertEqual(r["verdict"], BUG_CONFIRMED)
        self.assertEqual(set(r["signals"]), {"invalid_selection_limits", "duplicate_options", "radio_max_select_gt_1"})

    def test_undocumented_and_missing_itype_abstain(self) -> None:
        self.assertEqual(_one(_block("hologram"))["reason"], "undocumented_itype")
        self.assertEqual(_one(_block(""))["reason"], "missing_itype")

    def test_matrix_and_button_abstain(self) -> None:
        for itype in ("matrix", "button", "select", "select_rps"):
            self.assertEqual(_one(_block(itype, options=()))["verdict"], INCONCLUSIVE)

    def test_shared_group_key_abstains(self) -> None:
        ctx = {"group_key": "slide:1"}
        out = evaluate_extraction_pass({"blocks": [_block(options=(), context=ctx), _block(context=ctx)]})
        self.assertEqual([b["reason"] for b in out["blocks"]], ["shared_group_key"] * 2)

    def test_sibling_single_option_radio_cluster_suspected(self) -> None:
        # Motif réel BDL : une matrice 3x5 (boutons image) désagrégée en 15 blocs
        # radio à 1 option, même texte de question, group_key tous distincts.
        blocks = [
            _block("radio", options=(opt,), question="Matrice Q", target_id=f"t{i}",
                   context={"group_key": f"radio:name:image_{i}"})
            for i, opt in enumerate(
                ["Tout a fait oppose", "Oppose", "Ni favorable ni oppose", "Favorable", "Tout a fait favorable"] * 3
            )
        ]
        out = evaluate_extraction_pass({"blocks": blocks})
        for b in out["blocks"]:
            self.assertEqual(b["verdict"], SUSPECTED)
            self.assertIn("sibling_single_option_radio_cluster", b["signals"])

    def test_isolated_single_option_radio_unaffected(self) -> None:
        # Non-régression : une case à cocher isolée (1 option, 1 seul bloc de ce
        # type sur la page) reste un motif légitime -> verdict inchangé (PASS).
        r = _one(_block("radio", options=("J'accepte",), question="Consentement"))
        self.assertEqual(r["verdict"], PASS)

    def test_two_sibling_single_option_radios_below_threshold_unaffected(self) -> None:
        # Sous le seuil (règle v2 exige >= 3 frères) : pas de faux positif sur une
        # simple paire de blocs à 1 option partageant un texte de question.
        blocks = [
            _block("radio", options=("Oui",), question="Dup Q", target_id="t1",
                   context={"group_key": "radio:name:a"}),
            _block("radio", options=("Non",), question="Dup Q", target_id="t2",
                   context={"group_key": "radio:name:b"}),
        ]
        out = evaluate_extraction_pass({"blocks": blocks})
        self.assertEqual([b["verdict"] for b in out["blocks"]], [PASS, PASS])

    def test_dom_coverage_radio_overextraction_not_flagged_by_v3_but_caught_by_v2(self) -> None:
        # Adapté (règle v3 corrigée, comparaison asymétrique) : matrice native à
        # 3 groupes radio réels (DOM) désagrégée en 15 blocs radio à 1 option.
        # Ici len(idxs)=15 > dom_count=3 : c'est une SUR-extraction (plus de blocs
        # que de contrôles DOM natifs), pas une sous-extraction -> la règle v3 ne
        # se déclenche plus sur ce motif (angle mort connu et accepté, cf.
        # docstring module). Le motif reste néanmoins détecté par la règle v2
        # (blocs radio frères à 1 option, déjà testée séparément) : on vérifie
        # ici seulement que le signal v3 ne s'ajoute pas, sans réévaluer v2.
        blocks = [
            _block("radio", options=(opt,), question=f"Enonce {row}", target_id=f"t{row}_{col}",
                   context={"group_key": f"radio:name:row{row}_col{col}"})
            for row in range(3)
            for col, opt in enumerate(["A", "B", "C", "D", "E"])
        ]
        out = evaluate_extraction_pass({"blocks": blocks, "dom_summary": {"radio_group_count": 3}})
        for b in out["blocks"]:
            self.assertNotIn("dom_interactive_controls_uncovered", b.get("signals", []))

    def test_dom_coverage_radio_zero_dom_count_not_flagged(self) -> None:
        # Nouveau cas (b) : radios rendues en images (aucun input radio natif ->
        # dom_summary.radio_group_count == 0, « non détecté », pas « non attendu »).
        # Un bloc radio correctement extrait (plusieurs options, aucun autre
        # signal) ne doit pas être signalé par la règle v3 : 0 <= 1, pas de
        # sous-extraction.
        block = _block("radio", options=("Gauche", "Centre", "Droite"), question="Orientation politique")
        out = evaluate_extraction_pass({"blocks": [block], "dom_summary": {"radio_group_count": 0}})
        r = out["blocks"][0]
        self.assertEqual(r["verdict"], PASS)
        self.assertNotIn("signals", r)

    def test_dom_coverage_text_like_undercount_suspected(self) -> None:
        # (b) Matrice de 11 champs texte éditables extraite en 1 seul bloc texte
        # (le résumé DOM voit 11 champs text-like visibles/éditables).
        block = _block("text", options=(), question="Repartissez 100 points", target_id="single_f34_01")
        out = evaluate_extraction_pass({"blocks": [block], "dom_summary": {"text_like_count": 11}})
        r = out["blocks"][0]
        self.assertEqual(r["verdict"], SUSPECTED)
        self.assertIn("dom_interactive_controls_uncovered", r["signals"])

    def test_dom_coverage_matching_counts_passes(self) -> None:
        # (c) Page correctement extraite : le résumé DOM confirme la couverture,
        # aucun signal ne se déclenche -> PASS inchangé.
        blocks = [_block("text", options=(), question=f"Q{i}", target_id=f"t{i}") for i in range(11)]
        out = evaluate_extraction_pass({"blocks": blocks, "dom_summary": {"text_like_count": 11}})
        self.assertEqual([b["verdict"] for b in out["blocks"]], [PASS] * 11)

    def test_dom_coverage_abstains_without_dom_summary(self) -> None:
        # (d) Payload sans résumé DOM (anciens payloads, collecte indisponible) :
        # verdict strictement identique à l'existant (abstention totale sur v3).
        block = _block("text", options=(), question="Repartissez 100 points", target_id="single_f34_01")
        r = _one(block)
        self.assertEqual(r["verdict"], PASS)
        self.assertNotIn("signals", r)

    def test_dom_coverage_abstains_on_matrix_block_page(self) -> None:
        # Non-régression : une page avec un bloc itype="matrix" (contrat non 1:1
        # déjà accepté) n'est jamais signalée par la règle v3, même avec un
        # résumé DOM très différent du nombre de blocs.
        blocks = [_block("matrix", options=()), _block("text", options=(), question="Q")]
        out = evaluate_extraction_pass({"blocks": blocks, "dom_summary": {"text_like_count": 99}})
        self.assertEqual(out["blocks"][1]["verdict"], PASS)

    # ── Règle v4 : verdict de PAGE pour une page collectée à 0 bloc ──────────

    def test_zero_block_with_exit_reason_gets_page_verdict_suspected(self) -> None:
        out = evaluate_extraction_pass({"blocks": [], "exit_reason": "image_only_inputs:restarted"})
        self.assertEqual(out["blocks"], [])
        self.assertEqual(out["summary"], {})
        self.assertEqual(out["page_verdict"], {"verdict": SUSPECTED, "signals": [ZERO_BLOCK_EXIT_SIGNAL]})

    def test_zero_block_with_exit_reason_never_bug_confirmed(self) -> None:
        out = evaluate_extraction_pass({"blocks": [], "exit_reason": "open_text_embedded_image:budget_exhausted"})
        self.assertEqual(out["page_verdict"]["verdict"], SUSPECTED)
        self.assertNotEqual(out["page_verdict"]["verdict"], BUG_CONFIRMED)

    def test_zero_block_without_exit_reason_invents_no_verdict(self) -> None:
        # Page de chargement/fin légitime : comportement actuel inchangé.
        out = evaluate_extraction_pass({"blocks": []})
        self.assertNotIn("page_verdict", out)
        self.assertEqual(out, {"version": 1, "blocks": [], "summary": {}})

    def test_zero_block_with_blank_exit_reason_invents_no_verdict(self) -> None:
        out = evaluate_extraction_pass({"blocks": [], "exit_reason": "   "})
        self.assertNotIn("page_verdict", out)

    def test_old_payload_without_exit_reason_key_identical_to_existing(self) -> None:
        # Payload ancien (antérieur à BDL-4 bis) : pas de clé exit_reason du tout.
        before = evaluate_extraction_pass({"blocks": []})
        after = evaluate_extraction_pass({"blocks": []})
        self.assertEqual(before, after)
        self.assertNotIn("page_verdict", after)

    def test_page_with_blocks_and_exit_reason_unaffected_by_v4(self) -> None:
        # exit_reason ne déclenche la règle v4 QUE si `blocks` est vide : un
        # payload avec des blocs ET un exit_reason (cas non prévu en pratique)
        # suit le chemin normal bloc par bloc, sans verdict de page ajouté.
        out = evaluate_extraction_pass({"blocks": [_block()], "exit_reason": "image_only_inputs:restarted"})
        self.assertNotIn("page_verdict", out)
        self.assertEqual(out["blocks"][0]["verdict"], PASS)

    def test_summary_and_malformed_payloads_never_raise(self) -> None:
        out = evaluate_extraction_pass({"blocks": [_block(), _block(options=()), "junk", {"itype": None}]})
        self.assertEqual(out["summary"], {PASS: 1, BUG_CONFIRMED: 1, INCONCLUSIVE: 1})
        self.assertIsNone(evaluate_extraction_pass(None))
        self.assertIsNone(evaluate_extraction_pass({"blocks": "x"}))
        self.assertEqual(evaluate_extraction_pass({"blocks": []})["summary"], {})


if __name__ == "__main__":
    unittest.main()