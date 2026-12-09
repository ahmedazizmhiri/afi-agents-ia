"""Authentification unique (SSO) de l'AFI par OpenID Connect, avec authentification à plusieurs facteurs (MFA).

Flux « code d'autorisation » avec PKCE (S256), `state` à usage unique lié au navigateur et `nonce`.
Le jeton d'identité est vérifié ici, sans faire confiance au réseau :
- signature par une clé publiée par le fournisseur (JWKS), algorithmes asymétriques uniquement ;
- émetteur, audience (et `azp` si plusieurs audiences), expiration, date d'émission, nonce ;
- preuve de MFA : `amr` (RFC 8176) ou `acr` parmi les valeurs acceptées (AFI_OIDC_MFA_AMR / AFI_OIDC_MFA_ACR).

Les habilitations de l'application viennent de tables de correspondance explicites, appliquées aux valeurs des
revendications de groupes ou de rôles (AFI_OIDC_CLAIMS) :
- AFI_OIDC_ROLES            « valeur=rôle;… »         — premier rôle trouvé dans l'ordre de la table ;
- AFI_OIDC_DIRECTIONS       « valeur=DT;… »           — union (« * » = toutes les directions) ;
- AFI_OIDC_CONFIDENTIALITE  « valeur=2;… »            — niveau le plus élevé trouvé, 1 par défaut.
Un compte sans rôle correspondant est refusé. Compatible avec Microsoft Entra ID, AD FS, Keycloak (fédéré à
l'annuaire de l'AFI)… Voir docs/exploitation.md.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

import jwt

from .config import Settings, env_bool, get_settings
from .rbac import ROLE_PERMISSIONS, ROLES_PAR_DIRECTION, User

log = logging.getLogger(__name__)

ALGORITHMS = {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"}
DEFAULT_MFA_AMR = "mfa,otp,hwk,fido,sc,sms,tel,http://schemas.microsoft.com/claims/multipleauthn"
CACHE_SECONDS = 3600
JWKS_REFRESH_MIN_SECONDS = 60
MAX_RESPONSE_BYTES = 1_000_000


class AuthError(Exception):
    """Connexion refusée. `code` est stable (journal, tests) ; `message` s'affiche à l'agent."""

    def __init__(self, code: str, message: str, subject: str | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.subject = subject


@dataclass(frozen=True)
class OidcConfig:
    issuer: str
    client_id: str
    client_secret: str = field(repr=False)
    scopes: str
    claims: tuple[str, ...]
    roles: tuple[tuple[str, str], ...]
    directions: tuple[tuple[str, str], ...]
    confidentialite: tuple[tuple[str, int], ...]
    id_claim: str
    name_claim: str
    require_mfa: bool
    mfa_amr: frozenset[str]
    mfa_acr: frozenset[str]
    acr_values: str
    timeout_s: float


def parse_map(raw: str) -> tuple[tuple[str, str], ...]:
    """« valeur=cible;valeur2=cible2 ». La cible suit le dernier « = » (les DN LDAP contiennent des « = »)."""
    pairs = []
    for chunk in raw.replace("\n", ";").split(";"):
        chunk = chunk.strip()
        if not chunk:
            continue
        if "=" not in chunk:
            raise ValueError(f"Correspondance sans « = » : {chunk!r}")
        key, target = chunk.rsplit("=", 1)
        if not key.strip() or not target.strip():
            raise ValueError(f"Correspondance incomplète : {chunk!r}")
        pairs.append((key.strip(), target.strip()))
    return tuple(pairs)


def _csv(raw: str) -> frozenset[str]:
    return frozenset(x.strip() for x in raw.split(",") if x.strip())


@lru_cache(maxsize=1)
def get_config() -> OidcConfig:
    get_settings()  # charge le .env éventuel
    env = os.environ.get
    conf_pairs = []
    for key, level in parse_map(env("AFI_OIDC_CONFIDENTIALITE", "")):
        conf_pairs.append((key, int(level)))
    return OidcConfig(
        issuer=env("AFI_OIDC_ISSUER", "").strip(),
        client_id=env("AFI_OIDC_CLIENT_ID", "").strip(),
        client_secret=env("AFI_OIDC_CLIENT_SECRET", "").strip(),
        scopes=env("AFI_OIDC_SCOPES", "openid profile email").strip(),
        claims=tuple(_csv(env("AFI_OIDC_CLAIMS", "roles,groups"))) or ("roles",),
        roles=parse_map(env("AFI_OIDC_ROLES", "")),
        directions=parse_map(env("AFI_OIDC_DIRECTIONS", "")),
        confidentialite=tuple(conf_pairs),
        id_claim=env("AFI_OIDC_ID_CLAIM", "preferred_username").strip(),
        name_claim=env("AFI_OIDC_NAME_CLAIM", "name").strip(),
        require_mfa=env_bool("AFI_OIDC_EXIGER_MFA", True),
        mfa_amr=_csv(env("AFI_OIDC_MFA_AMR", DEFAULT_MFA_AMR)),
        mfa_acr=_csv(env("AFI_OIDC_MFA_ACR", "")),
        acr_values=env("AFI_OIDC_ACR_DEMANDE", "").strip(),
        timeout_s=float(env("AFI_OIDC_TIMEOUT_S", "10")),
    )


def check_config(settings: Settings) -> list[str]:
    """Réglages du SSO refusés au démarrage."""
    try:
        cfg = get_config()
    except ValueError as exc:
        return [f"Réglage SSO illisible : {exc}"]
    problems = []
    if not cfg.issuer:
        problems.append("AFI_OIDC_ISSUER est obligatoire (adresse du fournisseur d'identité de l'AFI).")
    elif not cfg.issuer.lower().startswith("https://") and not settings.allow_insecure_http:
        problems.append("AFI_OIDC_ISSUER doit être en HTTPS.")
    if not cfg.client_id:
        problems.append("AFI_OIDC_CLIENT_ID est obligatoire.")
    if "openid" not in cfg.scopes.split():
        problems.append("AFI_OIDC_SCOPES doit contenir « openid ».")
    if not cfg.roles:
        problems.append("AFI_OIDC_ROLES est vide : aucun compte ne pourrait se connecter.")
    for key, role in cfg.roles:
        if role not in ROLE_PERMISSIONS:
            problems.append(f"AFI_OIDC_ROLES : rôle inconnu {role!r} (pour {key!r}).")
    for key, level in cfg.confidentialite:
        if level not in (1, 2, 3):
            problems.append(f"AFI_OIDC_CONFIDENTIALITE : niveau {level} invalide pour {key!r} (1, 2 ou 3).")
    if cfg.require_mfa and not (cfg.mfa_amr or cfg.mfa_acr):
        problems.append("MFA exigée mais aucune valeur amr/acr acceptée (AFI_OIDC_MFA_AMR / AFI_OIDC_MFA_ACR).")
    return problems


# ---------------------------------------------------------------------------------------------- réseau
def _check_url(url: str) -> None:
    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme != "https" and not (scheme == "http" and get_settings().allow_insecure_http):
        raise AuthError("idp_config", "Le fournisseur d'identité doit être joint en HTTPS.")


def _http_json(url: str, data: dict[str, str] | None = None,
               basic_auth: tuple[str, str] | None = None) -> dict[str, Any]:
    """GET (ou POST de formulaire) vers le fournisseur d'identité ; réponse JSON. Remplacée dans les tests."""
    _check_url(url)
    headers = {"Accept": "application/json", "User-Agent": "AFI-agents-IA/0.1"}
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode("ascii")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
    if basic_auth is not None:  # RFC 6749 § 2.3.1 : identifiants encodés puis Base64
        raw = f"{urllib.parse.quote(basic_auth[0], safe='')}:{urllib.parse.quote(basic_auth[1], safe='')}"
        headers["Authorization"] = "Basic " + base64.b64encode(raw.encode()).decode()
    req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=get_config().timeout_s) as resp:  # noqa: S310 - HTTPS vérifié
            payload = resp.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as exc:
        log.warning("Fournisseur d'identité : HTTP %s sur %s", exc.code, urllib.parse.urlsplit(url).path)
        raise AuthError("idp_erreur", "Le fournisseur d'identité a refusé la demande.") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        log.warning("Fournisseur d'identité injoignable : %s", exc)
        raise AuthError("idp_injoignable", "Le fournisseur d'identité est injoignable. Réessayez plus tard.") from exc
    if len(payload) > MAX_RESPONSE_BYTES:
        raise AuthError("idp_erreur", "Réponse du fournisseur d'identité trop volumineuse.")
    try:
        doc = json.loads(payload)
    except ValueError as exc:
        raise AuthError("idp_erreur", "Réponse du fournisseur d'identité illisible.") from exc
    if not isinstance(doc, dict):
        raise AuthError("idp_erreur", "Réponse du fournisseur d'identité illisible.")
    return doc


