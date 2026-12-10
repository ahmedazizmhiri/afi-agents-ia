"""Données de DÉMONSTRATION pour Dalila.

⚠ Les zones « ZI Démo … », leurs lots, prix, distances, groupes de développement régional et taux d'aide sont
FICTIFS. Ils servent uniquement à démontrer le fonctionnement en l'absence de la base afi.sql dans ce dépôt
public. Le référentiel réel est chargé depuis afi.sql par `python -m app.dalila.import_afi` (docs/donnees-et-import.md).
Les gouvernorats (noms, coordonnées approximatives des chefs-lieux) et les organismes sont des données publiques.
"""
from __future__ import annotations

import json
import random
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .lexicon import COMMODITES, GOUVERNORATS
from .models import (Activite, ChatbotConnaissance, ChatbotSource, Commodite, Gouvernorat, Lot, Organisme, Procedure,
                     Zone, ZoneActivite, ZoneCommodite)

DEMO_MAJ = date(2026, 12, 1)

# Groupes de développement régional — PARAMÈTRE DE DÉMONSTRATION (à remplacer par la liste officielle)
GROUPES_ZDR_DEMO = {
    "zaghouan": 1, "beja": 1, "jendouba": 2, "kef": 2, "siliana": 2, "gabes": 1, "medenine": 1, "mahdia": 1,
    "kairouan": 2, "kasserine": 2, "sidi_bouzid": 2, "gafsa": 2, "tozeur": 2, "kebili": 2, "tataouine": 2,
}

# Activités (démo) : code, libellé, secteur, nuisance (0-3), sensible au voisinage
ACTIVITES = [
    ("huilerie", "Huilerie (huile d'olive)", "agroalimentaire", 1, False),
    ("conserverie", "Conserverie alimentaire", "agroalimentaire", 1, True),
    ("laiterie", "Laiterie et produits laitiers", "agroalimentaire", 1, True),
    ("biscuiterie", "Biscuiterie et confiserie", "agroalimentaire", 0, True),
    ("confection", "Confection textile", "textile", 0, False),
    ("delavage_teinture", "Délavage et teinture textile", "textile", 2, False),
    ("pieces_auto", "Pièces et composants automobiles", "mecanique", 1, False),
    ("cablage", "Câblage et faisceaux électriques", "electrique", 0, False),
    ("composants_electroniques", "Composants électroniques", "electrique", 0, True),
    ("injection_plastique", "Injection plastique", "plastique", 1, False),
    ("peintures", "Peintures et vernis", "chimie", 3, False),
    ("engrais", "Engrais et produits chimiques de base", "chimie", 3, False),
    ("medicaments", "Fabrication de médicaments", "pharmaceutique", 0, True),
    ("entrepot", "Entreposage et logistique", "logistique", 1, False),
    ("briqueterie", "Briqueterie", "materiaux", 3, False),
    ("marbre_carrelage", "Marbre et carrelage", "materiaux", 2, False),
    ("fonderie", "Fonderie", "metallurgie", 3, False),
    ("charpente_metallique", "Charpente métallique", "metallurgie", 2, False),
    ("emballage_carton", "Emballage carton", "emballage", 1, False),
    ("meubles", "Menuiserie et meubles", "bois", 1, False),
    ("chaussures", "Chaussures et maroquinerie", "cuir", 1, False),
    ("tannerie", "Tannerie", "cuir", 3, False),
    ("recyclage_plastique", "Recyclage du plastique", "recyclage", 2, False),
    ("logiciel", "Développement logiciel et services IT", "tic", 0, False),
]

