"""Boucle d'agent à outils, commune à Dalila et aux assistants des marchés publics.

Le modèle de langage choisit les outils et leurs arguments, enchaîne plusieurs appels si la question le demande
(recherche, puis avantages, puis procédure…) et rédige une courte synthèse. Les outils sont les moteurs
déterministes du projet : ce sont eux, et eux seuls, qui produisent les chiffres, références et délais.

Garanties :
- nombre d'étapes et durée bornés (réponse sous 35 s, BNF2) ;
- un outil inconnu, des arguments invalides ou une exception deviennent un message d'erreur rendu au modèle,
  jamais une panne ;
- la synthèse finale passe par `guard_synthesis` : un nombre absent des résultats d'outils et de la question
  entraîne son rejet (les blocs déterministes restent affichés) ;
- toute défaillance du modèle renvoie `AgentRun.ok = False` : l'appelant applique ses règles habituelles.
"""
from __future__ import annotations

import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from .llm import TAG, LLMProvider, ToolCall
from .textnorm import numbers_in

log = logging.getLogger("afi.agent")


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    run: Callable[[dict[str, Any]], Any]  # renvoie des faits sérialisables en JSON (compacts)
    label: str = ""  # libellé lisible pour la trace affichée aux utilisateurs

    def spec(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description, "parameters": self.parameters}


@dataclass
class Step:
    outil: str
    libelle: str
    arguments: dict[str, Any]
    resultat: str
    ok: bool
    ms: int

    def to_dict(self) -> dict[str, Any]:
        return {"outil": self.outil, "libelle": self.libelle, "arguments": self.arguments,
                "resultat": self.resultat, "ok": self.ok, "ms": self.ms}


@dataclass
class AgentRun:
    ok: bool
    modele: str
    fournisseur: str
    etapes: list[Step] = field(default_factory=list)
    synthese: str | None = None
    synthese_rejetee: str | None = None  # motif du rejet par le garde-fou
    erreur: str | None = None
    ms: int = 0
    faits: list[str] = field(default_factory=list)  # résultats d'outils (JSON) servant au garde-fou

    def trace(self) -> dict[str, Any]:
        return {"modele": self.modele, "fournisseur": self.fournisseur, "ok": self.ok,
                "etapes": [s.to_dict() for s in self.etapes], "synthese": self.synthese is not None,
                "synthese_rejetee": self.synthese_rejetee, "erreur": self.erreur, "duree_ms": self.ms}


def _compact(value: Any, limit: int = 2500) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))
    return text if len(text) <= limit else text[:limit] + "…(tronqué)"


def guard_synthesis(synthesis: str, allowed_texts: list[str]) -> tuple[bool, str | None]:
    """Chaque nombre de la synthèse doit figurer dans un résultat d'outil ou dans la question ; pas de balise."""
    if TAG.search(synthesis):
        return False, "balise inventée"
    if re.search(r"<[^>]{1,30}>", synthesis):
        return False, "gabarit non rempli"
    allowed: set[float] = set()
    for text in allowed_texts:
        allowed |= {round(n, 4) for n in numbers_in(text)}
    def inconnus(text: str) -> list[float]:
        return sorted({n for n in numbers_in(text) if round(n, 4) not in allowed})

    extra = inconnus(synthesis)
    if extra and _EN_MILLIERS.search(synthesis):  # « 8,000 » : séparateur anglais des milliers (8000)
        extra = inconnus(_EN_MILLIERS.sub(r"\1\2", synthesis))
    if extra:
        return False, "nombre absent des résultats : " + ", ".join(f"{n:g}" for n in extra[:3])
    return True, None


_FIN_PHRASE = re.compile(r"^(.*[.!?؟…])(?:\s|$)", re.S)
_EN_MILLIERS = re.compile(r"(\d),(\d{3})(?!\d)")


def _trim(text: str, truncated: bool) -> str | None:
    """Synthèse coupée par la limite de longueur : on garde les phrases complètes, sinon rien."""
    if not truncated:
        return text
    m = _FIN_PHRASE.match(text)
    return m.group(1).strip() if m else None


