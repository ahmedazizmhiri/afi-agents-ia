"""Orchestrateur de Dalila : comprendre → décider → appeler les outils → rendre (texte + voix) → journaliser.

Le « plan » produit par la décision est une liste de blocs (type, faits). Il est rendu de façon déterministe dans
la variante linguistique du visiteur ; il est rendu une seconde fois en arabe standard pour la lecture vocale
quand le visiteur écrit en dialecte (aucune voix dialectale fiable : on lit en arabe standard et on l'indique).
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core import pii
from ..core.config import get_settings
from ..core.llm import LLMProvider, get_provider, guard_reformulation
from ..core.textnorm import fmt_num, normalize
from . import formats, i18n, learning, ontology, orchestrateur, sources, study, tools
from .i18n import t
from .lang import LangResult, detect
from .models import ChatbotLog, ChatbotSession, Zone
from .nlu import Parsed, PhraseIndex, build_index, enrich_with_llm, parse

TTS_LANG = {"fr": "fr-FR", "en": "en-GB", "ar": "ar-SA", "de": "de-DE", "tr": "tr-TR"}
DATA_SOURCE_DEMO = "Référentiel AFI — données de démonstration (fictives)"
DATA_SOURCE = "Référentiel AFI (base zones/lots)"

_index_cache: dict[str, Any] = {"version": None, "index": None}


def get_index(db: Session) -> PhraseIndex:
    # Clé : version des libellés publiés + état des zones publiées (un import du référentiel change l'index)
    zones_sig = db.execute(select(func.count(Zone.id), func.max(Zone.id)).where(Zone.visible.is_(True))).one()
    version = (ontology.current_version(db), tuple(zones_sig))
    if _index_cache["index"] is None or _index_cache["version"] != version:
        zones = [(z.id, z.nom, z.nom_ar) for z in db.execute(select(Zone).where(Zone.visible.is_(True))).scalars()]
        _index_cache["index"] = build_index(zones, ontology.learned_labels(db))
        _index_cache["version"] = version
    return _index_cache["index"]


def invalidate_index() -> None:
    _index_cache["index"] = None


@dataclass
class Block:
    kind: str
    data: Any = None


@dataclass
class Plan:
    blocks: list[Block] = field(default_factory=list)
    choices: list[str] = field(default_factory=list)  # clés i18n choice_*
    action: str = "inconnu"
    compris: bool = True
    sources: list[dict] = field(default_factory=list)
    facts: dict = field(default_factory=dict)
    mode: str | None = None  # forme demandée : detail, synthese, tableau (formats.py)
    reprise: bool = False  # demande de forme seule : la dernière question de fond a été rejouée


# ---------------------------------------------------------------------------------------------------------
# Rendu
# ---------------------------------------------------------------------------------------------------------
def _date(d: date | None) -> str:
    return d.strftime("%d/%m/%Y") if d else "—"


def _com(v: str, code: str) -> str:
    try:
        return t(v, f"com_{code}")
    except KeyError:
        return code


def _status(v: str, statut: str) -> str:
    return t(v, f"status_{statut}")


def _criteria_text(v: str, c: dict) -> str:
    from .lexicon import PROXIMITE_KM
    parts: list[str] = []
    if c.get("gouvernorats"):
        parts.append(i18n.comma(v).join(i18n.gouvernorat(v, g) for g in c["gouvernorats"]))
    smin, smax = c.get("surface_min"), c.get("surface_max")
    if smin is not None and smax is not None:
        parts.append(t(v, "crit_surface", min=fmt_num(smin), max=fmt_num(smax)))
    elif smin is not None:
        parts.append(t(v, "crit_surface_min", min=fmt_num(smin)))
    elif smax is not None:
        parts.append(t(v, "crit_surface_max", max=fmt_num(smax)))
    if c.get("budget_max") is not None:
        parts.append(t(v, "crit_budget", v=fmt_num(c["budget_max"])))
    if c.get("prix_m2_max") is not None:
        parts.append(t(v, "crit_prix_m2", v=fmt_num(c["prix_m2_max"])))
    for code in c.get("proximites", []):
        if code in PROXIMITE_KM:
            parts.append(t(v, "crit_prox", commodite=_com(v, code), km=fmt_num(PROXIMITE_KM[code])))
    for s in c.get("secteurs", []):
        parts.append(t(v, "crit_secteur", v=i18n.secteur(v, s)))
    if c.get("statut") == "enchere":
        parts.append(t(v, "crit_enchere"))
    if c.get("zdr"):
        parts.append(t(v, "crit_zdr"))
    return f" ({i18n.sep(v).join(parts)})" if parts else ""


def _zone_gov(v: str, fact: Any) -> str:
    """Gouvernorat d'un lot, d'une zone ou d'une incitation, dans l'écriture de la variante."""
    return i18n.gouvernorat(v, fact.gouvernorat_code, fact.gouvernorat)


def _reason(v: str, code: str, p: dict) -> str:
    params = dict(p)
    if code == "lieu":
        params = {"gouvernorat": i18n.gouvernorat(v, p.get("code"), p["gouvernorat"])}
    elif code == "surface":
        params["surface"] = fmt_num(p["surface"])
    elif code == "budget":
        params = {"total": fmt_num(p["total"]), "budget": fmt_num(p["budget"])}
    elif code == "prix_m2":
        params = {"prix": fmt_num(p["prix"], v, 1), "max": fmt_num(p["max"], v, 1)}
    elif code == "proximite":
        params = {"commodite": _com(v, p["commodite"]), "km": fmt_num(p["km"], v, 1)}
    elif code in ("autorise", "autorise_inconnu"):
        params = {"secteur": i18n.secteur(v, p["secteur"])}
    elif code == "enchere":
        params = {"mise_a_prix": fmt_num(p["mise_a_prix"]), "date": _date(p["date"])}
    return t(v, f"reason_{code}", **params)


def _lot_line(v: str, f: tools.LotFact, with_reasons: bool = True) -> list[str]:
    lot_tag = f"[[LOT:{f.id}:{f.reference}]]"
    zone_tag = f"[[ZONE:{f.zone_id}:{f.zone_nom}]]"
    gov = _zone_gov(v, f)
    if f.prix_m2 is not None and f.prix_total is not None:
        line = t(v, "lot_line", lot=lot_tag, zone=zone_tag, gov=gov, surface=fmt_num(f.surface),
                 prix_m2=fmt_num(f.prix_m2, v, 1), total=fmt_num(f.prix_total), statut=_status(v, f.statut))
    else:
        line = t(v, "lot_line_noprice", lot=lot_tag, zone=zone_tag, gov=gov, surface=fmt_num(f.surface),
                 statut=_status(v, f.statut))
    out = [line]
    if with_reasons and f.raisons:
        out.append(t(v, "why", reasons=i18n.sep(v).join(_reason(v, c, p) for c, p in f.raisons)))
    return out


def _dist_text(v: str, distances: dict) -> str:
    items = []
    for code in tools.MAIN_COMMODITIES:
        km = distances.get(code)
        items.append(t(v, "dist_item", commodite=_com(v, code), km=fmt_num(km, v, 1)) if km is not None
                     else t(v, "dist_absent", commodite=_com(v, code)))
    return i18n.comma(v).join(items)


def _cell(text: Any) -> str:
    """Contenu d'une cellule de tableau : une ligne, sans séparateur de colonnes."""
    return " ".join(str(text).replace("|", "/").split())


