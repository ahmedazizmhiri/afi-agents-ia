"""Plan prévisionnel annuel de passation des marchés : chargement, avancement et glissements.

Le plan officiel donne, pour chaque marché prévu, le mois prévu de chaque jalon (cahier des charges, lancement,
ouverture des offres… notification, démarrage). Le glissement est calculé de façon déterministe à la date de
référence :

- un jalon prévu le mois M est « en retard » s'il n'est pas atteint après le dernier jour de M ;
- le glissement d'une ligne est le retard de son plus ancien jalon échu non atteint (en jours) ;
- un jalon est « atteint » s'il a été saisi (date + pièce) ou s'il se déduit du marché lié (phase, événements).

Sans aucun avancement enregistré, une ligne n'est pas déclarée « en glissement » mais « avancement non
renseigné » : l'assistant ne transforme pas une absence d'information en retard.
"""
from __future__ import annotations

import calendar as _cal
import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Callable

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import JALONS_PLAN, JALONS_PLAN_LIBELLES, PHASES, Marche, PlanLigne

_MOIS = re.compile(r"^(\d{4})-(\d{2})$")

# Jalons qu'une phase atteinte implique (dates inconnues) — règle de dérivation documentée.
_PHASE_IMPLIQUE = {
    "procedure": ("cahier_charges",),
    "publicite": ("cahier_charges", "lancement"),
    "reception_pv": ("cahier_charges", "lancement"),
    "evaluation": ("cahier_charges", "lancement", "ouverture_offres"),
    "controle": ("cahier_charges", "lancement", "ouverture_offres", "commission_achats",
                 "transmission_commission"),
    "signature": ("cahier_charges", "lancement", "ouverture_offres", "commission_achats",
                  "transmission_commission", "avis_commission", "publication_resultats"),
    "execution_cloture": ("cahier_charges", "lancement", "ouverture_offres", "commission_achats",
                          "transmission_commission", "avis_commission", "publication_resultats", "notification"),
}
# Jalons datés par un événement du marché lié.
_EVENEMENT_DATE = {
    "lancement": "publication",
    "ouverture_offres": "ouverture_plis",
    "transmission_commission": "dossier_complet_commission",
    "avis_commission": "avis_commission",
    "demarrage": "os_commencement",
}

STATUTS_LIGNE = ("termine", "en_glissement", "non_renseigne", "dans_les_temps")


class PlanError(ValueError):
    pass


def fin_de_mois(mois: str) -> date:
    m = _MOIS.match(mois or "")
    if not m:
        raise PlanError(f"Mois invalide : {mois!r} (format attendu AAAA-MM)")
    y, mo = int(m.group(1)), int(m.group(2))
    if not 1 <= mo <= 12:
        raise PlanError(f"Mois invalide : {mois!r}")
    return date(y, mo, _cal.monthrange(y, mo)[1])


def _mois(value: Any) -> str:
    if isinstance(value, date):
        return f"{value.year:04d}-{value.month:02d}"
    text = str(value).strip()
    fin_de_mois(text)
    return text


# ------------------------------------------------------------------------------------------- chargement
def parse_plan(data: dict[str, Any]) -> dict[str, Any]:
    """Valide un plan (dict issu du YAML) et renvoie lignes normalisées + anomalies (sans écrire en base)."""
    if not isinstance(data, dict) or "lignes" not in data:
        raise PlanError("Plan invalide : clé « lignes » absente")
    annee = int(data.get("annee") or 0)
    if not 2000 <= annee <= 2100:
        raise PlanError("Plan invalide : année absente ou hors plage")
    unite = (data.get("cout_unite") or "dt").lower()
    facteur = 1000 if unite in ("kdt", "mdt_milliers", "milliers") else 1
    lignes, anomalies, vus = [], [], set()
    for raw in data["lignes"]:
        num = int(raw["numero"])
        if num in vus:
            raise PlanError(f"Numéro de ligne en double : {num}")
        vus.add(num)
        jalons = {}
        for j, v in (raw.get("jalons") or {}).items():
            if j not in JALONS_PLAN:
                raise PlanError(f"Ligne {num} : jalon inconnu « {j} »")
            if v not in (None, ""):
                jalons[j] = _mois(v)
        ano = []
        ordre = [(j, jalons[j]) for j in JALONS_PLAN if j in jalons]
        for (j1, m1), (j2, m2) in zip(ordre, ordre[1:]):
            if m2 < m1:
                ano.append(f"Ordre des jalons incohérent : {JALONS_PLAN_LIBELLES[j2]} ({m2}) avant "
                           f"{JALONS_PLAN_LIBELLES[j1]} ({m1}) — probable erreur de saisie à confirmer.")
        cout = raw.get("cout_estime")
        lignes.append({
            "numero": num, "objet": str(raw["objet"]).strip(),
            "cout_estime_dt": float(cout) * facteur if cout is not None else None,
            "delai_execution_jours": int(raw["delai_execution_jours"]) if raw.get("delai_execution_jours") else None,
            "mode_passation": raw.get("mode"), "procedure": raw.get("procedure"),
            "financement": raw.get("financement"), "jalons": jalons, "anomalies": ano,
            "marche_ref": raw.get("marche_ref"),
        })
        anomalies.extend(f"Ligne {num} : {a}" for a in ano)
    total = sum(x["cout_estime_dt"] or 0 for x in lignes)
    if data.get("cout_total") is not None:
        attendu = float(data["cout_total"]) * facteur
        if abs(attendu - total) > 0.5:
            anomalies.append(f"Total déclaré {attendu:,.0f} DT ≠ somme des lignes {total:,.0f} DT".replace(",", " "))
    return {"annee": annee, "intitule": data.get("intitule"), "source": data.get("source"), "lignes": lignes,
            "anomalies": anomalies, "cout_total_dt": total}


