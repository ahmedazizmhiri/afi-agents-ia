"""SSO de l'AFI (OpenID Connect) avec MFA : fournisseur d'identité simulé, jetons RS256 réellement signés."""
from __future__ import annotations

import json
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.core import audit, oidc, sessions
from app.core.auth_api import safe_next
from app.core.config import check_settings, get_settings
from app.core.rbac import User

ISSUER = "https://idp.afi.test/realms/afi"
CLIENT_ID = "afi-agents"
SECRET = "secret-client-de-test-suffisamment-long-pour-hs256"


class FakeIdP:
    """Fournisseur OpenID Connect minimal : découverte, JWKS, point de jeton avec contrôle PKCE."""

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.codes: dict[str, dict] = {}
        self.calls: list[str] = []

    def jwks(self) -> dict:
        jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
        jwk.update({"kid": "cle-1", "use": "sig", "alg": "RS256"})
        return {"keys": [jwk]}

    def http(self, url: str, data: dict | None = None, basic_auth: tuple | None = None) -> dict:
        self.calls.append(url)
        if url == f"{ISSUER}/.well-known/openid-configuration":
            return {"issuer": ISSUER, "authorization_endpoint": f"{ISSUER}/auth", "token_endpoint": f"{ISSUER}/token",
                    "jwks_uri": f"{ISSUER}/certs", "end_session_endpoint": f"{ISSUER}/logout",
                    "token_endpoint_auth_methods_supported": ["client_secret_basic"]}
        if url == f"{ISSUER}/certs":
            return self.jwks()
        if url == f"{ISSUER}/token":
            assert basic_auth == (CLIENT_ID, SECRET)
            grant = self.codes.pop(data["code"], None)
            if grant is None or oidc.code_challenge(data["code_verifier"]) != grant["challenge"]:
                raise oidc.AuthError("idp_erreur", "Le fournisseur d'identité a refusé la demande.")
            assert data["redirect_uri"] == grant["redirect_uri"]
            return {"id_token": grant["token"], "token_type": "Bearer"}
        raise AssertionError(f"URL inattendue : {url}")

    def claims(self, nonce: str, **extra) -> dict:
        now = int(time.time())
        base = {"iss": ISSUER, "aud": CLIENT_ID, "sub": "f3a1-agent", "iat": now, "exp": now + 300,
                "nonce": nonce, "preferred_username": "s.benali", "name": "Salma Ben Ali",
                "groups": ["AFI-Agents"], "amr": ["pwd", "otp"]}
        base.update(extra)
        return {k: v for k, v in base.items() if v is not None}

    def sign(self, claims: dict, key=None, kid: str = "cle-1", alg: str = "RS256") -> str:
        return jwt.encode(claims, key or self.key, algorithm=alg, headers={"kid": kid})

    def approve(self, authorize_url: str, token: str | None = None, **extra) -> tuple[str, str]:
        """L'agent s'authentifie : retourne (code, state) comme le ferait la redirection de l'IdP."""
        q = {k: v[0] for k, v in parse_qs(urlsplit(authorize_url).query).items()}
        assert q["code_challenge_method"] == "S256" and q["response_type"] == "code"
        code = f"code-{len(self.codes)}-{time.time_ns()}"
        self.codes[code] = {"challenge": q["code_challenge"], "redirect_uri": q["redirect_uri"],
                            "token": token or self.sign(self.claims(q["nonce"], **extra))}
        return code, q["state"]


@pytest.fixture()
def idp(client, monkeypatch):  # noqa: ARG001 - le client initialise la base
    env = {
        "AFI_AUTH_MODE": "oidc", "AFI_PUBLIC_URL": "https://testserver",
        "AFI_OIDC_ISSUER": ISSUER, "AFI_OIDC_CLIENT_ID": CLIENT_ID, "AFI_OIDC_CLIENT_SECRET": SECRET,
        "AFI_OIDC_ROLES": "AFI-Agents=agent_afi;AFI-Acheteurs=acheteur;CN=DG,OU=AFI=direction_generale",
        "AFI_OIDC_DIRECTIONS": "AFI-DT=DT;AFI-DAF=DAF",
        "AFI_OIDC_CONFIDENTIALITE": "AFI-Restreint=2;AFI-Confidentiel=3",
    }
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    _reset()
    fake = FakeIdP()
    monkeypatch.setattr(oidc, "_http_json", fake.http)
    yield fake
    monkeypatch.undo()
    _reset()


