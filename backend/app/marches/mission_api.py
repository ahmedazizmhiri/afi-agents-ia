"""API de l'agent autonome des marchés publics : missions, actions, décisions humaines, veille."""
from __future__ import annotations

from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import audit
from ..core import mission as mission_mod
from ..core.config import get_settings
from ..core.db import get_db
from ..core.mission import AgentAction, AgentMission, action_dict, mission_dict
from ..core.rbac import User, require
from . import guard
from . import mission_agent as ma
from .assistants import _visible_markets

router = APIRouter(prefix="/api/marches/agent", tags=["marches — agent autonome"])


class MissionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    objectif: str = Field(min_length=8, max_length=600)
    assistant: Literal["passation", "suivi", "dg"] = "suivi"
    marche_ref: str | None = Field(default=None, max_length=40)
    lang: str | None = Field(default=None, max_length=5)
    date_reference: date | None = None


class DecisionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["approuver", "rejeter"]
    commentaire: str | None = Field(default=None, max_length=500)


class StatutIn(BaseModel):
    model_config = ConfigDict(extra="forbid")
    statut: Literal["faite", "lue"]


def disponible() -> tuple[bool, str | None]:
    provider = mission_mod.get_provider()
    ok = bool(get_settings().llm_agent and provider.available())
    return ok, (f"{getattr(provider, 'model', '') or provider.name}" if ok else None)


def _peut_voir(user: User, m: AgentMission) -> bool:
    return m.user_id == user.id or user.can("marches.dg.read")


def _mission(db: Session, mission_id: int, user: User) -> AgentMission:
    m = db.get(AgentMission, mission_id)
    if m is None or m.module != "marches" or not _peut_voir(user, m):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Mission introuvable")
    return m


def _visible_action(db: Session, user: User, a: AgentAction, refs: set[str] | None = None) -> bool:
    refs = refs if refs is not None else {m.reference for m in _visible_markets(db, user)}
    if a.marche_ref and a.marche_ref not in refs:
        return False
    if a.destinataire == user.role or user.can("marches.dg.read"):
        return True
    if a.mission_id is not None:
        m = db.get(AgentMission, a.mission_id)
        return bool(m and m.user_id == user.id)
    return False


