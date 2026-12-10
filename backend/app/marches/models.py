"""Modèle de données de l'agent Marchés publics (suivi inspiré des fichiers Excel de pilotage 2026)."""
from __future__ import annotations

import datetime as dt
from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..core.db import Base

PHASES = (
    "programmation", "besoin_dossier", "procedure", "publicite", "reception_pv",
    "evaluation", "controle", "signature", "execution_cloture",
)
PHASE_LIBELLES = {
    "programmation": "1 Programmation",
    "besoin_dossier": "2 Besoin & dossier",
    "procedure": "3 Procédure",
    "publicite": "4 Publicité",
    "reception_pv": "5 Réception & PV",
    "evaluation": "6 Évaluation",
    "controle": "7 Contrôle",
    "signature": "8 Signature",
    "execution_cloture": "9 Exécution & clôture",
}


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Marche(Base):
    __tablename__ = "marches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    reference: Mapped[str] = mapped_column(String(40), unique=True)
    objet: Mapped[str] = mapped_column(String(300))
    nature: Mapped[str] = mapped_column(String(40))  # travaux | fournitures | services | etudes | informatique
    categorie_seuil: Mapped[str | None] = mapped_column(String(60), nullable=True)
    procedure: Mapped[str] = mapped_column(String(40))  # appel_offres | simplifiee | consultation
    direction: Mapped[str] = mapped_column(String(20))
    confidentialite: Mapped[int] = mapped_column(Integer, default=1)
    phase: Mapped[str] = mapped_column(String(30))
    estimation_ttc: Mapped[float | None] = mapped_column(Float, nullable=True)
    montant_attribue_ttc: Mapped[float | None] = mapped_column(Float, nullable=True)
    montant_engage: Mapped[float] = mapped_column(Float, default=0)
    montant_paye: Mapped[float] = mapped_column(Float, default=0)
    attributaire: Mapped[str | None] = mapped_column(String(160), nullable=True)
    commission: Mapped[str | None] = mapped_column(String(160), nullable=True)
    date_insertion_tuneps: Mapped[date | None] = mapped_column(Date, nullable=True)
    date_ouverture: Mapped[date | None] = mapped_column(Date, nullable=True)
    delai_execution_jours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    montant_attribue_ht: Mapped[float | None] = mapped_column(Float, nullable=True)  # base des pénalités (note AFI)
    montant_final_ht: Mapped[float | None] = mapped_column(Float, nullable=True)  # après avenants / règlement définitif
    penalite_denominateur_jour: Mapped[int | None] = mapped_column(Integer, nullable=True)  # 1/N par jour (400, 600…)
    penalite_pour_mille_jour: Mapped[float | None] = mapped_column(Float, nullable=True)  # ancienne saisie (‰ par jour)
    penalite_plafond_pct: Mapped[float | None] = mapped_column(Float, nullable=True)  # clause CCAP (≤ 5 % note AFI)
    statut_approbation: Mapped[str | None] = mapped_column(String(40), nullable=True)
    responsable: Mapped[str | None] = mapped_column(String(120), nullable=True)
    observations: Mapped[str | None] = mapped_column(Text, nullable=True)
    demo: Mapped[bool] = mapped_column(Boolean, default=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    evenements: Mapped[list["MarcheEvenement"]] = relationship(
        back_populates="marche", order_by="MarcheEvenement.date")
    projets: Mapped[list["ProjetDocument"]] = relationship(back_populates="marche")


EVENEMENT_TYPES = (
    "changement_phase", "publication", "ouverture_plis", "dossier_complet_commission", "avis_commission",
    "os_commencement", "suspension", "reprise", "prorogation", "interruption", "livraison",
    "situation_travaux", "decompte", "demande_paiement", "ordre_paiement", "paiement", "avenant",
    "reception_provisoire", "reception_definitive", "soumission_reglement_definitif", "garantie",
    "observation",
)


class MarcheEvenement(Base):
    """Fait d'exécution ou de procédure, toujours daté et rattaché à une pièce quand il modifie un délai."""
    __tablename__ = "marches_evenements"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    marche_id: Mapped[int] = mapped_column(ForeignKey("marches.id"))
    type: Mapped[str] = mapped_column(String(40))
    date: Mapped[dt.date] = mapped_column(Date)
    date_fin: Mapped[dt.date | None] = mapped_column(Date, nullable=True)  # reprise d'une suspension
    jours: Mapped[int | None] = mapped_column(Integer, nullable=True)  # prorogation
    montant: Mapped[float | None] = mapped_column(Float, nullable=True)
    piece_reference: Mapped[str | None] = mapped_column(String(120), nullable=True)
    piece_date: Mapped[dt.date | None] = mapped_column(Date, nullable=True)
    piece_validee: Mapped[bool] = mapped_column(Boolean, default=False)
    piece_validee_par: Mapped[str | None] = mapped_column(String(80), nullable=True)
    commentaire: Mapped[str | None] = mapped_column(Text, nullable=True)
    cree_par: Mapped[str] = mapped_column(String(80))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    marche: Mapped[Marche] = relationship(back_populates="evenements")


class ProjetDocument(Base):
    """Projet préparé par l'assistant : jamais une décision. Statut initial « projet »."""
    __tablename__ = "marches_projets"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    marche_id: Mapped[int | None] = mapped_column(ForeignKey("marches.id"), nullable=True)
    type: Mapped[str] = mapped_column(String(40))
    titre: Mapped[str] = mapped_column(String(300))
    contenu: Mapped[str] = mapped_column(Text)
    statut: Mapped[str] = mapped_column(String(80))
    organe_habilite: Mapped[str] = mapped_column(String(160))
    cree_par: Mapped[str] = mapped_column(String(80))
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    marche: Mapped[Marche | None] = relationship(back_populates="projets")
    validations: Mapped[list["ValidationHumaine"]] = relationship(back_populates="projet")


class ValidationHumaine(Base):
    """Trace d'une validation humaine (un fait enregistré, pas une action exécutée par l'assistant)."""
    __tablename__ = "marches_validations_humaines"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    projet_id: Mapped[int] = mapped_column(ForeignKey("marches_projets.id"))
    user_id: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(60))
    decision: Mapped[str] = mapped_column(String(30))  # valide | a_revoir
    commentaire: Mapped[str | None] = mapped_column(Text, nullable=True)
    le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    projet: Mapped[ProjetDocument] = relationship(back_populates="validations")