def run_agent(provider: LLMProvider, *, system: str, messages: list[dict[str, Any]], tools: list[Tool],
              max_steps: int = 4, deadline_s: float = 30.0, max_tokens: int = 300, synthesis_tokens: int = 120,
              question: str = "", langue_ok: Callable[[str], bool] | None = None) -> AgentRun:
    """`max_tokens` : premier tour (appels d'outils, parfois plusieurs) ; `synthesis_tokens` : tours suivants, où le
    modèle conclut le plus souvent (les petits modèles locaux écrivent une dizaine de mots par seconde)."""
    started = time.monotonic()
    run = AgentRun(ok=False, modele=getattr(provider, "model", ""), fournisseur=provider.name)
    by_name = {t.name: t for t in tools}
    specs = [t.spec() for t in tools]
    convo: list[dict[str, Any]] = [{"role": "system", "content": system}, *messages]

    def remaining() -> float:
        return deadline_s - (time.monotonic() - started)

    for step_no in range(max_steps + 1):
        if remaining() < 3:
            run.erreur = "délai dépassé"
            break
        # Dernier tour : plus d'outils, le modèle doit conclure avec ce qu'il a obtenu
        offer_tools = specs if step_no < max_steps else None
        budget = max_tokens if step_no == 0 else synthesis_tokens
        turn = provider.chat(convo, offer_tools, max_tokens=budget, timeout=max(remaining(), 3))
        if turn is None:
            run.erreur = "modèle indisponible"
            break
        calls = [c for c in turn.tool_calls if c.name] if offer_tools else []
        if not calls:
            text = _trim((turn.content or "").strip(), getattr(turn, "truncated", False))
            if text:  # une phrase est demandée : seule la première ligne est gardée (pas de liste recopiée)
                text = text.split("\n", 1)[0].strip()
            run.ok = True
            if text is None:
                run.synthese_rejetee = "synthèse coupée par la limite de longueur"
            elif text and langue_ok is not None and not langue_ok(text):
                run.synthese_rejetee = "synthèse dans une autre langue que celle de l'utilisateur"
            elif text:
                ok, motif = guard_synthesis(text, run.faits + [question])
                if ok:
                    run.synthese = text
                else:
                    run.synthese_rejetee = motif
            break
        convo.append({"role": "assistant", "content": turn.content or "", "tool_calls": calls})
        for call in calls[:4]:  # plusieurs outils par tour : questions à plusieurs volets
            convo.append(_execute(call, by_name, run))
    run.ms = int((time.monotonic() - started) * 1000)
    if not run.ok and any(s.ok for s in run.etapes):
        run.ok = True  # les outils ont répondu : leurs résultats sont affichés, sans synthèse
    return run


def _execute(call: ToolCall, by_name: dict[str, Tool], run: AgentRun) -> dict[str, Any]:
    tool = by_name.get(call.name)
    t0 = time.monotonic()
    if tool is None:
        content = _compact({"erreur": f"outil inconnu : {call.name}", "outils": sorted(by_name)})
        run.etapes.append(Step(call.name, call.name, call.arguments, "outil inconnu", False, 0))
    else:
        try:
            result = tool.run(dict(call.arguments or {}))
            ok = not (isinstance(result, dict) and result.get("erreur"))
        except Exception as exc:  # un outil défaillant ne fait pas tomber la réponse
            log.exception("Outil %s en échec", call.name)
            result, ok = {"erreur": f"{type(exc).__name__} : {exc}"[:200]}, False
        content = _compact(result)
        run.faits.append(content)
        resume = result.get("resume") if isinstance(result, dict) else None
        run.etapes.append(Step(tool.name, tool.label or tool.name, call.arguments, str(resume or content[:160]), ok,
                               int((time.monotonic() - t0) * 1000)))
    return {"role": "tool", "tool_call_id": call.id, "name": call.name, "content": content}
