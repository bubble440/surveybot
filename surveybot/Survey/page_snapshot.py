# Survey/page_snapshot.py
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from config import RUN_ENV
from Survey.log_utils import log_debug




def _wait_dom_settle(
    driver,
    *,
    max_wait_s: float = 6.0,
    stable_rounds: int = 3,
    poll_s: float = 0.25,
) -> None:
    """Attends un DOM "stable" avant de capturer (best-effort).

    Heuristique:
      - attend document.readyState == 'complete'
      - puis attends que (len(outerHTML), len(innerText), count(inputs)) soit stable N fois
    """
    page = driver

    _JS_SIG = """() => {
        try {
            const html = document.documentElement ? document.documentElement.outerHTML : '';
            const txt = document.body ? (document.body.innerText || '') : '';
            const inputs = document.querySelectorAll(
                "input:not([type='hidden']), select, textarea, [role='radio'], [role='checkbox'], [contenteditable='true']"
            ).length;
            const rs = document.readyState || '';
            return [rs, html.length, txt.length, inputs].join('|');
        } catch(e) {
            return 'err';
        }
    }"""

    deadline = time.time() + max_wait_s
    stable = 0
    last = None

    while time.time() < deadline:
        try:
            rs = page.evaluate("() => document.readyState")
        except Exception:
            rs = ""

        if rs != "complete":
            time.sleep(poll_s)
            continue

        try:
            cur = page.evaluate(_JS_SIG)
        except Exception:
            cur = None

        if cur and cur == last:
            stable += 1
            if stable >= stable_rounds:
                return
        else:
            stable = 0
            last = cur

        time.sleep(poll_s)


# document.documentElement.outerHTML ne capture jamais les règles CSS injectées
# directement dans l'objet CSSStyleSheet du navigateur (ex. moteurs CSS-in-JS
# type emotion/tss utilisés par des providers MUI, qui appellent insertRule()
# plutôt que d'écrire dans le texte de la balise <style>) : la balise existe
# dans le DOM mais son textContent reste vide, alors que sa feuille associée
# (el.sheet.cssRules) porte les règles réellement appliquées. Rejoué hors ligne,
# ce DOM figé perd donc ces règles, faussant tout calcul de visibilité/état basé
# dessus. Stratégie unique : sur un CLONE détaché de document.documentElement
# (jamais le document live — capture strictement passive), pour toute balise
# <style> dont le textContent est vide et dont la feuille live porte des règles,
# réinjecte le texte reconstruit depuis cssRules[i].cssText avant sérialisation.
# Boucles bornées (budget N, abandon contrôlé) ; toute erreur (contexte détruit,
# feuille cross-origin, etc.) dégrade vers le outerHTML brut, sans jamais lever.
_OUTER_HTML_CSSOM_JS = """() => {
    const MAX_STYLE_TAGS = 500;
    const MAX_RULES_PER_SHEET = 5000;
    const liveStyles = Array.from(document.querySelectorAll('style'));
    const scanCount = Math.min(liveStyles.length, MAX_STYLE_TAGS);
    let truncated = liveStyles.length > MAX_STYLE_TAGS;
    const patches = [];
    for (let i = 0; i < scanCount; i++) {
        const el = liveStyles[i];
        if ((el.textContent || '').trim()) continue;
        let cssomText = '';
        try {
            const sheet = el.sheet;
            if (sheet && sheet.cssRules && sheet.cssRules.length) {
                const rules = Array.from(sheet.cssRules);
                if (rules.length > MAX_RULES_PER_SHEET) truncated = true;
                cssomText = rules.slice(0, MAX_RULES_PER_SHEET).map(r => r.cssText).join('\\n');
            }
        } catch (e) {
            cssomText = '';
        }
        if (cssomText) patches.push([i, cssomText]);
    }
    let html;
    if (patches.length) {
        const clone = document.documentElement.cloneNode(true);
        const cloneStyles = clone.querySelectorAll('style');
        for (const [i, text] of patches) {
            if (cloneStyles[i]) cloneStyles[i].textContent = text;
        }
        html = clone.outerHTML;
    } else {
        html = document.documentElement.outerHTML;
    }
    return { html: (html || ''), patched: patches.length, truncated };
}"""


def _capture_outer_html_cssom_safe(ctx) -> Tuple[str, int, bool]:
    """outerHTML(ctx), avec reconstruction best-effort des <style> vides dont la
    feuille CSSOM live porte des règles (cf. commentaire ci-dessus). Retourne
    (html, patched_count, truncated). Sur toute erreur (y compris échec de
    l'évaluation elle-même), dégrade vers un outerHTML brut identique au
    comportement précédent ; ne lève jamais.
    """
    try:
        result = ctx.evaluate(_OUTER_HTML_CSSOM_JS)
        if isinstance(result, dict):
            return (
                result.get("html") or "",
                int(result.get("patched") or 0),
                bool(result.get("truncated")),
            )
    except Exception:
        pass
    try:
        return (ctx.evaluate("() => document.documentElement.outerHTML") or ""), 0, False
    except Exception:
        return "", 0, False


