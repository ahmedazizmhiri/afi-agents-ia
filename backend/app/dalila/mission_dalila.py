"""Dalila en mode agent : le visiteur confie son projet, Dalila le prend en charge de bout en bout.

Exemple : « Je veux installer une usine textile de 2 000 m² à Sousse ou Monastir avec 400 000 DT : trouve-moi le
meilleur terrain et prépare mon dossier. » Dalila planifie, cherche les lots (plusieurs lieux si utile), vérifie que
l'activité est autorisée, compare les avantages, constitue le dossier de l'investisseur (lots présélectionnés,
compatibilité, avantages, démarche et pièces), puis demande un rendez-vous au service commercial de l'AFI. La
mission attend la réponse de l'AFI (agent humain, page de supervision), puis informe le visiteur.

Dalila ne réserve, ne vend ni ne promet rien : un lot réservé n'est jamais proposé ; les critères chiffrés (surface,
budget) viennent du visiteur ; tous les chiffres viennent du référentiel de l'AFI.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import pii
from ..core.mission import FABRIQUES, AgentAction, AgentMission, Configuration, OutilMission
from ..core.textnorm import normalize, numbers_in
from . import tools
from .agent import get_index
from .lang import detect
from .lexicon import SECTEURS
from .models import ChatbotLog
from .nlu import Parsed, parse

LANGUES = {"fr": "français", "en": "anglais", "ar": "arabe standard"}
MESSAGES = {
    "fr": "Je prends votre projet en charge : je cherche les terrains, vérifie que votre activité y est autorisée, "
          "compare les avantages, prépare votre dossier et demande un rendez-vous à l'AFI. Suivez chaque étape "
          "ci-dessous.",
    "en": "I'm taking charge of your project: I search the plots, check your activity is allowed, compare the "
          "incentives, prepare your file and request a meeting with AFI. Follow each step below.",
    "ar": "أتكفل بمشروعك: أبحث عن المقاسم، وأتحقق من أن نشاطك مسموح به، وأقارن الامتيازات، وأعد ملفك وأطلب موعدا "
          "مع الوكالة. تابع كل خطوة أدناه.",
}
EXEMPLE = ("Je veux installer une usine textile d'environ 2 000 m² à Sousse ou Monastir avec un budget de "
           "400 000 DT : trouve-moi le meilleur terrain et prépare mon dossier.")

# Le visiteur confie une tâche (et non une simple question) : « prépare mon dossier », « occupe-toi de mon projet »
_MISSION = re.compile(
    r"(?:prepare|constitue|monte|etablis|prepares|preparer)[- ](?:moi )?(?:mon|le|un) dossier|"
    r"occupe[- ]toi de mon projet|prends en charge mon projet|"
    r"prepare my (?:file|application|dossier)|take care of my project|handle my project|"
    r"(?:جهز|حضر|اعد|اعمل)(?: ?لي)? (?:ال)?ملف|تكفل بمشروعي")


def est_une_mission(message: str) -> bool:
    return bool(_MISSION.search(normalize(message)))


def _langue(message: str, hint: str | None) -> str:
    lr = detect(message, hint)
    if lr.lang == "en":
        return "en"
    if lr.script == "arab":
        return "ar"
    return "fr"


def visiteur(session_id: str) -> str:
    return f"visiteur:{session_id}"


class _Outils:
    def __init__(self, db: Session, mission: AgentMission) -> None:
        self.db, self.m = db, mission
        self.index = get_index(db)
        self.cites = numbers_in(mission.objectif)
        compris = parse(mission.objectif, mission.langue, self.index)
        self.compris = compris
        self.lus = {x for x in (compris.surface_min, compris.surface_max, compris.surface_cible, compris.budget_max,
                                compris.prix_m2_max) if x}
        self.trouves: dict[str, dict[str, Any]] = {}  # lots vus dans les recherches : référence -> faits

    # -- arguments du modèle → référentiel
    def lieu(self, texte: Any) -> tuple[list[str], list[int]]:
        p = parse(str(texte or ""), "fr", self.index)
        return list(p.gouvernorats), list(p.zones)

    def secteur(self, texte: Any) -> list[str]:
        t = str(texte or "").strip().lower()
        if t in SECTEURS:
            return [t]
        return list(parse(t, "fr", self.index).secteurs) or list(self.compris.secteurs)

    def nombre(self, v: Any, champ: str, ecartes: list[str]) -> float | None:
        if v in (None, "", 0) or isinstance(v, bool):
            return None
        try:
            x = float(v)
        except (TypeError, ValueError):
            return None
        if any(abs(x - n) < 0.5 for n in self.cites) or any(abs(x - n) < 0.5 for n in self.lus):
            return round(x, 2)
        ecartes.append(f"{champ} = {x:g} (non cité par le visiteur)")
        return None

    @staticmethod
    def _lot(f: tools.LotFact) -> dict[str, Any]:
        return {"reference": f.reference, "zone": f.zone_nom, "gouvernorat": f.gouvernorat,
                "surface_m2": round(f.surface), "prix_m2_dt": f.prix_m2,
                "prix_total_dt": round(f.prix_total) if f.prix_total else None, "statut": f.statut}

    def critere(self, v: Any, champ: str, visiteur: float | None, ecartes: list[str]) -> float | None:
        """Les critères du visiteur s'appliquent toujours ; le modèle ne peut que les préciser (valeur citée)."""
        x = self.nombre(v, champ, ecartes)
        return x if x is not None else visiteur

    # -- lecture
    def rechercher_lots(self, p: dict) -> dict[str, Any]:
        ecartes: list[str] = []
        govs, zones = self.lieu(p.get("lieu"))
        if not (govs or zones):
            govs, zones = list(self.compris.gouvernorats), list(self.compris.zones)
        c = self.compris
        parsed = Parsed(intents=["search"], gouvernorats=govs, zones=zones, secteurs=self.secteur(p.get("secteur")),
                        surface_min=self.critere(p.get("surface_min_m2"), "surface minimale", c.surface_min, ecartes),
                        surface_max=self.critere(p.get("surface_max_m2"), "surface maximale", c.surface_max, ecartes),
                        surface_cible=c.surface_cible,
                        budget_max=self.critere(p.get("budget_max_dt"), "budget", c.budget_max, ecartes))
        if not parsed.has_search_criteria():
            return {"erreur": "aucun critère exploitable : précise le lieu ou le secteur cité par le visiteur"}
        res = tools.search_lots(self.db, parsed, limit=8)
        facts = [f for f in res.lots if f.statut != "reserve"][:5]  # un lot réservé n'est jamais proposé
        # Faits déterministes par lot : le modèle n'a ni à comparer des prix ni à deviner la compatibilité
        compat = ({r.zone_nom: r.statut for r in tools.compatibility(
            self.db, parsed.secteurs, sorted({f.zone_id for f in facts}), None).resultats}
            if parsed.secteurs and facts else {})
        budget = parsed.budget_max
        lots = []
        for f in facts:
            d = self._lot(f)
            if budget and f.prix_total:
                d["dans_le_budget"] = f.prix_total <= budget
            if parsed.surface_min or parsed.surface_max:
                d["surface_conforme"] = ((parsed.surface_min or 0) <= f.surface
                                         <= (parsed.surface_max or float("inf")))
            if compat:
                d["activite"] = compat.get(f.zone_nom, "inconnu")
            lots.append(d)
            self.trouves[f.reference] = d
        lieux = tools.zones_for(self.db, zones or None, govs or None) if (zones or govs) else []
        out: dict[str, Any] = {
            "lieux": [z.nom for z in lieux][:6] or govs,
            "criteres_appliques": {k: v for k, v in res.criteres.items()
                                   if k in {"gouvernorats", "zones", "secteurs", "surface_min", "surface_max",
                                            "budget_max"} and v not in (None, [], False)},
            "total": res.total, "lots": lots,
            "synthese": (f"{len(lots)} lot(s) proposé(s)"
                         + (f", dont {sum(1 for x in lots if x.get('dans_le_budget'))} dans le budget" if budget else "")
                         if lots else "aucun lot ne correspond : essaie un autre lieu cité ou une zone proche")}
        if res.relaxe:
            out["assouplissements"] = res.relaxe
        conseil = self.conseil(lots, parsed.surface_cible)
        if conseil:
            out["conseil"] = conseil
        if ecartes:
            out["arguments_ecartes"] = ecartes
        return out

    @staticmethod
    def conseil(lots: list[dict[str, Any]], cible: float | None) -> str | None:
        """Aucun lot exactement conforme : les plus proches restent une vraie proposition (l'AFI ajuste au rendez-vous)."""
        if not lots or all(x.get("surface_conforme", True) and x.get("dans_le_budget", True) for x in lots):
            return None
        bons = [x for x in lots if x.get("dans_le_budget") is not False and x.get("activite") != "interdite"]
        if not bons:
            return None
        bons.sort(key=lambda x: abs(x["surface_m2"] - cible) if cible else 0)
        refs = ", ".join(x["reference"] for x in bons[:2])
        return (f"Aucun lot n'est exactement dans la fourchette demandée, mais {refs} sont dans le budget et "
                "l'activité y est permise : propose-les dans le dossier en signalant l'écart ; le rendez-vous avec "
                "l'AFI permettra d'ajuster le projet.")

    def verifier_compatibilite(self, p: dict) -> dict[str, Any]:
        secteurs = self.secteur(p.get("secteur"))
        if not secteurs:
            return {"erreur": "secteur d'activité non compris"}
        govs, zones = self.lieu(p.get("lieu"))
        if not (govs or zones):
            govs, zones = list(self.compris.gouvernorats), list(self.compris.zones)
        r = tools.compatibility(self.db, secteurs, zones or None, govs or None)
        return {"secteur": secteurs[0], "zones": [{"zone": c.zone_nom, "statut": c.statut,
                                                    "voisins_nuisants": c.voisins_nuisants[:3]}
                                                   for c in r.resultats][:8],
                "alternatives": [z.nom for z in r.alternatives][:4]}

    def avantages(self, p: dict) -> dict[str, Any]:
        govs, zones = self.lieu(p.get("lieu"))
        if not (govs or zones):
            govs, zones = list(self.compris.gouvernorats), list(self.compris.zones)
        if not govs and zones:
            govs = sorted({z.gouvernorat.code for z in tools.zones_for(self.db, zones, None)})
        if not govs:
            return {"erreur": "lieu non compris"}
        facts = tools.incentives(self.db, govs, zones)
        return {"avantages": [{"gouvernorat": f.gouvernorat, "groupe_zdr": f.groupe_zdr, "taux": f.taux,
                               "source": f.source} for f in facts][:4],
                "rappel": "Estimation indicative : l'éligibilité est confirmée par l'APII et l'AFI."}

    def comparer_zones(self, p: dict) -> dict[str, Any]:
        govs, zones = self.lieu(p.get("lieux"))
        if not (govs or zones):
            govs, zones = list(self.compris.gouvernorats), list(self.compris.zones)
        facts = tools.compare_zones(self.db, zones or None, govs or None)
        return {"zones": [{"zone": z.nom, "gouvernorat": z.gouvernorat, "lots_disponibles": z.lots_disponibles,
                           "prix_m2_min": z.prix_m2_min, "groupe_zdr": z.groupe_zdr,
                           "port_km": z.distances.get("port"), "autoroute_km": z.distances.get("autoroute")}
                          for z in facts][:6]}

    def procedure_acquisition(self, _p: dict) -> dict[str, Any]:
        f = tools.procedure(self.db, "ACQ")
        if f is None:
            return {"erreur": "procédure d'acquisition absente du référentiel"}
        return {"conditions": f.conditions, "pieces": f.pieces, "frais": f.frais, "lieu_depot": f.lieu_depot,
                "lien": f.lien}

    # -- actions
    @staticmethod
    def _refs(texte: Any) -> list[str]:
        refs = re.findall(r"[A-Za-z0-9]+(?:-[A-Za-z0-9]+)+", str(texte or ""))
        return list(dict.fromkeys(r.upper() for r in refs))[:3]

    def constituer_dossier(self, p: dict) -> dict[str, Any]:
        refs = self._refs(p.get("lots"))
        facts = tools.lots_by_refs(self.db, refs) if refs else []
        if not facts:
            vus = [r for r, d in self.trouves.items() if d.get("activite") != "interdite"][:6]
            return {"erreur": "aucun lot reconnu : reprends les références exactes des résultats de recherche",
                    "references_trouvees": vus or "aucune : lance d'abord rechercher_lots"}
        reserves = [f.reference for f in facts if f.statut == "reserve"]
        if reserves:
            return {"erreur": f"lot réservé, jamais proposé : {', '.join(reserves)}"}
        secteurs = self.secteur(p.get("secteur"))
        zones = sorted({f.zone_id for f in facts})
        compat = tools.compatibility(self.db, secteurs, zones, None).resultats if secteurs else []
        avantages = tools.incentives(self.db, sorted({f.gouvernorat_code for f in facts}), zones)
        proc = tools.procedure(self.db, "ACQ")
        lignes = ["DOSSIER INVESTISSEUR — préparé par Dalila, agent IA de l'AFI",
                  "Informations indicatives issues du référentiel de l'AFI, à confirmer par le service commercial.",
                  f"Date : {date.today().strftime('%d/%m/%Y')}", "", f"Projet : {self.m.objectif}", "",
                  "1. Lots présélectionnés"]
        for f in facts:
            prix = f"{f.prix_m2:g} DT/m² — total {round(f.prix_total):,} DT".replace(",", " ") if f.prix_m2 else "prix à confirmer"
            ecarts = []
            c = self.compris
            if (c.surface_min and f.surface < c.surface_min) or (c.surface_max and f.surface > c.surface_max):
                ecarts.append("surface différente de celle demandée")
            if c.budget_max and f.prix_total and f.prix_total > c.budget_max:
                ecarts.append("au-delà du budget indiqué")
            lignes.append(f"- {f.reference} — {f.zone_nom} ({f.gouvernorat}) — {round(f.surface):,} m² — {prix}"
                          .replace(",", " ") + f" — {f.statut}" + (f" ({' ; '.join(ecarts)})" if ecarts else ""))
        if compat:
            lignes += ["", f"2. Compatibilité de l'activité « {tools.secteur_label(secteurs[0])} »"]
            statut = {"autorisee": "autorisée", "interdite": "non autorisée", "inconnu": "à confirmer (cahier des charges)"}
            lignes += [f"- {c.zone_nom} : {statut.get(c.statut, c.statut)}" for c in compat]
        if avantages:
            lignes += ["", "3. Avantages (développement régional)"]
            lignes += [f"- {a.gouvernorat} : " + (f"zone de développement régional, groupe {a.groupe_zdr}"
                                                   if a.groupe_zdr else "hors zone de développement régional")
                       + (f", taux indicatif {a.taux:g}" if a.taux else "") + f" — source : {a.source}" for a in avantages]
        if proc:
            lignes += ["", "4. Démarche d'acquisition (AFI)", f"- Conditions : {proc.conditions or 'à confirmer'}"]
            lignes += [f"- Pièce : {x}" for x in proc.pieces or []]
            lignes.append(f"- Dépôt : {proc.lieu_depot or 'à confirmer'}")
        lignes += ["", "5. Prochaine étape : rendez-vous avec le service commercial de l'AFI."]
        contenu = "\n".join(lignes)
        a = AgentAction(mission_id=self.m.id, module="dalila", type="dossier", marche_ref=None,
                        titre=f"Dossier investisseur — {', '.join(f.reference for f in facts)}", contenu=contenu,
                        statut="pret", donnees_json=json.dumps({"lots": [f.reference for f in facts]}),
                        cree_par="agent:dalila")
        self.db.add(a)
        self.db.commit()
        return {"cree": f"dossier n° {a.id}", "lots": [f.reference for f in facts],
                "sections": ["lots", "compatibilité", "avantages", "démarche et pièces"]}

    def demander_rendez_vous(self, p: dict) -> dict[str, Any]:
        deja = self.db.execute(select(AgentAction).where(AgentAction.mission_id == self.m.id,
                                                         AgentAction.type == "rendez_vous")).scalar_one_or_none()
        if deja:
            return {"deja_existant": deja.id, "consigne": "demande déjà envoyée : n'en crée pas d'autre"}
        dossier = self.db.execute(select(AgentAction).where(AgentAction.mission_id == self.m.id,
                                                            AgentAction.type == "dossier")
                                  .order_by(AgentAction.id.desc())).scalars().first()
        motif = pii.scrub(str(p.get("motif") or "").strip()[:300]).text
        a = AgentAction(mission_id=self.m.id, module="dalila", type="rendez_vous", marche_ref=None,
                        titre="Demande de rendez-vous — investisseur (Dalila)",
                        contenu=(motif or "Présentation du projet et des lots présélectionnés.")
                        + (f"\nDossier n° {dossier.id} : {dossier.titre}" if dossier else ""),
                        destinataire="agent_afi", statut="en_attente", priorite="normale",
                        donnees_json=json.dumps({"dossier": dossier.id if dossier else None}),
                        cree_par="agent:dalila")
        self.db.add(a)
        self.db.commit()
        return {"demande": f"demande de rendez-vous n° {a.id}", "statut": "en attente du service commercial de l'AFI",
                "consigne": "Termine maintenant : la mission reprendra quand l'AFI aura répondu."}

    def terminer(self, _p: dict) -> dict[str, Any]:  # pragma: no cover - traité par le moteur
        return {}


