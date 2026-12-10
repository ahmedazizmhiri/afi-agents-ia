"""Outils déterministes de Dalila : toutes les valeurs proviennent de la base (jamais du modèle de langage).

Chaque résultat transporte ses « raisons » (pourquoi un lot est proposé) et ses critères appliqués, afin que la
réponse soit explicable et vérifiable.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import exists, func, select
from sqlalchemy.orm import Session, selectinload

from .lexicon import PROXIMITE_KM, SECTEURS
from .models import Activite, Gouvernorat, Lot, Organisme, Procedure, Zone, ZoneActivite, ZoneCommodite
from .nlu import Parsed

SEARCHABLE_STATUSES = ("disponible", "enchere")
MAIN_COMMODITIES = ("port", "aeroport", "autoroute", "gare")

# Paramètres de DÉMONSTRATION pour l'estimation de l'aide sur le prix du terrain.
# À remplacer par les taux et plafonds officiels validés (APII / textes en vigueur) avant tout usage réel.
INCITATIONS_DEMO = {
    1: {"taux_terrain": 0.15},
    2: {"taux_terrain": 0.30},
}
INCITATIONS_SOURCE = "Paramètres de démonstration — à valider auprès de l'APII et des textes en vigueur"
# Référentiel réel : l'appartenance d'une zone au développement régional est connue (afi.sql) ; les taux dépendent du
# groupe de la délégation et sont fixés par les textes (APII). Source publique de la règle générale :
INCITATIONS_SOURCE_REELLE = ("TIA — Zones industrielles et parcs technologiques",
                             "https://tia.gov.tn/fr/pourquoi-la-tunisie/zones-industrielles-et-parcs-technologiques/")
CAPACITES = ("electricite", "eau", "gaz", "telecom")


def donnees_demo(db: Session) -> bool:
    """Vrai si le référentiel affiché est celui de démonstration (zones fictives), faux pour les données de l'AFI."""
    return bool(db.execute(select(exists().where(Zone.demo.is_(True), Zone.visible.is_(True)))).scalar())


@dataclass
class LotFact:
    id: int
    reference: str
    zone_id: int
    zone_nom: str
    gouvernorat: str
    gouvernorat_code: str
    surface: float
    prix_m2: float | None
    prix_total: float | None
    statut: str
    mise_a_prix: float | None = None
    date_limite_depot: date | None = None
    distances: dict[str, float | None] = field(default_factory=dict)
    raisons: list[tuple[str, dict]] = field(default_factory=list)


@dataclass
class ZoneFact:
    id: int
    nom: str
    gouvernorat: str
    gouvernorat_code: str
    groupe_zdr: int | None
    lots_disponibles: int
    lots_enchere: int
    prix_m2_min: float | None
    prix_m2_moyen: float | None
    surface_min: float | None
    surface_max: float | None
    distances: dict[str, float | None]
    services: list[str]
    secteurs_autorises: list[str]
    demo: bool
    dev_regional: bool | None = None
    capacites: dict[str, str] = field(default_factory=dict)  # électricité, eau, gaz, téléphone (afi.sql)
    secteurs_connus: bool = True  # faux : cahier des charges de la zone absent de la base


@dataclass
class SearchResult:
    lots: list[LotFact]
    criteres: dict
    total: int
    relaxe: list[str] = field(default_factory=list)


def _distances(zone: Zone) -> dict[str, float | None]:
    out: dict[str, float | None] = {c: None for c in MAIN_COMMODITIES}
    for zc in zone.commodites:
        if zc.commodite.code in out:
            out[zc.commodite.code] = zc.distance_km if zc.disponible else None
    return out


def _lot_fact(lot: Lot) -> LotFact:
    # Prix affiché seulement pour un lot proposé : celui d'un lot vendu serait le tarif actuel, pas son prix de vente.
    prix = lot.prix_m2 if lot.statut in (*SEARCHABLE_STATUSES, "reserve") else None
    total = round(lot.superficie_m2 * prix) if prix is not None else None
    return LotFact(
        id=lot.id, reference=lot.reference, zone_id=lot.zone_id, zone_nom=lot.zone.nom,
        gouvernorat=lot.zone.gouvernorat.nom_fr, gouvernorat_code=lot.zone.gouvernorat.code,
        surface=lot.superficie_m2, prix_m2=prix, prix_total=total, statut=lot.statut,
        mise_a_prix=lot.mise_a_prix, date_limite_depot=lot.date_limite_depot, distances=_distances(lot.zone),
    )