def _dump_frames_best_effort(
    driver,
    folder: Path,
    *,
    include_page_source: bool = True,
) -> List[Dict[str, Any]]:
    """Dump les DOM des iframes dans ./frames (best-effort).

    Utilise frame_utils.iter_frame_chains / switch_to_frame_chain sur un objet
    Page Playwright natif. Après le switch, la Frame courante est utilisée
    directement via les API Playwright natives (query_selector_all, inner_text, etc.).
    """
    try:
        from Survey.frame_utils import iter_frame_chains, switch_to_frame_chain  # type: ignore
    except Exception:
        return []

    frames_dir = folder / "frames"
    frames_dir.mkdir(parents=True, exist_ok=True)

    out: List[Dict[str, Any]] = []

    for chain in iter_frame_chains(driver, max_depth=2):
        if not chain:
            continue

        with switch_to_frame_chain(driver, chain) as ok:
            if not ok:
                continue

            # Récupère la Frame courante que le shim vient de sélectionner.
            # Pour chain==[] (main): _current_frame == _page (Page Playwright).
            # Pour chain==[i]: _current_frame == Frame Playwright de l'iframe.
            current_frame = getattr(driver, "_current_frame", driver)

            try:
                url = current_frame.evaluate("() => location.href") or ""
            except Exception:
                url = ""

            try:
                title = current_frame.evaluate("() => document.title") or ""
            except Exception:
                title = ""

            try:
                text_len = int(
                    current_frame.evaluate(
                        "() => (document.body && (document.body.innerText||'').length) || 0"
                    ) or 0
                )
            except Exception:
                text_len = 0

            try:
                inputs_count = int(
                    current_frame.evaluate(
                        """() => document.querySelectorAll(
                            "input:not([type='hidden']),select,textarea,[role='radio'],[role='checkbox'],[contenteditable='true']"
                        ).length"""
                    ) or 0
                )
            except Exception:
                inputs_count = 0

            if inputs_count <= 0 and text_len < 200:
                continue

            chain_str = "_".join(str(x) for x in chain)
            outer, patched, truncated = _capture_outer_html_cssom_safe(current_frame)
            if patched > 0:
                log_debug(
                    "[SNAPSHOT_DEBUG]",
                    f"frame_{chain_str}: {patched} balise(s) <style> reconstruite(s) depuis CSSOM",
                )
            if truncated:
                log_debug("[SNAPSHOT_DEBUG]", f"frame_{chain_str}: budget style tags dépassé, scan tronqué")
            outer_name = f"frame_{chain_str}.dom_outer.html"

            (frames_dir / outer_name).write_text(outer, encoding="utf-8", errors="ignore")

            files = {"dom_outer": f"frames/{outer_name}"}
            if include_page_source:
                try:
                    src = current_frame.content() or ""
                except Exception:
                    src = ""
                src_name = f"frame_{chain_str}.page_source.html"
                (frames_dir / src_name).write_text(src, encoding="utf-8", errors="ignore")
                files["page_source"] = f"frames/{src_name}"

            out.append(
                {
                    "chain": chain,
                    "chain_str": chain_str,
                    "url": url,
                    "title": title,
                    "text_len": text_len,
                    "inputs_count": inputs_count,
                    "files": files,
                }
            )

    return out