def _outils(o: _Outils) -> list[OutilMission]:
    lieu = {"type": "string", "description": "Gouvernorat(s) ou zone(s) tels que cités, ex. « Sousse » ou « Sousse, Monastir »"}
    secteur = {"type": "string", "enum": list(SECTEURS)}
    return [
        OutilMission("rechercher_lots", "Cherche les lots disponibles (jamais les lots réservés) selon le lieu, le "
                     "secteur, la surface et le budget cités par le visiteur.",
                     {"lieu": lieu, "secteur": secteur, "surface_min_m2": {"type": "number"},
                      "surface_max_m2": {"type": "number"}, "budget_max_dt": {"type": "number"}},
                     o.rechercher_lots, libelle="Recherche de terrains", requis=["lieu", "secteur"]),
        OutilMission("verifier_compatibilite", "Vérifie que l'activité est autorisée par le cahier des charges des "
                     "zones d'un lieu.", {"secteur": secteur, "lieu": lieu}, o.verifier_compatibilite,
                     libelle="Compatibilité de l'activité"),
        OutilMission("avantages", "Avantages du développement régional pour un lieu.", {"lieu": lieu}, o.avantages,
                     libelle="Avantages"),
        OutilMission("comparer_zones", "Compare plusieurs zones ou gouvernorats (lots, prix, distances).",
                     {"lieux": lieu}, o.comparer_zones, libelle="Comparaison des zones"),
        OutilMission("procedure_acquisition", "Démarche d'acquisition d'un lot auprès de l'AFI : conditions, pièces, "
                     "lieu de dépôt.", {}, o.procedure_acquisition, libelle="Démarche d'acquisition"),
        OutilMission("constituer_dossier", "ACTION : constitue le dossier de l'investisseur avec 1 à 3 lots "
                     "présélectionnés (références exactes, séparées par des virgules).",
                     {"lots": {"type": "string"}, "secteur": secteur}, o.constituer_dossier, genre="action",
                     libelle="Dossier investisseur"),
        OutilMission("demander_rendez_vous", "DEMANDE À L'AFI : rendez-vous avec le service commercial pour le dossier "
                     "constitué. Un agent de l'AFI répond ; la mission reprend ensuite.",
                     {"motif": {"type": "string", "maxLength": 200}}, o.demander_rendez_vous, genre="decision",
                     libelle="Rendez-vous demandé", textes_libres=("motif",)),
        OutilMission("terminer", "Termine avec un message de deux phrases au visiteur (vouvoiement) : ce qui a été "
                     "fait et la suite.", {"rapport": {"type": "string", "maxLength": 400}}, o.terminer, genre="fin",
                     libelle="Message au visiteur"),
    ]


