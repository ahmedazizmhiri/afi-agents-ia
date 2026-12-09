"""Sessions des agents connectés par le SSO de l'AFI.

- Le navigateur reçoit un jeton aléatoire dans un cookie HttpOnly, Secure, SameSite=Lax ; la base n'en garde que
  l'empreinte SHA-256 (une fuite de la base ne permet pas de reprendre une session).
- Chaque session a une durée maximale (AFI_SESSION_HOURS) et expire après inactivité (AFI_SESSION_IDLE_MINUTES).
- Chaque session porte un jeton anti-CSRF, exigé dans l'en-tête `X-AFI-CSRF` de toute requête qui modifie.
- Une connexion en cours (avant le retour du fournisseur d'identité) est liée au navigateur qui l'a lancée par
  un second cookie : un lien de retour forgé ne peut pas connecter quelqu'un sur le compte d'un autre.
"""
from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, Integer, String, Text, delete, func, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from .config import get_settings
from .db import Base

if TYPE_CHECKING:  # pragma: no cover
    from .rbac import User

COOKIE = "afi_session"
LOGIN_COOKIE = "afi_connexion"
LOGIN_TTL = timedelta(minutes=10)
MAX_PENDING_LOGINS = 20000  # plafond de connexions abandonnées ; le débit par adresse est limité par nginx
TOUCH_EVERY = timedelta(seconds=60)


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    csrf: Mapped[str] = mapped_column(String(64))
    user_id: Mapped[str] = mapped_column(String(200))
    user_name: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(60))
    directions: Mapped[str] = mapped_column(Text, default="[]")
    marches: Mapped[str] = mapped_column(Text, default='["*"]')
    confidentialite: Mapped[int] = mapped_column(Integer, default=1)
    methode: Mapped[str] = mapped_column(String(200), default="")  # facteurs d'authentification déclarés (amr/acr)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class PendingLogin(Base):
    __tablename__ = "auth_connexions_en_cours"

    state: Mapped[str] = mapped_column(String(64), primary_key=True)
    browser_hash: Mapped[str] = mapped_column(String(64))
    nonce: Mapped[str] = mapped_column(String(64))
    verifier: Mapped[str] = mapped_column(String(128))
    next_url: Mapped[str] = mapped_column(String(300))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LoginError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(dt: datetime) -> datetime:
    """SQLite rend des dates sans fuseau : elles sont enregistrées en UTC."""
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


# ------------------------------------------------------------------------------------------ connexions en cours
def start_login(db: Session, next_url: str) -> tuple[PendingLogin, str]:
    """Prépare une connexion : retourne l'état enregistré et le secret à poser dans le cookie du navigateur."""
    purge(db)
    pending_count = db.execute(select(func.count()).select_from(PendingLogin)).scalar_one()
    if pending_count >= MAX_PENDING_LOGINS:
        raise LoginError("surcharge", "Trop de connexions en cours. Réessayez dans quelques minutes.")
    browser = secrets.token_urlsafe(32)
    pending = PendingLogin(
        state=secrets.token_urlsafe(32), browser_hash=digest(browser), nonce=secrets.token_urlsafe(32),
        verifier=secrets.token_urlsafe(64), next_url=next_url, created_at=_now(),
    )
    db.add(pending)
    db.commit()
    return pending, browser


def finish_login(db: Session, state: str | None, browser: str | None) -> PendingLogin:
    """Consomme l'état (usage unique), seulement s'il revient au navigateur qui l'a demandé : un tiers qui voit
    l'adresse de retour ne peut ni s'en servir ni l'annuler."""
    if not state or not browser:
        raise LoginError("etat_invalide", "Lien de connexion incomplet ou cookie de connexion absent. Recommencez.")
    pending = db.get(PendingLogin, state[:64])
    if pending is None:
        raise LoginError("etat_invalide", "Lien de connexion inconnu ou déjà utilisé. Recommencez.")
    if not secrets.compare_digest(pending.browser_hash, digest(browser)):
        raise LoginError("etat_invalide", "Cette connexion a été lancée depuis un autre navigateur. Recommencez.")
    db.delete(pending)
    db.commit()
    if _now() - _utc(pending.created_at) > LOGIN_TTL:
        raise LoginError("etat_expire", "La connexion a pris trop de temps. Recommencez.")
    return pending


# ------------------------------------------------------------------------------------------------- sessions
def open_session(db: Session, user: User, methode: str) -> tuple[str, AuthSession]:
    settings = get_settings()
    now = _now()
    token = secrets.token_urlsafe(32)
    sess = AuthSession(
        token_hash=digest(token), csrf=secrets.token_urlsafe(32), user_id=user.id, user_name=user.name,
        role=user.role, directions=json.dumps(list(user.directions)), marches=json.dumps(list(user.marches)),
        confidentialite=user.confidentialite, methode=methode[:200], created_at=now,
        expires_at=now + timedelta(hours=settings.session_hours), last_seen_at=now,
    )
    db.add(sess)
    db.commit()
    return token, sess


def resolve(db: Session, token: str) -> AuthSession | None:
    """Session valide pour ce jeton, ou None (inconnue, révoquée, expirée ou inactive trop longtemps)."""
    if not token or len(token) > 200:
        return None
    sess = db.execute(select(AuthSession).where(AuthSession.token_hash == digest(token))).scalar_one_or_none()
    if sess is None or sess.revoked_at is not None:
        return None
    now = _now()
    idle = timedelta(minutes=get_settings().session_idle_minutes)
    if now >= _utc(sess.expires_at) or now - _utc(sess.last_seen_at) > idle:
        return None
    if now - _utc(sess.last_seen_at) > TOUCH_EVERY:
        sess.last_seen_at = now
        db.commit()
    return sess


def revoke(db: Session, token: str) -> AuthSession | None:
    sess = db.execute(select(AuthSession).where(AuthSession.token_hash == digest(token))).scalar_one_or_none()
    if sess is None or sess.revoked_at is not None:
        return None
    sess.revoked_at = _now()
    db.commit()
    return sess


def purge(db: Session) -> None:
    """Efface les connexions abandonnées et les sessions terminées depuis plus d'un jour."""
    now = _now()
    db.execute(delete(PendingLogin).where(PendingLogin.created_at < now - LOGIN_TTL))
    db.execute(delete(AuthSession).where(AuthSession.expires_at < now - timedelta(days=1)))
    db.commit()


def session_fields(sess: AuthSession) -> dict:
    return {
        "id": sess.user_id, "name": sess.user_name, "role": sess.role,
        "directions": tuple(json.loads(sess.directions or "[]")),
        "marches": tuple(json.loads(sess.marches or '["*"]')),
        "confidentialite": int(sess.confidentialite or 1),
    }