def _load_lots(db: Session, statuts: tuple[str, ...] | None = None, refs: list[str] | None = None) -> list[Lot]:
    """Lots des zones publiées (filtrés en base : le référentiel réel compte des milliers de lots vendus)."""
    stmt = select(Lot).join(Zone).where(Zone.visible.is_(True))
    if statuts is not None:
        stmt = stmt.where(Lot.statut.in_(statuts))
    if refs is not None:
        stmt = stmt.where(Lot.reference.in_(refs))
    stmt = (stmt
            .options(selectinload(Lot.zone).selectinload(Zone.gouvernorat),
                     selectinload(Lot.zone).selectinload(Zone.commodites).selectinload(ZoneCommodite.commodite),
                     selectinload(Lot.zone).selectinload(Zone.activites).selectinload(ZoneActivite.activite)))
    return list(db.execute(stmt).scalars())


def zone_allows(zone: Zone, secteur: str) -> bool | None:
    """Vrai/faux selon le cahier des charges de la zone ; None s'il n'est pas dans la base (rien n'est présumé)."""
    if not zone.activites:
        return None
    return any(za.activite.secteur == secteur and za.statut == "autorisee" for za in zone.activites)


def _criteria(p: Parsed) -> dict:
    return {
        "gouvernorats": list(p.gouvernorats), "zones": list(p.zones), "surface_min": p.surface_min,
        "surface_max": p.surface_max, "surface_cible": p.surface_cible, "budget_max": p.budget_max,
        "prix_m2_max": p.prix_m2_max, "proximites": list(p.proximites), "secteurs": list(p.secteurs),
        "statut": p.statut, "tri": p.tri, "zdr": p.zdr,
    }


def _matches(lot: Lot, c: dict) -> bool:
    statuses = (c["statut"],) if c.get("statut") else SEARCHABLE_STATUSES
    if lot.statut not in statuses:
        return False
    if c["zones"] and lot.zone_id not in c["zones"]:
        return False
    if c.get("zdr") and not (lot.zone.dev_regional or (lot.zone.dev_regional is None and lot.zone.gouvernorat.groupe_zdr)):
        return False
    if c["gouvernorats"] and lot.zone.gouvernorat.code not in c["gouvernorats"]:
        return False
    if c["surface_min"] is not None and lot.superficie_m2 < c["surface_min"]:
        return False
    if c["surface_max"] is not None and lot.superficie_m2 > c["surface_max"]:
        return False
    if c["prix_m2_max"] is not None and (lot.prix_m2 is None or lot.prix_m2 > c["prix_m2_max"]):
        return False
    if c["budget_max"] is not None:
        if lot.prix_m2 is None or lot.superficie_m2 * lot.prix_m2 > c["budget_max"]:
            return False
    dist = _distances(lot.zone)
    for code in c["proximites"]:
        if code in PROXIMITE_KM:
            km = dist.get(code)
            if km is None or km > PROXIMITE_KM[code]:
                return False
    for secteur in c["secteurs"]:
        if zone_allows(lot.zone, secteur) is False:
            return False
    return True


STATUTS_CARTE = ("disponible", "enchere", "reserve")


def filtre_carte(db: Session, *, statuts: tuple[str, ...] = STATUTS_CARTE, secteur: str | None = None,
                 surface_min: float | None = None, surface_max: float | None = None,
                 prix_m2_max: float | None = None, budget_max: float | None = None) -> dict[str, Any]:
    """Filtres de la carte, avec les règles de la recherche de Dalila : un lot sans prix ne satisfait pas un
    critère de prix ; une zone dont le cahier des charges interdit l'activité est écartée ; une zone sans cahier
    des charges dans la base reste proposée, l'activité y est « à confirmer » (rien n'est présumé)."""
    zones: dict[int, dict[str, Any]] = {}
    interdites: set[int] = set()
    reserves = 0  # visibles sur la carte, mais Dalila ne les propose pas : le résumé les distingue
    for lot in _load_lots(db, statuts=tuple(s for s in statuts if s in STATUTS_CARTE)):
        if surface_min is not None and lot.superficie_m2 < surface_min:
            continue
        if surface_max is not None and lot.superficie_m2 > surface_max:
            continue
        if prix_m2_max is not None and (lot.prix_m2 is None or lot.prix_m2 > prix_m2_max):
            continue
        if budget_max is not None and (lot.prix_m2 is None or lot.superficie_m2 * lot.prix_m2 > budget_max):
            continue
        activite = None
        if secteur:
            permis = zone_allows(lot.zone, secteur)
            if permis is False:
                interdites.add(lot.zone_id)
                continue
            activite = "autorisee" if permis else "a_confirmer"
        z = zones.setdefault(lot.zone_id, {"id": lot.zone_id, "lots": [], "activite": activite})
        z["lots"].append(lot.id)
        reserves += lot.statut == "reserve"
    retenues = sorted(zones.values(), key=lambda z: z["id"])
    for z in retenues:
        z["lots"].sort()
    return {"zones": retenues, "total_zones": len(retenues), "total_lots": sum(len(z["lots"]) for z in retenues),
            "lots_reserves": reserves,
            "zones_activite_a_confirmer": sum(1 for z in retenues if z["activite"] == "a_confirmer"),
            "zones_activite_interdite": len(interdites - zones.keys())}