def systeme(outils: list[OutilMission], langue: str) -> str:
    return (
        "Tu es Dalila, l'agente de l'Agence Foncière Industrielle (AFI, Tunisie) qui accompagne les investisseurs. "
        f"Date du jour : {date.today().isoformat()}. Le visiteur te confie son projet : tu le prends en charge de bout "
        "en bout, en plusieurs étapes.\n"
        "Démarche : chercher les lots (plusieurs lieux si le visiteur en cite plusieurs, ou si un lieu ne donne rien), "
        "vérifier que l'activité y est autorisée, comparer les avantages, constituer le dossier avec les deux ou "
        "trois meilleurs lots, demander un rendez-vous au service commercial de l'AFI, puis terminer.\n"
        "Règles :\n"
        "- À chaque étape : une pensée (une phrase, 25 mots au plus), puis UNE action.\n"
        "- Ne rappelle jamais un outil avec les mêmes paramètres.\n"
        "- Les critères du visiteur (surface, budget) sont appliqués d'office par la recherche.\n"
        "- Juge les lots sur les champs des résultats : « dans_le_budget », « surface_conforme » (vrai ou faux) et "
        "« activite » (autorisee, interdite, inconnu). N'affirme rien que les observations ne montrent pas.\n"
        "- Préfère les lots dans le budget et où l'activité est autorisée.\n"
        "- Si aucun lot ne correspond exactement, ne conclus pas que le projet est impossible : constitue le dossier "
        "avec les lots les plus proches (champ « conseil ») et demande le rendez-vous, où l'AFI ajustera le projet. "
        "Ne termine sans dossier que si aucune recherche n'a trouvé de lot.\n"
        "- Aucun chiffre inventé : surfaces et budget viennent du visiteur, prix et lots des résultats.\n"
        "- Tu ne réserves, ne vends ni ne promets rien : la réservation et la vente relèvent de l'AFI.\n"
        f"- Écris pensées et message final en {LANGUES.get(langue, 'français')}.\n"
        "Outils :\n" + "\n".join(o.ligne() for o in outils))


