"""Rôles, habilitations et contrôle d'accès (RBAC par rôle, direction, marché et niveau de confidentialité).

Deux modes d'authentification (AFI_AUTH_MODE) :
- `demo` : jeton porteur public défini dans `data/users_demo.yaml` (refusé hors AFI_DEMO_MODE) ;
- `oidc` : SSO de l'AFI avec MFA (voir `oidc.py`), puis session par cookie HttpOnly et jeton anti-CSRF
  (voir `sessions.py`). Les jetons porteurs sont alors refusés.
L'interface `User` est la même dans les deux modes.
"""
from __future__ import annotations

import secrets
from dataclasses import dataclass, field
from functools import lru_cache

import yaml
from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from . import sessions
from .config import DATA_DIR, get_settings
from .db import get_db

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
CSRF_HEADER = "X-AFI-CSRF"

# Rôles dont le périmètre dépend de la direction d'affectation. Pour les autres rôles, transverses
# (DG, commissions, juridique…), le périmètre couvre toutes les directions.
ROLES_PAR_DIRECTION = {"acheteur", "direction_technique", "direction_financiere"}

# Permissions atomiques
P = {
    "dalila.learning.review": "Superviser l'apprentissage de Dalila",
    "dalila.sources.manage": "Gérer les sources configurées",
    "dalila.admin": "Configurer moteurs, langues, accès",
    "marches.read": "Consulter les marchés de son périmètre",
    "marches.passation.write": "Préparer des projets (passation)",
    "marches.suivi.write": "Saisir des faits d'exécution (OS, décomptes, suspensions)",
    "marches.dg.read": "Tableau de bord consolidé DG",
    "marches.commission": "Consulter les dossiers soumis à sa commission",
    "juridique.read": "Consulter le référentiel juridique",
    "juridique.validate": "Valider / activer une règle ou une publication juridique",
    "audit.read": "Consulter le journal d'audit",
    "validation.human": "Enregistrer une validation humaine sur un projet préparé",
}

ROLE_PERMISSIONS: dict[str, set[str]] = {
    # Dalila
    "visiteur": set(),
    "promoteur": set(),
    "agent_afi": {"dalila.learning.review", "dalila.sources.manage", "audit.read"},
    "administrateur": set(P) - {"juridique.validate", "validation.human"},
    # Marchés publics
    "acheteur": {"marches.read", "marches.passation.write", "juridique.read"},
    "direction_technique": {"marches.read", "marches.suivi.write", "juridique.read"},
    "direction_financiere": {"marches.read", "marches.suivi.write", "juridique.read"},
    "commission_achats": {"marches.read", "marches.commission", "juridique.read", "validation.human"},
    "commission_ouverture": {"marches.read", "marches.commission", "juridique.read", "validation.human"},
    "commission_evaluation": {"marches.read", "marches.commission", "juridique.read", "validation.human"},
    "commission_controle": {"marches.read", "marches.commission", "juridique.read", "validation.human"},
    "commission_interne": {"marches.read", "marches.commission", "juridique.read", "validation.human"},
    "conseil_administration": {"marches.read", "marches.dg.read", "juridique.read", "validation.human"},
    "admin_juridique": {"marches.read", "juridique.read", "juridique.validate", "audit.read"},
    "direction_generale": {"marches.read", "marches.dg.read", "juridique.read", "audit.read", "validation.human"},
    # Identité technique de la veille autonome (missions planifiées) : lecture et préparation d'actions,
    # jamais de validation humaine.
    "agent_veille": {"marches.read", "marches.dg.read", "marches.suivi.write"},
}


@dataclass(frozen=True)
class User:
    id: str
    name: str
    role: str
    directions: tuple[str, ...] = ()
    marches: tuple[str, ...] = ("*",)
    confidentialite: int = 1  # 1 = interne, 2 = restreint, 3 = confidentiel
    permissions: frozenset[str] = field(default_factory=frozenset)

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    def sees_marche(self, reference: str, direction: str | None, niveau: int) -> bool:
        """Accès refusé par défaut : sans direction affectée (ni « * »), aucun marché rattaché à une direction."""
        if niveau > self.confidentialite:
            return False
        if "*" not in self.marches and reference not in self.marches:
            return False
        if "*" not in self.directions and direction and direction not in self.directions:
            return False
        return True


ANONYMOUS = User(id="anonyme", name="Visiteur", role="visiteur", marches=(), permissions=frozenset())


@lru_cache(maxsize=1)
def _demo_users() -> dict[str, User]:
    path = DATA_DIR / "users_demo.yaml"
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    users = {}
    for token, u in raw.get("users", {}).items():
        role = u["role"]
        if role not in ROLE_PERMISSIONS:
            raise ValueError(f"Rôle inconnu dans users_demo.yaml : {role}")
        users[token] = User(
            id=u["id"], name=u["name"], role=role,
            directions=tuple(u.get("directions", ["*"])),
            marches=tuple(u.get("marches", ["*"])),
            confidentialite=int(u.get("confidentialite", 1)),
            permissions=frozenset(ROLE_PERMISSIONS[role]),
        )
    return users


def demo_users_public() -> list[dict]:
    """Liste des comptes de démonstration (pour l'écran de connexion démo uniquement)."""
    return [{"token": t, "id": u.id, "name": u.name, "role": u.role} for t, u in _demo_users().items()]


def resolve_token(token: str | None) -> User:
    """Jeton porteur de démonstration (mode `demo` uniquement)."""
    if not token:
        return ANONYMOUS
    if get_settings().auth_mode != "demo":
        raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                            "Jetons porteurs refusés : connectez-vous avec votre compte AFI (SSO).")
    user = _demo_users().get(token)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Jeton invalide")
    return user


def user_from_session(sess: sessions.AuthSession) -> User:
    f = sessions.session_fields(sess)
    role = f["role"] if f["role"] in ROLE_PERMISSIONS else "visiteur"
    return User(id=f["id"], name=f["name"], role=role, directions=f["directions"], marches=f["marches"],
                confidentialite=f["confidentialite"], permissions=frozenset(ROLE_PERMISSIONS[role]))


def current_user(request: Request, authorization: str | None = Header(default=None),
                 db: Session = Depends(get_db)) -> User:
    if get_settings().auth_mode == "demo" or authorization:
        token = None
        if authorization and authorization.lower().startswith("bearer "):
            token = authorization.split(" ", 1)[1].strip()
        elif authorization:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "En-tête d'autorisation non reconnu")
        return resolve_token(token)
    token = request.cookies.get(sessions.COOKIE)
    sess = sessions.resolve(db, token) if token else None
    if sess is None:
        return ANONYMOUS
    if request.method not in SAFE_METHODS:
        sent = request.headers.get(CSRF_HEADER, "")
        if not secrets.compare_digest(sent.encode(), sess.csrf.encode()):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Jeton anti-CSRF manquant ou invalide. Rechargez la page.")
    request.state.auth_session = sess
    return user_from_session(sess)


def require(permission: str):
    def _dep(user: User = Depends(current_user)) -> User:
        if user.role == "visiteur":
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Authentification requise")
        if not user.can(permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Habilitation manquante : {permission}")
        return user
    return _dep
