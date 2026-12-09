"""Moteur déterministe des seuils de la procédure simplifiée (cadrage §4.5).

Règles appliquées :
- la nature (catégorie) doit être DÉCLARÉE explicitement : aucune éligibilité n'est conclue sur le seul intitulé ;
- la comparaison se fait sur le montant TTC (calculé depuis HT + taux de TVA s'il n'est pas fourni) ;
- les bornes incluses/exclues sont des paramètres explicites, signalés « à confirmer » ;
- le résultat est une aide : « Décision = humain habilité ».
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from .rules import source_citation

MILLIME = Decimal("0.001")
DECISION = "Aide à la décision — Décision = humain habilité."


class ThresholdError(ValueError):
    pass


def _dec(value: Any, name: str) -> Decimal:
    try:
        d = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ThresholdError(f"Valeur numérique invalide pour {name} : {value!r}") from exc
    if d < 0:
        raise ThresholdError(f"{name} ne peut pas être négatif.")
    return d


def compute_ttc(montant_ht: Any = None, taux_tva: Any = None, montant_ttc: Any = None) -> tuple[Decimal, list[str]]:
    """Renvoie (TTC arrondi au millime, trace)."""
    trace: list[str] = []
    if montant_ttc is not None:
        ttc = _dec(montant_ttc, "montant_ttc").quantize(MILLIME, rounding=ROUND_HALF_UP)
        trace.append(f"Montant TTC déclaré : {fmt_dt(ttc)}.")
        if montant_ht is not None and taux_tva is not None:
            calc = (_dec(montant_ht, "montant_ht") * (1 + _dec(taux_tva, "taux_tva") / 100)).quantize(
                MILLIME, rounding=ROUND_HALF_UP)
            if calc != ttc:
                trace.append(f"Attention : HT × (1 + TVA) = {fmt_dt(calc)} ≠ TTC déclaré ({fmt_dt(ttc)}).")
        return ttc, trace
    if montant_ht is None:
        raise ThresholdError("Montant requis : fournir montant_ttc, ou montant_ht et taux_tva.")
    if taux_tva is None:
        raise ThresholdError("Taux de TVA requis pour calculer le TTC (aucun taux n'est supposé).")
    ht = _dec(montant_ht, "montant_ht")
    tva = _dec(taux_tva, "taux_tva")
    ttc = (ht * (1 + tva / 100)).quantize(MILLIME, rounding=ROUND_HALF_UP)
    trace.append(f"TTC = HT {fmt_dt(ht)} × (1 + {tva} %) = {fmt_dt(ttc)}.")
    return ttc, trace


def fmt_dt(value: Decimal | float | int) -> str:
    d = Decimal(str(value)).quantize(MILLIME, rounding=ROUND_HALF_UP)
    entier, _, dec = f"{d:.3f}".partition(".")
    signe = "-" if entier.startswith("-") else ""
    entier = entier.lstrip("-")
    groupes = []
    while entier:
        groupes.insert(0, entier[-3:])
        entier = entier[:-3]
    txt = signe + " ".join(groupes)
    return f"{txt},{dec} DT" if dec != "000" else f"{txt} DT"


def list_categories(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    return [{"code": c["code"], "libelle": c["libelle"], "min_ttc": c["min_ttc"], "max_ttc": c["max_ttc"],
             "borne_min_incluse": c["borne_min_incluse"], "borne_max_incluse": c["borne_max_incluse"]}
            for c in cfg.get("categories", [])]


def check_simplified(cfg: dict[str, Any], *, categorie: str | None, montant_ht: Any = None, taux_tva: Any = None,
                     montant_ttc: Any = None, intitule: str | None = None) -> dict[str, Any]:
    statut = cfg.get("statut_validation", "a_valider")
    citation = source_citation(cfg.get("source"))
    warnings: list[str] = []
    if statut != "valide":
        warnings.append("Seuils non validés juridiquement : fourchettes indicatives du cadrage, à vérifier sur la "
                        "version consolidée applicable.")
    if intitule:
        warnings.append("L'intitulé n'a pas été utilisé pour déterminer la nature du marché.")

    if not categorie:
        return {
            "statut": "categorie_requise",
            "message": "Nature non déclarée : aucune éligibilité n'est conclue sur le seul intitulé. "
                       "Indiquez la catégorie du marché.",
            "categories": list_categories(cfg),
            "avertissements": warnings,
            "source": citation,
            "statut_validation": statut,
            "decision": DECISION,
        }
    cat = next((c for c in cfg.get("categories", []) if c["code"] == categorie), None)
    if cat is None:
        raise ThresholdError(f"Catégorie inconnue : {categorie}")

    ttc, trace = compute_ttc(montant_ht, taux_tva, montant_ttc)
    lo, hi = Decimal(str(cat["min_ttc"])), Decimal(str(cat["max_ttc"]))
    min_inc, max_inc = bool(cat["borne_min_incluse"]), bool(cat["borne_max_incluse"])
    trace.append(f"Catégorie déclarée : {cat['libelle']} — fourchette {fmt_dt(lo)} "
                 f"({'incluse' if min_inc else 'exclue'}) à {fmt_dt(hi)} ({'incluse' if max_inc else 'exclue'}).")

    if ttc < lo or (ttc == lo and not min_inc):
        position, eligible = "en_deca", False
        conclusion = ("En deçà du seuil inférieur de la procédure simplifiée : régime applicable à déterminer "
                      "(non configuré dans le référentiel).")
    elif ttc > hi or (ttc == hi and not max_inc):
        position, eligible = "au_dela", False
        conclusion = ("Au-delà du plafond de la procédure simplifiée : procédure de droit commun à déterminer "
                      "(appel d'offres) — à confirmer.")
    else:
        position, eligible = "dans_la_fourchette", True
        conclusion = ("Dans la fourchette de la procédure simplifiée, sous réserve de la vérification des exceptions, "
                      "secteurs et de la validation des seuils.")
    trace.append(conclusion)
    if cat.get("bornes_a_confirmer", True) and (abs(ttc - lo) < 1 or abs(ttc - hi) < 1):
        warnings.append("Montant égal ou très proche d'une borne : l'inclusion des bornes est paramétrée et doit être "
                        "confirmée par l'administrateur juridique.")

    commissions = cfg.get("commissions", {})
    commission = commissions.get("simplifiee") if eligible else commissions.get("autres")
    regles = [
        {**r, "statut_validation": statut, "source": citation}
        for r in cfg.get("regles_obligatoires", [])
    ] if eligible else []

    return {
        "statut": "evalue",
        "categorie": {"code": cat["code"], "libelle": cat["libelle"]},
        "montant_ttc": float(ttc),
        "montant_ttc_affiche": fmt_dt(ttc),
        "position": position,
        "eligible_procedure_simplifiee": eligible,
        "conclusion": conclusion,
        "commission_competente": commission,
        "regles_obligatoires": regles,
        "trace": trace,
        "avertissements": warnings,
        "source": citation,
        "statut_validation": statut,
        "decision": DECISION,
    }
