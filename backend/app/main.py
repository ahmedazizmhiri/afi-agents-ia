"""Point d'entrée de l'API HTTP AFI (Dalila + Marchés publics).

Lancement : `uvicorn app.main:app --reload` depuis `backend/` (voir README).
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from .core import db, llm, mission, oidc
from .core.api import router as core_router
from .core.auth_api import router as auth_router
from .core.config import FRONTEND_DIR, ConfigError, check_settings, get_settings
from .core.http_security import SecurityHeaders
from .dalila import seed as dalila_seed
from .dalila import voice
from .dalila.api import carte_router, router as dalila_router
from .dalila import mission_dalila  # noqa: F401 - enregistre la fabrique de missions « dalila »
from .dalila.mission_api import router as dalila_agent_router
from .marches import seed as marches_seed
from .marches.api import router as marches_router
from .marches import mission_agent
from .marches.mission_api import router as marches_agent_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def bootstrap() -> None:
    """Crée le schéma et charge le jeu de données de départ si la base est vide."""
    db.create_all()
    with db.session() as s:
        dalila_seed.seed(s)
        marches_seed.seed(s)
    voice.warm_up()
    llm.warm_up()
    with db.session() as s:
        mission.interrompre_orphelines(s)  # missions coupées par un redémarrage
    mission_agent.demarrer_planificateur(get_settings().agent_veille_heure)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    bootstrap()
    yield


def check_configuration() -> None:
    """Refuse de démarrer sur une configuration dangereuse ou incomplète (message explicite)."""
    settings = get_settings()
    problems = check_settings(settings)
    if settings.auth_mode == "oidc":
        problems += oidc.check_config(settings)
    problems += voice.check_config(settings)
    if problems:
        raise ConfigError("Configuration refusée :\n- " + "\n- ".join(problems))


def create_app() -> FastAPI:
    check_configuration()
    settings = get_settings()
    docs = settings.demo_mode  # la documentation interactive n'est pas exposée en production
    app = FastAPI(
        title="AFI — Agents IA (Dalila & Marchés publics)",
        version="0.1.0",
        description="Agents IA de l'AFI : Dalila (investisseurs) et Marchés publics. Les chiffres viennent des moteurs de calcul ; les décisions restent aux personnes habilitées.",
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.add_middleware(SecurityHeaders)
    app.include_router(core_router)
    app.include_router(auth_router)
    app.include_router(carte_router)
    app.include_router(dalila_agent_router)  # avant /api/dalila/...
    app.include_router(dalila_router)
    app.include_router(marches_agent_router)  # avant /api/marches/{ref}
    app.include_router(marches_router)

    @app.get("/", include_in_schema=False)
    def _root():
        return RedirectResponse("/carte/")

    if FRONTEND_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
    app.state.settings = settings
    return app


app = create_app()
