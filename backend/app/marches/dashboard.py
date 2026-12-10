"""Tableau de bord de la Direction Générale : indicateurs vérifiables.

Chaque indicateur renvoie sa `base_calcul` (formule + données sources) pour être recontrôlable. Les seuils
d'alerte utilisés sont des paramètres INDICATIFS (rules/parametres_indicatifs.yaml), pas des règles juridiques.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from .holidays import HolidayCalendar
from .models import PHASE_LIBELLES, PHASES, Marche, ProjetDocument
from .plan import synthese as plan_synthese
from .suivi import avenants_summary, contract_status, market_deadlines

ALERT_ORDER = {"escalade": 0, "depassement": 1, "echeance": 2, "rappel": 3, "dans_les_delais": 4, "suspendu": 5}


def build_dashboard(marches: list[Marche], projets: list[ProjetDocument], rules: dict[str, dict[str, Any]],
                    cal: HolidayCalendar, params: dict[str, Any], today: date,
                    regle_penalite: dict[str, Any] | None = None,
                    plan_etats: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    p = params.get("dg", {})
    retard_critique = int(p.get("retard_critique_jours", 30))
    avenant_alerte = float(p.get("avenant_cumul_alerte_pct", 20))
    taux_paiement_alerte = float(p.get("taux_paiement_alerte_pct", 50))
    horizon = int(p.get("echeance_proche_jours", 7))
    seuil_plan = int(p.get("plan_glissement_alerte_jours", 30))

    par_phase = {ph: [] for ph in PHASES}
    for m in marches:
        par_phase.setdefault(m.phase, []).append(m.reference)

    est = sum(m.estimation_ttc or 0 for m in marches)
    attr = sum(m.montant_attribue_ttc or 0 for m in marches)
    eng = sum(m.montant_engage or 0 for m in marches)
    paye = sum(m.montant_paye or 0 for m in marches)
    taux = round(paye / eng * 100, 2) if eng else None

    retards, echeances, risques = [], [], []
    for m in marches:
        cs = contract_status(m, rules, cal, today, regle_penalite)
        if cs and cs["retard_jours"] > 0:
            retards.append({
                "reference": m.reference, "objet": m.objet, "echeance_contractuelle": cs["echeance_contractuelle"],
                "retard_jours": cs["retard_jours"], "penalites_estimees": cs["penalites"],
                "base_calcul": {"regle": "D-CONTRAT-EXECUTION", "trace": cs["calcul"]["trace"],
                                "empreinte": cs["calcul"]["empreinte"]},
            })
            niveau = "eleve" if cs["retard_jours"] > retard_critique else "moyen"
            risques.append({"reference": m.reference, "type": "retard_execution", "niveau": niveau,
                            "description": f"Retard d'exécution de {cs['retard_jours']} jour(s).",
                            "base_calcul": f"retard {cs['retard_jours']} j vs seuil indicatif {retard_critique} j"})
        for d in market_deadlines(m, rules, cal, today):
            al = d["alerte"]
            if al["niveau"] in ("rappel", "echeance", "depassement", "escalade") or (
                    al["jours_restants"] is not None and 0 <= al["jours_restants"] <= horizon):
                echeances.append({
                    "reference": m.reference, "regle_id": d["regle"]["id"], "libelle": d["regle"]["libelle"],
                    "categorie": d["categorie"], "contexte": d.get("contexte"), "echeance": d["echeance"],
                    "alerte": al, "definitif": d["definitif"], "statut_validation": d["regle"]["statut_validation"],
                    "avertissements": d["avertissements"], "empreinte": d["empreinte"],
                })
            if al["niveau"] in ("depassement", "escalade") and d["regle"]["id"] != "D-CONTRAT-EXECUTION":
                risques.append({"reference": m.reference, "type": "echeance_depassee",
                                "niveau": "eleve" if al["niveau"] == "escalade" else "moyen",
                                "description": f"{d['regle']['libelle']} : échéance du "
                                               f"{date.fromisoformat(d['echeance']):%d/%m/%Y} dépassée.",
                                "base_calcul": f"règle {d['regle']['id']} — empreinte {d['empreinte'][:12]}…"})
        av = avenants_summary(m)
        if av["cumul_pct_montant_initial"] is not None and av["cumul_pct_montant_initial"] >= avenant_alerte:
            risques.append({"reference": m.reference, "type": "avenants", "niveau": "moyen",
                            "description": f"Cumul des avenants : {av['cumul_pct_montant_initial']} % du montant initial.",
                            "base_calcul": av["base_calcul"] + f" ; seuil indicatif {avenant_alerte} %"})
        if m.phase == "execution_cloture" and m.montant_engage:
            tp = m.montant_paye / m.montant_engage * 100
            if tp < taux_paiement_alerte and not any(e.type == "reception_definitive" for e in m.evenements):
                risques.append({"reference": m.reference, "type": "paiements", "niveau": "faible",
                                "description": f"Taux de paiement {tp:.1f} % des engagements.",
                                "base_calcul": f"payé {m.montant_paye:,.3f} / engagé {m.montant_engage:,.3f} ; "
                                               f"seuil indicatif {taux_paiement_alerte} %".replace(",", " ")})
    plan = plan_synthese(plan_etats, today, seuil_plan) if plan_etats else None
    if plan:
        for g in plan["glissements"]:
            if g["alerte"]:
                risques.append({
                    "reference": g["marche"] or f"Plan {plan['annee']} n° {g['numero']}", "type": "glissement_plan",
                    "niveau": "eleve" if g["glissement_jours"] > 3 * seuil_plan else "moyen",
                    "description": f"Plan prévisionnel n° {g['numero']} : glissement de {g['glissement_jours']} j.",
                    "base_calcul": g["base_calcul"] + f" Seuil indicatif {seuil_plan} j."})
    echeances.sort(key=lambda e: (ALERT_ORDER.get(e["alerte"]["niveau"] or "", 9), e["echeance"] or "9999"))
    risques.sort(key=lambda r: {"eleve": 0, "moyen": 1, "faible": 2}.get(r["niveau"], 3))

    by_id = {m.id: m for m in marches}
    decisions = []
    for pj in projets:
        if pj.statut.startswith("projet") and (pj.marche_id is None or pj.marche_id in by_id):
            decisions.append({"type": "validation_projet", "projet_id": pj.id, "titre": pj.titre,
                              "reference": by_id[pj.marche_id].reference if pj.marche_id else None,
                              "organe_habilite": pj.organe_habilite})
    for m in marches:
        if m.phase == "controle":
            decisions.append({"type": "avis_commission_controle", "reference": m.reference, "objet": m.objet,
                              "organe_habilite": m.commission or "Commission de contrôle compétente"})
        if m.phase == "signature":
            decisions.append({"type": "approbation_signature", "reference": m.reference, "objet": m.objet,
                              "organe_habilite": "Organe compétent / signataire habilité",
                              "statut_approbation": m.statut_approbation})

    return {
        "date_reference": today.isoformat(),
        "portefeuille": {
            "nombre_marches": len(marches),
            "par_phase": [{"phase": ph, "libelle": PHASE_LIBELLES.get(ph, ph), "nombre": len(refs), "references": refs}
                          for ph, refs in par_phase.items()],
            "base_calcul": "Comptage des marchés visibles dans votre périmètre (RBAC), par phase enregistrée.",
        },
        "montants": {
            "estimation_ttc": round(est, 3), "attribue_ttc": round(attr, 3),
            "engage": round(eng, 3), "paye": round(paye, 3), "taux_paiement_pct": taux,
            "base_calcul": "Σ des champs estimation_ttc, montant_attribue_ttc, montant_engage, montant_paye ; "
                           "taux = payé / engagé × 100.",
            "detail": [{"reference": m.reference, "estimation_ttc": m.estimation_ttc,
                        "attribue_ttc": m.montant_attribue_ttc, "engage": m.montant_engage, "paye": m.montant_paye}
                       for m in marches],
        },
        "retards": retards,
        "plan_previsionnel": plan,
        "echeances": echeances,
        "risques": risques,
        "decisions_attendues": decisions,
        "parametres_indicatifs": {**p, "statut": params.get("statut_validation"), "source": params.get("source")},
        "avertissement": "Indicateurs d'aide à la décision ; seuils d'alerte indicatifs ; Décision = humain habilité.",
    }