def _short(text: str, limit: int = 110) -> str:
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def render_block(v: str, b: Block, mode: str | None = None) -> list[str]:
    d = b.data
    if b.kind == "text":
        return [t(v, d["key"], **d.get("params", {}))]
    if b.kind == "ask_more":
        return [t(v, "ask_more", liste=i18n.comma(v).join(t(v, f"more_{k}") for k in d))]
    if b.kind == "search":
        res: tools.SearchResult = d
        if not res.lots:
            return [t(v, "none_found")]
        lines = []
        if res.relaxe:
            what = i18n.comma(v).join(t(v, f"relax_{r}") for r in res.relaxe)
            lines.append(t(v, "relaxed", what=what))
        else:
            lines.append(t(v, "results_intro", n=res.total, crit=_criteria_text(v, res.criteres)))
        if mode == formats.TABLEAU:
            lines.append(t(v, "tab_lots"))
            for f in res.lots:
                prix_m2 = fmt_num(f.prix_m2, v, 1) if f.prix_m2 is not None else "—"
                total = fmt_num(f.prix_total) if f.prix_total is not None else "—"
                lines.append(f"| [[LOT:{f.id}:{f.reference}]] | [[ZONE:{f.zone_id}:{f.zone_nom}]] | {fmt_num(f.surface)} "
                             f"| {prix_m2} | {total} | {_cell(_status(v, f.statut))} |")
            return lines
        for f in res.lots[:3] if mode == formats.SYNTHESE else res.lots:
            lines.extend(_lot_line(v, f, with_reasons=mode != formats.SYNTHESE))
            if mode == formats.DETAIL:
                lines.append("   " + _dist_text(v, f.distances))
        return lines
    if b.kind == "why":
        lines = [t(v, "why_answer")]
        for f in d:
            lines.extend(_lot_line(v, f))
        return lines
    if b.kind == "zone_sheet":
        z: tools.ZoneFact = d
        lines = [t(v, "zone_sheet", zone=f"[[ZONE:{z.id}:{z.nom}]]", gov=_zone_gov(v, z), dispo=z.lots_disponibles,
                   ench=z.lots_enchere, pmin=fmt_num(z.prix_m2_min, v, 1), pmoy=fmt_num(z.prix_m2_moyen, v, 1),
                   dist=_dist_text(v, z.distances))]
        if z.dev_regional is not None:
            lines.append(t(v, "zone_zdr_yes" if z.dev_regional else "zone_zdr_no"))
        if z.capacites:
            items = i18n.comma(v).join(f"{_com(v, code)} {cap}" for code, cap in z.capacites.items())
            lines.append(t(v, "zone_reseaux", liste=items))
        return lines
    if b.kind == "zones_list":
        zones: list[tools.ZoneFact] = d["zones"]
        if not zones:
            return [t(v, "zones_list_none")]
        if d["gouvernorats"]:
            govs = i18n.comma(v).join(i18n.gouvernorat(v, g) for g in d["gouvernorats"])
            lines = [t(v, "zones_list_intro_gov", gov=govs, n=len(zones))]
            for z in zones:
                lines.append(t(v, "zones_list_line", zone=f"[[ZONE:{z.id}:{z.nom}]]", dispo=z.lots_disponibles,
                               pmin=fmt_num(z.prix_m2_min, v, 1)))
            return lines
        lines = [t(v, "zones_list_intro", n=len(zones), lots=sum(z.lots_disponibles for z in zones))]
        par_gov: dict[str, list[tools.ZoneFact]] = {}
        for z in zones:  # déjà triées : gouvernorats les mieux pourvus d'abord
            par_gov.setdefault(z.gouvernorat_code, []).append(z)
        for code, items in par_gov.items():
            lines.append(t(v, "zones_list_gov_line", gov=_zone_gov(v, items[0]), zones=i18n.comma(v).join(
                f"[[ZONE:{z.id}:{z.nom}]] ({z.lots_disponibles}"
                + (f" — {fmt_num(z.prix_m2_min, v, 1)} DT/m²)" if z.prix_m2_min is not None else ")") for z in items)))
        lines.append(t(v, "zones_list_hint"))
        return lines
    if b.kind == "compare_zones":
        lines = [t(v, "compare_intro")]
        for z in d:
            lines.append(t(v, "compare_zone_line", zone=f"[[ZONE:{z.id}:{z.nom}]]", gov=_zone_gov(v, z),
                           dispo=z.lots_disponibles, pmin=fmt_num(z.prix_m2_min, v, 1),
                           pmoy=fmt_num(z.prix_m2_moyen, v, 1), dist=_dist_text(v, z.distances)))
        return lines
    if b.kind == "compare_lots":
        lines = [t(v, "compare_intro")] if len(d) > 1 else []  # un seul lot : sa fiche, pas une comparaison
        for f in d:
            lines.extend(_lot_line(v, f, with_reasons=False))
            lines.append("   " + _dist_text(v, f.distances))
        return lines
    if b.kind == "compat":
        res: tools.CompatResult = d
        lines = []
        for r in res.resultats:
            zone = f"[[ZONE:{r.zone_id}:{r.zone_nom}]]"
            key = {"autorisee": "compat_ok", "interdite": "compat_ko"}.get(r.statut, "compat_unknown")
            lines.append(t(v, key, secteur=i18n.secteur(v, r.secteur), zone=zone))
            if r.statut == "autorisee" and r.voisins_nuisants:
                lines.append(t(v, "compat_neighbors", zone=zone, voisins=", ".join(r.voisins_nuisants)))
            if r.statut == "autorisee" and r.voisins_sensibles:
                lines.append(t(v, "compat_neighbors_sensitive", zone=zone, voisins=", ".join(r.voisins_sensibles)))
        if res.alternatives:
            lines.append(t(v, "compat_alternatives"))
            for z in res.alternatives:
                lines.append(t(v, "compare_zone_line", zone=f"[[ZONE:{z.id}:{z.nom}]]", gov=_zone_gov(v, z),
                               dispo=z.lots_disponibles, pmin=fmt_num(z.prix_m2_min, v, 1),
                               pmoy=fmt_num(z.prix_m2_moyen, v, 1), dist=_dist_text(v, z.distances)))
        return lines
    if b.kind == "incentives":
        lines = []
        for inc in d:
            if inc.par_zone:
                gov = _zone_gov(v, inc)
                if inc.zones_zdr:
                    lines.append(t(v, "incent_zone_yes", gov=gov, zones=i18n.comma(v).join(
                        f"[[ZONE:{zid}:{nom}]]" for zid, nom in inc.zones_zdr)))
                if inc.zones_hors_zdr:
                    lines.append(t(v, "incent_zone_no", gov=gov, zones=i18n.comma(v).join(
                        f"[[ZONE:{zid}:{nom}]]" for zid, nom in inc.zones_hors_zdr)))
            elif inc.groupe_zdr:
                lines.append(t(v, "incent_line", gov=_zone_gov(v, inc), groupe=inc.groupe_zdr))
                if inc.exemple_lot and inc.cout_net is not None:
                    f = inc.exemple_lot
                    lines.append(t(v, "incent_estimate", lot=f"[[LOT:{f.id}:{f.reference}]]", total=fmt_num(f.prix_total),
                                   taux=fmt_num(inc.taux * 100), net=fmt_num(inc.cout_net)))
            else:
                lines.append(t(v, "incent_none", gov=_zone_gov(v, inc)))
        if d:
            lines.append(t(v, "incent_zone_note" if d[0].par_zone else "incent_disclaimer", source=d[0].source))
        return lines
    if b.kind == "orientation":
        lines = [t(v, "orient_intro")]
        for o in d:
            nom, mission = i18n.organisme(v, o.code, o.nom, o.mission)
            lines.append(t(v, "orient_line", code=o.code, nom=nom, mission=mission, url=o.url or ""))
        return lines
    if b.kind == "procedure":
        p: tools.ProcedureFact = d
        titre = i18n.pick(v, p.titres) or p.titres["fr"]
        unknown = t(v, "unknown_value")
        pieces = "; ".join(p.pieces) if p.pieces else unknown  # texte AFI en français : ponctuation latine
        lines = [t(v, "proc_intro", titre=titre)]
        note = t(v, "proc_lang_note")
        if note:
            lines.append(note)
        # Étapes numérotées dans la fiche AFI (« 1) … 2) … ») : une ligne par étape
        avant, etapes, apres = formats.etapes(p.conditions)
        if mode == formats.TABLEAU:
            lignes = etapes or [t(v, "proc_conditions", v=" ".join(avant) or unknown), t(v, "proc_pieces", v=pieces),
                                t(v, "proc_frais", v=p.frais or unknown), t(v, "proc_depot", v=p.lieu_depot or unknown)]
            lines.append(t(v, "tab_steps"))
            lines += [f"| {i} | {_cell(x)} |" for i, x in enumerate(lignes, 1)]
            lines.append(t(v, "proc_lien", v=p.lien or unknown))
            return lines
        if mode == formats.SYNTHESE:
            if etapes:
                lines += [f"   {i}. {_short(x)}" for i, x in enumerate(etapes, 1)]
            else:
                lines.append(t(v, "proc_conditions", v=_short(avant[0]) if avant else unknown))
            lines += [t(v, "proc_frais", v=p.frais or unknown), t(v, "proc_lien", v=p.lien or unknown)]
            return lines
        conditions = "\n".join([*avant, *(f"   {i}. {x}" for i, x in enumerate(etapes, 1)), *apres])
        lines += [
            t(v, "proc_conditions", v=conditions or unknown),
            t(v, "proc_pieces", v=pieces),
            t(v, "proc_frais", v=p.frais or unknown),
            t(v, "proc_depot", v=p.lieu_depot or unknown),
            t(v, "proc_source", v=p.source or unknown),
            t(v, "proc_lien", v=p.lien or unknown),
        ]
        return lines
    if b.kind == "procedure_menu":
        lines = [t(v, "proc_choose")]
        for p in d:
            lines.append(f"[[CHOIX:{i18n.pick(v, p.titres) or p.titres['fr']}]]")
        return lines
    if b.kind == "knowledge":
        lines = [d["reponse"]]
        if d.get("langue") and d["langue"] != v.split("_")[0]:
            lines.append(t(v, "knowledge_lang_note"))
        return lines
    if b.kind == "excerpt":
        return [t(v, "excerpt_intro", titre=d["source_titre"]), f"« {d['extrait']} »"]
    if b.kind == "study_question":
        return [t(v, f"study_q{d}")]
    if b.kind == "study_done":
        res = d
        lines = [t(v, "study_done", n=len(res["lots"]))]
        lines.append(f"[[PDF:{res['pdf_url']}:{t(v, 'pdf_label')}]]")
        for f in res["lots"]:
            lines.extend(_lot_line(v, f, with_reasons=False))
        return lines
    raise ValueError(f"Bloc inconnu : {b.kind}")


