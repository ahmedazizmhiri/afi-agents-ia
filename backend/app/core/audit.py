"""Journal d'audit append-only, chaîné par empreintes SHA-256.

Chaque entrée contient l'empreinte de la précédente : toute modification a posteriori casse la chaîne et
est détectée par `verify()`. Des triggers SQL interdisent UPDATE/DELETE sur la table (voir db.create_all).
"""
from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import DateTime, Integer, String, Text, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from .db import Base

GENESIS = "0" * 64


class AuditEntry(Base):
    __tablename__ = "audit_journal"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor: Mapped[str] = mapped_column(String(120))
    role: Mapped[str] = mapped_column(String(60))
    module: Mapped[str] = mapped_column(String(40))
    action: Mapped[str] = mapped_column(String(80))
    object_type: Mapped[str | None] = mapped_column(String(60), nullable=True)
    object_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    details: Mapped[str] = mapped_column(Text, default="{}")
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64), unique=True)


def _digest(prev_hash: str, ts: str, actor: str, role: str, module: str, action: str,
            object_type: str | None, object_id: str | None, details: str) -> str:
    payload = json.dumps(
        [prev_hash, ts, actor, role, module, action, object_type, object_id, details],
        ensure_ascii=False, separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _ts_str(ts: datetime) -> str:
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc).isoformat(timespec="microseconds")


def append(db: Session, *, actor: str, role: str, module: str, action: str,
           object_type: str | None = None, object_id: str | int | None = None,
           details: dict[str, Any] | None = None, commit: bool = True) -> AuditEntry:
    last = db.execute(select(AuditEntry).order_by(AuditEntry.id.desc()).limit(1)).scalar_one_or_none()
    prev_hash = last.hash if last else GENESIS
    ts = datetime.now(timezone.utc)
    details_json = json.dumps(details or {}, ensure_ascii=False, sort_keys=True, default=str)
    oid = None if object_id is None else str(object_id)
    entry = AuditEntry(
        ts=ts, actor=actor, role=role, module=module, action=action,
        object_type=object_type, object_id=oid, details=details_json, prev_hash=prev_hash,
        hash=_digest(prev_hash, _ts_str(ts), actor, role, module, action, object_type, oid, details_json),
    )
    db.add(entry)
    if commit:
        db.commit()
    else:
        db.flush()
    return entry


def verify_entries(entries: Iterable[Any]) -> dict[str, Any]:
    """Recalcule la chaîne d'entrées triées par id (lignes de la base ou d'une sauvegarde).

    Retourne {ok, entries, first_invalid_id, head_id, head}. `head` est l'empreinte de la dernière entrée.
    """
    prev = GENESIS
    count = 0
    head_id = None
    for entry in entries:
        count += 1
        expected = _digest(prev, _ts_str(entry.ts), entry.actor, entry.role, entry.module, entry.action,
                           entry.object_type, entry.object_id, entry.details)
        if entry.prev_hash != prev or entry.hash != expected:
            return {"ok": False, "entries": count, "first_invalid_id": entry.id, "head_id": head_id, "head": prev}
        prev = entry.hash
        head_id = entry.id
    return {"ok": True, "entries": count, "first_invalid_id": None, "head_id": head_id, "head": prev}


def verify(db: Session) -> dict[str, Any]:
    """Recalcule toute la chaîne. Retourne {ok, entries, first_invalid_id}."""
    result = verify_entries(db.execute(select(AuditEntry).order_by(AuditEntry.id)).scalars())
    return {k: result[k] for k in ("ok", "entries", "first_invalid_id")}


def to_dict(entry: AuditEntry) -> dict[str, Any]:
    return {
        "id": entry.id, "ts": _ts_str(entry.ts), "actor": entry.actor, "role": entry.role,
        "module": entry.module, "action": entry.action, "object_type": entry.object_type,
        "object_id": entry.object_id, "details": json.loads(entry.details or "{}"),
        "prev_hash": entry.prev_hash, "hash": entry.hash,
    }
