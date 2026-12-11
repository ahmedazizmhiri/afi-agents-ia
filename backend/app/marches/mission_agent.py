"""Agent autonome des marchés publics : missions, actions et veille.

L'agent reçoit un objectif (« traite le retard du marché AO-2026-01 », « fais la revue quotidienne »),
planifie, observe avec les moteurs déterministes puis AGIT : il crée des tâches pour les services, des alertes,
des projets de courrier remplis par le moteur (mise en demeure, notification de pénalités…), des projets de
documents, et soumet les décisions réservées (appliquer des pénalités, résilier, proroger, lancer une
consultation) à l'organe habilité. La mission attend alors la décision humaine, puis reprend.

Ce que l'agent ne fait jamais : décider, signer, notifier, payer. Un courrier reste un projet à signer ; une
décision reste une demande. Chaque action est journalisée (audit chaîné) au nom de l'utilisateur, « via l'agent ».
"""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import audit
from ..core import mission as mission_mod
from ..core.mission import FABRIQUES, AgentAction, AgentMission, Configuration, OutilMission
from ..core.rbac import ROLE_PERMISSIONS, User
from ..core.textnorm import normalize
from . import plan as plan_mod
from .assistants import _visible_markets, answer
from .dashboard import build_dashboard
from .i18n import detect
from .models import PHASE_LIBELLES, Marche, ProjetDocument
from .projets import BANDEAU, TYPES as PROJET_TYPES, draft_content, statut_initial
from .rules import calendar, effective_delay_rules, effective_penalty_rule, indicative_params
from .suivi import contract_status, market_deadlines, penalty_estimate

ROLES = {"acheteur": "Service des marchés (acheteur)", "direction_technique": "Direction technique",
         "direction_financiere": "Direction financière", "direction_generale": "Direction générale"}
DECISIONS = {
    "appliquer_penalites": "Appliquer les pénalités de retard",
    "resilier": "Engager la résiliation du marché",
    "prolonger_delai": "Accorder une prorogation du délai (avenant)",
    "lancer_consultation": "Autoriser le lancement de la consultation",
}
COURRIERS = {
    "mise_en_demeure": "Mise en demeure du titulaire",
    "notification_penalites": "Notification des pénalités de retard",
    "relance_titulaire": "Relance du titulaire (échéances)",
    "demande_pieces": "Demande de pièces justificatives",
    "convocation_commission": "Convocation de la commission",
}
DOCUMENTS = ("fiche", "avis_appel_offres", "pv_ouverture", "rapport_evaluation", "avis_commission")
LANGUES = {"fr": "français", "en": "anglais", "ar": "arabe standard"}
_REF_TEXTE = re.compile(r"\b(?:AO|CS|AC|MC)-\d{4}-\d{1,4}\b", re.I)
VEILLE_OBJECTIF = ("Revue quotidienne du portefeuille : repère les retards, les échéances dépassées ou proches et les "
                   "glissements du plan prévisionnel ; pour les situations les plus importantes, crée les tâches, "
                   "alertes, projets de courrier et demandes de décision utiles, sans doublon avec les actions déjà "
                   "ouvertes. Termine par un rapport pour la Direction générale.")
EXEMPLES = [
    "Traite le retard du marché AO-2026-01 : pénalités, courrier au titulaire, tâches et décision à demander.",
    "Fais la revue quotidienne de mes marchés et lance les actions nécessaires.",
    "Prépare la consultation pour l'acquisition de 40 ordinateurs portables, environ 150 000 DT TTC.",
    "Organise la suite du marché CS-2026-03 : convocation de la commission et tâches.",
]


def _dt(x: float | None) -> str | None:
    if x is None:
        return None
    return f"{x:,.3f}".replace(",", " ").replace(".", ",") + " DT"


def _fr(d: date | str | None) -> str | None:
    if d is None:
        return None
    d = date.fromisoformat(d) if isinstance(d, str) else d
    return d.strftime("%d/%m/%Y")


def utilisateur(m: AgentMission) -> User:
    d = json.loads(m.user_json or "{}")
    role = d.get("role") or m.user_role
    return User(id=d.get("id") or m.user_id, name=d.get("name") or m.user_id, role=role,
                directions=tuple(d.get("directions") or ()), marches=tuple(d.get("marches") or ("*",)),
                confidentialite=int(d.get("confidentialite") or 1),
                permissions=frozenset(ROLE_PERMISSIONS.get(role, set())))


def user_json(user: User) -> str:
    return json.dumps({"id": user.id, "name": user.name, "role": user.role, "directions": list(user.directions),
                       "marches": list(user.marches), "confidentialite": user.confidentialite}, ensure_ascii=False)


VEILLEUR = User(id="agent-veille", name="Agent de veille (IA)", role="agent_veille", directions=("*",),
                confidentialite=3, permissions=frozenset(ROLE_PERMISSIONS["agent_veille"]))


def peut_lancer(user: User) -> bool:
    return any(user.can(p) for p in ("marches.passation.write", "marches.suivi.write", "marches.dg.read"))