def _slug(s: str) -> str:
    s = (s or "").strip().lower()
    s = re.sub(r"[^a-z0-9_-]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return (s[:60] or "snapshot")


def _capture_current_outer_html(driver) -> str:
    """Capture légère du DOM courant avant action, sans wait/clic/navigation."""
    page = driver
    snapshot_ctx = page
    try:
        from Survey.dom_frame_selector import _select_best_frame_chain
        from Survey.frame_utils import switch_to_frame_chain as _switch_ctx

        _best_chain, _ = _select_best_frame_chain(driver)
        with _switch_ctx(driver, _best_chain) as _ok:
            if _ok:
                snapshot_ctx = getattr(driver, "_current_frame", page)
    except Exception:
        snapshot_ctx = page

    html, patched, truncated = _capture_outer_html_cssom_safe(snapshot_ctx)
    if patched > 0:
        log_debug(
            "[SNAPSHOT_DEBUG]",
            f"pre_action_dom: {patched} balise(s) <style> reconstruite(s) depuis CSSOM",
        )
    if truncated:
        log_debug("[SNAPSHOT_DEBUG]", "pre_action_dom: budget style tags dépassé, scan tronqué")
    return html


def dump_page_snapshot(
    driver,
    *,
    reason: str,
    out_root: Optional[str] = None,
    question_blocks: Any = None,
    snapshot_name: Optional[str] = None,
    artifact_profile: Optional[str] = None,
    pre_action_dom: Optional[str] = None,
) -> str:
    """
    Sauvegarde un snapshot de page "debug" :
    - meta.json (url, title, timestamp, reason)
    - dom_outer.html (documentElement.outerHTML)
    - page_source.html (page.content())
    - viewport.png (screenshot viewport)
    - page.mhtml (si Chrome/Chromium via CDP natif Playwright)
    - question_blocks.json (si fourni)

    Le profil ``action_validation`` est réservé aux captures automatiques de
    Phase 1A/1B : les artefacts y sont explicitement orientés action.
    Le DOM post-action reste obligatoire ; un DOM pre-action léger peut être
    fourni par l’observer d’action pour faciliter le diagnostic. Les
    représentations HTML/MHTML redondantes sont omises. Les autres appelants
    conservent le format de snapshot historique.
    """
    page = driver
    is_action_validation = artifact_profile == "action_validation"

    ts = time.strftime("%Y%m%d_%H%M%S")

    forced = (snapshot_name or os.getenv("SURVEY_SNAPSHOT_NAME", "") or "").strip()
    if forced:
        folder_name = _slug(forced)
    else:
        folder_name = f"{ts}_{_slug(reason)}"

    is_local = RUN_ENV != "prod"
    default_root = "./snapshots" if is_local else "/tmp/snapshots"

    root = Path(out_root or os.getenv("SURVEY_SNAPSHOT_DIR", default_root))
    folder = root / folder_name
    folder.mkdir(parents=True, exist_ok=True)

    try:
        _wait_dom_settle(driver)
    except Exception:
        pass

    # Contexte de frame réellement sélectionné pour l'analyse de la question
    # (même résolution que analyze_dom : _select_best_frame_chain +
    # switch_to_frame_chain, dom_frame_selector.py / frame_utils.py — non
    # modifiés ici). Sur une page sans frameset, best_chain == [] et
    # snapshot_ctx reste `page` : capture strictement inchangée.
    snapshot_ctx = page
    try:
        from Survey.dom_frame_selector import _select_best_frame_chain
        from Survey.frame_utils import switch_to_frame_chain as _switch_ctx

        _best_chain, _ = _select_best_frame_chain(driver)
        with _switch_ctx(driver, _best_chain) as _ok:
            if _ok:
                snapshot_ctx = getattr(driver, "_current_frame", page)
    except Exception:
        snapshot_ctx = page

    # Meta
    try:
        url = page.url
    except Exception:
        url = ""

    ready_state = ""
    dom_sig = ""
    title = ""
    try:
        title = snapshot_ctx.evaluate("() => document.title") or ""
        try:
            ready_state = snapshot_ctx.evaluate("() => document.readyState") or ""
        except Exception:
            ready_state = ""

        try:
            dom_sig = snapshot_ctx.evaluate("""() =>
                [document.readyState,
                 (document.documentElement && document.documentElement.outerHTML || '').length,
                 (document.body && (document.body.innerText || '').length) || 0,
                 document.querySelectorAll(
                     "input:not([type='hidden']),select,textarea,[role='radio'],[role='checkbox'],[contenteditable='true']"
                 ).length].join('|')
            """) or ""
        except Exception:
            dom_sig = ""

    except Exception:
        title = ""

    meta = {
        "ts": ts,
        "ready_state": ready_state,
        "dom_sig": dom_sig,
        "reason": reason,
        "url": url,
        "title": title,
    }
    if is_action_validation:
        meta.update(
            {
                "capture_phase": "post_action",
                "artifacts": {
                    "pre_action_dom": "pre_action_dom.html" if pre_action_dom else None,
                    "dom": "post_action_dom.html",
                    "screenshot": "post_action_viewport.png",
                },
            }
        )
    if is_action_validation:
        try:
            artifacts = meta.get("artifacts")
            if isinstance(artifacts, dict):
                meta["artifacts"] = {k: v for k, v in artifacts.items() if v}
        except Exception:
            pass
    (folder / "meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    # DOM outerHTML
    dom_name = "post_action_dom.html" if is_action_validation else "dom_outer.html"
    outer, patched, truncated = _capture_outer_html_cssom_safe(snapshot_ctx)
    if patched > 0:
        log_debug(
            "[SNAPSHOT_DEBUG]",
            f"{dom_name}: {patched} balise(s) <style> reconstruite(s) depuis CSSOM",
        )
    if truncated:
        log_debug("[SNAPSHOT_DEBUG]", f"{dom_name}: budget style tags dépassé, scan tronqué")
    (folder / dom_name).write_text(outer, encoding="utf-8", errors="ignore")

    if is_action_validation and pre_action_dom:
        try:
            (folder / "pre_action_dom.html").write_text(
                pre_action_dom,
                encoding="utf-8",
                errors="ignore",
            )
        except Exception:
            pass

    if not is_action_validation:
        # DOM body
        try:
            body_outer = snapshot_ctx.evaluate("() => document.body ? document.body.outerHTML : ''") or ""
        except Exception:
            body_outer = ""
        (folder / "dom_body.html").write_text(body_outer, encoding="utf-8", errors="ignore")

        if forced:
            try:
                (folder / f"{_slug(forced)}.dom_body.html").write_text(body_outer, encoding="utf-8", errors="ignore")
            except Exception:
                pass

        # page_source
        try:
            src = snapshot_ctx.content() or ""
        except Exception:
            src = ""
        (folder / "page_source.html").write_text(src, encoding="utf-8", errors="ignore")

        # Texte visible
        try:
            body_text = page.evaluate("() => (document.body && (document.body.innerText || '')) || ''") or ""
        except Exception:
            body_text = ""
        try:
            (folder / "body_text.txt").write_text(body_text, encoding="utf-8", errors="ignore")
        except Exception:
            pass

    # Screenshot viewport
    try:
        screenshot_name = "post_action_viewport.png" if is_action_validation else "viewport.png"
        page.screenshot(path=str(folder / screenshot_name))
    except Exception:
        pass

    if not is_action_validation:
        # MHTML via CDP natif Playwright
        try:
            cdp_session = page.context.new_cdp_session(page)
            res = cdp_session.send("Page.captureSnapshot", {"format": "mhtml"})
            cdp_session.detach()
            data = (res or {}).get("data")
            if data:
                (folder / "page.mhtml").write_text(data, encoding="utf-8", errors="ignore")
        except Exception as e:
            (folder / "mhtml_error.txt").write_text(repr(e), encoding="utf-8")

    # Contenu des <script src> du document capturé (Browser Capsule, additif) :
    # matière première d'un futur rejeu navigateur, aucun effet sur le reste.
    try:
        from Survey.browser_capsule import collect_external_scripts

        _ext_scripts = collect_external_scripts(page, snapshot_ctx)
        if _ext_scripts:
            (folder / "external_scripts.json").write_text(
                json.dumps(_ext_scripts, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    except Exception:
        pass

    # Contenu des <link rel=stylesheet href> du document capturé (même principe,
    # blocs indépendants : l'échec de l'un n'affecte pas l'autre).
    try:
        from Survey.browser_capsule import collect_external_stylesheets

        _ext_styles = collect_external_stylesheets(page, snapshot_ctx)
        if _ext_styles:
            (folder / "external_stylesheets.json").write_text(
                json.dumps(_ext_styles, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    except Exception:
        pass

    # Réponses des XHR/fetch émis par le document (même principe, bloc
    # indépendant) : config de widgets chargée au load, absente des deux
    # artefacts ci-dessus. Aucune requête réseau (cache HTTP seul).
    try:
        from Survey.browser_capsule import collect_xhr_fetch_resources

        _ext_requests = collect_xhr_fetch_resources(snapshot_ctx)
        if _ext_requests:
            (folder / "external_requests.json").write_text(
                json.dumps(_ext_requests, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    except Exception:
        pass

    # Dump frames
    try:
        frames = _dump_frames_best_effort(
            driver,
            folder,
            include_page_source=not is_action_validation,
        )
    except Exception:
        frames = []

    if frames:
        try:
            best = sorted(
                frames,
                key=lambda f: (int(f.get("inputs_count", 0)), int(f.get("text_len", 0))),
                reverse=True,
            )[0]
        except Exception:
            best = None

        try:
            meta.update({"frames_count": len(frames), "frames": frames, "best_frame": best})
            (folder / "meta.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        except Exception:
            pass

    if question_blocks is not None:
        try:
            qb_path = folder / "question_blocks.json"
            qb_path.write_text(
                json.dumps(question_blocks, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            dbg = (os.getenv("DOM_CONTEXT_DEBUG", "0") or "").strip().lower()
            if dbg in {"1", "true", "yes", "on"}:
                print(
                    f"[DOM_CONTEXT_DEBUG] snapshot_write question_blocks_path={qb_path} "
                    f"blocks_count={len(question_blocks or [])}"
                )
        except Exception:
            pass

    return str(folder)


def snapshot_if_enabled(driver, *, reason: str, question_blocks: Any = None) -> Optional[str]:
    """
    Hot-toggle snapshot via ENV SURVEY_SNAPSHOT ou flag-file.
    Retourne le chemin du snapshot si créé.
    """
    import os
    from pathlib import Path

    # À ce moment du flux, survey_executor a déjà importé action_dispatcher et
    # l'analyse DOM est terminée. On installe donc ici le hook passif d'action
    # avant le futur execute_actions_plan(), sans modifier son comportement.
    if _phase1a_enabled():
        _install_action_observer()
        if _bdl_cta_trace_enabled():
            _install_cta_observer()
            _install_cta_coverage_observer()

    # BDL-4 étape 2 : collecte extraction indépendante du snapshot (JSON léger,
    # pas de DOM). Drain la trace des règles une fois par page analysée.
    # BDL-4 ter (additif) : dossier de collecte retenu pour y rattacher, plus
    # bas, le HTML du snapshot de la même page une fois celui-ci écrit.
    collected_extraction_folder: Optional[str] = None
    if (
        reason == "after_dom_analyze"
        and question_blocks is not None
        and _bdl_extract_collect_enabled()
    ):
        try:
            from Survey.failure_recorder import bdl_extract_sample_tick

            if bdl_extract_sample_tick():
                collected_extraction_folder = _collect_extraction_pass(driver, question_blocks)
        except Exception:
            pass

    v = (os.getenv("SURVEY_SNAPSHOT", "1") or "").strip().lower()
    if v in ("1", "true", "all", "on", "yes"):
        snapshot_folder = dump_page_snapshot(driver, reason=reason, question_blocks=question_blocks)
        _attach_snapshot_body_html(collected_extraction_folder, snapshot_folder)
        return snapshot_folder
    if v in ("0", "false", "off", "no"):
        return None

    is_local = RUN_ENV != "prod"
    default_flag = "./snapshots/.snapshot_flag" if is_local else "/tmp/survey_snapshot.flag"
    flag_path = Path(os.getenv("SURVEY_SNAPSHOT_FLAG_FILE", default_flag))

    try:
        if not flag_path.exists():
            return None

        content = (flag_path.read_text(encoding="utf-8", errors="ignore") or "").strip().lower()
        if content in ("1", "true", "on", "yes", "all"):
            snapshot_folder = dump_page_snapshot(driver, reason=reason, question_blocks=question_blocks)
            _attach_snapshot_body_html(collected_extraction_folder, snapshot_folder)
            return snapshot_folder
        if content in ("0", "false", "off", "no", ""):
            return None

        return None
    except Exception:
        return None


# =============================================================================
# PHASE 1A — OBSERVABILITÉ PASSIVE
# =============================================================================
# Les hooks ci-dessous enveloppent les deux points critiques existants sans changer
# leurs valeurs de retour ni leur stratégie : analyze_dom() puis execute_actions_plan().
# Ils sont idempotents et toute erreur d'observabilité est absorbée. L'objectif de 1A
# est uniquement de constater/capturer les incohérences, jamais de retry ni de réparer.
#
# Local/attach est activé par défaut. En prod, le pipeline est désactivé par défaut pour
# ne pas ajouter de captures lourdes ni de latence au parc réel. Un test prod explicite
# reste possible avec SURVEY_OBSERVABILITY=1.

_LAST_EXTRACTED_BLOCKS: dict[int, Any] = {}


def _phase1a_enabled() -> bool:
    default = "0" if RUN_ENV == "prod" else "1"
    value = (os.getenv("SURVEY_OBSERVABILITY", default) or "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def _bdl_action_collect_enabled() -> bool:
    """BDL-2b : mode collecte des plans d'actions PASS (activé par défaut ; "0" le désactive).

    Flag DISTINCT de SURVEY_OBSERVABILITY. Le hook d'action n'étant installé que
    si l'observabilité est active, le mode collecte la suppose active : sans elle,
    ce flag n'a aucun effet.
    """
    value = (os.getenv("SURVEY_BDL_COLLECT", "0") or "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def _bdl_extract_collect_enabled() -> bool:
    """BDL-4 étape 2 : mode collecte extraction (activé par défaut ; "0" le désactive).

    Flag DISTINCT de SURVEY_OBSERVABILITY et de SURVEY_BDL_COLLECT (action).
    Indépendant de SURVEY_SNAPSHOT : la collecte n'écrit qu'un JSON léger,
    sans DOM ni screenshot, donc ne dépend pas de la capture lourde.
    """
    value = (os.getenv("SURVEY_BDL_EXTRACT_COLLECT", "1") or "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def _bdl_cta_trace_enabled() -> bool:
    """BDL-5 étape 1 : trace CTA passive en mémoire (activée par défaut ; "0" la désactive).

    Flag DISTINCT de SURVEY_OBSERVABILITY, SURVEY_BDL_COLLECT (action) et
    SURVEY_BDL_EXTRACT_COLLECT (extraction). Comme le hook d'action, l'enveloppe
    CTA n'est installée que si l'observabilité est active.
    """
    value = (os.getenv("SURVEY_BDL_CTA_TRACE", "0") or "").strip().lower()
    return value in {"1", "true", "yes", "on"}


def _collect_extraction_pass(
    driver,
    question_blocks,
    exit_reason: Optional[str] = None,
    exit_reason_detail: Optional[str] = None,
) -> Optional[str]:
    """BDL-4 étape 2 : persiste blocs allégés + déclenchements de règles d'une page analysée.

    Appelée UNIQUEMENT pour reason="after_dom_analyze" avec des blocs disponibles.
    Drain la trace des règles (extraction_rule_trace) : les événements sont
    attachés à la page puis le buffer est vidé. Ne lève jamais.

    exit_reason / exit_reason_detail (additifs) : cf. collect_extraction_if_enabled
    ci-dessous.

    Retourne le dossier de collecte créé, ou None (désactivé/plafond/erreur) —
    utilisé par snapshot_if_enabled (BDL-4 ter, additif) pour y rattacher le
    HTML du snapshot de la même page une fois celui-ci écrit.
    """
    try:
        from Survey.extraction_rule_trace import drain
        from Survey.failure_recorder import record_collected_extraction

        rule_events = drain()
        return record_collected_extraction(
            driver,
            question_blocks=question_blocks,
            rule_events=rule_events,
            exit_reason=exit_reason,
            exit_reason_detail=exit_reason_detail,
        )
    except Exception as exc:
        try:
            from Survey.log_utils import log_debug as _log_debug
            _log_debug("[BDL_COLLECT]", f"collect extraction pass error: {type(exc).__name__}: {exc}")
        except Exception:
            pass
        return None


# BDL-4 ter (additif) : rattache au dossier de collecte d'extraction le HTML du
# snapshot de LA MÊME page, une fois celui-ci écrit par dump_page_snapshot.
#
# Pourquoi : la collecte (JSON léger) est écrite AVANT le snapshot dans
# snapshot_if_enabled (cf. ci-dessous), donc le dossier de collecte ne peut pas
# contenir le HTML au moment de sa propre écriture. On réutilise ici le fichier
# déjà produit par dump_page_snapshot (dom_body.html : document.body.outerHTML,
# éléments masqués compris) — aucune nouvelle capture, aucun coût navigateur
# supplémentaire, aucune lecture par l'oracle (simple copie de fichier).
#
# Ne lève jamais : un échec de copie (snapshot désactivé/en échec, dossier
# absent, erreur disque) laisse le dossier de collecte identique à aujourd'hui.
def _attach_snapshot_body_html(extraction_folder: Optional[str], snapshot_folder: Optional[str]) -> None:
    if not extraction_folder or not snapshot_folder:
        return
    try:
        src = Path(snapshot_folder) / "dom_body.html"
        if not src.is_file():
            return
        dst = Path(extraction_folder) / "snapshot_dom_body.html"
        dst.write_bytes(src.read_bytes())
    except Exception:
        pass


# BDL-4 bis : collecte d'extraction pour les sorties anticipées de l'analyse de
# page (abandon DOM-only avant soft_restart, ex. "image_only_clickable_options").
#
# Pourquoi : ces chemins retournent avant d'atteindre le seul appel existant à
# snapshot_if_enabled(reason="after_dom_analyze") (cf. survey_executor.py), donc
# une page dont l'extraction produit 0 bloc et qui sort par ce chemin n'était
# jamais collectée — angle mort pour l'oracle BDL-4. Cette fonction est un point
# d'entrée additif et SÉPARÉ : elle n'est appelée par aucun code existant et ne
# change ni la navigation, ni les budgets/retries, ni les valeurs de retour du
# bot. Ne lève jamais.
#
# Dédoublonnage : la même page peut être ré-analysée plusieurs fois de suite par
# la boucle (ex. soft_restart ignoré en local) sans qu'aucune navigation réelle
# n'ait eu lieu. Pour ne pas saturer le plafond de collecte ni créer de
# doublons consécutifs, on retient sur le driver la dernière clé (url, motif
# général, motif fin, nombre de blocs) déjà collectée et on ignore une
# répétition immédiate de la même clé. Ce n'est PAS un historique global : un
# changement réel de page (URL, l'un des deux motifs ou nombre de blocs
# différent) redevient collectable aussitôt.
def collect_extraction_if_enabled(
    driver,
    question_blocks,
    *,
    exit_reason: Optional[str] = None,
    exit_reason_detail: Optional[str] = None,
) -> None:
    """Variante de la collecte BDL-4 étape 2 utilisable hors de snapshot_if_enabled.

    À appeler juste avant un `return` de sortie anticipée d'analyse de page,
    avec les blocs déjà extraits (éventuellement vides) et, si connus, un motif
    de sortie général (ex. "image_only_inputs:restarted") et un motif fin
    (ex. "image_only_clickable_options", tel qu'établi par le détecteur, quand
    le chemin appelant le connaît). Les deux sont conservés séparément dans le
    corpus : exit_reason_detail n'efface jamais exit_reason. Ne lève jamais ;
    sans effet si la collecte est désactivée.
    """
    if not _bdl_extract_collect_enabled():
        return
    try:
        try:
            url = getattr(driver, "url", None)
            url = url if isinstance(url, str) else None
        except Exception:
            url = None

        key = (url, exit_reason, exit_reason_detail, len(question_blocks or []))
        try:
            if getattr(driver, "_bdl_extract_early_exit_last_key", None) == key:
                return
            driver._bdl_extract_early_exit_last_key = key
        except Exception:
            pass

        from Survey.failure_recorder import bdl_extract_sample_tick

        if bdl_extract_sample_tick():
            _collect_extraction_pass(
                driver,
                question_blocks,
                exit_reason=exit_reason,
                exit_reason_detail=exit_reason_detail,
            )
    except Exception:
        pass


def _collect_action_pass(driver, actions, result, report, runtime_state_before) -> None:
    """BDL-2b : capture les faits runtime avant/après d'un plan jugé PASS.

    Appelée UNIQUEMENT quand le validator n'a trouvé aucun échec (le chemin
    d'échec existant reste inchangé et n'appelle pas cette fonction). Mêmes
    primitives de capture que le chemin d'échec (browser_capsule), mais sans DOM
    complet ni screenshot. Ne lève jamais et ne modifie pas `result`.
    """
    try:
        from Survey.browser_capsule import (
            build_action_trace,
            capture_runtime_state,
            collect_mutation_observer,
        )
        from Survey.failure_recorder import record_collected_action

        runtime_state_after = capture_runtime_state(driver, actions)
        mutations = collect_mutation_observer(driver, actions)
        action_trace = build_action_trace(
            actions=actions,
            dispatcher_success=bool(result),
            report=report,
            before_state=runtime_state_before,
            after_state=runtime_state_after,
            mutations=mutations,
            # BDL-3 : le chemin PASS doit porter les mêmes observations par action
            # que le chemin d'échec (valeur demandée / préparée, statut par action).
            action_results=getattr(driver, "_bdl_action_results", None),
        )
        record_collected_action(
            driver,
            report=report,
            actions=actions,
            action_trace=action_trace,
            dispatcher_success=bool(result),
        )
    except Exception as exc:
        try:
            from Survey.log_utils import log_debug as _log_debug
            _log_debug("[BDL_COLLECT]", f"collect pass error: {type(exc).__name__}: {exc}")
        except Exception:
            pass


def _install_extraction_observer() -> None:
    try:
        import Survey.dom_analyzer as dom_analyzer
        from Survey.question_block_validator import validate_question_blocks
        from Survey.failure_recorder import record_validation_failure

        original = dom_analyzer.analyze_dom
        if getattr(original, "_phase1a_observer", False):
            return

        def observed_analyze_dom(driver, *args, **kwargs):
            result = original(driver, *args, **kwargs)
            blocks = result or []
            try:
                _LAST_EXTRACTED_BLOCKS[id(driver)] = blocks
                report = validate_question_blocks(blocks, driver=driver)
                if not report.get("ok", True):
                    record_validation_failure(
                        driver,
                        stage="extraction",
                        report=report,
                        question_blocks=blocks,
                    )
            except Exception as exc:
                try:
                    from Survey.log_utils import log_debug
                    log_debug("[OBSERVABILITY]", f"extraction validator error: {type(exc).__name__}: {exc}")
                except Exception:
                    pass
            return result

        observed_analyze_dom._phase1a_observer = True
        observed_analyze_dom._phase1a_original = original
        dom_analyzer.analyze_dom = observed_analyze_dom
    except Exception:
        pass


def _install_action_observer() -> None:
    try:
        import Survey.action_dispatcher as action_dispatcher
        from Survey.action_fix_hook import observe_action_fix_successes
        from Survey.action_validator import validate_actions
        from Survey.failure_recorder import record_validation_failure

        original = action_dispatcher.execute_actions_plan
        if getattr(original, "_phase1a_observer", False):
            return

        @observe_action_fix_successes()
        def observed_execute_actions_plan(driver, actions, *args, **kwargs):
            pre_action_dom = ""
            try:
                pre_action_dom = _capture_current_outer_html(driver)
            except Exception:
                pre_action_dom = ""

            # Additif (Browser Capsule, Phase 3B) : faits d'état runtime "avant"
            # et installation d'un MutationObserver passif, en complément de
            # pre_action_dom ci-dessus. N'observe que le flux normal existant
            # (original() ci-dessous) — n'en modifie ni n'en déclenche rien.
            # Toute erreur dégrade silencieusement vers None/False, jamais une
            # cause d'échec pour le survey.
            runtime_state_before = None
            try:
                from Survey.browser_capsule import capture_runtime_state, install_mutation_observer
                runtime_state_before = capture_runtime_state(driver, actions)
                install_mutation_observer(driver, actions)
            except Exception:
                runtime_state_before = None

            result = original(driver, actions, *args, **kwargs)
            try:
                question_blocks = _LAST_EXTRACTED_BLOCKS.get(id(driver))
                # BDL-3 : conserver l'observation par action fournie par le
                # dispatcher; son booléen global ne décrit pas chaque action.
                action_results = getattr(driver, "_bdl_action_results", None)
                report = validate_actions(
                    actions,
                    dispatcher_success=bool(result),
                    driver=driver,
                    question_blocks=question_blocks,
                )
                if not report.get("ok", True):
                    # Additif (Browser Capsule, Phase 3B) : faits d'état "après",
                    # mutations bornées observées pendant original() ci-dessus, et
                    # déroulé structuré — uniquement calculés lorsqu'un incident
                    # est déjà enregistré (même déclenchement que le reste de
                    # l'observabilité), jamais recalculés différemment.
                    runtime_state_after = None
                    action_trace = None
                    try:
                        from Survey.browser_capsule import (
                            build_action_trace,
                            capture_runtime_state,
                            collect_mutation_observer,
                        )
                        runtime_state_after = capture_runtime_state(driver, actions)
                        mutations = collect_mutation_observer(driver, actions)
                        action_trace = build_action_trace(
                            actions=actions,
                            dispatcher_success=bool(result),
                            report=report,
                            before_state=runtime_state_before,
                            after_state=runtime_state_after,
                            mutations=mutations,
                            action_results=action_results,
                        )
                    except Exception:
                        runtime_state_after = None
                        action_trace = None

                    record_validation_failure(
                        driver,
                        stage="action",
                        report=report,
                        question_blocks=question_blocks,
                        actions=actions,
                        pre_action_dom=pre_action_dom,
                        # runtime_state.json capture le même instant que
                        # post_action_dom.html (l'état "après", cf. 3B.2 du
                        # plan) ; le détail avant/après complet vit dans
                        # action_trace.json (before_state/after_state), pas
                        # dupliqué ici.
                        runtime_state=runtime_state_after,
                        action_trace=action_trace,
                    )
                elif _bdl_action_collect_enabled():
                    # BDL-2b : plan jugé PASS -> collecte des faits runtime
                    # avant/après dans un emplacement distinct des failure cases.
                    _collect_action_pass(driver, actions, result, report, runtime_state_before)
            except Exception as exc:
                try:
                    from Survey.log_utils import log_debug
                    log_debug("[OBSERVABILITY]", f"action validator error: {type(exc).__name__}: {exc}")
                except Exception:
                    pass
            return result

        observed_execute_actions_plan._phase1a_observer = True
        observed_execute_actions_plan._phase1a_original = original
        action_dispatcher.execute_actions_plan = observed_execute_actions_plan
    except Exception:
        pass


def _install_cta_observer() -> None:
    """BDL-5 étape 1 : enveloppe passive de cta_handler._click_with_intercept.

    _click_with_intercept est le point de passage commun des clics CTA : les
    fonctions publiques de cta_handler le résolvent par lookup global à chaque
    appel, donc remplacer l'attribut du module suffit, sans modifier cta_handler.py
    ni dépendre de la façon dont les appelants importent ses fonctions publiques.
    Ne couvre PAS les clics natifs qui contournent _click_with_intercept ni les
    chemins CTA propres à survey_executor / action_dispatcher (voir audit BDL-5).
    Idempotent ; toute erreur est absorbée.
    """
    try:
        import Survey.cta_handler as cta_handler
        from Survey.cta_trace import build_observed_click

        original = cta_handler._click_with_intercept
        if getattr(original, "_phase1a_observer", False):
            return

        observed = build_observed_click(original, cta_handler)
        observed._phase1a_observer = True
        observed._phase1a_original = original
        cta_handler._click_with_intercept = observed
    except Exception:
        pass


def _install_cta_coverage_observer() -> None:
    """BDL-5 étape 2 : couverture déclarée des appels CTA de haut niveau.

    Enveloppe passive des fonctions publiques de cta_handler (cta_trace.ENTRY_FUNCTIONS)
    pour classer chaque appel observed / unobserved_path / no_click / raised : l'oracle
    pourra s'abstenir quand un clic est passé hors de _click_with_intercept.
    Les modules qui ont importé ces fonctions PAR VALEUR avant l'installation sont
    rebindés (cta_trace.rebind_aliases), donc le résultat ne dépend pas de l'ordre
    d'import. Idempotent (marque _phase1a_observer) ; une erreur sur une fonction
    n'empêche pas les autres ; toute erreur est absorbée.
    """
    try:
        import Survey.cta_handler as cta_handler
        from Survey.cta_trace import ENTRY_FUNCTIONS, build_observed_entry, rebind_aliases
    except Exception:
        return
    for name in ENTRY_FUNCTIONS:
        try:
            original = getattr(cta_handler, name, None)
            if original is None or getattr(original, "_phase1a_observer", False):
                continue
            wrapped = build_observed_entry(original, name, cta_handler)
            wrapped._phase1a_observer = True
            wrapped._phase1a_original = original
            setattr(cta_handler, name, wrapped)
            rebind_aliases(cta_handler, original, wrapped)
        except Exception:
            continue


# survey_executor importe page_snapshot avant son appel à analyze_dom(). Le hook
# extraction est donc installé immédiatement et reste transparent pour tout appelant.
if _phase1a_enabled():
    _install_extraction_observer()
    # BDL-5 : enveloppe CTA posée dès l'import pour ne pas rater les premiers
    # clics d'un parcours (consentement, accueil), avant le premier snapshot.
    if _bdl_cta_trace_enabled():
        _install_cta_observer()
        _install_cta_coverage_observer()
