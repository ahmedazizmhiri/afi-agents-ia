"""Assistants des marchés publics en mode agent.

Le modèle de langage découpe la demande (« où en est AO-2026-3, quelles pénalités pour 12 jours de retard et
quelle est la prochaine étape ? »), appelle un outil par volet puis rédige une courte synthèse. Chaque outil
interroge le moteur déterministe existant (`assistants.answer`) avec une question canonique construite à partir
d'arguments structurés : seuils, délais, pénalités, état des marchés et sources restent calculés par les règles,
dans la langue de l'utilisateur, avec les mêmes contrôles d'accès.

Restent hors de l'agent (traités par les règles avant lui) : les décisions réservées (refus), les demandes de
forme seule (« en tableau ») et les questions hors périmètre.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

from sqlalchemy.orm import Session

from ..core.agent_loop import AgentRun, Tool, run_agent
from ..core.rbac import User
from ..core.config import get_settings
from ..core.llm import LLMProvider, get_provider
from ..core.textnorm import normalize, numbers_in
from . import conversation as conv
from . import guard
from .assistants import _REF, _visible_markets, answer
from .i18n import detect

LANGUES = {"fr": "français", "en": "anglais", "ar": "arabe standard"}
CONSIGNE_LANGUE = {"fr": "Écris ta phrase en français.", "en": "Write your sentence in English, not in French.",
                   "ar": "اكتب جملتك باللغة العربية الفصحى."}
_REF_ARG = re.compile(r"^(AO|CS|AC|MC)-\d{4}-\d{1,4}$")

ETAPES_DELAI = {
    "reglement_definitif": "règlement définitif",
    "avis_commission_controle": "avis de la commission de contrôle",
    "examen_dossier": "examen du dossier (pièces complètes)",
    "convocation_commission": "convocation de la commission",
    "decompte_provisoire": "décompte provisoire",
    "constatation_livraison": "constatation de la livraison",
    "notification_motifs": "notification des motifs",
    "mandatement": "mandatement",
    "paiement": "paiement",
    "rapport_evaluation": "rapport d'évaluation",
}
TYPES_PROJET = {
    "fiche": "une fiche de synthèse", "courrier": "un courrier", "pv_ouverture": "le PV d'ouverture des plis",
    "rapport_evaluation": "le rapport d'évaluation", "avis_commission": "la transmission à la commission de contrôle",
    "avis_appel_offres": "l'avis d'appel d'offres",
}
TITRES = {
    "fr": {"etat_marche": "État du marché", "prochaines_etapes": "Prochaines étapes", "verifier_seuil": "Seuil et procédure",
           "preparer_besoin": "Préparation du besoin", "calculer_delai": "Délai", "penalites_retard": "Pénalités de retard",
           "plan_previsionnel": "Plan prévisionnel", "analyser_avancement": "Avancement",
           "recherche_juridique": "Textes applicables", "vue_direction": "Vue Direction générale",
           "alertes_suivi": "Alertes", "preparer_projet_document": "Projet de document", "question_libre": "Réponse"},
    "en": {"etat_marche": "Contract status", "prochaines_etapes": "Next steps", "verifier_seuil": "Threshold and procedure",
           "preparer_besoin": "Need preparation", "calculer_delai": "Deadline", "penalites_retard": "Late penalties",
           "plan_previsionnel": "Procurement plan", "analyser_avancement": "Progress",
           "recherche_juridique": "Applicable texts", "vue_direction": "Management view", "alertes_suivi": "Alerts",
           "preparer_projet_document": "Draft document", "question_libre": "Answer"},
    "ar": {"etat_marche": "وضعية الصفقة", "prochaines_etapes": "الخطوات القادمة", "verifier_seuil": "العتبة والإجراء",
           "preparer_besoin": "إعداد الحاجة", "calculer_delai": "الأجل", "penalites_retard": "غرامات التأخير",
           "plan_previsionnel": "المخطط التقديري", "analyser_avancement": "التقدم", "recherche_juridique": "النصوص المنطبقة",
           "vue_direction": "الإدارة العامة", "alertes_suivi": "التنبيهات", "preparer_projet_document": "مشروع وثيقة",
           "question_libre": "الإجابة"},
}


def _ref(value: Any) -> str | None:
    text = str(value or "").strip().upper()
    if _REF_ARG.match(text):
        return text
    m = _REF.search(normalize(text))
    return m.group(1).upper() if m else None


def _montant(value: Any) -> str | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return f"{value:.3f}".rstrip("0").rstrip(".")
    m = re.search(r"\d[\d\s.,]*", str(value or ""))
    return m.group(0).strip(" .,").replace(" ", "") if m else None


def _date(value: Any) -> str | None:
    text = str(value or "").strip()
    m = re.search(r"(\d{4})-(\d{2})-(\d{2})", text)
    if m:
        return f"{m.group(3)}/{m.group(2)}/{m.group(1)}"
    m = re.search(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b", text)
    return f"{int(m.group(1)):02d}/{int(m.group(2)):02d}/{m.group(3)}" if m else None


class _Session:
    """État partagé par les outils d'un même tour : contexte de conversation, réponses obtenues."""

    def __init__(self, db: Session, user: User, assistant: str, lang: str | None, marche_ref: str | None,
                 today: date | None, contexte: dict | None) -> None:
        self.db, self.user, self.assistant, self.lang = db, user, assistant, lang
        self.marche_ref, self.today, self.contexte = marche_ref, today, dict(contexte or {})
        self.parts: list[tuple[str, dict[str, Any]]] = []
        self.cite = ""  # ce que l'utilisateur a écrit (question et précédentes) : ancrage des arguments
        self.ecartes: list[str] = []  # arguments du modèle écartés (non cités), signalés dans la trace

    def nombre_cite(self, value: Any) -> Any:
        """Un nombre donné par le modèle n'est retenu que s'il figure dans les propos de l'utilisateur."""
        if value is None or isinstance(value, bool):
            return None
        try:
            n = float(str(value).replace(" ", "").replace(",", "."))
        except ValueError:
            return None
        if round(n, 4) in {round(x, 4) for x in numbers_in(self.cite)}:
            return value
        self.ecartes.append(f"{value} (non cité)")
        return None

    def ref_citee(self, value: Any) -> str | None:
        """Référence de marché citée par l'utilisateur, sélectionnée à l'écran ou en cours dans la conversation."""
        ref = _ref(value)
        connues = {self.marche_ref, self.contexte.get("marche_ref")} | {
            m.group(1).upper() for m in _REF.finditer(normalize(self.cite))}
        if ref and ref in connues:
            return ref
        if ref:
            self.ecartes.append(f"{ref} (non cité)")
        return self.marche_ref or self.contexte.get("marche_ref")

    def ask(self, tool: str, question: str, *, assistant: str | None = None, marche_ref: str | None = None) -> dict:
        res = answer(self.db, self.user, assistant=assistant or self.assistant, message=question, lang=self.lang,
                     marche_ref=marche_ref or self.marche_ref, today=self.today, contexte=self.contexte)
        self.parts.append((tool, res))
        if res.get("contexte"):
            self.contexte = res["contexte"]
        message = res.get("message", "")
        decision = res.get("decision")
        if decision:
            message = message.replace(decision, "").strip()
        out = {"resume": f"{res.get('intention')}", "intention": res.get("intention"),
               "reponse": message[:1800], "donnees": _donnees(res.get("donnees"))}
        if self.ecartes:
            out["arguments_ecartes"] = list(self.ecartes)
            out["resume"] += " — écarté : " + ", ".join(self.ecartes)
            self.ecartes.clear()
        return out