# ------------------------------------------------------------------------------------------------- outils
class _Outils:
    def __init__(self, db: Session, mission: AgentMission) -> None:
        self.db, self.m = db, mission
        self.user = utilisateur(mission)
        self.today = mission.date_reference or date.today()
        self.acteur = f"agent:{self.user.id}"
        self._rules = effective_delay_rules(db)
        self._cal = calendar()
        self._regle_pen = effective_penalty_rule(db)

    # -- utilitaires
    def marches(self) -> list[Marche]:
        return _visible_markets(self.db, self.user)

    def marche(self, ref: Any) -> tuple[Marche | None, dict | None]:
        text = str(ref or "").strip().upper()
        if not text:
            return None, None
        m = next((x for x in self.marches() if x.reference == text), None)
        if m is None:
            return None, {"erreur": f"marché {text} introuvable dans le périmètre",
                          "references_disponibles": [x.reference for x in self.marches()]}
        return m, None

    def statut_contrat(self, m: Marche) -> dict[str, Any] | None:
        return contract_status(m, self._rules, self._cal, self.today, self._regle_pen)

    def ouvertes(self, ref: str | None = None) -> list[dict[str, Any]]:
        q = select(AgentAction).where(AgentAction.module == "marches",
                                      AgentAction.statut.in_(("a_faire", "non_lue", "projet", "en_attente")))
        if ref:
            q = q.where(AgentAction.marche_ref == ref)
        visibles = {x.reference for x in self.marches()}
        return [{"id": a.id, "type": a.type, "sous_type": a.sous_type, "reference": a.marche_ref,
                 "titre": a.titre[:90], "statut": a.statut}
                for a in self.db.execute(q.order_by(AgentAction.id.desc()).limit(15)).scalars()
                if a.marche_ref is None or a.marche_ref in visibles]

    def existante(self, type_: str, ref: str | None, **criteres: Any) -> AgentAction | None:
        q = select(AgentAction).where(AgentAction.module == "marches", AgentAction.type == type_,
                                      AgentAction.marche_ref == ref,
                                      AgentAction.statut.in_(("a_faire", "non_lue", "projet", "en_attente")))
        for k, v in criteres.items():
            q = q.where(getattr(AgentAction, k) == v)
        return self.db.execute(q.limit(1)).scalar_one_or_none()

    def enregistrer(self, action: AgentAction, details: dict[str, Any]) -> AgentAction:
        self.db.add(action)
        self.db.flush()
        audit.append(self.db, actor=self.acteur, role=self.user.role, module="marches",
                     action=f"agent.{action.type}", object_type="agent_action", object_id=action.id,
                     details={"mission": self.m.id, "marche": action.marche_ref, **details}, commit=False)
        self.db.commit()
        return action

    # -- lecture
    def situation_portefeuille(self, _p: dict) -> dict[str, Any]:
        marches = self.marches()
        projets = self.db.execute(select(ProjetDocument)).scalars().all()
        visibles = {m.reference for m in marches}
        _annee, etats = plan_mod.charger_etats(self.db, self.today, lambda mm: mm.reference in visibles)
        d = build_dashboard(marches, projets, self._rules, self._cal, indicative_params(), self.today,
                            regle_penalite=self._regle_pen, plan_etats=etats)
        return {
            "date": self.today.isoformat(),
            "nombre_marches": d["portefeuille"]["nombre_marches"],
            "retards": [{"reference": r["reference"], "retard_jours": r["retard_jours"],
                         "penalites_estimees": _dt((r.get("penalites_estimees") or {}).get("montant"))}
                        for r in d["retards"]][:5],
            "echeances": [{"reference": e["reference"], "libelle": e["libelle"][:70], "echeance": e["echeance"],
                           "niveau": e["alerte"]["niveau"]}
                          for e in d["echeances"] if e["alerte"]["niveau"] in ("depassement", "echeance", "rappel")][:6],
            "actions_agent_ouvertes": [{"type": a["type"], "reference": a["reference"], "sous_type": a["sous_type"],
                                        "statut": a["statut"]} for a in self.ouvertes()][:10],
            "glissements_plan": [{"marche": g.get("marche"), "objet": g["objet"][:50],
                                  "glissement_jours": g.get("glissement_jours")}
                                 for g in d["plan_previsionnel"].get("glissements", [])][:3],
            "decisions_attendues": len(d["decisions_attendues"]),
        }

    def etat_marche(self, p: dict) -> dict[str, Any]:
        m, err = self.marche(p.get("reference"))
        if err or m is None:
            return err or {"erreur": "référence du marché manquante"}
        st = self.statut_contrat(m)
        pen = (st or {}).get("penalites") or {}
        echeances = [{"libelle": e.get("libelle") or e.get("contexte"), "echeance": e.get("echeance"),
                      "niveau": (e.get("alerte") or {}).get("niveau"),
                      "jours_restants": (e.get("alerte") or {}).get("jours_restants")}
                     for e in market_deadlines(m, self._rules, self._cal, self.today) if e.get("echeance")]
        pieces = [ev.piece_reference for ev in m.evenements if ev.piece_reference and not ev.piece_validee][:5]
        return {
            "reference": m.reference, "objet": m.objet, "phase": PHASE_LIBELLES.get(m.phase, m.phase),
            "procedure": m.procedure, "direction": m.direction, "titulaire": m.attributaire,
            "montant_attribue_ttc": _dt(m.montant_attribue_ttc), "estimation_ttc": _dt(m.estimation_ttc),
            "echeance_contractuelle": (st or {}).get("echeance_contractuelle"),
            "retard_jours": (st or {}).get("retard_jours"),
            "penalites_estimees": _dt(pen.get("montant")) if pen.get("applicable") or pen.get("montant") else None,
            "echeances": echeances[:6], "pieces_non_validees": pieces,
            "projets_existants": [{"titre": x.titre[:80], "statut": x.statut[:60]} for x in m.projets][:5],
            "actions_agent_ouvertes": self.ouvertes(m.reference),
        }

    def calculer_penalites(self, p: dict) -> dict[str, Any]:
        m, err = self.marche(p.get("reference"))
        if err or m is None:
            return err or {"erreur": "référence du marché manquante"}
        st = self.statut_contrat(m)
        jours = (st or {}).get("retard_jours") or 0
        if not jours:
            return {"reference": m.reference, "retard_jours": 0, "resultat": "aucun retard constaté : pas de pénalité"}
        pen = penalty_estimate(m, int(jours), self._regle_pen)
        return {"reference": m.reference, "retard_jours": jours,
                "statut_regle": "à valider par l'administrateur juridique"
                if (pen.get("regle") or {}).get("statut_validation") != "valide" else "validée",
                "montant": _dt(pen.get("montant")), "taux_jour": pen.get("taux_jour"),
                "plafond": _dt(pen.get("plafond")), "plafond_atteint": pen.get("plafond_atteint"),
                "base_calcul": pen.get("base_calcul"), "source": pen.get("source"),
                "rappel": "Selon la note AFI, les pénalités s'appliquent sans mise en demeure préalable ; "
                          "leur application relève de l'organe habilité."}

    def _ask(self, question: str, assistant: str, ref: str | None = None) -> dict[str, Any]:
        res = answer(self.db, self.user, assistant=assistant, message=question, lang="fr", marche_ref=ref,
                     today=self.today, contexte=None)
        msg = (res.get("message") or "").replace(res.get("decision") or "", "").strip()
        return {"reponse": msg[:1400]}

    def prochaines_etapes(self, p: dict) -> dict[str, Any]:
        m, err = self.marche(p.get("reference"))
        if err:
            return err
        q = f"Quelles sont les prochaines étapes du marché {m.reference} ?" if m else "Quelles sont les prochaines étapes ?"
        return self._ask(q, "suivi" if m and m.phase == "execution_cloture" else "passation", m.reference if m else None)

    def preparer_besoin(self, p: dict) -> dict[str, Any]:
        besoin = str(p.get("description") or "").strip()[:200]
        if not besoin:
            return {"erreur": "description du besoin manquante"}
        return self._ask(f"Je veux acquérir {besoin}" if not re.match(r"(?i)(acqu|achet|réalis|realis)", besoin)
                         else f"Je veux {besoin}", "passation")

    def verifier_seuil(self, p: dict) -> dict[str, Any]:
        try:
            montant = float(p.get("montant_dt"))
        except (TypeError, ValueError):
            return {"erreur": "montant invalide"}
        objet = str(p.get("objet") or "").strip()[:80]
        return self._ask(f"Seuil : montant {montant:.0f} DT TTC" + (f" pour {objet}" if objet else "")
                         + " — quelle procédure ?", "passation")

    # -- actions
    @staticmethod
    def incoherence(ref: str | None, *textes: Any) -> dict[str, Any] | None:
        """Un texte rédigé par le modèle qui cite un autre marché que la référence de l'action est refusé."""
        cites = {x.upper() for t in textes for x in _REF_TEXTE.findall(str(t or ""))}
        autres = sorted(cites - {ref}) if ref else []
        if autres:
            return {"erreur": f"le texte cite {', '.join(autres)} mais l'action porte sur {ref}",
                    "consigne": "Corrige la référence ou le texte."}
        return None

    def creer_tache(self, p: dict) -> dict[str, Any]:
        ref = str(p.get("reference") or "").strip().upper() or None
        if self.incoherence(ref, p.get("titre")):
            return self.incoherence(ref, p.get("titre"))
        if ref:
            m, err = self.marche(ref)
            if err:
                return err
        responsable = p.get("responsable") if p.get("responsable") in ROLES else "acheteur"
        titre = str(p.get("titre") or "").strip()[:200]
        if len(titre) < 6:
            return {"erreur": "titre de tâche trop court"}
        deja = self.existante("tache", ref, destinataire=responsable)
        if deja:
            return {"deja_existant": deja.id, "titre": deja.titre, "consigne": "tâche déjà ouverte : ne la recrée pas"}
        try:
            jours = max(1, min(60, int(p.get("echeance_jours") or 7)))
        except (TypeError, ValueError):
            jours = 7
        echeance = self.today + timedelta(days=jours)
        a = self.enregistrer(AgentAction(
            mission_id=self.m.id, module="marches", type="tache", marche_ref=ref, titre=titre,
            destinataire=responsable, echeance=echeance, priorite="haute" if p.get("priorite") == "haute" else "normale",
            statut="a_faire", cree_par=self.acteur), {"responsable": responsable, "echeance": echeance.isoformat()})
        return {"cree": f"tâche n° {a.id}", "responsable": ROLES[responsable], "echeance": echeance.isoformat()}

    def alerter(self, p: dict) -> dict[str, Any]:
        ref = str(p.get("reference") or "").strip().upper() or None
        if self.incoherence(ref, p.get("message")):
            return self.incoherence(ref, p.get("message"))
        if ref:
            _m, err = self.marche(ref)
            if err:
                return err
        dest = p.get("destinataire") if p.get("destinataire") in ROLES else "direction_generale"
        message = str(p.get("message") or "").strip()[:400]
        if len(message) < 6:
            return {"erreur": "message d'alerte trop court"}
        deja = self.existante("alerte", ref, destinataire=dest)
        if deja:
            return {"deja_existant": deja.id, "consigne": "alerte déjà envoyée et non lue : ne la renvoie pas"}
        niveau = p.get("niveau") if p.get("niveau") in ("info", "important", "urgent") else "important"
        a = self.enregistrer(AgentAction(
            mission_id=self.m.id, module="marches", type="alerte", marche_ref=ref, titre=message[:200],
            contenu=message, destinataire=dest, priorite="haute" if niveau == "urgent" else "normale",
            statut="non_lue", sous_type=niveau, cree_par=self.acteur), {"destinataire": dest, "niveau": niveau})
        return {"cree": f"alerte n° {a.id}", "destinataire": ROLES[dest], "niveau": niveau}

    def _projet(self, type_: str, m: Marche | None, titre: str, contenu: str) -> ProjetDocument:
        pj = ProjetDocument(marche_id=m.id if m else None, type=type_, titre=titre, contenu=contenu,
                            statut=statut_initial(type_), organe_habilite=PROJET_TYPES[type_]["organe"],
                            cree_par=self.acteur)
        self.db.add(pj)
        self.db.flush()
        return pj

    def rediger_courrier(self, p: dict) -> dict[str, Any]:
        modele = p.get("modele")
        if modele not in COURRIERS:
            return {"erreur": "modèle de courrier inconnu", "modeles": list(COURRIERS)}
        m, err = self.marche(p.get("reference"))
        if err or m is None:
            return err or {"erreur": "référence du marché manquante"}
        deja = self.existante("courrier", m.reference, sous_type=modele)
        corps = self._corps_courrier(modele, m)
        if "erreur" in corps:
            return corps
        titre = f"Projet de courrier — {COURRIERS[modele]} — {m.reference}"
        contenu = "\n".join([BANDEAU, "", titre, f"Marché : {m.reference} — {m.objet}", *corps["lignes"],
                             "", "Signature : [réservée au signataire habilité — l'agent ne signe ni n'envoie]"])
        if deja:
            # Un projet existant est mis à jour s'il a changé (ex. décision approuvée à viser), jamais dupliqué
            if deja.contenu == contenu:
                return {"deja_existant": deja.id, "consigne": "ce projet de courrier existe déjà : ne le recrée pas"}
            deja.contenu = contenu
            deja.donnees_json = json.dumps(corps.get("faits", {}), ensure_ascii=False, default=str)
            pj = self.db.get(ProjetDocument, deja.projet_id) if deja.projet_id else None
            if pj is not None:
                pj.contenu = contenu
            audit.append(self.db, actor=self.acteur, role=self.user.role, module="marches",
                         action="agent.courrier.mise_a_jour", object_type="agent_action", object_id=deja.id,
                         details={"mission": self.m.id, "modele": modele}, commit=False)
            self.db.commit()
            return {"mis_a_jour": f"projet de courrier n° {deja.projet_id}", "action": deja.id,
                    "faits_repris": corps.get("faits", {})}
        pj = self._projet("courrier", m, titre, contenu)
        a = self.enregistrer(AgentAction(
            mission_id=self.m.id, module="marches", type="courrier", sous_type=modele, marche_ref=m.reference,
            titre=titre, contenu=contenu, destinataire="direction_generale", statut="projet", projet_id=pj.id,
            donnees_json=json.dumps(corps.get("faits", {}), ensure_ascii=False, default=str), cree_par=self.acteur),
            {"modele": modele, "projet": pj.id})
        return {"cree": f"projet de courrier n° {pj.id}", "action": a.id, "modele": COURRIERS[modele],
                "statut": pj.statut, "faits_repris": corps.get("faits", {})}

    def _decision_approuvee(self, ref: str, type_: str) -> AgentAction | None:
        return self.db.execute(select(AgentAction).where(
            AgentAction.type == "decision", AgentAction.marche_ref == ref, AgentAction.sous_type == type_,
            AgentAction.statut == "approuvee").order_by(AgentAction.id.desc()).limit(1)).scalar_one_or_none()

    def _corps_courrier(self, modele: str, m: Marche) -> dict[str, Any]:
        st = self.statut_contrat(m) or {}
        retard = st.get("retard_jours") or 0
        destinataire = f"Destinataire : {m.attributaire or '[titulaire à compléter]'}"
        if modele in ("mise_en_demeure", "notification_penalites") and not retard:
            return {"erreur": "aucun retard constaté sur ce marché : ce courrier n'a pas lieu d'être"}
        if modele == "mise_en_demeure":
            pen = st.get("penalites") or {}
            lignes = [destinataire, "", "Objet : mise en demeure",
                      f"Le délai contractuel d'exécution est échu le {_fr(st.get('echeance_contractuelle'))} ; "
                      f"au {_fr(self.today)}, le retard constaté est de {retard} jour(s).",
                      "Base de calcul : " + " ".join((st.get("calcul") or {}).get("trace", [])[-2:]),
                      "Nous vous mettons en demeure d'achever les prestations dans un délai de [à fixer] jours.",
                      "Rappel : selon la note de l'AFI, les pénalités de retard s'appliquent sans mise en demeure "
                      "préalable" + (f" ; estimation à ce jour : {_dt(pen.get('montant'))} ({pen.get('base_calcul')})."
                                     if pen.get("montant") else ".")]
            return {"lignes": lignes, "faits": {"retard_jours": retard, "echeance": st.get("echeance_contractuelle")}}
        if modele == "notification_penalites":
            pen = penalty_estimate(m, int(retard), self._regle_pen)
            if not pen.get("montant"):
                return {"erreur": "pénalités non calculables (montant HT ou taux manquant)"}
            dec = self._decision_approuvee(m.reference, "appliquer_penalites")
            visa = (f"Décision n° {dec.id} approuvée par {dec.decide_par} ({dec.decide_role}) le "
                    f"{_fr(dec.decide_le.date())}." if dec else
                    "[Décision de l'organe habilité à joindre avant toute notification.]")
            lignes = [destinataire, "", "Objet : notification des pénalités de retard",
                      f"Retard constaté : {retard} jour(s) au {_fr(self.today)}.",
                      f"Pénalités : {_dt(pen['montant'])} — {pen.get('base_calcul')}.",
                      f"Taux journalier : {pen.get('taux_jour')} ; plafond : {_dt(pen.get('plafond'))}.",
                      "Ce montant sera retenu sur les sommes dues au titre du marché.", visa]
            return {"lignes": lignes, "faits": {"retard_jours": retard, "montant": _dt(pen["montant"]),
                                                "decision": dec.id if dec else None}}
        echeances = [e for e in market_deadlines(m, self._rules, self._cal, self.today)
                     if (e.get("alerte") or {}).get("niveau") in ("depassement", "echeance", "rappel")]
        if modele == "relance_titulaire":
            lignes = [destinataire, "", "Objet : relance — échéances du marché"]
            lignes += [f"- {e.get('libelle') or e.get('contexte')} : échéance du {_fr(e.get('echeance'))}"
                       for e in echeances] or ["- [échéances à préciser]"]
            lignes.append("Nous vous prions de nous faire connaître les dispositions prises sous [à fixer] jours.")
            return {"lignes": lignes, "faits": {"echeances": [e.get("echeance") for e in echeances]}}
        if modele == "demande_pieces":
            pieces = [ev for ev in m.evenements if ev.piece_reference and not ev.piece_validee]
            lignes = [destinataire, "", "Objet : demande de pièces justificatives"]
            lignes += [f"- {ev.piece_reference} ({ev.type}, {_fr(ev.date)}) : pièce à transmettre ou à régulariser"
                       for ev in pieces] or ["- [pièces à préciser]"]
            return {"lignes": lignes, "faits": {"pieces": [ev.piece_reference for ev in pieces]}}
        # convocation_commission
        lignes = [f"Destinataires : membres de la {m.commission or 'commission compétente'}", "",
                  "Objet : convocation"]
        lignes += [f"- {e.get('libelle') or e.get('contexte')} : échéance réglementaire du {_fr(e.get('echeance'))}"
                   for e in echeances] or ["- Date et heure de la séance : [à fixer]"]
        lignes.append("Ordre du jour : [à compléter] ; quorum à vérifier.")
        return {"lignes": lignes, "faits": {"echeances": [e.get("echeance") for e in echeances]}}

    def preparer_document(self, p: dict) -> dict[str, Any]:
        type_ = p.get("type") if p.get("type") in DOCUMENTS else "fiche"
        ref = str(p.get("reference") or "").strip().upper() or None
        m = None
        if ref:
            m, err = self.marche(ref)
            if err:
                return err
        deja = self.existante("document", ref, sous_type=type_)
        if deja:
            return {"deja_existant": deja.id, "consigne": "ce projet de document existe déjà"}
        titre, contenu = draft_content(type_, m)
        pj = self._projet(type_, m, titre, contenu)
        a = self.enregistrer(AgentAction(
            mission_id=self.m.id, module="marches", type="document", sous_type=type_, marche_ref=ref, titre=titre,
            contenu=contenu, destinataire="direction_generale", statut="projet", projet_id=pj.id,
            cree_par=self.acteur), {"type": type_, "projet": pj.id})
        return {"cree": f"projet de document n° {pj.id}", "action": a.id, "titre": titre, "statut": pj.statut}

    def demander_decision(self, p: dict) -> dict[str, Any]:
        decision = p.get("decision")
        if decision not in DECISIONS:
            return {"erreur": "décision inconnue", "decisions": list(DECISIONS)}
        ref = str(p.get("reference") or "").strip().upper() or None
        if self.incoherence(ref, p.get("justification")):
            return self.incoherence(ref, p.get("justification"))
        m = None
        if ref:
            m, err = self.marche(ref)
            if err:
                return err
        elif decision != "lancer_consultation":
            return {"erreur": "référence du marché manquante"}
        deja = self.existante("decision", ref, sous_type=decision)
        if deja:
            return {"deja_existant": deja.id, "statut": "en attente", "consigne": "demande déjà soumise : n'en crée pas d'autre"}
        justification = str(p.get("justification") or "").strip()[:500]
        faits: dict[str, Any] = {}
        if m is not None:
            st = self.statut_contrat(m) or {}
            faits["retard_jours"] = st.get("retard_jours")
            if decision == "appliquer_penalites":
                pen = penalty_estimate(m, int(st.get("retard_jours") or 0), self._regle_pen)
                if not pen.get("montant"):
                    return {"erreur": "aucune pénalité calculable sur ce marché : décision sans objet"}
                faits |= {"montant": _dt(pen["montant"]), "base_calcul": pen.get("base_calcul")}
        titre = DECISIONS[decision] + (f" — {ref}" if ref else "")
        contenu = justification + ("\n\nFaits calculés par les moteurs : "
                                   + "; ".join(f"{k} = {v}" for k, v in faits.items() if v is not None) if faits else "")
        a = self.enregistrer(AgentAction(
            mission_id=self.m.id, module="marches", type="decision", sous_type=decision, marche_ref=ref, titre=titre,
            contenu=contenu, destinataire="direction_generale", statut="en_attente", priorite="haute",
            donnees_json=json.dumps(faits, ensure_ascii=False, default=str), cree_par=self.acteur),
            {"decision": decision})
        return {"demande": f"demande de décision n° {a.id}", "statut": "en attente de la Direction générale",
                "faits": faits, "consigne": "La décision appartient à l'humain habilité. Continue les autres actions "
                                            "du plan puis termine : la mission reprendra après sa décision."}

    def terminer(self, _p: dict) -> dict[str, Any]:  # pragma: no cover - traité par le moteur
        return {}