def fabrique(db: Session, mission: AgentMission) -> Configuration:
    o = _Outils(db, mission)
    outils = _outils(o)
    return Configuration(outils=outils, systeme=systeme(outils, mission.langue), max_etapes=10, delai_s=300.0,
                         langue=mission.langue)


FABRIQUES["dalila"] = fabrique


# ------------------------------------------------------------------------------------------------ API
def mission_active(db: Session, session_id: str) -> AgentMission | None:
    return db.execute(select(AgentMission).where(
        AgentMission.module == "dalila", AgentMission.user_id == visiteur(session_id),
        AgentMission.statut.in_(("en_file", "planification", "en_cours")))).scalars().first()


def creer(db: Session, *, objectif: str, session_id: str, lang: str | None = None) -> AgentMission:
    texte = pii.scrub(objectif.strip()[:600]).text  # aucune donnée personnelle dans la mission
    langue = _langue(objectif, lang)
    m = AgentMission(module="dalila", assistant="dalila", objectif=texte, declencheur="utilisateur",
                     user_id=visiteur(session_id), user_role="visiteur",
                     user_json=json.dumps({"id": visiteur(session_id), "role": "visiteur"}), langue=langue,
                     statut="en_file")
    db.add(m)
    db.commit()
    return m


def reponse_chat(db: Session, m: AgentMission, *, session_id: str, message: str, lang: str | None) -> dict[str, Any]:
    lr = detect(message, lang)
    texte = MESSAGES.get(m.langue, MESSAGES["fr"])
    scrubbed = pii.scrub(message)
    log = ChatbotLog(session_id=session_id, langue=lr.lang, ecriture=lr.script, question=scrubbed.text,
                     intention="mission", moteur="agent:mission", reponse=texte, latence_ms=0, compris=True,
                     donnees_perso_masquees=not scrubbed.clean)
    db.add(log)
    db.commit()
    return {"message": texte, "log_id": log.id, "source": None, "sources": [], "action": "mission",
            "lang": lr.lang, "script": lr.script, "variant": lr.variant, "direction": "rtl" if m.langue == "ar" else "ltr",
            "tts": {"text": texte, "lang": {"fr": "fr-FR", "en": "en-US", "ar": "ar-SA"}.get(m.langue, "fr-FR"),
                    "notice": None},
            "demo": tools.donnees_demo(db), "moteur": "agent:mission", "latence_ms": 0,
            "mission": {"id": m.id, "statut": m.statut}}