def load_yaml(path: str | Path) -> dict[str, Any]:
    return parse_plan(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


# ------------------------------------------------------------------------------------------- avancement
def _realises_saisis(ligne: PlanLigne) -> dict[str, dict[str, Any]]:
    try:
        return json.loads(ligne.jalons_realises_json or "{}")
    except ValueError:
        return {}


def realises_depuis_marche(m: Marche) -> dict[str, dict[str, Any]]:
    """Jalons atteints déduits du marché lié : date d'événement si elle existe, sinon « date non renseignée »."""
    out: dict[str, dict[str, Any]] = {}
    idx = PHASES.index(m.phase) if m.phase in PHASES else 0
    for phase, jalons in _PHASE_IMPLIQUE.items():
        if PHASES.index(phase) <= idx:
            for j in jalons:
                out.setdefault(j, {"date": None, "origine": f"phase du marché {m.reference}"})
    if m.date_insertion_tuneps:
        out["lancement"] = {"date": m.date_insertion_tuneps.isoformat(),
                            "origine": f"insertion TUNEPS du marché {m.reference}"}
    for jalon, ev_type in _EVENEMENT_DATE.items():
        evs = sorted((e for e in m.evenements if e.type == ev_type), key=lambda e: e.date)
        if evs:
            out[jalon] = {"date": evs[0].date.isoformat(), "origine": f"événement « {ev_type} » du marché {m.reference}"}
    # Un jalon postérieur atteint implique les précédents (dates inconnues).
    atteints = [j for j in JALONS_PLAN if j in out]
    if atteints:
        dernier = max(JALONS_PLAN.index(j) for j in atteints)
        for j in JALONS_PLAN[:dernier]:
            out.setdefault(j, {"date": None, "origine": f"déduit d'un jalon ultérieur du marché {m.reference}"})
    return out


def etat_ligne(ligne: PlanLigne, today: date, marche_visible: bool = True) -> dict[str, Any]:
    prevus: dict[str, str] = json.loads(ligne.jalons_prevus_json or "{}")
    realises = {}
    if ligne.marche is not None and marche_visible:
        realises.update(realises_depuis_marche(ligne.marche))
    for j, v in _realises_saisis(ligne).items():
        realises[j] = {**v, "origine": v.get("origine") or "saisie du service des marchés"}
    renseigne = bool(realises)

    jalons, retards = [], []
    for j in JALONS_PLAN:
        prevu = prevus.get(j)
        r = realises.get(j)
        item: dict[str, Any] = {"jalon": j, "libelle": JALONS_PLAN_LIBELLES[j], "prevu": prevu,
                                "realise": r.get("date") if r else None, "origine": r.get("origine") if r else None,
                                "piece": r.get("piece") if r else None}
        if prevu is None:
            item["statut"] = "realise" if r else "non_planifie"
        else:
            fin = fin_de_mois(prevu)
            if r:
                if r.get("date"):
                    ecart = (date.fromisoformat(r["date"]) - fin).days
                    item["ecart_jours"] = max(0, ecart)
                    item["statut"] = "realise_en_retard" if ecart > 0 else "realise"
                else:
                    item["statut"] = "realise"
            elif today > fin:
                item["statut"] = "echu"
                item["retard_jours"] = (today - fin).days
                retards.append(item)
            elif (today.year, today.month) == (fin.year, fin.month):
                item["statut"] = "ce_mois"
            else:
                item["statut"] = "a_venir"
        jalons.append(item)

    prochain = next((x for x in jalons if x["statut"] in ("echu", "ce_mois", "a_venir")), None)
    glissement = max((x["retard_jours"] for x in retards), default=0)
    if "demarrage" in realises:
        statut = "termine"
    elif retards and renseigne:
        statut = "en_glissement"
    elif retards:
        statut = "non_renseigne"
    else:
        statut = "dans_les_temps"
    plus_ancien = min(retards, key=lambda x: x["prevu"]) if retards else None
    base = "Aucun jalon prévu échu à la date de référence."
    if plus_ancien:
        base = (f"{len(retards)} jalon(s) prévu(s) échu(s) non atteint(s) ; le plus ancien : "
                f"{plus_ancien['libelle']} prévu {plus_ancien['prevu']} (fin de mois "
                f"{fin_de_mois(plus_ancien['prevu']).isoformat()}) → {glissement} j au {today.isoformat()}.")
        if statut == "non_renseigne":
            base += " Aucun avancement enregistré : glissement potentiel, à confirmer par le service des marchés."
    return {
        "id": ligne.id, "annee": ligne.annee, "numero": ligne.numero, "objet": ligne.objet,
        "cout_estime_dt": ligne.cout_estime_dt, "delai_execution_jours": ligne.delai_execution_jours,
        "mode_passation": ligne.mode_passation, "procedure": ligne.procedure, "financement": ligne.financement,
        "marche": (ligne.marche.reference if ligne.marche is not None and marche_visible
                   else ("hors de votre périmètre" if ligne.marche is not None else None)),
        "jalons": jalons, "prochain_jalon": prochain, "statut": statut,
        "glissement_jours": glissement, "jalons_echus": len(retards), "avancement_renseigne": renseigne,
        "anomalies": json.loads(ligne.anomalies_json or "[]"), "demo": ligne.demo, "base_calcul": base,
    }


def annees(db: Session) -> list[int]:
    return sorted(db.execute(select(PlanLigne.annee).distinct()).scalars())


def charger_etats(db: Session, today: date, sees: Callable[[Marche], bool],
                  annee: int | None = None) -> tuple[int | None, list[dict[str, Any]]]:
    """États des lignes d'un plan (par défaut celui de l'année de référence, sinon le plus récent).

    `sees(marche)` applique le périmètre RBAC : l'avancement n'est pas dérivé d'un marché que l'utilisateur ne
    voit pas (la ligne indique seulement qu'il est hors de son périmètre).
    """
    disponibles = annees(db)
    if not disponibles:
        return None, []
    if annee is None:
        annee = today.year if today.year in disponibles else disponibles[-1]
    lignes = db.execute(select(PlanLigne).where(PlanLigne.annee == annee).order_by(PlanLigne.numero)).scalars().all()
    return annee, [etat_ligne(x, today, marche_visible=x.marche is None or sees(x.marche)) for x in lignes]


def synthese(etats: list[dict[str, Any]], today: date, seuil_alerte_jours: int = 30) -> dict[str, Any]:
    """Synthèse du plan pour la Direction Générale et la Passation (chaque chiffre avec sa base de calcul)."""
    cout = sum(e["cout_estime_dt"] or 0 for e in etats)
    par_statut = {s: [e["numero"] for e in etats if e["statut"] == s] for s in STATUTS_LIGNE}
    glissements = sorted((e for e in etats if e["statut"] == "en_glissement"),
                         key=lambda e: (-e["glissement_jours"], -(e["cout_estime_dt"] or 0)))
    a_renseigner = sorted((e for e in etats if e["statut"] == "non_renseigne"),
                          key=lambda e: (-e["glissement_jours"], -(e["cout_estime_dt"] or 0)))
    ce_mois = [e for e in etats if e["prochain_jalon"] and e["prochain_jalon"]["statut"] == "ce_mois"]
    cout_glissement = sum(e["cout_estime_dt"] or 0 for e in glissements)

    def court(e: dict[str, Any]) -> dict[str, Any]:
        pj = e["prochain_jalon"]
        return {"numero": e["numero"], "objet": e["objet"], "cout_estime_dt": e["cout_estime_dt"],
                "statut": e["statut"], "glissement_jours": e["glissement_jours"], "marche": e["marche"],
                "prochain_jalon": {"libelle": pj["libelle"], "prevu": pj["prevu"]} if pj else None,
                "alerte": e["glissement_jours"] > seuil_alerte_jours, "base_calcul": e["base_calcul"]}

    annees = sorted({e["annee"] for e in etats})
    return {
        "annee": annees[0] if len(annees) == 1 else annees,
        "date_reference": today.isoformat(),
        "nombre_lignes": len(etats),
        "cout_total_dt": round(cout, 3),
        "par_statut": {s: len(v) for s, v in par_statut.items()},
        "glissements": [court(e) for e in glissements],
        "a_renseigner": [court(e) for e in a_renseigner],
        "ce_mois": [court(e) for e in ce_mois],
        "cout_en_glissement_dt": round(cout_glissement, 3),
        "seuil_alerte_jours": seuil_alerte_jours,
        "demo": bool(etats) and all(e["demo"] for e in etats),
        "base_calcul": ("Glissement = date de référence − dernier jour du mois prévu du plus ancien jalon échu non "
                        "atteint. Jalon atteint = saisi avec sa pièce ou déduit du marché lié. Sans avancement "
                        "enregistré : « à renseigner », pas « en glissement ». Seuil d'alerte indicatif : "
                        f"{seuil_alerte_jours} j."),
    }