def _reset() -> None:
    get_settings.cache_clear()
    oidc.get_config.cache_clear()
    oidc.reset_cache()


@pytest.fixture()
def browser(client):
    from app.main import app

    return TestClient(app, base_url="https://testserver")


def login(browser: TestClient, idp: FakeIdP, next_url: str = "/supervision/", token: str | None = None, **extra):
    r = browser.get("/auth/login", params={"next": next_url}, follow_redirects=False)
    assert r.status_code == 302, r.text
    code, state = idp.approve(r.headers["location"], token=token, **extra)
    return browser.get("/auth/callback", params={"code": code, "state": state}, follow_redirects=False)


def nonce_of(browser: TestClient) -> tuple[str, str]:
    """Lance une connexion et rend (state, nonce) pour forger un jeton sur mesure."""
    r = browser.get("/auth/login", follow_redirects=False)
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    return r.headers["location"], q["nonce"]


# ------------------------------------------------------------------------------------------------- parcours
def test_connexion_sso_complete(idp, browser, db):
    r = login(browser, idp)
    assert r.status_code == 303 and r.headers["location"] == "/supervision/"
    cookie = next(h for h in r.headers.get_list("set-cookie") if h.startswith("afi_session="))
    assert "HttpOnly" in cookie and "Secure" in cookie and "samesite=lax" in cookie.lower()

    me = browser.get("/api/me").json()
    assert me["role"] == "agent_afi" and me["id"] == "s.benali" and me["name"] == "Salma Ben Ali"
    assert me["auth_mode"] == "oidc" and len(me["csrf"]) >= 32
    assert "dalila.learning.review" in me["permissions"]
    assert browser.get("/api/dalila/apprentissage").status_code == 200

    # La base ne garde que l'empreinte du jeton de session
    token = browser.cookies.get("afi_session")
    stored = db.execute(select(sessions.AuthSession).order_by(sessions.AuthSession.id.desc())).scalars().first()
    assert stored.token_hash == sessions.digest(token) and token not in json.dumps(stored.__dict__, default=str)

    last = db.execute(select(audit.AuditEntry).order_by(audit.AuditEntry.id.desc())).scalars().first()
    assert last.action == "auth.connexion" and last.actor == "s.benali" and "otp" in last.details
    assert audit.verify(db)["ok"]


def test_csrf_et_deconnexion(idp, browser, db):
    login(browser, idp)
    csrf = browser.get("/api/me").json()["csrf"]
    assert browser.post("/auth/logout").status_code == 403  # sans jeton anti-CSRF
    assert browser.post("/auth/logout", headers={"X-AFI-CSRF": "faux"}).status_code == 403
    r = browser.post("/auth/logout", headers={"X-AFI-CSRF": csrf})
    assert r.status_code == 200 and r.json()["deconnexion_idp"].startswith(f"{ISSUER}/logout?client_id=")
    assert browser.get("/api/me").json()["role"] == "visiteur"
    assert browser.get("/api/dalila/apprentissage").status_code == 401
    last = db.execute(select(audit.AuditEntry).order_by(audit.AuditEntry.id.desc())).scalars().first()
    assert last.action == "auth.deconnexion"


def test_jetons_de_demo_refuses_avec_le_sso(idp, browser):
    r = browser.get("/api/me", headers={"Authorization": "Bearer demo-admin"})
    assert r.status_code == 401
    assert browser.get("/api/demo/users").json() == []


