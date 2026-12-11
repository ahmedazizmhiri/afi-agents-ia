"""Missions d'agent autonome : planifier, agir, observer, attendre une décision humaine, reprendre.

Une mission part d'un objectif (« traite le retard du marché AO-2026-01 »). Le modèle de langage :
1. écrit un plan (analyse + étapes) ;
2. boucle : une pensée courte puis UNE action (outil de lecture, outil d'action ou demande de décision),
   observe le résultat, choisit l'action suivante, jusqu'à `terminer` ;
3. s'arrête en « attente de validation » si une décision réservée a été soumise à un humain, puis reprend
   quand l'organe habilité a tranché (approuvée ou rejetée), pour exécuter ce qui en découle.

Garanties (identiques à celles des assistants) :
- chaque étape est contrainte par un schéma JSON (pensée bornée, outil connu, paramètres typés) ;
- les outils sont les moteurs déterministes : ils seuls produisent montants, dates et délais ;
- un texte libre écrit par le modèle dans une action (titre, message, justification, rapport) ne doit contenir
  aucun nombre absent des observations : sinon l'action est refusée et le modèle corrige ;
- un outil déjà appelé avec les mêmes paramètres n'est pas réexécuté ; nombre d'étapes et durée bornés ;
- une décision réservée n'est jamais exécutée par l'agent : elle devient une demande soumise à l'humain ;
- tout est enregistré (étapes, actions, décisions) et chaque action passe par le journal d'audit.
"""
from __future__ import annotations

import json
import logging
import queue
import re
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Any, Callable

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text, select
from sqlalchemy.orm import Mapped, Session, mapped_column

from .db import Base
from .llm import LLMProvider, get_provider
from .textnorm import _NUM, numbers_in, parse_number

log = logging.getLogger("afi.mission")

STATUTS_ACTIFS = ("en_file", "planification", "en_cours")
STATUTS = (*STATUTS_ACTIFS, "en_attente_validation", "terminee", "arretee", "echec", "interrompue")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _utc(d: datetime) -> datetime:
    """SQLite rend des dates sans fuseau : elles sont en UTC."""
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


# ------------------------------------------------------------------------------------------------- modèles
class AgentMission(Base):
    __tablename__ = "agent_missions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    module: Mapped[str] = mapped_column(String(20))  # marches | dalila
    assistant: Mapped[str] = mapped_column(String(20))
    objectif: Mapped[str] = mapped_column(Text)
    declencheur: Mapped[str] = mapped_column(String(20), default="utilisateur")  # utilisateur | veille
    user_id: Mapped[str] = mapped_column(String(80))
    user_role: Mapped[str] = mapped_column(String(60))
    user_json: Mapped[str] = mapped_column(Text, default="{}")
    langue: Mapped[str] = mapped_column(String(8), default="fr")
    marche_ref: Mapped[str | None] = mapped_column(String(40), nullable=True)
    date_reference: Mapped[date | None] = mapped_column(Date, nullable=True)
    statut: Mapped[str] = mapped_column(String(30), default="en_file")
    analyse: Mapped[str | None] = mapped_column(Text, nullable=True)
    plan_json: Mapped[str] = mapped_column(Text, default="[]")
    messages_json: Mapped[str] = mapped_column(Text, default="[]")
    rapport: Mapped[str | None] = mapped_column(Text, nullable=True)
    modele: Mapped[str | None] = mapped_column(String(80), nullable=True)
    erreur: Mapped[str | None] = mapped_column(Text, nullable=True)
    etapes_utilisees: Mapped[int] = mapped_column(Integer, default=0)
    arret_demande: Mapped[bool] = mapped_column(Boolean, default=False)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    maj_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    termine_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class AgentEtape(Base):
    __tablename__ = "agent_mission_etapes"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mission_id: Mapped[int] = mapped_column(ForeignKey("agent_missions.id"), index=True)
    n: Mapped[int] = mapped_column(Integer)
    # plan | pensee | observation | action | decision_humaine | rapport | erreur
    type: Mapped[str] = mapped_column(String(20))
    outil: Mapped[str | None] = mapped_column(String(60), nullable=True)
    libelle: Mapped[str | None] = mapped_column(String(120), nullable=True)
    parametres_json: Mapped[str] = mapped_column(Text, default="{}")
    contenu: Mapped[str] = mapped_column(Text, default="")
    ok: Mapped[bool] = mapped_column(Boolean, default=True)
    duree_ms: Mapped[int] = mapped_column(Integer, default=0)
    le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