def render(plan: Plan, v: str, demo: bool) -> str:
    lines: list[str] = []
    for b in plan.blocks:
        if b.kind == "ask_more" and plan.mode in (formats.SYNTHESE, formats.TABLEAU):
            continue
        if lines:
            lines.append("")
        lines.extend(render_block(v, b, plan.mode))
    if plan.mode == formats.SYNTHESE and plan.action in _FORMES_RENDUES:
        lines += ["", t(v, "synthese_note")]
    if plan.choices:
        lines.append("")
        lines.append(" ".join(f"[[CHOIX:{t(v, c)}]]" for c in plan.choices))
    if demo and plan.action in {"recherche", "comparaison", "compatibilite", "avantages", "fiche_zone", "procedure", "etude"}:
        lines.append("")
        lines.append(t(v, "demo_notice"))
    return "\n".join(lines).strip()


# ---------------------------------------------------------------------------------------------------------
# Décision
# ---------------------------------------------------------------------------------------------------------
def _session_hash(session_id: str) -> str:
    return hashlib.sha256(f"dalila:{session_id}".encode()).hexdigest()[:24]


def _load_state(db: Session, session_id: str) -> tuple[ChatbotSession, dict]:
    row = db.get(ChatbotSession, session_id)
    if row is None:
        row = ChatbotSession(session_id=session_id, state_json="{}")
        db.add(row)
    return row, json.loads(row.state_json or "{}")