def _rank_key(lot: Lot, c: dict) -> float:
    if c.get("tri") == "prix":
        return lot.superficie_m2 * (lot.prix_m2 or 1e9)
    dist = _distances(lot.zone)
    score = lot.prix_m2 or 1e6
    for code in c["proximites"]:
        score += 0.5 * (dist.get(code) or 50)
    if c.get("surface_cible"):
        score += abs(lot.superficie_m2 - c["surface_cible"]) / c["surface_cible"] * 20
    return score


def _reasons(fact: LotFact, lot: Lot, c: dict, cheapest_id: int | None) -> list[tuple[str, dict]]:
    r: list[tuple[str, dict]] = []
    if c["gouvernorats"] or c["zones"]:
        r.append(("lieu", {"gouvernorat": fact.gouvernorat, "code": fact.gouvernorat_code}))
    if c["surface_min"] is not None or c["surface_max"] is not None:
        r.append(("surface", {"surface": fact.surface, "min": c["surface_min"], "max": c["surface_max"]}))
    if c["budget_max"] is not None and fact.prix_total is not None:
        r.append(("budget", {"total": fact.prix_total, "budget": c["budget_max"]}))
    if c["prix_m2_max"] is not None and fact.prix_m2 is not None:
        r.append(("prix_m2", {"prix": fact.prix_m2, "max": c["prix_m2_max"]}))
    for code in c["proximites"]:
        km = fact.distances.get(code)
        if km is not None:
            r.append(("proximite", {"commodite": code, "km": km}))
    for secteur in c["secteurs"]:
        known = zone_allows(lot.zone, secteur)
        r.append(("autorise" if known else "autorise_inconnu", {"secteur": secteur}))
    if lot.zone.dev_regional:
        r.append(("zdr_zone", {}))
    elif lot.zone.gouvernorat.groupe_zdr:
        r.append(("zdr", {"groupe": lot.zone.gouvernorat.groupe_zdr}))
    if cheapest_id == fact.id:
        r.append(("moins_cher", {}))
    if fact.statut == "enchere":
        r.append(("enchere", {"mise_a_prix": fact.mise_a_prix, "date": fact.date_limite_depot}))
    return r