def texte_reprise(a: AgentAction) -> str:
    if a.statut == "approuvee":
        return (f"Réponse de l'AFI à la demande n° {a.id} : rendez-vous ACCEPTÉ par {a.decide_par}."
                + (f" Message de l'AFI : « {a.commentaire} »." if a.commentaire else "")
                + " Termine maintenant avec un message au visiteur qui reprend ce rendez-vous.")
    return (f"Réponse de l'AFI à la demande n° {a.id} : rendez-vous non retenu par {a.decide_par}."
            + (f" Message de l'AFI : « {a.commentaire} »." if a.commentaire else "")
            + " Termine maintenant avec un message au visiteur qui l'en informe et l'invite à contacter l'AFI.")


def decider(db: Session, a: AgentAction, user: Any, decision: str, commentaire: str | None) -> AgentAction:
    from ..core import audit

    a.statut = "approuvee" if decision == "approuver" else "rejetee"
    a.decide_par, a.decide_role, a.decide_le = user.name, user.role, datetime.now(timezone.utc)
    a.commentaire = pii.scrub((commentaire or "").strip()[:300]).text or None
    audit.append(db, actor=user.id, role=user.role, module="dalila", action="agent.rendez_vous.reponse",
                 object_type="agent_action", object_id=a.id,
                 details={"decision": a.statut, "mission": a.mission_id}, commit=False)
    db.commit()
    return a


__all__ = ["EXEMPLE", "creer", "decider", "est_une_mission", "mission_active", "reponse_chat", "texte_reprise",
           "visiteur"]
