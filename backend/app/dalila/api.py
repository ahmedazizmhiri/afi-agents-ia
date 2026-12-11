"""API HTTP de Dalila.

- `POST /carte/chatbot` : contrat du cahier de conception (entrée message/history/lang/contexte ; sortie
  message/log_id/source/action, balises [[ZONE]], [[LOT]], [[CHOIX]], [[PDF]]) ;
- `/carte/voix` : voix hébergée (dictée et lecture sur les serveurs de l'AFI, voir `voice.py`) ;
- `/api/dalila/...` : données de la carte, avis, rapports PDF, ontologie, supervision de l'apprentissage
  et des sources (réservées aux agents AFI).
"""
from __future__ import annotations

import json
import math
from collections import Counter
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from ..core import db as core_db
from ..core.config import FRONTEND_DIR, get_settings
from ..core.db import get_db
from ..core.rbac import User, require
from . import agent, learning, mission_api, ontology, sources, study, tools, voice
from .lexicon import SECTEURS
from .models import ChatbotLog, ChatbotSource, LearningCandidate, Lot, Zone

carte_router = APIRouter(tags=["Dalila — carte"])
router = APIRouter(prefix="/api/dalila", tags=["Dalila"])


# ---------------------------------------------------------------------------------------------------------
# Chatbot (contrat public)
# ---------------------------------------------------------------------------------------------------------
class HistoryItem(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=6000)


class ChatIn(BaseModel):
    message: str = Field(min_length=1, max_length=5000)  # > 500 caractères : réponse polie (limite BNF)
    history: list[HistoryItem] = Field(default_factory=list, max_length=200)
    lang: str | None = Field(default=None, max_length=8)
    contexte: dict[str, Any] = Field(default_factory=dict)


class ChatOut(BaseModel):
    message: str
    log_id: int
    source: str | None
    action: str
    sources: list[dict] = []
    lang: str
    script: str
    variant: str
    direction: str
    tts: dict
    demo: bool
    moteur: str
    latence_ms: int
    comprehension: dict | None = None
    format: str | None = None  # forme demandée : detail, synthese, tableau
    reprise: bool = False  # demande de forme seule : la dernière question de fond a été rejouée
    agent: dict | None = None  # mode agent : modèle, outils appelés (étapes), synthèse acceptée ou rejetée
    mission: dict | None = None  # projet confié (« prépare mon dossier ») : mission autonome lancée {id, statut}


@carte_router.post("/carte/chatbot", response_model=ChatOut)
def chatbot(body: ChatIn, db: Session = Depends(get_db)) -> dict:
    contexte = {k: v for k, v in body.contexte.items() if k in {"session_id", "zone_id", "lot_id", "page"}}
    history = [h.model_dump() for h in body.history]
    lancee = mission_api.mission_depuis_le_chat(db, message=body.message, contexte=contexte, lang=body.lang)
    if lancee is not None:
        return lancee
    return agent.respond(db, body.message, history, body.lang, contexte)


# ---------------------------------------------------------------------------------------------------------
# Voix hébergée (AFI_VOICE_MODE=heberge) : aucun audio conservé
# ---------------------------------------------------------------------------------------------------------
@carte_router.get("/carte/voix")
def voix_config() -> dict:
    """Mode vocal du serveur, pour que la carte choisisse entre la voix du navigateur et la voix hébergée."""
    return voice.status()


@carte_router.post("/carte/voix/dictee")
async def voix_dictee(request: Request, lang: str | None = Query(default=None, max_length=8),
                      domaine: Literal["dalila", "marches"] = Query(default="dalila")) -> dict:
    """Corps : l'enregistrement brut (audio/webm, audio/ogg, audio/mp4, audio/wav…). Réponse : le texte, que le
    visiteur relit avant d'envoyer sa question. ``domaine=marches`` : vocabulaire des marchés publics."""
    try:
        voice.require_hosted("dictee")
    except voice.VoiceError as err:
        raise HTTPException(err.status, err.message) from err
    ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
    if ctype not in voice.AUDIO_TYPES:
        raise HTTPException(415, "Format audio non pris en charge.")
    limit = get_settings().voice_max_bytes
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise HTTPException(413, "Enregistrement trop volumineux.")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            raise HTTPException(413, "Enregistrement trop volumineux.")

    def work() -> dict:
        with core_db.session() as db:
            return voice.transcribe(bytes(body), lang, db, ctype, domaine)

    try:
        return await run_in_threadpool(work)
    except voice.VoiceError as err:
        raise HTTPException(err.status, err.message) from err


