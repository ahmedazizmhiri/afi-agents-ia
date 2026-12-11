"""Dalila en mode agent : le modèle de langage orchestre les outils de Dalila.

Le modèle lit la question (et la conversation), découpe une demande à plusieurs volets, choisit les outils et leurs
arguments, puis rédige une synthèse d'une ou deux phrases. Chaque outil passe par le moteur de décision habituel
(`agent.decide`) : les blocs produits sont rendus de façon déterministe dans la langue du visiteur, avec les
mêmes balises, sources et garde-fous qu'en mode règles. Le modèle ne fournit jamais un chiffre affiché.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from ..core.agent_loop import AgentRun, Tool, run_agent
from ..core.llm import TAG, LLMProvider
from ..core.textnorm import normalize, numbers_in, parse_number
from . import tools
from .lang import LangResult, detect
from .lexicon import COMMODITES, SECTEURS, SERVICES
from .nlu import Parsed, PhraseIndex, parse

LANGUES = {"fr": "français", "en": "anglais", "ar": "arabe standard", "de": "allemand", "tr": "turc"}
# Consigne répétée dans la langue cible : les résultats des outils sont en français, le modèle tend à les suivre
CONSIGNE_LANGUE = {"fr": "Écris ta phrase en français.", "en": "Write your sentence in English, not in French.",
                   "ar": "اكتب جملتك باللغة العربية الفصحى.", "de": "Schreibe deinen Satz auf Deutsch.",
                   "tr": "Cümleni Türkçe yaz."}
# Forme de la phrase attendue, dans la langue du visiteur (un exemple en français serait recopié tel quel)
FORME = {"fr": "J'ai trouvé <nombre> lots à <lieu> et vérifié <volets> : détails ci-dessous.",
         "en": "I found <number> plots in <place> and checked <topics>: details below.",
         "ar": "وجدت <عدد> مقاسم في <المكان> وتحققت من <الجوانب>: التفاصيل أدناه.",
         "de": "Ich habe <Anzahl> Grundstücke in <Ort> gefunden und <Themen> geprüft: Details unten.",
         "tr": "<yer> bölgesinde <sayı> parsel buldum ve <konular> kontrol ettim: ayrıntılar aşağıda."}
DIALECTES = {"tn", "dz", "ly"}
_NUM = re.compile(r"\d[\d\s.,]*")


@dataclass
class Contexte:
    db: Session
    state: dict
    contexte: dict
    lang: LangResult
    session_id: str
    message: str
    index: PhraseIndex
    parsed: Parsed  # compréhension déterministe du message (filet de sécurité pour les arguments oubliés)
    plans: list = field(default_factory=list)
    historique: list = field(default_factory=list)  # questions précédentes du visiteur (ancrage des arguments)
    ecartes: list = field(default_factory=list)  # arguments du modèle écartés (non cités), signalés dans la trace
    _ancrage: dict | None = None

    def ancrage(self) -> dict:
        """Lieux et secteurs réellement cités par le visiteur (message, questions précédentes, dernière recherche,
        zone ouverte sur la carte) : un argument du modèle qui n'y figure pas est écarté (pas de supposition)."""
        if self._ancrage is None:
            texte = " ; ".join([*self.historique[-3:], self.message])
            p = parse(texte, self.lang.lang, self.index)
            last = self.state.get("last_criteria") or {}
            govs = set(p.gouvernorats) | set(self.parsed.gouvernorats) | set(last.get("gouvernorats") or [])
            zones = set(p.zones) | set(self.parsed.zones) | set(last.get("zones") or [])
            if self.contexte.get("zone_id"):
                try:
                    zones.add(int(self.contexte["zone_id"]))
                except (TypeError, ValueError):
                    pass
            govs |= {z.gouvernorat.code for z in tools.zones_for(self.db, sorted(zones))} if zones else set()
            secteurs = set(p.secteurs) | set(self.parsed.secteurs) | set(last.get("secteurs") or [])
            self._ancrage = {"gouvernorats": govs, "zones": zones, "secteurs": secteurs}
        return self._ancrage


