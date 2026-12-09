"""Moteur déterministe de délais (réglementaires, contractuels, internes, indicatifs).

Fonctions pures, sans LLM. Chaque calcul renvoie l'échéance, une trace pas à pas lisible, les jours fériés
appliqués avec leur statut de validation, les avertissements (règle non validée, pièce non validée, année
non configurée…), le niveau d'alerte à une date donnée et une empreinte SHA-256 des entrées et du résultat.

Conventions (explicites dans la trace) :
- jour initial exclu par défaut (« dies a quo non computatur »), sauf si la règle indique `inclure_jour_initial` ;
- jours ouvrables = hors week-end configuré et hors jours fériés du calendrier ;
- report au premier jour ouvrable suivant si la règle le prévoit (`report_si_non_ouvrable`) ;
- délai « avant » (ex. convocation) : date limite = N-ième jour (ouvrable) précédant le fait générateur ;
- suspension / prorogation / interruption : prises en compte uniquement si fondées sur une pièce datée ET validée.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any

from .holidays import HolidayCalendar
from .rules import rule_summary, source_citation


@dataclass
class Piece:
    reference: str
    date: date
    validee: bool


@dataclass
class Suspension:
    debut: date
    reprise: date | None
    piece: Piece


@dataclass
class Prorogation:
    jours: int
    piece: Piece


@dataclass
class Interruption:
    date: date
    piece: Piece


@dataclass
class DeadlineInput:
    fait_generateur: date
    duree: int | None = None
    variante: str | None = None
    suspensions: list[Suspension] = field(default_factory=list)
    prorogations: list[Prorogation] = field(default_factory=list)
    interruptions: list[Interruption] = field(default_factory=list)
    today: date | None = None


class DeadlineError(ValueError):
    pass


def _fmt(d: date | None) -> str:
    return d.strftime("%d/%m/%Y") if d else "—"


def _piece_txt(p: Piece) -> str:
    return f"pièce « {p.reference} » du {_fmt(p.date)}"


def _non_working_reason(cal: HolidayCalendar, d: date) -> str:
    h = cal.holiday(d)
    if h:
        return f"jour férié « {h.libelle} » ({h.statut})"
    return "week-end"


def _add_working_days(cal: HolidayCalendar, start: date, n: int, *, include_start: bool,
                      skipped: list[date]) -> date:
    """Renvoie la date du n-ième jour ouvrable à partir de `start` (inclus ou exclu)."""
    d = start if include_start else start + timedelta(days=1)
    count = 0
    while True:
        if cal.is_working_day(d):
            count += 1
            if count == n:
                return d
        else:
            skipped.append(d)
        d += timedelta(days=1)


def _sub_working_days(cal: HolidayCalendar, start: date, n: int, skipped: list[date]) -> date:
    d = start - timedelta(days=1)
    count = 0
    while True:
        if cal.is_working_day(d):
            count += 1
            if count == n:
                return d
        else:
            skipped.append(d)
        d -= timedelta(days=1)


def alert_level(rule: dict[str, Any], echeance: date | None, today: date | None) -> dict[str, Any]:
    if today is None:
        return {"niveau": None, "jours_restants": None, "date_reference": None}
    if rule.get("statut_validation") == "inactif":  # calcul indicatif seulement : une règle inactive n'alerte pas
        return {"niveau": None, "jours_restants": None, "date_reference": today.isoformat(),
                "motif": "Règle inactive : aucune alerte (calcul indicatif)."}
    if echeance is None:
        return {"niveau": "suspendu", "jours_restants": None, "date_reference": today.isoformat()}
    alertes = rule.get("alertes") or {}
    rappel = int(alertes.get("rappel_jours", 0) or 0)
    escalade = int(alertes.get("escalade_jours", 0) or 0)
    delta = (echeance - today).days
    if delta < 0:
        niveau = "escalade" if -delta > escalade else "depassement"
    elif delta == 0:
        niveau = "echeance"
    elif delta <= rappel:
        niveau = "rappel"
    else:
        niveau = "dans_les_delais"
    return {"niveau": niveau, "jours_restants": delta, "date_reference": today.isoformat()}


def compute_deadline(rule: dict[str, Any], data: DeadlineInput, cal: HolidayCalendar) -> dict[str, Any]:
    trace: list[str] = []
    warnings: list[str] = []
    sens = rule.get("sens", "apres")
    type_jours = rule.get("type_jours", "calendaires")
    include = bool(rule.get("inclure_jour_initial", False))
    report = bool(rule.get("report_si_non_ouvrable", False))
    statut = rule.get("statut_validation", "a_valider")
    definitif = statut == "valide"
    provisoire = False

    # 1. Statut de la règle
    if statut == "inactif":
        warnings.append(
            f"Règle {rule['id']} INACTIVE ({rule.get('commentaire') or 'non activée'}) : calcul fourni à titre "
            "indicatif uniquement, non applicable comme délai définitif.")
    elif statut != "valide":
        warnings.append(
            f"Règle {rule['id']} non validée juridiquement (article à confirmer) : échéance indicative, "
            "à confirmer par l'administrateur juridique.")

    # 2. Durée
    duree = rule.get("duree")
    if data.variante:
        variantes = rule.get("variantes") or {}
        if data.variante not in variantes:
            raise DeadlineError(f"Variante inconnue pour {rule['id']} : {data.variante}")
        duree = variantes[data.variante]["duree"]
        trace.append(f"Variante « {variantes[data.variante].get('libelle', data.variante)} » : durée {duree} jours.")
    if duree is None:
        if data.duree is None:
            raise DeadlineError(f"La règle {rule['id']} exige une durée contractuelle (champ duree).")
        duree = int(data.duree)
        trace.append(f"Durée contractuelle lue dans le marché : {duree} jours.")
    elif data.duree is not None and int(data.duree) != int(duree):
        warnings.append(f"Durée fournie ({data.duree}) ignorée : la règle {rule['id']} fixe {duree} jours.")
    duree = int(duree)
    if duree <= 0:
        raise DeadlineError("La durée doit être strictement positive.")

    start = data.fait_generateur
    trace.append(f"Fait générateur : {rule.get('fait_generateur', 'à préciser')} — {_fmt(start)}.")

    pieces: list[dict[str, Any]] = []

    # 3. Interruptions (le délai recommence à courir)
    for it in sorted(data.interruptions, key=lambda i: i.date):
        pieces.append({"type": "interruption", **_piece_dict(it.piece)})
        if not it.piece.validee:
            warnings.append(f"Interruption du {_fmt(it.date)} ignorée : {_piece_txt(it.piece)} non validée.")
            continue
        if it.date > start:
            start = it.date
            trace.append(f"Interruption au {_fmt(it.date)} ({_piece_txt(it.piece)}) : le délai recommence à courir.")

    # 4. Prorogations
    prorog_total = 0
    for pr in data.prorogations:
        pieces.append({"type": "prorogation", "jours": pr.jours, **_piece_dict(pr.piece)})
        if not pr.piece.validee:
            warnings.append(f"Prorogation de {pr.jours} jours ignorée : {_piece_txt(pr.piece)} non validée.")
            continue
        prorog_total += int(pr.jours)
        trace.append(f"Prorogation de {pr.jours} jours ({_piece_txt(pr.piece)}).")
    total = duree + prorog_total

    skipped: list[date] = []
    report_holidays: list[date] = []
    suspension_days = 0
    echeance: date | None

    if sens == "avant":
        if data.suspensions:
            warnings.append("Suspensions non applicables à un délai « avant » : ignorées.")
        if type_jours == "ouvrables":
            echeance = _sub_working_days(cal, start, total, skipped)
            trace.append(f"Décompte à rebours de {total} jours ouvrables avant le {_fmt(start)} → {_fmt(echeance)}.")
        else:
            echeance = start - timedelta(days=total)
            trace.append(f"Décompte à rebours de {total} jours calendaires avant le {_fmt(start)} → {_fmt(echeance)}.")
            if report and not cal.is_working_day(echeance):
                reason = _non_working_reason(cal, echeance)
                report_holidays.append(echeance)
                echeance = cal.previous_working_day(echeance)
                trace.append(f"Date limite tombant un jour non ouvrable ({reason}) : avancée au {_fmt(echeance)}.")
        trace.append(f"Date limite : au plus tard le {_fmt(echeance)}.")
    else:
        if type_jours == "ouvrables":
            echeance = _add_working_days(cal, start, total, include_start=include, skipped=skipped)
            trace.append(
                f"Décompte de {total} jours ouvrables, jour initial {'inclus' if include else 'exclu'} → {_fmt(echeance)}.")
        else:
            echeance = start + timedelta(days=total - 1 if include else total)
            trace.append(
                f"Décompte de {total} jours calendaires, jour initial {'inclus' if include else 'exclu'} → {_fmt(echeance)}.")
        if skipped:
            hol = [d for d in skipped if cal.holiday(d)]
            trace.append(f"Jours non ouvrables écartés : {len(skipped) - len(hol)} jour(s) de week-end, "
                         f"{len(hol)} jour(s) férié(s)" + (f" ({', '.join(_fmt(d) for d in hol)})" if hol else "") + ".")

        # 5. Suspensions
        for sp in sorted(data.suspensions, key=lambda s: s.debut):
            pieces.append({"type": "suspension", "debut": sp.debut.isoformat(),
                           "reprise": sp.reprise.isoformat() if sp.reprise else None, **_piece_dict(sp.piece)})
            if not sp.piece.validee:
                warnings.append(f"Suspension du {_fmt(sp.debut)} ignorée : {_piece_txt(sp.piece)} non validée.")
                continue
            if echeance is None or sp.debut < start or sp.debut > echeance:
                trace.append(f"Suspension du {_fmt(sp.debut)} hors de la période du délai : sans effet.")
                continue
            reprise = sp.reprise
            if reprise is None:
                if data.today is None:
                    trace.append(f"Délai suspendu depuis le {_fmt(sp.debut)} ({_piece_txt(sp.piece)}), sans reprise "
                                 "enregistrée : échéance non déterminable.")
                    echeance = None
                    break
                reprise = data.today
                provisoire = True
                warnings.append("Suspension en cours : échéance provisoire calculée avec une reprise supposée à la "
                                "date de référence.")
            if reprise < sp.debut:
                raise DeadlineError("La date de reprise précède le début de la suspension.")
            if type_jours == "ouvrables":
                n = cal.working_days_in(sp.debut, reprise)
                if n:
                    echeance = _add_working_days(cal, echeance, n, include_start=False, skipped=skipped)
            else:
                n = (reprise - sp.debut).days
                echeance = echeance + timedelta(days=n)
            suspension_days += n
            trace.append(f"Suspension du {_fmt(sp.debut)} au {_fmt(reprise)} ({_piece_txt(sp.piece)}) : "
                         f"+{n} jour(s) {type_jours} → {_fmt(echeance)}.")

        # 6. Report si l'échéance tombe un jour non ouvrable
        if echeance is not None and report and not cal.is_working_day(echeance):
            reason = _non_working_reason(cal, echeance)
            report_holidays.append(echeance)
            new = cal.next_working_day(echeance)
            d = echeance
            while d < new:
                if cal.holiday(d):
                    report_holidays.append(d)
                d += timedelta(days=1)
            trace.append(f"Échéance tombant un jour non ouvrable ({reason}) : reportée au {_fmt(new)}.")
            echeance = new
        if echeance is not None:
            trace.append(f"Échéance : {_fmt(echeance)}.")

    # 7. Jours fériés de la période et statut de validation
    window_end = echeance or data.today or start
    lo, hi = (min(start, window_end), max(start, window_end))
    periode = cal.holidays_between(lo, hi)
    applied_dates = {d for d in skipped if cal.holiday(d)} | {d for d in report_holidays if cal.holiday(d)}
    pris = [h.as_dict() for h in periode if h.date in applied_dates]
    missing_years = cal.missing_variable_years(lo, hi)
    if missing_years:
        warnings.append("Fêtes religieuses non configurées pour : " + ", ".join(map(str, missing_years))
                        + " — calendrier officiel à compléter.")
    if any("estime" in h["statut"] for h in pris):
        warnings.append("Au moins un jour férié appliqué est une date ESTIMÉE (à valider sur le calendrier officiel).")
        definitif = False
    if provisoire:
        definitif = False

    result: dict[str, Any] = {
        "regle": rule_summary(rule),
        "categorie": rule.get("categorie"),
        "fait_generateur": data.fait_generateur.isoformat(),
        "date_depart_effective": start.isoformat(),
        "duree_jours": duree,
        "prorogations_jours": prorog_total,
        "suspension_jours": suspension_days,
        "type_jours": type_jours,
        "sens": sens,
        "echeance": echeance.isoformat() if echeance else None,
        "etat": "calcule" if echeance else "suspendu",
        "provisoire": provisoire,
        "definitif": definitif,
        "alerte": alert_level(rule, echeance, data.today),
        "trace": trace,
        "avertissements": warnings,
        "jours_feries": {
            "pris_en_compte": pris,
            "dans_la_periode": [h.as_dict() for h in periode],
            "annees_non_configurees": missing_years,
            "statut_week_end": cal.statut_hebdo,
        },
        "pieces": pieces,
        "source": source_citation(rule.get("source")),
        "decision": "Calcul d'aide à la décision — Décision = humain habilité.",
    }
    result["empreinte"] = fingerprint({"entrees": _input_dict(rule, data), "resultat": result})
    return result


def _piece_dict(p: Piece) -> dict[str, Any]:
    return {"piece_reference": p.reference, "piece_date": p.date.isoformat(), "piece_validee": p.validee}


def _input_dict(rule: dict[str, Any], data: DeadlineInput) -> dict[str, Any]:
    d = asdict(data)
    return {"regle_id": rule["id"], "statut_validation": rule.get("statut_validation"), **d}


def fingerprint(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()
