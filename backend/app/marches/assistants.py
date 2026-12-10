"""Les trois assistants internes (Passation, Suivi, Direction Générale) — routage déterministe vers les moteurs.

Ordre de traitement d'un message :
1. garde-fou des décisions réservées (refus + proposition de projet, journalisé) ;
2. question juridique → recherche dans le référentiel (article, version, lien ou « à confirmer ») ;
3. intention propre à l'assistant (seuils, délais, état d'un marché, tableau de bord) ;
4. à défaut, aide contextuelle.
Aucun fait n'est produit par un modèle génératif.
"""
from __future__ import annotations

import re
from datetime import date
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import audit
from ..core.rbac import User
from ..core.textnorm import normalize, numbers_in
from . import guard, legal
from . import plan as plan_mod
from .dashboard import build_dashboard
from .deadlines import DeadlineError, DeadlineInput, compute_deadline
from .i18n import ACTIONS_LIBELLES, ALERTES, STATUTS_PLAN, T, detect, key
from .models import PHASE_LIBELLES, Marche, ProjetDocument
from .projets import TYPES as PROJET_TYPES
from .projets import draft_content, statut_initial
from .rules import (calendar, effective_delay_rules, effective_penalty_rule, effective_thresholds, indicative_params,
                    rule_summary, source_citation)
from .suivi import avenants_summary, contract_status, market_deadlines, penalty_estimate
from .thresholds import ThresholdError, check_simplified, fmt_dt

ASSISTANTS = ("passation", "suivi", "dg")

_REF = re.compile(r"\b((?:ao|cs|ac|mc)-\d{4}-\d{1,4})\b", re.IGNORECASE)
_DATE = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b|\b(\d{4})-(\d{2})-(\d{2})\b")
_LEGAL = re.compile(r"\b(article|art|texte|decret|loi|juridique|source|jort|ccag|onmp|haicop|reglementation)\b|"
                    r"(فصل|الفصل|قانون|امر|نص|الترتيب|9anoun|fasl)")
_SEUIL = re.compile(r"\b(seuil|seuils|procedure|simplifiee|commission|ttc|ht|montant|eligib\w*|plafond|"
                    r"tva)\b|(عتبه|اجراء|مبسط|لجنه|مبلغ|سقف|seuil|procedure)")
_PROJET = re.compile(r"\b(prepare\w*|redige\w*|brouillon|projet d|trame)\b|(حضر|اعداد مشروع|7adher|7adharli)")
# Verbe explicite de préparation : seul déclencheur de la création (persistée, auditée) d'un projet depuis le chat.
_PREPARE = re.compile(r"\b(prepare\w*|redige\w*|elabore\w*)\b|(حضر|اعداد|7adher|7adharli|7adhar)")
# Mention explicite d'un délai : prioritaire sur les mots du domaine « seuils » (ex. « commission »).
_DELAI = re.compile(r"\b(delai|delais|duree|combien de jours|echeance)\b|(اجل|اجال|مده|ajal|9adech men nhar)")
_PROJET_TYPES_KW: list[tuple[str, re.Pattern[str]]] = [
    ("pv_ouverture", re.compile(r"\bpv\b|proces.verbal|ouverture des plis|محضر|فتح العروض")),
    ("rapport_evaluation", re.compile(r"rapport|evaluation|تقرير|تقييم")),
    ("avis_commission", re.compile(r"commission de controle|transmission|احاله")),
    ("avis_appel_offres", re.compile(r"avis d.appel|appel a la concurrence|appel d.offres|طلب عروض|اعلان")),
    ("courrier", re.compile(r"courrier|lettre|مراسله|مكتوب")),
    ("fiche", re.compile(r"fiche|synthese|ملخص|بطاقه")),
]

_CATEGORIES_KW: list[tuple[str, re.Pattern[str]]] = [
    ("etudes_fournitures_informatiques", re.compile(r"informatique|logiciel|ordinateur|اعلامي|معلوماتي|informatik")),
    ("etudes_specifiques", re.compile(r"etudes? specifiques?|دراسه خصوصيه|دراسات خصوصيه")),
    ("etudes_autres", re.compile(r"\betudes?\b|دراسه|دراسات|dirasa")),
    ("fournitures_services_autres", re.compile(r"fournitures?|services?|\bbiens?\b|اقتناء|تزود|خدمات|مواد")),
]

