from __future__ import annotations

"""Tests du mode SURVEY_BDL_CTA_MANUAL (pause Entrée -> clic CTA, sans extraction/modèle/dispatcher)."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

import config
import Survey.survey_executor as se


class ManualModeGateTests(unittest.TestCase):
    def setUp(self):
        config._CTA_MANUAL_WARNED = False

    def _gate(self, env, *, mode="attach", run_env="local", tty=True):
        with patch.dict("os.environ", env, clear=False), \
             patch.object(config, "BROWSER_MODE", mode), \
             patch.object(config, "RUN_ENV", run_env), \
             patch.object(config, "should_block_for_input", lambda: tty and mode == "attach"):
            return config.is_cta_manual_mode()

    def test_active_in_local_attach(self):
        self.assertTrue(self._gate({"SURVEY_BDL_CTA_MANUAL": "1"}))

    def test_off_by_default(self):
        self.assertFalse(self._gate({"SURVEY_BDL_CTA_MANUAL": "0"}))

    def test_ignored_in_prod_or_normal_or_no_tty(self):
        self.assertFalse(self._gate({"SURVEY_BDL_CTA_MANUAL": "1"}, run_env="prod"))
        self.assertFalse(self._gate({"SURVEY_BDL_CTA_MANUAL": "1"}, mode="normal"))
        self.assertFalse(self._gate({"SURVEY_BDL_CTA_MANUAL": "1"}, tty=False))


class ManualStepTests(unittest.TestCase):
    def test_pause_then_cta_click_without_extraction(self):
        import Survey.input_handler as ih
        import Management.redirect_watcher as rw
        driver = SimpleNamespace(url="https://x.test")
        nav = SimpleNamespace(url_changed=True)
        with patch("builtins.input", return_value="") as inp, \
             patch.object(ih, "try_click_navigation_cta_any_context", return_value=True) as click, \
             patch.object(rw, "_dom_signature", return_value="sig"), \
             patch.object(rw, "wait_for_navigation_or_dom_change", return_value=nav):
            self.assertTrue(se._manual_cta_collect_step(driver))
        inp.assert_called_once()
        click.assert_called_once_with(driver)

    def test_execute_survey_page_short_circuits(self):
        driver = SimpleNamespace(url="https://x.test")
        with patch("config.is_cta_manual_mode", return_value=True), \
             patch.object(se, "_manual_cta_collect_step", return_value=True) as step:
            self.assertTrue(se.execute_survey_page(driver, "acc", "key"))
        step.assert_called_once_with(driver)

    def test_eof_stops(self):
        driver = SimpleNamespace(url="u")
        import Management.redirect_watcher as rw
        with patch("builtins.input", side_effect=EOFError), patch.object(rw, "_dom_signature", return_value=""):
            self.assertFalse(se._manual_cta_collect_step(driver))


if __name__ == "__main__":
    unittest.main()
