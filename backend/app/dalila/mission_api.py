"""API de Dalila en mode agent : missions confiées par un visiteur, demandes de rendez-vous traitées par l'AFI.

- public (`/api/dalila/missions`) : le visiteur ne voit que les missions de sa session ;
- interne (`/api/dalila/agent/demandes`) : les agents AFI (page de supervision) répondent aux demandes de
  rendez-vous ; la réponse relance la mission, qui informe le visiteur.
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core import mission as mission_mod
from ..core.config import get_settings
from ..core.db import get_db
from ..core.mission import AgentAction, AgentMission, action_dict, mission_dict
from ..core.rbac import User, require
from . import mission_dalila as md

router = APIRouter(prefix="/api/dalila", tags=["Dalila — agent"])

MAX_EN_FILE = 3  # missions publiques simultanées : le modèle local traite une requête à la fois


class MissionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    objectif: str = Field(min_length=12, max_length=600)
    session_id: str = Field(min_length=8, max_length=64)
    lang: str | None = Field(default=None, max_length=8)


class ReponseIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approuver", "rejeter"]
    commentaire: str | None = Field(default=None, max_length=300)


def disponible() -> bool:
    return bool(get_settings().llm_agent and mission_mod.get_provider().available())


def _public(db: Session, m: AgentMission) -> dict[str, Any]:
    """Vue visiteur : ni identifiant de session, ni détail interne des actions."""
    d = mission_dict(db, m)
    d.pop("user_id", None)
    d.pop("user_role", None)
    d["actions"] = [{k: a[k] for k in ("id", "type", "titre", "contenu", "statut", "commentaire", "decide_le")}
                    for a in d.get("actions", [])]
    return d


def lancer(db: Session, *, objectif: str, session_id: str, lang: str | None) -> AgentMission:
    if not disponible():
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "Le mode agent de Dalila n'est pas disponible : modèle local non configuré.")
    if md.mission_active(db, session_id) is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Une mission est déjà en cours pour cette session.")
    actives = db.execute(select(func.count()).select_from(AgentMission).where(
        AgentMission.module == "dalila",
        AgentMission.statut.in_(("en_file", "planification", "en_cours")))).scalar_one()
    if actives >= MAX_EN_FILE:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Dalila traite déjà plusieurs projets : réessayez "
                                                                "dans quelques minutes.")
    m = md.creer(db, objectif=objectif, session_id=session_id, lang=lang)
    mission_mod.soumettre(db, m.id)
    db.refresh(m)
    return m


@router.get("/missions/statut")
def mission_status() -> dict[str, Any]:
    return {"disponible": disponible(), "exemple": md.EXEMPLE}


@router.post("/missions", status_code=201)
def create_mission(body: MissionIn, db: Session = Depends(get_db)) -> dict[str, Any]:
    return _public(db, lancer(db, objectif=body.objectif, session_id=body.session_id, lang=body.lang))


@router.get("/missions/{mission_id}")
def get_mission(mission_id: int, session_id: str = Query(min_length=8, max_length=64),
                db: Session = Depends(get_db)) -> dict[str, Any]:
    m = db.get(AgentMission, mission_id)
    if m is None or m.module != "dalila" or m.user_id != md.visiteur(session_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mission introuvable")
    return _public(db, m)


# ------------------------------------------------------------------------------------------ agents AFI
@router.get("/agent/demandes")
def list_requests(db: Session = Depends(get_db),
                  _user: User = Depends(require("dalila.learning.review"))) -> list[dict[str, Any]]:
    rows = db.execute(select(AgentAction).where(AgentAction.module == "dalila", AgentAction.type == "rendez_vous")
                      .order_by(AgentAction.id.desc()).limit(50)).scalars().all()
    out = []
    for a in sorted(rows, key=lambda r: (r.statut != "en_attente", -r.id)):
        d = action_dict(a)
        m = db.get(AgentMission, a.mission_id) if a.mission_id else None
        if m is not None:
            dossier = db.execute(select(AgentAction).where(AgentAction.mission_id == m.id,
                                                           AgentAction.type == "dossier")
                                 .order_by(AgentAction.id.desc())).scalars().first()
            d["mission"] = {"id": m.id, "objectif": m.objectif, "statut": m.statut, "langue": m.langue,
                            "rapport": m.rapport}
            d["dossier"] = action_dict(dossier) if dossier else None
        out.append(d)
    return out


@router.post("/agent/demandes/{action_id}/reponse")
def answer_request(action_id: int, body: ReponseIn, db: Session = Depends(get_db),
                   user: User = Depends(require("dalila.learning.review"))) -> dict[str, Any]:
    a = db.get(AgentAction, action_id)
    if a is None or a.module != "dalila" or a.type != "rendez_vous":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demande introuvable")
    if a.statut != "en_attente":
        raise HTTPException(status.HTTP_409_CONFLICT, "Cette demande a déjà reçu une réponse.")
    md.decider(db, a, user, body.decision, body.commentaire)
    out = action_dict(a)
    m = db.get(AgentMission, a.mission_id) if a.mission_id else None
    if m is not None and m.statut == "en_attente_validation":
        m.statut = "en_file"
        db.commit()
        mission_mod.soumettre(db, m.id, reprise=md.texte_reprise(a))
        out["mission_reprise"] = m.id
    return out


def mission_depuis_le_chat(db: Session, *, message: str, contexte: dict, lang: str | None) -> dict | None:
    """« Prépare mon dossier… » dans le chat devient une mission, si le mode agent est disponible."""
    session_id = str(contexte.get("session_id") or "")
    if len(session_id) < 8 or not md.est_une_mission(message) or not disponible():
        return None
    if md.mission_active(db, session_id) is not None:
        return None
    try:
        m = lancer(db, objectif=message, session_id=session_id, lang=lang)
    except HTTPException:
        return None
    return md.reponse_chat(db, m, session_id=session_id, message=message, lang=lang)