def _outils(o: _Outils) -> list[OutilMission]:
    ref = {"type": "string", "description": "Référence du marché, ex. AO-2026-01 ; chaîne vide si aucun"}
    roles = {"type": "string", "enum": list(ROLES)}
    return [
        OutilMission("situation_portefeuille", "Vue d'ensemble du périmètre : retards, échéances dépassées ou proches, "
                     "glissements du plan, décisions attendues, actions déjà ouvertes.", {}, o.situation_portefeuille,
                     libelle="Situation du portefeuille"),
        OutilMission("etat_marche", "État d'un marché : phase, titulaire, échéances, retard, pénalités estimées, pièces, "
                     "projets et actions déjà ouvertes.", {"reference": ref}, o.etat_marche, libelle="État du marché"),
        OutilMission("calculer_penalites", "Pénalités de retard calculées par le moteur selon la note AFI.",
                     {"reference": ref}, o.calculer_penalites, libelle="Calcul des pénalités"),
        OutilMission("prochaines_etapes", "Prochaines étapes réglementaires d'un marché.", {"reference": ref},
                     o.prochaines_etapes, libelle="Prochaines étapes"),
        OutilMission("preparer_besoin", "Analyse un besoin à acheter : catégorie, seuil, procédure, informations "
                     "manquantes, étapes.", {"description": {"type": "string"}}, o.preparer_besoin,
                     libelle="Analyse du besoin"),
        OutilMission("verifier_seuil", "Seuil réglementaire et procédure applicable pour un montant TTC.",
                     {"montant_dt": {"type": "number"}, "objet": {"type": "string"}}, o.verifier_seuil,
                     libelle="Vérification du seuil"),
        OutilMission("creer_tache", "ACTION : crée une tâche assignée à un service, avec échéance en jours.",
                     {"reference": ref, "titre": {"type": "string", "maxLength": 160}, "responsable": roles,
                      "echeance_jours": {"type": "integer"}, "priorite": {"type": "string", "enum": ["haute", "normale"]}},
                     o.creer_tache, genre="action", libelle="Tâche créée", textes_libres=("titre",)),
        OutilMission("alerter", "ACTION : envoie une alerte interne à un service.",
                     {"destinataire": roles, "reference": ref, "message": {"type": "string", "maxLength": 300},
                      "niveau": {"type": "string", "enum": ["info", "important", "urgent"]}},
                     o.alerter, genre="action", libelle="Alerte envoyée", textes_libres=("message",)),
        OutilMission("rediger_courrier", "ACTION : rédige un projet de courrier rempli par le moteur (chiffres, dates, "
                     "base de calcul), à signer par un humain. Modèles : " + ", ".join(COURRIERS) + ".",
                     {"reference": ref, "modele": {"type": "string", "enum": list(COURRIERS)}},
                     o.rediger_courrier, genre="action", libelle="Projet de courrier"),
        OutilMission("preparer_document", "ACTION : prépare un projet de document (fiche, avis d'appel d'offres, PV "
                     "d'ouverture, rapport d'évaluation, transmission à la commission).",
                     {"reference": ref, "type": {"type": "string", "enum": list(DOCUMENTS)}},
                     o.preparer_document, genre="action", libelle="Projet de document"),
        OutilMission("demander_decision", "DÉCISION RÉSERVÉE : soumet une décision à la Direction générale (appliquer "
                     "les pénalités, résilier, proroger le délai, lancer une consultation). L'humain décide ; la "
                     "mission reprend après sa décision.",
                     {"reference": ref, "decision": {"type": "string", "enum": list(DECISIONS)},
                      "justification": {"type": "string", "maxLength": 300}},
                     o.demander_decision, genre="decision", libelle="Décision demandée", textes_libres=("justification",)),
        OutilMission("terminer", "Termine la mission avec un rapport de deux phrases (ce qui a été fait, ce qui attend "
                     "un humain).", {"rapport": {"type": "string", "maxLength": 400}}, o.terminer, genre="fin",
                     libelle="Rapport final"),
    ]


