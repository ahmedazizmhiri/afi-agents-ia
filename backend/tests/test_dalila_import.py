"""Import du référentiel AFI (export phpMyAdmin) et réponses de Dalila sur ces données.

Toutes les données viennent de tests/data/afi_mini.sql : un export FICTIF (codes de zone 9000xx, noms, acquéreurs
et questions inventés) qui reproduit la structure de la base de l'AFI. Aucune donnée réelle n'est dans le dépôt.
"""
from __future__ import annotations

import json
import uuid
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core import db as core_db
from app.core.sqldump import iter_tables, load
from app.dalila import agent, import_afi, tools
from app.dalila.models import ChatbotConnaissance, ChatbotLog, ChatbotSource, Lot, Procedure, Zone
from app.dalila.nlu import build_index, parse

DUMP = Path(__file__).parent / "data" / "afi_mini.sql"


# ---------------------------------------------------------------------------------------------------------
# Lecture de l'export
# ---------------------------------------------------------------------------------------------------------
def test_sqldump_lit_valeurs_et_echappements():
    sql = ("CREATE TABLE `t` (`a` int, `b` text, `c` double);\n"
           "INSERT INTO `t` (`a`, `b`, `c`) VALUES\n(1, 'l\\'usine', 2.5),\n(2, 'l''atelier; (x)', NULL),\n"
           "(3, 'ligne\\nsuivante', -4);\n"
           "INSERT INTO `t` (`a`, `b`, `c`) VALUES (4, '', 0);\n")
    blocs = list(iter_tables(sql))
    assert [table for table, _rows in blocs] == ["t", "t"]  # un bloc par INSERT, dans l'ordre du fichier
    assert blocs[0][1] == [{"a": 1, "b": "l'usine", "c": 2.5}, {"a": 2, "b": "l'atelier; (x)", "c": None},
                           {"a": 3, "b": "ligne\nsuivante", "c": -4}]
    assert blocs[1][1] == [{"a": 4, "b": "", "c": 0}]


def test_export_fictif_lisible():
    tables = load(DUMP)
    assert {"zones", "lots", "lots_kml", "zone_commodites", "chatbot_connaissances", "chatbot_sources"} <= set(tables)
    assert tables["lots"][2]["LOT_PROMOTEUR"] == "SOCIETE FICTIVE D'ESSAI SARL"


# ---------------------------------------------------------------------------------------------------------
# Correspondances
# ---------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("row, statut", [
    ({"LOT_ETAPE": 1, "LOT_NATURE": 1}, "disponible"),
    ({"LOT_ETAPE": 1, "LOT_NATURE": 2}, "indisponible"),  # lot non industriel (équipement, service…)
    ({"LOT_ETAPE": 2, "LOT_NATURE": 1}, "reserve"),
    ({"LOT_ETAPE": 3, "LOT_NATURE": 1}, "vendu"),
    ({"LOT_ETAPE": 5, "LOT_NATURE": 1, "LOT_PROMOTEUR": "X"}, "vendu"),  # étape inconnue + acquéreur
    ({"LOT_ETAPE": 5, "LOT_NATURE": 1, "LOT_CONTRAT_DATE": "2020-01-01"}, "vendu"),
    ({"LOT_ETAPE": 5, "LOT_NATURE": 1}, "indisponible"),
    # Étape 1 = proposé à la vente, même si un ancien acquéreur reste inscrit (hypothèse à confirmer par l'AFI)
    ({"LOT_ETAPE": 1, "LOT_NATURE": 1, "LOT_PROMOTEUR": "X"}, "disponible"),
])
def test_statut_lot(row, statut):
    assert import_afi.statut_lot(row) == statut


def test_reference_nom_et_contour():
    assert import_afi.reference_lot("900001", " 12 b ", 7) == "900001-12B"
    assert import_afi.reference_lot("900001", "lot n°?", 7) == "900001-ID7"
    assert import_afi.nom_affiche("ZONE ALPHA II") == "Zone Alpha II"
    assert import_afi.nom_affiche("EL Waha tranche 2") == "El Waha tranche 2"
    assert import_afi.nom_affiche("ZI FICTIVE BETA") == "ZI Fictive Beta"  # sigle conservé
    ring = import_afi.anneau("10.6,35.8,0 10.61,35.8,0 10.61,35.81,0")
    assert ring[0] == ring[-1] and len(ring) == 4  # anneau fermé
    assert import_afi.anneau("2.35,48.85,0 2.36,48.85,0 2.36,48.86,0") is None  # hors Tunisie


