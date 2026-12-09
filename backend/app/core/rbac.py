"""Rôles, habilitations et contrôle d'accès (RBAC par rôle, direction, marché et niveau de confidentialité).

Mode démo : authentification par jeton porteur défini dans `data/users_demo.yaml`.
Production : brancher le SSO/MFA de l'AFI dans `current_user` (l'interface `User` ne change pas).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from functools import lru_cache

import yaml
from fastapi import Depends, Header, HTTPException, status

from .config import DATA_DIR, get_settings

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
        if niveau > self.confidentialite:
            return False
        if "*" not in self.marches and reference not in self.marches:
            return False
        if self.directions and "*" not in self.directions and direction and direction not in self.directions:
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
    if not token:
        return ANONYMOUS
    settings = get_settings()
    if settings.auth_mode != "demo":  # pragma: no cover - à brancher sur le SSO AFI
        raise HTTPException(status.HTTP_501_NOT_IMPLEMENTED, "Authentification forte non configurée")
    user = _demo_users().get(token)
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Jeton invalide")
    return user


def current_user(authorization: str | None = Header(default=None)) -> User:
    token = None
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization.split(" ", 1)[1].strip()
    return resolve_token(token)


def require(permission: str):
    def _dep(user: User = Depends(current_user)) -> User:
        if user.role == "visiteur":
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Authentification requise")
        if not user.can(permission):
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Habilitation manquante : {permission}")
        return user
    return _dep
