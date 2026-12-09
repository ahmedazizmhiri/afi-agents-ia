"""Routes transverses : santé, comptes de démonstration, journal d'audit."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import audit
from .config import get_settings
from .db import get_db
from .llm import get_provider
from .rbac import User, demo_users_public, require

router = APIRouter(prefix="/api", tags=["transverse"])


@router.get("/health")
def health() -> dict:
    settings = get_settings()
    return {
        "status": "ok",
        "demo_mode": settings.demo_mode,
        "llm": get_provider().name,
        "auth_mode": settings.auth_mode,
    }


@router.get("/demo/users")
def demo_users() -> list[dict]:
    if not get_settings().demo_mode:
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
