"""Apprentissage contrôlé de Dalila (BNF16, BNF18, critères de recette).

Cycle : question mal comprise → candidat (terme anonymisé) → contrôles automatiques → publication ou rejet
→ journal d'audit → annulation possible.

Seuls des SYNONYMES / FORMULATIONS sont appris (un libellé rattaché à un concept existant de l'ontologie).
Jamais un prix, une disponibilité ou une règle. Contrôles obligatoires avant publication :
  1. concept existant et de type lexical ;
  2. au moins N conversations distinctes (défaut 3) ;
  3. appui sur une source configurée ou les données AFI (ou référence fournie par un agent AFI) ;
  4. aucune donnée personnelle ;
  5. pas un fait (pas de chiffre, de montant ni de statut) ;
  6. pas de conflit avec un autre concept ;
  7. aucune régression sur le jeu de test multilingue (data/nlu_regression.yaml).
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from functools import lru_cache
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import audit, pii
from ..core.config import DATA_DIR, get_settings
from ..core.textnorm import normalize
from .lexicon import COMMODITES, COMMON_WORDS, GOUVERNORATS, SECTEURS, SERVICES
from .models import Activite, ChatbotSource, LearningCandidate, OntologyLabel, Zone
from .nlu import build_index, parse
from .ontology import CONCEPT_KINDS, INTENT_TO_CLASS, current_version, learned_labels

MAX_EXAMPLES = 5
MAX_TOKENS_PER_QUESTION = 5

# Un terme qui ressemble à un fait (montant, surface, statut, disponibilité) n'est jamais appris.
_FACT = re.compile(
    r"(^\d+$|\d+[.,]\d+|\d{3,}|\b(dt|tnd|dinars?|eur|euros?|m2|ha|prix|price|tarif|disponible|available|reserve|"
    r"vendu|sold|gratuit|free|interdit|autorise|obligatoire)\b|دينار|سعر|متاح|محجوز)")
# Mots qui entourent une donnée personnelle masquée (« je m'appelle [NOM] », « tel [TEL] ») : jamais candidats
_PII_CONTEXT = {normalize(w) for w in {"appelle", "m'appelle", "nom", "prenom", "name", "tel", "tél", "telephone", "phone", "portable",
                "gsm", "mobile", "mail", "email", "e-mail", "courriel", "adresse", "address", "numero", "cin", "rib",
                "iban", "esmi", "ismi", "ra9mi", "noumrou", "اسمي", "إسمي", "رقمي", "هاتف", "تلفون", "بريد"}}
_GENERIC_KINDS = {"gov": {g[0] for g in GOUVERNORATS}, "secteur": set(SECTEURS), "commodite": set(COMMODITES),
                  "service": set(SERVICES), "intent": set(INTENT_TO_CLASS) | {"compare"}}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def valid_concept(concept: str | None) -> bool:
    if not concept or ":" not in concept:
        return False
    kind, key = concept.split(":", 1)
    return kind in CONCEPT_KINDS and key in _GENERIC_KINDS.get(kind, set())


KIND_LABELS = {"secteur": "Secteur d'activité", "commodite": "Commodité / proximité", "gov": "Gouvernorat",
               "service": "Procédure AFI", "intent": "Intention"}
_INTENT_LABELS = {"search": "Recherche de terrain", "procedure": "Procédure", "incentives": "Avantages / incitations",
                  "orientation": "Orientation vers un organisme", "study": "Étude de projet", "compare": "Comparaison"}
_SERVICE_LABELS = {"ACQ": "Acquisition d'un lot", "ENCH": "Vente aux enchères",
                   "ATT_FONC": "Attestation de situation foncière", "ATT_HYPO": "Attestation d'insertion d'hypothèque",
                   "ATT_MAIN": "Attestation de mainlevée", "ACTE": "Acte de précision / contrat final",
                   "AUT_VENTE": "Autorisation de vente", "COPIE": "Copie conforme"}


def concept_label(concept: str | None) -> str | None:
    if not valid_concept(concept):
        return None
    kind, key = concept.split(":", 1)
    if kind == "secteur":
        label = SECTEURS[key][0]
    elif kind == "commodite":
        label = COMMODITES[key][0]
    elif kind == "gov":
        label = next(g[1] for g in GOUVERNORATS if g[0] == key)
    elif kind == "service":
        label = _SERVICE_LABELS.get(key, key)
    else:
        label = _INTENT_LABELS.get(key, key)
    return f"{KIND_LABELS[kind]} — {label}"


def concepts_catalogue() -> list[dict[str, Any]]:
    """Concepts auxquels un agent AFI peut rattacher un terme (pour l'écran de supervision)."""
    out = []
    for kind, kind_label in KIND_LABELS.items():
        concepts = [{"code": f"{kind}:{k}", "libelle": concept_label(f"{kind}:{k}").split(" — ", 1)[1]}
                    for k in _GENERIC_KINDS[kind]]
        out.append({"kind": kind, "libelle": kind_label,
                    "concepts": sorted(concepts, key=lambda c: normalize(c["libelle"]))})
    return out


# ---------------------------------------------------------------------------------------------------------
# Collecte
# ---------------------------------------------------------------------------------------------------------
def record_unknown(db: Session, *, tokens: list[str], lang: str, session_hash: str, question: str,
                   llm_suggestions: list[dict] | None = None) -> list[LearningCandidate]:
    """Enregistre les termes non reconnus d'une question mal comprise.

    `question` est déjà anonymisée : on ne garde que les mots qui y figurent encore (un nom ou un numéro masqué
    disparaît donc), hors mots outils, nombres et termes ressemblant à un fait.
    """
    allowed = set(normalize(question).split())
    suggestions = {normalize(str(s.get("mot", ""))): s.get("concept") for s in (llm_suggestions or [])}
    out: list[LearningCandidate] = []
    for token in tokens:
        if len(out) >= MAX_TOKENS_PER_QUESTION:
            break
        norm = normalize(token)
        if (len(norm) < 3 or norm in COMMON_WORDS or norm not in allowed or _FACT.search(norm)
                or norm in _PII_CONTEXT or norm.split("'")[-1] in _PII_CONTEXT or "[" in norm
                or pii.contains_pii(token)):
            continue
        cand = db.execute(select(LearningCandidate).where(
            LearningCandidate.terme_norm == norm[:80], LearningCandidate.langue == lang,
            LearningCandidate.statut == "candidat")).scalar_one_or_none()
        if cand is None:
            cand = LearningCandidate(terme=norm[:80], terme_norm=norm[:80], langue=lang, origine="visiteurs",
                                     sessions_json="[]", exemples_json="[]")
            db.add(cand)
        sessions = set(json.loads(cand.sessions_json or "[]"))
        sessions.add(session_hash)
        cand.sessions_json = json.dumps(sorted(sessions))
        examples = json.loads(cand.exemples_json or "[]")
        if question not in examples and len(examples) < MAX_EXAMPLES:
            examples.append(question[:300])
        cand.exemples_json = json.dumps(examples, ensure_ascii=False)
        suggested = suggestions.get(norm)
        if cand.concept is None and valid_concept(suggested):
            cand.concept = suggested  # simple suggestion : la publication reste soumise à tous les contrôles
            cand.origine = "suggestion_llm"
        out.append(cand)
    db.flush()
    return out


def propose(db: Session, candidate_id: int, concept: str, actor: str, role: str,
            source_ref: str | None = None) -> LearningCandidate:
    """Un agent AFI rattache un candidat à un concept (et éventuellement à une source qui l'atteste)."""
    cand = db.get(LearningCandidate, candidate_id)
    if cand is None:
        raise LookupError("Candidat introuvable")
    if cand.statut != "candidat":
        raise ValueError(f"Candidat déjà traité ({cand.statut})")
    if not valid_concept(concept):
        raise ValueError(f"Concept invalide : {concept}")
    cand.concept = concept
    cand.origine = "agent_afi"
    if source_ref:
        cand.source_ref = source_ref[:300]
    audit.append(db, actor=actor, role=role, module="dalila", action="apprentissage.proposition",
                 object_type="candidat", object_id=cand.id,
                 details={"terme": cand.terme, "concept": concept, "source_ref": source_ref})
    return cand


# ---------------------------------------------------------------------------------------------------------
# Contrôles
# ---------------------------------------------------------------------------------------------------------
@lru_cache(maxsize=1)
def regression_cases() -> list[dict[str, Any]]:
    raw = yaml.safe_load((DATA_DIR / "nlu_regression.yaml").read_text(encoding="utf-8")) or {}
    return list(raw.get("cases", []))


def regression_score(db: Session, extra: list[tuple[str, str, str]] | None = None) -> float:
    zones = [(z.id, z.nom, z.nom_ar) for z in db.execute(select(Zone)).scalars()]
    index = build_index(zones, learned_labels(db) + list(extra or []))
    cases = regression_cases()
    ok = 0
    for case in cases:
        p = parse(case["text"], case["lang"], index)
        good = bool(p.intents) and p.intents[0] == case["expected"]
        if good and case.get("gov"):
            good = case["gov"] in p.gouvernorats
        if good and case.get("secteur"):
            good = case["secteur"] in p.secteurs
        if good and case.get("service"):
            good = p.service == case["service"]
        ok += int(good)
    return ok / max(1, len(cases))


def _supported_by_source(db: Session, cand: LearningCandidate) -> tuple[bool, str]:
    if cand.source_ref and cand.origine == "agent_afi":
        return True, f"référence fournie par un agent AFI : {cand.source_ref}"
    term = cand.terme_norm
    pattern = re.compile(rf"(^|\W){re.escape(term)}($|\W)")
    for src in db.execute(select(ChatbotSource).where(ChatbotSource.contenu.is_not(None))).scalars():
        if pattern.search(normalize(src.contenu or "")):
            return True, f"présent dans la source configurée {src.url}"
    for act in db.execute(select(Activite)).scalars():
        if pattern.search(normalize(act.libelle_fr)):
            return True, f"présent dans les données AFI (activité « {act.libelle_fr} »)"
    for zone in db.execute(select(Zone)).scalars():
        if pattern.search(normalize(f"{zone.nom} {zone.description or ''}")):
            return True, f"présent dans les données AFI (zone « {zone.nom} »)"
    return False, "aucune source configurée ni donnée AFI n'atteste ce terme"


def _existing_concepts(db: Session, term: str) -> set[str]:
    """Concepts auxquels le terme est DÉJÀ rattaché (lexiques + ajouts publiés)."""
    index = build_index([], learned_labels(db))
    return {f"{k}:{key}" for k, key in index.entries.get(normalize(term), []) if k in CONCEPT_KINDS}


def run_controls(db: Session, cand: LearningCandidate) -> dict[str, Any]:
    settings = get_settings()
    sessions = json.loads(cand.sessions_json or "[]")
    checks: dict[str, dict[str, Any]] = {}
    checks["concept_valide"] = {"ok": valid_concept(cand.concept), "detail": cand.concept or "aucun concept proposé"}
    checks["conversations_distinctes"] = {
        "ok": len(sessions) >= settings.learning_min_sessions,
        "detail": f"{len(sessions)} / {settings.learning_min_sessions} conversations distinctes"}
    ok_src, detail_src = _supported_by_source(db, cand)
    checks["appui_source"] = {"ok": ok_src, "detail": detail_src}
    checks["aucune_donnee_personnelle"] = {"ok": not pii.contains_pii(cand.terme),
                                           "detail": "terme anonymisé, aucune donnée personnelle détectée"}
    is_fact = bool(_FACT.search(cand.terme_norm)) or len(cand.terme_norm) > 40
    checks["pas_un_fait"] = {"ok": not is_fact,
                             "detail": "un prix, une disponibilité ou une règle ne s'apprend jamais d'un visiteur"
                             if is_fact else "simple formulation"}
    existing = _existing_concepts(db, cand.terme) - {cand.concept or ""}
    checks["sans_conflit"] = {"ok": not existing,
                              "detail": f"déjà rattaché à {sorted(existing)}" if existing else "aucun conflit"}
    if all(c["ok"] for c in checks.values()):
        base = regression_score(db)
        after = regression_score(db, [(cand.concept or "", cand.terme, cand.langue)])
        checks["non_regression"] = {"ok": after >= base, "detail": f"jeu de test : {base:.0%} → {after:.0%}"}
    else:
        checks["non_regression"] = {"ok": False, "detail": "non évalué (un contrôle préalable est en échec)"}
    result = {"publiable": all(c["ok"] for c in checks.values()), "controles": checks, "date": _now().isoformat()}
    cand.controles_json = json.dumps(result, ensure_ascii=False)
    return result


# Contrôles dont l'échec laisse le candidat en attente (il peut encore les satisfaire plus tard)
_WAITABLE = {"conversations_distinctes", "appui_source", "concept_valide", "non_regression"}


def decide(db: Session, cand: LearningCandidate, actor: str, role: str) -> dict[str, Any]:
    """Applique les contrôles puis publie, laisse en attente ou rejette ; chaque décision est journalisée."""
    if cand.statut != "candidat":
        raise ValueError(f"Candidat déjà traité ({cand.statut})")
    result = run_controls(db, cand)
    failed = [k for k, c in result["controles"].items() if not c["ok"]]
    if result["publiable"]:
        version = current_version(db) + 1
        db.add(OntologyLabel(concept=cand.concept, libelle=cand.terme, langue=cand.langue, origine=cand.origine,
                             candidat_id=cand.id, version=version, actif=True))
        cand.statut, cand.version_onto, cand.decide_le = "publie", version, _now()
        action = "apprentissage.publication"
    elif set(failed) <= _WAITABLE:
        action = "apprentissage.attente"
    else:
        cand.statut, cand.decide_le = "rejete", _now()
        action = "apprentissage.rejet"
    audit.append(db, actor=actor, role=role, module="dalila", action=action, object_type="candidat",
                 object_id=cand.id, details={"terme": cand.terme, "concept": cand.concept, "langue": cand.langue,
                                             "controles_en_echec": failed, "version_ontologie": cand.version_onto})
    db.flush()
    _invalidate()
    return {"statut": cand.statut, "action": action, **result}


def reject(db: Session, candidate_id: int, actor: str, role: str, motif: str) -> LearningCandidate:
    cand = db.get(LearningCandidate, candidate_id)
    if cand is None or cand.statut != "candidat":
        raise LookupError("Candidat introuvable ou déjà traité")
    cand.statut, cand.decide_le = "rejete", _now()
    audit.append(db, actor=actor, role=role, module="dalila", action="apprentissage.rejet_manuel",
                 object_type="candidat", object_id=cand.id, details={"terme": cand.terme, "motif": motif[:300]})
    return cand


def process_pending(db: Session, actor: str = "systeme", role: str = "systeme") -> list[dict[str, Any]]:
    """Traitement automatique (planifiable) des candidats déjà rattachés à un concept."""
    pending = db.execute(select(LearningCandidate).where(LearningCandidate.statut == "candidat",
                                                         LearningCandidate.concept.is_not(None))).scalars().all()
    return [{"id": c.id, "terme": c.terme, **decide(db, c, actor, role)} for c in pending]


def rollback(db: Session, candidate_id: int, actor: str, role: str, motif: str) -> dict[str, Any]:
    """Annule un ajout publié : le libellé est désactivé dans une nouvelle version de l'ontologie."""
    cand = db.get(LearningCandidate, candidate_id)
    if cand is None or cand.statut != "publie":
        raise LookupError("Aucun ajout publié pour ce candidat")
    version = current_version(db) + 1
    for label in db.execute(select(OntologyLabel).where(OntologyLabel.candidat_id == cand.id,
                                                        OntologyLabel.actif.is_(True))).scalars():
        label.actif = False
        label.version = version
    cand.statut, cand.decide_le = "annule", _now()
    audit.append(db, actor=actor, role=role, module="dalila", action="apprentissage.annulation",
                 object_type="candidat", object_id=cand.id,
                 details={"terme": cand.terme, "concept": cand.concept, "motif": motif[:300],
                          "version_ontologie": version})
    db.flush()
    _invalidate()
    return {"statut": "annule", "version_ontologie": version}


def to_dict(cand: LearningCandidate) -> dict[str, Any]:
    return {
        "id": cand.id, "terme": cand.terme, "langue": cand.langue, "concept": cand.concept,
        "concept_libelle": concept_label(cand.concept), "origine": cand.origine,
        "conversations": len(json.loads(cand.sessions_json or "[]")),
        "exemples": json.loads(cand.exemples_json or "[]"), "statut": cand.statut,
        "controles": json.loads(cand.controles_json or "{}"), "source_ref": cand.source_ref,
        "version_ontologie": cand.version_onto,
        "cree_le": cand.cree_le.isoformat() if cand.cree_le else None,
        "decide_le": cand.decide_le.isoformat() if cand.decide_le else None,
    }


def _invalidate() -> None:
    from .agent import invalidate_index  # import tardif : agent importe ce module
    invalidate_index()