class LectureIn(BaseModel):
    texte: str = Field(min_length=1, max_length=6000)
    langue: str = Field(min_length=2, max_length=10)


@carte_router.post("/carte/voix/lecture")
def voix_lecture(body: LectureIn) -> Response:
    """Lecture d'une réponse de Dalila par une voix installée sur le serveur (WAV)."""
    try:
        wav = voice.synthesize(body.texte, body.langue)
    except voice.VoiceError as err:
        raise HTTPException(err.status, err.message) from err
    return Response(wav, media_type="audio/wav")


def _page(folder: str, title: str) -> Response:
    page = FRONTEND_DIR / folder / "index.html"
    if not page.is_file():
        return HTMLResponse(f"<h1>{title}</h1><p>Interface non installée (frontend/{folder}/index.html).</p>")
    return FileResponse(page, media_type="text/html")


@carte_router.get("/carte/", include_in_schema=False, response_class=HTMLResponse)
@carte_router.get("/carte", include_in_schema=False, response_class=HTMLResponse)
def carte_page() -> Response:
    return _page("carte", "Dalila")


@carte_router.get("/supervision/", include_in_schema=False, response_class=HTMLResponse)
@carte_router.get("/supervision", include_in_schema=False, response_class=HTMLResponse)
def supervision_page() -> Response:
    """Écran interne des agents AFI (les données ne sont servies qu'aux comptes habilités)."""
    return _page("supervision", "Supervision Dalila")


# ---------------------------------------------------------------------------------------------------------
# Avis visiteur et rapports d'étude
# ---------------------------------------------------------------------------------------------------------
class FeedbackIn(BaseModel):
    log_id: int
    avis: Literal["utile", "pas_utile"]


@router.post("/avis")
def feedback(body: FeedbackIn, db: Session = Depends(get_db)) -> dict:
    log = db.get(ChatbotLog, body.log_id)
    if log is None:
        raise HTTPException(404, "Échange introuvable")
    log.avis = body.avis
    db.commit()
    return {"ok": True}


@router.get("/etudes/{filename}")
def etude_pdf(filename: str) -> FileResponse:
    path = study.pdf_path(filename)
    if path is None:
        raise HTTPException(404, "Rapport introuvable")
    return FileResponse(path, media_type="application/pdf", filename=filename)


# ---------------------------------------------------------------------------------------------------------
# Données de la carte (GeoJSON)
# ---------------------------------------------------------------------------------------------------------
def _lot_position(zone: Zone, index: int, total: int) -> tuple[float, float]:
    """Position indicative d'un lot sans contour autour du centre de sa zone, dans un disque d'environ 450 m
    quel que soit le nombre de lots (une zone du référentiel peut en compter plusieurs centaines)."""
    angle = index * 2.399963  # angle d'or : répartition régulière
    radius = min(0.0025, 0.004 / math.sqrt(max(total, 1))) * math.sqrt(index + 1)
    return zone.lon + radius * math.cos(angle), zone.lat + radius * math.sin(angle)


def _geometrie(raw: str | None) -> dict | None:
    """Géométrie GeoJSON stockée (contour officiel issu du référentiel AFI), None si absente ou illisible."""
    if not raw:
        return None
    try:
        geom = json.loads(raw)
    except ValueError:
        return None
    return geom if isinstance(geom, dict) and geom.get("type") in {"Polygon", "MultiPolygon"} else None


