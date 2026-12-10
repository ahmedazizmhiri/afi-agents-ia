"""Suivi d'exécution : échéances applicables à un marché, délai contractuel, pénalités et avenants.

Tout est dérivé des faits enregistrés (événements datés + pièces) par le moteur déterministe de délais.
"""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Any

from .deadlines import DeadlineInput, Interruption, Piece, Prorogation, Suspension, compute_deadline
from .holidays import HolidayCalendar
from .models import PHASES, Marche, MarcheEvenement
from .rules import penalty_rule_base, source_citation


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
                    today: date, regle_penalite: dict[str, Any] | None = None) -> dict[str, Any] | None:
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
        "penalites": penalty_estimate(m, retard, regle_penalite),
    }


_MILLIME = Decimal("0.001")


def _dt(x: Decimal) -> str:
    """Montant en dinars, millimes et séparateur de milliers espacé (convention tunisienne)."""
    return f"{x.quantize(_MILLIME, ROUND_HALF_UP):,.3f}".replace(",", " ") + " DT"


def _num(x: Decimal) -> str:
    return format(x.normalize(), "f")


def penalty_rate(m: Marche) -> tuple[Fraction | None, str | None]:
    """Taux journalier contractuel : 1/N du montant HT (note AFI), ou ancienne saisie en ‰."""
    if m.penalite_denominateur_jour:
        return Fraction(1, int(m.penalite_denominateur_jour)), f"1/{int(m.penalite_denominateur_jour)}"
    if m.penalite_pour_mille_jour is not None:
        pm = Fraction(str(m.penalite_pour_mille_jour))
        return pm / 1000, f"{m.penalite_pour_mille_jour:g} ‰"
    return None, None


def penalty_estimate(m: Marche, retard_jours: int, regle: dict[str, Any] | None = None) -> dict[str, Any]:
    """Estimation indicative des pénalités de retard selon la note AFI (jamais appliquée par l'assistant).

    retard (jours) × taux du marché × montant HT, plafonnée à 5 % du montant final HT. Sans montant HT, pas
    d'estimation : le montant TTC n'est jamais pris comme base.
    """
    regle = regle if regle is not None else penalty_rule_base()
    src = source_citation(regle.get("source"))
    plafond_note = Decimal(str(regle.get("plafond_pct", 5)))
    common = {
        "applicable": False,
        "regle": {"id": regle.get("id", "P-RETARD"), "statut_validation": regle.get("statut_validation"),
                  "note_afi_ref": regle.get("note_afi_ref")},
        "source": f"{src['texte']} — {src['version']} ; taux journalier : clause du marché",
        "avertissement": ("Estimation d'aide à la décision. Selon la note AFI, les pénalités s'appliquent "
                          f"{regle.get('application', 'sans mise en demeure préalable')} et n'empêchent ni "
                          "d'autres indemnités ni la résiliation ; leur application relève de l'organe habilité."),
        "avertissements": [],
    }
    if regle.get("statut_validation") != "valide":
        common["avertissements"].append(
            "Règle P-RETARD à valider par l'administrateur juridique (référence de la note AFI à compléter).")
    if not retard_jours:
        return {**common, "montant": 0.0, "base_calcul": "Aucun retard constaté."}
    taux, taux_lbl = penalty_rate(m)
    if m.montant_attribue_ht is None:
        return {**common, "montant": None,
                "base_calcul": ("Montant du marché hors TVA non renseigné : la note AFI calcule les pénalités sur "
                                "le montant HT — estimation impossible (le montant TTC n'est pas utilisé).")}
    if taux is None:
        return {**common, "montant": None,
                "base_calcul": ("Taux journalier de pénalité non renseigné (clause du marché, p. ex. 1/1000) : "
                                "estimation impossible.")}
    base = Decimal(str(m.montant_attribue_ht))
    brut = base * Decimal(taux.numerator) / Decimal(taux.denominator) * retard_jours

    plafond_pct = plafond_note
    if m.penalite_plafond_pct is not None:
        clause = Decimal(str(m.penalite_plafond_pct))
        if clause > plafond_note:
            common["avertissements"].append(
                f"Plafond de la clause du marché ({_num(clause)} %) supérieur à celui de la note AFI : "
                f"{_num(plafond_note)} % retenu.")
        else:
            plafond_pct = clause
    if m.montant_final_ht is not None:
        base_plafond, provisoire = Decimal(str(m.montant_final_ht)), False
        lbl_plafond = "montant final HT"
    else:
        base_plafond, provisoire = base, True
        lbl_plafond = "montant initial HT, faute de montant final"
        common["avertissements"].append(
            "Plafond provisoire : la note AFI le calcule sur le montant FINAL hors TVA (avenants, règlement "
            "définitif) — à recalculer quand il sera connu.")
    plafond = base_plafond * plafond_pct / 100
    montant = min(brut, plafond).quantize(_MILLIME, ROUND_HALF_UP)
    return {
        **common,
        "montant": float(montant),
        "brut": float(brut.quantize(_MILLIME, ROUND_HALF_UP)),
        "plafond": float(plafond.quantize(_MILLIME, ROUND_HALF_UP)),
        "plafond_atteint": brut >= plafond,
        "plafond_provisoire": provisoire,
        "taux_jour": taux_lbl,
        "base_ht": float(base),
        "base_calcul": (f"{retard_jours} j × {taux_lbl} × {_dt(base)} HT = {_dt(brut)} ; "
                        f"plafond {_num(plafond_pct)} % × {_dt(base_plafond)} ({lbl_plafond}) = {_dt(plafond)} "
                        f"→ {_dt(montant)}"),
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
