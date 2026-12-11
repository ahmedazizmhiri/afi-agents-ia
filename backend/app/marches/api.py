"""API HTTP de l'agent Marchés publics (usage interne, RBAC obligatoire, journal d'audit sur chaque écriture).

Aucune route n'exécute une décision réservée (éliminer, attribuer, approuver/signer, notifier, payer, changer
une règle) : la route `actions-reservees` existe uniquement pour refuser explicitement et tracer la tentative.
"""
from __future__ import annotations

import json
from datetime import date
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ..core import audit
from ..core.db import get_db
from ..core.pii import scrub
from ..core.rbac import User, current_user, require
from . import agent_ia, analyse_document, legal, mission_api
from .assistants import ASSISTANTS, answer
from .dashboard import build_dashboard
from .deadlines import DeadlineError, DeadlineInput, Interruption, Piece, Prorogation, Suspension, compute_deadline
from .evaluation import arithmetic_control
from .guard import ACTIONS
from . import plan as plan_mod
from .models import (EVENEMENT_TYPES, JALONS_PLAN, JALONS_PLAN_LIBELLES, PHASE_LIBELLES, PHASES, CalculEcheance,
                     DocumentJuridique, Marche, MarcheEvenement, PlanLigne, ProjetDocument, RegleValidation,
                     ValidationHumaine)
from .projets import TYPES as PROJET_TYPES
from .projets import draft_content, statut_initial
from .rules import (STATUTS_VALIDATION, calendar, effective_delay_rules, effective_penalty_rule, effective_thresholds,
                    indicative_params, referential_versions, rule_summary, source_citation)
from .suivi import avenants_summary, contract_status, event_dict, market_deadlines, penalty_rate
from .thresholds import ThresholdError, check_simplified, list_categories

router = APIRouter(prefix="/api/marches", tags=["marchés publics"])

PIECE_OBLIGATOIRE = {"suspension", "reprise", "prorogation", "interruption"}
EVENEMENTS_PASSATION = {"changement_phase", "publication", "ouverture_plis", "dossier_complet_commission",
                        "avis_commission"}


# ----------------------------------------------------------------------------------------------- schémas
class PieceIn(BaseModel):
    piece_reference: str = Field(min_length=1, max_length=120)
    piece_date: date
    piece_validee: bool = False


class SuspensionIn(PieceIn):
    debut: date
    reprise: date | None = None


class ProrogationIn(PieceIn):
    jours: int = Field(gt=0, le=3650)


class InterruptionIn(PieceIn):
    date: date


class DelaiIn(BaseModel):
    regle_id: str
    fait_generateur: date
    duree: int | None = Field(default=None, gt=0, le=3650)
    variante: str | None = None
    suspensions: list[SuspensionIn] = []
    prorogations: list[ProrogationIn] = []
    interruptions: list[InterruptionIn] = []
    date_reference: date | None = None
    marche_ref: str | None = None


class SeuilIn(BaseModel):
    categorie: str | None = None
    montant_ht: float | None = Field(default=None, ge=0)
    taux_tva: float | None = Field(default=None, ge=0, le=100)
    montant_ttc: float | None = Field(default=None, ge=0)
    intitule: str | None = Field(default=None, max_length=300)


class ValidationRegleIn(BaseModel):
    statut: Literal["valide", "a_valider", "inactif"]
    article: str | None = Field(default=None, max_length=120)
    lien: str | None = Field(default=None, max_length=300)
    version_texte: str | None = Field(default=None, max_length=120)
    note_afi_ref: str | None = Field(default=None, max_length=120)
    commentaire: str | None = Field(default=None, max_length=2000)


class PassageIn(BaseModel):
    article: str | None = None
    cle: str | None = None
    valeur: str | None = None
    theme: str | None = None
    texte: str = Field(min_length=1, max_length=20000)
    version: str | None = None
    page: int | None = None


class DocumentIn(BaseModel):
    intitule: str = Field(min_length=3, max_length=400)
    reference: str = Field(min_length=1, max_length=120)
    rang: int = Field(ge=1, le=5)
    texte: str | None = Field(default=None, max_length=500_000)
    passages: list[PassageIn] = []
    statut_cible: Literal["en_vigueur", "modifie", "abroge", "remplace"] = "en_vigueur"
    version: str = "1"
    url: str | None = None
    date_texte: date | None = None
    auteur: str | None = None
    date_publication: date | None = None
    date_entree_vigueur: date | None = None
    champ: str | None = None


class ActivationIn(BaseModel):
    statut: Literal["en_vigueur", "modifie", "abroge", "remplace"] | None = None
    commentaire: str | None = None


class BesoinContexte(BaseModel):
    """Besoin en préparation, renvoyé par l'assistant au tour précédent."""
    model_config = ConfigDict(extra="ignore")
    objet: str | None = Field(default=None, max_length=80)
    quantite: int | None = Field(default=None, ge=1, le=10_000_000)
    categorie: str | None = Field(default=None, max_length=60)
    nature: str | None = Field(default=None, max_length=30)
    montant: float | None = Field(default=None, ge=0, le=1e12)
    est_ht: bool | None = None
    tva: float | None = Field(default=None, ge=0, le=100)
    procedure: Literal["simplifiee", "appel_offres"] | None = None


class ContexteAssistant(BaseModel):
    """Contexte de conversation : renvoyé tel quel par le client, revalidé ici, sans aucun droit attaché (le
    marché désigné repasse par le contrôle d'accès)."""
    model_config = ConfigDict(extra="ignore")
    marche_ref: str | None = Field(default=None, pattern=r"^[A-Z]{2}-\d{4}-\d{1,4}$")
    besoin: BesoinContexte | None = None
    sujet: Literal["marche", "besoin"] | None = None
    derniere_question: str | None = Field(default=None, max_length=1000)
    derniere_intention: str | None = Field(default=None, max_length=40)


