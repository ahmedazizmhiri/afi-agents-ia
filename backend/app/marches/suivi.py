"""Suivi d'exécution : échéances applicables à un marché, délai contractuel, pénalités et avenants.

Tout est dérivé des faits enregistrés (événements datés + pièces) par le moteur déterministe de délais.
"""
from __future__ import annotations

from datetime import date
from typing import Any

from .deadlines import DeadlineInput, Interruption, Piece, Prorogation, Suspension, compute_deadline
from .holidays import HolidayCalendar
from .models import PHASES, Marche, MarcheEvenement


def _piece(ev: MarcheEvenement) -> Piece:
    return Piece(reference=ev.piece_reference or "pièce non référencée",
                 date=ev.piece_date or ev.date, validee=bool(ev.piece_validee and ev.piece_reference))


def _events(m: Marche, *types: str) -> list[MarcheEvenement]:
    return sorted((e for e in m.evenements if e.type in types), key=lambda e: (e.date, e.id))


def _last(m: Marche, t: str) -> MarcheEvenement | None:
    evs = _events(m, t)
    return evs[-1] if evs else None


def _after(m: Marche, t: str, ref: date) -> bool:
    return any(e.date >= ref for e in _events(m, t))


def contract_input(m: Marche, today: date | None) -> DeadlineInput | None:
    os_ev = _last(m, "os_commencement")
    if os_ev is None or not m.delai_execution_jours:
        return None
    susp = [Suspension(debut=e.date, reprise=e.date_fin, piece=_piece(e)) for e in _events(m, "suspension")]
    pror = [Prorogation(jours=int(e.jours or 0), piece=_piece(e)) for e in _events(m, "prorogation") if e.jours]
    inter = [Interruption(date=e.date, piece=_piece(e)) for e in _events(m, "interruption")]
    return DeadlineInput(fait_generateur=os_ev.date, duree=m.delai_execution_jours, suspensions=susp,
                         prorogations=pror, interruptions=inter, today=today)


def market_deadlines(m: Marche, rules: dict[str, dict[str, Any]], cal: HolidayCalendar,
                     today: date | None) -> list[dict[str, Any]]:
    """Calcule les échéances pertinentes pour un marché selon sa phase et ses événements."""
    out: list[dict[str, Any]] = []

    def run(rule_id: str, data: DeadlineInput, contexte: str) -> None:
        rule = rules.get(rule_id)
        if rule is None:
            return
        res = compute_deadline(rule, data, cal)
        res["contexte"] = contexte
        out.append(res)

    phase_idx = PHASES.index(m.phase) if m.phase in PHASES else 0

    if m.procedure == "simplifiee" and m.date_ouverture and phase_idx <= PHASES.index("reception_pv"):
        run("D-SIMPL-CONVOC", DeadlineInput(fait_generateur=m.date_ouverture, today=today),
            "Convocation de la commission d'achats spécifique avant l'ouverture")

    ouv = _last(m, "ouverture_plis")
    if ouv and m.phase == "evaluation":
        run("D-INT-RAPPORT-EVAL", DeadlineInput(fait_generateur=ouv.date, today=today),
            "Rapport d'évaluation (délai interne — inactif sans note AFI validée)")

    dc = _last(m, "dossier_complet_commission")
    if dc and not _after(m, "avis_commission", dc.date):
        run("D-CCM-AVIS", DeadlineInput(fait_generateur=dc.date, today=today),
            "Avis de la commission de contrôle attendu")

    ci = contract_input(m, today)
    if ci and not _last(m, "reception_provisoire"):
        run("D-CONTRAT-EXECUTION", ci, "Fin du délai contractuel d'exécution")

    st = _last(m, "situation_travaux")
    if st and not _after(m, "decompte", st.date):
        run("D-DECOMPTE-TRAVAUX", DeadlineInput(fait_generateur=st.date, today=today),
            "Constatation du décompte provisoire")

    lv = _last(m, "livraison")
    if lv and not _after(m, "decompte", lv.date):
        run("D-CONSTAT-FS", DeadlineInput(fait_generateur=lv.date, today=today),
            "Constatation des prestations livrées")

    dp = _last(m, "demande_paiement")
    if dp and not _after(m, "ordre_paiement", dp.date):
        run("D-NOTIF-MOTIFS", DeadlineInput(fait_generateur=dp.date, today=today),
            "Notification éventuelle des motifs empêchant le paiement")

    op = _last(m, "ordre_paiement")
    if op and not _after(m, "paiement", op.date):
        run("D-PAIEMENT", DeadlineInput(fait_generateur=op.date, today=today), "Paiement après ordre de paiement")

    rd = _last(m, "reception_definitive")
    if rd and not _after(m, "soumission_reglement_definitif", rd.date):
        run("D-REGLEMENT-DEF", DeadlineInput(fait_generateur=rd.date, today=today),
            "Soumission du règlement définitif")

    return out