ROLE_AGENT = {
    "passation": "Ton domaine : préparer les consultations (besoin, seuil et procédure, projets de documents, tâches "
                 "de préparation, demande d'autorisation de lancement).",
    "suivi": "Ton domaine : l'exécution des marchés (retards, pénalités, courriers au titulaire, tâches aux "
             "services, alertes, décisions à demander).",
    "dg": "Ton domaine : le pilotage (risques du portefeuille, alertes aux directions, décisions à soumettre).",
}


def systeme(user: User, assistant: str, today: date, outils: list[OutilMission], langue: str) -> str:
    return (
        "Tu es l'agent autonome des marchés publics de l'Agence Foncière Industrielle (AFI, Tunisie), au service de "
        f"{user.name}. Date du jour : {today.isoformat()}. {ROLE_AGENT.get(assistant, ROLE_AGENT['suivi'])}\n"
        "Tu poursuis un objectif en plusieurs étapes : tu observes avec les outils de lecture, puis tu AGIS avec les "
        "outils d'action. Une mission réussie se termine par des actions concrètes et utiles.\n"
        "Règles :\n"
        "- À chaque étape : une pensée (une phrase, 25 mots au plus : ce que tu as appris et ce que tu fais), puis "
        "UNE action.\n"
        "- Ne rappelle jamais un outil avec les mêmes paramètres ; ne recrée pas une action déjà ouverte.\n"
        "- Tu ne décides jamais à la place des humains : appliquer des pénalités, résilier, proroger un délai ou lancer "
        "une consultation passent par demander_decision. Un courrier reste un projet à signer.\n"
        "- Aucun chiffre inventé : montants, délais et dates viennent des observations ; les courriers sont remplis "
        "par le moteur.\n"
        "- Selon la note de l'AFI, les pénalités de retard s'appliquent sans mise en demeure préalable.\n"
        "- Une fois le plan exécuté, appelle terminer. Dans le rapport, un courrier est un PROJET à signer (jamais "
        "« envoyé ») et une décision demandée est EN ATTENTE.\n"
        "Pratiques de l'AFI :\n"
        "- Retard d'exécution : calculer_penalites, puis demander_decision(appliquer_penalites), une tâche à la "
        "direction technique (constat et suivi), et si utile un projet de mise en demeure. Après approbation : "
        "rediger_courrier(notification_penalites) et une tâche à la direction financière (retenue sur décompte).\n"
        "- Échéance dépassée ou proche : une tâche au service responsable, une alerte si elle est dépassée.\n"
        "- Achat à préparer : preparer_besoin, verifier_seuil, preparer_document (fiche ou avis_appel_offres), tâches "
        "de préparation à l'acheteur, puis demander_decision(lancer_consultation).\n"
        "- Commission à réunir : rediger_courrier(convocation_commission) et une tâche à l'acheteur.\n"
        f"- Écris pensées, titres, messages et rapport en {LANGUES.get(langue, 'français')}.\n"
        "Outils :\n" + "\n".join(o.ligne() for o in outils))