_CRITERES = ("gouvernorats", "zones", "surface_min", "surface_max", "budget_max", "prix_m2_max", "proximites",
             "secteurs", "statut")
# Actions dont le rendu suit la forme demandée ; une demande de forme seule rejoue la dernière d'entre elles.
_FORMES_RENDUES = frozenset({"recherche", "procedure"})
_AUTRES_SUJETS = frozenset({"comparaison", "compatibilite", "avantages", "fiche_zone", "fiche_lot", "liste_zones",
                            "orientation", "information", "etude", "contact", "hors_sujet"})


def _groupes(p: Parsed) -> int:
    """Nombre de critères donnés, comptés par groupe : une fourchette de surface est un seul critère."""
    return sum(bool(x) for x in (p.gouvernorats or p.zones,
                                 p.surface_min is not None or p.surface_max is not None,
                                 p.budget_max is not None or p.prix_m2_max is not None,
                                 p.proximites, p.secteurs))


def _manquants(crit: dict) -> list[str]:
    """Informations utiles absentes de la recherche : surface, budget, activité (compatibilité de la zone)."""
    out = []
    if crit.get("surface_min") is None and crit.get("surface_max") is None:
        out.append("surface")
    if crit.get("budget_max") is None and crit.get("prix_m2_max") is None:
        out.append("budget")
    if not crit.get("secteurs"):
        out.append("activite")
    return out


def _merge_with_memory(p: Parsed, last: dict | None) -> Parsed:
    """Les relances (« et à Sousse ? », « le moins cher ») reprennent les critères précédents."""
    if not last:
        return p
    for key in ("surface_min", "surface_max", "surface_cible", "budget_max", "prix_m2_max", "statut"):
        if getattr(p, key) is None and last.get(key) is not None:
            setattr(p, key, last[key])
    p.zdr = p.zdr or bool(last.get("zdr"))
    # Le lieu forme un tout : un nouveau gouvernorat ou une nouvelle zone remplace l'ancien lieu en entier
    place_given = bool(p.gouvernorats or p.zones)
    for key in ("gouvernorats", "zones", "proximites", "secteurs"):
        if key in ("gouvernorats", "zones") and place_given:
            continue
        if not getattr(p, key) and last.get(key):
            setattr(p, key, list(last[key]))
    return p