def search_lots(db: Session, p: Parsed, limit: int = 5) -> SearchResult:
    lots = _load_lots(db, statuts=(*SEARCHABLE_STATUSES, "reserve"))
    crit = _criteria(p)
    relaxed: list[str] = []
    found = [lot for lot in lots if _matches(lot, crit)]
    # Assouplissement progressif et explicite si aucun résultat
    steps = [("proximites", lambda c: {**c, "proximites": []}),
             ("budget", lambda c: {**c, "budget_max": c["budget_max"] * 1.25 if c["budget_max"] else None,
                                   "prix_m2_max": c["prix_m2_max"] * 1.25 if c["prix_m2_max"] else None}),
             ("surface", lambda c: {**c, "surface_min": c["surface_min"] * 0.5 if c["surface_min"] else None,
                                    "surface_max": c["surface_max"] * 2 if c["surface_max"] else None}),
             # Zone citée sans lot correspondant : d'abord les autres zones de son gouvernorat, puis tout le pays
             ("zone", lambda c: {**c, "zones": [], "gouvernorats": sorted(set(c["gouvernorats"]) | zone_govs)}),
             ("lieu", lambda c: {**c, "gouvernorats": [], "zones": []})]
    zone_govs = set(db.execute(select(Gouvernorat.code).join(Zone, Zone.gouvernorat_id == Gouvernorat.id)
                               .where(Zone.id.in_(crit["zones"]))).scalars()) if crit["zones"] else set()
    relaxed_crit = dict(crit)
    for name, fn in steps:
        if found:
            break
        if name == "proximites" and not crit["proximites"]:
            continue
        if name == "budget" and not (crit["budget_max"] or crit["prix_m2_max"]):
            continue
        if name == "surface" and not (crit["surface_min"] or crit["surface_max"]):
            continue
        if name == "zone" and not zone_govs:
            continue
        if name == "lieu" and not (crit["gouvernorats"] or crit["zones"]):
            continue
        relaxed_crit = fn(relaxed_crit)
        relaxed.append(name)
        found = [lot for lot in lots if _matches(lot, relaxed_crit)]
    found.sort(key=lambda lot: _rank_key(lot, relaxed_crit))
    cheapest = min(found, key=lambda lot: lot.superficie_m2 * (lot.prix_m2 or 1e9)) if found else None
    facts = []
    for lot in found[:limit]:
        f = _lot_fact(lot)
        f.raisons = _reasons(f, lot, crit, cheapest.id if cheapest else None)
        facts.append(f)
    return SearchResult(lots=facts, criteres=crit, total=len(found), relaxe=relaxed)


def zone_fact(db: Session, zone: Zone) -> ZoneFact:
    lots = [lot for lot in zone.lots]
    dispo = [lot for lot in lots if lot.statut == "disponible"]
    pricable = [lot.prix_m2 for lot in lots if lot.statut in SEARCHABLE_STATUSES and lot.prix_m2 is not None]
    surfaces = [lot.superficie_m2 for lot in lots if lot.statut in SEARCHABLE_STATUSES]
    secteurs = sorted({za.activite.secteur for za in zone.activites if za.statut == "autorisee"})
    services = sorted(zc.commodite.code for zc in zone.commodites if zc.disponible and zc.distance_km == 0)
    capacites = {zc.commodite.code: zc.detail for zc in zone.commodites
                 if zc.commodite.code in CAPACITES and zc.disponible and zc.detail}
    return ZoneFact(
        id=zone.id, nom=zone.nom, gouvernorat=zone.gouvernorat.nom_fr, gouvernorat_code=zone.gouvernorat.code,
        groupe_zdr=zone.gouvernorat.groupe_zdr, lots_disponibles=len(dispo),
        lots_enchere=sum(1 for lot in lots if lot.statut == "enchere"),
        prix_m2_min=min(pricable) if pricable else None,
        prix_m2_moyen=round(sum(pricable) / len(pricable), 1) if pricable else None,
        surface_min=min(surfaces) if surfaces else None, surface_max=max(surfaces) if surfaces else None,
        distances=_distances(zone), services=services, secteurs_autorises=secteurs, demo=zone.demo,
        dev_regional=zone.dev_regional, capacites={k: capacites[k] for k in CAPACITES if k in capacites},
        secteurs_connus=bool(zone.activites),
    )


def _zones_query():
    return select(Zone).where(Zone.visible.is_(True)).options(
        selectinload(Zone.gouvernorat), selectinload(Zone.lots),
        selectinload(Zone.commodites).selectinload(ZoneCommodite.commodite),
        selectinload(Zone.activites).selectinload(ZoneActivite.activite))


def zones_with_lots(db: Session, gov_codes: list[str] | None = None) -> list[ZoneFact]:
    """Zones publiées qui proposent au moins un lot (disponible ou en enchère), les mieux pourvues d'abord."""
    facts = [zone_fact(db, z) for z in zones_for(db, None, gov_codes or None)]
    facts = [f for f in facts if f.lots_disponibles or f.lots_enchere]
    return sorted(facts, key=lambda f: (-(f.lots_disponibles + f.lots_enchere), f.nom))


def zones_for(db: Session, zone_ids: list[int] | None = None, gov_codes: list[str] | None = None) -> list[Zone]:
    stmt = _zones_query()
    if zone_ids:
        stmt = stmt.where(Zone.id.in_(zone_ids))
    elif gov_codes:
        stmt = stmt.join(Gouvernorat).where(Gouvernorat.code.in_(gov_codes))
    return list(db.execute(stmt.order_by(Zone.id)).scalars().unique())