def test_session_expiree_ou_inactive(idp, browser, db):
    login(browser, idp)
    token = browser.cookies.get("afi_session")
    sid = db.execute(select(sessions.AuthSession.id).where(
        sessions.AuthSession.token_hash == sessions.digest(token))).scalar_one()
    old = datetime.now(timezone.utc) - timedelta(minutes=31)
    db.execute(update(sessions.AuthSession).where(sessions.AuthSession.id == sid).values(last_seen_at=old))
    db.commit()
    assert browser.get("/api/me").json()["role"] == "visiteur"  # inactivité > 30 min

    login(browser, idp)
    token = browser.cookies.get("afi_session")
    past = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.execute(update(sessions.AuthSession).where(
        sessions.AuthSession.token_hash == sessions.digest(token)).values(expires_at=past))
    db.commit()
    assert browser.get("/api/me").json()["role"] == "visiteur"  # durée maximale atteinte


# ---------------------------------------------------------------------------------------------------- refus
def test_mfa_exigee(idp, browser, db):
    r = login(browser, idp, amr=["pwd"])
    assert r.status_code == 403 and "plusieurs facteurs" in r.text and "afi_session" not in browser.cookies
    last = db.execute(select(audit.AuditEntry).order_by(audit.AuditEntry.id.desc())).scalars().first()
    assert last.action == "auth.refus" and json.loads(last.details) == {"motif": "mfa_absente"}


def test_compte_sans_role_afi(idp, browser):
    r = login(browser, idp, groups=["Invites"])
    assert r.status_code == 403 and "Aucun rôle AFI" in r.text


@pytest.mark.parametrize("cas", ["autre_cle", "audience", "emetteur", "expire", "nonce", "hs256", "sans_kid"])
def test_jetons_d_identite_invalides(idp, browser, cas):
    url, nonce = nonce_of(browser)
    claims = idp.claims(nonce)
    if cas == "autre_cle":
        token = idp.sign(claims, key=idp.other_key)
    elif cas == "audience":
        token = idp.sign({**claims, "aud": "autre-application"})
    elif cas == "emetteur":
        token = idp.sign({**claims, "iss": "https://ailleurs.test"})
    elif cas == "expire":
        token = idp.sign({**claims, "iat": int(time.time()) - 900, "exp": int(time.time()) - 300})
    elif cas == "nonce":
        token = idp.sign({**claims, "nonce": "rejoue"})
    elif cas == "hs256":  # confusion d'algorithme : signature symétrique avec le secret client
        token = jwt.encode(claims, SECRET, algorithm="HS256", headers={"kid": "cle-1"})
    else:
        token = idp.sign(claims, kid="inconnue")
    code, state = idp.approve(url, token=token)
    r = browser.get("/auth/callback", params={"code": code, "state": state}, follow_redirects=False)
    assert r.status_code == 400 and r.headers["content-type"].startswith("text/html")
    assert "afi_session" not in browser.cookies


def test_etat_a_usage_unique_et_lie_au_navigateur(idp, browser, client):
    from app.main import app

    r = browser.get("/auth/login", follow_redirects=False)
    code, state = idp.approve(r.headers["location"])
    params = {"code": code, "state": state}
    # Un autre navigateur, avec ou sans son propre cookie de connexion, ne peut ni utiliser ni annuler ce lien
    other = TestClient(app, base_url="https://testserver")
    assert other.get("/auth/callback", params=params, follow_redirects=False).status_code == 400
    other.get("/auth/login", follow_redirects=False)
    assert other.get("/auth/callback", params=params, follow_redirects=False).status_code == 400
    assert "afi_session" not in other.cookies
    # Le navigateur d'origine se connecte ; l'état est alors consommé et ne peut pas resservir
    assert browser.get("/auth/callback", params=params, follow_redirects=False).status_code == 303
    assert browser.get("/auth/callback", params=params, follow_redirects=False).status_code == 400


def test_pkce_verifie_par_le_fournisseur(idp, browser):
    r = browser.get("/auth/login", follow_redirects=False)
    code, state = idp.approve(r.headers["location"])
    idp.codes[code]["challenge"] = oidc.code_challenge("un-autre-verificateur")
    r = browser.get("/auth/callback", params={"code": code, "state": state}, follow_redirects=False)
    assert r.status_code == 502


def test_pas_de_redirection_ouverte(idp, browser):
    for bad in ("https://evil.test/", "//evil.test/x", "/\\evil.test", "/api/audit", "javascript:alert(1)"):
        assert safe_next(bad) == "/supervision/"
    assert safe_next("/static/marches/index.html#suivi") == "/static/marches/index.html#suivi"
    r = login(browser, idp, next_url="https://evil.test/")
    assert r.headers["location"] == "/supervision/"