# ---------------------------------------------------------------------------------------------------------
# Import dans une base isolée
# ---------------------------------------------------------------------------------------------------------
@pytest.fixture(scope="module")
def base_importee(tmp_path_factory, client):  # noqa: ARG001 - client : l'application est configurée
    path = tmp_path_factory.mktemp("import") / "afi_mini.db"
    eng = create_engine(f"sqlite:///{path.as_posix()}")
    core_db.create_all(eng)
    with Session(eng) as s:
        rapport = import_afi.importer(s, load(DUMP))
        s.commit()
    agent.invalidate_index()
    yield eng, rapport
    agent.invalidate_index()
    eng.dispose()


@pytest.fixture()
def sdb(base_importee):
    eng, _rapport = base_importee
    agent.invalidate_index()
    with Session(eng) as s:
        yield s
        s.rollback()
    agent.invalidate_index()


def test_import_compteurs_et_anomalies(base_importee):
    _eng, rapport = base_importee
    c = rapport.compteurs
    assert c["zones"] == 5 and c["zones_publiees"] == 4  # zone 900005 ignorée (gouvernorat inconnu), 900004 cachée
    assert (c["lots"], c["lots_disponible"], c["lots_reserve"], c["lots_vendu"], c["lots_indisponible"]) == (10, 6, 1, 2, 1)
    assert c["lots_sans_surface"] == 1 and c["lots_sans_zone"] == 1
    assert c["lots_avec_contour"] == 2 and c["contours_illisibles"] == 1
    texte = " ".join(rapport.anomalies)
    assert "900005" in texte and "2022" in texte and "999999" in texte
    assert rapport.hypotheses  # correspondances à faire confirmer par l'AFI


def test_import_zones_lots_et_reseaux(sdb):
    alpha = sdb.execute(select(Zone).where(Zone.code_afi == "900001")).scalar_one()
    beta = sdb.execute(select(Zone).where(Zone.code_afi == "900002")).scalar_one()
    assert alpha.nom == "ZI Fictive Alpha" and alpha.nom_ar == "ألفا التجريبية" and not alpha.demo
    assert alpha.dev_regional is False and beta.dev_regional is True
    assert json.loads(alpha.geometrie)["type"] == "Polygon" and beta.geometrie is None
    gamma = sdb.execute(select(Zone).where(Zone.code_afi == "900006")).scalar_one()
    assert gamma.visible and all(lot.prix_m2 is None for lot in gamma.lots)  # prix 2022 DT/m² écarté
    lot1 = sdb.execute(select(Lot).where(Lot.reference == "900001-1")).scalar_one()
    assert lot1.statut == "disponible" and lot1.prix_m2 == 100 and json.loads(lot1.geometrie)["type"] == "Polygon"
    sousse = sdb.execute(select(Zone).where(Zone.code_afi == "900003")).scalar_one()
    assert sousse.lots[0].prix_m2 is None  # prix 0 = non communiqué
    fact = tools.zone_fact(sdb, beta)
    assert fact.capacites == {"eau": "40 m³/j/ha"}  # pression de gaz 0 : réseau absent
    assert tools.zone_fact(sdb, alpha).capacites == {"electricite": "100 kVA/ha"}


def test_import_ne_reprend_aucune_donnee_personnelle(sdb):
    dump = DUMP.read_text(encoding="utf-8")
    assert "SOCIETE FICTIVE" in dump and "Foulen" in dump  # présents dans l'export…
    contenu = " ".join(
        [z.nom + " " + (z.description or "") for z in sdb.execute(select(Zone)).scalars()]
        + [f"{lot.reference} {lot.numero}" for lot in sdb.execute(select(Lot)).scalars()]
        + [k.reponse + k.mots_cles for k in sdb.execute(select(ChatbotConnaissance)).scalars()])
    assert "FICTIVE D'ESSAI" not in contenu and "PROJET FICTIF" not in contenu and "ACQUEREUR" not in contenu
    assert sdb.scalar(select(func.count(ChatbotLog.id))) == 0  # … mais ni acquéreurs ni questions des visiteurs