_cache: dict[str, tuple[float, Any]] = {}


def reset_cache() -> None:
    _cache.clear()


def discovery() -> dict[str, Any]:
    hit = _cache.get("discovery")
    if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
        return hit[1]
    cfg = get_config()
    doc = _http_json(cfg.issuer.rstrip("/") + "/.well-known/openid-configuration")
    if doc.get("issuer") != cfg.issuer:
        raise AuthError("idp_config", "L'émetteur annoncé par le fournisseur ne correspond pas à AFI_OIDC_ISSUER.")
    for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
        if not isinstance(doc.get(key), str):
            raise AuthError("idp_config", f"Le fournisseur d'identité n'annonce pas {key}.")
        _check_url(doc[key])
    _cache["discovery"] = (time.monotonic(), doc)
    return doc


def _jwks(force: bool = False) -> list[tuple[str | None, str | None, Any]]:
    """Clés de signature publiées : (identifiant, algorithme déclaré, clé publique)."""
    hit = _cache.get("jwks")
    now = time.monotonic()
    if hit and not force and now - hit[0] < CACHE_SECONDS:
        return hit[1]
    if hit and force and now - hit[0] < JWKS_REFRESH_MIN_SECONDS:
        return hit[1]  # pas plus d'un rechargement par minute, même avec des jetons forgés
    keys = []
    for data in _http_json(discovery()["jwks_uri"]).get("keys", []):
        if not isinstance(data, dict) or data.get("use", "sig") != "sig":
            continue
        try:
            key = jwt.PyJWK(data)
        except (jwt.PyJWKError, jwt.InvalidKeyError, ValueError, TypeError):
            continue  # type de clé non pris en charge : ignoré
        keys.append((data.get("kid"), data.get("alg"), key.key))
    _cache["jwks"] = (now, keys)
    return keys