# ------------------------------------------------------------------------------------------ habilitations
def test_correspondance_roles_directions_confidentialite(idp, monkeypatch):
    monkeypatch.setenv("AFI_OIDC_CLAIMS", "groups,realm_access.roles")
    oidc.get_config.cache_clear()
    user, methode = oidc.map_user(idp.claims("n", groups=["AFI-Acheteurs", "AFI-DT", "AFI-Restreint"],
                                             amr=["pwd", "mfa"]))
    assert (user.role, user.directions, user.confidentialite) == ("acheteur", ("DT",), 2)
    assert "mfa" in methode
    # Acheteur sans direction affectée : aucun marché rattaché à une direction (refus par défaut)
    lone, _ = oidc.map_user(idp.claims("n", groups=["AFI-Acheteurs"]))
    assert lone.directions == () and lone.confidentialite == 1
    assert not lone.sees_marche("M-1", "DT", 1) and lone.sees_marche("M-2", None, 1)
    # Rôle transverse issu d'un DN LDAP (contient des « = ») ; revendication imbriquée façon Keycloak
    dg, _ = oidc.map_user(idp.claims("n", groups=None, realm_access={"roles": ["CN=DG,OU=AFI", "AFI-Confidentiel"]}))
    assert dg.role == "direction_generale" and dg.directions == ("*",) and dg.confidentialite == 3


def test_mfa_par_acr(idp, monkeypatch):
    monkeypatch.setenv("AFI_OIDC_MFA_ACR", "urn:afi:loa:2")
    oidc.get_config.cache_clear()
    user, _ = oidc.map_user(idp.claims("n", amr=None, acr="urn:afi:loa:2"))
    assert user.role == "agent_afi"
    with pytest.raises(oidc.AuthError):
        oidc.map_user(idp.claims("n", amr=None, acr="1"))


# ------------------------------------------------------------------------------------------- configuration
def test_configurations_refusees_au_demarrage(monkeypatch):
    base = get_settings()
    try:
        assert check_settings(base) == []
        from dataclasses import replace

        assert any("jetons de démonstration sont publics" in p
                   for p in check_settings(replace(base, demo_mode=False)))
        assert any("HTTPS" in p for p in check_settings(replace(base, auth_mode="oidc",
                                                                 public_url="http://agents.afi.test")))
        assert any("AFI_PUBLIC_URL est obligatoire" in p for p in check_settings(replace(base, auth_mode="oidc")))
        monkeypatch.setenv("AFI_OIDC_ISSUER", "http://idp.test")
        monkeypatch.setenv("AFI_OIDC_ROLES", "AFI-X=superutilisateur")
        oidc.get_config.cache_clear()
        problems = oidc.check_config(replace(base, auth_mode="oidc", public_url="https://a.test"))
        assert any("rôle inconnu" in p for p in problems)
        assert any("AFI_OIDC_ISSUER doit être en HTTPS" in p for p in problems)
        assert any("AFI_OIDC_CLIENT_ID" in p for p in problems)
    finally:
        monkeypatch.undo()
        oidc.get_config.cache_clear()


def test_mode_demo_inchange(client):
    assert client.get("/auth/login", follow_redirects=False).status_code == 404
    me = client.get("/api/me", headers={"Authorization": "Bearer demo-agent-afi"}).json()
    assert me["auth_mode"] == "demo" and "csrf" not in me


def test_utilisateur_anonyme_sans_direction():
    anon = User(id="x", name="x", role="acheteur", directions=(), marches=("*",))
    assert not anon.sees_marche("M", "DAF", 1)


def test_nouvelle_connexion_revoque_l_ancienne_session(idp, browser):
    from app.main import app

    login(browser, idp)
    first = browser.cookies.get("afi_session")
    login(browser, idp)
    assert browser.cookies.get("afi_session") != first
    stale = TestClient(app, base_url="https://testserver", cookies={"afi_session": first})
    assert stale.get("/api/me").json()["role"] == "visiteur"
