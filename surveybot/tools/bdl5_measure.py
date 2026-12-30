#!/usr/bin/env python3
"""BDL-5 v2 étape 3 — annotation et mesure de l'oracle CTA.

Outil en lecture seule sur le corpus collecté (`bdl_collect_cta/*.jsonl`,
voir `Survey/failure_recorder.record_collected_cta` pour le format exact) :
ne lance pas de navigateur, ne modifie ni SurveyBot, ni la collecte, ni
l'oracle CTA (`Survey/cta_oracle.py`). Aucun seuil de précision ni de rappel
n'est fixé ici : l'outil mesure et rend les chiffres lisibles avec leurs
effectifs ; la décision de clôture reste à l'utilisateur.

Trois commandes (report, worklist, annotate) :
  report    : rejoue l'oracle sur le corpus, confronte ses verdicts aux
              annotations humaines et affiche un rapport (inventaire,
              distribution, confrontation, couverture, listes de relecture).
  worklist  : écrit, pour les enregistrements NON annotés, un fichier de
              travail lisible (jamais versionné, jamais fusionné
              automatiquement dans le fichier d'annotations) pour juger sans
              rouvrir les fichiers de collecte bruts.

  annotate  : fusionne dans le fichier d'annotations les jugements saisis dans
              la colonne `truth` du worklist (validation identique à report).

Unité de mesure : un enregistrement de clic = une ligne `kind="click"` d'un
fichier de collecte. Les enregistrements de couverture (`kind="entry"`,
« appel sans clic tracé ») sont comptés à part dans l'inventaire ; ils ne
sont ni annotés, ni confrontés, ni rejoués par l'oracle.

Clé d'identification (voir `record_key`) : empreinte sha256 (16 hex) du
contenu JSON canonique de l'enregistrement entier (clés triées). Stable par
construction : elle ne dépend ni du nom ni de l'emplacement du fichier de
collecte, donc elle survit à un déplacement ou un renommage. Elle sert aussi
de détecteur de doublon : un même enregistrement présent dans plusieurs
fichiers (copie, bug de collecte) produit la même clé et n'est compté
qu'une fois ; les occurrences supplémentaires sont signalées, jamais
silencieusement perdues.

Vocabulaire fermé du jugement humain (colonne `truth` du fichier
d'annotations) :
  clic_reussi     le clic a bien fait avancer la page (ou la transition
                  attendue a eu lieu).
  clic_rate       le clic n'a PAS produit la progression attendue alors
                  qu'il le devait — classe positive, le bug à détecter.
  hors_perimetre  le clic est correct en soi mais la situation relève d'un
                  autre problème (réponse non saisie en amont, page
                  d'arrivée imposant un prérequis navigateur, etc.). Compté
                  à part, exclu des métriques de précision/rappel.
  indetermine     l'annotateur ne peut pas trancher. Exclu des métriques.
Colonne optionnelle `transition_type` (vocabulaire fermé, pour isoler des
familles plus tard, non exploité par ce patch) :
  clic_normal | slider_navigation_interne | autre
Colonne `note` : texte libre optionnel.

Une annotation dont la clé est inconnue du corpus, ou dont `truth`/
`transition_type` sort du vocabulaire fermé, est rejetée explicitement
(jamais silencieuse, jamais fatale) et listée dans le rapport.

cd C:\projects\Surveys\surveybot\surveybot
python -m tools.bdl5_measure report
python -m tools.bdl5_measure worklist
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from Survey.cta_oracle import evaluate_cta_click

ANNOTATION_FIELDS = ["key", "truth", "transition_type", "note"]
VALID_TRUTH = {"clic_reussi", "clic_rate", "hors_perimetre", "indetermine"}
VALID_TRANSITION = {"clic_normal", "slider_navigation_interne", "autre"}

WORKLIST_FIELDS = [
    "key", "host", "caller", "target_text", "verdict", "reason",
    "signals_changed", "marker_before_txt", "marker_after_txt",
    "truth", "transition_type", "note",
]

# Avertissement de taille d'échantillon (§4 du cahier des charges) : ce n'est
# PAS un seuil de réussite, seulement le signal qu'une précision/un rappel
# calculé sur très peu de cas confrontés est trop bruité pour être lu comme
# une mesure fiable.
MIN_SAMPLE_FOR_SIGNIFICANCE = 10

# Taille par défaut de l'échantillon déterministe de PASS non annotés (§6) :
# assez pour repérer un bug silencieux récurrent sans relire tout le corpus.
DEFAULT_PASS_SAMPLE_SIZE = 20

_STR_LIMIT = 80


def _default_root() -> Path:
    return Path(os.getenv("SURVEY_BDL_CTA_COLLECT_DIR", "../bdl_collect_cta"))


def _clean(text: Any, limit: int = _STR_LIMIT) -> str:
    return " ".join(str(text or "").split())[:limit]


def _host(record: dict) -> str:
    """Hôte de la page avant le clic (plateforme), lecture seule, jamais fatale."""
    page = record.get("page_before")
    url = page.get("url") if isinstance(page, dict) else None
    try:
        return (urlparse(str(url or "")).hostname or "").lower() or "(inconnu)"
    except Exception:
        return "(inconnu)"


def record_key(record: dict) -> str:
    """Clé stable d'un enregistrement : empreinte du contenu JSON canonique.

    Indépendante du fichier/dossier d'origine (survit à un déplacement ou un
    renommage) ; deux enregistrements au contenu rigoureusement identique
    (copie, doublon de collecte) produisent la même clé — c'est voulu, c'est
    ce qui permet la détection de doublon. 16 caractères hexadécimaux (64
    bits) : largement suffisant pour l'échelle de ce corpus, lisible dans un
    CSV.
    """
    canonical = json.dumps(record, sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _target_text(record: dict) -> str:
    target = record.get("target")
    if not isinstance(target, dict):
        return ""
    text = _clean(target.get("text"), 60)
    if text:
        return text
    return f"{target.get('tag') or ''}#{target.get('id') or ''}".strip("#")


# ---------------------------------------------------------------------------
# Corpus collecté (lecture seule)
# ---------------------------------------------------------------------------
def load_corpus(root: Path) -> dict:
    """Lit tout le corpus de clics CTA collectés dans ``root``.

    Jamais fatal : fichier illisible, ligne JSON invalide, ligne qui n'est
    pas un objet -> comptés dans ``invalid_lines``, jamais levés. Un
    enregistrement de clic (``kind="click"``) vu plusieurs fois (même clé)
    n'est conservé qu'une fois ; les occurrences en trop sont listées dans
    ``duplicate_clicks``, jamais perdues silencieusement. Les enregistrements
    de couverture (``kind="entry"``) sont comptés à part, par motif
    (``outcome``) ; tout autre ``kind`` est compté dans ``other_kind``
    (défensif : ne devrait pas apparaître dans un corpus réel).
    """
    files = sorted(root.glob("*.jsonl")) if root.is_dir() else []
    clicks: dict = {}
    locations: dict = defaultdict(list)
    coverage: Counter = Counter()
    other_kind: Counter = Counter()
    invalid_lines = 0

    for f in files:
        try:
            text = f.read_text(encoding="utf-8")
        except Exception:
            invalid_lines += 1
            continue
        for line_no, raw in enumerate(text.splitlines(), start=1):
            raw = raw.strip()
            if not raw:
                continue
            try:
                rec = json.loads(raw)
            except Exception:
                invalid_lines += 1
                continue
            if not isinstance(rec, dict):
                invalid_lines += 1
                continue
            kind = rec.get("kind")
            if kind == "click":
                key = record_key(rec)
                locations[key].append(f"{f.name}:{line_no}")
                clicks.setdefault(key, rec)
            elif kind == "entry":
                coverage[str(rec.get("outcome") or "?")] += 1
            else:
                other_kind[str(kind)] += 1

    duplicate_clicks = [
        {"key": key, "occurrences": len(locs), "locations": locs}
        for key, locs in locations.items() if len(locs) > 1
    ]
    duplicates_ignored = sum(d["occurrences"] - 1 for d in duplicate_clicks)

    return {
        "files": [f.name for f in files],
        "invalid_lines": invalid_lines,
        "clicks": clicks,
        "duplicate_clicks": duplicate_clicks,
        "duplicates_ignored": duplicates_ignored,
        "coverage": dict(coverage),
        "coverage_total": sum(coverage.values()),
        "other_kind": dict(other_kind),
    }


# ---------------------------------------------------------------------------
# Fichier d'annotations (versionné)
# ---------------------------------------------------------------------------
def read_annotations_file(path: Path) -> list:
    """Lit le CSV d'annotations (séparateur ';' ou ',' détecté sur l'en-tête,
    BOM toléré). Tolérant : fichier absent ou vide -> liste vide (jamais une
    erreur, le corpus peut légitimement n'avoir encore aucune annotation)."""
    if not path.is_file():
        return []
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        return []
    lines = text.splitlines()
    header = lines[0]
    delimiter = ";" if header.count(";") >= header.count(",") else ","
    return [dict(r) for r in csv.DictReader(lines, delimiter=delimiter)]


def validate_annotations(rows: list, known_keys: set) -> tuple:
    """Sépare les annotations exploitables des rejets explicites.

    Rejette (jamais silencieusement, jamais fatal) : clé vide, clé absente du
    corpus (fichier déplacé, faute de frappe, corpus pas encore collecté), ou
    jugement/transition hors vocabulaire fermé.
    """
    valid, rejected = [], []
    for r in rows:
        key = str(r.get("key") or "").strip()
        truth = str(r.get("truth") or "").strip()
        transition = str(r.get("transition_type") or "").strip()
        if not key:
            rejected.append({"key": key, "reason": "missing_key"})
            continue
        if key not in known_keys:
            rejected.append({"key": key, "reason": "unknown_key"})
            continue
        if truth not in VALID_TRUTH:
            rejected.append({"key": key, "reason": "invalid_truth", "truth": truth})
            continue
        if transition and transition not in VALID_TRANSITION:
            rejected.append({"key": key, "reason": "invalid_transition_type", "transition_type": transition})
            continue
        valid.append({"key": key, "truth": truth, "transition_type": transition, "note": str(r.get("note") or "")})
    return valid, rejected


# ---------------------------------------------------------------------------
# Rapport
# ---------------------------------------------------------------------------
def _inventory(corpus: dict, clicks: dict) -> dict:
    """§1 : de quoi le corpus est fait, avant tout jugement — permet de voir
    un corpus déséquilibré (une seule plateforme, un seul appelant) avant de
    tirer une conclusion sur les verdicts."""
    by_host: Counter = Counter(_host(r) for r in clicks.values())
    by_caller: Counter = Counter(str(r.get("caller") or "?") for r in clicks.values())
    return {
        "files": len(corpus["files"]),
        "clicks_unique": len(clicks),
        "duplicate_click_groups": len(corpus["duplicate_clicks"]),
        "duplicates_ignored": corpus["duplicates_ignored"],
        "coverage_total": corpus["coverage_total"],
        "coverage_by_outcome": corpus["coverage"],
        "invalid_lines": corpus["invalid_lines"],
        "other_kind": corpus["other_kind"],
        "by_host": dict(by_host),
        "by_caller": dict(by_caller),
    }


def _verdict_distribution(verdicts: dict) -> dict:
    """§2 : distribution des verdicts/raisons sur TOUT le corpus (annoté ou
    non) — montre si l'oracle s'abstient massivement ou ne voit jamais
    certaines raisons, indépendamment de l'effort d'annotation."""
    v = Counter(r["verdict"] for r in verdicts.values())
    reasons = Counter(r["reason"] for r in verdicts.values())
    return {"verdicts": dict(v), "reasons": dict(reasons)}


def _signal_distribution(clicks: dict) -> dict:
    """§3 : quels signaux changent réellement, et quel statut de marqueur
    revient le plus — permet de voir si une règle repose sur un signal rare
    au point de ne jamais se déclencher sur le corpus réel."""
    signals: Counter = Counter()
    marker_status: Counter = Counter()
    for rec in clicks.values():
        for s in rec.get("signals_changed") or []:
            signals[str(s)] += 1
        marker_status[str(rec.get("marker_status"))] += 1
    return {"signals_changed": dict(signals), "marker_status": dict(marker_status)}


def _item(key: str, rec: dict, verdict: dict, note: str = "") -> dict:
    return {
        "key": key, "host": _host(rec), "caller": rec.get("caller") or None,
        "target_text": _target_text(rec), "reason": verdict["reason"], "note": note,
    }


def _confrontation(clicks: dict, verdicts: dict, annotations: list) -> dict:
    """§4 : la seule section qui compare l'oracle à une vérité humaine.
    Restreinte aux jugements clic_reussi/clic_rate (hors_perimetre et
    indetermine sont hors sujet pour mesurer l'oracle, voir le cahier des
    charges) ; comptés séparément pour ne pas les faire disparaître.
    """
    matrix: dict = {v: {"clic_reussi": 0, "clic_rate": 0} for v in ("PASS", "SUSPECTED", "INCONCLUSIVE")}
    excluded = Counter()
    false_negatives, abstentions_on_clic_rate, false_positives = [], [], []

    for ann in annotations:
        key, truth = ann["key"], ann["truth"]
        if truth not in ("clic_reussi", "clic_rate"):
            excluded[truth] += 1
            continue
        verdict = verdicts[key]["verdict"]
        matrix[verdict][truth] += 1
        rec = clicks[key]
        if truth == "clic_rate" and verdict == "PASS":
            # Faux négatif : le bug à détecter, manqué — la seule régression
            # qu'un durcissement de règle ne doit jamais introduire.
            false_negatives.append(_item(key, rec, verdicts[key], ann["note"]))
        elif truth == "clic_rate" and verdict == "INCONCLUSIVE":
            # Abstention sur un vrai bug : ni détection ni validation, à ne
            # pas mélanger avec un faux négatif (l'oracle ne s'est pas trompé,
            # il ne s'est pas prononcé).
            abstentions_on_clic_rate.append(_item(key, rec, verdicts[key], ann["note"]))
        elif truth == "clic_reussi" and verdict == "SUSPECTED":
            # Faux positif : un clic qui a marché, signalé à tort.
            false_positives.append(_item(key, rec, verdicts[key], ann["note"]))

    tp = matrix["SUSPECTED"]["clic_rate"]
    fn = matrix["PASS"]["clic_rate"]
    fp = matrix["SUSPECTED"]["clic_reussi"]
    abst_clic_rate = matrix["INCONCLUSIVE"]["clic_rate"]
    abst_clic_reussi = matrix["INCONCLUSIVE"]["clic_reussi"]
    confronted = sum(matrix[v][t] for v in matrix for t in ("clic_reussi", "clic_rate"))
    abstentions_total = abst_clic_rate + abst_clic_reussi

    precision = round(tp / (tp + fp), 3) if (tp + fp) else None
    recall = round(tp / (tp + fn), 3) if (tp + fn) else None
    abstention_rate = round(abstentions_total / confronted, 3) if confronted else None

    return {
        "matrix": matrix,
        "excluded_from_metrics": dict(excluded),
        "confronted_total": confronted,
        "true_positive": tp, "false_negative": fn, "false_positive": fp,
        "abstentions_on_clic_rate": abst_clic_rate, "abstentions_total": abstentions_total,
        "abstention_rate": abstention_rate,
        "precision": precision, "recall": recall,
        "significant": confronted >= MIN_SAMPLE_FOR_SIGNIFICANCE,
        "false_negatives": false_negatives,
        "abstentions_on_clic_rate_items": abstentions_on_clic_rate,
        "false_positives": false_positives,
    }


# Familles suivies pour §5 (voir cahier des charges : « aucun clic_rate,
# aucune abstention, aucun SUSPECTED, etc. ») : si l'une d'elles est à zéro
# dans l'annoté, le reste du rapport (confrontation, précision, rappel) est
# construit sur un corpus annoté qui ne couvre pas ce cas — à signaler avant
# de lire les chiffres comme représentatifs.
_TRUTH_FAMILIES = ("clic_reussi", "clic_rate", "hors_perimetre", "indetermine")
_VERDICT_FAMILIES = ("PASS", "SUSPECTED", "INCONCLUSIVE")


def _annotation_coverage(clicks: dict, verdicts: dict, annotations: list) -> dict:
    """§5 : part du corpus réellement annotée, et familles encore absentes de
    l'annoté — sans ça, un rapport flatteur peut simplement refléter
    l'absence de cas difficiles dans l'échantillon annoté, pas une vraie
    qualité de l'oracle."""
    by_key = {a["key"]: a for a in annotations}
    truth_counts = Counter(a["truth"] for a in annotations)
    verdict_counts = Counter(verdicts[k]["verdict"] for k in by_key if k in verdicts)
    missing = [f"aucun {t} annoté" for t in _TRUTH_FAMILIES if truth_counts.get(t, 0) == 0]
    missing += [f"aucun verdict {v} annoté" for v in _VERDICT_FAMILIES if verdict_counts.get(v, 0) == 0]
    by_host_annotated = Counter(_host(clicks[k]) for k in by_key if k in clicks)
    total = len(clicks)
    return {
        "annotated_unique_clicks": len(by_key),
        "total_unique_clicks": total,
        "annotation_rate": round(len(by_key) / total, 3) if total else None,
        "by_host_annotated": dict(by_host_annotated),
        "missing_families": missing,
    }


def _review_lists(clicks: dict, verdicts: dict, annotations: list, sample_size: int) -> dict:
    """§6 : ce qui mérite une relecture humaine en priorité — tous les
    SUSPECTED et INCONCLUSIVE non encore annotés (pour ne rien laisser passer
    côté suspect/abstention), plus un échantillon de PASS non annotés
    (déterministe : trié par clé, reproductible d'un run à l'autre) pour
    chercher un bug silencieux que l'oracle validerait à tort."""
    annotated_keys = {a["key"] for a in annotations}
    by_verdict: dict = defaultdict(list)
    for key in sorted(clicks):
        if key in annotated_keys:
            continue
        v = verdicts[key]
        by_verdict[v["verdict"]].append(_item(key, clicks[key], v))
    pass_unannotated = by_verdict.get("PASS", [])
    return {
        "suspected_unannotated": by_verdict.get("SUSPECTED", []),
        "inconclusive_unannotated": by_verdict.get("INCONCLUSIVE", []),
        "pass_unannotated_total": len(pass_unannotated),
        "pass_sample": pass_unannotated[:sample_size],
        "pass_sample_size": sample_size,
    }


def build_report(root: Path, annotations_path: Path, sample_size: int = DEFAULT_PASS_SAMPLE_SIZE) -> dict:
    corpus = load_corpus(root)
    clicks = corpus["clicks"]
    verdicts = {key: evaluate_cta_click(rec) for key, rec in clicks.items()}

    raw_rows = read_annotations_file(annotations_path)
    valid, rejected = validate_annotations(raw_rows, set(clicks))

    return {
        "inventory": _inventory(corpus, clicks),
        "verdict_distribution": _verdict_distribution(verdicts),
        "signal_distribution": _signal_distribution(clicks),
        "confrontation": _confrontation(clicks, verdicts, valid),
        "annotation_coverage": _annotation_coverage(clicks, verdicts, valid),
        "review": _review_lists(clicks, verdicts, valid, sample_size),
        "rejected_annotations": rejected,
    }


def render(report: dict) -> str:
    inv, vd, sd, cf, cov, rv = (
        report[k] for k in ("inventory", "verdict_distribution", "signal_distribution",
                             "confrontation", "annotation_coverage", "review")
    )
    out = [
        f"INVENTAIRE : {inv['files']} fichier(s), {inv['clicks_unique']} clic(s) unique(s), "
        f"{inv['duplicates_ignored']} occurrence(s) en double ignorée(s) "
        f"({inv['duplicate_click_groups']} clic(s) concerné(s)), "
        f"{inv['coverage_total']} enregistrement(s) de couverture {inv['coverage_by_outcome']}",
        f"  par hôte : {inv['by_host']}",
        f"  par appelant : {inv['by_caller']}",
    ]
    if inv["invalid_lines"]:
        out.append(f"  ATTENTION : {inv['invalid_lines']} ligne(s) JSON invalide(s) ignorée(s)")
    if inv["other_kind"]:
        out.append(f"  ATTENTION : kind(s) inattendu(s) : {inv['other_kind']}")

    out.append("")
    out.append(f"VERDICTS (tout le corpus) : {vd['verdicts']}")
    out.append(f"  raisons : {vd['reasons']}")
    out.append(f"SIGNAUX CHANGÉS : {sd['signals_changed']}")
    out.append(f"  statuts de marqueur : {sd['marker_status']}")

    out.append("")
    out.append(f"CONFRONTATION (annotés clic_reussi/clic_rate, n={cf['confronted_total']}) : {cf['matrix']}")
    if cf["excluded_from_metrics"]:
        out.append(f"  exclus des métriques (hors_perimetre/indetermine) : {cf['excluded_from_metrics']}")
    out.append(f"  vrais positifs={cf['true_positive']} faux négatifs={cf['false_negative']} "
               f"faux positifs={cf['false_positive']} abstentions sur clic_rate={cf['abstentions_on_clic_rate']}")
    out.append(f"  taux d'abstention parmi les confrontés : {cf['abstention_rate']}")
    sig = "" if cf["significant"] else f" (NON SIGNIFICATIF : moins de {MIN_SAMPLE_FOR_SIGNIFICANCE} cas confrontés)"
    out.append(f"  précision={cf['precision']} rappel={cf['recall']}{sig}")
    for label, items in (("FAUX NÉGATIF", cf["false_negatives"]),
                          ("ABSTENTION SUR CLIC_RATE", cf["abstentions_on_clic_rate_items"]),
                          ("FAUX POSITIF", cf["false_positives"])):
        for it in items:
            out.append(f"  {label} : {it}")

    out.append("")
    out.append(f"COUVERTURE DE L'ANNOTATION : {cov['annotated_unique_clicks']}/{cov['total_unique_clicks']} "
               f"({cov['annotation_rate']})")
    out.append(f"  par hôte (annotés) : {cov['by_host_annotated']}")
    if cov["missing_families"]:
        out.append(f"  familles absentes de l'annoté : {cov['missing_families']}")

    out.append("")
    out.append(f"À RELIRE — SUSPECTED non annoté(s) ({len(rv['suspected_unannotated'])}) :")
    for it in rv["suspected_unannotated"]:
        out.append(f"  {it}")
    out.append(f"À RELIRE — INCONCLUSIVE non annoté(s) ({len(rv['inconclusive_unannotated'])}) :")
    for it in rv["inconclusive_unannotated"]:
        out.append(f"  {it}")
    out.append(f"À RELIRE — échantillon de PASS non annotés "
               f"({len(rv['pass_sample'])}/{rv['pass_unannotated_total']}, taille {rv['pass_sample_size']}) :")
    for it in rv["pass_sample"]:
        out.append(f"  {it}")

    if report["rejected_annotations"]:
        out.append("")
        out.append(f"ATTENTION : {len(report['rejected_annotations'])} annotation(s) rejetée(s) :")
        for r in report["rejected_annotations"]:
            out.append(f"  {r}")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Aide à l'annotation (fichier de travail, jamais versionné)
# ---------------------------------------------------------------------------
def build_worklist_rows(root: Path, annotations_path: Path) -> list:
    corpus = load_corpus(root)
    clicks = corpus["clicks"]
    valid, _ = validate_annotations(read_annotations_file(annotations_path), set(clicks))
    annotated_keys = {a["key"] for a in valid}
    rows = []
    for key, rec in sorted(clicks.items()):
        if key in annotated_keys:
            continue
        v = evaluate_cta_click(rec)
        mb = rec.get("marker_before") if isinstance(rec.get("marker_before"), dict) else {}
        ma = rec.get("marker_after") if isinstance(rec.get("marker_after"), dict) else {}
        rows.append({
            "key": key, "host": _host(rec), "caller": rec.get("caller") or "",
            "target_text": _target_text(rec),
            "verdict": v["verdict"], "reason": v["reason"],
            "signals_changed": ",".join(rec.get("signals_changed") or []),
            "marker_before_txt": _clean(mb.get("txt")), "marker_after_txt": _clean(ma.get("txt")),
            "truth": "", "transition_type": "", "note": "",
        })
    return rows


def cmd_worklist(root: Path, annotations_path: Path, output: Path) -> int:
    rows = build_worklist_rows(root, annotations_path)
    with output.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=WORKLIST_FIELDS, delimiter=";")
        writer.writeheader()
        writer.writerows(rows)
    print(f"{output} : {len(rows)} enregistrement(s) non annoté(s) à relire "
          f"(fichier de travail, non versionné, ne remplace pas {annotations_path}).")
    return 0


