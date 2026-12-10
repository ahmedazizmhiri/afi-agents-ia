"""Données de DÉMONSTRATION de l'agent Marchés publics : marchés fictifs et anonymisés + métadonnées juridiques.

Aucune donnée réelle : objets, montants, sociétés et dates sont inventés pour la démonstration. Les textes
juridiques sont enregistrés par leurs métadonnées seulement (aucun article n'est reproduit ni inventé).
"""
from __future__ import annotations

from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core import audit
from . import legal
from .models import DocumentJuridique, Marche, MarcheEvenement, PlanLigne, ProjetDocument
from .projets import draft_content, statut_initial
from .rules import delay_rules_base, thresholds_config

D = date


def _ev(type_: str, d: date, **kw) -> MarcheEvenement:
    return MarcheEvenement(type=type_, date=d, cree_par="seed-demo", **kw)


def _markets() -> list[Marche]:
    m1 = Marche(
        reference="AO-2026-01", objet="Travaux d'aménagement — Zone démo A (voirie et réseaux)", nature="travaux",
        procedure="appel_offres", direction="DT", confidentialite=1, phase="execution_cloture",
        estimation_ttc=2_400_000, montant_attribue_ttc=2_280_000, montant_engage=2_280_000, montant_paye=1_140_000,
        montant_attribue_ht=1_915_966.387, attributaire="Entreprise démo Alpha",
        commission="Commission de contrôle compétente (démo)",
        date_insertion_tuneps=D(2025, 11, 3), date_ouverture=D(2025, 12, 15), delai_execution_jours=240,
        penalite_denominateur_jour=1000, penalite_plafond_pct=5.0, statut_approbation="approuvé",
        responsable="Chef de projet DT (démo)", demo=True,
        evenements=[
            _ev("os_commencement", D(2026, 3, 2), piece_reference="OS n°1 (démo)", piece_date=D(2026, 3, 2),
                piece_validee=True, piece_validee_par="seed-demo"),
            _ev("suspension", D(2026, 6, 15), date_fin=D(2026, 7, 15), piece_reference="OS d'arrêt n°2 (démo)",
                piece_date=D(2026, 6, 15), piece_validee=True, piece_validee_par="seed-demo",
                commentaire="Intempéries (démo) — reprise par OS n°3"),
            _ev("avenant", D(2026, 9, 10), montant=182_400, piece_reference="Avenant n°1 (démo)",
                piece_date=D(2026, 9, 10), piece_validee=True, piece_validee_par="seed-demo"),
            _ev("ordre_paiement", D(2026, 11, 30), montant=380_000, piece_reference="OP 2026-118 (démo)",
                piece_date=D(2026, 11, 30), piece_validee=True, piece_validee_par="seed-demo"),
            _ev("situation_travaux", D(2026, 12, 1), piece_reference="Situation n°7 (démo)", piece_date=D(2026, 12, 1),
                piece_validee=True, piece_validee_par="seed-demo"),
        ],
    )
    m2 = Marche(
        reference="AO-2026-02", objet="Fourniture d'équipements de bureau — Siège (démo)", nature="fournitures",
        procedure="appel_offres", direction="DAF", confidentialite=2, phase="controle",
        estimation_ttc=640_000, montant_attribue_ttc=None, attributaire=None,
        commission="Commission de contrôle compétente (démo)", date_insertion_tuneps=D(2026, 8, 20),
        date_ouverture=D(2026, 9, 25), demo=True,
        evenements=[
            _ev("ouverture_plis", D(2026, 9, 25)),
            _ev("dossier_complet_commission", D(2026, 11, 22), piece_reference="Bordereau de transmission (démo)",
                piece_date=D(2026, 11, 22), piece_validee=True, piece_validee_par="seed-demo"),
        ],
    )
    m3 = Marche(
        reference="CS-2026-03", objet="Études géotechniques — Zone démo B", nature="etudes",
        categorie_seuil="etudes_autres", procedure="simplifiee", direction="DT", confidentialite=1,
        phase="reception_pv", estimation_ttc=180_000, commission="Commission d'achats spécifique (démo)",
        date_insertion_tuneps=D(2026, 11, 20), date_ouverture=D(2026, 12, 16), demo=True,
        evenements=[_ev("publication", D(2026, 11, 20))],
    )
    m4 = Marche(
        reference="AO-2026-04", objet="Réseau d'assainissement — Zone démo C", nature="travaux",
        procedure="appel_offres", direction="DT", confidentialite=1, phase="execution_cloture",
        estimation_ttc=1_500_000, montant_attribue_ttc=1_420_000, montant_engage=1_420_000, montant_paye=1_349_000,
        montant_attribue_ht=1_193_277.311, montant_final_ht=1_193_277.311, attributaire="Entreprise démo Beta",
        delai_execution_jours=300, penalite_denominateur_jour=600, penalite_plafond_pct=5.0,
        statut_approbation="approuvé", demo=True,
        evenements=[
            _ev("os_commencement", D(2025, 6, 2), piece_reference="OS n°1 (démo)", piece_date=D(2025, 6, 2),
                piece_validee=True, piece_validee_par="seed-demo"),
            _ev("reception_provisoire", D(2026, 3, 25), piece_reference="PV réception provisoire (démo)",
                piece_date=D(2026, 3, 25), piece_validee=True, piece_validee_par="seed-demo"),
            _ev("reception_definitive", D(2026, 9, 20), piece_reference="PV réception définitive (démo)",
                piece_date=D(2026, 9, 20), piece_validee=True, piece_validee_par="seed-demo"),
        ],
    )
    m5 = Marche(
        reference="AO-2026-05", objet="Prestations de gardiennage — Zones démo (lot unique)", nature="services",
        procedure="appel_offres", direction="DAF", confidentialite=1, phase="evaluation", estimation_ttc=420_000,
        commission="Commission d'évaluation des offres (démo)", date_insertion_tuneps=D(2026, 10, 15),
        date_ouverture=D(2026, 11, 30), demo=True,
        evenements=[_ev("ouverture_plis", D(2026, 11, 30), piece_reference="PV d'ouverture (démo)",
                        piece_date=D(2026, 11, 30), piece_validee=True, piece_validee_par="seed-demo")],
    )
    m6 = Marche(
        reference="CS-2026-06", objet="Fourniture de matériel informatique (démo)", nature="informatique",
        categorie_seuil="etudes_fournitures_informatiques", procedure="simplifiee", direction="DAF",
        confidentialite=1, phase="publicite", estimation_ttc=320_000,
        commission="Commission d'achats spécifique (démo)", date_insertion_tuneps=D(2026, 12, 1),
        date_ouverture=D(2026, 12, 28), demo=True,
        evenements=[_ev("publication", D(2026, 12, 1))],
    )
    m7 = Marche(
        reference="AO-2027-07", objet="Étude de faisabilité — Extension zone démo D", nature="etudes",
        procedure="appel_offres", direction="DT", confidentialite=1, phase="programmation", estimation_ttc=450_000,
        demo=True,
    )
    m8 = Marche(
        reference="AO-2026-08", objet="Travaux de clôture — Zone démo E", nature="travaux", procedure="appel_offres",
        direction="DT", confidentialite=3, phase="signature", estimation_ttc=650_000, montant_attribue_ttc=610_000,
        attributaire="Entreprise démo Gamma", statut_approbation="en attente d'approbation", demo=True,
    )
    m9 = Marche(
        reference="AO-2027-09", objet="Acquisition de véhicules utilitaires (démo)", nature="fournitures",
        procedure="appel_offres", direction="DAF", confidentialite=1, phase="besoin_dossier", estimation_ttc=900_000,
        demo=True,
    )
    m10 = Marche(
        reference="CS-2027-10", objet="Entretien des espaces verts — Zones démo (démo)", nature="services",
        categorie_seuil="fournitures_services_autres", procedure="simplifiee", direction="DAF", confidentialite=1,
        phase="procedure", estimation_ttc=150_000, demo=True,
    )
    return [m1, m2, m3, m4, m5, m6, m7, m8, m9, m10]


