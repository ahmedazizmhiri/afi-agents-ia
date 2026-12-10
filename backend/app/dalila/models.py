"""Modèle de données Dalila — compatible avec la structure décrite dans le cadrage (chatbot_*, référentiel terrain).

Les tables `chatbot_*` reprennent les noms de la base AFI ; le référentiel terrain est volontairement simple et
est alimenté depuis afi.sql par `python -m app.dalila.import_afi` (voir docs/donnees-et-import.md).
"""
from __future__ import annotations

from datetime import date, datetime, timezone

from sqlalchemy import Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..core.db import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Gouvernorat(Base):
    __tablename__ = "gouvernorats"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    nom_fr: Mapped[str] = mapped_column(String(80))
    nom_ar: Mapped[str] = mapped_column(String(80))
    nom_en: Mapped[str] = mapped_column(String(80))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    groupe_zdr: Mapped[int | None] = mapped_column(Integer, nullable=True)  # zone de développement régional
    population: Mapped[int | None] = mapped_column(Integer, nullable=True)
    emploi: Mapped[int | None] = mapped_column(Integer, nullable=True)


class Zone(Base):
    __tablename__ = "zones"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    nom: Mapped[str] = mapped_column(String(120), unique=True)
    gouvernorat_id: Mapped[int] = mapped_column(ForeignKey("gouvernorats.id"))
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    superficie_ha: Mapped[float | None] = mapped_column(Float, nullable=True)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    cahier_charges_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    visible: Mapped[bool] = mapped_column(Boolean, default=True)
    demo: Mapped[bool] = mapped_column(Boolean, default=False)
    # Données du référentiel AFI (afi.sql) ; vides pour les zones de démonstration
    code_afi: Mapped[str | None] = mapped_column(String(20), nullable=True, index=True)
    nom_ar: Mapped[str | None] = mapped_column(String(120), nullable=True)
    dev_regional: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # zone de développement régional
    geometrie: Mapped[str | None] = mapped_column(Text, nullable=True)  # GeoJSON (Polygon/MultiPolygon), contour

    gouvernorat: Mapped[Gouvernorat] = relationship()
    lots: Mapped[list["Lot"]] = relationship(back_populates="zone")
    commodites: Mapped[list["ZoneCommodite"]] = relationship(back_populates="zone")
    activites: Mapped[list["ZoneActivite"]] = relationship(back_populates="zone")


class Commodite(Base):
    __tablename__ = "commodites"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    libelle_fr: Mapped[str] = mapped_column(String(80))


class ZoneCommodite(Base):
    __tablename__ = "zone_commodites"
    zone_id: Mapped[int] = mapped_column(ForeignKey("zones.id"), primary_key=True)
    commodite_id: Mapped[int] = mapped_column(ForeignKey("commodites.id"), primary_key=True)
    distance_km: Mapped[float | None] = mapped_column(Float, nullable=True)
    disponible: Mapped[bool] = mapped_column(Boolean, default=True)
    detail: Mapped[str | None] = mapped_column(String(80), nullable=True)  # « 100 kVA/ha », « aéroport Tunis-Carthage »

    zone: Mapped[Zone] = relationship(back_populates="commodites")
    commodite: Mapped[Commodite] = relationship()


class Activite(Base):
    __tablename__ = "activites"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(60), unique=True)
    libelle_fr: Mapped[str] = mapped_column(String(120))
    secteur: Mapped[str] = mapped_column(String(60))
    nuisance: Mapped[int] = mapped_column(Integer, default=0)  # 0 aucune … 3 forte
    sensible: Mapped[bool] = mapped_column(Boolean, default=False)  # exige un voisinage sans nuisance forte


class ZoneActivite(Base):
    __tablename__ = "zone_activites"
    zone_id: Mapped[int] = mapped_column(ForeignKey("zones.id"), primary_key=True)
    activite_id: Mapped[int] = mapped_column(ForeignKey("activites.id"), primary_key=True)
    statut: Mapped[str] = mapped_column(String(20))  # autorisee | interdite (cahier des charges)

    zone: Mapped[Zone] = relationship(back_populates="activites")
    activite: Mapped[Activite] = relationship()


class Lot(Base):
    __tablename__ = "lots"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    zone_id: Mapped[int] = mapped_column(ForeignKey("zones.id"))
    reference: Mapped[str] = mapped_column(String(40), unique=True)
    superficie_m2: Mapped[float] = mapped_column(Float)
    prix_m2: Mapped[float | None] = mapped_column(Float, nullable=True)
    statut: Mapped[str] = mapped_column(String(20))  # disponible | reserve | enchere | vendu | indisponible
    activite_id: Mapped[int | None] = mapped_column(ForeignKey("activites.id"), nullable=True)  # occupant
    mise_a_prix: Mapped[float | None] = mapped_column(Float, nullable=True)
    date_limite_depot: Mapped[date | None] = mapped_column(Date, nullable=True)
    maj: Mapped[date | None] = mapped_column(Date, nullable=True)
    numero: Mapped[str | None] = mapped_column(String(60), nullable=True)  # numéro du lot dans la zone (AFI)
    geometrie: Mapped[str | None] = mapped_column(Text, nullable=True)  # GeoJSON Polygon du lot (lots_kml)

    zone: Mapped[Zone] = relationship(back_populates="lots")
    activite: Mapped[Activite | None] = relationship()