def _signing_key(kid: str | None, alg: str) -> Any:
    for force in (False, True):  # rotation des clés : un identifiant inconnu provoque un rechargement
        keys = _jwks(force=force)
        if kid is None:
            candidates = keys if len(keys) == 1 else []
        else:
            candidates = [k for k in keys if k[0] == kid]
        for _kid, declared, key in candidates:
            if declared and declared != alg:
                raise AuthError("jeton_invalide", "Algorithme du jeton différent de celui de la clé.")
            return key
    raise AuthError("jeton_invalide", "Clé de signature inconnue.")


# ---------------------------------------------------------------------------------------------- protocole
def redirect_uri() -> str:
    return get_settings().public_url.rstrip("/") + "/auth/callback"


def code_challenge(verifier: str) -> str:
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode()


def authorization_url(state: str, nonce: str, verifier: str) -> str:
    cfg = get_config()
    params = {
        "response_type": "code", "client_id": cfg.client_id, "redirect_uri": redirect_uri(),
        "scope": cfg.scopes, "state": state, "nonce": nonce,
        "code_challenge": code_challenge(verifier), "code_challenge_method": "S256",
    }
    if cfg.acr_values:
        params["acr_values"] = cfg.acr_values
    endpoint = discovery()["authorization_endpoint"]
    return endpoint + ("&" if "?" in endpoint else "?") + urllib.parse.urlencode(params)


def exchange_code(code: str, verifier: str) -> dict[str, Any]:
    cfg = get_config()
    doc = discovery()
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(),
            "code_verifier": verifier, "client_id": cfg.client_id}
    basic = None
    if cfg.client_secret:
        methods = doc.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
        if "client_secret_basic" in methods:
            basic = (cfg.client_id, cfg.client_secret)
        else:
            data["client_secret"] = cfg.client_secret
    tokens = _http_json(doc["token_endpoint"], data, basic)
    if not isinstance(tokens.get("id_token"), str):
        raise AuthError("idp_erreur", "Le fournisseur d'identité n'a pas renvoyé de jeton d'identité.")
    return tokens