_PENALITE = re.compile(r"\b(penalites?|penalty|penalties|amendes? de retard)\b|"
                       r"(غرامات|غرامه|خطايا|خطيه|khtaya|khtiya|5taya|5tiya|ghramet|ghrama)")
_TAUX = re.compile(r"\b1\s*/\s*(\d{2,5})\b")
_JOURS = re.compile(r"\b(\d{1,4})\s*(?:j|jrs?|jours?|days?|nhar|nhara|يوم|يوما|ايام)(?!\w)")
_MILLIONS = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:millions?|mdt|مليون|malyoun|melyoun)\b")
_PLAN = re.compile(r"\b(plan previsionnel|plan annuel|plan de passation|plan des marches|plan 20\d\d|gliss\w*)\b|"
                   r"(المخطط التقديري|مخطط الصفقات|المخطط السنوي|البرنامج التقديري)")

_RULE_KW: list[tuple[str, re.Pattern[str]]] = [
    ("D-REGLEMENT-DEF", re.compile(r"reglement definitif|decompte final|reception definitive|التسويه النهائيه|الختم النهائي")),
    ("D-CCM-AVIS", re.compile(r"commission de controle|avis de la commission|لجنه المراقبه|راي اللجنه")),
    ("D-COMM-EXAMEN", re.compile(r"examen|pieces completes|دراسه الملف")),
    ("D-SIMPL-CONVOC", re.compile(r"convocation|convoquer|استدعاء|دعوه اللجنه")),
    ("D-DECOMPTE-TRAVAUX", re.compile(r"decompte provisoire|situation de travaux|decompte|الكشف الوقتي|كشف")),
    ("D-CONSTAT-FS", re.compile(r"livraison|constatation|معاينه|التسليم")),
    ("D-NOTIF-MOTIFS", re.compile(r"motifs|empechant|اسباب")),
    ("D-MANDATEMENT", re.compile(r"mandatement|mandater|الاذن بالدفع|اذن بالصرف")),
    ("D-PAIEMENT", re.compile(r"paiement|payer|خلاص|الدفع|khlas")),
    ("D-INT-RAPPORT-EVAL", re.compile(r"rapport d'?evaluation|تقرير التقييم")),
]


def _parse_date(text: str) -> date | None:
    m = _DATE.search(text)
    if not m:
        return None
    try:
        if m.group(1):
            return date(int(m.group(3)), int(m.group(2)), int(m.group(1)))
        return date(int(m.group(4)), int(m.group(5)), int(m.group(6)))
    except ValueError:
        return None


def _parse_amount(text: str) -> tuple[float | None, float | None, bool]:
    """Renvoie (montant, taux_tva, est_ht) à partir du texte normalisé."""
    cleaned = _REF.sub(" ", _DATE.sub(" ", text))
    tva = None
    mt = re.search(r"(?:tva|ض ق م|القيمه المضافه)\D{0,12}(\d{1,2}(?:[.,]\d+)?)\s*%|(\d{1,2}(?:[.,]\d+)?)\s*%", cleaned)
    if mt:
        tva = float((mt.group(1) or mt.group(2)).replace(",", "."))
        cleaned = cleaned[:mt.start()] + " " + cleaned[mt.end():]
    nums = [n for n in numbers_in(cleaned) if n >= 100]
    amount = max(nums) if nums else None
    if amount is not None and re.search(r"\b(mille|alf|الف)\b", cleaned) and amount < 100000:
        amount *= 1000
    est_ht = bool(re.search(r"\bht\b|hors tax|دون اعتبار", cleaned))
    return amount, tva, est_ht


def _category(text: str) -> str | None:
    for code, _ in _CATEGORIES_KW:
        if code in text:
            return code
    for code, pattern in _CATEGORIES_KW:
        if pattern.search(text):
            return code
    return None


def _source_line(t: dict[str, str], src: dict[str, Any]) -> str:
    art = src.get("article") or t["a_confirmer"]
    if art.startswith("article à confirmer"):
        art = t["a_confirmer"]
    return f"- {src.get('texte')} — {art} — {src.get('version')} — {src.get('lien')}"