class Procedure(Base):
    __tablename__ = "procedures_afi"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(40), unique=True)
    titres_json: Mapped[str] = mapped_column(Text)  # {"fr": "...", "en": "...", ...}
    conditions: Mapped[str | None] = mapped_column(Text, nullable=True)
    pieces_json: Mapped[str | None] = mapped_column(Text, nullable=True)  # liste JSON ou null = inconnu
    frais: Mapped[str | None] = mapped_column(Text, nullable=True)
    lieu_depot: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str | None] = mapped_column(String(300), nullable=True)
    lien: Mapped[str | None] = mapped_column(String(300), nullable=True)
    maj: Mapped[date | None] = mapped_column(Date, nullable=True)
    demo: Mapped[bool] = mapped_column(Boolean, default=False)


class Organisme(Base):
    __tablename__ = "organismes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(20), unique=True)
    nom: Mapped[str] = mapped_column(String(160))
    mission_fr: Mapped[str] = mapped_column(Text)
    secteurs_json: Mapped[str] = mapped_column(Text, default="[]")
    themes_json: Mapped[str] = mapped_column(Text, default="[]")
    url: Mapped[str | None] = mapped_column(String(200), nullable=True)


class ChatbotSource(Base):
    __tablename__ = "chatbot_sources"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    url: Mapped[str] = mapped_column(String(400), unique=True)
    titre: Mapped[str] = mapped_column(String(200))
    type: Mapped[str] = mapped_column(String(10), default="url")  # url | pdf
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    contenu: Mapped[str | None] = mapped_column(Text, nullable=True)  # dernière copie valide (nettoyée)
    empreinte: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=0)
    derniere_lecture: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dernier_statut: Mapped[str] = mapped_column(String(20), default="jamais")  # ok | echec | jamais
    derniere_erreur: Mapped[str | None] = mapped_column(Text, nullable=True)
    injection_detectee: Mapped[bool] = mapped_column(Boolean, default=False)


class ChatbotSourceVersion(Base):
    __tablename__ = "chatbot_sources_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("chatbot_sources.id"))
    version: Mapped[int] = mapped_column(Integer)
    lu_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    empreinte: Mapped[str] = mapped_column(String(64))
    contenu: Mapped[str] = mapped_column(Text)


class ChatbotConnaissance(Base):
    __tablename__ = "chatbot_connaissances"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    theme: Mapped[str] = mapped_column(String(60))
    mots_cles: Mapped[str] = mapped_column(Text)  # séparés par des virgules, normalisés
    langue: Mapped[str] = mapped_column(String(8), default="fr")
    reponse: Mapped[str] = mapped_column(Text)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("chatbot_sources.id"), nullable=True)
    valide: Mapped[bool] = mapped_column(Boolean, default=False)

    source: Mapped[ChatbotSource | None] = relationship()


class ChatbotLog(Base):
    __tablename__ = "chatbot_logs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), index=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    langue: Mapped[str] = mapped_column(String(8))
    ecriture: Mapped[str] = mapped_column(String(8))  # arab | latn
    question: Mapped[str] = mapped_column(Text)  # anonymisée
    intention: Mapped[str] = mapped_column(String(40))
    moteur: Mapped[str] = mapped_column(String(40))
    reponse: Mapped[str] = mapped_column(Text)
    latence_ms: Mapped[int] = mapped_column(Integer, default=0)
    compris: Mapped[bool] = mapped_column(Boolean, default=True)
    avis: Mapped[str | None] = mapped_column(String(12), nullable=True)  # utile | pas_utile
    donnees_perso_masquees: Mapped[bool] = mapped_column(Boolean, default=False)


class ChatbotSession(Base):
    __tablename__ = "chatbot_sessions"
    session_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    state_json: Mapped[str] = mapped_column(Text, default="{}")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class LearningCandidate(Base):
    __tablename__ = "chatbot_apprentissage"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    terme: Mapped[str] = mapped_column(String(80))
    terme_norm: Mapped[str] = mapped_column(String(80), index=True)
    langue: Mapped[str] = mapped_column(String(12))
    concept: Mapped[str | None] = mapped_column(String(80), nullable=True)
    origine: Mapped[str] = mapped_column(String(20))  # visiteurs | agent_afi | llm
    sessions_json: Mapped[str] = mapped_column(Text, default="[]")  # empreintes de sessions distinctes
    exemples_json: Mapped[str] = mapped_column(Text, default="[]")  # questions anonymisées
    statut: Mapped[str] = mapped_column(String(12), default="candidat")  # candidat|publie|rejete|annule
    controles_json: Mapped[str] = mapped_column(Text, default="{}")
    source_ref: Mapped[str | None] = mapped_column(String(300), nullable=True)
    version_onto: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    decide_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class OntologyLabel(Base):
    """Synonymes publiés par l'apprentissage contrôlé (les libellés de base sont dans le code de l'ontologie)."""
    __tablename__ = "ontologie_libelles"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    concept: Mapped[str] = mapped_column(String(80))
    libelle: Mapped[str] = mapped_column(String(80))
    langue: Mapped[str] = mapped_column(String(12))
    origine: Mapped[str] = mapped_column(String(40))
    candidat_id: Mapped[int | None] = mapped_column(ForeignKey("chatbot_apprentissage.id"), nullable=True)
    version: Mapped[int] = mapped_column(Integer)
    actif: Mapped[bool] = mapped_column(Boolean, default=True)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class ChatbotEtude(Base):
    __tablename__ = "chatbot_etudes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    session_id: Mapped[str] = mapped_column(String(64), index=True)
    statut: Mapped[str] = mapped_column(String(20), default="en_cours")  # en_cours | terminee | abandonnee
    etape: Mapped[int] = mapped_column(Integer, default=0)
    reponses_json: Mapped[str] = mapped_column(Text, default="{}")
    analyse_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    langue: Mapped[str] = mapped_column(String(8), default="fr")
    fichier_pdf: Mapped[str | None] = mapped_column(String(120), nullable=True)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