def cmd_annotate(root: Path, annotations_path: Path, worklist: Path) -> int:
    """Fusionne dans le fichier d'annotations les jugements saisis (colonne `truth`)
    dans le fichier de travail. Seules les lignes dont `truth` est renseigné sont
    prises ; les lignes invalides (clé inconnue, vocabulaire hors liste) sont
    rejetées et listées, jamais écrites. Une annotation déjà présente pour la même
    clé est remplacée par la nouvelle. Le fichier de travail n'est jamais modifié."""
    if not worklist.is_file():
        print(f"{worklist} introuvable : lance d'abord `worklist`.")
        return 1
    filled = [r for r in read_annotations_file(worklist) if str(r.get("truth") or "").strip()]
    known = set(load_corpus(root)["clicks"])
    new_valid, rejected = validate_annotations(filled, known)
    existing_valid, _ = validate_annotations(read_annotations_file(annotations_path), known)
    merged = {a["key"]: a for a in existing_valid}
    merged.update({a["key"]: a for a in new_valid})
    with annotations_path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=ANNOTATION_FIELDS, delimiter=";")
        writer.writeheader()
        writer.writerows(merged[k] for k in sorted(merged))
    print(f"{annotations_path} : {len(new_valid)} annotation(s) ajoutée(s)/mise(s) à jour, "
          f"{len(merged)} au total, {len(rejected)} rejetée(s).")
    for rej in rejected:
        print(f"  rejet : {rej}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("report", help="mesurer l'oracle sur le corpus collecté")
    r.add_argument("--root", type=Path, default=_default_root())
    r.add_argument("--annotations", type=Path, default=Path("bdl5_cta_annotations.csv"))
    r.add_argument("--sample-size", type=int, default=DEFAULT_PASS_SAMPLE_SIZE)
    r.add_argument("--json", type=Path, help="écrire aussi le rapport en JSON")

    w = sub.add_parser("worklist", help="générer le fichier de travail d'annotation (non versionné)")
    w.add_argument("--root", type=Path, default=_default_root())
    w.add_argument("--annotations", type=Path, default=Path("bdl5_cta_annotations.csv"))
    w.add_argument("--output", type=Path, default=Path("bdl5_cta_worklist.csv"))

    n = sub.add_parser("annotate", help="fusionner les `truth` remplis du worklist dans le fichier d'annotations")
    n.add_argument("--root", type=Path, default=_default_root())
    n.add_argument("--annotations", type=Path, default=Path("bdl5_cta_annotations.csv"))
    n.add_argument("--worklist", type=Path, default=Path("bdl5_cta_worklist.csv"))

    args = parser.parse_args()

    if args.cmd == "annotate":
        return cmd_annotate(args.root, args.annotations, args.worklist)

    if args.cmd == "worklist":
        return cmd_worklist(args.root, args.annotations, args.output)

    report = build_report(args.root, args.annotations, args.sample_size)
    print(render(report))
    if args.json:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