def decide(db: Session, p: Parsed, state: dict, contexte: dict, lang: LangResult, session_id: str,
           message: str = "") -> Plan:
    plan = Plan()
    intents = p.intents
    if "zone_info" in intents and not p.demande_fiche and state.get("last_criteria"):
        # « et dans la ZI Démo Sousse A ? » après une recherche : relance avec les critères précédents
        intents = ["search" if i == "zone_info" else i for i in intents]
    ctx_zone = contexte.get("zone_id")
    if ctx_zone and not p.zones and not p.gouvernorats and any(i in intents for i in ("compatibility", "incentives", "zone_info", "compare")):
        try:
            p.zones = [int(ctx_zone)]
        except (TypeError, ValueError):
            pass

    if p.ambiguites:
        n = p.ambiguites[0].split(":", 1)[1]
        plan.blocks.append(Block("text", {"key": "ambiguous_alf", "params": {"n": n}}))
        plan.action = "clarification"
        return plan

    for intent in intents[:2]:
        if intent == "cancel":
            plan.blocks.append(Block("text", {"key": "thanks"}))
            plan.action = "accueil"
        elif intent == "help":
            plan.blocks.append(Block("text", {"key": "help"}))
            plan.choices = ["choice_search", "choice_proc", "choice_incent", "choice_study"]
            plan.action = "accueil"
        elif intent == "contact":
            # Coordonnées validées par l'AFI (base de connaissances) si elles existent, sinon renvoi vers le site
            known = sources.find_knowledge(db, "contacter agence telephone adresse siege", theme_contient="contact")
            if known and not known.get("demo"):
                plan.blocks.append(Block("knowledge", known))
                plan.sources.append({"titre": known["source_titre"], "lien": known["source_url"]})
            else:
                plan.blocks.append(Block("text", {"key": "contact"}))
            plan.action = "contact"
        elif intent == "about":
            known = sources.find_knowledge(db, "qu'est-ce que l'afi presentation creation tutelle agence fonciere industrielle",
                                           theme_contient="qu'est-ce")
            if known and not known.get("demo"):
                plan.blocks.append(Block("knowledge", known))
                plan.sources.append({"titre": known["source_titre"], "lien": known["source_url"]})
            else:
                plan.blocks.append(Block("text", {"key": "about"}))
            plan.choices = ["choice_search", "choice_proc", "choice_contact"]
            plan.action = "information"
        elif intent == "status":
            plan.blocks.append(Block("text", {"key": "status_requests"}))
            plan.action = "orientation"
        elif intent == "greeting":
            plan.blocks.append(Block("text", {"key": "greeting"}))
            plan.choices = ["choice_search", "choice_proc", "choice_incent", "choice_study"]
            plan.action = "accueil"
        elif intent == "thanks":
            plan.blocks.append(Block("text", {"key": "thanks"}))
            plan.action = "accueil"
        elif intent == "search":
            last = state.get("last_criteria")
            groupes = _groupes(p)
            # Relance (« et à Sousse ? ») ou correction (« non, plutôt 2 000 m² ») : on garde les autres critères
            corrige = bool(last) and formats.correction(message)
            if last and (groupes <= 1 or corrige):
                p = _merge_with_memory(p, last)
            if not p.has_search_criteria():
                plan.blocks.append(Block("text", {"key": "ask_criteria"}))
                plan.choices = ["choice_study"]
                plan.action = "clarification"
                continue
            res = tools.search_lots(db, p)
            if corrige and any(res.criteres.get(k) != last.get(k) for k in _CRITERES):
                plan.blocks.append(Block("text", {"key": "correction_ok"}))
            plan.blocks.append(Block("search", res))
            if "malyoun" in p.hypotheses:
                plan.blocks.append(Block("text", {"key": "assumption_malyoun"}))
            manquants = _manquants(res.criteres)
            if manquants and groupes >= 1:
                plan.blocks.append(Block("ask_more", manquants))
            plan.action = "recherche"
            plan.facts["lots"] = [f.id for f in res.lots]
            state["last_criteria"] = res.criteres
            state["last_lots"] = [f.reference for f in res.lots]
            if res.lots:
                plan.choices = ["choice_cheapest", "choice_incent", "choice_proc"]
            elif res.criteres.get("statut") == "enchere" and "procedure" not in intents:
                # Aucune enchère en cours : on explique comment se déroulent les ventes aux enchères de l'AFI
                fact = tools.procedure(db, "ENCH")
                if fact:
                    plan.blocks.append(Block("procedure", fact))
                    plan.sources.append({"titre": fact.source, "lien": fact.lien})
        elif intent == "why":
            refs = state.get("last_lots") or []
            if refs and state.get("last_criteria"):
                last = Parsed(**{k: v for k, v in state["last_criteria"].items() if k in Parsed.__dataclass_fields__})
                res = tools.search_lots(db, last, limit=len(refs))
                plan.blocks.append(Block("why", [f for f in res.lots if f.reference in refs]))
                plan.action = "recherche"
            else:
                plan.blocks.append(Block("text", {"key": "ask_criteria"}))
                plan.action = "clarification"
        elif intent == "compare":
            if p.lots and len(p.lots) >= 2:
                plan.blocks.append(Block("compare_lots", tools.lots_by_refs(db, p.lots)))
            elif len(p.zones) >= 2 or len(p.gouvernorats) >= 2 or (p.zones and p.gouvernorats):
                plan.blocks.append(Block("compare_zones", tools.compare_zones(db, p.zones or None, p.gouvernorats or None)
                                         if not (p.zones and p.gouvernorats) else
                                         tools.compare_zones(db, p.zones, None) + tools.compare_zones(db, None, p.gouvernorats)))
            elif len(p.gouvernorats) == 1:
                plan.blocks.append(Block("compare_zones", tools.compare_zones(db, None, p.gouvernorats)))
            elif state.get("last_lots"):
                plan.blocks.append(Block("compare_lots", tools.lots_by_refs(db, state["last_lots"][:3])))
            else:
                plan.blocks.append(Block("text", {"key": "compare_need"}))
                plan.action = "clarification"
                continue
            plan.action = "comparaison"
        elif intent == "compatibility":
            if not p.secteurs:
                plan.blocks.append(Block("text", {"key": "compat_need_sector"}))
                plan.action = "clarification"
                continue
            if not p.zones and not p.gouvernorats:
                plan.blocks.append(Block("text", {"key": "compat_need_place"}))
                plan.action = "clarification"
                continue
            plan.blocks.append(Block("compat", tools.compatibility(db, p.secteurs, p.zones or None, p.gouvernorats or None)))
            plan.action = "compatibilite"
            if "search" in intents:
                break  # la compatibilité propose déjà des alternatives
        elif intent == "incentives":
            if not p.gouvernorats and not p.zones:
                plan.blocks.append(Block("text", {"key": "incent_need_place"}))
                plan.action = "clarification"
                continue
            facts = tools.incentives(db, p.gouvernorats, p.zones)
            plan.blocks.append(Block("incentives", facts))
            plan.action = "avantages"
            real = next((f for f in facts if f.par_zone), None)
            plan.sources.append({"titre": real.source, "lien": real.lien} if real else
                                {"titre": tools.INCITATIONS_SOURCE, "lien": None})
        elif intent == "orientation":
            plan.blocks.append(Block("orientation", tools.orientation(db, p.secteurs, etranger=bool(study.FOREIGN.search(normalize(message))))))
            plan.action = "orientation"
        elif intent == "procedure":
            if p.service:
                fact = tools.procedure(db, p.service)
                if fact:
                    plan.blocks.append(Block("procedure", fact))
                    plan.sources.append({"titre": fact.source, "lien": fact.lien})
                    plan.action = "procedure"
                    continue
            plan.blocks.append(Block("procedure_menu", tools.procedures_list(db)))
            plan.action = "clarification"
        elif intent == "study":
            etude, step = study.start(db, session_id, lang.variant)
            state["study_id"] = etude.id
            plan.blocks.append(Block("text", {"key": "study_intro"}))
            plan.blocks.append(Block("study_question", step))
            plan.action = "etude"
        elif intent == "zones_list":
            plan.blocks.append(Block("zones_list", {"gouvernorats": list(p.gouvernorats),
                                                    "zones": tools.zones_with_lots(db, p.gouvernorats)}))
            plan.choices = ["choice_search", "choice_incent", "choice_proc"]
            plan.action = "liste_zones"
        elif intent == "zone_info":
            for z in tools.zones_for(db, p.zones):
                plan.blocks.append(Block("zone_sheet", tools.zone_fact(db, z)))
            plan.action = "fiche_zone"
            plan.choices = ["choice_incent", "choice_proc"]
        elif intent == "lot_info":
            facts = tools.lots_by_refs(db, p.lots) + tools.lots_by_numeros(db, p.zones, p.lot_numeros)
            if facts:
                plan.blocks.append(Block("compare_lots", facts))
            else:
                plan.blocks.append(Block("text", {"key": "lot_not_found"}))
                plan.choices = ["choice_search"]
            plan.action = "fiche_lot"
        else:  # unknown : fiche de connaissance validée, puis extrait de source configurée, sinon aveu
            known = sources.find_knowledge(db, message) if message else None
            excerpt = None if known or not message else sources.find_excerpt(db, message)
            if known or excerpt:
                plan.blocks.append(Block("knowledge" if known else "excerpt", known or excerpt))
                info = known or excerpt
                plan.sources.append({"titre": info["source_titre"], "lien": info["source_url"]})
                plan.action = "information"
                continue
            plan.blocks.append(Block("text", {"key": "unknown"}))
            plan.choices = ["choice_search", "choice_proc", "choice_incent", "choice_study", "choice_contact"]
            plan.action = "inconnu"
            plan.compris = False
    if not plan.blocks:
        plan.blocks.append(Block("text", {"key": "unknown"}))
        plan.action, plan.compris = "inconnu", False
    if plan.action in {"recherche", "comparaison", "compatibilite", "avantages", "fiche_zone", "fiche_lot"}:
        plan.sources.insert(0, {"titre": DATA_SOURCE_DEMO if tools.donnees_demo(db) else DATA_SOURCE, "lien": None})
    return plan


