"""Configuration centralisée, lue depuis l'environnement (et un fichier .env local facultatif).

Aucune clé n'est stockée dans le dépôt (BNF9) : voir `.env.example`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
ROOT_DIR = BACKEND_DIR.parent
DATA_DIR = BACKEND_DIR / "data"
VAR_DIR = Path(os.environ.get("AFI_VAR_DIR", BACKEND_DIR / "var"))
FRONTEND_DIR = ROOT_DIR / "frontend"


def _load_dotenv() -> None:
    """Charge un `.env` minimal (clé=valeur) sans dépendance externe. L'environnement réel prime."""
    for candidate in (BACKEND_DIR / ".env", ROOT_DIR / ".env"):
        if not candidate.is_file():
            continue
        for raw in candidate.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "oui", "on"}


@dataclass(frozen=True)
class Settings:
    database_url: str
    demo_mode: bool
    # Moteur LLM : "none" (100 % déterministe) ou "anthropic". Interchangeable par configuration (BNF10).
    llm_provider: str
    llm_model: str
    llm_timeout_s: float
    llm_reformulate: bool
    # Dalila
    max_question_chars: int
    max_history_messages: int
    learning_min_sessions: int
    source_refresh_days: int
    # Sécurité
    auth_mode: str  # "demo" (jetons de démonstration) — SSO/MFA à brancher en production
    store_audio: bool


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    _load_dotenv()
    VAR_DIR.mkdir(parents=True, exist_ok=True)
    default_db = f"sqlite:///{(VAR_DIR / 'afi.db').as_posix()}"
    return Settings(
        database_url=os.environ.get("AFI_DATABASE_URL", default_db),
        demo_mode=_bool("AFI_DEMO_MODE", True),
        llm_provider=os.environ.get("AFI_LLM_PROVIDER", "none").strip().lower(),
        llm_model=os.environ.get("AFI_LLM_MODEL", "claude-opus-5-5"),
        llm_timeout_s=float(os.environ.get("AFI_LLM_TIMEOUT_S", "20")),
        llm_reformulate=_bool("AFI_LLM_REFORMULATE", False),
        max_question_chars=int(os.environ.get("AFI_MAX_QUESTION_CHARS", "500")),
        max_history_messages=int(os.environ.get("AFI_MAX_HISTORY", "20")),
        learning_min_sessions=int(os.environ.get("AFI_LEARNING_MIN_SESSIONS", "3")),
        source_refresh_days=int(os.environ.get("AFI_SOURCE_REFRESH_DAYS", "7")),
        auth_mode=os.environ.get("AFI_AUTH_MODE", "demo"),
        store_audio=_bool("AFI_STORE_AUDIO", False),
    )
