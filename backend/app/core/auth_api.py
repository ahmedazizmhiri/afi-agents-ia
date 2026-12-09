"""Routes de connexion par le SSO de l'AFI : /auth/login, /auth/callback, /auth/logout.

Actives seulement avec AFI_AUTH_MODE=oidc (404 sinon). Les refus qui suivent une authentification réussie auprès
du fournisseur (rôle absent, MFA absente) sont inscrits au journal d'audit. Les autres (lien forgé, jeton
invalide…) partent dans le journal technique, pour qu'un tiers anonyme ne puisse pas remplir le journal d'audit.
"""
from __future__ import annotations

import html
import logging
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from sqlalchemy.orm import Session

from . import audit, oidc, sessions
from .config import get_settings
from .db import get_db
from .rbac import User, current_user

log = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["authentification"])

DEFAULT_NEXT = "/supervision/"
ALLOWED_NEXT = ("/supervision/", "/static/marches/")


def _sso_only() -> None:
    if get_settings().auth_mode != "oidc":
        raise HTTPException(404, "Connexion par SSO non activée (AFI_AUTH_MODE=demo)")


def safe_next(value: str | None) -> str:
    """Retour après connexion : uniquement un chemin interne connu (pas de redirection ouverte)."""
    if not value or len(value) > 300 or not value.startswith("/") or value.startswith("//"):
        return DEFAULT_NEXT
    if any(c in value for c in "\\\r\n\t") or urlsplit(value).netloc:
        return DEFAULT_NEXT
    path = urlsplit(value).path
    if path in ("/supervision", "/static/marches") or path.startswith(ALLOWED_NEXT):
        return value
    return DEFAULT_NEXT


def _cookie_options() -> dict:
    return {"httponly": True, "secure": get_settings().https, "samesite": "lax"}


def _error_page(err: oidc.AuthError | sessions.LoginError, next_url: str, status: int) -> HTMLResponse:
    retry = "/auth/login?next=" + quote(safe_next(next_url), safe="/")
    body = f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Connexion refusée — AFI</title>
<style>body{{font-family:system-ui,sans-serif;max-width:36rem;margin:12vh auto;padding:0 1rem;color:#1b2a3a}}
h1{{font-size:1.25rem;color:#0e3a5f}}p{{line-height:1.5}}a{{color:#195a8d}}code{{background:#eef3f8;padding:.1rem .3rem}}</style>
</head><body><h1>Connexion refusée</h1><p>{html.escape(err.message)}</p>
<p><a href="{html.escape(retry)}">Réessayer la connexion</a></p>
<p>Référence : <code>{html.escape(err.code)}</code></p></body></html>"""
    resp = HTMLResponse(body, status_code=status)
    resp.delete_cookie(sessions.LOGIN_COOKIE, path="/auth", **_cookie_options())
    return resp


_STATUS = {"role_absent": 403, "mfa_absente": 403, "idp_injoignable": 502, "idp_erreur": 502, "idp_config": 502,
           "surcharge": 503}


@router.get("/login", include_in_schema=False)
def login(next: str | None = None, db: Session = Depends(get_db)) -> Response:  # noqa: A002 - nom du paramètre
    _sso_only()
    target = safe_next(next)
    try:
        pending, browser = sessions.start_login(db, target)
        url = oidc.authorization_url(pending.state, pending.nonce, pending.verifier)
    except (oidc.AuthError, sessions.LoginError) as err:
        log.warning("Connexion SSO impossible : %s", err.code)
        return _error_page(err, target, _STATUS.get(err.code, 400))
    resp = RedirectResponse(url, status_code=302)
    resp.set_cookie(sessions.LOGIN_COOKIE, browser, max_age=int(sessions.LOGIN_TTL.total_seconds()),
                    path="/auth", **_cookie_options())
    return resp


@router.get("/callback", include_in_schema=False)
def callback(request: Request, code: str | None = None, state: str | None = None, error: str | None = None,
             db: Session = Depends(get_db)) -> Response:
    _sso_only()
    next_url = DEFAULT_NEXT
    try:
        pending = sessions.finish_login(db, state, request.cookies.get(sessions.LOGIN_COOKIE))
        next_url = pending.next_url
        if error or not code:
            raise oidc.AuthError("idp_refus", "Le fournisseur d'identité n'a pas confirmé la connexion.")
        tokens = oidc.exchange_code(code[:2000], pending.verifier)
        claims = oidc.validate_id_token(tokens["id_token"], pending.nonce)
        user, methode = oidc.map_user(claims)
    except (oidc.AuthError, sessions.LoginError) as err:
        subject = getattr(err, "subject", None)
        if subject:  # compte authentifié par l'IdP mais refusé ici : trace d'audit
            audit.append(db, actor=subject, role="inconnu", module="core", action="auth.refus",
                         details={"motif": err.code})
        log.warning("Connexion SSO refusée : %s", err.code)
        return _error_page(err, next_url, _STATUS.get(err.code, 400))
    previous = request.cookies.get(sessions.COOKIE)
    if previous:  # nouvelle connexion dans le même navigateur : l'ancienne session est révoquée
        sessions.revoke(db, previous)
    token, sess = sessions.open_session(db, user, methode)
    audit.append(db, actor=user.id, role=user.role, module="core", action="auth.connexion",
                 object_type="session", object_id=sess.id, details={"facteurs": methode})
    resp = RedirectResponse(next_url, status_code=303)
    resp.set_cookie(sessions.COOKIE, token, max_age=int(get_settings().session_hours * 3600), path="/",
                    **_cookie_options())
    resp.delete_cookie(sessions.LOGIN_COOKIE, path="/auth", **_cookie_options())
    return resp


@router.post("/logout")
def logout(request: Request, db: Session = Depends(get_db), user: User = Depends(current_user)) -> Response:
    """Révoque la session (le jeton anti-CSRF est exigé, comme pour toute requête qui modifie)."""
    _sso_only()
    sess = getattr(request.state, "auth_session", None)
    if sess is not None:
        sessions.revoke(db, request.cookies.get(sessions.COOKIE, ""))
        audit.append(db, actor=user.id, role=user.role, module="core", action="auth.deconnexion",
                     object_type="session", object_id=sess.id)
    resp = JSONResponse({"ok": True, "deconnexion_idp": oidc.end_session_url()})
    resp.delete_cookie(sessions.COOKIE, path="/", **_cookie_options())
    return resp