def test_import_procedures_connaissances_sources(sdb):
    acq = sdb.execute(select(Procedure).where(Procedure.code == "ACQ")).scalar_one()
    assert "Étapes fictives" in acq.conditions and acq.frais == "50 DT" and not acq.demo
    assert acq.lien == "https://www.exemple.tn/services/" and "Nos services" in acq.source
    copie = sdb.execute(select(Procedure).where(Procedure.code == "COPIE")).scalar_one()
    assert copie.frais == "15 DT par copie"
    sans_fiche = sdb.execute(select(Procedure).where(Procedure.code == "ATT_HYPO")).scalar_one()
    assert sans_fiche.conditions is None  # aucune fiche : « information non disponible », rien d'inventé
    assert sdb.scalar(select(func.count(ChatbotConnaissance.id))) == 4  # fiche désactivée écartée
    urls = [s.url for s in sdb.execute(select(ChatbotSource)).scalars()]
    assert urls.count("https://www.exemple.tn/page-1") == 1 and not any(u.startswith("ftp") for u in urls)
    assert not any(u.startswith(("demo://", "interne://")) for u in urls)


# ---------------------------------------------------------------------------------------------------------
# Dalila sur le référentiel importé
# ---------------------------------------------------------------------------------------------------------
def ask(sdb, message: str, lang: str | None = "fr") -> dict:
    out = agent.respond(sdb, message, [], lang, {"session_id": uuid.uuid4().hex})
    sdb.flush()
    return out


def test_dalila_reponses_sans_mention_demo(sdb):
    assert tools.donnees_demo(sdb) is False
    out = ask(sdb, "Zones disponibles ?")
    assert out["action"] == "liste_zones" and out["demo"] is False
    assert "ZI Fictive Alpha" in out["message"] and "Beta Extention" in out["message"]
    assert "Zone Cachee" not in out["message"] and "Gamma" not in out["message"]  # cachée ; sans lot proposé
    assert "démonstration" not in out["message"]


def test_dalila_zone_subventionnee(sdb):
    out = ask(sdb, "un terrain dans une zone subventionnée svp")
    assert out["action"] == "recherche"
    assert "Beta Extention" in out["message"] and "Alpha" not in out["message"]
    assert "zone de développement régional" in out["message"]


def test_dalila_lieu_homonyme_du_gouvernorat(sdb):
    out = ask(sdb, "terrain à Sousse")
    assert "ZI Fictive Alpha" in out["message"]  # « Sousse » = le gouvernorat, pas seulement la zone homonyme


def test_dalila_fiche_compatibilite_avantages(sdb):
    fiche = ask(sdb, "fiche de la zone Beta Extention")
    assert fiche["action"] == "fiche_zone"
    assert "Zone de développement régional : oui" in fiche["message"] and "eau 40 m³/j/ha" in fiche["message"]
    compat = ask(sdb, "Puis-je installer une usine textile à Beta Extention ?")
    assert "n'est pas encore dans mes données" in compat["message"]  # cahier des charges absent : rien n'est présumé
    avantages = ask(sdb, "quels avantages à Béja ?")
    assert "zones de développement régional" in avantages["message"] and "Beta Extention" in avantages["message"]
    assert "%" not in avantages["message"]  # aucun taux inventé
    assert any("tia.gov.tn" in (s.get("lien") or "") for s in avantages["sources"])


def test_dalila_lots_par_reference_et_numero(sdb):
    vendu = ask(sdb, "lot 900001-3")
    assert vendu["action"] == "fiche_lot" and "vendu" in vendu["message"]
    assert "100 DT/m²" not in vendu["message"]  # pas de prix affiché pour un lot vendu
    par_numero = ask(sdb, "lot 10 beta extention")
    assert par_numero["action"] == "fiche_lot" and "900002-10" in par_numero["message"]
    inconnu = ask(sdb, "lot 77 beta extention")
    assert "Je ne trouve pas ce lot" in inconnu["message"]


def test_dalila_connaissances_reelles(sdb):
    contact = ask(sdb, "comment contacter l'AFI ?")
    assert contact["action"] == "contact" and "00 000 000" in contact["message"]
    about = ask(sdb, "c'est quoi l'AFI ?")
    assert "Présentation fictive" in about["message"]
    proc = ask(sdb, "combien coûte une copie conforme du contrat ?")
    assert "15 DT par copie" in proc["message"]