def fabrique(db: Session, mission: AgentMission) -> Configuration:
    o = _Outils(db, mission)
    outils = _outils(o)
    max_etapes = 14 if mission.declencheur == "veille" else 12
    # Mémoire : souvenirs des marchés cités (dans le périmètre de l'utilisateur) ; la DG et la veille se
    # souviennent de tout le portefeuille
    visibles = {m.reference for m in o.marches()}
    cites = {r.upper() for r in _REF_TEXTE.findall(mission.objectif)} | ({mission.marche_ref} if mission.marche_ref else set())
    cles = ["*"] if (mission.declencheur == "veille" or mission.assistant == "dg") else sorted(cites & visibles)
    return Configuration(outils=outils, systeme=systeme(o.user, mission.assistant, o.today, outils, mission.langue),
                         max_etapes=max_etapes, delai_s=420.0, langue=mission.langue, cles_memoire=cles)


FABRIQUES["marches"] = fabrique


# ------------------------------------------------------------------------------------------------ création
def creer_mission(db: Session, user: User, *, objectif: str, assistant: str = "suivi", marche_ref: str | None = None,
                  lang: str | None = None, today: date | None = None, declencheur: str = "utilisateur") -> AgentMission:
    langue, _script = detect(objectif, lang)
    texte = objectif.strip()
    if marche_ref and marche_ref.upper() not in texte.upper():
        texte += f" (marché sélectionné : {marche_ref.upper()})"
    m = AgentMission(module="marches", assistant=assistant if assistant in ROLE_AGENT else "suivi", objectif=texte,
                     declencheur=declencheur, user_id=user.id, user_role=user.role, user_json=user_json(user),
                     langue=langue if langue in LANGUES else "fr", marche_ref=marche_ref, date_reference=today,
                     statut="en_file")
    db.add(m)
    db.flush()
    audit.append(db, actor=user.id, role=user.role, module="marches", action="agent.mission.lancement",
                 object_type="agent_mission", object_id=m.id,
                 details={"objectif": texte[:300], "declencheur": declencheur, "assistant": m.assistant}, commit=False)
    db.commit()
    return m