def lancer(db: Session, user: User, body: MissionIn) -> AgentMission:
    if not ma.peut_lancer(user):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Habilitation manquante pour confier une mission à l'agent")
    ok, _modele = disponible()
    if not ok:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE,
                            "Aucun modèle de langage joignable : l'agent autonome a besoin d'un modèle (Ollama).")
    if body.assistant == "dg" and not user.can("marches.dg.read"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Habilitation manquante : marches.dg.read")
    m = ma.creer_mission(db, user, objectif=body.objectif, assistant=body.assistant, marche_ref=body.marche_ref,
                         lang=body.lang, today=body.date_reference)
    mission_mod.soumettre(db, m.id)
    db.refresh(m)
    return m


@router.get("/statut")
def agent_statut(db: Session = Depends(get_db), user: User = Depends(require("marches.read"))) -> dict[str, Any]:
    ok, modele = disponible()
    veille = ma.derniere_veille(db)
    return {"disponible": ok, "modele": modele, "peut_lancer": ma.peut_lancer(user), "exemples": ma.EXEMPLES,
            "veille": {"heure": get_settings().agent_veille_heure or None,
                       "peut_lancer": user.can("marches.dg.read"),
                       "derniere": mission_dict(db, veille, detail=False) if veille else None}}


@router.post("/missions", status_code=201)
def create_mission(body: MissionIn, db: Session = Depends(get_db),
                   user: User = Depends(require("marches.read"))) -> dict[str, Any]:
    m = lancer(db, user, body)
    return mission_dict(db, m)


@router.get("/missions")
def list_missions(limit: int = 20, db: Session = Depends(get_db),
                  user: User = Depends(require("marches.read"))) -> list[dict[str, Any]]:
    q = select(AgentMission).where(AgentMission.module == "marches").order_by(AgentMission.id.desc())
    rows = [m for m in db.execute(q.limit(200)).scalars() if _peut_voir(user, m)][:max(1, min(limit, 100))]
    return [mission_dict(db, m, detail=False) for m in rows]


@router.get("/missions/{mission_id}")
def get_mission(mission_id: int, db: Session = Depends(get_db),
                user: User = Depends(require("marches.read"))) -> dict[str, Any]:
    return mission_dict(db, _mission(db, mission_id, user))


@router.post("/missions/{mission_id}/arreter")
def stop_mission(mission_id: int, db: Session = Depends(get_db),
                 user: User = Depends(require("marches.read"))) -> dict[str, Any]:
    m = _mission(db, mission_id, user)
    if m.user_id != user.id and not user.can("marches.dg.read"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Seul le demandeur peut arrêter la mission")
    if m.statut in mission_mod.STATUTS_ACTIFS:
        m.arret_demande = True
        audit.append(db, actor=user.id, role=user.role, module="marches", action="agent.mission.arret",
                     object_type="agent_mission", object_id=m.id, commit=False)
        db.commit()
    return mission_dict(db, m, detail=False)


@router.get("/actions")
def list_actions(pour_moi: bool = False, ouvertes: bool = False, db: Session = Depends(get_db),
                 user: User = Depends(require("marches.read"))) -> list[dict[str, Any]]:
    refs = {m.reference for m in _visible_markets(db, user)}
    q = select(AgentAction).where(AgentAction.module == "marches").order_by(AgentAction.id.desc()).limit(300)
    out = []
    for a in db.execute(q).scalars():
        if not _visible_action(db, user, a, refs):
            continue
        if pour_moi and a.destinataire != user.role:
            continue
        if ouvertes and a.statut not in ("a_faire", "non_lue", "en_attente", "projet"):
            continue
        out.append(action_dict(a))
    return out[:100]


@router.post("/actions/{action_id}/decision")
def decide(action_id: int, body: DecisionIn, db: Session = Depends(get_db),
           user: User = Depends(require("validation.human"))) -> dict[str, Any]:
    a = db.get(AgentAction, action_id)
    if a is None or a.module != "marches" or a.type != "decision" or not _visible_action(db, user, a):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Demande de décision introuvable")
    if a.destinataire != user.role:
        audit.append(db, actor=user.id, role=user.role, module="marches", action="agent.decision_humaine.refusee",
                     object_type="agent_action", object_id=a.id, details={"organe": a.destinataire})
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Votre rôle n'est pas l'organe habilité pour cette décision.")
    if a.statut != "en_attente":
        raise HTTPException(status.HTTP_409_CONFLICT, "Cette demande a déjà été tranchée.")
    ma.decider(db, a, user, body.decision, body.commentaire)
    out = action_dict(a)
    m = db.get(AgentMission, a.mission_id) if a.mission_id else None
    if m is not None and m.statut == "en_attente_validation":
        m.statut = "en_file"
        db.commit()
        mission_mod.soumettre(db, m.id, reprise=ma.texte_reprise(a))
        out["mission_reprise"] = m.id
    return out


@router.post("/actions/{action_id}/statut")
def set_status(action_id: int, body: StatutIn, db: Session = Depends(get_db),
               user: User = Depends(require("marches.read"))) -> dict[str, Any]:
    a = db.get(AgentAction, action_id)
    if a is None or a.module != "marches" or not _visible_action(db, user, a):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Action introuvable")
    attendu = {"tache": "faite", "alerte": "lue"}.get(a.type)
    if attendu != body.statut:
        raise HTTPException(422, "Statut non applicable à ce type d'action")
    m = db.get(AgentMission, a.mission_id) if a.mission_id else None
    if a.destinataire != user.role and not (m and m.user_id == user.id):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Réservé au service destinataire")
    a.statut = body.statut
    audit.append(db, actor=user.id, role=user.role, module="marches", action=f"agent.{a.type}.{body.statut}",
                 object_type="agent_action", object_id=a.id, commit=False)
    db.commit()
    return action_dict(a)


@router.post("/veille", status_code=201)
def run_veille(date_reference: date | None = None, db: Session = Depends(get_db),
               user: User = Depends(require("marches.dg.read"))) -> dict[str, Any]:
    ok, _modele = disponible()
    if not ok:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "Aucun modèle de langage joignable pour la veille.")
    audit.append(db, actor=user.id, role=user.role, module="marches", action="agent.veille.demande")
    m = ma.lancer_veille(db, today=date_reference)
    db.refresh(m)
    return mission_dict(db, m)


def mission_depuis_le_chat(db: Session, user: User, *, assistant: str, message: str, lang: str | None,
                           marche_ref: str | None, today: date | None) -> AgentMission | None:
    """Une demande d'action dans le chat (« traite le retard de… ») devient une mission, si c'est possible."""
    if not ma.est_une_mission(message) or not ma.peut_lancer(user) or guard.check(message).interdit:
        return None
    if not disponible()[0] or (assistant == "dg" and not user.can("marches.dg.read")):
        return None
    m = ma.creer_mission(db, user, objectif=message, assistant=assistant, marche_ref=marche_ref, lang=lang,
                         today=today)
    mission_mod.soumettre(db, m.id)
    db.refresh(m)
    return m