@router.get("/zones")
def zones_geojson(db: Session = Depends(get_db)) -> dict:
    features = []
    zones = db.execute(select(Zone).where(Zone.visible.is_(True)).order_by(Zone.id)
                       .options(selectinload(Zone.lots), selectinload(Zone.gouvernorat),
                                selectinload(Zone.commodites), selectinload(Zone.activites))).scalars()
    for zone in zones:
        f = tools.zone_fact(db, zone)
        proposes = [lot for lot in zone.lots if lot.statut in tools.SEARCHABLE_STATUSES]
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [zone.lon, zone.lat]},
            "properties": {
                "id": zone.id, "nom": zone.nom, "gouvernorat": f.gouvernorat, "gouvernorat_code": f.gouvernorat_code,
                "superficie_ha": zone.superficie_ha, "lots_disponibles": f.lots_disponibles,
                "lots_enchere": f.lots_enchere, "prix_m2_min": f.prix_m2_min, "groupe_zdr": f.groupe_zdr,
                "dev_regional": zone.dev_regional, "capacites": f.capacites,
                "secteurs_autorises": [tools.secteur_label(s) for s in f.secteurs_autorises],
                "secteurs_codes": list(f.secteurs_autorises), "secteurs_connus": f.secteurs_connus,
                "surface_min": min((lot.superficie_m2 for lot in proposes), default=None),
                "surface_max": max((lot.superficie_m2 for lot in proposes), default=None),
                "distances": f.distances, "cahier_charges_url": zone.cahier_charges_url, "demo": zone.demo,
                "contour": _geometrie(zone.geometrie),
            },
        })
    return {"type": "FeatureCollection", "features": features, "demo": tools.donnees_demo(db),
            "secteurs": [{"code": code, "libelle": libelle} for code, (libelle, _) in sorted(
                SECTEURS.items(), key=lambda item: item[1][0])]}


@router.get("/zones/filtre")
def zones_filtre(secteur: str | None = Query(default=None, max_length=40),
                 surface_min: float | None = Query(default=None, ge=0, le=100_000_000),
                 surface_max: float | None = Query(default=None, ge=0, le=100_000_000),
                 prix_m2_max: float | None = Query(default=None, ge=0, le=1_000_000),
                 budget_max: float | None = Query(default=None, ge=0, le=1e12),
                 statuts: str = Query(default=",".join(tools.STATUTS_CARTE), max_length=60),
                 db: Session = Depends(get_db)) -> dict:
    """Filtres de la carte (activité, surface, prix, statut) : zones et lots proposés qui correspondent."""
    if secteur and secteur not in SECTEURS:
        raise HTTPException(422, "Activité inconnue.")
    choisis = tuple(dict.fromkeys(s.strip() for s in statuts.split(",") if s.strip()))
    if not choisis or any(s not in tools.STATUTS_CARTE for s in choisis):
        raise HTTPException(422, "Statuts possibles : " + ", ".join(tools.STATUTS_CARTE) + ".")
    if surface_min is not None and surface_max is not None and surface_min > surface_max:
        raise HTTPException(422, "La surface minimale dépasse la surface maximale.")
    res = tools.filtre_carte(db, statuts=choisis, secteur=secteur or None, surface_min=surface_min,
                             surface_max=surface_max, prix_m2_max=prix_m2_max, budget_max=budget_max)
    return res | {"demo": tools.donnees_demo(db)}


