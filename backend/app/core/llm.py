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
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from .config import get_settings
from .textnorm import numbers_in

log = logging.getLogger("afi.llm")

TAG = re.compile(r"\[\[[A-Z]+:[^\]]*\]\]")


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]


@dataclass
class ChatTurn:
    """Réponse d'un tour de conversation avec outils : texte final, ou appels d'outils à exécuter."""
    content: str
    tool_calls: list[ToolCall]
    truncated: bool = False  # limite de longueur atteinte : texte coupé


class LLMProvider:
    name = "none"
    model = ""
    supports_tools = False

    def available(self) -> bool:
        return False

    def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None, *,
             max_tokens: int = 700, json_schema: dict[str, Any] | None = None,
             timeout: float | None = None) -> ChatTurn | None:
        """Un tour : messages au format neutre (system/user/assistant/tool), outils au format
        {name, description, parameters}. None si le modèle est indisponible (l'appelant se replie)."""
        return None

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


def _post_json(url: str, payload: dict[str, Any], timeout: float, headers: dict[str, str] | None = None
               ) -> dict[str, Any]:
    req = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"), method="POST",
                                 headers={"Content-Type": "application/json", **(headers or {})})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - URL fixée par la configuration
        return json.loads(resp.read().decode("utf-8"))


def _tool_call_from_text(content: str) -> list[ToolCall]:
    """Petits modèles : appel d'outil écrit dans le texte (<tool_call>{…}</tool_call> ou objet JSON seul)."""
    candidates = re.findall(r"<tool_call>\s*(\{.*?\})\s*</tool_call>", content, re.S)
    stripped = content.strip()
    if not candidates and stripped.startswith("{") and stripped.endswith("}"):
        candidates = [stripped]
    calls = []
    for i, raw in enumerate(candidates):
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict) and isinstance(data.get("name"), str):
            args = data.get("arguments") or data.get("parameters") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            calls.append(ToolCall(id=f"txt{i}", name=data["name"], arguments=args if isinstance(args, dict) else {}))
    return calls


class OllamaProvider(LLMProvider):
    """Modèle local servi par Ollama (gratuit, aucune donnée ne quitte le serveur de l'AFI)."""
    name = "ollama"
    supports_tools = True

    def __init__(self, model: str, base_url: str, timeout_s: float, num_ctx: int = 8192) -> None:
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self.num_ctx = num_ctx
        self._think = True  # « think: false » envoyé tant que le modèle l'accepte
        self._seen: tuple[float, bool] = (0.0, False)

    def available(self) -> bool:
        checked, ok = self._seen
        if time.monotonic() - checked < 30:
            return ok
        try:
            with urllib.request.urlopen(f"{self.base_url}/api/tags", timeout=1.5) as resp:  # noqa: S310
                names = {m.get("name") for m in json.loads(resp.read().decode("utf-8")).get("models", [])}
            ok = self.model in names or f"{self.model}:latest" in names
            if not ok:
                log.warning("Ollama joignable mais modèle %s absent (ollama pull %s)", self.model, self.model)
        except (OSError, ValueError):
            ok = False
        self._seen = (time.monotonic(), ok)
        return ok

    @staticmethod
    def _messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for m in messages:
            if m["role"] == "tool":
                out.append({"role": "tool", "content": m["content"], "tool_name": m.get("name", "")})
            elif m.get("tool_calls"):
                out.append({"role": "assistant", "content": m.get("content") or "",
                            "tool_calls": [{"function": {"name": c.name, "arguments": c.arguments}}
                                           for c in m["tool_calls"]]})
            else:
                out.append({"role": m["role"], "content": m.get("content") or ""})
        return out

    def chat(self, messages, tools=None, *, max_tokens=700, json_schema=None, timeout=None):
        payload: dict[str, Any] = {
            "model": self.model, "messages": self._messages(messages), "stream": False, "keep_alive": "60m",
            "options": {"temperature": 0.1, "num_ctx": self.num_ctx, "num_predict": max_tokens},
        }
        if tools:
            payload["tools"] = [{"type": "function", "function": t} for t in tools]
        if json_schema:
            payload["format"] = json_schema
        if self._think:
            payload["think"] = False
        try:
            data = _post_json(f"{self.base_url}/api/chat", payload, timeout or self.timeout_s)
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")
            if self._think and "think" in body:
                self._think = False
                return self.chat(messages, tools, max_tokens=max_tokens, json_schema=json_schema, timeout=timeout)
            log.warning("Ollama HTTP %s : %s — repli déterministe", exc.code, body[:200])
            return None
        except (OSError, ValueError) as exc:
            log.warning("Ollama injoignable (%s) — repli déterministe", exc)
            return None
        self.last_stats = {k: data.get(k) for k in ("prompt_eval_count", "prompt_eval_duration", "eval_count",
                                                     "eval_duration", "load_duration")}
        log.info("Ollama : %s", self.last_stats)
        msg = data.get("message") or {}
        content = msg.get("content") or ""
        calls = []
        for i, c in enumerate(msg.get("tool_calls") or []):
            fn = c.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except json.JSONDecodeError:
                    args = {}
            calls.append(ToolCall(id=f"c{i}", name=fn.get("name", ""), arguments=args if isinstance(args, dict) else {}))
        if not calls and tools:
            calls = _tool_call_from_text(content)
            if calls:
                content = ""
        return ChatTurn(content=content.strip(), tool_calls=calls, truncated=data.get("done_reason") == "length")

    def warm(self) -> None:
        """Charge le modèle en mémoire (premier chargement : jusqu'à une minute) avant la première question."""
        if self.available():
            self.chat([{"role": "user", "content": "OK"}], max_tokens=1)

    def generate(self, *, system: str, user: str, max_tokens: int = 1024) -> str | None:
        turn = self.chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                         max_tokens=max_tokens)
        return turn.content if turn and turn.content else None

    def extract(self, *, system: str, user: str, schema: dict[str, Any]) -> dict[str, Any] | None:
        # Extraction d'un document : sortie plus longue qu'une réponse de conversation, délai étendu
        turn = self.chat([{"role": "system", "content": system}, {"role": "user", "content": user}],
                         max_tokens=1500, json_schema=schema, timeout=max(self.timeout_s, 120))
        try:
            data = json.loads(turn.content) if turn and turn.content else None
        except json.JSONDecodeError:
            return None
        return data if isinstance(data, dict) else None