def compare_zones(db: Session, zone_ids: list[int] | None, gov_codes: list[str] | None) -> list[ZoneFact]:
    return [zone_fact(db, z) for z in zones_for(db, zone_ids, gov_codes)]


def lots_by_numeros(db: Session, zone_ids: list[int], numeros: list[str]) -> list[LotFact]:
    """Lots désignés par leur numéro dans une zone (« lot 20 » de la zone citée)."""
    if not zone_ids or not numeros:
        return []
    refs = list(db.execute(select(Lot.reference).where(Lot.zone_id.in_(zone_ids),
                                                       func.upper(Lot.numero).in_(numeros))).scalars())
    return lots_by_refs(db, refs)


def lots_by_refs(db: Session, refs: list[str]) -> list[LotFact]:
    lots = _load_lots(db, refs=list(refs)) if refs else []
    return [_lot_fact(lot) for lot in lots]


# ---------------------------------------------------------------------------------------------------------
# Compatibilité avec le cahier des charges et le voisinage
# ---------------------------------------------------------------------------------------------------------
@dataclass
class CompatFact:
    zone_id: int
    zone_nom: str
    secteur: str
    statut: str  # autorisee | interdite | inconnu (cahier des charges absent de la base)
    voisins_nuisants: list[str] = field(default_factory=list)
    voisins_sensibles: list[str] = field(default_factory=list)


@dataclass
class CompatResult:
    resultats: list[CompatFact]
    alternatives: list[ZoneFact]


def compatibility(db: Session, secteurs: list[str], zone_ids: list[int] | None, gov_codes: list[str] | None) -> CompatResult:
    zones = zones_for(db, zone_ids, gov_codes)
    results: list[CompatFact] = []
    sensitive_sector = {a.secteur for a in db.execute(select(Activite).where(Activite.sensible.is_(True))).scalars()}
    nuisant_sector = {a.secteur for a in db.execute(select(Activite).where(Activite.nuisance >= 3)).scalars()}
    for zone in zones:
        occupants = [lot.activite for lot in zone.lots if lot.activite is not None]
        for secteur in secteurs:
            known = zone_allows(zone, secteur)
            statut = "inconnu" if known is None else "autorisee" if known else "interdite"
            fact = CompatFact(zone_id=zone.id, zone_nom=zone.nom, secteur=secteur, statut=statut)
            if secteur in sensitive_sector:
                fact.voisins_nuisants = sorted({a.libelle_fr for a in occupants if a.nuisance >= 3})
            if secteur in nuisant_sector:
                fact.voisins_sensibles = sorted({a.libelle_fr for a in occupants if a.sensible})
            results.append(fact)
    blocked = {(r.zone_id) for r in results if r.statut == "interdite" or r.voisins_nuisants or r.voisins_sensibles}
    alternatives: list[ZoneFact] = []
    if blocked:
        candidates = []
        for zone in zones_for(db):
            if zone.id in {r.zone_id for r in results}:
                continue
            if not all(zone_allows(zone, s) is True for s in secteurs):
                continue
            occupants = [lot.activite for lot in zone.lots if lot.activite is not None]
            if any(s in sensitive_sector for s in secteurs) and any(a.nuisance >= 3 for a in occupants):
                continue
            zf = zone_fact(db, zone)
            if zf.lots_disponibles + zf.lots_enchere == 0:
                continue
            same_gov = 0 if gov_codes and zone.gouvernorat.code in gov_codes else 1
            candidates.append((same_gov, zf.prix_m2_min or 1e9, zf))
        alternatives = [zf for _s, _p, zf in sorted(candidates, key=lambda t: (t[0], t[1]))[:3]]
    return CompatResult(resultats=results, alternatives=alternatives)


# ---------------------------------------------------------------------------------------------------------
# Avantages / incitations (estimation explicable, paramètres à valider)
# ---------------------------------------------------------------------------------------------------------
@dataclass
class IncentiveFact:
    gouvernorat: str
    gouvernorat_code: str
    groupe_zdr: int | None
    taux: float | None
    exemple_lot: LotFact | None
    cout_net: float | None
    source: str
    # Référentiel réel : zones publiées du lieu, selon qu'elles relèvent ou non du développement régional
    zones_zdr: list[tuple[int, str]] = field(default_factory=list)
    zones_hors_zdr: list[tuple[int, str]] = field(default_factory=list)
    par_zone: bool = False
    lien: str | None = None