def texte_reprise(a: AgentAction) -> str:
    verdict = "APPROUVÉE" if a.statut == "approuvee" else "REJETÉE"
    suite = ("Exécute maintenant les actions qui découlent de cette décision (courrier, tâches pour les services "
             "concernés), puis appelle terminer." if a.statut == "approuvee" else
             "N'exécute pas ce qui dépendait de cette décision ; informe le service concerné si utile, puis appelle "
             "terminer.")
    commentaire = f" Commentaire : « {a.commentaire} »." if a.commentaire else ""
    return (f"Décision humaine sur la demande n° {a.id} ({a.titre}) : {verdict} par {a.decide_par} "
            f"({a.decide_role}).{commentaire} {suite}")


# Une mission d'action se reconnaît à un verbe d'action en tête de demande (et non à une simple question)
_MISSION = re.compile(
    r"^\s*(?:(?:peux[- ]tu|pourrais[- ]tu|merci de|stp|svp)\s+)?(?:traite[rz]?|gere[rz]?|occupe[- ]toi|"
    r"fais le necessaire|fais la revue|lance la veille|lance une mission|relance[rz]? le titulaire|"
    r"mets en demeure|organise[rz]?|planifie[rz]?|prends en charge|handle|take care of|deal with|"
    r"عالج|تكفل|تابع)\b")