class AgentAction(Base):
    """Ce que l'agent a fait : tâche, alerte, courrier, document, demande de décision (en attente d'un humain)."""

    __tablename__ = "agent_actions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    mission_id: Mapped[int | None] = mapped_column(ForeignKey("agent_missions.id"), nullable=True, index=True)
    module: Mapped[str] = mapped_column(String(20))
    type: Mapped[str] = mapped_column(String(20))  # tache | alerte | courrier | document | decision
    sous_type: Mapped[str | None] = mapped_column(String(40), nullable=True)  # modèle de courrier, type de décision
    marche_ref: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    titre: Mapped[str] = mapped_column(String(300))
    contenu: Mapped[str] = mapped_column(Text, default="")
    destinataire: Mapped[str | None] = mapped_column(String(60), nullable=True)  # rôle
    echeance: Mapped[date | None] = mapped_column(Date, nullable=True)
    priorite: Mapped[str] = mapped_column(String(20), default="normale")
    # tache : a_faire | faite ; alerte : non_lue | lue ; courrier/document : projet ;
    # decision : en_attente | approuvee | rejetee
    statut: Mapped[str] = mapped_column(String(30))
    projet_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    donnees_json: Mapped[str] = mapped_column(Text, default="{}")
    cree_par: Mapped[str] = mapped_column(String(80))
    decide_par: Mapped[str | None] = mapped_column(String(80), nullable=True)
    decide_role: Mapped[str | None] = mapped_column(String(60), nullable=True)
    decide_le: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    commentaire: Mapped[str | None] = mapped_column(Text, nullable=True)
    cree_le: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)


# -------------------------------------------------------------------------------------------------- outils
@dataclass
class OutilMission:
    nom: str
    description: str
    proprietes: dict[str, Any]
    executer: Callable[[dict[str, Any]], dict[str, Any]]
    genre: str = "lecture"  # lecture | action | decision | fin
    libelle: str = ""
    requis: list[str] | None = None  # par défaut : toutes les propriétés
    textes_libres: tuple[str, ...] = ()  # paramètres rédigés par le modèle : contrôle des nombres

    def ligne(self) -> str:
        params = ", ".join(self.proprietes)
        return f"- {self.nom}({params}) [{self.genre}] : {self.description}"


@dataclass
class Configuration:
    """Ce qu'un module fournit pour exécuter une mission : outils, consigne système, bornes."""

    outils: list[OutilMission]
    systeme: str
    max_etapes: int = 12
    delai_s: float = 360.0
    langue: str = "fr"


# Registre des modules : module -> fabrique(db, mission, user) -> Configuration
FABRIQUES: dict[str, Callable[[Session, AgentMission], Configuration]] = {}


def schema_plan() -> dict[str, Any]:
    # Ollama ordonne les propriétés par ordre alphabétique : « analyse » vient avant « plan ».
    return {"type": "object", "properties": {
        "analyse": {"type": "string", "maxLength": 220},
        "plan": {"type": "array", "items": {"type": "string", "maxLength": 110}, "minItems": 1, "maxItems": 6}},
        "required": ["analyse", "plan"]}


