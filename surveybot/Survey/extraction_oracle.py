from __future__ import annotations

"""Oracle d'extraction BDL-4 (étape 3) — OBSERVATION SEULE.

Évalue, pour chaque bloc d'une page collectée (`extraction_pass.json`, étape 2),
des contradictions STRUCTURELLES internes au bloc. Fonction pure : aucune I/O,
aucun navigateur, aucune comparaison au DOM. Le verdict est écrit dans le JSON
collecté (clé "oracle") ; il ne modifie ni le validateur, ni failure_cases, ni
AutoFix, ni l'extraction.

Principe de prédictibilité : un seul jeu de règles par famille d'itype, aucune
cascade. On s'ABSTIENT (INCONCLUSIVE) dès que le bloc n'offre pas de preuve
fiable (itype inconnu ou non couvert, options tronquées par la collecte,
plusieurs blocs partageant un même group_key).

Verdicts par bloc (le plus fort l'emporte) :
  BUG_CONFIRMED : invariant arithmétique/structurel violé (preuve forte).
  SUSPECTED     : incohérence probable mais des widgets légitimes existent.
  PASS          : au moins une règle applicable évaluée, aucune ne se déclenche.
  INCONCLUSIVE  : aucune règle applicable ou preuve insuffisante (motif donné).

Règles v1 (aucune ne lit le DOM) :
  radio/checkbox : options vides                     -> BUG_CONFIRMED
  radio/checkbox : min_select > max_select (> 0)     -> BUG_CONFIRMED
  checkbox       : max_select > nb d'options         -> BUG_CONFIRMED
  radio          : max_select > 1                    -> SUSPECTED
  radio/checkbox : options dupliquées (normalisées)  -> SUSPECTED
  text/textarea/number : options non vides           -> SUSPECTED
  itype hors contrat BDL-1                           -> INCONCLUSIVE (« non documenté »)
  dropdown/select/select_rps/matrix/button           -> INCONCLUSIVE (abstention structurelle)

Règle v2, additive (lit uniquement les autres blocs de la MÊME page, toujours
aucune I/O ni comparaison au DOM) :
  radio : >= 3 blocs frères (group_key distincts, même texte de question
          normalisé), chacun avec exactement 1 option fiable (non tronquée)
          -> SUSPECTED (jamais BUG_CONFIRMED : des widgets légitimes à 1 option
          isolée existent, ex. case de consentement).

Règle v3, additive — seule règle qui compare au DOM, et uniquement via le fait
précalculé `payload["dom_summary"]` (écrit par Survey/failure_recorder.py à la
collecte ; best-effort, absent par défaut). L'évaluation elle-même reste une
fonction pure : aucun navigateur, aucune I/O ici, seulement la lecture d'un fait
déjà fourni dans le payload :
  radio/text/textarea/number : comptage DOM correspondant
          (`dom_summary.radio_group_count` / `text_like_count`) STRICTEMENT
          SUPÉRIEUR au nombre de blocs extraits de la catégorie sur la page
          -> SUSPECTED sur les blocs de cette catégorie (sous-extraction avérée :
          des contrôles DOM restent non couverts). Comparaison volontairement
          asymétrique : un comptage DOM <= au nombre de blocs (y compris 0, qui
          signifie « aucun contrôle natif détecté », par ex. radios rendues en
          images, pas « aucun contrôle attendu ») ne déclenche jamais ce signal —
          seule la sous-extraction est une preuve fiable ici, une page
          légitimement désagrégée en plus de blocs que de contrôles DOM natifs
          ne l'est pas. Abstention totale si `dom_summary` absent (anciens
          payloads : verdict inchangé) ou si la page contient un bloc
          itype="matrix" (ce contrat autorise déjà une matrice à être couverte
          par UN bloc non 1:1 avec le DOM ; comparer serait un faux positif
          garanti).

Règle v4, additive — verdict de PAGE (pas de bloc, aucun `target_id`) pour une
page collectée SANS AUCUN bloc (`blocks` vide). Lit uniquement le fait déjà
fourni par la collecte (`payload["exit_reason"]`, BDL-4 bis) : jamais de DOM, ne
dépend d'aucun compte de contrôles ni d'aucun host/plateforme.
  blocks vide + exit_reason présent -> SUSPECTED (clé "page_verdict", signal
          "zero_block_exit_reason") : le bot a constaté lui-même qu'il
          abandonnait l'analyse de cette page, donc 0 bloc n'est pas un simple
          verdict absent mais un indice fort de sous-extraction. Jamais
          BUG_CONFIRMED : la page pourrait être légitimement vide pour une
          autre raison que l'extraction (ex. page transitoire).
  blocks vide + exit_reason absent -> comportement inchangé, aucun verdict
          inventé (page de chargement/fin légitime).
"""