def _legal_documents(db: Session) -> None:
    d1, _ = legal.ingest(
        db, by="seed-demo", intitule="Décret n° 2014-1039 du 13 mars 2014, portant réglementation des marchés publics",
        reference="Décret n° 2014-1039", rang=1, date_texte=D(2014, 3, 13), version="texte initial (2014)",
        statut_cible="modifie", origine="seed",
        champ="Marchés publics — texte de référence (modifié ; version consolidée à importer)")
    d1.note = ("Métadonnées seulement : texte intégral et articles à importer depuis le JORT (OCR) puis à valider. "
               "Statut cible à l'activation : modifie")
    legal.activate(db, d1, by="seed-demo", statut="modifie", commentaire="Référence connue — texte à importer")

    d2, _ = legal.ingest(
        db, by="seed-demo",
        intitule="Décret n° 2018-416 (modification de la réglementation des marchés publics) — intitulé exact à confirmer",
        reference="Décret n° 2018-416", rang=1, version="à confirmer", statut_cible="en_vigueur", origine="seed",
        champ="Modification de la réglementation des marchés publics (à vérifier)")
    d2.note = "Métadonnées à compléter (date, intitulé exact, JORT). Statut cible à l'activation : en_vigueur"
    legal.activate(db, d2, by="seed-demo", statut="en_vigueur", commentaire="Référence citée par le cadrage")

    passages = []
    for r in delay_rules_base().values():
        if r.get("duree") is None:
            continue
        passages.append({
            "cle": r["id"], "valeur": f"{r['duree']} jours {r.get('type_jours', '')}".strip(),
            "theme": f"délai {r.get('phase')}",
            "texte": f"{r['libelle']} : {r['duree']} jours ({r.get('type_jours')}, {r.get('sens', 'apres')} — "
                     f"fait générateur : {r.get('fait_generateur')}). Origine : {r.get('origine_valeur')}.",
        })
    for c in thresholds_config().get("categories", []):
        passages.append({
            "cle": f"SEUIL-{c['code']}", "valeur": f"{c['min_ttc']}-{c['max_ttc']} DT TTC",
            "theme": "seuils procédure simplifiée",
            "texte": f"Procédure simplifiée — {c['libelle']} : fourchette TTC indicative de {c['min_ttc']} à "
                     f"{c['max_ttc']} DT (à vérifier sur la version consolidée applicable).",
        })
    for r in thresholds_config().get("regles_obligatoires", []):
        passages.append({"cle": r["id"], "valeur": None, "theme": "procédure simplifiée", "texte": r["texte"]})
    d3, _ = legal.ingest(
        db, by="seed-demo", intitule="Document de cadrage — Conception des agents IA AFI (Hackathon AGENTIC)",
        reference="CADRAGE-AFI-2026", rang=5, date_texte=D(2026, 12, 9), auteur="Équipe projet (hackathon)",
        version="1", statut_cible="en_vigueur", origine="seed", passages=passages,
        champ="Valeurs indicatives à vérifier sur les textes en vigueur")
    legal.activate(db, d3, by="seed-demo", statut="en_vigueur", commentaire="Recommandation de cadrage (rang 5)")