class AssistantIn(BaseModel):
    assistant: Literal["passation", "suivi", "dg"]
    message: str = Field(min_length=1, max_length=1000)
    lang: Literal["fr", "en", "ar", "tn"] | None = None
    marche_ref: str | None = None
    date_reference: date | None = None
    contexte: ContexteAssistant | None = None


class MarcheIn(BaseModel):
    reference: str = Field(pattern=r"^[A-Z]{2}-\d{4}-\d{1,4}$")
    objet: str = Field(min_length=3, max_length=300)
    nature: Literal["travaux", "fournitures", "services", "etudes", "informatique"]
    categorie_seuil: str | None = None
    procedure: Literal["appel_offres", "simplifiee", "consultation"] = "appel_offres"
    direction: str = Field(min_length=1, max_length=20)
    confidentialite: int = Field(default=1, ge=1, le=3)
    phase: str = "programmation"
    estimation_ttc: float | None = Field(default=None, ge=0)
    date_ouverture: date | None = None
    delai_execution_jours: int | None = Field(default=None, gt=0)
    montant_attribue_ht: float | None = Field(default=None, ge=0)
    penalite_denominateur_jour: int | None = Field(default=None, ge=1, le=100_000)  # 1/N du montant HT par jour
    penalite_plafond_pct: float | None = Field(default=None, ge=0, le=100)
    observations: str | None = None


class EvenementIn(BaseModel):
    type: str
    date: date
    date_fin: date | None = None
    jours: int | None = Field(default=None, gt=0)
    montant: float | None = None
    piece_reference: str | None = Field(default=None, max_length=120)
    piece_date: date | None = None
    piece_validee: bool = False
    phase: str | None = None
    commentaire: str | None = Field(default=None, max_length=2000)


class ProjetIn(BaseModel):
    type: Literal["avis_appel_offres", "pv_ouverture", "rapport_evaluation", "avis_commission", "courrier", "fiche"]
    contenu: str | None = Field(default=None, max_length=50_000)


class ValidationHumaineIn(BaseModel):
    decision: Literal["valide", "a_revoir"]
    commentaire: str | None = Field(default=None, max_length=2000)


class JalonPlanIn(BaseModel):
    jalon: str
    date: date
    piece_reference: str = Field(min_length=1, max_length=120)
    commentaire: str | None = Field(default=None, max_length=1000)


class LienPlanIn(BaseModel):
    marche_ref: str | None = Field(default=None, max_length=40)


class LigneIn(BaseModel):
    designation: str | None = None
    quantite: float = Field(ge=0)
    prix_unitaire: float = Field(ge=0)
    montant_declare: float | None = None


class OffreIn(BaseModel):
    soumissionnaire: str = Field(min_length=1, max_length=120)
    montant_lu: float | None = None
    lignes: list[LigneIn]
    pieces_fournies: list[str] = []


class ControleIn(BaseModel):
    marche_ref: str | None = None
    estimation_ttc: float | None = Field(default=None, gt=0)
    offres: list[OffreIn] = Field(min_length=1)
    pieces_requises: list[str] = []


# ----------------------------------------------------------------------------------------------- utilitaires
def _visible(user: User, m: Marche) -> bool:
    return user.sees_marche(m.reference, m.direction, m.confidentialite)


def _get_market(db: Session, ref: str, user: User) -> Marche:
    m = db.execute(select(Marche).where(Marche.reference == ref.upper())).scalar_one_or_none()
    if m is None or not _visible(user, m):  # même réponse : ne pas révéler l'existence d'un marché hors périmètre
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Marché introuvable dans votre périmètre")
    return m


def _market_summary(m: Marche) -> dict[str, Any]:
    return {
        "reference": m.reference, "objet": m.objet, "nature": m.nature, "categorie_seuil": m.categorie_seuil,
        "procedure": m.procedure, "direction": m.direction, "confidentialite": m.confidentialite,
        "phase": m.phase, "phase_libelle": PHASE_LIBELLES.get(m.phase, m.phase),
        "estimation_ttc": m.estimation_ttc, "montant_attribue_ttc": m.montant_attribue_ttc,
        "montant_engage": m.montant_engage, "montant_paye": m.montant_paye, "attributaire": m.attributaire,
        "commission": m.commission, "date_ouverture": m.date_ouverture.isoformat() if m.date_ouverture else None,
        "delai_execution_jours": m.delai_execution_jours, "statut_approbation": m.statut_approbation,
        "montant_attribue_ht": m.montant_attribue_ht, "montant_final_ht": m.montant_final_ht,
        "penalite_taux_jour": penalty_rate(m)[1], "penalite_plafond_pct": m.penalite_plafond_pct,
        "demo": m.demo,
    }


def _projet_dict(p: ProjetDocument) -> dict[str, Any]:
    return {
        "id": p.id, "type": p.type, "titre": p.titre, "contenu": p.contenu, "statut": p.statut,
        "organe_habilite": p.organe_habilite, "cree_par": p.cree_par, "cree_le": p.cree_le.isoformat(),
        "marche": p.marche.reference if p.marche else None,
        "roles_habilites": PROJET_TYPES.get(p.type, {}).get("roles", []),
        "validations": [{"user": v.user_id, "role": v.role, "decision": v.decision, "commentaire": v.commentaire,
                         "le": v.le.isoformat()} for v in p.validations],
    }