def validate_id_token(id_token: str, nonce: str) -> dict[str, Any]:
    cfg = get_config()
    try:
        header = jwt.get_unverified_header(id_token)
    except jwt.PyJWTError as exc:
        raise AuthError("jeton_invalide", "Jeton d'identité illisible.") from exc
    alg = header.get("alg")
    if alg not in ALGORITHMS:
        raise AuthError("jeton_invalide", "Algorithme de signature refusé.")
    key = _signing_key(header.get("kid"), alg)
    try:
        claims = jwt.decode(
            id_token, key=key, algorithms=[alg], audience=cfg.client_id, issuer=cfg.issuer, leeway=60,
            options={"require": ["exp", "iat", "iss", "aud", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise AuthError("jeton_expire", "Jeton d'identité expiré. Recommencez.") from exc
    except jwt.PyJWTError as exc:
        raise AuthError("jeton_invalide", "Jeton d'identité refusé.") from exc
    aud = claims.get("aud")
    if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != cfg.client_id:
        raise AuthError("jeton_invalide", "Jeton d'identité destiné à une autre application.")
    sent = claims.get("nonce")
    if not isinstance(sent, str) or not hmac.compare_digest(sent.encode("utf-8"), nonce.encode("utf-8")):
        raise AuthError("jeton_invalide", "Jeton d'identité rejoué ou sans rapport avec cette connexion.")
    return claims


# ------------------------------------------------------------------------------------ habilitations
def claim_values(claims: dict[str, Any], path: str) -> list[str]:
    """Valeurs d'une revendication : liste, chaîne, ou chemin pointé (Keycloak : realm_access.roles)."""
    node: Any = claims
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return []
        node = node[part]
    if isinstance(node, str):
        return [node]
    if isinstance(node, list):
        return [str(v) for v in node if isinstance(v, (str, int))]
    return []


def mfa_method(claims: dict[str, Any]) -> tuple[bool, str]:
    cfg = get_config()
    amr = claim_values(claims, "amr")
    acr = claims.get("acr")
    acr = str(acr) if isinstance(acr, (str, int)) else ""
    ok = bool(set(amr) & cfg.mfa_amr) or (bool(acr) and acr in cfg.mfa_acr)
    described = ",".join(amr) + (f" acr={acr}" if acr else "")
    return ok, described.strip() or "non déclarée"


def map_user(claims: dict[str, Any]) -> tuple[User, str]:
    """Utilisateur de l'application pour ces revendications, et description des facteurs utilisés."""
    cfg = get_config()
    subject = str(claims.get(cfg.id_claim) or claims.get("sub") or "")[:200]
    values: list[str] = []
    for path in cfg.claims:
        values.extend(claim_values(claims, path))
    present = set(values)
    roles = [role for key, role in cfg.roles if key in present]
    if not roles:
        raise AuthError("role_absent", "Aucun rôle AFI n'est attribué à ce compte. Contactez l'administrateur.",
                        subject)
    ok, methode = mfa_method(claims)
    if cfg.require_mfa and not ok:
        raise AuthError("mfa_absente", "L'authentification à plusieurs facteurs est exigée pour les outils internes "
                        "de l'AFI. Reconnectez-vous en validant le second facteur.",
                        subject)
    role = roles[0]
    if role in ROLES_PAR_DIRECTION:
        directions = tuple(dict.fromkeys(d for key, d in cfg.directions if key in present))
    else:
        directions = ("*",)
    levels = [level for key, level in cfg.confidentialite if key in present]
    user = User(
        id=subject, name=str(claims.get(cfg.name_claim) or subject)[:200], role=role,
        directions=directions, marches=("*",), confidentialite=max(levels, default=1),
        permissions=frozenset(ROLE_PERMISSIONS[role]),
    )
    if len(set(roles)) > 1:
        methode += f" ; rôles multiples, retenu : {role}"
    return user, methode


def end_session_url() -> str | None:
    """Déconnexion auprès du fournisseur (RP-Initiated Logout), si celui-ci la propose."""
    try:
        endpoint = discovery().get("end_session_endpoint")
    except AuthError:
        return None
    if not isinstance(endpoint, str):
        return None
    params = {"client_id": get_config().client_id,
              "post_logout_redirect_uri": get_settings().public_url.rstrip("/") + "/supervision/"}
    return endpoint + ("&" if "?" in endpoint else "?") + urllib.parse.urlencode(params)