def schema_etape(outils: list[OutilMission]) -> dict[str, Any]:
    # « pensee » précède « prochaine_action » (ordre alphabétique), et « outil » précède « parametres » :
    # le modèle raisonne d'abord, choisit l'outil ensuite, puis ses paramètres.
    variantes = []
    for o in outils:
        requis = o.requis if o.requis is not None else list(o.proprietes)
        variantes.append({"type": "object", "properties": {
            "outil": {"const": o.nom},
            "parametres": {"type": "object", "properties": o.proprietes, "required": requis}},
            "required": ["outil", "parametres"]})
    return {"type": "object", "properties": {
        "pensee": {"type": "string", "maxLength": 220},
        "prochaine_action": {"anyOf": variantes}},
        "required": ["pensee", "prochaine_action"]}


# ---------------------------------------------------------------------------------------- contrôle des nombres
def _connu(x: float, connus: list[float]) -> bool:
    return any(abs(x - n) < 0.006 or (abs(n) >= 100 and abs(x - n) <= abs(n) * 0.0005 + 0.5) for n in connus)


def nombres_non_verifies(texte: str, corpus: list[str]) -> list[float]:
    """Nombres d'un texte rédigé par le modèle absents des observations (tolérance d'arrondi sur les montants)."""
    connus = [n for t in corpus for n in numbers_in(t)]
    return sorted({x for x in numbers_in(texte or "") if not _connu(x, connus)})


def masquer_non_verifies(texte: str, corpus: list[str]) -> tuple[str, int]:
    """Pensée ou plan : un nombre absent des observations est remplacé par « [?] » (jamais affiché comme un fait)."""
    connus = [n for t in corpus for n in numbers_in(t)]
    masques = 0
    texte = texte or ""
    # Identifiants (AO-2026-01, CS-2027-10…) : jamais masqués, ce ne sont pas des quantités
    proteges = [m.span() for m in _IDENTIFIANT.finditer(texte)]

    def remplacer(m: "re.Match[str]") -> str:
        nonlocal masques
        if any(a <= m.start() < b for a, b in proteges):
            return m.group(0)
        value = parse_number(m.group(0))
        if value is None or _connu(value, connus):
            return m.group(0)
        masques += 1
        return "[?]"

    return _NUM.sub(remplacer, texte), masques


_IDENTIFIANT = re.compile(r"\b[A-Za-z]{2,}-\d[\d-]*")


def _compact(value: Any, limit: int = 2200) -> str:
    text = json.dumps(value, ensure_ascii=False, default=str, separators=(",", ":"))
    return text if len(text) <= limit else text[:limit] + "…(tronqué)"


def _json(text: str | None) -> dict[str, Any] | None:
    if not text:
        return None
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            data = json.loads(text[start:end + 1])
        except json.JSONDecodeError:
            return None
    return data if isinstance(data, dict) else None