import unicodedata
from typing import Any, Optional

from Survey.log_utils import log_debug

ORACLE_VERSION = 1

PASS = "PASS"
SUSPECTED = "SUSPECTED"
BUG_CONFIRMED = "BUG_CONFIRMED"
INCONCLUSIVE = "INCONCLUSIVE"

# Rang de sévérité : le verdict d'un bloc est celui du signal le plus fort.
_RANK = {PASS: 0, SUSPECTED: 1, BUG_CONFIRMED: 2}

_CHOICE_ITYPES = {"radio", "checkbox"}
_TEXT_ITYPES = {"text", "textarea", "number"}
# Types du contrat BDL-1 (§2) sans règle v1 : abstention structurelle (le contrat
# interdit d'inférer un bug d'une liste d'options vide sur dropdown/select).
_ABSTAIN_ITYPES = {"dropdown", "select", "select_rps", "matrix", "button"}
_CONTRACT_ITYPES = _CHOICE_ITYPES | _TEXT_ITYPES | _ABSTAIN_ITYPES

# Règle v2 (signal page-level additif, cf. docstring du module).
_MIN_SIBLING_RADIO_CLUSTER = 3
_MAX_BLOCKS_FOR_SIBLING_SCAN = 500  # budget de boucle ; au-delà, abstention contrôlée

# Règle v4 (signal page-level additif, cf. docstring du module). Niveau
# synchronisé avec tools/bdl4_measure.py (SIGNAL_LEVEL) : garder identique.
ZERO_BLOCK_EXIT_SIGNAL = "zero_block_exit_reason"

# Règle v3 (signal DOM-coverage additif, cf. docstring du module).
_MAX_BLOCKS_FOR_DOM_COVERAGE_SCAN = 500  # budget de boucle ; au-delà, abstention contrôlée
# Catégorie itype -> clé correspondante dans payload["dom_summary"].
_DOM_COVERAGE_CATEGORIES = {
    "radio": "radio_group_count",
    "text": "text_like_count",
    "textarea": "text_like_count",
    "number": "text_like_count",
}


def _norm_lc(value: Any) -> str:
    # Même forme canonique que question_block_validator._norm_lc (NFKC + espaces, minuscules).
    return " ".join(unicodedata.normalize("NFKC", str(value or "")).split()).lower()


def _to_int(value: Any) -> int:
    """Entier >= 0 ; absent / invalide / booléen -> 0 (= « non renseigné », comme le validateur)."""
    if isinstance(value, bool):
        return 0
    try:
        return max(int(value or 0), 0)
    except Exception:
        return 0


def _options_info(block: dict) -> tuple:
    """(options normalisées non vides, nombre total d'options, liste tronquée ?).

    `options_count` (écrit par la collecte) donne le total réel ; absent dans les
    anciens fichiers -> on retombe sur la longueur de la liste conservée.
    """
    raw = block.get("options")
    opts = raw if isinstance(raw, list) else []
    normalized = [n for n in (_norm_lc(o) for o in opts) if n]
    total = block.get("options_count")
    total = total if isinstance(total, int) and not isinstance(total, bool) and total >= 0 else len(opts)
    truncated = total > len(opts)
    return normalized, total, truncated


