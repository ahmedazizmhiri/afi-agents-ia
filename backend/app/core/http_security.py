"""En-têtes de sécurité HTTP ajoutés à chaque réponse.

- Pages HTML : politique de sécurité du contenu (CSP) stricte pour les scripts (`'self'` + Leaflet sur unpkg,
  chargé avec contrôle d'intégrité), pas d'objets, pas d'intégration dans un cadre tiers, micro réservé au site.
- Toutes les réponses : `nosniff`, politique de référent, isolation de la fenêtre.
- API et authentification : `Cache-Control: no-store` (données d'agents, jetons).
- HTTPS : HSTS. Derrière le proxy inverse, uvicorn reconnaît le schéma grâce à `X-Forwarded-Proto`
  (`--proxy-headers`, proxy de confiance dans `--forwarded-allow-ips`). Voir docs/exploitation.md.
"""
from __future__ import annotations

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self' https://unpkg.com",
    # Les styles en ligne restent permis (attributs style des gabarits) ; aucun script en ligne ne l'est.
    "style-src 'self' 'unsafe-inline' https://unpkg.com",
    "img-src 'self' data: https://tile.openstreetmap.org https://unpkg.com",
    "font-src 'self'",
    "connect-src 'self'",
    "media-src 'self' blob:",  # lecture des réponses par la voix hébergée
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])
HSTS = "max-age=31536000"
# La documentation OpenAPI (mode local seulement) charge ses propres scripts : pas de CSP sur ces pages.
CSP_EXEMPT = ("/docs", "/redoc")
NO_STORE_PREFIXES = ("/api/", "/auth/", "/carte/chatbot", "/carte/voix")


class SecurityHeaders:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")
        https = scope.get("scheme") == "https"

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers.setdefault("X-Content-Type-Options", "nosniff")
                # OpenStreetMap exige un référent valide pour ses tuiles : l'origine seule est transmise.
                headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
                headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
                if headers.get("content-type", "").startswith("text/html"):
                    headers.setdefault("X-Frame-Options", "DENY")
                    headers.setdefault("Permissions-Policy",
                                       "camera=(), geolocation=(), payment=(), usb=(), microphone=(self)")
                    if not path.startswith(CSP_EXEMPT):
                        headers.setdefault("Content-Security-Policy",
                                           CSP + ("; upgrade-insecure-requests" if https else ""))
                if path.startswith(NO_STORE_PREFIXES):
                    headers.setdefault("Cache-Control", "no-store")
                if https:
                    headers.setdefault("Strict-Transport-Security", HSTS)
            await send(message)

        await self.app(scope, receive, send_with_headers)