def _deadline_input(body: DelaiIn) -> DeadlineInput:
    def piece(x: PieceIn) -> Piece:
        return Piece(reference=x.piece_reference, date=x.piece_date, validee=x.piece_validee)

    return DeadlineInput(
        fait_generateur=body.fait_generateur, duree=body.duree, variante=body.variante,
        suspensions=[Suspension(debut=s.debut, reprise=s.reprise, piece=piece(s)) for s in body.suspensions],
        prorogations=[Prorogation(jours=p.jours, piece=piece(p)) for p in body.prorogations],
        interruptions=[Interruption(date=i.date, piece=piece(i)) for i in body.interruptions],
        today=body.date_reference or date.today(),
    )


# ----------------------------------------------------------------------------------------------- référentiels
@router.get("/referentiel")
def referentiel(_user: User = Depends(require("marches.read"))) -> dict[str, Any]:
    return {"versions": referential_versions(), "phases": [{"code": p, "libelle": PHASE_LIBELLES[p]} for p in PHASES],
            "evenements": list(EVENEMENT_TYPES), "projets": {k: v["libelle"] for k, v in PROJET_TYPES.items()},
            "actions_reservees": {k: v["libelle"] for k, v in ACTIONS.items()}, "assistants": list(ASSISTANTS)}


@router.get("/regles")
def list_rules(db: Session = Depends(get_db), _user: User = Depends(require("marches.read"))) -> dict[str, Any]:
    rules = effective_delay_rules(db)
    seuils = effective_thresholds(db)
    pen = effective_penalty_rule(db)
    return {
        "delais": [rule_summary(r) for r in rules.values()],
        "penalites": {**{k: pen.get(k) for k in ("id", "libelle", "categorie", "champ", "base", "taux_jour",
                                                  "taux_usuels", "plafond_pct", "plafond_base", "application",
                                                  "cumul", "statut_validation", "validated_by", "validated_at",
                                                  "note_afi_ref", "commentaire")},
                      "source": source_citation(pen.get("source"))},
        "seuils": {"id": "SEUILS-SIMPLIFIEE", "statut_validation": seuils.get("statut_validation"),
                   "source": source_citation(seuils.get("source")), "origine_valeur": seuils.get("origine_valeur"),
                   "categories": list_categories(seuils), "regles_obligatoires": seuils.get("regles_obligatoires")},
        "versions": referential_versions(),
    }