# ---------------------------------------------------------------------------------------------------------
# Mode agent
# ---------------------------------------------------------------------------------------------------------
_SANS_AGENT = frozenset({"greeting", "thanks", "cancel", "help", "contact", "about", "status"})


def agent_actif(provider: LLMProvider) -> bool:
    return bool(get_settings().llm_agent and provider.supports_tools and provider.available())


def _merite_agent(p: Parsed) -> bool:
    """Salutations, remerciements, aide : les règles répondent aussi bien, sans attendre le modèle."""
    return not p.ambiguites and not set(p.intents) <= _SANS_AGENT


def _merge_plans(plans: list[Plan]) -> Plan:
    out = Plan(action="clarification", compris=False)
    seen_sources: set = set()
    seen_text: set = set()
    for pl in plans:
        for b in pl.blocks:
            if b.kind == "text":
                if b.data.get("key") in seen_text:
                    continue
                seen_text.add(b.data.get("key"))
            out.blocks.append(b)
        for c in pl.choices:
            if c not in out.choices:
                out.choices.append(c)
        for src in pl.sources:
            key = (src.get("titre"), src.get("lien"))
            if key not in seen_sources:
                seen_sources.add(key)
                out.sources.append(src)
        out.facts.update(pl.facts)
        out.compris = out.compris or pl.compris
        if out.action in {"clarification", "inconnu"} and pl.action not in {"clarification", "inconnu"}:
            out.action = pl.action
        elif out.action == "clarification" and pl.action == "inconnu" and not pl.compris and len(plans) == 1:
            out.action = pl.action
    out.choices = out.choices[:4]
    if not out.blocks:
        out.blocks.append(Block("text", {"key": "unknown"}))
        out.action = "inconnu"
    return out