class OpenAICompatibleProvider(OllamaProvider):
    """Service compatible OpenAI (Groq, Google Gemini, OpenRouter, Mistral… offres gratuites) : même protocole
    d'outils. La clé vient de l'environnement (AFI_LLM_API_KEY), jamais du dépôt."""
    name = "openai"

    def __init__(self, model: str, base_url: str, api_key: str, timeout_s: float) -> None:
        super().__init__(model, base_url, timeout_s)
        self.api_key = api_key

    def available(self) -> bool:
        return bool(self.api_key and self.base_url and self.model)

    @staticmethod
    def _oa_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for m in messages:
            if m["role"] == "tool":
                out.append({"role": "tool", "tool_call_id": m.get("tool_call_id", ""), "content": m["content"]})
            elif m.get("tool_calls"):
                out.append({"role": "assistant", "content": m.get("content") or None,
                            "tool_calls": [{"id": c.id, "type": "function",
                                            "function": {"name": c.name, "arguments": json.dumps(c.arguments)}}
                                           for c in m["tool_calls"]]})
            else:
                out.append({"role": m["role"], "content": m.get("content") or ""})
        return out

    def chat(self, messages, tools=None, *, max_tokens=700, json_schema=None, timeout=None):
        payload: dict[str, Any] = {"model": self.model, "messages": self._oa_messages(messages),
                                   "temperature": 0.1, "max_tokens": max_tokens}
        if tools:
            payload["tools"] = [{"type": "function", "function": t} for t in tools]
            payload["tool_choice"] = "auto"
        if json_schema:
            payload["response_format"] = {"type": "json_object"}
        try:
            data = _post_json(f"{self.base_url}/chat/completions", payload, min(timeout or self.timeout_s, self.timeout_s),
                              headers={"Authorization": f"Bearer {self.api_key}"})
        except urllib.error.HTTPError as exc:
            log.warning("LLM HTTP %s : %s — repli déterministe", exc.code, exc.read().decode("utf-8", "replace")[:200])
            return None
        except (OSError, ValueError) as exc:
            log.warning("LLM injoignable (%s) — repli déterministe", exc)
            return None
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            return None
        calls = []
        for c in msg.get("tool_calls") or []:
            fn = c.get("function") or {}
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except json.JSONDecodeError:
                args = {}
            calls.append(ToolCall(id=c.get("id") or fn.get("name", ""), name=fn.get("name", ""),
                                  arguments=args if isinstance(args, dict) else {}))
        content = msg.get("content") or ""
        if not calls and tools:
            calls = _tool_call_from_text(content)
            if calls:
                content = ""
        return ChatTurn(content=content.strip(), tool_calls=calls,
                        truncated=data["choices"][0].get("finish_reason") == "length")


_DEFAULT_MODELS = {"ollama": "qwen3:4b-instruct", "anthropic": "claude-opus-5-5"}


@lru_cache(maxsize=1)
def get_provider() -> LLMProvider:
    settings = get_settings()
    model = settings.llm_model or _DEFAULT_MODELS.get(settings.llm_provider, "")
    try:
        if settings.llm_provider == "ollama":
            return OllamaProvider(model, settings.llm_base_url or "http://127.0.0.1:11434",
                                  max(settings.llm_timeout_s, 60.0))
        if settings.llm_provider == "openai":
            return OpenAICompatibleProvider(model, settings.llm_base_url, settings.llm_api_key, settings.llm_timeout_s)
        if settings.llm_provider == "anthropic":
            return AnthropicProvider(model, settings.llm_timeout_s)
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


def warm_up() -> None:
    """Au démarrage du serveur : chargement du modèle local en arrière-plan (la première réponse reste rapide)."""
    provider = get_provider()
    if type(provider) is OllamaProvider and get_settings().llm_agent:
        threading.Thread(target=provider.warm, daemon=True, name="afi-llm-warmup").start()