class RegleValidation(Base):
    """Historique des validations juridiques d'une règle (superposées au référentiel YAML)."""
    __tablename__ = "marches_regles_validations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    regle_id: Mapped[str] = mapped_column(String(40), index=True)
    statut: Mapped[str] = mapped_column(String(20))
    article: Mapped[str | None] = mapped_column(String(120), nullable=True)
    lien: Mapped[str | None] = mapped_column(String(300), nullable=True)
    version_texte: Mapped[str | None] = mapped_column(String(120), nullable=True)
    note_afi_ref: Mapped[str | None] = mapped_column(String(120), nullable=True)
    commentaire: Mapped[str | None] = mapped_column(Text, nullable=True)
    version_regle: Mapped[int] = mapped_column(Integer, default=1)
    par: Mapped[str] = mapped_column(String(80))
    le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class CalculEcheance(Base):
    """Historique des calculs et recalculs d'échéances (traçabilité, cadrage §4.7)."""
    __tablename__ = "marches_calculs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    marche_id: Mapped[int | None] = mapped_column(ForeignKey("marches.id"), nullable=True)
    regle_id: Mapped[str] = mapped_column(String(40))
    entrees_json: Mapped[str] = mapped_column(Text)
    resultat_json: Mapped[str] = mapped_column(Text)
    empreinte: Mapped[str] = mapped_column(String(64))
    par: Mapped[str] = mapped_column(String(80))
    le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