def _signals_for(block: dict, itype: str) -> list:
    """Liste de (signal, verdict) déclenchés pour ce bloc, ou [] si rien."""
    normalized, total, truncated = _options_info(block)
    min_sel = _to_int(block.get("min_select"))
    max_sel = _to_int(block.get("max_select"))
    out: list = []

    if itype in _CHOICE_ITYPES:
        if total == 0:
            out.append(("choice_without_options", BUG_CONFIRMED))
        if min_sel > 0 and max_sel > 0 and min_sel > max_sel:
            out.append(("invalid_selection_limits", BUG_CONFIRMED))
        # Comptage fiable seulement si la collecte n'a pas tronqué les options.
        if itype == "checkbox" and max_sel > 0 and total > 0 and not truncated and max_sel > total:
            out.append(("max_select_exceeds_options", BUG_CONFIRMED))
        if itype == "radio" and max_sel > 1:
            out.append(("radio_max_select_gt_1", SUSPECTED))
        if normalized and len(normalized) != len(set(normalized)):
            out.append(("duplicate_options", SUSPECTED))
    elif itype in _TEXT_ITYPES:
        if total > 0:
            out.append(("text_with_options", SUSPECTED))
    return out


def _group_key(block: dict) -> str:
    ctx = block.get("context")
    return _norm_lc(ctx.get("group_key")) if isinstance(ctx, dict) else ""


def _sibling_single_option_radio_clusters(entries: list) -> set:
    """Indices des blocs radio « frères » (même page) à signaler pour la règle v2.

    Motif visé : une matrice N lignes x M colonnes (boutons image) désagrégée par
    erreur en N*M blocs radio à 1 option au lieu de N blocs à M options. Chaque
    bloc individuel reste structurellement valide (d'où le PASS v1) ; seul le
    rapprochement entre blocs frères de la page révèle l'anomalie. `shared_keys`
    (group_key identique répété) est un motif distinct déjà couvert ailleurs et
    n'est pas requis ici : group_key distincts suffisent à définir des blocs
    indépendants aux yeux de v1.
    """
    if len(entries) > _MAX_BLOCKS_FOR_SIBLING_SCAN:
        log_debug("oracle_sibling_cluster", f"budget depasse ({len(entries)} blocs) -> abstention")
        return set()

    by_question: dict = {}
    for i, b in enumerate(entries):
        if _norm_lc(b.get("itype")) != "radio":
            continue
        normalized, total, truncated = _options_info(b)
        if truncated or total != 1 or len(normalized) != 1:
            continue
        question = _norm_lc(b.get("question"))
        if not question:
            continue
        by_question.setdefault(question, []).append(i)

    flagged: set = set()
    for idxs in by_question.values():
        if len(idxs) >= _MIN_SIBLING_RADIO_CLUSTER:
            flagged.update(idxs)
    return flagged


def _dom_coverage_mismatch_idx(entries: list, payload: Any) -> set:
    """Indices des blocs radio/text/textarea/number à signaler pour la règle v3.

    Compare, par catégorie (`_DOM_COVERAGE_CATEGORIES`), le nombre de blocs
    extraits de cette catégorie au comptage DOM correspondant (fait précalculé,
    jamais recalculé ici : aucune I/O dans ce module). Signale uniquement la
    sous-extraction (comptage DOM strictement supérieur au nombre de blocs) ;
    un comptage DOM inférieur ou égal, 0 compris, n'est jamais un signal (cf.
    docstring du module, règle v3). Abstention totale si le résumé est absent
    (payload ancien ou collecte indisponible) ou si la page contient un bloc
    itype="matrix" (contrat non 1:1 déjà accepté ailleurs).
    """
    dom_summary = payload.get("dom_summary") if isinstance(payload, dict) else None
    if not isinstance(dom_summary, dict):
        return set()
    if any(_norm_lc(b.get("itype")) == "matrix" for b in entries):
        return set()
    if len(entries) > _MAX_BLOCKS_FOR_DOM_COVERAGE_SCAN:
        log_debug("oracle_dom_coverage", f"budget depasse ({len(entries)} blocs) -> abstention")
        return set()

    idx_by_dom_key: dict = {}
    for i, b in enumerate(entries):
        dom_key = _DOM_COVERAGE_CATEGORIES.get(_norm_lc(b.get("itype")))
        if dom_key:
            idx_by_dom_key.setdefault(dom_key, []).append(i)

    flagged: set = set()
    for dom_key, idxs in idx_by_dom_key.items():
        dom_count = dom_summary.get(dom_key)
        if not isinstance(dom_count, int) or isinstance(dom_count, bool) or dom_count < 0:
            continue
        if dom_count > len(idxs):
            flagged.update(idxs)
    return flagged


