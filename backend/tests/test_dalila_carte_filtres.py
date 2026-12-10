"""Filtres de la carte de Dalila (activité, surface, prix, budget, statut) : mêmes règles que la recherche."""
from __future__ import annotations

import pytest
from sqlalchemy import delete, select

from app.dalila import tools
from app.dalila.lexicon import SECTEURS
from app.dalila.models import Lot, Zone, ZoneActivite
from app.dalila.nlu import build_index, parse

URL = "/api/dalila/zones/filtre"


def _lots_retenus(data: dict) -> set[int]:
    return {lot for z in data["zones"] for lot in z["lots"]}


def _proposes(db, statuts=tools.STATUTS_CARTE) -> list[Lot]:
    return list(db.execute(select(Lot).join(Zone).where(Zone.visible.is_(True), Lot.statut.in_(statuts))).scalars())


def test_sans_filtre_tous_les_lots_proposes(client, db):
    data = client.get(URL).json()
    attendus = _proposes(db)
    assert data["total_lots"] == len(attendus) == len(_lots_retenus(data))
    assert _lots_retenus(data) == {lot.id for lot in attendus}
    assert data["total_zones"] == len({lot.zone_id for lot in attendus}) == len(data["zones"])
    assert all(z["activite"] is None for z in data["zones"])  # aucune activité demandée
    assert data["zones_activite_a_confirmer"] == data["zones_activite_interdite"] == 0
    # Réservés : montrés sur la carte, mais non proposés par Dalila ; le résumé les distingue
    assert data["lots_reserves"] == sum(1 for lot in attendus if lot.statut == "reserve") > 0
    assert [z["id"] for z in data["zones"]] == sorted(z["id"] for z in data["zones"])
    assert all(z["lots"] == sorted(z["lots"]) for z in data["zones"])
    assert isinstance(data["demo"], bool)


def test_bornes_de_surface_de_prix_et_de_budget(client, db):
    lots = {lot.id: lot for lot in _proposes(db)}
    data = client.get(URL, params={"surface_min": 1000, "surface_max": 5000, "prix_m2_max": 120,
                                   "budget_max": 400_000}).json()
    retenus = _lots_retenus(data)
    assert retenus, "les données de démonstration doivent offrir au moins un lot dans ces bornes"
    for lot_id in retenus:
        lot = lots[lot_id]
        assert 1000 <= lot.superficie_m2 <= 5000
        assert lot.prix_m2 is not None and lot.prix_m2 <= 120
        assert lot.superficie_m2 * lot.prix_m2 <= 400_000
    # Rien d'oublié : chaque lot qui respecte les bornes figure dans la réponse
    attendus = {i for i, lot in lots.items() if 1000 <= lot.superficie_m2 <= 5000 and lot.prix_m2 is not None
                and lot.prix_m2 <= 120 and lot.superficie_m2 * lot.prix_m2 <= 400_000}
    assert retenus == attendus


def test_un_lot_sans_prix_ne_passe_pas_un_critere_de_prix(db):
    zone = db.execute(select(Zone).where(Zone.visible.is_(True)).order_by(Zone.id)).scalars().first()
    lot = Lot(zone_id=zone.id, reference="ZZ-FILTRE-SANS-PRIX", superficie_m2=2500, prix_m2=None, statut="disponible")
    db.add(lot)
    db.flush()
    try:
        sans_critere = tools.filtre_carte(db)
        assert lot.id in _lots_retenus(sans_critere)  # proposé : visible sans critère de prix
        for critere in ({"prix_m2_max": 1_000_000}, {"budget_max": 1e12}):
            assert lot.id not in _lots_retenus(tools.filtre_carte(db, **critere)), critere
        assert lot.id in _lots_retenus(tools.filtre_carte(db, surface_min=2000, surface_max=3000))
    finally:
        db.rollback()


def test_statuts_choisis_seulement(client, db):
    data = client.get(URL, params={"statuts": "enchere"}).json()
    lots = {lot.id: lot for lot in _proposes(db)}
    assert _lots_retenus(data) == {i for i, lot in lots.items() if lot.statut == "enchere"}
    assert data["lots_reserves"] == 0
    deux = client.get(URL, params={"statuts": "reserve, disponible,disponible"}).json()
    assert _lots_retenus(deux) == {i for i, lot in lots.items() if lot.statut in {"reserve", "disponible"}}


