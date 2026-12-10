"""Chargement du référentiel de règles (YAML) et application des validations juridiques enregistrées en base.

Le YAML est la valeur de référence livrée ; les validations de l'administrateur juridique (statut, article,
lien, version, note AFI) sont stockées en base (`marches_regles_validations`) et superposées au chargement.
Aucune règle n'est modifiée par le modèle génératif.
"""
from __future__ import annotations

import copy
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from .holidays import HolidayCalendar

RULES_DIR = Path(__file__).resolve().parent / "rules"

STATUTS_VALIDATION = ("valide", "a_valider", "inactif")
CATEGORIES = ("reglementaire", "contractuel", "interne", "indicatif")


@lru_cache(maxsize=8)
def _load(name: str) -> dict[str, Any]:
    return yaml.safe_load((RULES_DIR / name).read_text(encoding="utf-8")) or {}


def delay_rules_base() -> dict[str, dict[str, Any]]:
    data = _load("delais.yaml")
    return {r["id"]: r for r in data.get("regles", [])}


def thresholds_config() -> dict[str, Any]:
    return _load("seuils.yaml")


def indicative_params() -> dict[str, Any]:
    return _load("parametres_indicatifs.yaml")


def penalty_rule_base() -> dict[str, Any]:
    return _load("penalites.yaml").get("regle", {})


@lru_cache(maxsize=1)
def calendar() -> HolidayCalendar:
    return HolidayCalendar(_load("jours_feries.yaml"))


def referential_versions() -> dict[str, Any]:
    return {
        "delais": _load("delais.yaml").get("version_referentiel"),
        "seuils": _load("seuils.yaml").get("version_referentiel"),
        "jours_feries": _load("jours_feries.yaml").get("version_referentiel"),
        "parametres_indicatifs": _load("parametres_indicatifs.yaml").get("version_referentiel"),
        "penalites": _load("penalites.yaml").get("version_referentiel"),
    }


def effective_delay_rules(db: Session | None) -> dict[str, dict[str, Any]]:
    """Règles de délai avec la dernière validation juridique enregistrée superposée."""
    rules = copy.deepcopy(delay_rules_base())
    if db is None:
        return rules
    from .models import RegleValidation

    rows = db.execute(select(RegleValidation).order_by(RegleValidation.id)).scalars().all()
    for row in rows:  # la plus récente l'emporte (ordre croissant)
        rule = rules.get(row.regle_id)
        if rule is None:
            continue
        _apply_overlay(rule, row)
    return rules


def effective_thresholds(db: Session | None) -> dict[str, Any]:
    cfg = copy.deepcopy(thresholds_config())
    if db is None:
        return cfg
    from .models import RegleValidation

    rows = db.execute(
        select(RegleValidation).where(RegleValidation.regle_id == "SEUILS-SIMPLIFIEE").order_by(RegleValidation.id)
    ).scalars().all()
    for row in rows:
        _apply_overlay(cfg, row)
    return cfg


def effective_penalty_rule(db: Session | None) -> dict[str, Any]:
    """Règle de pénalités de retard (note AFI) avec la dernière validation juridique superposée."""
    rule = copy.deepcopy(penalty_rule_base())
    if db is None:
        return rule
    from .models import RegleValidation

    rows = db.execute(
        select(RegleValidation).where(RegleValidation.regle_id == rule.get("id", "P-RETARD"))
        .order_by(RegleValidation.id)
    ).scalars().all()
    for row in rows:
        _apply_overlay(rule, row)
    return rule


def _apply_overlay(rule: dict[str, Any], row: Any) -> None:
    rule["statut_validation"] = row.statut
    rule["validated_by"] = row.par
    rule["validated_at"] = row.le.isoformat() if row.le else None
    source = rule.setdefault("source", {})
    if row.article:
        source["article"] = row.article
    if row.lien:
        source["lien"] = row.lien
    if row.version_texte:
        source["version"] = row.version_texte
    if row.note_afi_ref:
        rule["note_afi_ref"] = row.note_afi_ref
    if row.commentaire:
        rule["commentaire_validation"] = row.commentaire
    rule["version_regle"] = row.version_regle


def source_citation(source: dict[str, Any] | None) -> dict[str, Any]:
    """Citation normalisée : article, version, lien — ou marqueur explicite « à confirmer »."""
    source = source or {}
    return {
        "texte": source.get("texte") or "Source à préciser",
        "article": source.get("article") or "article à confirmer — règle non validée",
        "version": source.get("version") or "version à confirmer",
        "lien": source.get("lien") or "lien non disponible",
        "date_effet": source.get("date_effet"),
    }


def rule_summary(rule: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": rule["id"],
        "libelle": rule.get("libelle"),
        "phase": rule.get("phase"),
        "categorie": rule.get("categorie"),
        "duree": rule.get("duree"),
        "unite": rule.get("unite"),
        "type_jours": rule.get("type_jours"),
        "sens": rule.get("sens", "apres"),
        "fait_generateur": rule.get("fait_generateur"),
        "piece_justificative": rule.get("piece_justificative"),
        "responsable": rule.get("responsable"),
        "statut_validation": rule.get("statut_validation"),
        "validated_by": rule.get("validated_by"),
        "validated_at": rule.get("validated_at"),
        "note_afi_ref": rule.get("note_afi_ref"),
        "origine_valeur": rule.get("origine_valeur"),
        "commentaire": rule.get("commentaire"),
        "variantes": rule.get("variantes"),
        "source": source_citation(rule.get("source")),
    }