def incentives(db: Session, gov_codes: list[str], zone_ids: list[int]) -> list[IncentiveFact]:
    if zone_ids:
        govs = sorted({z.gouvernorat for z in zones_for(db, zone_ids)}, key=lambda g: g.id)
    else:
        govs = list(db.execute(select(Gouvernorat).where(Gouvernorat.code.in_(gov_codes))).scalars())
    out = []
    for g in govs:
        zones = [z for z in zones_for(db, zone_ids or None, None if zone_ids else [g.code])
                 if z.gouvernorat_id == g.id and z.dev_regional is not None]
        if zones:  # données de l'AFI : appartenance de chaque zone au développement régional, sans taux inventé
            out.append(IncentiveFact(
                gouvernorat=g.nom_fr, gouvernorat_code=g.code, groupe_zdr=None, taux=None, exemple_lot=None,
                cout_net=None, source=INCITATIONS_SOURCE_REELLE[0], lien=INCITATIONS_SOURCE_REELLE[1], par_zone=True,
                zones_zdr=[(z.id, z.nom) for z in zones if z.dev_regional],
                zones_hors_zdr=[(z.id, z.nom) for z in zones if not z.dev_regional]))
            continue
        taux = INCITATIONS_DEMO.get(g.groupe_zdr or 0, {}).get("taux_terrain")
        candidates = [lot for lot in _load_lots(db, statuts=("disponible",)) if lot.zone.gouvernorat_id == g.id
                      and lot.prix_m2 is not None and (not zone_ids or lot.zone_id in zone_ids)]
        example = min(candidates, key=lambda lot: lot.superficie_m2 * lot.prix_m2) if candidates else None
        ex_fact = _lot_fact(example) if example else None
        net = round(ex_fact.prix_total * (1 - taux)) if ex_fact and ex_fact.prix_total and taux else None
        out.append(IncentiveFact(gouvernorat=g.nom_fr, gouvernorat_code=g.code, groupe_zdr=g.groupe_zdr, taux=taux,
                                 exemple_lot=ex_fact, cout_net=net, source=INCITATIONS_SOURCE))
    return out


# ---------------------------------------------------------------------------------------------------------
# Procédures et orientation
# ---------------------------------------------------------------------------------------------------------
@dataclass
class ProcedureFact:
    code: str
    titres: dict[str, str]
    conditions: str | None
    pieces: list[str] | None
    frais: str | None
    lieu_depot: str | None
    source: str | None
    lien: str | None
    demo: bool


def procedure(db: Session, code: str) -> ProcedureFact | None:
    proc = db.execute(select(Procedure).where(Procedure.code == code)).scalar_one_or_none()
    if proc is None:
        return None
    return ProcedureFact(code=proc.code, titres=json.loads(proc.titres_json), conditions=proc.conditions,
                         pieces=json.loads(proc.pieces_json) if proc.pieces_json else None, frais=proc.frais,
                         lieu_depot=proc.lieu_depot, source=proc.source, lien=proc.lien, demo=proc.demo)


def procedures_list(db: Session) -> list[ProcedureFact]:
    return [p for p in (procedure(db, c) for c in db.execute(select(Procedure.code).order_by(Procedure.id)).scalars()) if p]


@dataclass
class OrganismeFact:
    code: str
    nom: str
    mission: str
    url: str | None
    raison: str


def orientation(db: Session, secteurs: list[str], etranger: bool = False) -> list[OrganismeFact]:
    orgs = {o.code: o for o in db.execute(select(Organisme)).scalars()}
    out: list[OrganismeFact] = []

    def add(code: str, raison: str) -> None:
        o = orgs.get(code)
        if o and all(x.code != code for x in out):
            out.append(OrganismeFact(code=o.code, nom=o.nom, mission=o.mission_fr, url=o.url, raison=raison))

    add("AFI", "terrain")
    for s in secteurs:
        if s in json.loads(orgs["APII"].secteurs_json) if "APII" in orgs else []:
            add("APII", "industrie")
    if not secteurs:
        add("APII", "industrie")
    if etranger:
        add("FIPA", "etranger")
    return out


def secteur_label(code: str) -> str:
    return SECTEURS.get(code, (code, []))[0]