# Zones de démonstration : code, nom, gouvernorat, décalage (dlat, dlon), superficie ha, prix de base DT/m²,
# secteurs autorisés, activités interdites, distances km (port, aeroport, autoroute, gare ; None = absent)
ZONES = [
    ("BZT-A", "ZI Démo Bizerte A", "bizerte", (-0.02, -0.12), 85, 85, ["mecanique", "electrique", "plastique", "logistique", "metallurgie", "emballage"], ["engrais", "tannerie"], (3, 65, 4, 6)),
    ("BAR-A", "ZI Démo Ben Arous A", "ben_arous", (-0.03, 0.02), 60, 120, ["mecanique", "electrique", "plastique", "logistique", "emballage", "pharmaceutique", "agroalimentaire", "tic"], ["fonderie", "briqueterie", "peintures", "engrais", "tannerie"], (12, 18, 2, 3)),
    ("NBL-A", "ZI Démo Nabeul A", "nabeul", (0.05, -0.12), 40, 70, ["agroalimentaire", "textile", "emballage", "bois"], ["fonderie", "engrais", "peintures"], (45, 50, 5, 2)),
    ("ZAG-A", "ZI Démo Zaghouan A", "zaghouan", (-0.08, -0.05), 120, 45, ["materiaux", "metallurgie", "mecanique", "recyclage", "logistique", "plastique"], [], (70, 60, 8, 10)),
    ("SOU-A", "ZI Démo Sousse A", "sousse", (0.04, -0.04), 90, 90, ["logistique", "mecanique", "electrique", "agroalimentaire", "plastique", "textile"], ["engrais", "tannerie"], (8, 15, 3, 4)),
    ("SOU-B", "ZI Démo Sousse B", "sousse", (0.20, -0.10), 150, 70, ["logistique", "mecanique", "electrique", "metallurgie", "materiaux"], [], (30, 12, 2, 9)),
    ("MON-A", "ZI Démo Monastir A", "monastir", (-0.06, -0.05), 55, 75, ["textile", "cuir", "emballage", "electrique"], ["fonderie", "engrais"], (20, 9, 10, 3)),
    ("SFX-A", "ZI Démo Sfax A", "sfax", (0.03, -0.06), 110, 65, ["agroalimentaire", "chimie", "metallurgie", "plastique", "logistique", "materiaux"], [], (6, 10, 6, 7)),
    ("SFX-B", "ZI Démo Sfax B", "sfax", (0.08, -0.10), 75, 55, ["agroalimentaire", "textile", "emballage", "logistique", "pharmaceutique", "tic"], ["fonderie", "engrais", "briqueterie", "tannerie"], (18, 14, 4, 12)),
    ("KAI-A", "ZI Démo Kairouan A", "kairouan", (-0.04, 0.03), 80, 30, ["agroalimentaire", "textile", "materiaux", "bois"], ["engrais"], (60, 55, 25, 4)),
    ("GAB-A", "ZI Démo Gabès A", "gabes", (0.03, -0.05), 140, 35, ["chimie", "materiaux", "metallurgie", "logistique", "agroalimentaire"], [], (5, 10, 8, 4)),
    ("BEJ-A", "ZI Démo Béja A", "beja", (0.03, 0.04), 45, 28, ["agroalimentaire", "cuir", "bois", "emballage"], ["fonderie", "engrais"], (100, 110, 5, 3)),
    ("KAS-A", "ZI Démo Kasserine A", "kasserine", (0.02, 0.05), 70, 15, ["textile", "materiaux", "agroalimentaire", "recyclage", "bois"], [], (200, 210, 120, 15)),
    ("MED-A", "ZI Démo Médenine A", "medenine", (0.05, 0.03), 65, 25, ["agroalimentaire", "logistique", "materiaux", "tic"], ["engrais"], (30, 25, 60, None)),
]

# Occupants (lots vendus) pour démontrer l'alerte de voisinage
OCCUPANTS = {"GAB-A": ["engrais", "briqueterie"], "SFX-A": ["fonderie", "huilerie"], "ZAG-A": ["fonderie"],
             "SOU-B": ["charpente_metallique"], "BZT-A": ["pieces_auto"], "KAI-A": ["confection"]}

SURFACES = [1000, 1500, 2000, 2500, 3000, 3500, 4000, 5000, 6000, 8000, 10000, 12000, 15000, 20000]