@router.get("/zones/{zone_id}/lots")
def zone_lots(zone_id: int, db: Session = Depends(get_db)) -> dict:
    """Lots d'une zone. Contour réel quand le référentiel en fournit un, sinon position indicative.

    Un lot vendu ou indisponible n'est montré que s'il a un contour (pour lire le plan de la zone), sans prix.
    """
    zone = db.get(Zone, zone_id)
    if zone is None or not zone.visible:
        raise HTTPException(404, "Zone introuvable")
    features = []
    lots = sorted(zone.lots, key=lambda lot: lot.reference)
    proposes = {*tools.SEARCHABLE_STATUSES, "reserve"}
    sans_contour = [lot for lot in lots if not lot.geometrie and lot.statut in proposes]
    rang = {lot.id: i for i, lot in enumerate(sans_contour)}
    for lot in lots:
        geom = _geometrie(lot.geometrie)
        propose = lot.statut in proposes
        if geom is None and not propose:
            continue
        if geom is None:
            lon, lat = _lot_position(zone, rang.get(lot.id, 0), len(sans_contour))
            geom = {"type": "Point", "coordinates": [lon, lat]}
        props: dict[str, Any] = {"id": lot.id, "reference": lot.reference, "superficie_m2": lot.superficie_m2,
                                 "statut": lot.statut, "position_indicative": geom["type"] == "Point"}
        if propose:
            props |= {
                "prix_m2": lot.prix_m2,
                "prix_total": round(lot.superficie_m2 * lot.prix_m2) if lot.prix_m2 is not None else None,
                "mise_a_prix": lot.mise_a_prix,
                "date_limite_depot": lot.date_limite_depot.isoformat() if lot.date_limite_depot else None,
            }
        features.append({"type": "Feature", "geometry": geom, "properties": props})
    return {"type": "FeatureCollection", "features": features,
            "zone": {"id": zone.id, "nom": zone.nom, "contour": _geometrie(zone.geometrie)}}


@router.get("/lots/{lot_id}")
def lot_detail(lot_id: int, db: Session = Depends(get_db)) -> dict:
    lot = db.get(Lot, lot_id)
    if lot is None or lot.statut not in (*tools.SEARCHABLE_STATUSES, "reserve") or not lot.zone.visible:
        raise HTTPException(404, "Lot introuvable")
    fact = tools.lots_by_refs(db, [lot.reference])[0]
    return {"lot": fact.__dict__ | {"date_limite_depot": fact.date_limite_depot.isoformat() if fact.date_limite_depot else None},
            "zone_id": lot.zone_id}


@router.get("/procedures")
def procedures(db: Session = Depends(get_db)) -> list[dict]:
    return [p.__dict__ for p in tools.procedures_list(db)]


# ---------------------------------------------------------------------------------------------------------
# Ontologie (OWL 2 / RDF / SPARQL 1.1)
# ---------------------------------------------------------------------------------------------------------
@router.get("/ontologie.ttl")
def ontology_turtle(db: Session = Depends(get_db)) -> Response:
    return Response(ontology.export_turtle(db), media_type="text/turtle; charset=utf-8")


class SparqlIn(BaseModel):
    query: str = Field(min_length=5, max_length=5000)


@router.post("/ontologie/sparql")
def ontology_sparql(body: SparqlIn, db: Session = Depends(get_db),
                    _user: User = Depends(require("dalila.learning.review"))) -> dict:
    try:
        return ontology.sparql(db, body.query)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@router.get("/ontologie/coherence")
def ontology_consistency(db: Session = Depends(get_db),
                         _user: User = Depends(require("dalila.learning.review"))) -> dict:
    return {"version": ontology.current_version(db), **ontology.check_consistency(ontology.build_graph(db))}


# ---------------------------------------------------------------------------------------------------------
# Apprentissage contrôlé (supervision agent AFI)
# ---------------------------------------------------------------------------------------------------------
@router.get("/apprentissage")
def learning_list(statut: str | None = None, db: Session = Depends(get_db),
                  _user: User = Depends(require("dalila.learning.review"))) -> list[dict]:
    stmt = select(LearningCandidate).order_by(LearningCandidate.id.desc()).limit(500)
    if statut:
        stmt = stmt.where(LearningCandidate.statut == statut)
    return [learning.to_dict(c) for c in db.execute(stmt).scalars()]


@router.get("/apprentissage/concepts")
def learning_concepts(_user: User = Depends(require("dalila.learning.review"))) -> list[dict]:
    return learning.concepts_catalogue()


class ProposeIn(BaseModel):
    concept: str = Field(max_length=80)
    source_ref: str | None = Field(default=None, max_length=300)


class MotifIn(BaseModel):
    motif: str = Field(min_length=3, max_length=300)