def contract_status(m: Marche, rules: dict[str, dict[str, Any]], cal: HolidayCalendar,
                    today: date) -> dict[str, Any] | None:
    ci = contract_input(m, today)
    if ci is None:
        return None
    res = compute_deadline(rules["D-CONTRAT-EXECUTION"], ci, cal)
    rp = _last(m, "reception_provisoire")
    fin = date.fromisoformat(res["echeance"]) if res["echeance"] else None
    ref_day = rp.date if rp else today
    retard = max(0, (ref_day - fin).days) if fin else 0
    return {
        "echeance_contractuelle": res["echeance"],
        "reception_provisoire": rp.date.isoformat() if rp else None,
        "retard_jours": retard,
        "calcul": res,
        "penalites": penalty_estimate(m, retard),
    }


def penalty_estimate(m: Marche, retard_jours: int) -> dict[str, Any]:
    """Estimation indicative des pénalités de retard selon la clause contractuelle enregistrée (jamais appliquée)."""
    base = m.montant_attribue_ttc
    if not retard_jours:
        return {"montant": 0.0, "base_calcul": "Aucun retard constaté.", "applicable": False}
    if base is None or m.penalite_pour_mille_jour is None:
        return {"montant": None, "applicable": False,
                "base_calcul": "Clause de pénalité ou montant du marché non renseigné : estimation impossible."}
    brut = base * m.penalite_pour_mille_jour / 1000 * retard_jours
    plafond = base * (m.penalite_plafond_pct or 100) / 100
    montant = round(min(brut, plafond), 3)
    return {
        "montant": montant,
        "applicable": False,
        "base_calcul": (f"{retard_jours} j × {m.penalite_pour_mille_jour} ‰ × {base:,.3f} DT = {brut:,.3f} DT ; "
                        f"plafond {m.penalite_plafond_pct} % = {plafond:,.3f} DT → {montant:,.3f} DT").replace(",", " "),
        "source": "Clause de pénalités du marché (CCAP) — catégorie contractuelle",
        "avertissement": "Estimation d'aide à la décision : l'application des pénalités relève de l'organe habilité.",
    }


def avenants_summary(m: Marche) -> dict[str, Any]:
    avs = _events(m, "avenant")
    cumul = sum(e.montant or 0 for e in avs)
    base = m.montant_attribue_ttc or 0
    pct = round(cumul / base * 100, 2) if base else None
    return {
        "nombre": len(avs),
        "cumul_ttc": round(cumul, 3),
        "cumul_pct_montant_initial": pct,
        "base_calcul": f"Σ avenants {cumul:,.3f} DT / montant attribué {base:,.3f} DT".replace(",", " "),
        "liste": [{"date": e.date.isoformat(), "montant": e.montant, "piece": e.piece_reference,
                   "commentaire": e.commentaire} for e in avs],
    }


def event_dict(e: MarcheEvenement) -> dict[str, Any]:
    return {
        "id": e.id, "type": e.type, "date": e.date.isoformat(),
        "date_fin": e.date_fin.isoformat() if e.date_fin else None, "jours": e.jours, "montant": e.montant,
        "piece_reference": e.piece_reference, "piece_date": e.piece_date.isoformat() if e.piece_date else None,
        "piece_validee": e.piece_validee, "piece_validee_par": e.piece_validee_par,
        "commentaire": e.commentaire, "cree_par": e.cree_par,
    }