PROCEDURES = [
    ("ACQ", {"fr": "Acquisition d'un lot", "en": "Acquiring a plot", "ar": "اقتناء مقسم", "de": "Erwerb eines Grundstücks", "tr": "Arsa edinimi"},
     "Projet compatible avec le cahier des charges de la zone ; lot au statut « disponible ».\n"
     "Étapes (indicatives, à confirmer par l'AFI) : 1) dépôt de la demande d'acquisition et du dossier du projet ; "
     "2) examen du dossier et de la compatibilité de l'activité avec la zone ; 3) décision d'attribution notifiée "
     "au promoteur ; 4) paiement selon les modalités fixées par l'AFI ; 5) signature du contrat de vente.",
     ["Demande d'acquisition adressée à l'AFI", "Fiche de présentation du projet (activité, emplois, investissement)",
      "Attestation de déclaration d'investissement (le cas échéant)", "Statuts et extrait du registre national des entreprises"],
     None, "Siège de l'AFI ou direction régionale compétente (à confirmer)", True),
    ("ENCH", {"fr": "Vente aux enchères", "en": "Auction sale", "ar": "البيع بالمزاد العلني", "de": "Versteigerung", "tr": "Açık artırma ile satış"},
     "Participation ouverte selon le règlement de la vente publié avec l'avis ; respect de la date limite de dépôt.",
     ["Offre sous pli fermé selon le modèle de l'avis", "Caution de participation (montant fixé par l'avis)", "Pièces d'identité de l'entreprise"],
     None, "Selon l'avis de vente aux enchères", True),
    ("ATT_FONC", {"fr": "Attestation de situation foncière", "en": "Land status certificate", "ar": "شهادة في الوضعية العقارية", "de": "Bescheinigung über die Grundstückssituation", "tr": "Arsa durum belgesi"},
     None, None, None, None, True),
    ("ATT_HYPO", {"fr": "Attestation d'insertion d'hypothèque", "en": "Mortgage registration certificate", "ar": "شهادة في ترسيم رهن", "de": "Bescheinigung über die Eintragung einer Hypothek", "tr": "İpotek tescil belgesi"},
     None, None, None, None, True),
    ("ATT_MAIN", {"fr": "Attestation de mainlevée", "en": "Mortgage release certificate", "ar": "شهادة في رفع اليد", "de": "Löschungsbewilligung", "tr": "İpotek fek belgesi"},
     None, ["Demande écrite", "Justificatif de remboursement délivré par l'organisme créancier"], None, None, True),
    ("ACTE", {"fr": "Acte de précision ou contrat final", "en": "Deed of precision or final contract", "ar": "عقد التدقيق أو العقد النهائي", "de": "Präzisierungsurkunde oder Endvertrag", "tr": "Tavzih senedi veya nihai sözleşme"},
     "Réalisation du programme d'investissement conformément au cahier des charges (à confirmer).", None, None, None, True),
    ("AUT_VENTE", {"fr": "Autorisation de vente", "en": "Authorization to sell", "ar": "ترخيص في البيع", "de": "Verkaufsgenehmigung", "tr": "Satış izni"},
     None, None, None, None, True),
    ("COPIE", {"fr": "Copie conforme", "en": "Certified true copy", "ar": "نسخة مطابقة للأصل", "de": "Beglaubigte Kopie", "tr": "Aslı gibidir onaylı suret"},
     None, ["Demande écrite précisant le document concerné"], None, None, True),
]

