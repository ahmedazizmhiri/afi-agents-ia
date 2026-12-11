"""Point d'entrée Vercel : le préréglage FastAPI détecte `app` dans ce fichier à la racine du dépôt.

Sur Vercel, seul /tmp est inscriptible, et chaque instance a le sien. La base SQLite y est créée et remplie avec
les données de démonstration à chaque démarrage à froid : ce qui est saisi en ligne (supervision, audit,
sessions) ne survit pas au redémarrage de l'instance. Les données réelles de l'AFI ne sont jamais déployées
(voir `.vercelignore` et docs/deploiement-vercel.md).

En local, lancer l'application comme d'habitude depuis `backend/` (voir README) : ce fichier n'y sert pas.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent / "backend"
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

if os.environ.get("VERCEL"):  # variable posée par Vercel à l'exécution
    os.environ.setdefault("AFI_VAR_DIR", "/tmp/afi")

from app.main import app, bootstrap  # noqa: E402

# Schéma et données de démonstration avant la première requête, même si l'événement « lifespan » n'était pas
# exécuté par la plateforme (bootstrap est idempotent : il ne remplit qu'une base vide).
bootstrap()

__all__ = ["app"]