# ---------------------------------------------------------------------------------------------------------
# Arguments : texte libre du modèle → codes du référentiel (lexique multilingue de Dalila)
# ---------------------------------------------------------------------------------------------------------
def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    m = _NUM.search(str(value))
    n = parse_number(m.group(0).strip(" .,")) if m else None
    return n if n and n > 0 else None


def _num_cite(ctx: Contexte, value: Any, champ: str) -> float | None:
    """Nombre du modèle retenu s'il figure dans les propos du visiteur ou s'il égale la lecture des règles
    (« 2 ha » → 20 000 m²) ; sinon écarté : les règles relisent alors la question (unités, « malyoun »…)."""
    n = _num(value)
    if n is None:
        return None
    cites = {round(x, 4) for x in numbers_in(" ; ".join([*ctx.historique[-3:], ctx.message]))}
    if round(n, 4) in cites or n == getattr(ctx.parsed, champ, None):
        return n
    ctx.ecartes.append(f"{champ}={n:g} (non cité)")
    return None


def _texts(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [str(v) for v in value if v not in (None, "")]
    return [str(value)] if str(value).strip() else []


def _lieu(ctx: Contexte, value: Any) -> tuple[list[str], list[int]]:
    govs: list[str] = []
    zones: list[int] = []
    for text in _texts(value):
        p = parse(text, ctx.lang.lang, ctx.index)
        govs += [g for g in p.gouvernorats if g not in govs]
        zones += [z for z in p.zones if z not in zones]
    cites = ctx.ancrage()
    ctx.ecartes += [f"{g} (non cité)" for g in govs if g not in cites["gouvernorats"]]
    govs = [g for g in govs if g in cites["gouvernorats"]]
    if zones:  # une zone d'un gouvernorat cité est acceptée (« Sousse » → « ZI Démo Sousse A »)
        gov_of = {z.id: z.gouvernorat.code for z in tools.zones_for(ctx.db, zones)}
        gardees = [z for z in zones if z in cites["zones"] or gov_of.get(z) in cites["gouvernorats"]]
        ctx.ecartes += [f"zone {z} (non citée)" for z in zones if z not in gardees]
        zones = gardees
    return govs, zones


def _codes(ctx: Contexte, value: Any, valid: dict, attr: str) -> list[str]:
    out: list[str] = []
    for text in _texts(value):
        key = text.strip().lower()
        found = [key] if key in valid else getattr(parse(text, ctx.lang.lang, ctx.index), attr)
        out += [c for c in found if c not in out]
    if attr == "secteurs":
        gardes = [c for c in out if c in ctx.ancrage()["secteurs"] or _secteur_evoque(ctx, c)]
        ctx.ecartes += [f"{c} (non cité)" for c in out if c not in gardes]
        out = gardes
    return out


def _secteur_evoque(ctx: Contexte, code: str) -> bool:
    """Secteur évoqué par un mot composé ou dérivé (« Textilfabrik », « plasturgiste ») : un mot du visiteur
    commence par un libellé ou un synonyme du lexique (5 lettres au moins)."""
    if code not in SECTEURS:
        return False
    label, syns = SECTEURS[code]
    mots = normalize(" ".join([*ctx.historique[-3:], ctx.message])).split()
    racines = {normalize(x) for x in [label, *syns] if len(normalize(x)) >= 5 and " " not in normalize(x)}
    return any(m.startswith(r) for m in mots for r in racines)


def _non_cite(quoi: str, ctx: Contexte | None = None) -> dict:
    if ctx is not None:
        ctx.ecartes.clear()
    return {"erreur": f"{quoi} non mentionné par le visiteur : ne le suppose pas ; n'utilise pas cet outil, "
                      f"ou demande-le au visiteur seulement si la question porte sur ce point."}


def _service(ctx: Contexte, value: Any) -> str | None:
    for text in _texts(value):
        if text.strip().upper() in SERVICES:
            return text.strip().upper()
        p = parse(text, ctx.lang.lang, ctx.index)
        if p.service:
            return p.service
    return None


# ---------------------------------------------------------------------------------------------------------
# Résultats renvoyés au modèle : le texte déterministe (en français, balises remplacées par les noms), que le
# modèle reformule plus fidèlement qu'un JSON ; et un résumé court pour la trace affichée
# ---------------------------------------------------------------------------------------------------------
def _texte(plan) -> str:
    from .agent import Plan, render  # import local : agent importe ce module

    nu = Plan(blocks=plan.blocks, action=plan.action, compris=plan.compris)
    return TAG.sub(lambda m: m.group(0)[2:-2].split(":")[-1], render(nu, "fr", False))


def _resume(plan) -> str:
    parts = []
    for b in plan.blocks:
        k, d = b.kind, b.data
        if k == "search":
            parts.append(f"{len(d.lots)} lot(s) proposé(s) sur {d.total}" + (" (critères élargis)" if d.relaxe else ""))
        elif k == "compat":
            parts.append(", ".join(f"{r.zone_nom} : {r.statut}" for r in d.resultats[:3]) or "aucune zone")
        elif k == "incentives":
            parts.append("avantages : " + ", ".join(f.gouvernorat for f in d))
        elif k == "procedure":
            parts.append(f"procédure {d.code}")
        elif k in {"zones_list", "compare_zones"}:
            zs = d["zones"] if k == "zones_list" else d
            parts.append(f"{len(zs)} zone(s)")
        elif k == "zone_sheet":
            parts.append(f"fiche {d.nom}")
        elif k == "compare_lots":
            parts.append(f"{len(d)} lot(s)")
        elif k in {"knowledge", "excerpt"}:
            parts.append(f"source : {d.get('source_titre')}")
        elif k == "orientation":
            parts.append(f"{len(d)} organisme(s)")
        elif k == "text":
            parts.append(f"message « {d['key']} »")
        elif k == "ask_more":
            parts.append("précisions utiles : " + ", ".join(d))
    return " ; ".join(parts) or "aucun résultat"


def _run(ctx: Contexte, p: Parsed, message: str | None = None) -> dict:
    from .agent import decide  # import local : agent importe ce module

    plan = decide(ctx.db, p, ctx.state, ctx.contexte, ctx.lang, ctx.session_id, message=message or ctx.message)
    ctx.plans.append(plan)
    out: dict[str, Any] = {"resume": _resume(plan), "texte": _texte(plan)[:1500]}
    search = next((b.data for b in plan.blocks if b.kind == "search"), None)
    if search is not None:
        out["criteres"] = {k: v for k, v in search.criteres.items() if v not in (None, [], False)}
    if plan.action == "clarification":
        out["information_manquante"] = True
    if ctx.ecartes:
        out["arguments_ecartes"] = list(ctx.ecartes)
        out["resume"] += " — écarté : " + ", ".join(ctx.ecartes)
        ctx.ecartes.clear()
    return out


# ---------------------------------------------------------------------------------------------------------
# Outils
# ---------------------------------------------------------------------------------------------------------
_LIEU = {"type": "string", "description": "Gouvernorat ou zone industrielle, tel que cité (ex. « Sfax », « ZI Démo Sousse A »)."}
_SECTEUR = {"type": "string", "enum": list(SECTEURS), "description": "Secteur d'activité du projet."}


def build_tools(ctx: Contexte) -> list[Tool]:
    def rechercher_lots(a: dict) -> dict:
        govs, zones = _lieu(ctx, a.get("lieu"))
        det = ctx.parsed
        p = Parsed(intents=["search"], gouvernorats=govs, zones=zones,
                   surface_min=_num_cite(ctx, a.get("surface_min_m2"), "surface_min"),
                   surface_max=_num_cite(ctx, a.get("surface_max_m2"), "surface_max"),
                   budget_max=_num_cite(ctx, a.get("budget_max_dt"), "budget_max"),
                   prix_m2_max=_num_cite(ctx, a.get("prix_m2_max_dt"), "prix_m2_max"),
                   proximites=_codes(ctx, a.get("proximites"), COMMODITES, "proximites"),
                   secteurs=_codes(ctx, a.get("secteur"), SECTEURS, "secteurs"),
                   statut="enchere" if str(a.get("statut", "")).lower().startswith("ench") else None)
        # Filet de sécurité : un critère compris dans la question mais oublié par le modèle est repris
        if not (p.gouvernorats or p.zones):
            p.gouvernorats, p.zones = list(det.gouvernorats), list(det.zones)
        for key in ("surface_min", "surface_max", "budget_max", "prix_m2_max", "statut"):
            if getattr(p, key) is None and getattr(det, key) is not None:
                setattr(p, key, getattr(det, key))
        for key in ("proximites", "secteurs"):
            if not getattr(p, key):
                setattr(p, key, list(getattr(det, key)))
        p.zdr, p.hypotheses = det.zdr, list(det.hypotheses)
        return _run(ctx, p)

    def fiche_zone(a: dict) -> dict:
        govs, zones = _lieu(ctx, a.get("lieu"))
        if not (govs or zones):
            govs, zones = list(ctx.parsed.gouvernorats), list(ctx.parsed.zones)
        if not (govs or zones):
            return _non_cite("lieu", ctx)
        if zones:
            return _run(ctx, Parsed(intents=["zone_info"], zones=zones, demande_fiche=True))
        return _run(ctx, Parsed(intents=["zones_list"], gouvernorats=govs))

    def verifier_compatibilite(a: dict) -> dict:
        govs, zones = _lieu(ctx, a.get("lieu"))
        secteurs = _codes(ctx, a.get("secteur"), SECTEURS, "secteurs") or list(ctx.parsed.secteurs)
        if not (govs or zones):
            govs, zones = list(ctx.parsed.gouvernorats), list(ctx.parsed.zones)
        if not secteurs and "compatibility" not in ctx.parsed.intents:
            return _non_cite("secteur d'activité", ctx)
        return _run(ctx, Parsed(intents=["compatibility"], gouvernorats=govs, zones=zones, secteurs=secteurs))

    def avantages(a: dict) -> dict:
        govs, zones = _lieu(ctx, a.get("lieu"))
        if not (govs or zones):
            govs, zones = list(ctx.parsed.gouvernorats), list(ctx.parsed.zones)
        if not (govs or zones) and "incentives" not in ctx.parsed.intents:
            return _non_cite("lieu", ctx)
        return _run(ctx, Parsed(intents=["incentives"], gouvernorats=govs, zones=zones))

    def procedure(a: dict) -> dict:
        code = _service(ctx, a.get("demarche")) or ctx.parsed.service
        return _run(ctx, Parsed(intents=["procedure"], service=code))

    def comparer(a: dict) -> dict:
        govs, zones = _lieu(ctx, a.get("elements"))
        refs = [r for r in _texts(a.get("elements")) if re.search(r"\d", r) and not parse(r, ctx.lang.lang, ctx.index).zones]
        lots = list(ctx.parsed.lots) or [r.strip() for r in refs if len(r.strip()) <= 40]
        if len(zones) + len(govs) >= 2 or (zones and govs) or len(govs) == 1:
            return _run(ctx, Parsed(intents=["compare"], gouvernorats=govs, zones=zones))
        return _run(ctx, Parsed(intents=["compare"], lots=lots if len(lots) >= 2 else []))

    def organismes(a: dict) -> dict:
        secteurs = _codes(ctx, a.get("secteur"), SECTEURS, "secteurs") or list(ctx.parsed.secteurs)
        msg = ctx.message + (" investisseur étranger" if a.get("investisseur_etranger") else "")
        return _run(ctx, Parsed(intents=["orientation"], secteurs=secteurs), message=msg)

    def information(a: dict) -> dict:
        question = str(a.get("question") or ctx.message)[:300]
        return _run(ctx, Parsed(intents=["unknown"]), message=question)

    def etude(_a: dict) -> dict:
        return _run(ctx, Parsed(intents=["study"]))

    return [
        Tool("rechercher_lots", "Cherche des lots (terrains industriels) disponibles selon les critères du projet. "
             "Renseigne tous les critères cités dans la question ou la conversation.",
             {"type": "object", "properties": {
                 "lieu": _LIEU,
                 "surface_min_m2": {"type": "number"}, "surface_max_m2": {"type": "number"},
                 "budget_max_dt": {"type": "number", "description": "Budget total maximum, en dinars."},
                 "prix_m2_max_dt": {"type": "number", "description": "Prix maximum au m², en dinars."},
                 "secteur": _SECTEUR,
                 "proximites": {"type": "array", "items": {"type": "string", "enum": list(COMMODITES)}},
                 "statut": {"type": "string", "enum": ["disponible", "enchere"]}}},
             rechercher_lots, "Recherche de lots"),
        Tool("fiche_zone", "Fiche d'une zone industrielle (services, distances, prix, lots) ou liste des zones d'un gouvernorat.",
             {"type": "object", "properties": {"lieu": _LIEU}, "required": ["lieu"]}, fiche_zone, "Fiche de zone"),
        Tool("verifier_compatibilite", "Vérifie si une activité est autorisée par le cahier des charges des zones d'un lieu, "
             "et propose des zones alternatives.",
             {"type": "object", "properties": {"secteur": _SECTEUR, "lieu": _LIEU}, "required": ["secteur", "lieu"]},
             verifier_compatibilite, "Compatibilité de l'activité"),
        Tool("avantages_fiscaux", "Avantages et incitations (développement régional, prise en charge) pour un gouvernorat ou une zone.",
             {"type": "object", "properties": {"lieu": _LIEU}, "required": ["lieu"]}, avantages, "Avantages"),
        Tool("procedure", "Démarche administrative de l'AFI : conditions, pièces à fournir, frais, lieu de dépôt.",
             {"type": "object", "properties": {"demarche": {"type": "string", "enum": list(SERVICES), "description":
                 "ACQ achat d'un lot, ENCH vente aux enchères, ATT_FONC attestation de situation foncière, "
                 "ATT_HYPO hypothèque, ATT_MAIN mainlevée, ACTE contrat définitif, AUT_VENTE autorisation de vente, "
                 "COPIE copie conforme."}}}, procedure, "Procédure"),
        Tool("comparer", "Compare des zones, des gouvernorats ou des lots (références) entre eux.",
             {"type": "object", "properties": {"elements": {"type": "array", "items": {"type": "string"}}},
              "required": ["elements"]}, comparer, "Comparaison"),
        Tool("organismes_utiles", "Organismes publics qui accompagnent le projet (APII, FIPA, CEPEX…) selon le secteur.",
             {"type": "object", "properties": {"secteur": _SECTEUR, "investisseur_etranger": {"type": "boolean"}}},
             organismes, "Organismes d'appui"),
        Tool("chercher_information", "Cherche une réponse validée par l'AFI (fiches de connaissance, sources officielles) "
             "pour une question générale sur l'AFI.",
             {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
             information, "Base de connaissances"),
        Tool("demarrer_etude_projet", "Lance le questionnaire guidé d'étude de projet (rapport PDF) quand le visiteur "
             "veut une étude ou un accompagnement personnalisé.",
             {"type": "object", "properties": {}}, etude, "Étude de projet"),
    ]


def system_prompt(lang: LangResult, demo: bool) -> str:
    dialecte = lang.lang in DIALECTES
    langue = LANGUES.get(lang.lang, "français")
    fin = ("Après les outils, réponds seulement « OK » : la réponse sera rédigée dans le dialecte du visiteur."
           if dialecte else
           f"Après les outils, écris en {langue} UNE seule phrase courte (30 mots au plus) qui dit ce que tu as "
           f"vérifié et le résultat principal, tel que les outils le disent (forme : « {FORME.get(lang.lang, FORME['fr'])} », "
           "avec les valeurs des outils). N'interprète pas et n'ajoute "
           "aucun qualificatif (éligible, avantageux, recommandé…) ; si un outil dit « aucun », dis « aucun ». "
           "Les lots, avantages et pièces s'affichent sous ta phrase. N'écris aucun nombre absent des résultats. "
           + CONSIGNE_LANGUE.get(lang.lang, ""))
    return (
        "Tu es Dalila, l'assistante de l'Agence Foncière Industrielle (AFI, Tunisie) pour les investisseurs.\n"
        "Règles :\n"
        "- Tu t'appuies uniquement sur les outils : tu n'inventes jamais un lot, un prix, une surface, un taux, "
        "une pièce ou un délai.\n"
        "- Repère les volets de la question (terrain, compatibilité de l'activité, avantages, démarche, "
        "organismes…) et appelle un outil par volet DEMANDÉ, avec les arguments tirés de la question et de la "
        "conversation. N'appelle pas d'outil pour un volet que le visiteur n'a pas évoqué, et n'invente aucun "
        "argument (secteur, lieu, surface) qu'il n'a pas donné.\n"
        "- Si un outil indique une information manquante, dis-le simplement au visiteur dans la synthèse.\n"
        "- Question sans rapport avec l'AFI, les terrains industriels ou l'investissement : n'appelle aucun outil.\n"
        f"- {fin}\n"
        + ("Les données sont des données de démonstration (fictives).\n" if demo else "")
    )


def history_messages(history: list[dict], limit: int = 6) -> list[dict]:
    out = []
    for h in history[-limit:]:
        content = TAG.sub(lambda m: m.group(0).strip("[]").split(":")[-1], str(h.get("content", "")))[:500]
        if h.get("role") in {"user", "assistant"} and content.strip():
            out.append({"role": h["role"], "content": content})
    return out


_OUTIL_DE = {"search": "rechercher_lots", "compatibility": "verifier_compatibilite", "incentives": "avantages_fiscaux",
             "procedure": "procedure", "zone_info": "fiche_zone", "zones_list": "fiche_zone", "compare": "comparer",
             "orientation": "organismes_utiles", "study": "demarrer_etude_projet", "lot_info": "comparer",
             "why": "rechercher_lots"}


def indice_regles(p: Parsed) -> str:
    """Lecture préalable par les règles, donnée au modèle comme indice (il la complète ou la corrige)."""
    outils = list(dict.fromkeys(_OUTIL_DE[i] for i in p.intents if i in _OUTIL_DE))
    crit = {k: v for k, v in p.to_dict().items() if k in {"gouvernorats", "surface_min", "surface_max", "budget_max",
            "prix_m2_max", "proximites", "secteurs", "service", "statut"} and v not in (None, [], False)}
    if not outils and not crit:
        return ""
    return ("\n\n[Lecture automatique par les règles, indicative : outils probables = "
            f"{', '.join(outils) or 'aucun'} ; critères repérés = {crit or 'aucun'}. Complète si un volet "
            "demandé manque ; n'ajoute pas de volet non demandé.]")


def run(provider: LLMProvider, ctx: Contexte, history: list[dict], demo: bool, deadline_s: float = 30.0) -> AgentRun:
    ctx.historique = [str(h.get("content", ""))[:300] for h in history if h.get("role") == "user"]
    question = ctx.message + indice_regles(ctx.parsed)
    return run_agent(provider, system=system_prompt(ctx.lang, demo),
                     messages=[*history_messages(history), {"role": "user", "content": question}],
                     tools=build_tools(ctx), max_steps=3, deadline_s=deadline_s, question=ctx.message,
                     langue_ok=lambda texte: langue_conforme(texte, ctx.lang.lang))


def langue_conforme(texte: str, langue: str) -> bool:
    """La synthèse doit être dans la langue du visiteur (les résultats d'outils, en français, l'attirent)."""
    if langue in DIALECTES:
        return True  # pas de synthèse affichée pour les dialectes
    return detect(TAG.sub(" ", texte)).lang == langue