JALONS_PLAN = (
    "cahier_charges", "lancement", "ouverture_offres", "commission_achats", "transmission_commission",
    "avis_commission", "publication_resultats", "notification", "demarrage",
)
JALONS_PLAN_LIBELLES = {
    "cahier_charges": "Préparation du cahier des charges",
    "lancement": "Lancement de la mise en concurrence",
    "ouverture_offres": "Ouverture des offres",
    "commission_achats": "Prise en charge par la commission des achats",
    "transmission_commission": "Transmission à la commission des marchés",
    "avis_commission": "Avis de la commission des marchés",
    "publication_resultats": "Publication des résultats",
    "notification": "Notification du marché",
    "demarrage": "Démarrage de l'exécution",
}


class PlanLigne(Base):
    """Ligne du plan prévisionnel annuel de passation : jalons prévus (mois) et avancement constaté.

    Les jalons prévus sont au mois près (« AAAA-MM »), comme dans le plan officiel. L'avancement est soit dérivé
    du marché lié (phase et événements datés), soit saisi par le service des marchés avec sa pièce.
    """
    __tablename__ = "marches_plan_lignes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    annee: Mapped[int] = mapped_column(Integer, index=True)
    numero: Mapped[int] = mapped_column(Integer)
    objet: Mapped[str] = mapped_column(String(500))
    cout_estime_dt: Mapped[float | None] = mapped_column(Float, nullable=True)
    delai_execution_jours: Mapped[int | None] = mapped_column(Integer, nullable=True)
    mode_passation: Mapped[str | None] = mapped_column(String(40), nullable=True)  # appel_offres | consultation…
    procedure: Mapped[str | None] = mapped_column(String(40), nullable=True)  # normale | simplifiee
    financement: Mapped[str | None] = mapped_column(String(120), nullable=True)
    jalons_prevus_json: Mapped[str] = mapped_column(Text, default="{}")  # {jalon: "AAAA-MM"}
    jalons_realises_json: Mapped[str] = mapped_column(Text, default="{}")  # {jalon: {date, piece, par, le}}
    marche_id: Mapped[int | None] = mapped_column(ForeignKey("marches.id"), nullable=True)
    source: Mapped[str | None] = mapped_column(String(300), nullable=True)
    anomalies_json: Mapped[str] = mapped_column(Text, default="[]")
    demo: Mapped[bool] = mapped_column(Boolean, default=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    marche: Mapped[Marche | None] = relationship()


class DocumentJuridique(Base):
    __tablename__ = "juridique_documents"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    intitule: Mapped[str] = mapped_column(String(400))
    reference: Mapped[str] = mapped_column(String(120))
    date_texte: Mapped[date | None] = mapped_column(Date, nullable=True)
    auteur: Mapped[str | None] = mapped_column(String(160), nullable=True)
    date_publication: Mapped[date | None] = mapped_column(Date, nullable=True)
    date_entree_vigueur: Mapped[date | None] = mapped_column(Date, nullable=True)
    champ: Mapped[str | None] = mapped_column(Text, nullable=True)
    statut: Mapped[str] = mapped_column(String(20))  # en_vigueur | modifie | abroge | remplace | projet
    version: Mapped[str] = mapped_column(String(80), default="1")
    url: Mapped[str | None] = mapped_column(String(400), nullable=True)
    empreinte: Mapped[str] = mapped_column(String(64))
    rang: Mapped[int] = mapped_column(Integer)  # 1 JORT … 5 recommandation
    actif: Mapped[bool] = mapped_column(Boolean, default=False)
    injection_detectee: Mapped[bool] = mapped_column(Boolean, default=False)
    origine: Mapped[str] = mapped_column(String(40), default="import")  # seed | import | veille
    historique_json: Mapped[str] = mapped_column(Text, default="[]")
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    passages: Mapped[list["PassageJuridique"]] = relationship(back_populates="document")


class PassageJuridique(Base):
    __tablename__ = "juridique_passages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("juridique_documents.id"))
    article: Mapped[str | None] = mapped_column(String(60), nullable=True)
    cle: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)  # clé de règle comparée
    valeur: Mapped[str | None] = mapped_column(String(120), nullable=True)
    theme: Mapped[str | None] = mapped_column(String(80), nullable=True)
    texte: Mapped[str] = mapped_column(Text)
    version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    page: Mapped[int | None] = mapped_column(Integer, nullable=True)

    document: Mapped[DocumentJuridique] = relationship(back_populates="passages")