def _donnees(d: Any) -> Any:
    """Données structurées allégées (sans les longues listes) pour le modèle."""
    if isinstance(d, dict):
        return {k: _donnees(v) for k, v in list(d.items())[:20] if k not in {"texte", "contenu"}}
    if isinstance(d, list):
        return [_donnees(x) for x in d[:8]]
    return d


def build_tools(s: _Session) -> list[Tool]:
    def etat_marche(a):
        ref = s.ref_citee(a.get("reference"))
        if not ref:
            return {"erreur": "référence du marché non citée par l'utilisateur : demande-la"}
        return s.ask("etat_marche", f"Où en est le marché {ref} ?", marche_ref=ref)

    def prochaines_etapes(a):
        ref = s.ref_citee(a.get("reference"))
        q = f"Quelles sont les prochaines étapes du marché {ref} ?" if ref else "Quelles sont les prochaines étapes ?"
        return s.ask("prochaines_etapes", q, marche_ref=ref)

    def verifier_seuil(a):
        montant = _montant(s.nombre_cite(a.get("montant_dt")))
        if not montant:
            return {"erreur": "montant non cité par l'utilisateur : demande-le"}
        objet = str(a.get("objet") or "").strip()[:80]
        taxe = "TTC" if a.get("montant_ttc", True) else "HT"
        return s.ask("verifier_seuil", f"Seuil : montant {montant} DT {taxe}" + (f" pour {objet}" if objet else "")
                     + " — quelle procédure ?", assistant="passation")

    def preparer_besoin(a):
        besoin = str(a.get("description") or "").strip()[:200]
        if not besoin:
            return {"erreur": "description du besoin manquante"}
        verbe = "" if conv.PREPARATION.search(normalize(besoin)) else "acquérir "
        return s.ask("preparer_besoin", f"Je veux {verbe}{besoin}", assistant="passation")

    def calculer_delai(a):
        etape = ETAPES_DELAI.get(str(a.get("etape") or ""))
        jour = _date(a.get("date_depart"))
        if not etape:
            return {"erreur": "étape inconnue", "etapes": list(ETAPES_DELAI)}
        q = f"Délai de {etape}" + (f" à partir du {jour}" if jour else "") + " ?"
        return s.ask("calculer_delai", q, assistant="suivi" if s.assistant == "dg" else None)

    def penalites(a):
        ref = s.ref_citee(a.get("reference")) if a.get("reference") else None
        jours = _montant(s.nombre_cite(a.get("jours_retard")))
        montant = _montant(s.nombre_cite(a.get("montant_marche_dt")))
        taux = _montant(s.nombre_cite(a.get("taux_par_jour_1_sur")))
        if ref and jours:
            # Marché désigné et retard hypothétique : montant et taux viennent du marché (périmètre de l'utilisateur)
            m = next((m for m in _visible_markets(s.db, s.user) if m.reference == ref), None)
            if m is None:
                return {"erreur": f"marché {ref} hors du périmètre de l'utilisateur"}
            montant = montant or _montant(m.montant_final_ht or m.montant_attribue_ht)
            taux = taux or (_montant(m.penalite_denominateur_jour) if m.penalite_denominateur_jour else None)
        parts = ["Pénalités de retard"]
        if montant:
            parts.append(f"montant {montant} DT HT")
        if jours:
            parts.append(f"{jours} jours de retard")
        if taux:
            parts.append(f"taux 1/{taux}")
        # Sans retard hypothétique, la question porte sur la règle ou sur l'état du marché (pénalités en cours)
        if ref and not jours:
            return s.ask("penalites_retard", f"Où en est le marché {ref} ? Pénalités en cours ?", marche_ref=ref)
        return s.ask("penalites_retard", ", ".join(parts) + " ?")

    def plan(_a):
        return s.ask("plan_previsionnel", "Où en est le plan prévisionnel de passation ? Quels glissements ?")

    def avancement(a):
        ref = s.ref_citee(a.get("reference"))
        realise = _montant(s.nombre_cite(a.get("realise_pct")))
        ecoule = _montant(s.nombre_cite(a.get("delai_ecoule_pct")))
        if not (realise and ecoule):
            return {"erreur": "il faut le pourcentage réalisé et le pourcentage du délai écoulé"}
        q = (f"Le marché {ref} est réalisé à {realise} % alors que {ecoule} % du délai est écoulé : analyse l'avancement"
             if ref else f"Réalisé à {realise} % avec {ecoule} % du délai écoulé : analyse l'avancement")
        return s.ask("analyser_avancement", q, marche_ref=ref)

    def juridique(a):
        sujet = str(a.get("sujet") or "").strip()[:200]
        return s.ask("recherche_juridique", f"Quel texte juridique s'applique : {sujet} ?")

    def vue_dg(_a):
        if not s.user.can("marches.dg.read"):
            return {"erreur": "habilitation Direction générale manquante"}
        return s.ask("vue_direction", "Quels marchés sont en retard ou à risque, et quels arbitrages sont attendus ?",
                     assistant="dg")

    def alertes(_a):
        return s.ask("alertes_suivi", "Quelles sont les alertes sur les marchés de mon périmètre ?", assistant="suivi")

    def projet(a):
        ref = s.ref_citee(a.get("reference"))
        typ = TYPES_PROJET.get(str(a.get("type") or "fiche"), TYPES_PROJET["fiche"])
        if not ref:
            return {"erreur": "référence du marché manquante"}
        return s.ask("preparer_projet_document", f"Prépare {typ} pour le marché {ref}", marche_ref=ref)

    def libre(a):
        question = str(a.get("question") or "").strip()[:400]
        if not question:
            return {"erreur": "question vide"}
        if guard.check(question).interdit:
            return {"erreur": "décision réservée : l'assistant ne la prend pas"}
        return s.ask("question_libre", question)

    ref_p = {"type": "string", "description": "Référence du marché, ex. AO-2026-3"}
    tools = [
        Tool("etat_marche", "État d'un marché : étape, échéances, retards, alertes, pièces manquantes.",
             {"type": "object", "properties": {"reference": ref_p}}, etat_marche, "État du marché"),
        Tool("prochaines_etapes", "Prochaines étapes d'un marché ou du besoin en préparation.",
             {"type": "object", "properties": {"reference": ref_p}}, prochaines_etapes, "Prochaines étapes"),
        Tool("verifier_seuil", "Vérifie le seuil réglementaire et la procédure applicable (simplifiée ou appel d'offres) "
             "pour un montant.",
             {"type": "object", "properties": {"montant_dt": {"type": "number"}, "montant_ttc": {"type": "boolean"},
                                               "objet": {"type": "string"}}, "required": ["montant_dt"]},
             verifier_seuil, "Seuils"),
        Tool("preparer_besoin", "Prépare un marché à partir d'un besoin décrit (objet, quantité, montant estimé).",
             {"type": "object", "properties": {"description": {"type": "string", "description":
                 "Le besoin tel que décrit, ex. « 50 ordinateurs portables pour 120 000 DT TTC »"}},
              "required": ["description"]}, preparer_besoin, "Préparation du besoin"),
        Tool("calculer_delai", "Calcule une échéance réglementaire (jours ouvrables et fériés tunisiens) à partir d'une date.",
             {"type": "object", "properties": {"etape": {"type": "string", "enum": list(ETAPES_DELAI)},
                                               "date_depart": {"type": "string", "description": "AAAA-MM-JJ"}},
              "required": ["etape"]}, calculer_delai, "Calcul de délai"),
        Tool("penalites_retard", "Pénalités de retard selon la note de l'AFI, avec estimation si le montant et le nombre "
             "de jours sont connus.",
             {"type": "object", "properties": {"reference": ref_p, "montant_marche_dt": {"type": "number"},
                                               "jours_retard": {"type": "number"},
                                               "taux_par_jour_1_sur": {"type": "number", "description": "ex. 1000 pour 1/1000"}}},
             penalites, "Pénalités"),
        Tool("plan_previsionnel", "Avancement du plan prévisionnel de passation de l'année et glissements.",
             {"type": "object", "properties": {}}, plan, "Plan prévisionnel"),
        Tool("analyser_avancement", "Analyse l'écart entre l'avancement réalisé et le délai écoulé d'un marché.",
             {"type": "object", "properties": {"reference": ref_p, "realise_pct": {"type": "number"},
                                               "delai_ecoule_pct": {"type": "number"}},
              "required": ["realise_pct", "delai_ecoule_pct"]}, avancement, "Analyse d'avancement"),
        Tool("recherche_juridique", "Cherche les textes et articles applicables (décret, CCAG, notes) sur un sujet.",
             {"type": "object", "properties": {"sujet": {"type": "string"}}, "required": ["sujet"]},
             juridique, "Recherche juridique"),
        Tool("alertes_suivi", "Alertes et échéances des marchés du périmètre de l'utilisateur.",
             {"type": "object", "properties": {}}, alertes, "Alertes de suivi"),
        Tool("preparer_projet_document", "Prépare un projet de document (brouillon soumis à validation humaine) pour un "
             "marché. Seulement si l'utilisateur demande explicitement de préparer ou rédiger un document.",
             {"type": "object", "properties": {"reference": ref_p, "type": {"type": "string", "enum": list(TYPES_PROJET)}},
              "required": ["reference"]}, projet, "Projet de document"),
        Tool("question_libre", "Pose au moteur de règles une question précise sur les marchés publics de l'AFI quand "
             "aucun autre outil ne convient.",
             {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
             libre, "Question au moteur de règles"),
    ]
    if s.user.can("marches.dg.read"):
        tools.insert(9, Tool("vue_direction", "Vue Direction générale : marchés en retard ou à risque, arbitrages attendus.",
                             {"type": "object", "properties": {}}, vue_dg, "Vue Direction générale"))
    return tools


def _system(assistant: str, langue: str | None, today: date, code_langue: str = "fr") -> str:
    role = {"passation": "l'assistant Passation (préparation des marchés, seuils, procédures)",
            "suivi": "l'assistant Suivi (exécution des marchés, délais, pénalités, alertes)",
            "dg": "l'assistant de la Direction générale (vue d'ensemble, risques, arbitrages à préparer)"}[assistant]
    fin = (f"Après les outils, écris en {langue} UNE seule phrase courte (30 mots au plus) qui dit ce que tu as "
           "vérifié et le point d'attention principal, tel que les outils le disent, sans interpréter ni conclure "
           "à la place des organes habilités. Les réponses des outils s'affichent sous ta phrase. N'écris aucun "
           "nombre, date ou référence absent des résultats des outils. "
           + CONSIGNE_LANGUE.get(code_langue, "")
           if langue else "Après les outils, réponds seulement « OK ».")
    return (
        f"Tu es {role} du service des marchés publics de l'Agence Foncière Industrielle (AFI, Tunisie). "
        f"Date du jour : {today.isoformat()}.\n"
        "Règles :\n"
        "- Tu prépares, vérifies, calcules et traces ; tu ne décides jamais (attribution, signature, validation, "
        "paiement restent aux organes habilités).\n"
        "- Tu t'appuies uniquement sur les outils : aucun seuil, délai, montant, article ou date inventé.\n"
        "- Repère les volets de la demande et appelle un outil par volet DEMANDÉ, avec des arguments précis tirés "
        "de la question et de la conversation (référence de marché, montant, date, pourcentages). N'appelle pas "
        "d'outil pour un volet non demandé et n'invente aucun argument.\n"
        f"- {fin}\n")


def agent_actif(provider: LLMProvider) -> bool:
    return bool(get_settings().llm_agent and provider.supports_tools and provider.available())


def doit_rester_aux_regles(message: str, contexte: dict | None) -> bool:
    """Décisions réservées, demandes de forme seule et hors périmètre : réponse des règles, sans agent."""
    norm = normalize(message)
    explicit = bool(_REF.search(norm))
    return (guard.check(message).interdit or conv.relance_pure(norm, explicit)
            or conv.hors_perimetre(message, norm, explicit) or len(norm.split()) <= 2)


def repondre(db: Session, user: User, *, assistant: str, message: str, lang: str | None, marche_ref: str | None,
             today: date | None, contexte: dict | None, provider: LLMProvider | None = None,
             history: list[dict] | None = None) -> dict[str, Any] | None:
    """Réponse de l'agent, ou None (l'appelant répond alors avec les règles seules)."""
    provider = provider or get_provider()
    if not agent_actif(provider) or doit_rester_aux_regles(message, contexte):
        return None
    language, _script = detect(message, lang)
    session = _Session(db, user, assistant, lang or language, marche_ref, today, contexte)
    question = message.strip()
    session.cite = " ; ".join([*(h.get("content", "") for h in history or [] if h.get("role") == "user"),
                               (contexte or {}).get("derniere_question") or "", question])
    if (contexte or {}).get("marche_ref"):
        question += f"\n(Marché en cours dans la conversation : {contexte['marche_ref']})"
    if marche_ref:
        question += f"\n(Marché sélectionné à l'écran : {marche_ref})"
    run: AgentRun = run_agent(
        provider, system=_system(assistant, LANGUES.get(language), today or date.today(), language),
        messages=[*(history or []), {"role": "user", "content": question}], tools=build_tools(session),
        max_steps=3, deadline_s=max(get_settings().llm_timeout_s, 30.0), question=question,
        langue_ok=lambda texte: detect(texte, None)[0] == language)
    if not (run.ok and session.parts):
        return {"_trace": run.trace()} if run.etapes or run.erreur else None
    return _fusion(session, run, language)


def _fusion(session: _Session, run: AgentRun, language: str) -> dict[str, Any]:
    parts = session.parts
    base = dict(parts[-1][1])
    titres = TITRES.get(language, TITRES["fr"])
    decision = base.get("decision") or ""
    blocs = []
    for tool, res in parts:
        msg = (res.get("message") or "").replace(decision, "").strip()
        blocs.append(f"▸ {titres.get(tool, tool)}\n{msg}" if len(parts) > 1 else msg)
    synthese = run.synthese if LANGUES.get(language) else None
    message = "\n\n".join(([synthese] if synthese else []) + blocs + ([decision] if decision else []))
    sources, vus = [], set()
    for _tool, res in parts:
        for src in res.get("sources") or []:
            key = repr(sorted(src.items())) if isinstance(src, dict) else repr(src)
            if key not in vus:
                vus.add(key)
                sources.append(src)
    base.update(
        message=message,
        sources=sources,
        avertissements=list(dict.fromkeys(w for _t, r in parts for w in r.get("avertissements") or [])),
        intention="agent:" + "+".join(dict.fromkeys(str(r.get("intention")) for _t, r in parts)),
        refus=any(r.get("refus") for _t, r in parts),
        tableau=next((r["tableau"] for _t, r in parts if r.get("tableau")), None),
        format=next((r["format"] for _t, r in parts if r.get("format")), None),
        donnees={"parties": [{"outil": t, "intention": r.get("intention"), "donnees": r.get("donnees")}
                             for t, r in parts]},
        contexte=session.contexte,
        agent=run.trace(),
    )
    # Un projet de document créé par un outil reste signalé à l'interface (rafraîchissement du marché)
    projet = next((r["donnees"]["projet"] for _t, r in parts if isinstance(r.get("donnees"), dict)
                   and r["donnees"].get("projet")), None)
    if projet:
        base["donnees"]["projet"] = projet
    return base