def _remember(state: dict, plan: Plan, text: str, lang: LangResult) -> None:
    if plan.action in _FORMES_RENDUES:
        state["derniere_question"] = {"texte": text, "lang": lang.lang}
    elif plan.action in _AUTRES_SUJETS:
        state.pop("derniere_question", None)


# ---------------------------------------------------------------------------------------------------------
# Point d'entrée
# ---------------------------------------------------------------------------------------------------------
def respond(db: Session, message: str, history: list[dict] | None = None, lang_hint: str | None = None,
            contexte: dict | None = None, provider: LLMProvider | None = None) -> dict:
    started = time.perf_counter()
    settings = get_settings()
    provider = provider or get_provider()
    contexte = contexte or {}
    history = (history or [])[-settings.max_history_messages:]
    session_id = str(contexte.get("session_id") or "anonyme")[:64]
    row, state = _load_state(db, session_id)
    previous = LangResult(**state["lang"]) if state.get("lang") else None
    message = (message or "").strip()
    scrubbed = pii.scrub(message)

    if len(message) > settings.max_question_chars:
        lang = detect(message[: settings.max_question_chars], lang_hint, previous)
        plan = Plan(blocks=[Block("text", {"key": "too_long", "params": {"max": settings.max_question_chars}})],
                    action="clarification", compris=True)
        return _finish(db, row, state, plan, lang, scrubbed, message, "regles", started, session_id)

    lang = detect(message, lang_hint, previous)
    moteur = "regles"

    # Étude de projet en cours : la réponse alimente l'étude (sauf demande d'annulation)
    if state.get("study_id"):
        index = get_index(db)
        p = parse(message, lang.lang, index)
        if "cancel" in p.intents:
            study.cancel(db, state["study_id"])
            state.pop("study_id", None)
            plan = Plan(blocks=[Block("text", {"key": "study_cancelled"})], action="etude")
        else:
            outcome = study.answer(db, state["study_id"], scrubbed.text, lang, index)
            if outcome["done"]:
                state.pop("study_id", None)
                plan = Plan(blocks=[Block("study_done", outcome)], action="etude",
                            sources=[{"titre": DATA_SOURCE_DEMO if tools.donnees_demo(db) else DATA_SOURCE, "lien": None}])
            else:
                plan = Plan(blocks=[Block("study_question", outcome["step"])], action="etude")
        return _finish(db, row, state, plan, lang, scrubbed, message, moteur, started, session_id)

    index = get_index(db)
    # « En détail », « synthèse courte », « sous forme de tableau » : seule, la demande rejoue la dernière
    # question de fond (recherche ou procédure) avec ce rendu ; avec une vraie question, elle ne change que le rendu.
    mode = formats.demande(message)
    question, question_lang, reprise = message, lang.lang, False
    if mode and formats.pure(message):
        derniere = state.get("derniere_question")
        if not derniere:
            plan = Plan(blocks=[Block("text", {"key": "format_no_context"})], action="clarification",
                        choices=["choice_search", "choice_proc"])
            return _finish(db, row, state, plan, lang, scrubbed, message, moteur, started, session_id)
        question, question_lang, reprise = derniere["texte"], derniere["lang"], True
    p = parse(question, question_lang, index)
    if p.intents == ["unknown"] and formats.hors_sujet(message):
        # Calcul, culture générale… : refus poli avec rappel du domaine (pas une lacune de vocabulaire à apprendre)
        plan = Plan(blocks=[Block("text", {"key": "offtopic"})], action="hors_sujet",
                    choices=["choice_search", "choice_proc", "choice_incent"])
        return _finish(db, row, state, plan, lang, scrubbed, message, moteur, started, session_id)
    # Mode agent : le modèle de langage découpe la demande et enchaîne les outils (voir orchestrateur.py).
    # Toute défaillance (modèle absent, délai, aucun outil choisi) laisse la main aux règles ci-dessous.
    trace = None
    if not reprise and agent_actif(provider) and _merite_agent(p):
        ctx = orchestrateur.Contexte(db=db, state=state, contexte=contexte, lang=lang, session_id=session_id,
                                     message=scrubbed.text, index=index, parsed=p)
        run = orchestrateur.run(provider, ctx, history, demo=tools.donnees_demo(db),
                                deadline_s=max(settings.llm_timeout_s, 30.0))
        trace = run.trace()
        if run.ok and ctx.plans:
            plan = _merge_plans(ctx.plans)
            plan.mode = mode
            _remember(state, plan, scrubbed.text, lang)
            if not plan.compris:
                learning.record_unknown(db, tokens=p.inconnus, lang=lang.variant, session_hash=_session_hash(session_id),
                                        question=scrubbed.text, llm_suggestions=p.suggestions_llm)
            synthese = run.synthese if lang.lang not in orchestrateur.DIALECTES else None
            trace["synthese"] = synthese is not None
            reply = _finish(db, row, state, plan, lang, scrubbed, message, f"agent:{provider.model}"[:40], started,
                            session_id, synthese=synthese)
            reply["agent"] = trace
            reply["comprehension"] = {"intentions": [s["outil"] for s in trace["etapes"]], "confiance": 1.0,
                                      "criteres": {}}
            return reply
    if p.intents == ["unknown"] and provider.available() and trace is None:
        p = enrich_with_llm(p, scrubbed.text, provider)
        moteur = p.moteur
    plan = decide(db, p, state, contexte, lang, session_id, message=scrubbed.text if not reprise else question)
    plan.mode, plan.reprise = mode, reprise
    if plan.action in _FORMES_RENDUES and not reprise:
        state["derniere_question"] = {"texte": scrubbed.text, "lang": lang.lang}
    elif plan.action in _AUTRES_SUJETS:
        state.pop("derniere_question", None)
    if not plan.compris:
        learning.record_unknown(db, tokens=p.inconnus, lang=lang.variant, session_hash=_session_hash(session_id),
                                question=scrubbed.text, llm_suggestions=p.suggestions_llm)
    reply = _finish(db, row, state, plan, lang, scrubbed, message, moteur, started, session_id, provider=provider)
    if trace is not None:
        reply["agent"] = trace  # tentative de l'agent (repli sur les règles), visible dans la trace
    reply["comprehension"] = {"intentions": p.intents, "confiance": p.confiance, "criteres": {
        k: v for k, v in p.to_dict().items()
        if k in {"gouvernorats", "zones", "surface_min", "surface_max", "budget_max", "prix_m2_max", "proximites",
                 "secteurs", "service", "statut"} and v not in (None, [])}}
    return reply


