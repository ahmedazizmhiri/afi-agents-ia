"""Projets de documents préparés par l'assistant (avis, PV, rapport, courrier, fiche).

Un projet n'a aucune valeur décisionnelle : il porte le statut « projet — à valider par <organe habilité> ».
Seuls les rôles habilités pour le type de document peuvent y enregistrer une validation humaine.
"""
from __future__ import annotations

from typing import Any

from .models import PHASE_LIBELLES, Marche

TYPES: dict[str, dict[str, Any]] = {
    "avis_appel_offres": {"libelle": "Projet d'avis d'appel à la concurrence",
                          "organe": "Acheteur public — ordonnateur (Direction Générale)",
                          "roles": ["direction_generale"]},
    "pv_ouverture": {"libelle": "Projet de procès-verbal d'ouverture des plis",
                     "organe": "Commission d'ouverture des offres / commission d'achats spécifique",
                     "roles": ["commission_ouverture", "commission_achats"]},
    "rapport_evaluation": {"libelle": "Trame de rapport d'évaluation des offres",
                           "organe": "Commission d'évaluation des offres / commission d'achats spécifique",
                           "roles": ["commission_evaluation", "commission_achats"]},
    "avis_commission": {"libelle": "Projet de fiche de transmission à la commission de contrôle",
                        "organe": "Commission de contrôle des marchés compétente",
                        "roles": ["commission_controle", "commission_interne"]},
    "courrier": {"libelle": "Projet de courrier", "organe": "Signataire habilité (Direction Générale)",
                 "roles": ["direction_generale"]},
    "fiche": {"libelle": "Fiche de synthèse", "organe": "Direction Générale",
              "roles": ["direction_generale", "conseil_administration"]},
}

BANDEAU = ("PROJET préparé par l'assistant IA — sans valeur décisionnelle. "
           "À relire, compléter et valider par l'organe habilité.")


def statut_initial(type_: str) -> str:
    return f"projet — à valider par {TYPES[type_]['organe']}"


def draft_content(type_: str, m: Marche | None) -> tuple[str, str]:
    meta = TYPES[type_]
    ref = m.reference if m else "[référence à compléter]"
    objet = m.objet if m else "[objet à compléter]"
    titre = f"{meta['libelle']} — {ref}"
    lignes = [BANDEAU, "", titre, f"Objet : {objet}"]
    if m:
        lignes += [
            f"Procédure : {m.procedure} — phase actuelle : {PHASE_LIBELLES.get(m.phase, m.phase)}",
            f"Direction : {m.direction}",
            f"Estimation TTC : {m.estimation_ttc:,.3f} DT".replace(",", " ") if m.estimation_ttc else
            "Estimation TTC : [à compléter]",
        ]
    if type_ == "avis_appel_offres":
        lignes += ["", "1. Acheteur public : [à compléter]", "2. Objet et allotissement : [à compléter]",
                   "3. Conditions de participation : [selon le cahier des charges]",
                   "4. Retrait du dossier / dépôt des offres (TUNEPS) : [à compléter]",
                   "5. Date limite de réception des offres : [fixée par l'acheteur — aucun délai uniforme supposé]",
                   "6. Ouverture des plis : [date, heure, lieu]"]
    elif type_ == "pv_ouverture":
        lignes += ["", "Date / heure d'ouverture : [à compléter]", "Membres présents : [à compléter — quorum à vérifier]",
                   "Offres reçues (ordre d'arrivée) : [à compléter]", "Pièces constatées : [à compléter]",
                   "Observations : [à compléter]", "Signatures des membres : [réservé à la commission]"]
    elif type_ == "rapport_evaluation":
        lignes += ["", "1. Rappel de la méthodologie publiée dans le dossier", "2. Vérification administrative des pièces",
                   "3. Contrôles arithmétiques (voir résultats du contrôle assisté)",
                   "4. Évaluation technique selon les critères publiés", "5. Évaluation financière",
                   "6. Signalements (offres potentiellement anormalement basses, pièces manquantes)",
                   "7. Proposition de la commission : [RÉSERVÉE À LA COMMISSION — l'assistant ne propose aucun attributaire]"]
    elif type_ == "avis_commission":
        lignes += ["", "Pièces transmises : [liste]", "Date de dossier complet : [à compléter]",
                   "Délai d'avis applicable : voir règle D-CCM-AVIS (statut de validation affiché)"]
    elif type_ == "courrier":
        lignes += ["", "Destinataire : [à compléter]", "Objet : [à compléter]", "Corps : [à compléter]",
                   "Signature : [réservée au signataire habilité]"]
    else:
        lignes += ["", "Synthèse : [à compléter]"]
    return titre, "\n".join(lignes)