def _candidate_or_404(db: Session, cid: int) -> LearningCandidate:
    cand = db.get(LearningCandidate, cid)
    if cand is None:
        raise HTTPException(404, "Candidat introuvable")
    return cand


@router.post("/apprentissage/{cid}/proposer")
def learning_propose(cid: int, body: ProposeIn, db: Session = Depends(get_db),
                     user: User = Depends(require("dalila.learning.review"))) -> dict:
    _candidate_or_404(db, cid)
    try:
        cand = learning.propose(db, cid, body.concept, user.id, user.role, body.source_ref)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    return learning.to_dict(cand)


@router.post("/apprentissage/{cid}/controler")
def learning_check(cid: int, db: Session = Depends(get_db),
                   _user: User = Depends(require("dalila.learning.review"))) -> dict:
    """Aperçu des contrôles, sans décision ni publication."""
    cand = _candidate_or_404(db, cid)
    learning.run_controls(db, cand)
    db.commit()
    return learning.to_dict(cand)


@router.post("/apprentissage/{cid}/decider")
def learning_decide(cid: int, db: Session = Depends(get_db),
                    user: User = Depends(require("dalila.learning.review"))) -> dict:
    cand = _candidate_or_404(db, cid)
    try:
        result = learning.decide(db, cand, user.id, user.role)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return result


@router.post("/apprentissage/{cid}/rejeter")
def learning_reject(cid: int, body: MotifIn, db: Session = Depends(get_db),
                    user: User = Depends(require("dalila.learning.review"))) -> dict:
    _candidate_or_404(db, cid)
    try:
        cand = learning.reject(db, cid, user.id, user.role, body.motif)
    except LookupError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return learning.to_dict(cand)


@router.post("/apprentissage/{cid}/annuler")
def learning_rollback(cid: int, body: MotifIn, db: Session = Depends(get_db),
                      user: User = Depends(require("dalila.learning.review"))) -> dict:
    _candidate_or_404(db, cid)
    try:
        result = learning.rollback(db, cid, user.id, user.role, body.motif)
    except LookupError as exc:
        raise HTTPException(409, str(exc)) from exc
    db.commit()
    return result


@router.post("/apprentissage/traiter")
def learning_process(db: Session = Depends(get_db), user: User = Depends(require("dalila.learning.review"))) -> list[dict]:
    out = learning.process_pending(db, user.id, user.role)
    db.commit()
    return out


@router.get("/incomprises")
def misunderstood(langue: str | None = None, limit: int = Query(200, le=1000), db: Session = Depends(get_db),
                  _user: User = Depends(require("dalila.learning.review"))) -> dict:
    """Questions mal comprises (anonymisées), notamment en dialecte, pour enrichir les lexiques."""
    stmt = select(ChatbotLog).where(ChatbotLog.compris.is_(False)).order_by(ChatbotLog.id.desc()).limit(limit)
    if langue:
        stmt = stmt.where(ChatbotLog.langue == langue)
    rows = list(db.execute(stmt).scalars())
    return {
        "par_langue": dict(Counter(f"{r.langue}_{r.ecriture}" for r in rows)),
        "questions": [{"id": r.id, "ts": r.ts.isoformat(), "langue": r.langue, "ecriture": r.ecriture,
                       "question": r.question, "dialecte": r.langue in {"tn", "dz", "ly"}} for r in rows],
    }


