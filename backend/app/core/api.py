"""Routes transverses : identité, santé, comptes de démonstration, journal d'audit."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .config import get_settings
from .db import get_db
from .llm import get_provider
from .rbac import User, current_user, demo_users_public, require

router = APIRouter(prefix="/api", tags=["transverse"])


@router.get("/me")
def me(request: Request, user: User = Depends(current_user)) -> dict:
    """Identité et habilitations de l'utilisateur courant (les écrans masquent ce qui n'est pas permis ;
    le serveur reste seul juge à chaque appel). Avec le SSO, porte aussi le jeton anti-CSRF de la session."""
    mode = get_settings().auth_mode
    out = {"id": user.id, "name": user.name, "role": user.role, "permissions": sorted(user.permissions),
           "auth_mode": mode}
    if mode == "oidc":
        out["connexion"] = "/auth/login"
        sess = getattr(request.state, "auth_session", None)
        if sess is not None:
            out["csrf"] = sess.csrf
    return out


@router.get("/health")
def health() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "demo_mode": settings.demo_mode,
        "llm": get_provider().name,
        "auth_mode": settings.auth_mode,
    }


@router.get("/ia/statut")
def ia_statut() -> dict:
    """Moteur d'IA en service, pour le badge des écrans (aucune clé ni adresse interne n'est exposée)."""
    provider = get_provider()
    actif = bool(get_settings().llm_agent and provider.supports_tools and provider.available())
    return {"agent": actif, "fournisseur": provider.name, "modele": getattr(provider, "model", "") or None,
            "local": provider.name == "ollama"}


@router.get("/demo/users")
def demo_users() -> list[dict]:
    settings = get_settings()
    if not settings.demo_mode or settings.auth_mode != "demo":
        return []
    return demo_users_public()


@router.get("/audit")
def list_audit(module: str | None = None, limit: int = Query(100, le=1000),
               db: Session = Depends(get_db), _user: User = Depends(require("audit.read"))) -> list[dict]:
    stmt = select(audit.AuditEntry).order_by(audit.AuditEntry.id.desc()).limit(limit)
    if module:
        stmt = stmt.where(audit.AuditEntry.module == module)
    return [audit.to_dict(e) for e in db.execute(stmt).scalars()]


@router.get("/audit/verify")
def verify_audit(db: Session = Depends(get_db), _user: User = Depends(require("audit.read"))) -> dict:
    return audit.verify(db)