def test_activite_interdite_ecarte_la_zone(client, db):
    data = client.get(URL, params={"secteur": "textile"}).json()
    retenues = {z["id"]: z for z in data["zones"]}
    zones_proposees = {lot.zone for lot in _proposes(db)}
    interdites = {z.id for z in zones_proposees if tools.zone_allows(z, "textile") is False}
    assert interdites, "les données de démonstration interdisent le textile dans au moins une zone"
    assert not interdites & retenues.keys()
    assert data["zones_activite_interdite"] == len(interdites)
    for zone in zones_proposees:
        permis = tools.zone_allows(zone, "textile")
        if permis is True:
            assert retenues[zone.id]["activite"] == "autorisee"
        elif permis is None:
            assert retenues[zone.id]["activite"] == "a_confirmer"
    assert data["zones_activite_a_confirmer"] == sum(1 for z in retenues.values() if z["activite"] == "a_confirmer")


def test_zone_sans_cahier_des_charges_activite_a_confirmer(db):
    zone_id = next(z["id"] for z in tools.filtre_carte(db, secteur="chimie")["zones"])
    db.execute(delete(ZoneActivite).where(ZoneActivite.zone_id == zone_id))
    db.flush()
    db.expire_all()
    try:
        # Sans cahier des charges dans la base, rien n'est présumé : ni écartée, ni « autorisée »
        for secteur in ("chimie", "textile", "agroalimentaire"):
            data = tools.filtre_carte(db, secteur=secteur)
            zone = next(z for z in data["zones"] if z["id"] == zone_id)
            assert zone["activite"] == "a_confirmer"
            assert data["zones_activite_a_confirmer"] >= 1
    finally:
        db.rollback()


def test_zone_non_publiee_absente(db):
    zone_id = tools.filtre_carte(db)["zones"][0]["id"]
    db.get(Zone, zone_id).visible = False
    db.flush()
    try:
        assert zone_id not in {z["id"] for z in tools.filtre_carte(db)["zones"]}
    finally:
        db.rollback()


@pytest.mark.parametrize("params", [
    {"secteur": "astrologie"},
    {"statuts": "vendu"},
    {"statuts": "disponible,indisponible"},
    {"statuts": " , "},
    {"surface_min": 5000, "surface_max": 1000},
    {"surface_min": -1},
    {"prix_m2_max": "abc"},
])
def test_parametres_refuses(client, params):
    assert client.get(URL, params=params).status_code == 422


def test_liste_des_activites_pour_le_filtre(client):
    secteurs = client.get("/api/dalila/zones").json()["secteurs"]
    assert {s["code"] for s in secteurs} == set(SECTEURS)
    assert [s["libelle"] for s in secteurs] == sorted(s["libelle"] for s in secteurs)
    assert all(s["libelle"] == SECTEURS[s["code"]][0] for s in secteurs)


def test_question_composee_par_les_filtres_comprise():
    """« Demander à Dalila avec ces critères » : la phrase composée par la carte est comprise telle quelle."""
    index = build_index([], [])
    p = parse("Je cherche un terrain de 1 000 à 5 000 m², pour une activité « Industries mécaniques », "
              "à 100 DT/m² au maximum, pour un budget de 500 000 DT au maximum, aux enchères.", "fr", index)
    assert (p.surface_min, p.surface_max, p.prix_m2_max, p.budget_max) == (1000, 5000, 100, 500_000)
    assert p.secteurs == ["mecanique"] and p.statut == "enchere" and "search" in p.intents
    for code, (libelle, _mots) in SECTEURS.items():
        assert parse(f"Je cherche un terrain pour une activité « {libelle} ».", "fr", index).secteurs == [code]


@pytest.mark.parametrize("texte, bornes", [
    ("Je cherche un terrain de 3 000 m² maximum.", (None, 3000)),
    ("Je cherche un terrain de 3 000 m² au maximum.", (None, 3000)),
    ("terrain de 2 000 m² au moins", (2000, None)),
    ("Je cherche un terrain d'au moins 2 000 m² et de 3 000 m² au maximum.", (2000, 3000)),
    ("I need a plot of 4000 m2 at most", (None, 4000)),
])
def test_borne_de_surface_apres_le_nombre(texte, bornes):
    """« 3 000 m² maximum » est un plafond, pas une cible à ± 20 / 50 %."""
    lang = "en" if texte.startswith("I ") else "fr"
    p = parse(texte, lang, build_index([], []))
    assert (p.surface_min, p.surface_max) == bornes
    assert p.surface_cible is None