def _evaluate_block(
    block: dict, index: int, shared_keys: set, sibling_cluster_idx: set, dom_coverage_idx: set,
) -> dict:
    itype = _norm_lc(block.get("itype"))
    item: dict = {"index": index, "target_id": block.get("target_id") or None, "itype": itype or None}

    if not itype:
        item.update(verdict=INCONCLUSIVE, reason="missing_itype")
    elif itype not in _CONTRACT_ITYPES:
        # Type nouveau : revue du contrat, jamais un bug d'extraction.
        item.update(verdict=INCONCLUSIVE, reason="undocumented_itype")
    elif itype in _ABSTAIN_ITYPES:
        item.update(verdict=INCONCLUSIVE, reason="unsupported_itype")
    elif _group_key(block) in shared_keys:
        # Carrousel / contenu dynamique : blocs jumeaux, faits non indépendants.
        item.update(verdict=INCONCLUSIVE, reason="shared_group_key")
    else:
        signals = _signals_for(block, itype)
        if itype == "radio" and index in sibling_cluster_idx:
            # Additif, enregistré après les signaux v1 : cf. docstring du module.
            signals = signals + [("sibling_single_option_radio_cluster", SUSPECTED)]
        if index in dom_coverage_idx:
            # Additif, enregistré après les signaux précédents : cf. docstring du module.
            signals = signals + [("dom_interactive_controls_uncovered", SUSPECTED)]
        if signals:
            item["verdict"] = max((v for _, v in signals), key=lambda v: _RANK[v])
            item["signals"] = [s for s, _ in signals]
        else:
            item["verdict"] = PASS
    return item


def evaluate_extraction_pass(payload: Any) -> Optional[dict]:
    """Verdict par bloc à partir d'un payload `extraction_pass.json`.

    Retourne None si le payload n'a pas de liste `blocks` (on n'invente rien).
    Ne lève jamais sur un payload partiel ou mal formé.
    """
    blocks = payload.get("blocks") if isinstance(payload, dict) else None
    if not isinstance(blocks, list):
        return None
    entries = [b for b in blocks if isinstance(b, dict)]

    if not entries:
        # Règle v4 (cf. docstring du module) : ne s'applique qu'à une page SANS
        # AUCUN bloc. Un exit_reason signifie que le bot a lui-même constaté
        # l'abandon de l'analyse ; sans lui, comportement strictement inchangé
        # (aucun verdict inventé pour une page à 0 bloc légitime).
        exit_reason = payload.get("exit_reason") if isinstance(payload, dict) else None
        if isinstance(exit_reason, str) and exit_reason.strip():
            return {
                "version": ORACLE_VERSION,
                "blocks": [],
                "summary": {},
                "page_verdict": {"verdict": SUSPECTED, "signals": [ZERO_BLOCK_EXIT_SIGNAL]},
            }
        return {"version": ORACLE_VERSION, "blocks": [], "summary": {}}

    # group_key partagé par plusieurs blocs de la page (hors valeur vide).
    seen: dict = {}
    for b in entries:
        gk = _group_key(b)
        if gk:
            seen[gk] = seen.get(gk, 0) + 1
    shared_keys = {gk for gk, n in seen.items() if n > 1}
    try:
        sibling_cluster_idx = _sibling_single_option_radio_clusters(entries)
    except Exception:
        sibling_cluster_idx = set()
    try:
        dom_coverage_idx = _dom_coverage_mismatch_idx(entries, payload)
    except Exception:
        dom_coverage_idx = set()

    results = []
    summary: dict = {}
    for i, b in enumerate(entries):
        try:
            item = _evaluate_block(b, i, shared_keys, sibling_cluster_idx, dom_coverage_idx)
        except Exception:
            item = {"index": i, "verdict": INCONCLUSIVE, "reason": "oracle_error"}
        results.append(item)
        summary[item["verdict"]] = summary.get(item["verdict"], 0) + 1

    return {"version": ORACLE_VERSION, "blocks": results, "summary": summary}