def _visible_markets(db: Session, user: User) -> list[Marche]:
    rows = db.execute(select(Marche).order_by(Marche.reference)).scalars().all()
    return [m for m in rows if user.sees_marche(m.reference, m.direction, m.confidentialite)]


def answer(db: Session, user: User, *, assistant: str, message: str, lang: str | None = None,
           marche_ref: str | None = None, today: date | None = None) -> dict[str, Any]:
    today = today or date.today()
    language, script = detect(message, lang)
    k = key(language, script)
    t = T[k]
    norm = normalize(message)
    out: dict[str, Any] = {
        "assistant": assistant, "lang": language, "script": script,
        "direction": "rtl" if script == "arab" else "ltr",
        "refus": False, "intention": None, "sources": [], "donnees": {}, "avertissements": [],
        "decision": t["decision"],
    }
    lines: list[str] = []

    # 1. Décisions réservées
    g = guard.check(message)
    if g.interdit:
        action_lbl = (ACTIONS_LIBELLES.get(k) or {}).get(g.action, g.libelle) if k != "fr" else g.libelle
        projet_lbl = PROJET_TYPES.get(g.projet_propose or "fiche", {}).get("libelle", g.projet_propose)
        out.update(refus=True, intention="action_reservee",
                   donnees={"action": g.action, "organe_habilite": g.organe, "projet_propose": g.projet_propose,
                            "motif_detecte": g.motif_detecte})
        lines.append(t["refus"].format(action=action_lbl, organe=g.organe, projet=projet_lbl))
        lines.append(t["decision"])
        out["message"] = "\n".join(lines)
        return out

    rules = effective_delay_rules(db)
    cal = calendar()

    # 2. Question juridique explicite
    if _LEGAL.search(norm) and not _REF.search(norm):
        res = legal.search(db, q=message, limit=5)
        out["intention"] = "recherche_juridique"
        out["donnees"] = {"resultats": res["resultats"], "conflits": res["conflits"]}
        if res["resultats"]:
            lines.append(t["sources"])
            for r in res["resultats"]:
                art = t["a_confirmer"] if r["article"].startswith("article à confirmer") else r["article"]
                lines.append(f"- [{r['rang_libelle']}] {r['document']} — {art} — {r['version']} — {r['lien']}")
                lines.append(f"  « {r['extrait'][:220]} »")
                out["sources"].append(r)
        else:
            lines.append(t["aucune_source"])
        for c in res["conflits"]:
            lines.append(t["conflit"].format(cle=c["cle"]))
        if res["validation_humaine_requise"]:
            out["avertissements"].append("Validation humaine requise (article non confirmé ou conflit de sources).")
        return _finish(out, lines, t, k)

    ref_match = _REF.search(norm) or (_REF.search(marche_ref.lower()) if marche_ref else None)
    visibles = _visible_markets(db, user)

    # 3a-bis. Préparation explicite d'un projet de document pour un marché identifié
    projet_type = next((code for code, p in _PROJET_TYPES_KW if p.search(norm)), None)
    if ref_match and projet_type and _PREPARE.search(norm):
        ref = ref_match.group(1).upper()
        m = next((x for x in visibles if x.reference.upper() == ref), None)
        out["intention"] = "projet"
        if m is None:
            lines.append(t["marche_inconnu"].format(ref=ref))
            return _finish(out, lines, t, k)
        if not (user.can("marches.passation.write") or user.can("marches.suivi.write")):
            out["avertissements"].append("Préparation de projets réservée au service des marchés et aux directions "
                                         "chargées du suivi.")
            lines.append(t["projet"].format(types=", ".join(PROJET_TYPES)))
            return _finish(out, lines, t, k)
        titre, contenu = draft_content(projet_type, m)
        p = ProjetDocument(marche_id=m.id, type=projet_type, titre=titre, contenu=contenu,
                           statut=statut_initial(projet_type), organe_habilite=PROJET_TYPES[projet_type]["organe"],
                           cree_par=user.id)
        db.add(p)
        db.flush()
        audit.append(db, actor=user.id, role=user.role, module="marches", action="projet.creation",
                     object_type="projet", object_id=p.id,
                     details={"marche": m.reference, "type": projet_type, "via": "assistant"}, commit=False)
        db.commit()
        out["donnees"] = {"projet": {"id": p.id, "type": projet_type, "titre": titre, "statut": p.statut,
                                     "organe_habilite": p.organe_habilite, "marche": m.reference}}
        lines.append(t["projet_cree"].format(titre=titre, id=p.id, statut=p.statut, organe=p.organe_habilite))
        return _finish(out, lines, t, k)

    # 3b. État d'un marché (suivi / DG / passation)
    if ref_match:
        ref = ref_match.group(1).upper()
        m = next((x for x in visibles if x.reference.upper() == ref), None)
        out["intention"] = "etat_marche"
        if m is None:
            lines.append(t["marche_inconnu"].format(ref=ref))
            return _finish(out, lines, t, k)
        lines.append(t["marche"].format(ref=m.reference, objet=m.objet, phase=PHASE_LIBELLES.get(m.phase, m.phase)))
        deadlines = market_deadlines(m, rules, cal, today)
        for d in deadlines:
            lbl = d["regle"]["libelle"]
            if d["echeance"]:
                lines.append(t["delai"].format(libelle=lbl, echeance=_fr_date(d["echeance"]),
                                               alerte=ALERTES[k].get(d["alerte"]["niveau"], "—")))
            else:
                lines.append(t["delai_suspendu"].format(libelle=lbl))
            out["avertissements"].extend(d["avertissements"])
            out["sources"].append({"regle": d["regle"]["id"], **d["source"]})
        cs = contract_status(m, rules, cal, today, effective_penalty_rule(db))
        av = avenants_summary(m)
        out["donnees"] = {"reference": m.reference, "echeances": deadlines, "contrat": cs, "avenants": av}
        if cs and cs["retard_jours"]:
            pen = cs["penalites"]
            lines.append(f"- Retard : {cs['retard_jours']} j — pénalités estimées : "
                         f"{fmt_dt(pen['montant']) if pen.get('montant') is not None else '—'} ({pen['base_calcul']})")
            out["avertissements"].extend(pen.get("avertissements") or [])
            regle_pen = effective_penalty_rule(db)
            out["sources"].append({"regle": regle_pen.get("id", "P-RETARD"),
                                   **source_citation(regle_pen.get("source"))})
        if av["nombre"]:
            lines.append(f"- Avenants : {av['nombre']} — cumul {av['cumul_pct_montant_initial']} % ({av['base_calcul']})")
        if out["sources"]:
            lines.append(t["sources"])
            seen = set()
            for s in out["sources"]:
                line = _source_line(t, s)
                if line not in seen:
                    seen.add(line)
                    lines.append(line)
        return _finish(out, lines, t, k)

    # 3b-bis. Pénalités de retard : règle de la note AFI, et estimation si les trois données sont fournies
    if _PENALITE.search(norm):
        _penalty_answer(db, norm, t, out, lines)
        return _finish(out, lines, t, k)

    # 3b-ter. Plan prévisionnel de passation : avancement et glissements
    if _PLAN.search(norm):
        _plan_answer(db, user, today, t, k, out, lines)
        return _finish(out, lines, t, k)

    # 3c. Calcul d'un délai à partir d'une date
    rule_id = next((rid for rid, p in _RULE_KW if p.search(norm)), None)
    d0 = _parse_date(message)
    if rule_id and d0 and assistant in ("suivi", "passation", "dg"):
        rule = rules[rule_id]
        variante = "cas_particulier" if rule_id == "D-MANDATEMENT" and re.search(r"45|particulier", norm) else None
        try:
            res = compute_deadline(rule, DeadlineInput(fait_generateur=d0, variante=variante, today=today), cal)
        except DeadlineError as exc:
            lines.append(str(exc))
            return _finish(out, lines, t, k)
        out["intention"] = "calcul_delai"
        out["donnees"] = res
        out["avertissements"].extend(res["avertissements"])
        out["sources"].append({"regle": rule_id, **res["source"]})
        lines.append(t["delai"].format(libelle=rule["libelle"], echeance=_fr_date(res["echeance"]),
                                       alerte=ALERTES[k].get(res["alerte"]["niveau"], "—")))
        lines.extend(f"  · {s}" for s in res["trace"])
        lines.append(t["sources"])
        lines.append(_source_line(t, res["source"]))
        return _finish(out, lines, t, k)

    # 3c-bis. Question sur une règle de délai sans date : description sourcée de la règle
    if rule_id and not d0 and assistant in ("suivi", "passation") and (not _SEUIL.search(norm)
                                                                       or _DELAI.search(norm)):
        rule = rules[rule_id]
        out["intention"] = "description_regle"
        out["donnees"] = {"regle": rule_summary(rule)}
        sens = "avant" if rule.get("sens") == "avant" else "après"
        lines.append(f"{rule['libelle']} : {rule.get('duree') or 'durée contractuelle'} jours "
                     f"{rule.get('type_jours')} {sens} « {rule.get('fait_generateur')} » "
                     f"[{rule.get('categorie')}, statut : {rule.get('statut_validation')}].")
        if rule.get("variantes"):
            for v in rule["variantes"].values():
                lines.append(f"- Variante : {v.get('libelle')} — {v.get('duree')} jours.")
        lines.append(f"- Pièce justificative : {rule.get('piece_justificative')} ; responsable : {rule.get('responsable')}.")
        if rule.get("statut_validation") != "valide":
            out["avertissements"].append(
                f"Règle {rule_id} au statut « {rule.get('statut_validation')} » : valeur issue du cadrage, "
                "article à confirmer par l'administrateur juridique.")
        out["sources"].append({"regle": rule_id, **source_citation(rule.get("source"))})
        lines.append(t["sources"])
        lines.append(_source_line(t, source_citation(rule.get("source"))))
        return _finish(out, lines, t, k)

    # 3a. Assistant Direction Générale
    if assistant == "dg":
        projets = db.execute(select(ProjetDocument)).scalars().all()
        _an, etats = plan_mod.charger_etats(db, today, lambda x: user.sees_marche(x.reference, x.direction,
                                                                                  x.confidentialite))
        dash = build_dashboard(visibles, projets, rules, cal, indicative_params(), today,
                               regle_penalite=effective_penalty_rule(db), plan_etats=etats)
        mt = dash["montants"]
        out["intention"] = "tableau_de_bord"
        out["donnees"] = dash
        lines.append(t["dg"].format(
            n=dash["portefeuille"]["nombre_marches"], eng=fmt_dt(mt["engage"]), paye=fmt_dt(mt["paye"]),
            taux=f"{mt['taux_paiement_pct']} %" if mt["taux_paiement_pct"] is not None else "—",
            nret=len(dash["retards"]), nrisk=len(dash["risques"]), ndec=len(dash["decisions_attendues"])))
        pp = dash.get("plan_previsionnel")
        if pp:
            lines.append(t["plan_dg"].format(annee=pp["annee"], g=pp["par_statut"]["en_glissement"],
                                             r=pp["par_statut"]["non_renseigne"], n=pp["nombre_lignes"]))
        for r in dash["risques"][:5]:
            lines.append(f"- [{r['niveau']}] {r['reference']} : {r['description']}")
        for d in dash["decisions_attendues"][:5]:
            lines.append(f"- {d.get('reference') or ''} {d['type']} → {d['organe_habilite']}")
        return _finish(out, lines, t, k)

    # 3d. Seuils / procédure (passation)
    if assistant == "passation" and (_SEUIL.search(norm) or _category(norm)):
        cfg = effective_thresholds(db)
        amount, tva, est_ht = _parse_amount(norm)
        cat = _category(norm)
        out["intention"] = "verification_seuil"
        if cat is None:
            liste = ", ".join(f"{c['libelle']} ({c['code']})" for c in cfg["categories"])
            lines.append(t["categorie_requise"].format(liste=liste))
            return _finish(out, lines, t, k)
        if amount is None:
            lines.append(t["montant_requis"])
            return _finish(out, lines, t, k)
        try:
            res = check_simplified(cfg, categorie=cat,
                                   montant_ht=amount if est_ht else None, taux_tva=tva if est_ht else None,
                                   montant_ttc=None if est_ht else amount)
        except ThresholdError as exc:
            lines.append(str(exc))
            return _finish(out, lines, t, k)
        res["avertissements"].insert(0, "Catégorie déduite de votre déclaration (pas de l'intitulé du marché) : "
                                        "à confirmer sur la base du dossier.")
        out["donnees"] = res
        out["avertissements"].extend(res["avertissements"])
        out["sources"].append(res["source"])
        lines.append(t["seuil"].format(ttc=res["montant_ttc_affiche"], categorie=res["categorie"]["libelle"],
                                       conclusion=res["conclusion"], commission=res["commission_competente"]))
        for r in res["regles_obligatoires"]:
            lines.append(f"- {r['texte']}")
        lines.append(t["sources"])
        lines.append(_source_line(t, res["source"]))
        return _finish(out, lines, t, k)

    # 3e. Demande de projet
    if _PROJET.search(norm):
        out["intention"] = "projet"
        lines.append(t["projet"].format(types=", ".join(PROJET_TYPES)))
        return _finish(out, lines, t, k)

    # 3f. Suivi sans référence : marchés de mon périmètre avec alertes
    if assistant == "suivi":
        out["intention"] = "alertes_perimetre"
        alerts = []
        for m in visibles:
            for d in market_deadlines(m, rules, cal, today):
                if d["alerte"]["niveau"] in ("rappel", "echeance", "depassement", "escalade"):
                    alerts.append((m, d))
        for m, d in alerts:
            lines.append(f"- {m.reference} — " + t["delai"].format(
                libelle=d["regle"]["libelle"], echeance=_fr_date(d["echeance"]),
                alerte=ALERTES[k].get(d["alerte"]["niveau"], "—")))
        out["donnees"] = {"alertes": [{"reference": m.reference, "regle": d["regle"]["id"], "echeance": d["echeance"],
                                       "alerte": d["alerte"]} for m, d in alerts]}
        if not alerts:
            lines.append(t["aide_suivi"])
        return _finish(out, lines, t, k)

    out["intention"] = "aide"
    lines.append(t[f"aide_{assistant}"])
    return _finish(out, lines, t, k)