_J = ("cahier_charges", "lancement", "ouverture_offres", "commission_achats", "transmission_commission",
      "avis_commission", "publication_resultats", "notification", "demarrage")


def _plan_demo() -> dict:
    """Plan prévisionnel FICTIF (6 lignes) : chaque statut de suivi est représenté pour la démonstration."""
    def j(*mois: str) -> dict[str, str]:
        return dict(zip(_J, mois))

    return {
        "annee": 2026, "intitule": "Plan prévisionnel de passation 2026 (démonstration)",
        "source": "Données de démonstration — plan fictif", "cout_unite": "kdt",
        "lignes": [
            {"numero": 1, "objet": "Travaux d'aménagement — Zone démo A (voirie et réseaux)", "cout_estime": 2400,
             "delai_execution_jours": 240, "mode": "appel_offres", "procedure": "normale", "financement": "AFI",
             "marche_ref": "AO-2026-01",
             "jalons": j("2025-09", "2025-10", "2025-12", "2025-12", "2026-01", "2026-01", "2026-02", "2026-02",
                         "2026-03")},
            {"numero": 2, "objet": "Fourniture d'équipements de bureau — Siège (démo)", "cout_estime": 640,
             "delai_execution_jours": 90, "mode": "appel_offres", "procedure": "normale", "financement": "AFI",
             "marche_ref": "AO-2026-02",
             "jalons": j("2026-06", "2026-07", "2026-08", "2026-08", "2026-09", "2026-10", "2026-10", "2026-11",
                         "2026-12")},
            {"numero": 3, "objet": "Études géotechniques — Zone démo B", "cout_estime": 180,
             "delai_execution_jours": 60, "mode": "appel_offres", "procedure": "simplifiee", "financement": "État",
             "marche_ref": "CS-2026-03",
             "jalons": j("2026-09", "2026-10", "2026-11", "2026-11", "2026-12", "2026-12", "2027-01", "2027-01",
                         "2027-02")},
            {"numero": 4, "objet": "Travaux de clôture — Zone démo E", "cout_estime": 650,
             "delai_execution_jours": 180, "mode": "appel_offres", "procedure": "normale", "financement": "AFI",
             "marche_ref": "AO-2026-08",
             "jalons": j("2026-06", "2026-07", "2026-08", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12",
                         "2027-01")},
            {"numero": 5, "objet": "Aménagement d'un parc d'activités — Zone démo F (démo)", "cout_estime": 5200,
             "delai_execution_jours": 450, "mode": "appel_offres", "procedure": "normale",
             "financement": "AFI + financement extérieur",
             "jalons": j("2026-04", "2026-05", "2026-06", "2026-06", "2026-07", "2026-08", "2026-08", "2026-09",
                         "2026-10")},
            {"numero": 6, "objet": "Étude d'impact environnemental — Zone démo G (démo)", "cout_estime": 95,
             "delai_execution_jours": 90, "mode": "appel_offres", "procedure": "simplifiee", "financement": "État",
             "jalons": j("2027-01", "2027-02", "2027-03", "2027-03", "2027-04", "2027-04", "2027-05", "2027-05",
                         "2027-06")},
        ],
    }


