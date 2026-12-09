"""Adaptateur LLM interchangeable (BNF10) et garde-fou factuel.

Règles d'usage dans ce projet :
- Le LLM ne produit JAMAIS un fait : il extrait l'intention d'une question ou reformule un brouillon
  déjà construit à partir des données. Les prix, surfaces, délais, seuils viennent des moteurs déterministes.
- Toute sortie de reformulation passe par `guard_reformulation` : un nombre ou une balise absent du brouillon
  entraîne le rejet et le retour au texte déterministe (fallback garanti, BNF4).
- Le texte envoyé est anonymisé au préalable (core.pii) : aucune donnée personnelle vers un service externe.
- En cas d'indisponibilité, de délai dépassé ou de refus, l'appelant reçoit None et continue sans LLM.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from .config import get_settings
from .textnorm import numbers_in

log = logging.getLogger("afi.llm")

TAG = re.compile(r"\[\[[A-Z]+:[^\]]*\]\]")


class LLMProvider:
    name = "none"

    def available(self) -> bool:
        return False

    def extract(self, *, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any] | None:
        return None

    def generate(self, *, system: str, user: str, max_tokens: int = 1024) -> str | None:
        return None


class NullProvider(LLMProvider):
    """Mode 100 % déterministe (par défaut)."""


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, model: str, timeout_s: float) -> None:
        import anthropic  # import paresseux : dépendance optionnelle

        self._anthropic = anthropic
        self.model = model
        # Un seul nouvel essai et un délai court : la réponse écrite doit rester sous 35 s (BNF2).
        self.client = anthropic.Anthropic(timeout=timeout_s, max_retries=1)

    def available(self) -> bool:
        return True

    def _create(self, *, system: str, user: str, max_tokens: int, output_format: dict | None) -> str | None:
        output_config: dict[str, Any] = {"effort": "low"}
        if output_format is not None:
            output_config["format"] = output_format
        try:
            response = self.client.beta.messages.create(
                model=self.model,
                max_tokens=max_tokens,
                system=system,
                messages=[{"role": "user", "content": user}],
                output_config=output_config,
                # Repli côté serveur si le modèle principal décline la requête.
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except self._anthropic.APIStatusError as exc:
            log.warning("LLM indisponible (HTTP %s) — repli déterministe", exc.status_code)
            return None
        except self._anthropic.APIConnectionError:
            log.warning("LLM injoignable — repli déterministe")
            return None
        if response.stop_reason in {"refusal", "max_tokens"}:
            log.warning("LLM stop_reason=%s — repli déterministe", response.stop_reason)
            return None
        return next((b.text for b in response.content if b.type == "text"), None)

    def extract(self, *, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any] | None:
        text = self._create(system=system, user=user, max_tokens=2048,
                            output_format={"type": "json_schema", "schema": schema})
        if not text:
            return None
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None

    def generate(self, *, system: str, user: str, max_tokens: int = 1024) -> str | None:
        return self._create(system=system, user=user, max_tokens=max_tokens, output_format=None)


@lru_cache(maxsize=1)
def get_provider() -> LLMProvider:
    settings = get_settings()
    if settings.llm_provider == "anthropic":
        try:
            return AnthropicProvider(settings.llm_model, settings.llm_timeout_s)
        except Exception as exc:  # SDK absent ou identifiants manquants
            log.warning("Moteur LLM non initialisé (%s) — mode déterministe", exc)
    return NullProvider()


@dataclass
class GuardResult:
    ok: bool
    reasons: list[str]


def guard_reformulation(draft: str, candidate: str) -> GuardResult:
    """Accepte une reformulation seulement si elle n'ajoute ni nombre ni balise et n'en retire aucune."""
    reasons: list[str] = []
    allowed = {round(n, 4) for n in numbers_in(TAG.sub(" ", draft))}
    for n in numbers_in(TAG.sub(" ", candidate)):
        if round(n, 4) not in allowed:
            reasons.append(f"nombre absent des données : {n:g}")
    draft_tags = TAG.findall(draft)
    cand_tags = TAG.findall(candidate)
    if sorted(draft_tags) != sorted(cand_tags):
        reasons.append("balises ZONE/LOT/CHOIX/PDF modifiées")
    if not candidate.strip():
        reasons.append("réponse vide")
    return GuardResult(ok=not reasons, reasons=reasons)
