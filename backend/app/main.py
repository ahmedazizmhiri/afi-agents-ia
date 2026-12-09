"""Point d'entrée de l'API HTTP AFI (Dalila + Marchés publics).

Lancement : `uvicorn app.main:app --reload` depuis `backend/` (voir README).
"""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from .core import db
from .core.api import router as core_router
from .core.config import FRONTEND_DIR, get_settings
from .dalila import seed as dalila_seed
from .dalila.api import carte_router, router as dalila_router
from .marches import seed as marches_seed
from .marches.api import router as marches_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def bootstrap() -> None:
    """Crée le schéma et charge les données de démonstration si la base est vide."""
    db.create_all()
    with db.session() as s:
        dalila_seed.seed(s)
        marches_seed.seed(s)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    bootstrap()
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(
        title="AFI — Agents IA (Dalila & Marchés publics)",
        version="0.1.0",
        description="Prototype Hackathon AGENTIC. Faits séparés de la génération ; décisions réservées aux humains.",
        lifespan=lifespan,
    )
    app.include_router(core_router)
    app.include_router(carte_router)
    app.include_router(dalila_router)
    app.include_router(marches_router)

    @app.get("/", include_in_schema=False)
    def _root():
        return RedirectResponse("/carte/")

    if FRONTEND_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
    app.state.settings = settings
    return app


app = create_app()