def seed_plan_demo(db: Session) -> None:
    """Plan fictif, seulement si aucun plan n'est chargé (un import réel remplace les lignes de son année)."""
    if db.execute(select(func.count()).select_from(PlanLigne)).scalar_one() > 0:
        return
    from .import_plan import importer
    from .plan import parse_plan

    importer(db, parse_plan(_plan_demo()), par="seed-demo", demo=True)


_CHAMPS_PENALITES = ("montant_attribue_ht", "montant_final_ht", "penalite_denominateur_jour")


def complete_demo_markets(db: Session) -> list[str]:
    """Base créée par une version antérieure : complète les champs de pénalités (note AFI) des marchés de DÉMO.

    Seuls les marchés `demo=True` dont ces champs sont vides sont touchés ; aucun marché réel n'est modifié.
    """
    modeles = {m.reference: m for m in _markets()}
    completes = []
    for m in db.execute(select(Marche).where(Marche.demo.is_(True))).scalars():
        ref = modeles.get(m.reference)
        if ref is None:
            continue
        champs = [c for c in _CHAMPS_PENALITES if getattr(m, c) is None and getattr(ref, c) is not None]
        for c in champs:
            setattr(m, c, getattr(ref, c))
        if champs:
            completes.append(m.reference)
    if completes:
        audit.append(db, actor="systeme", role="systeme", module="marches", action="seed.demo.complement",
                     details={"marches": completes, "champs": list(_CHAMPS_PENALITES), "demo": True}, commit=False)
        db.commit()
    return completes


def seed(db: Session) -> None:
    if db.execute(select(func.count()).select_from(Marche)).scalar_one() > 0:
        complete_demo_markets(db)
        seed_plan_demo(db)
        return
    markets = _markets()
    db.add_all(markets)
    db.flush()
    if db.execute(select(func.count()).select_from(DocumentJuridique)).scalar_one() == 0:
        _legal_documents(db)
    m5 = next(m for m in markets if m.reference == "AO-2026-05")
    titre, contenu = draft_content("rapport_evaluation", m5)
    db.add(ProjetDocument(marche_id=m5.id, type="rapport_evaluation", titre=titre, contenu=contenu,
                          statut=statut_initial("rapport_evaluation"),
                          organe_habilite="Commission d'évaluation des offres / commission d'achats spécifique",
                          cree_par="seed-demo"))
    db.flush()
    audit.append(db, actor="systeme", role="systeme", module="marches", action="seed.demo",
                 details={"marches": [m.reference for m in markets], "demo": True}, commit=False)
    db.commit()
    seed_plan_demo(db)