@router.get("/statistiques")
def stats(db: Session = Depends(get_db), _user: User = Depends(require("dalila.learning.review"))) -> dict:
    total = db.execute(select(func.count(ChatbotLog.id))).scalar_one()
    compris = db.execute(select(func.count(ChatbotLog.id)).where(ChatbotLog.compris.is_(True))).scalar_one()
    latence = db.execute(select(func.avg(ChatbotLog.latence_ms))).scalar_one()
    latence_max = db.execute(select(func.max(ChatbotLog.latence_ms))).scalar_one()
    rows = db.execute(select(ChatbotLog.langue, ChatbotLog.ecriture, ChatbotLog.compris, func.count(ChatbotLog.id))
                      .group_by(ChatbotLog.langue, ChatbotLog.ecriture, ChatbotLog.compris)).all()
    par_langue: dict[str, dict[str, int]] = {}
    for langue, ecriture, ok, n in rows:
        key = f"{langue}_{ecriture}" if langue in {"tn", "dz", "ly"} else langue
        entry = par_langue.setdefault(key, {"total": 0, "compris": 0})
        entry["total"] += n
        entry["compris"] += n if ok else 0
    avis = dict(db.execute(select(ChatbotLog.avis, func.count(ChatbotLog.id)).where(ChatbotLog.avis.is_not(None))
                           .group_by(ChatbotLog.avis)).all())
    candidats = dict(db.execute(select(LearningCandidate.statut, func.count(LearningCandidate.id))
                                .group_by(LearningCandidate.statut)).all())
    src = sources.status(db)
    return {"echanges": total, "taux_compris": round(compris / total, 3) if total else None,
            "latence_moyenne_ms": round(latence) if latence else None, "latence_max_ms": latence_max,
            "donnees_perso_masquees": db.execute(select(func.count(ChatbotLog.id))
                                                 .where(ChatbotLog.donnees_perso_masquees.is_(True))).scalar_one(),
            "par_langue": par_langue, "avis": avis, "apprentissage": candidats,
            "sources": {"actives": sum(s["active"] for s in src),
                        "en_echec": sum(s["dernier_statut"] == "echec" for s in src),
                        "injection": sum(s["injection_detectee"] for s in src)},
            "version_ontologie": ontology.current_version(db)}


# ---------------------------------------------------------------------------------------------------------
# Sources configurées
# ---------------------------------------------------------------------------------------------------------
class SourceIn(BaseModel):
    url: str = Field(max_length=400)
    titre: str = Field(min_length=2, max_length=200)
    type: Literal["url", "pdf"] = "url"


class RefreshIn(BaseModel):
    force: bool = False


@router.get("/sources")
def sources_status(db: Session = Depends(get_db), _user: User = Depends(require("dalila.sources.manage"))) -> list[dict]:
    return sources.status(db)


@router.post("/sources")
def sources_add(body: SourceIn, db: Session = Depends(get_db),
                user: User = Depends(require("dalila.sources.manage"))) -> dict:
    try:
        src = sources.add_source(db, body.url, body.titre, body.type, user.id, user.role)
    except sources.SourceError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    return {"id": src.id, "url": src.url}


@router.post("/sources/rafraichir")
def sources_refresh(body: RefreshIn, db: Session = Depends(get_db),
                    user: User = Depends(require("dalila.sources.manage"))) -> list[dict]:
    results = sources.refresh_due(db, force=body.force, actor=user.id, role=user.role)
    db.commit()
    return [r.__dict__ for r in results]


def _source_or_404(db: Session, sid: int) -> ChatbotSource:
    src = db.get(ChatbotSource, sid)
    if src is None:
        raise HTTPException(404, "Source introuvable")
    return src


@router.get("/sources/{sid}")
def source_detail(sid: int, db: Session = Depends(get_db),
                  _user: User = Depends(require("dalila.sources.manage"))) -> dict:
    return sources.detail(db, _source_or_404(db, sid))


@router.post("/sources/{sid}/rafraichir")
def source_refresh(sid: int, db: Session = Depends(get_db),
                   user: User = Depends(require("dalila.sources.manage"))) -> dict:
    src = _source_or_404(db, sid)
    result = sources.refresh_source(db, src, actor=user.id, role=user.role)
    db.commit()
    return result.__dict__


class ActivationIn(BaseModel):
    active: bool


@router.post("/sources/{sid}/activation")
def source_activation(sid: int, body: ActivationIn, db: Session = Depends(get_db),
                      user: User = Depends(require("dalila.sources.manage"))) -> dict:
    try:
        src = sources.set_active(db, _source_or_404(db, sid), body.active, user.id, user.role)
    except sources.SourceError as exc:
        raise HTTPException(400, str(exc)) from exc
    db.commit()
    return {"id": src.id, "active": src.active}