ORGANISMES = [
    ("AFI", "Agence Foncière Industrielle", "Aménagement et commercialisation des zones industrielles ; procédures foncières (acquisition, attestations, actes).",
     ["*"], ["terrain", "lot", "zone", "procedure"], "https://www.afi.nat.tn"),
    ("APII", "Agence de Promotion de l'Industrie et de l'Innovation", "Accompagnement des promoteurs industriels et de services liés ; déclaration d'investissement ; information sur les incitations.",
     ["agroalimentaire", "textile", "mecanique", "electrique", "plastique", "chimie", "pharmaceutique", "materiaux", "metallurgie", "emballage", "bois", "cuir", "recyclage"],
     ["incitations", "declaration", "creation"], "https://www.tunisieindustrie.nat.tn"),
    ("APIA", "Agence de Promotion des Investissements Agricoles", "Promotion et accompagnement des investissements agricoles et de pêche.",
     ["agriculture", "peche"], ["agricole"], "https://www.apia.com.tn"),
    ("TIA", "Instance Tunisienne de l'Investissement", "Accompagnement des grands projets d'investissement.",
     [], ["grand projet"], "https://www.tia.gov.tn"),
    ("FIPA", "Agence de Promotion de l'Investissement Extérieur (FIPA-Tunisia)", "Information et accompagnement des investisseurs étrangers.",
     [], ["etranger", "international"], "https://www.investintunisia.tn"),
]

SOURCES = [
    ("https://www.afi.nat.tn", "Site officiel de l'AFI", False),
    ("https://www.tunisieindustrie.nat.tn", "Portail de l'industrie tunisienne (APII)", False),
    ("https://www.investintunisia.tn", "FIPA-Tunisia", False),
]


def _demo_source(db: Session) -> ChatbotSource:
    src = db.execute(select(ChatbotSource).where(ChatbotSource.url == "demo://donnees-de-demonstration")).scalar_one_or_none()
    if src is None:
        src = ChatbotSource(url="demo://donnees-de-demonstration", titre="Données de démonstration (fictives)", type="url",
                            active=False, contenu="Jeu de démonstration du prototype Dalila.", dernier_statut="ok", version=1)
        db.add(src)
        db.flush()
    return src


def seed(db: Session) -> None:
    """Base vide : données publiques (gouvernorats, commodités, organismes) puis référentiel de démonstration."""
    if db.execute(select(func.count()).select_from(Gouvernorat)).scalar_one() > 0:
        return
    seed_base(db, groupes_zdr=GROUPES_ZDR_DEMO)
    seed_demo(db)
    db.commit()


def seed_base(db: Session, groupes_zdr: dict[str, int] | None = None) -> None:
    """Données publiques communes à la démonstration et au référentiel réel (sans zones ni lots)."""
    groupes_zdr = groupes_zdr or {}
    for i, (code, fr, ar, en, lat, lon, _variants) in enumerate(GOUVERNORATS, start=1):
        db.add(Gouvernorat(id=i, code=code, nom_fr=fr, nom_ar=ar, nom_en=en, lat=lat, lon=lon,
                           groupe_zdr=groupes_zdr.get(code)))
    for i, (code, (label, _syns)) in enumerate(COMMODITES.items(), start=1):
        db.add(Commodite(id=i, code=code, libelle_fr=label))
    for i, (code, label, secteur, nuisance, sensible) in enumerate(ACTIVITES, start=1):
        db.add(Activite(id=i, code=code, libelle_fr=label, secteur=secteur, nuisance=nuisance, sensible=sensible))
    for code, nom, mission, secteurs, themes, url in ORGANISMES:
        db.add(Organisme(code=code, nom=nom, mission_fr=mission, secteurs_json=json.dumps(secteurs),
                         themes_json=json.dumps(themes, ensure_ascii=False), url=url))
    for url, titre, active in SOURCES:
        db.add(ChatbotSource(url=url, titre=titre, type="url", active=active))
    db.flush()