def est_une_mission(message: str) -> bool:
    return bool(_MISSION.search(normalize(message)))


# ---------------------------------------------------------------------------------------------- veille
def lancer_veille(db: Session, today: date | None = None) -> AgentMission:
    from ..core.mission import soumettre

    m = creer_mission(db, VEILLEUR, objectif=VEILLE_OBJECTIF, assistant="dg", today=today, declencheur="veille")
    soumettre(db, m.id)
    return m


def derniere_veille(db: Session) -> AgentMission | None:
    return db.execute(select(AgentMission).where(AgentMission.declencheur == "veille")
                      .order_by(AgentMission.id.desc()).limit(1)).scalar_one_or_none()


_planificateur: threading.Thread | None = None


def demarrer_planificateur(heure: str) -> None:
    """Veille autonome quotidienne à l'heure donnée (« 07:30 »), sans intervention humaine."""
    global _planificateur
    if not heure or _planificateur is not None:
        return
    try:
        hh, mm = (int(x) for x in heure.split(":", 1))
    except ValueError:
        return

    def boucle() -> None:
        from ..core import db as dbmod
        from ..core.llm import get_provider

        while True:
            time.sleep(60)
            now = datetime.now()
            if (now.hour, now.minute) < (hh, mm) or not get_provider().available():
                continue
            try:
                with dbmod.session() as s:
                    last = derniere_veille(s)
                    if last is None or last.cree_le.astimezone().date() < now.date():
                        lancer_veille(s)
            except Exception:  # pragma: no cover
                import logging

                logging.getLogger("afi.mission").exception("Veille planifiée")

    _planificateur = threading.Thread(target=boucle, daemon=True, name="afi-veille")
    _planificateur.start()


def decider(db: Session, a: AgentAction, user: User, decision: str, commentaire: str | None) -> AgentAction:
    a.statut = "approuvee" if decision == "approuver" else "rejetee"
    a.decide_par, a.decide_role, a.decide_le = user.name, user.role, datetime.now(timezone.utc)
    a.commentaire = (commentaire or "").strip()[:500] or None
    audit.append(db, actor=user.id, role=user.role, module="marches", action="agent.decision_humaine",
                 object_type="agent_action", object_id=a.id,
                 details={"decision": a.statut, "type": a.sous_type, "marche": a.marche_ref,
                          "mission": a.mission_id, "commentaire": a.commentaire}, commit=False)
    db.commit()
    mission_mod.memoriser_decision(db, a)
    return a


__all__ = ["COURRIERS", "DECISIONS", "EXEMPLES", "ROLES", "VEILLEUR", "creer_mission", "decider",
           "demarrer_planificateur", "derniere_veille", "est_une_mission", "lancer_veille", "peut_lancer",
           "texte_reprise", "utilisateur"]

