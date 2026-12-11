"""Configuration centralisée, lue depuis l'environnement (et un fichier .env local facultatif).

Aucune clé n'est stockée dans le dépôt (BNF9) : voir `.env.example`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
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


def env_bool(name: str, default: bool) -> bool:
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "oui", "on"}


_bool = env_bool


class ConfigError(RuntimeError):
    """Configuration refusée au démarrage (dangereuse ou incomplète)."""


@dataclass(frozen=True)
class Settings:
    database_url: str
    demo_mode: bool
    # Moteur LLM (BNF10) : "none" (100 % déterministe), "ollama" (modèle local, gratuit, données sur place),
    # "openai" (service compatible OpenAI : Groq, Gemini, OpenRouter…) ou "anthropic".
    llm_provider: str
    llm_model: str
    llm_timeout_s: float
    llm_reformulate: bool
    llm_base_url: str  # adresse du serveur de modèle (Ollama : http://127.0.0.1:11434 ; OpenAI-compatible : …/v1)
    llm_agent: bool  # l'agent à outils orchestre les réponses quand un modèle est joignable
    agent_veille_heure: str  # veille autonome quotidienne des marchés (« 07:30 ») ; vide : désactivée
    # Dalila
    max_question_chars: int
    max_history_messages: int
    learning_min_sessions: int
    source_refresh_days: int
    # Sécurité
    auth_mode: str  # "demo" (jetons publics de démonstration) | "oidc" (SSO de l'AFI, MFA exigée)
    store_audio: bool
    public_url: str  # adresse publique, en HTTPS (redirections du SSO, cookies) ; inutile en démo
    allow_insecure_http: bool  # essais locaux du SSO sans HTTPS uniquement
    session_hours: float  # durée maximale d'une session
    session_idle_minutes: float  # déconnexion après inactivité
    # Voix de Dalila : "navigateur" (API Web Speech) | "heberge" (moteurs installés sur les serveurs de l'AFI)
    voice_mode: str
    stt_model: str  # dossier d'un modèle faster-whisper (vide : dictée désactivée)
    stt_compute: str  # int8 (processeur), float16 (GPU)…
    tts_voices: str  # « fr=/chemin/fr_FR-siwis-medium.onnx;ar=… » (vide : lecture désactivée)
    voice_max_seconds: float
    voice_max_bytes: int
    voice_workers: int  # traitements vocaux simultanés ; au-delà, réponse 503 (le visiteur peut écrire)
    # Sauvegardes
    backup_dir: Path
    backup_keep: int
    backup_key: str = field(default="", repr=False)  # clé de chiffrement des sauvegardes (jamais affichée)
    llm_api_key: str = field(default="", repr=False)  # clé du service de modèle (jamais affichée ni journalisée)

    @property
    def https(self) -> bool:
        return self.public_url.lower().startswith("https://")


AUTH_MODES = {"demo", "oidc"}
VOICE_MODES = {"navigateur", "heberge"}


def check_settings(s: Settings) -> list[str]:
    """Combinaisons refusées au démarrage. Les réglages propres au SSO sont vérifiés par `oidc.check_config`."""
    problems = []
    if s.auth_mode not in AUTH_MODES:
        problems.append(f"AFI_AUTH_MODE={s.auth_mode!r} inconnu (valeurs : demo, oidc).")
    if s.auth_mode == "demo" and not s.demo_mode:
        problems.append("Les jetons de démonstration sont publics : AFI_AUTH_MODE=demo exige AFI_DEMO_MODE=true. "
                        "En production, utilisez AFI_AUTH_MODE=oidc (SSO de l'AFI).")
    if s.auth_mode == "oidc":
        if not s.public_url:
            problems.append("AFI_PUBLIC_URL est obligatoire avec le SSO (ex. https://agents.afi.nat.tn).")
        elif not s.https and not s.allow_insecure_http:
            problems.append("AFI_PUBLIC_URL doit être en HTTPS (AFI_ALLOW_INSECURE_HTTP=true : essais locaux seulement).")
    if s.session_hours <= 0 or s.session_idle_minutes <= 0:
        problems.append("AFI_SESSION_HOURS et AFI_SESSION_IDLE_MINUTES doivent être positifs.")
    if s.backup_keep < 1:
        problems.append("AFI_BACKUP_KEEP doit valoir au moins 1.")
    if s.voice_mode not in VOICE_MODES:
        problems.append(f"AFI_VOICE_MODE={s.voice_mode!r} inconnu (valeurs : navigateur, heberge).")
    if not (1 <= s.voice_max_seconds <= 120) or s.voice_max_bytes < 10_000 or s.voice_workers < 1:
        problems.append("Limites vocales invalides (AFI_VOICE_MAX_SECONDS 1–120, AFI_VOICE_MAX_BYTES, AFI_VOICE_WORKERS ≥ 1).")
    return problems


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    _load_dotenv()
    VAR_DIR.mkdir(parents=True, exist_ok=True)
    default_db = f"sqlite:///{(VAR_DIR / 'afi.db').as_posix()}"
    return Settings(
        database_url=os.environ.get("AFI_DATABASE_URL", default_db),
        demo_mode=_bool("AFI_DEMO_MODE", True),
        llm_provider=os.environ.get("AFI_LLM_PROVIDER", "none").strip().lower(),
        llm_model=os.environ.get("AFI_LLM_MODEL", "").strip(),
        llm_timeout_s=float(os.environ.get("AFI_LLM_TIMEOUT_S", "20")),
        llm_reformulate=_bool("AFI_LLM_REFORMULATE", False),
        llm_base_url=os.environ.get("AFI_LLM_BASE_URL", "").strip().rstrip("/"),
        llm_agent=_bool("AFI_LLM_AGENT", True),
        agent_veille_heure=os.environ.get("AFI_AGENT_VEILLE_HEURE", "").strip(),
        max_question_chars=int(os.environ.get("AFI_MAX_QUESTION_CHARS", "500")),
        max_history_messages=int(os.environ.get("AFI_MAX_HISTORY", "20")),
        learning_min_sessions=int(os.environ.get("AFI_LEARNING_MIN_SESSIONS", "3")),
        source_refresh_days=int(os.environ.get("AFI_SOURCE_REFRESH_DAYS", "7")),
        auth_mode=os.environ.get("AFI_AUTH_MODE", "demo").strip().lower(),
        store_audio=_bool("AFI_STORE_AUDIO", False),
        public_url=os.environ.get("AFI_PUBLIC_URL", "").strip().rstrip("/"),
        allow_insecure_http=_bool("AFI_ALLOW_INSECURE_HTTP", False),
        session_hours=float(os.environ.get("AFI_SESSION_HOURS", "8")),
        session_idle_minutes=float(os.environ.get("AFI_SESSION_IDLE_MINUTES", "30")),
        voice_mode=os.environ.get("AFI_VOICE_MODE", "navigateur").strip().lower(),
        stt_model=os.environ.get("AFI_STT_MODEL", "").strip(),
        stt_compute=os.environ.get("AFI_STT_COMPUTE", "int8").strip(),
        tts_voices=os.environ.get("AFI_TTS_VOIX", "").strip(),
        voice_max_seconds=float(os.environ.get("AFI_VOICE_MAX_SECONDS", "30")),
        voice_max_bytes=int(os.environ.get("AFI_VOICE_MAX_BYTES", "1500000")),
        voice_workers=int(os.environ.get("AFI_VOICE_WORKERS", "2")),
        backup_dir=Path(os.environ.get("AFI_BACKUP_DIR", VAR_DIR / "sauvegardes")),
        backup_keep=int(os.environ.get("AFI_BACKUP_KEEP", "14")),
        backup_key=os.environ.get("AFI_BACKUP_KEY", "").strip(),
        llm_api_key=os.environ.get("AFI_LLM_API_KEY", "").strip(),
    )