def _penalty_answer(db: Session, norm: str, t: dict[str, str], out: dict[str, Any], lines: list[str]) -> None:
    """Règle P-RETARD (note AFI) ; estimation déterministe si jours, taux 1/N et montant HT sont donnés."""
    regle = effective_penalty_rule(db)
    src = {"regle": regle.get("id", "P-RETARD"), **source_citation(regle.get("source"))}
    out["intention"] = "penalites"
    m_taux = _TAUX.search(norm)
    m_jours = _JOURS.search(_TAUX.sub(" ", norm))
    cleaned = _JOURS.sub(" ", _TAUX.sub(" ", norm))
    m_mil = _MILLIONS.search(cleaned)
    amounts = [n for n in numbers_in(cleaned) if n >= 1000]
    amount = float(m_mil.group(1).replace(",", ".")) * 1_000_000 if m_mil else (max(amounts) if amounts else None)
    taux_lbl = f"1/{m_taux.group(1)}" if m_taux else " ; ".join(regle.get("taux_usuels") or [])
    lines.append(t["penalite_regle"].format(taux=taux_lbl, plafond=regle.get("plafond_pct", 5)))
    est_ttc = bool(re.search(r"\bttc\b|باعتبار الاداءات", norm)) and not re.search(
        r"\bht\b|hors tva|hors tax\w*|دون اعتبار|bla tva", norm)
    estimation = None
    if m_taux and m_jours and amount and not est_ttc:
        marche = SimpleNamespace(montant_attribue_ht=amount, montant_final_ht=None, penalite_plafond_pct=None,
                                 penalite_denominateur_jour=int(m_taux.group(1)), penalite_pour_mille_jour=None)
        estimation = penalty_estimate(marche, int(m_jours.group(1)), regle)  # type: ignore[arg-type]
        if estimation["montant"] is None:
            lines.append(t["penalite_impossible"].format(base=estimation["base_calcul"]))
        else:
            lines.append(t["penalite_calcul"].format(montant=fmt_dt(estimation["montant"]),
                                                     base=estimation["base_calcul"]))
        out["avertissements"].extend(estimation["avertissements"])
        out["avertissements"].append(estimation["avertissement"])
    elif est_ttc:
        lines.append(t["penalite_ttc"])
    else:
        lines.append(t["penalite_infos"])
        if regle.get("statut_validation") != "valide":
            out["avertissements"].append("Règle P-RETARD à valider par l'administrateur juridique "
                                         "(référence de la note AFI à compléter).")
    out["donnees"] = {"regle": {k: regle.get(k) for k in ("id", "libelle", "base", "taux_jour", "taux_usuels",
                                                          "plafond_pct", "plafond_base", "application", "cumul",
                                                          "statut_validation")},
                      "estimation": estimation,
                      "entrees": {"jours": int(m_jours.group(1)) if m_jours else None, "taux": taux_lbl if m_taux else None,
                                  "montant_ht": amount if not est_ttc else None}}
    out["sources"].append(src)
    lines.append(t["sources"])
    lines.append(_source_line(t, src))