def _finish(db: Session, row: ChatbotSession, state: dict, plan: Plan, lang: LangResult, scrubbed: pii.ScrubResult,
            raw_message: str, moteur: str, started: float, session_id: str, provider: LLMProvider | None = None,
            synthese: str | None = None) -> dict:
    settings = get_settings()
    v = lang.variant
    demo = tools.donnees_demo(db)
    text = render(plan, v, demo)
    if synthese:  # synthèse de l'agent (vérifiée par le garde-fou), puis les blocs déterministes
        text = f"{synthese}\n\n{text}"

    # Reformulation optionnelle par LLM, acceptée seulement si le garde-fou factuel valide le résultat
    # (jamais sur une forme demandée : tableau, synthèse ou détail restent tels que rendus)
    if provider and settings.llm_reformulate and provider.available() and plan.compris and not plan.mode:
        candidate = provider.generate(
            system=("Reformule ce message pour qu'il soit naturel, dans la même langue et la même écriture. "
                    "Ne modifie, n'ajoute ni ne retire aucun nombre, nom de zone ou balise [[...]]."),
            user=text)
        if candidate and guard_reformulation(text, candidate).ok:
            text, moteur = candidate, f"{moteur}+reformulation"

    # Un tableau ne se lit pas à voix haute : la voix lit la réponse sous sa forme courante
    spoken = dataclasses.replace(plan, mode=None) if plan.mode == formats.TABLEAU else plan
    tts_text, tts_lang, tts_notice = (render(spoken, v, demo) if spoken is not plan else text,
                                      TTS_LANG.get(lang.lang, "ar-SA"), None)
    if synthese and spoken is not plan:
        tts_text = f"{synthese}\n\n{tts_text}"
    if lang.lang in {"tn", "dz", "ly"}:
        tts_text = render(spoken, "ar", demo)
        tts_lang, tts_notice = "ar-SA", t(v, "voice_notice")

    state["lang"] = {"lang": lang.lang, "script": lang.script, "confidence": lang.confidence}
    row.state_json = json.dumps(state, ensure_ascii=False, default=str)
    row.updated_at = datetime.now(timezone.utc)
    log = ChatbotLog(session_id=session_id, langue=lang.lang, ecriture=lang.script, question=scrubbed.text,
                     intention=plan.action, moteur=moteur, reponse=text,
                     latence_ms=int((time.perf_counter() - started) * 1000), compris=plan.compris,
                     donnees_perso_masquees=not scrubbed.clean)
    db.add(log)
    db.commit()
    return {
        "message": text,
        "log_id": log.id,
        "source": "; ".join(s["titre"] for s in plan.sources if s.get("titre")) or None,
        "sources": plan.sources,
        "action": plan.action,
        "lang": lang.lang,
        "script": lang.script,
        "variant": v,
        "direction": "rtl" if lang.rtl else "ltr",
        "tts": {"text": tts_text, "lang": tts_lang, "notice": tts_notice},
        "demo": demo,
        "moteur": moteur,
        "latence_ms": log.latence_ms,
        "format": plan.mode,
        "reprise": plan.reprise,
    }