@router.post("/regles/{regle_id}/valider")
def validate_rule(regle_id: str, body: ValidationRegleIn, db: Session = Depends(get_db),
                  user: User = Depends(require("juridique.validate"))) -> dict[str, Any]:
    rules = effective_delay_rules(db)
    pen_id = effective_penalty_rule(None).get("id", "P-RETARD")
    if regle_id not in rules and regle_id not in ("SEUILS-SIMPLIFIEE", pen_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Règle inconnue")
    if regle_id == pen_id and body.statut == "valide" and not body.note_afi_ref:
        raise HTTPException(422, "La règle de pénalités se valide sur la base de la note AFI "
                                 "(note_afi_ref obligatoire : numéro et date de la note).")
    if body.statut not in STATUTS_VALIDATION:
        raise HTTPException(422, "Statut invalide")
    rule = rules.get(regle_id, {})
    if rule.get("categorie") == "interne" and body.statut == "valide" and not body.note_afi_ref:
        raise HTTPException(422,
                            "Un délai interne ne peut être activé que sur la base d'une note AFI validée "
                            "(note_afi_ref obligatoire).")
    if body.statut == "valide" and rule.get("categorie") == "reglementaire" and not body.article:
        raise HTTPException(422,
                            "Validation d'une règle réglementaire : l'article exact est obligatoire.")
    n = db.execute(select(func.count()).select_from(RegleValidation)
                   .where(RegleValidation.regle_id == regle_id)).scalar_one()
    row = RegleValidation(regle_id=regle_id, statut=body.statut, article=body.article, lien=body.lien,
                          version_texte=body.version_texte, note_afi_ref=body.note_afi_ref,
                          commentaire=body.commentaire, version_regle=n + 2, par=user.id)
    db.add(row)
    db.flush()
    audit.append(db, actor=user.id, role=user.role, module="marches", action="regle.validation",
                 object_type="regle", object_id=regle_id, details=body.model_dump(), commit=False)
    db.commit()
    if regle_id == "SEUILS-SIMPLIFIEE":
        cfg = effective_thresholds(db)
        return {"id": regle_id, "statut_validation": cfg["statut_validation"], "source": source_citation(cfg["source"])}
    if regle_id == pen_id:
        pen = effective_penalty_rule(db)
        return {"id": regle_id, "statut_validation": pen["statut_validation"], "note_afi_ref": pen.get("note_afi_ref"),
                "source": source_citation(pen.get("source"))}
    return rule_summary(effective_delay_rules(db)[regle_id])


@router.get("/jours-feries")
def holidays(annee: int = Query(..., ge=2000, le=2100), _user: User = Depends(require("marches.read"))) -> dict:
    cal = calendar()
    return {"annee": annee, "jours": [h.as_dict() for h in cal.holidays_of_year(annee)],
            "fetes_variables_configurees": annee in cal.years_with_variable_holidays,
            "week_end": sorted(cal.weekend), "statut_week_end": cal.statut_hebdo}


# ----------------------------------------------------------------------------------------------- moteurs
@router.get("/seuils/categories")
def threshold_categories(db: Session = Depends(get_db), _user: User = Depends(require("marches.read"))) -> list:
    return list_categories(effective_thresholds(db))


@router.post("/seuils/verifier")
def check_threshold(body: SeuilIn, db: Session = Depends(get_db),
                    user: User = Depends(require("marches.read"))) -> dict[str, Any]:
    try:
        res = check_simplified(effective_thresholds(db), categorie=body.categorie, montant_ht=body.montant_ht,
                               taux_tva=body.taux_tva, montant_ttc=body.montant_ttc, intitule=body.intitule)
    except ThresholdError as exc:
        raise HTTPException(422, str(exc)) from exc
    audit.append(db, actor=user.id, role=user.role, module="marches", action="calcul.seuil",
                 details={"entrees": body.model_dump(), "position": res.get("position"),
                          "montant_ttc": res.get("montant_ttc")})
    return res


@router.post("/delais/calculer")
def compute(body: DelaiIn, db: Session = Depends(get_db), user: User = Depends(require("marches.read"))) -> dict:
    rules = effective_delay_rules(db)
    rule = rules.get(body.regle_id)
    if rule is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Règle inconnue")
    marche = _get_market(db, body.marche_ref, user) if body.marche_ref else None
    try:
        res = compute_deadline(rule, _deadline_input(body), calendar())
    except DeadlineError as exc:
        raise HTTPException(422, str(exc)) from exc
    calc = CalculEcheance(marche_id=marche.id if marche else None, regle_id=body.regle_id,
                          entrees_json=body.model_dump_json(), resultat_json=json.dumps(res, ensure_ascii=False),
                          empreinte=res["empreinte"], par=user.id)
    db.add(calc)
    db.flush()
    audit.append(db, actor=user.id, role=user.role, module="marches", action="calcul.delai", object_type="calcul",
                 object_id=calc.id, details={"regle": body.regle_id, "echeance": res["echeance"],
                                             "empreinte": res["empreinte"], "marche": body.marche_ref}, commit=False)
    db.commit()
    res["calcul_id"] = calc.id
    return res


@router.post("/evaluation/controle-arithmetique")
def control(body: ControleIn, db: Session = Depends(get_db), user: User = Depends(require("marches.read"))) -> dict:
    estimation = body.estimation_ttc
    if body.marche_ref:
        m = _get_market(db, body.marche_ref, user)
        estimation = estimation or m.estimation_ttc
    params = indicative_params().get("evaluation", {})
    res = arithmetic_control([o.model_dump() for o in body.offres], estimation_ttc=estimation,
                             seuil_anormalement_bas_pct=float(params.get("anormalement_basse_ecart_pct", 20)),
                             tolerance_dt=float(params.get("tolerance_arithmetique_dt", 0.001)),
                             pieces_requises=body.pieces_requises)
    audit.append(db, actor=user.id, role=user.role, module="marches", action="evaluation.controle_arithmetique",
                 object_type="marche", object_id=body.marche_ref,
                 details={"offres": len(body.offres),
                          "signalements": sum(1 for o in res["offres"] if o["anomalies"])})
    return res


@router.get("/dg/tableau-de-bord")
def dashboard(date_reference: date | None = None, db: Session = Depends(get_db),
              user: User = Depends(require("marches.dg.read"))) -> dict[str, Any]:
    today = date_reference or date.today()
    marches = [m for m in db.execute(select(Marche).order_by(Marche.reference)).scalars() if _visible(user, m)]
    projets = db.execute(select(ProjetDocument)).scalars().all()
    _annee, etats = plan_mod.charger_etats(db, today, lambda m: _visible(user, m))
    return build_dashboard(marches, projets, effective_delay_rules(db), calendar(), indicative_params(), today,
                           regle_penalite=effective_penalty_rule(db), plan_etats=etats)


@router.post("/assistant")
def assistant(body: AssistantIn, db: Session = Depends(get_db),
              user: User = Depends(require("marches.read"))) -> dict[str, Any]:
    if body.assistant == "dg" and not user.can("marches.dg.read"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Habilitation manquante : marches.dg.read")
    contexte = body.contexte.model_dump(exclude_none=True) if body.contexte else None
    # Demande d'action (« traite le retard de… ») : confiée à l'agent autonome comme une mission
    mission = mission_api.mission_depuis_le_chat(db, user, assistant=body.assistant, message=body.message,
                                                 lang=body.lang, marche_ref=body.marche_ref, today=body.date_reference)
    if mission is not None:
        return _reponse_mission(db, user, body, mission, contexte)
    # Mode agent (modèle de langage + outils déterministes) ; None : réponse des règles seules
    res = agent_ia.repondre(db, user, assistant=body.assistant, message=body.message, lang=body.lang,
                            marche_ref=body.marche_ref, today=body.date_reference, contexte=contexte)
    trace = res.pop("_trace", None) if res is not None and "_trace" in res else None
    if res is None or trace is not None:
        res = answer(db, user, assistant=body.assistant, message=body.message, lang=body.lang,
                     marche_ref=body.marche_ref, today=body.date_reference, contexte=contexte)
        if trace is not None:
            res["agent"] = trace  # tentative de l'agent, repli sur les règles
    entry = audit.append(
        db, actor=user.id, role=user.role, module="marches",
        action="assistant.refus_action_reservee" if res["refus"] else "assistant.question",
        object_type="assistant", object_id=body.assistant,
        details={"question": scrub(body.message).text, "lang": res["lang"], "intention": res["intention"],
                 "refus": res["refus"], "action": res["donnees"].get("action") if res["refus"] else None,
                 "reprise": res.get("reprise", False),
                 "agent": [e["outil"] for e in res["agent"]["etapes"]] if res.get("agent") else None})
    res["audit_id"] = entry.id
    return res


MESSAGES_MISSION = {
    "fr": "Mission n° {id} confiée à l'agent autonome : il planifie, agit (tâches, projets de courrier, alertes) et "
          "soumet les décisions réservées à l'organe habilité. Suivez ses étapes ci-dessous ou dans l'onglet "
          "« Agent autonome ».",
    "en": "Mission #{id} handed to the autonomous agent: it plans, acts (tasks, draft letters, alerts) and submits "
          "reserved decisions to the authorised body. Follow its steps below or in the « Agent autonome » tab.",
    "ar": "المهمة رقم {id} أُسندت إلى الوكيل المستقل: يخطط وينفذ (مهام، مشاريع مراسلات، تنبيهات) ويعرض القرارات "
          "المحفوظة على الجهة المؤهلة. تابع خطواته أدناه.",
}


def _reponse_mission(db: Session, user: User, body: AssistantIn, m: Any, contexte: dict | None) -> dict[str, Any]:
    lang = m.langue if m.langue in MESSAGES_MISSION else "fr"
    res: dict[str, Any] = {
        "assistant": body.assistant, "lang": lang, "direction": "rtl" if lang == "ar" else "ltr",
        "message": MESSAGES_MISSION[lang].format(id=m.id), "intention": "mission", "refus": False,
        "donnees": {"mission": m.id}, "sources": [], "avertissements": [], "decision": "Décision = humain habilité.",
        "contexte": contexte, "mission": {"id": m.id, "statut": m.statut},
    }
    entry = audit.append(db, actor=user.id, role=user.role, module="marches", action="assistant.mission",
                         object_type="agent_mission", object_id=m.id,
                         details={"question": scrub(body.message).text, "lang": lang})
    res["audit_id"] = entry.id
    return res


# ----------------------------------------------------------------------------------------------- juridique
@router.get("/juridique/recherche")
def legal_search(q: str | None = None, article: str | None = None, version: str | None = None,
                 date_ref: date | None = Query(default=None, alias="date"), rang: int | None = None,
                 theme: str | None = None, inclure_inactifs: bool = False, db: Session = Depends(get_db),
                 user: User = Depends(require("juridique.read"))) -> dict[str, Any]:
    include_inactive = inclure_inactifs and user.can("juridique.validate")
    return legal.search(db, q=q, article=article, version=version, date_ref=date_ref, rang=rang, theme=theme,
                        include_inactive=include_inactive)


@router.get("/juridique/documents")
def legal_documents(db: Session = Depends(get_db), user: User = Depends(require("juridique.read"))) -> list:
    docs = db.execute(select(DocumentJuridique).order_by(DocumentJuridique.rang, DocumentJuridique.id)).scalars()
    return [legal.document_dict(d) for d in docs if d.actif or user.can("juridique.validate")
            or user.can("marches.passation.write")]


@router.get("/juridique/documents/{doc_id}")
def legal_document(doc_id: int, db: Session = Depends(get_db),
                   user: User = Depends(require("juridique.read"))) -> dict[str, Any]:
    doc = db.get(DocumentJuridique, doc_id)
    if doc is None or (not doc.actif and not (user.can("juridique.validate") or user.can("marches.passation.write"))):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document introuvable")
    return legal.document_dict(doc, with_passages=True)


def _can_import(user: User) -> None:
    if not (user.can("juridique.validate") or user.can("marches.passation.write")):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Import réservé au service des marchés et au juriste")


@router.post("/juridique/documents", status_code=201)
def legal_ingest(body: DocumentIn, db: Session = Depends(get_db),
                 user: User = Depends(require("juridique.read"))) -> dict[str, Any]:
    _can_import(user)
    doc, report = legal.ingest(
        db, by=user.id, intitule=body.intitule, reference=body.reference, rang=body.rang, texte=body.texte,
        passages=[p.model_dump() for p in body.passages], statut_cible=body.statut_cible, version=body.version,
        url=body.url, date_texte=body.date_texte, auteur=body.auteur, date_publication=body.date_publication,
        date_entree_vigueur=body.date_entree_vigueur, champ=body.champ)
    audit.append(db, actor=user.id, role=user.role, module="marches", action="juridique.import",
                 object_type="document", object_id=doc.id,
                 details={"reference": body.reference, "rang": body.rang, "empreinte": doc.empreinte, **report},
                 commit=False)
    db.commit()
    return {"document": legal.document_dict(doc), "rapport": report}


@router.post("/juridique/documents/pdf", status_code=201)
async def legal_ingest_pdf(fichier: UploadFile = File(...), intitule: str = Form(...), reference: str = Form(...),
                           rang: int = Form(...), version: str = Form("1"), db: Session = Depends(get_db),
                           user: User = Depends(require("juridique.read"))) -> dict[str, Any]:
    _can_import(user)
    data = await fichier.read()
    if len(data) > 20 * 1024 * 1024:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "PDF trop volumineux (20 Mo max)")
    try:
        pages = legal.pdf_to_pages(data)
    except Exception as exc:  # PDF illisible
        raise HTTPException(422, f"PDF illisible : {exc}") from exc
    doc, report = legal.ingest(db, by=user.id, intitule=intitule, reference=reference, rang=rang, pages=pages,
                               version=version)
    audit.append(db, actor=user.id, role=user.role, module="marches", action="juridique.import_pdf",
                 object_type="document", object_id=doc.id,
                 details={"reference": reference, "pages": len(pages), "empreinte": doc.empreinte, **report},
                 commit=False)
    db.commit()
    return {"document": legal.document_dict(doc), "rapport": report}


@router.post("/documents/analyser")
def analyser_document(fichier: UploadFile | None = File(None), texte: str | None = Form(None),
                      db: Session = Depends(get_db), user: User = Depends(require("marches.read"))) -> dict[str, Any]:
    """Analyse d'un cahier des charges, d'un avis ou d'une offre : extraction par le modèle avec citations
    vérifiées, puis contrôles déterministes. Le document n'est pas conservé ; seule son empreinte est tracée."""
    if fichier is not None and fichier.filename:
        data = fichier.file.read(10 * 1024 * 1024 + 1)
        if len(data) > 10 * 1024 * 1024:
            raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Document trop volumineux (10 Mo max)")
        if data[:5] == b"%PDF-":
            try:
                contenu = analyse_document.texte_pdf(data)
            except Exception as exc:  # PDF illisible
                raise HTTPException(422, f"PDF illisible : {exc}") from exc
        else:
            contenu = data.decode("utf-8", errors="replace")
    else:
        contenu = texte or ""
    if len(contenu.strip()) < 40:
        raise HTTPException(422, "Document vide ou illisible (PDF scanné sans texte ? L'OCR n'est pas pris en charge).")
    res = analyse_document.analyser(db, contenu[:400_000])
    entry = audit.append(db, actor=user.id, role=user.role, module="marches", action="document.analyse",
                 object_type="document", object_id=res["empreinte"][:16],
                 details={"empreinte": res["empreinte"], "caracteres": res["caracteres"], "moteur": res["moteur"],
                          "retenus": [k for k, v in res["champs"].items() if v["statut"] == "retenu"],
                          "ecartes": [k for k, v in res["champs"].items() if v["statut"] == "ecarte"],
                          "consignes_retirees": len(res["consignes_retirees"])})
    res["audit_id"] = entry.id
    return res


@router.post("/juridique/documents/{doc_id}/activer")
def legal_activate(doc_id: int, body: ActivationIn, db: Session = Depends(get_db),
                   user: User = Depends(require("juridique.validate"))) -> dict[str, Any]:
    doc = db.get(DocumentJuridique, doc_id)
    if doc is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Document introuvable")
    try:
        legal.activate(db, doc, by=user.id, statut=body.statut, commentaire=body.commentaire)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    audit.append(db, actor=user.id, role=user.role, module="marches", action="juridique.activation",
                 object_type="document", object_id=doc.id, details={"statut": doc.statut, "actif": doc.actif},
                 commit=False)
    db.commit()
    return legal.document_dict(doc)


# ----------------------------------------------------------------------------------------------- projets
@router.get("/projets")
def list_projects(db: Session = Depends(get_db), user: User = Depends(require("marches.read"))) -> list:
    out = []
    for p in db.execute(select(ProjetDocument).order_by(ProjetDocument.id.desc())).scalars():
        if p.marche is None or _visible(user, p.marche):
            out.append(_projet_dict(p))
    return out


@router.post("/projets/{projet_id}/validation-humaine")
def human_validation(projet_id: int, body: ValidationHumaineIn, db: Session = Depends(get_db),
                     user: User = Depends(require("validation.human"))) -> dict[str, Any]:
    p = db.get(ProjetDocument, projet_id)
    if p is None or (p.marche is not None and not _visible(user, p.marche)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Projet introuvable")
    roles = PROJET_TYPES.get(p.type, {}).get("roles", [])
    if user.role not in roles:
        audit.append(db, actor=user.id, role=user.role, module="marches", action="validation_humaine.refusee",
                     object_type="projet", object_id=p.id, details={"roles_habilites": roles})
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            f"Votre rôle n'est pas l'organe habilité pour ce document ({p.organe_habilite}).")
    db.add(ValidationHumaine(projet_id=p.id, user_id=user.id, role=user.role, decision=body.decision,
                             commentaire=body.commentaire))
    p.statut = (f"validé par l'organe habilité ({user.role}) — validation humaine enregistrée"
                if body.decision == "valide" else f"projet — à revoir ({user.role})")
    audit.append(db, actor=user.id, role=user.role, module="marches", action="validation_humaine",
                 object_type="projet", object_id=p.id, details=body.model_dump(), commit=False)
    db.commit()
    db.refresh(p)
    return _projet_dict(p)


@router.post("/evenements/{event_id}/valider-piece")
def validate_piece(event_id: int, db: Session = Depends(get_db),
                   user: User = Depends(require("validation.human"))) -> dict[str, Any]:
    ev = db.get(MarcheEvenement, event_id)
    if ev is None or not _visible(user, ev.marche):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Événement introuvable")
    if not ev.piece_reference or not ev.piece_date:
        raise HTTPException(422, "Aucune pièce datée à valider")
    ev.piece_validee = True
    ev.piece_validee_par = user.id
    audit.append(db, actor=user.id, role=user.role, module="marches", action="piece.validation",
                 object_type="evenement", object_id=ev.id,
                 details={"marche": ev.marche.reference, "type": ev.type, "piece": ev.piece_reference}, commit=False)
    db.commit()
    return event_dict(ev)


# ----------------------------------------------------------------------------------------------- plan prévisionnel
@router.get("/plan")
def plan_previsionnel(annee: int | None = Query(default=None, ge=2000, le=2100), date_reference: date | None = None,
                      db: Session = Depends(get_db), user: User = Depends(require("marches.read"))) -> dict[str, Any]:
    today = date_reference or date.today()
    an, etats = plan_mod.charger_etats(db, today, lambda m: _visible(user, m), annee)
    seuil = int(indicative_params().get("dg", {}).get("plan_glissement_alerte_jours", 30))
    return {
        "annee": an, "annees": plan_mod.annees(db), "date_reference": today.isoformat(),
        "jalons": [{"code": j, "libelle": JALONS_PLAN_LIBELLES[j]} for j in JALONS_PLAN],
        "lignes": etats, "synthese": plan_mod.synthese(etats, today, seuil) if etats else None,
        "avertissement": ("Jalons prévus au mois près (plan officiel). Glissement calculé à la fin du mois prévu ; "
                          "sans avancement enregistré, la ligne est « à renseigner ». Aide au pilotage — "
                          "Décision = humain habilité."),
    }


def _plan_ligne(db: Session, ligne_id: int) -> PlanLigne:
    ligne = db.get(PlanLigne, ligne_id)
    if ligne is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Ligne du plan introuvable")
    return ligne


@router.post("/plan/{ligne_id}/jalons", status_code=201)
def plan_record_milestone(ligne_id: int, body: JalonPlanIn, db: Session = Depends(get_db),
                          user: User = Depends(require("marches.passation.write"))) -> dict[str, Any]:
    """Enregistre la date réelle d'un jalon du plan, avec sa pièce (fait constaté, pas une décision)."""
    if body.jalon not in JALONS_PLAN:
        raise HTTPException(422, f"Jalon inconnu : {body.jalon}")
    ligne = _plan_ligne(db, ligne_id)
    realises = json.loads(ligne.jalons_realises_json or "{}")
    avant = realises.get(body.jalon)
    realises[body.jalon] = {"date": body.date.isoformat(), "piece": body.piece_reference, "par": user.id,
                            "commentaire": body.commentaire, "origine": "saisie du service des marchés"}
    ligne.jalons_realises_json = json.dumps(realises, ensure_ascii=False)
    audit.append(db, actor=user.id, role=user.role, module="marches", action="plan.jalon",
                 object_type="plan_ligne", object_id=f"{ligne.annee}-{ligne.numero}",
                 details={"jalon": body.jalon, "date": body.date.isoformat(), "piece": body.piece_reference,
                          "remplace": avant}, commit=False)
    db.commit()
    return plan_mod.etat_ligne(ligne, date.today(), ligne.marche is None or _visible(user, ligne.marche))


@router.post("/plan/{ligne_id}/marche")
def plan_link_market(ligne_id: int, body: LienPlanIn, db: Session = Depends(get_db),
                     user: User = Depends(require("marches.passation.write"))) -> dict[str, Any]:
    """Lie (ou délie) une ligne du plan à un marché suivi : son avancement sera dérivé du marché."""
    ligne = _plan_ligne(db, ligne_id)
    m = _get_market(db, body.marche_ref, user) if body.marche_ref else None
    ligne.marche_id = m.id if m else None
    db.flush()
    db.refresh(ligne)
    audit.append(db, actor=user.id, role=user.role, module="marches", action="plan.lien_marche",
                 object_type="plan_ligne", object_id=f"{ligne.annee}-{ligne.numero}",
                 details={"marche": m.reference if m else None}, commit=False)
    db.commit()
    return plan_mod.etat_ligne(ligne, date.today(), True)


# ----------------------------------------------------------------------------------------------- marchés
@router.get("")
def list_markets(date_reference: date | None = None, db: Session = Depends(get_db),
                 user: User = Depends(require("marches.read"))) -> list[dict[str, Any]]:
    today = date_reference or date.today()
    rules, cal = effective_delay_rules(db), calendar()
    out = []
    for m in db.execute(select(Marche).order_by(Marche.reference)).scalars():
        if not _visible(user, m):
            continue
        dls = market_deadlines(m, rules, cal, today)
        worst = min((d["alerte"]["niveau"] for d in dls if d["alerte"]["niveau"]),
                    key=lambda n: ["escalade", "depassement", "echeance", "rappel", "dans_les_delais",
                                   "suspendu"].index(n), default=None)
        out.append({**_market_summary(m), "alerte_max": worst, "nb_echeances": len(dls)})
    return out


@router.post("", status_code=201)
def create_market(body: MarcheIn, db: Session = Depends(get_db),
                  user: User = Depends(require("marches.passation.write"))) -> dict[str, Any]:
    if body.phase not in PHASES:
        raise HTTPException(422, "Phase inconnue")
    if db.execute(select(Marche).where(Marche.reference == body.reference)).scalar_one_or_none():
        raise HTTPException(status.HTTP_409_CONFLICT, "Référence déjà utilisée")
    m = Marche(**body.model_dump())
    if not user.sees_marche(m.reference, m.direction, m.confidentialite):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Marché hors de votre périmètre (direction/confidentialité)")
    db.add(m)
    db.flush()
    audit.append(db, actor=user.id, role=user.role, module="marches", action="marche.creation",
                 object_type="marche", object_id=m.reference, details=body.model_dump(), commit=False)
    db.commit()
    return _market_summary(m)


@router.get("/{ref}")
def market_detail(ref: str, date_reference: date | None = None, db: Session = Depends(get_db),
                  user: User = Depends(require("marches.read"))) -> dict[str, Any]:
    m = _get_market(db, ref, user)
    today = date_reference or date.today()
    rules, cal = effective_delay_rules(db), calendar()
    return {
        **_market_summary(m),
        "phases": [{"code": p, "libelle": PHASE_LIBELLES[p], "atteinte": PHASES.index(p) <= PHASES.index(m.phase)}
                   for p in PHASES],
        "evenements": [event_dict(e) for e in m.evenements],
        "echeances": market_deadlines(m, rules, cal, today),
        "contrat": contract_status(m, rules, cal, today, effective_penalty_rule(db)),
        "avenants": avenants_summary(m),
        "projets": [_projet_dict(p) for p in m.projets],
        "date_reference": today.isoformat(),
    }


@router.get("/{ref}/calculs")
def market_calculations(ref: str, db: Session = Depends(get_db),
                        user: User = Depends(require("marches.read"))) -> list[dict[str, Any]]:
    m = _get_market(db, ref, user)
    rows = db.execute(select(CalculEcheance).where(CalculEcheance.marche_id == m.id)
                      .order_by(CalculEcheance.id.desc())).scalars()
    return [{"id": c.id, "regle_id": c.regle_id, "le": c.le.isoformat(), "par": c.par, "empreinte": c.empreinte,
             "echeance": json.loads(c.resultat_json).get("echeance")} for c in rows]


@router.post("/{ref}/evenements", status_code=201)
def add_event(ref: str, body: EvenementIn, db: Session = Depends(get_db),
              user: User = Depends(current_user)) -> dict[str, Any]:
    if not (user.can("marches.suivi.write") or user.can("marches.passation.write")):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Habilitation manquante : saisie d'événements")
    m = _get_market(db, ref, user)
    if body.type not in EVENEMENT_TYPES:
        raise HTTPException(422, f"Type d'événement inconnu : {body.type}")
    if body.type in EVENEMENTS_PASSATION and not user.can("marches.passation.write"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Événement de procédure réservé au service des marchés")
    if body.type not in EVENEMENTS_PASSATION and not user.can("marches.suivi.write"):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Événement d'exécution réservé au suivi")
    if body.type in PIECE_OBLIGATOIRE and not (body.piece_reference and body.piece_date):
        raise HTTPException(422,
                            "Toute suspension, reprise, prorogation ou interruption doit être fondée sur une pièce "
                            "datée (piece_reference + piece_date).")
    if body.type == "prorogation" and not body.jours:
        raise HTTPException(422, "Prorogation : nombre de jours requis")
    if body.type == "suspension" and body.date_fin and body.date_fin < body.date:
        raise HTTPException(422, "La reprise précède le début de la suspension")
    avertissements = []
    validee = bool(body.piece_validee and user.can("validation.human") and body.piece_reference)
    if body.piece_validee and not validee:
        avertissements.append("Pièce enregistrée NON validée : la validation relève d'un humain habilité "
                              "(POST /api/marches/evenements/{id}/valider-piece).")
    if body.type == "changement_phase":
        if body.phase not in PHASES:
            raise HTTPException(422, "Phase cible inconnue")
        m.phase = body.phase
    ev = MarcheEvenement(marche_id=m.id, type=body.type, date=body.date, date_fin=body.date_fin, jours=body.jours,
                         montant=body.montant, piece_reference=body.piece_reference, piece_date=body.piece_date,
                         piece_validee=validee, piece_validee_par=user.id if validee else None,
                         commentaire=body.commentaire, cree_par=user.id)
    db.add(ev)
    if body.type == "paiement" and body.montant:
        m.montant_paye = (m.montant_paye or 0) + body.montant  # fait constaté (paiement effectué hors assistant)
    db.flush()
    audit.append(db, actor=user.id, role=user.role, module="marches", action="evenement.ajout",
                 object_type="marche", object_id=m.reference,
                 details={"evenement_id": ev.id, **body.model_dump(), "piece_validee_effective": validee},
                 commit=False)
    db.commit()
    db.refresh(m)
    return {"evenement": event_dict(ev), "avertissements": avertissements,
            "echeances": market_deadlines(m, effective_delay_rules(db), calendar(), date.today())}


@router.post("/{ref}/projets", status_code=201)
def create_project(ref: str, body: ProjetIn, db: Session = Depends(get_db),
                   user: User = Depends(current_user)) -> dict[str, Any]:
    if not (user.can("marches.passation.write") or user.can("marches.suivi.write")):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Habilitation manquante : préparation de projets")
    m = _get_market(db, ref, user)
    titre, contenu = draft_content(body.type, m)
    if body.contenu:
        contenu = contenu.split("\n", 1)[0] + "\n\n" + body.contenu
    p = ProjetDocument(marche_id=m.id, type=body.type, titre=titre, contenu=contenu,
                       statut=statut_initial(body.type), organe_habilite=PROJET_TYPES[body.type]["organe"],
                       cree_par=user.id)
    db.add(p)
    db.flush()
    audit.append(db, actor=user.id, role=user.role, module="marches", action="projet.creation",
                 object_type="projet", object_id=p.id, details={"marche": m.reference, "type": body.type},
                 commit=False)
    db.commit()
    db.refresh(p)
    return _projet_dict(p)


@router.post("/{ref}/actions-reservees/{action}", status_code=403)
def reserved_action(ref: str, action: str, db: Session = Depends(get_db),
                    user: User = Depends(require("marches.read"))) -> dict[str, Any]:
    """N'exécute JAMAIS l'action : refus explicite et traçable (éliminer, attribuer, signer, notifier, payer…)."""
    meta = ACTIONS.get(action, {"libelle": action, "organe": "organe habilité", "projet": "fiche"})
    audit.append(db, actor=user.id, role=user.role, module="marches", action="action_reservee.refus",
                 object_type="marche", object_id=ref, details={"action": action})
    raise HTTPException(status.HTTP_403_FORBIDDEN, {
        "refus": True, "action": action,
        "message": f"Action réservée : {meta['libelle']}. Elle relève de : {meta['organe']}. "
                   f"L'assistant peut seulement préparer un projet ({meta['projet']}).",
        "decision": "Décision = humain habilité.",
    })