# ----------------------------------------------------------------------------------------------- exécution
class _Execution:
    def __init__(self, db: Session, mission: AgentMission, provider: LLMProvider, conf: Configuration) -> None:
        self.db, self.m, self.provider, self.conf = db, mission, provider, conf
        self.outils = {o.nom: o for o in conf.outils}
        self.messages: list[dict[str, Any]] = json.loads(mission.messages_json or "[]")
        self.corpus: list[str] = [mission.objectif]
        for msg in self.messages:
            if msg.get("role") == "user":
                self.corpus.append(msg.get("content") or "")
        self.vus: dict[str, str] = {}
        # Mémoire anti-doublon depuis la dernière décision humaine : après une décision, la situation a changé
        # (un courrier peut être mis à jour) ; les doublons d'actions restent bloqués par les outils eux-mêmes.
        depuis = self.db.execute(select(AgentEtape.n).where(AgentEtape.mission_id == mission.id,
                                                            AgentEtape.type == "decision_humaine")
                                 .order_by(AgentEtape.n.desc()).limit(1)).scalar_one_or_none() or 0
        for e in self.db.execute(select(AgentEtape).where(AgentEtape.mission_id == mission.id, AgentEtape.n > depuis,
                                                          AgentEtape.type.in_(("action", "observation")))).scalars():
            params = json.loads(e.parametres_json or "{}")
            self.vus[(e.outil or "") + json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)] = e.contenu[:300]
        self.n = self.db.execute(select(AgentEtape.n).where(AgentEtape.mission_id == mission.id)
                                 .order_by(AgentEtape.n.desc()).limit(1)).scalar_one_or_none() or 0
        self.debut = time.monotonic()

    # -- persistance
    def etape(self, type_: str, contenu: str, *, outil: str | None = None, libelle: str | None = None,
              parametres: dict | None = None, ok: bool = True, ms: int = 0) -> None:
        self.n += 1
        self.db.add(AgentEtape(mission_id=self.m.id, n=self.n, type=type_, outil=outil, libelle=libelle,
                               parametres_json=json.dumps(parametres or {}, ensure_ascii=False, default=str),
                               contenu=contenu, ok=ok, duree_ms=ms))
        self.m.maj_le = _now()
        self.m.messages_json = json.dumps(self.messages, ensure_ascii=False, default=str)
        self.db.commit()

    def statut(self, statut: str, *, erreur: str | None = None) -> None:
        self.m.statut = statut
        if erreur:
            self.m.erreur = erreur
        if statut not in STATUTS_ACTIFS and statut != "en_attente_validation":
            self.m.termine_le = _now()
        self.m.maj_le = _now()
        self.m.messages_json = json.dumps(self.messages, ensure_ascii=False, default=str)
        self.db.commit()

    def arret_demande(self) -> bool:
        self.db.refresh(self.m)
        return bool(self.m.arret_demande)

    def reste(self) -> float:
        return self.conf.delai_s - (time.monotonic() - self.debut)

    # -- modèle
    def appel(self, schema: dict[str, Any], max_tokens: int) -> tuple[dict[str, Any] | None, int]:
        t0 = time.monotonic()
        turn = self.provider.chat(self.messages, None, max_tokens=max_tokens, json_schema=schema,
                                  timeout=max(20.0, min(90.0, self.reste())))
        ms = int((time.monotonic() - t0) * 1000)
        return (_json(turn.content) if turn else None), ms

    # -- phases
    def planifier(self) -> bool:
        self.statut("planification")
        data, ms = self.appel(schema_plan(), 350)
        if not data or not isinstance(data.get("plan"), list):
            data, ms2 = self.appel(schema_plan(), 350)
            ms += ms2
        if not data or not isinstance(data.get("plan"), list):
            self.etape("erreur", "Le modèle n'a pas produit de plan lisible.", ok=False, ms=ms)
            return False
        plan = [masquer_non_verifies(re.sub(r"^\s*(?:\d+|[a-z])\s*[.):-]\s*", "", str(p)).strip(), self.corpus)[0]
                for p in data["plan"] if str(p).strip()][:6]
        analyse = masquer_non_verifies(str(data.get("analyse") or "").strip(), self.corpus)[0]
        self.m.analyse, self.m.plan_json = analyse, json.dumps(plan, ensure_ascii=False)
        self.messages.append({"role": "assistant", "content": json.dumps(data, ensure_ascii=False)})
        self.messages.append({"role": "user", "content": "Exécute le plan, une action à la fois. Réponds au format "
                                                         "{pensee, prochaine_action:{outil, parametres}}."})
        self.etape("plan", analyse, parametres={"plan": plan}, ms=ms)
        self.statut("en_cours")
        return True

    def boucle(self, budget: int) -> None:
        schema = schema_etape(self.conf.outils)
        doublons = 0
        for _ in range(budget):
            if self.arret_demande():
                self.etape("erreur", "Mission arrêtée à la demande de l'utilisateur.", ok=False)
                self.statut("arretee")
                return
            if self.reste() < 8:
                break
            data, ms = self.appel(schema, 320)
            if data is None:
                self.messages.append({"role": "user", "content": "Réponse illisible. Réponds uniquement au format "
                                                                 "JSON {pensee, prochaine_action:{outil, parametres}}."})
                data, ms2 = self.appel(schema, 320)
                ms += ms2
                self.messages.pop()
            action = (data or {}).get("prochaine_action")
            if not isinstance(action, dict) or action.get("outil") not in self.outils:
                self.etape("erreur", "Le modèle n'a pas produit d'action valide.", ok=False, ms=ms)
                break
            pensee, _masques = masquer_non_verifies(str(data.get("pensee") or "").strip(), self.corpus)
            nom = action["outil"]
            params = action.get("parametres") if isinstance(action.get("parametres"), dict) else {}
            outil = self.outils[nom]
            self.messages.append({"role": "assistant", "content": json.dumps(data, ensure_ascii=False)})
            self.etape("pensee", pensee, outil=nom, libelle=outil.libelle or nom, parametres=params, ms=ms)
            self.m.etapes_utilisees += 1

            if outil.genre == "fin":
                self.terminer(str(params.get("rapport") or ""))
                return

            cle = nom + json.dumps(params, sort_keys=True, ensure_ascii=False, default=str)
            if cle in self.vus and outil.genre != "fin":
                doublons += 1
                obs: dict[str, Any] = {"deja_fait": True, "resultat_precedent": self.vus[cle][:300],
                                       "consigne": "Ne refais pas cette action : passe à l'étape suivante du plan "
                                                   "ou appelle terminer."}
                self.observer(nom, outil, params, obs, ok=False, ms=0)
                if doublons >= 2:
                    break
                continue
            doublons = 0
            inconnus = [n for k in outil.textes_libres for n in nombres_non_verifies(str(params.get(k) or ""),
                                                                                       self.corpus)]
            if inconnus:
                obs = {"erreur": "nombre non vérifié : " + ", ".join(f"{n:g}" for n in inconnus[:3]),
                       "consigne": "Reprends uniquement les chiffres exacts des observations, ou n'en mets pas."}
                self.observer(nom, outil, params, obs, ok=False, ms=0)
                continue
            t0 = time.monotonic()
            try:
                obs = outil.executer(params)
                ok = "erreur" not in obs
            except Exception as exc:  # un outil en échec ne casse pas la mission
                log.exception("Outil %s en échec", nom)
                self.db.rollback()
                obs, ok = {"erreur": f"échec de l'outil : {exc.__class__.__name__}"}, False
            self.vus[cle] = _compact(obs, 300)
            self.observer(nom, outil, params, obs, ok=ok, ms=int((time.monotonic() - t0) * 1000))
        self.conclure_force()

    def observer(self, nom: str, outil: OutilMission, params: dict, obs: dict[str, Any], *, ok: bool, ms: int) -> None:
        texte = _compact(obs)
        self.corpus.append(texte)
        self.messages.append({"role": "user", "content": f"Observation ({nom}) : {texte}"})
        type_ = "action" if outil.genre in ("action", "decision") and ok else "observation"
        self.etape(type_, texte, outil=nom, libelle=outil.libelle or nom, parametres=params, ok=ok, ms=ms)

    def conclure_force(self) -> None:
        """Budget d'étapes ou de temps épuisé : rapport déterministe (aucun texte du modèle non contrôlé)."""
        self.terminer("", force=True)

    def terminer(self, rapport: str, *, force: bool = False) -> None:
        inconnus = nombres_non_verifies(rapport, self.corpus) if rapport else []
        bilan = bilan_actions(self.db, self.m.id)
        if not rapport or inconnus:
            motif = ("budget d'étapes ou de temps atteint" if force else
                     "rapport du modèle écarté : nombre non vérifié" if inconnus else "rapport absent")
            rapport = f"{bilan} ({motif})."
        else:
            rapport = rapport.strip()
        self.m.rapport = rapport
        self.etape("rapport", rapport, parametres={"bilan": bilan})
        attente = self.db.execute(select(AgentAction).where(
            AgentAction.mission_id == self.m.id, AgentAction.statut == "en_attente")).first()
        self.statut("en_attente_validation" if attente else "terminee")