def test_api_carte_contours_et_statuts(client, base_importee):
    from app.main import app

    eng, _rapport = base_importee

    def override():
        with Session(eng) as s:
            yield s

    app.dependency_overrides[core_db.get_db] = override
    try:
        zones = client.get("/api/dalila/zones").json()
        assert zones["demo"] is False
        alpha = next(f for f in zones["features"] if f["properties"]["nom"] == "ZI Fictive Alpha")
        assert alpha["properties"]["contour"]["type"] == "Polygon" and alpha["properties"]["dev_regional"] is False
        assert alpha["properties"]["surface_min"] == 1200
        lots = client.get(f"/api/dalila/zones/{alpha['properties']['id']}/lots").json()
        by_ref = {f["properties"]["reference"]: f for f in lots["features"]}
        assert by_ref["900001-1"]["geometry"]["type"] == "Polygon" and by_ref["900001-1"]["properties"]["prix_m2"] == 100
        assert "prix_m2" not in by_ref["900001-3"]["properties"]  # vendu : contour du plan, sans prix
        assert by_ref["900001-2"]["properties"]["position_indicative"] is True  # réservé sans contour
        assert "900001-4" not in by_ref  # indisponible sans contour : rien à montrer
        sold_id = by_ref["900001-3"]["properties"]["id"]
        assert client.get(f"/api/dalila/lots/{sold_id}").status_code == 404
        assert lots["zone"]["contour"]["type"] == "Polygon"
    finally:
        app.dependency_overrides.pop(core_db.get_db, None)
        agent.invalidate_index()


def test_api_carte_demo_signalee(client):
    zones = client.get("/api/dalila/zones").json()
    assert zones["demo"] is True and all(f["properties"]["contour"] is None for f in zones["features"])


# ---------------------------------------------------------------------------------------------------------
# Compréhension des noms et références du référentiel
# ---------------------------------------------------------------------------------------------------------
# Noms inventés qui reproduisent les formes des noms de zones réels (homonyme d'un gouvernorat, gouvernorat + lieu,
# numéro romain ou arabe, article « El », nom transcrit de plusieurs façons)
INDEX = build_index([(1, "Kasserine", "القصرين"), (2, "Beja Ennakhla", "باجة النخلة"), (3, "Sousse I", "سوسة 1"),
                     (4, "El Waha", "الواحة"), (5, "Zitouna 2", "الزيتونة 2"), (6, "Selmane", "سلمان"),
                     (7, "El Kef Nord", "الكاف الشمالية")])


@pytest.mark.parametrize("text, govs, zones", [
    ("terrain à Kasserine", ["kasserine"], []),  # nom de zone = nom du gouvernorat : le gouvernorat
    ("lot dans la ZI Kasserine", [], [1]),
    ("مقسم في القصرين", ["kasserine"], []),
    ("je veux un lot à Ennakhla", [], [2]),
    ("in Sousse I want a plot", ["sousse"], []),  # « I » anglais, pas le numéro de zone
    ("lots à Sousse 1", [], [3]),
    ("zone Sousse I", [], [3]),
    ("les lots de la zone waha", [], [4]),
    ("ZITOUNA2", [], [5]),
    ("salmene", [], [6]),  # transcription approximative
    ("أرض في سلمان", [], [6]),
    ("Kef", ["kef"], []),
])
def test_noms_de_zones(text, govs, zones):
    p = parse(text, "fr", INDEX)
    assert p.gouvernorats == govs and p.zones == zones


def test_references_et_numeros_de_lots():
    assert parse("fiche du lot 900001-20.", "fr", INDEX).lots == ["900001-20"]
    assert parse("compare 90001-42:2 et 900003-a12", "fr", INDEX).lots == ["90001-42:2", "900003-A12"]
    assert parse("lot SFX-A-L01", "fr", INDEX).intents == ["lot_info"]
    p = parse("lot 20 kef nord", "fr", INDEX)
    assert p.zones == [7] and p.lot_numeros == ["20"] and p.intents == ["lot_info"] and p.surface_cible is None
    p = parse("lots à Sousse 2 de 1500 m2", "fr", build_index([(9, "Sousse II", None)]))
    assert p.zones == [9] and p.surface_cible == 1500  # le « 2 » du nom n'est pas une surface


@pytest.mark.parametrize("text, intent", [
    ("Zones disponibles ?", "zones_list"), ("المناطق المتاحة؟", "zones_list"), ("Available zones?", "zones_list"),
    ("Prix des lots ?", "zones_list"), ("c'est quoi l'AFI ?", "about"), ("les enchers en cours", "search"),
    ("chnowa el wra9 elli lazmin bech nechri ma9sem?", "procedure"),
])
def test_intentions_usage_reel(text, intent):
    assert parse(text, "fr", INDEX).intents[0] == intent


def test_zone_subventionnee_est_un_critere():
    p = parse("un terrain dans une zone subventionnée svp", "fr", INDEX)
    assert p.zdr and p.intents == ["search"]