def seed_demo(db: Session) -> None:
    """Référentiel FICTIF : zones « ZI Démo … », lots, procédures et fiches de connaissance de démonstration."""
    rng = random.Random(2026)
    govs = {g.code: g for g in db.execute(select(Gouvernorat)).scalars()}
    commodites = {c.code: c for c in db.execute(select(Commodite)).scalars()}
    activites = {a.code: a for a in db.execute(select(Activite)).scalars()}

    lot_id = 1
    for zid, (zcode, name, gov, (dlat, dlon), ha, base_price, secteurs, interdites, dist) in enumerate(ZONES, start=1):
        g = govs[gov]
        zone = Zone(id=zid, nom=name, gouvernorat_id=g.id, lat=round(g.lat + dlat, 4), lon=round(g.lon + dlon, 4),
                    superficie_ha=ha, demo=True,
                    description=f"Zone fictive de démonstration ({g.nom_fr}).", cahier_charges_url=None)
        db.add(zone)
        for code, km in zip(("port", "aeroport", "autoroute", "gare"), dist):
            db.add(ZoneCommodite(zone_id=zid, commodite_id=commodites[code].id, distance_km=km, disponible=km is not None))
        for code in ("eau", "electricite", "assainissement", "voirie", "eclairage"):
            db.add(ZoneCommodite(zone_id=zid, commodite_id=commodites[code].id, distance_km=0, disponible=True))
        if base_price >= 55:
            db.add(ZoneCommodite(zone_id=zid, commodite_id=commodites["gaz"].id, distance_km=0, disponible=True))
            db.add(ZoneCommodite(zone_id=zid, commodite_id=commodites["fibre"].id, distance_km=0, disponible=True))
        for code, act in activites.items():
            statut = "autorisee" if act.secteur in secteurs and code not in interdites else "interdite"
            db.add(ZoneActivite(zone_id=zid, activite_id=act.id, statut=statut))

        n_lots = 4 if zcode not in {"SFX-A", "SOU-A", "GAB-A"} else 6
        occupants = list(OCCUPANTS.get(zcode, []))
        for n in range(1, n_lots + 1):
            surface = rng.choice(SURFACES)
            prix = base_price + rng.choice([-8, -5, -3, 0, 0, 2, 4, 6, 10])
            statut = rng.choices(["disponible", "reserve", "enchere"], weights=[7, 2, 1])[0]
            activite_id = None
            if occupants:
                statut = "vendu"
                activite_id = activites[occupants.pop(0)].id
            lot = Lot(id=lot_id, zone_id=zid, reference=f"{zcode}-L{n:02d}", superficie_m2=surface, prix_m2=prix,
                      statut=statut, activite_id=activite_id, maj=DEMO_MAJ)
            if statut == "enchere":
                lot.mise_a_prix = round(surface * prix * 0.9 / 1000) * 1000
                lot.date_limite_depot = date(2027, 1, 15 + (lot_id % 10))
            db.add(lot)
            lot_id += 1

    for code, titres, conditions, pieces, frais, lieu, demo in PROCEDURES:
        db.add(Procedure(code=code, titres_json=json.dumps(titres, ensure_ascii=False), conditions=conditions,
                         pieces_json=json.dumps(pieces, ensure_ascii=False) if pieces is not None else None,
                         frais=frais, lieu_depot=lieu, source="Données de démonstration — à remplacer par la fiche officielle AFI",
                         lien=None, maj=DEMO_MAJ, demo=demo))

    demo_src = _demo_source(db)

    connaissances = [
        ("statuts_lots", "statut,disponible,reserve,enchere,vendu",
         "Un lot peut être « disponible » (acquisition possible), « réservé » (une demande est en cours d'instruction) ou "
         "« en vente aux enchères » (attribution selon l'avis de vente). Les lots vendus ne sont pas proposés."),
        ("prix_m2", "prix,m2,variation,pourquoi",
         "Le prix au m² dépend de la zone et du lot (emplacement, viabilisation). Dalila affiche uniquement les prix "
         "enregistrés dans le référentiel AFI, sans estimation."),
    ]
    for theme, mots, reponse in connaissances:
        db.add(ChatbotConnaissance(theme=theme, mots_cles=mots, langue="fr", reponse=reponse, source_id=demo_src.id, valide=True))
    db.flush()