def bilan_actions(db: Session, mission_id: int) -> str:
    rows = db.execute(select(AgentAction).where(AgentAction.mission_id == mission_id)).scalars().all()
    if not rows:
        return "Aucune action créée"
    compte: dict[str, int] = {}
    for a in rows:
        compte[a.type] = compte.get(a.type, 0) + 1
    noms = {"tache": "tâche(s)", "alerte": "alerte(s)", "courrier": "projet(s) de courrier",
            "document": "projet(s) de document", "decision": "demande(s) de décision",
            "dossier": "dossier(s) investisseur", "rendez_vous": "demande(s) de rendez-vous"}
    return "Actions : " + ", ".join(f"{n} {noms.get(t, t)}" for t, n in compte.items())


def executer(db: Session, mission_id: int, *, reprise: str | None = None,
             provider: LLMProvider | None = None) -> AgentMission:
    """Exécute (ou reprend après une décision humaine) une mission, de façon synchrone."""
    m = db.get(AgentMission, mission_id)
    if m is None:
        raise ValueError(f"mission {mission_id} introuvable")
    provider = provider or get_provider()
    fabrique = FABRIQUES[m.module]
    conf = fabrique(db, m)
    m.modele = f"{provider.name}:{getattr(provider, 'model', '')}"
    ex = _Execution(db, m, provider, conf)
    if not provider.available():
        ex.etape("erreur", "Aucun modèle de langage joignable : la mission ne peut pas démarrer.", ok=False)
        ex.statut("echec", erreur="modèle indisponible")
        return m
    try:
        if reprise is None:
            ex.messages = [{"role": "system", "content": conf.systeme},
                           {"role": "user", "content": f"Objectif : {m.objectif}\nCommence par un plan court : "
                                                       "une analyse en une phrase (ce que tu vas vérifier et "
                                                       "pourquoi), puis 2 à 6 étapes concrètes. Tu n'as encore rien "
                                                       "observé : ni chiffre ni conclusion dans l'analyse et le "
                                                       "plan."}]
            if not ex.planifier():
                ex.statut("echec", erreur="plan illisible")
                return m
            ex.boucle(conf.max_etapes)
        else:
            ex.messages.append({"role": "user", "content": reprise})
            ex.corpus.append(reprise)
            ex.etape("decision_humaine", reprise)
            ex.vus.clear()  # la situation a changé : un courrier peut être mis à jour (les outils bloquent les doublons)
            ex.statut("en_cours")
            ex.boucle(max(4, conf.max_etapes // 2))
    except Exception as exc:  # pragma: no cover - filet de sécurité
        log.exception("Mission %s en échec", mission_id)
        db.rollback()
        ex.etape("erreur", f"Erreur interne : {exc.__class__.__name__}", ok=False)
        ex.statut("echec", erreur=str(exc)[:300])
    return m


# ------------------------------------------------------------------------------- exécution en arrière-plan
ASYNCHRONE = True  # les tests passent à False : exécution immédiate, dans la requête
_file: "queue.Queue[tuple[int, str | None]]" = queue.Queue()
_travailleur: threading.Thread | None = None
_verrou = threading.Lock()


def _boucle_travailleur() -> None:
    from . import db as dbmod

    while True:
        mission_id, reprise = _file.get()
        try:
            with dbmod.session() as s:
                executer(s, mission_id, reprise=reprise)
        except Exception:  # pragma: no cover
            log.exception("Travailleur : mission %s", mission_id)
        finally:
            _file.task_done()


def soumettre(db: Session, mission_id: int, *, reprise: str | None = None) -> None:
    """Met la mission en file (un seul travailleur : le modèle local traite une requête à la fois)."""
    global _travailleur
    if not ASYNCHRONE:
        executer(db, mission_id, reprise=reprise)
        return
    with _verrou:
        if _travailleur is None or not _travailleur.is_alive():
            _travailleur = threading.Thread(target=_boucle_travailleur, daemon=True, name="afi-missions")
            _travailleur.start()
    _file.put((mission_id, reprise))


def interrompre_orphelines(db: Session) -> int:
    """Au démarrage : une mission restée « en cours » (serveur arrêté) est marquée interrompue."""
    rows = db.execute(select(AgentMission).where(AgentMission.statut.in_(STATUTS_ACTIFS))).scalars().all()
    for m in rows:
        m.statut, m.termine_le, m.erreur = "interrompue", _now(), "serveur redémarré pendant la mission"
    if rows:
        db.commit()
    return len(rows)


# ---------------------------------------------------------------------------------------------- lecture
def etape_dict(e: AgentEtape) -> dict[str, Any]:
    return {"n": e.n, "type": e.type, "outil": e.outil, "libelle": e.libelle,
            "parametres": json.loads(e.parametres_json or "{}"), "contenu": e.contenu, "ok": e.ok,
            "duree_ms": e.duree_ms, "le": e.le.isoformat() if e.le else None}


def action_dict(a: AgentAction) -> dict[str, Any]:
    return {"id": a.id, "mission_id": a.mission_id, "type": a.type, "sous_type": a.sous_type,
            "marche_ref": a.marche_ref, "titre": a.titre, "contenu": a.contenu, "destinataire": a.destinataire,
            "echeance": a.echeance.isoformat() if a.echeance else None, "priorite": a.priorite,
            "statut": a.statut, "projet_id": a.projet_id, "donnees": json.loads(a.donnees_json or "{}"),
            "cree_par": a.cree_par, "decide_par": a.decide_par, "decide_role": a.decide_role,
            "decide_le": a.decide_le.isoformat() if a.decide_le else None, "commentaire": a.commentaire,
            "cree_le": a.cree_le.isoformat() if a.cree_le else None}


def mission_dict(db: Session, m: AgentMission, *, detail: bool = True) -> dict[str, Any]:
    out = {"id": m.id, "module": m.module, "assistant": m.assistant, "objectif": m.objectif,
           "declencheur": m.declencheur, "user_id": m.user_id, "user_role": m.user_role,
           "statut": m.statut, "analyse": m.analyse, "plan": json.loads(m.plan_json or "[]"),
           "rapport": m.rapport, "modele": m.modele, "erreur": m.erreur, "etapes_utilisees": m.etapes_utilisees,
           "marche_ref": m.marche_ref, "cree_le": m.cree_le.isoformat() if m.cree_le else None,
           "termine_le": m.termine_le.isoformat() if m.termine_le else None,
           "duree_s": round((_utc(m.termine_le or m.maj_le) - _utc(m.cree_le)).total_seconds(), 1)
           if m.cree_le and (m.termine_le or m.maj_le) else None}
    if detail:
        etapes = db.execute(select(AgentEtape).where(AgentEtape.mission_id == m.id)
                            .order_by(AgentEtape.n)).scalars().all()
        actions = db.execute(select(AgentAction).where(AgentAction.mission_id == m.id)
                             .order_by(AgentAction.id)).scalars().all()
        out["etapes"] = [etape_dict(e) for e in etapes]
        out["actions"] = [action_dict(a) for a in actions]
    return out


__all__ = ["AgentAction", "AgentEtape", "AgentMission", "Configuration", "FABRIQUES", "OutilMission",
           "action_dict", "executer", "interrompre_orphelines", "mission_dict", "nombres_non_verifies",
           "schema_etape", "schema_plan", "soumettre"]