def _plan_answer(db: Session, user: User, today: date, t: dict[str, str], k: str, out: dict[str, Any],
                 lines: list[str], limit: int = 5) -> None:
    """Synthèse du plan prévisionnel : glissements, puis lignes sans avancement enregistré."""
    out["intention"] = "plan_previsionnel"
    annee, etats = plan_mod.charger_etats(db, today, lambda x: user.sees_marche(x.reference, x.direction,
                                                                                x.confidentialite))
    if not etats:
        lines.append(t["plan_vide"])
        return
    seuil = int(indicative_params().get("dg", {}).get("plan_glissement_alerte_jours", 30))
    syn = plan_mod.synthese(etats, today, seuil)
    out["donnees"] = {"synthese": syn}
    ps = syn["par_statut"]
    lines.append(t["plan_synthese"].format(annee=annee, n=syn["nombre_lignes"], cout=fmt_dt(syn["cout_total_dt"]),
                                           g=ps["en_glissement"], r=ps["non_renseigne"], d=ps["dans_les_temps"],
                                           t=ps["termine"]))
    labels = STATUTS_PLAN.get(k, STATUTS_PLAN["fr"])
    for titre, items in (("plan_glissements", syn["glissements"]), ("plan_a_renseigner", syn["a_renseigner"])):
        if not items:
            continue
        lines.append(t[titre])
        for it in items[:limit]:
            objet = it["objet"] if len(it["objet"]) <= 90 else it["objet"][:89] + "…"
            pj = it["prochain_jalon"] or {}
            lines.append(t["plan_ligne"].format(numero=it["numero"], objet=objet, statut=labels[it["statut"]],
                                                jours=it["glissement_jours"], jalon=pj.get("libelle", "—"),
                                                prevu=pj.get("prevu", "—")))
        if len(items) > limit:
            lines.append(f"  (+{len(items) - limit})")
    out["avertissements"].append("Jalons prévus au mois près : glissement compté depuis la fin du mois prévu ; "
                                 "une ligne sans avancement enregistré est « à renseigner », pas « en retard ».")
    if syn["demo"]:
        out["avertissements"].append("Plan de démonstration (fictif) : le plan réel s'importe avec "
                                     "python -m app.marches.import_plan.")


def _fr_date(iso: str | None) -> str:
    if not iso:
        return "—"
    d = date.fromisoformat(iso)
    return d.strftime("%d/%m/%Y")


def _finish(out: dict[str, Any], lines: list[str], t: dict[str, str], k: str) -> dict[str, Any]:
    warnings = list(dict.fromkeys(out["avertissements"]))
    out["avertissements"] = warnings
    if warnings:
        lines.append(t["avertissements"])
        lines.extend(f"- {w}" for w in warnings[:6])
    if k != "fr" and t.get("langue_referentiel"):
        lines.append(t["langue_referentiel"])
    lines.append(t["decision"])
    out["message"] = "\n".join(lines)
    # Garantie : toute source citée porte un article ou le marqueur explicite « à confirmer ».
    for s in out["sources"]:
        if isinstance(s, dict) and not s.get("article"):
            s["article"] = source_citation(None)["article"]
    return out
