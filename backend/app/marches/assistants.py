"""Les trois assistants internes (Passation, Suivi, Direction Générale) — routage déterministe vers les moteurs.

Ordre de traitement d'un message :
0. demande de format seule (« en détail », « synthèse courte », « en tableau ») → reprise de la question précédente ;
1. garde-fou des décisions réservées (refus + proposition de projet, journalisé), puis questions hors périmètre ;
2. question juridique → recherche dans le référentiel (article, version, lien ou « à confirmer ») ;
3. intention propre à l'assistant (étapes, analyse d'avancement, préparation d'un besoin, seuils, délais, état d'un
   marché, pénalités, plan prévisionnel, tableau de bord) ;
4. à défaut, aide contextuelle, ou refus poli si la question sort du domaine.
Le contexte de conversation (marché, besoin, dernière question) est renvoyé au client et revalidé à chaque tour
(voir conversation.py). Aucun fait n'est produit par un modèle génératif.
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
from . import conversation as conv
from . import guard, legal
from . import plan as plan_mod
from .dashboard import build_dashboard
from .deadlines import DeadlineError, DeadlineInput, compute_deadline
from .i18n import ACTIONS_LIBELLES, ALERTES, STATUTS_PLAN, T, detect, key
from .i18n_conversation import (ACTIONS_RISQUE, AV_ACTIONS, AV_VERIFIER, COLONNES, INDICATEURS,  # noqa: F401
                                NIVEAUX)
from .models import PHASE_LIBELLES, Marche, PlanLigne, ProjetDocument
from .projets import TYPES as PROJET_TYPES
from .projets import draft_content, statut_initial
from .rules import (calendar, effective_delay_rules, effective_penalty_rule, effective_thresholds, indicative_params,
                    rule_summary, source_citation)
from .suivi import avenants_summary, contract_input, contract_status, market_deadlines, penalty_estimate
from .thresholds import ThresholdError, check_simplified, fmt_dt

ASSISTANTS = ("passation", "suivi", "dg")

_REF = re.compile(r"\b((?:ao|cs|ac|mc)-\d{4}-\d{1,4})\b", re.IGNORECASE)
_DATE = re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b|\b(\d{4})-(\d{2})-(\d{2})\b")
_LEGAL = re.compile(r"\b(article|art|texte|decret|loi|juridique|source|jort|ccag|onmp|haicop|reglementation|"
                    r"legal basis|regulation)\b|"
                    r"(فصل|الفصل|قانون|امر|نص|الترتيب|9anoun|fasl)")
_SEUIL = re.compile(r"\b(seuil|seuils|procedure|simplifiee|commission|ttc|ht|montant|eligib\w*|plafond|"
                    r"tva|thresholds?|simplified|committee|amount|vat)\b|(عتبه|اجراء|مبسط|لجنه|مبلغ|سقف|seuil|procedure)")
_PROJET = re.compile(r"\b(prepare\w*|redige\w*|brouillon|projet d|trame)\b|(حضر|اعداد مشروع|7adher|7adharli)")
# Verbe explicite de préparation : seul déclencheur de la création (persistée, auditée) d'un projet depuis le chat.
_PREPARE = re.compile(r"\b(prepare\w*|redige\w*|elabore\w*|draft)\b|(حضر|اعداد|7adher|7adharli|7adhar)")
# Mention explicite d'un délai : prioritaire sur les mots du domaine « seuils » (ex. « commission »).
_DELAI = re.compile(r"\b(delai|delais|duree|combien de jours|echeance|deadline|time limit|how many days)\b|"
                    r"(اجل|اجال|مده|ajal|9adech men nhar)")
_PROJET_TYPES_KW: list[tuple[str, re.Pattern[str]]] = [
    ("pv_ouverture", re.compile(r"\bpv\b|proces.verbal|ouverture des plis|محضر|فتح العروض")),
    ("rapport_evaluation", re.compile(r"rapport|evaluation|تقرير|تقييم")),
    ("avis_commission", re.compile(r"commission de controle|transmission|احاله")),
    ("avis_appel_offres", re.compile(r"avis d.appel|appel a la concurrence|appel d.offres|طلب عروض|اعلان")),
    ("courrier", re.compile(r"courrier|lettre|مراسله|مكتوب")),
    ("fiche", re.compile(r"fiche|synthese|ملخص|بطاقه")),
]

_CATEGORIES_KW: list[tuple[str, re.Pattern[str]]] = [
    ("etudes_fournitures_informatiques", re.compile(r"informatique|logiciel|ordinateur|\bpc\b|portables?|imprimante|"
                                                    r"serveur|computer|laptop|software|hardware|\bit (supplies|equipment|"
                                                    r"services)|اعلامي|معلوماتي|حاسوب|حواسيب|informatik")),
    ("etudes_specifiques", re.compile(r"etudes? specifiques?|دراسه خصوصيه|دراسات خصوصيه")),
    ("etudes_autres", re.compile(r"\betudes?\b|دراسه|دراسات|dirasa")),
    ("fournitures_services_autres", re.compile(r"fournitures?|services?|\bbiens?\b|supplies|goods|equipment|"
                                               r"اقتناء|تزود|خدمات|مواد")),
]

_PENALITE = re.compile(r"\b(penalites?|penalty|penalties|late fees?|amendes? de retard)\b|"
                       r"(غرامات|غرامه|خطايا|خطيه|khtaya|khtiya|5taya|5tiya|ghramet|ghrama)")
_TAUX = re.compile(r"\b1\s*/\s*(\d{2,5})\b")
_JOURS = re.compile(r"\b(\d{1,4})\s*(?:j|jrs?|jours?|days?|nhar|nhara|يوم|يوما|ايام)(?!\w)")
_MILLIONS = re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:millions?|mdt|مليون|malyoun|melyoun)\b")
_PLAN = re.compile(r"\b(plan previsionnel|plan annuel|plan de passation|plan des marches|plan 20\d\d|gliss\w*|"
                   r"procurement plan|annual plan)\b|"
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
           marche_ref: str | None = None, today: date | None = None,
           contexte: dict[str, Any] | None = None) -> dict[str, Any]:
    today = today or date.today()
    ctx = conv.nettoyer_contexte(contexte)
    language, script = detect(message, lang)
    k = key(language, script)
    t = T[k]
    norm = normalize(message)
    out: dict[str, Any] = {
        "assistant": assistant, "lang": language, "script": script,
        "direction": "rtl" if script == "arab" else "ltr",
        "refus": False, "intention": None, "sources": [], "donnees": {}, "avertissements": [],
        "decision": t["decision"], "format": conv.format_demande(norm), "tableau": None, "reprise": False,
        "_ctx_in": ctx, "_question": message,
    }
    lines: list[str] = []

    # 0. Demande de format seule : « résume », « en détail », « sous forme de tableau » → question précédente
    explicit = _REF.search(norm)
    if conv.relance_pure(norm, bool(explicit)):
        if conv.ETAPES.search(norm) and (ctx.get("marche_ref") or ctx.get("besoin")):
            pass  # « les étapes en tableau » : traité plus bas avec le contexte
        elif ctx.get("derniere_question"):
            message = ctx["derniere_question"]
            norm = normalize(message)
            explicit = _REF.search(norm)
            out["reprise"] = True
            out["_question"] = None  # la question de référence ne change pas
        else:
            out["intention"] = "format"
            lines.append(t["format_sans_contexte"])
            return _finish(out, lines, t, k)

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
        out["contexte"] = ctx
        for x in ("_ctx_in", "_question"):
            out.pop(x, None)
        return out

    # 1b. Hors périmètre explicite (calcul, culture générale…) : refus poli et rappel du domaine
    if conv.hors_perimetre(message, norm, bool(explicit)):
        return _hors_perimetre(out, lines, t, k, assistant)

    rules = effective_delay_rules(db)
    cal = calendar()

    # 2. Question juridique explicite
    if _LEGAL.search(norm) and not explicit:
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

    visibles = _visible_markets(db, user)
    # Marché désigné : référence citée, marché sélectionné à l'écran, ou marché du contexte repris par « ce marché »
    anaphore = bool(conv.ANAPHORE.search(norm))
    ctx_ref = ctx.get("marche_ref")
    ref_match = explicit or (_REF.search(marche_ref.lower()) if marche_ref else None) or (
        _REF.search(ctx_ref.lower()) if ctx_ref and anaphore else None)
    ref_suivi = ref_match or (_REF.search(ctx_ref.lower()) if ctx_ref and ctx.get("sujet") == "marche" else None)

    # 3a-bis. Préparation explicite d'un projet de document pour un marché identifié
    projet_type = next((code for code, p in _PROJET_TYPES_KW if p.search(norm)), None)
    if ref_match and projet_type and _PREPARE.search(norm):
        ref = ref_match.group(1).upper()
        m = next((x for x in visibles if x.reference.upper() == ref), None)
        out["intention"] = "projet"
        if m is None:
            _marche_inconnu(out, lines, t, ref)
            return _finish(out, lines, t, k)
        out["_ref"], out["_sujet"] = m.reference, "marche"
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

    # 3-étapes. « Quelles sont les prochaines étapes ? » : pour le marché désigné, ou pour le besoin en préparation
    if conv.ETAPES.search(norm) and not _PLAN.search(norm):
        cible_besoin = ctx.get("besoin") if not explicit and (ctx.get("sujet") == "besoin" or not ref_suivi) else None
        if cible_besoin is None and not ref_suivi and (conv.PREPARATION.search(norm) or _category(norm)):
            cible_besoin = _besoin_du_message(db, norm)
        if cible_besoin is None and ref_suivi:
            ref = ref_suivi.group(1).upper()
            m = next((x for x in visibles if x.reference.upper() == ref), None)
            if m is None:
                out["intention"] = "prochaines_etapes"
                _marche_inconnu(out, lines, t, ref)
                return _finish(out, lines, t, k)
            _steps_market(db, m, rules, cal, today, t, k, out, lines)
            return _finish(out, lines, t, k)
        if cible_besoin:
            _steps_need(db, cible_besoin, rules, t, k, out, lines)
            return _finish(out, lines, t, k)
        out["intention"] = "prochaines_etapes"
        lines.append(t["etapes_cible"])
        return _finish(out, lines, t, k)

    # 3-avancement. « réalisé à 40 %, 65 % du délai écoulé » : écart, projection, rattrapage, actions
    if conv.demande_avancement(message, norm) and not _PENALITE.search(norm):
        m = None
        if ref_suivi:
            ref = ref_suivi.group(1).upper()
            m = next((x for x in visibles if x.reference.upper() == ref), None)
            if m is None:
                out["intention"] = "analyse_avancement"
                _marche_inconnu(out, lines, t, ref)
                return _finish(out, lines, t, k)
        _progress_answer(db, message, m, rules, cal, today, t, k, out, lines)
        return _finish(out, lines, t, k)

    # 3-besoin. Préparation d'un marché à partir d'un besoin (« acquérir 50 ordinateurs »), et ses corrections
    besoin_ctx = ctx.get("besoin")
    question_seuil = bool(re.search(r"\b(seuils?|thresholds?)\b|عتبه", norm)) and not conv.extraire_quantite(norm)[0]
    if not explicit and conv.PREPARATION.search(norm) and not question_seuil:
        nouveau = _besoin_du_message(db, norm)
        if anaphore and besoin_ctx:
            besoin, changements = conv.fusionner_besoin(besoin_ctx, nouveau)
        elif nouveau.get("objet") or nouveau.get("categorie") or nouveau.get("nature"):
            besoin, changements = nouveau, []
        else:
            besoin, changements = (besoin_ctx, []) if besoin_ctx else (None, [])
        if besoin:
            _need_answer(db, today, besoin, changements, rules, t, k, out, lines)
            return _finish(out, lines, t, k)
    if (besoin_ctx and not explicit and ctx.get("sujet") == "besoin" and not _PENALITE.search(norm)
            and not _PLAN.search(norm) and not _parse_date(message)):
        maj = _besoin_du_message(db, norm)
        if any(maj.get(x) is not None for x in ("quantite", "montant", "categorie")):
            besoin, changements = conv.fusionner_besoin(besoin_ctx, maj)
            _need_answer(db, today, besoin, changements, rules, t, k, out, lines)
            return _finish(out, lines, t, k)

    # 3b. État d'un marché (suivi / DG / passation)
    if ref_match:
        ref = ref_match.group(1).upper()
        m = next((x for x in visibles if x.reference.upper() == ref), None)
        out["intention"] = "etat_marche"
        if m is None:
            _marche_inconnu(out, lines, t, ref)
            return _finish(out, lines, t, k)
        out["_ref"], out["_sujet"] = m.reference, "marche"
        lines.append(t["marche"].format(ref=m.reference, objet=m.objet, phase=PHASE_LIBELLES.get(m.phase, m.phase)))
        deadlines = market_deadlines(m, rules, cal, today)
        rows = []
        for d in deadlines:
            lbl = d["regle"]["libelle"]
            alerte = ALERTES[k].get(d["alerte"]["niveau"], "—")
            if d["echeance"]:
                lines.append(t["delai"].format(libelle=lbl, echeance=_fr_date(d["echeance"]), alerte=alerte))
            else:
                lines.append(t["delai_suspendu"].format(libelle=lbl))
            if out["format"] == "detail":
                lines.extend(f"  · {s}" for s in d.get("trace", []))
            rows.append([lbl, _fr_date(d["echeance"]), alerte, d["regle"]["id"]])
            out["avertissements"].extend(d["avertissements"])
            out["sources"].append({"regle": d["regle"]["id"], **d["source"]})
        cs = contract_status(m, rules, cal, today, effective_penalty_rule(db))
        av = avenants_summary(m)
        out["donnees"] = {"reference": m.reference, "echeances": deadlines, "contrat": cs, "avenants": av}
        out["_resume"] = lines[:1] + [x for x in lines[1:] if "dépassement" in x or "escalade" in x][:2]
        if cs and cs["retard_jours"]:
            pen = cs["penalites"]
            ligne = (f"- Retard : {cs['retard_jours']} j — pénalités estimées : "
                     f"{fmt_dt(pen['montant']) if pen.get('montant') is not None else '—'} ({pen['base_calcul']})")
            lines.append(ligne)
            out["_resume"].append(ligne)
            out["avertissements"].extend(pen.get("avertissements") or [])
            regle_pen = effective_penalty_rule(db)
            out["sources"].append({"regle": regle_pen.get("id", "P-RETARD"),
                                   **source_citation(regle_pen.get("source"))})
        if av["nombre"]:
            lines.append(f"- Avenants : {av['nombre']} — cumul {av['cumul_pct_montant_initial']} % ({av['base_calcul']})")
        c = COLONNES[k]
        out["tableau"] = {"titre": lines[0], "colonnes": [c["etape"], c["echeance"], c["alerte"], c["delai"]],
                          "lignes": rows}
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
        out["_resume"] = lines[:1]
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
        if out["format"] == "detail" and rule.get("commentaire"):
            lines.append(f"- {rule['commentaire']}")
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
        if not conv.dans_le_domaine(norm) and len(norm.split()) > 3:
            return _hors_perimetre(out, lines, t, k, assistant)
        _dg_answer(db, user, visibles, rules, cal, today, norm, t, k, out, lines)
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
            c = next((x for x in cfg["categories"] if x["code"] == cat), None)
            if c:
                lines.append(t["seuil_fourchette"].format(categorie=c["libelle"], min=fmt_dt(c["min_ttc"]),
                                                          max=fmt_dt(c["max_ttc"])))
                src = source_citation(cfg.get("source"))
                out["sources"].append({"regle": "SEUILS-SIMPLIFIEE", **src})
                out["donnees"] = {"categorie": {"code": cat, "libelle": c["libelle"]}, "min_ttc": c["min_ttc"],
                                  "max_ttc": c["max_ttc"], "statut_validation": cfg.get("statut_validation")}
                if cfg.get("statut_validation") != "valide":
                    out["avertissements"].append("Seuils non validés juridiquement : fourchettes indicatives du "
                                                 "cadrage, à vérifier sur la version consolidée du décret.")
                lines.append(t["sources"])
                lines.append(_source_line(t, src))
            else:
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
        out["_resume"] = lines[:1]
        for r in res["regles_obligatoires"]:
            lines.append(f"- {r['texte']}")
        if out["format"] == "detail":
            lines.extend(f"  · {x}" for x in res["trace"])
        lines.append(t["sources"])
        lines.append(_source_line(t, res["source"]))
        return _finish(out, lines, t, k)

    # 3e. Demande de projet
    if _PROJET.search(norm):
        out["intention"] = "projet"
        lines.append(t["projet"].format(types=", ".join(PROJET_TYPES)))
        return _finish(out, lines, t, k)

    if not conv.dans_le_domaine(norm):
        return _hors_perimetre(out, lines, t, k, assistant)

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
        c = COLONNES[k]
        out["tableau"] = {"titre": t["aide_suivi"], "colonnes": [c["marche"], c["etape"], c["echeance"], c["alerte"]],
                          "lignes": [[m.reference, d["regle"]["libelle"], _fr_date(d["echeance"]),
                                      ALERTES[k].get(d["alerte"]["niveau"], "—")] for m, d in alerts]}
        if not alerts:
            lines.append(t["aide_suivi"])
        return _finish(out, lines, t, k)

    out["intention"] = "aide"
    lines.append(t[f"aide_{assistant}"])
    return _finish(out, lines, t, k)


# --------------------------------------------------------------------------------------- échanges suivis
def _hors_perimetre(out: dict[str, Any], lines: list[str], t: dict[str, str], k: str, assistant: str) -> dict[str, Any]:
    """Refus poli d'une question sans rapport avec les marchés publics, avec rappel du domaine de l'assistant."""
    out["intention"] = "hors_perimetre"
    out["format"] = None
    lines.append(t["hors_perimetre"])
    lines.append(t[f"aide_{assistant}"])
    return _finish(out, lines, t, k)


def _n(x: float | None, k: str) -> str:
    """Nombre court ; virgule décimale en français et en tunisien (écriture latine)."""
    if x is None:
        return "—"
    s = f"{x:g}"
    return s.replace(".", ",") if k in ("fr", "tn_latn") else s


def _besoin_du_message(db: Session, norm: str) -> dict[str, Any]:
    """Besoin exprimé : quantité et objet (« 50 ordinateurs »), nature, catégorie de seuil, montant estimé."""
    quantite, objet, reste = conv.extraire_quantite(norm)
    m_mil = _MILLIONS.search(reste)
    amount, tva, est_ht = _parse_amount(reste)
    if m_mil:
        amount = float(m_mil.group(1).replace(",", ".")) * 1_000_000
    return {"objet": objet, "quantite": quantite, "nature": conv.nature(norm), "categorie": _category(norm),
            "montant": amount, "est_ht": est_ht if amount is not None else None, "tva": tva if est_ht else None}


def _need_answer(db: Session, today: date, besoin: dict[str, Any], changements: list[tuple[str, Any, Any]],
                 rules: dict[str, dict[str, Any]], t: dict[str, str], k: str, out: dict[str, Any],
                 lines: list[str]) -> None:
    """Préparation d'un marché : besoin compris, seuil et procédure si le montant est connu, informations
    manquantes, ligne du plan prévisionnel correspondante, étapes de préparation."""
    out["intention"] = "preparation_marche"
    cfg = effective_thresholds(db)
    cats = {c["code"]: c for c in cfg["categories"]}
    if changements:
        lib = {"quantite": "quantité", "montant": "montant estimé", "objet": "objet", "categorie": "catégorie",
               "nature": "nature", "tva": "TVA"}
        lines.append(t["besoin_maj"].format(changements=" ; ".join(
            f"{lib.get(c, c)} {_fmt_val(c, a)} → {_fmt_val(c, b)}" for c, a, b in changements)))
    categorie = cats[besoin["categorie"]]["libelle"] if besoin.get("categorie") in cats else besoin.get("nature")
    lines.append(t["besoin_compris"].format(besoin=_desc_besoin(besoin, categorie) or "—"))
    out["_resume"] = list(lines)
    besoin = dict(besoin)
    besoin.pop("procedure", None)
    seuil = None
    if besoin.get("categorie") in cats and besoin.get("montant"):
        try:
            seuil = check_simplified(cfg, categorie=besoin["categorie"],
                                     montant_ht=besoin["montant"] if besoin.get("est_ht") else None,
                                     taux_tva=besoin.get("tva") if besoin.get("est_ht") else None,
                                     montant_ttc=None if besoin.get("est_ht") else besoin["montant"])
        except ThresholdError as exc:
            out["avertissements"].append(str(exc))
        if seuil:
            lines.append(t["seuil"].format(ttc=seuil["montant_ttc_affiche"], categorie=seuil["categorie"]["libelle"],
                                           conclusion=seuil["conclusion"], commission=seuil["commission_competente"]))
            out["_resume"].append(lines[-1])
            besoin["procedure"] = {"dans_la_fourchette": "simplifiee", "au_dela": "appel_offres"}.get(seuil["position"])
            out["avertissements"].extend(seuil["avertissements"])
            out["sources"].append({"regle": "SEUILS-SIMPLIFIEE", **seuil["source"]})
    elif besoin.get("categorie") in cats:
        c = cats[besoin["categorie"]]
        lines.append(t["seuil_fourchette"].format(categorie=c["libelle"], min=fmt_dt(c["min_ttc"]), max=fmt_dt(c["max_ttc"])))
        out["sources"].append({"regle": "SEUILS-SIMPLIFIEE", **source_citation(cfg.get("source"))})
    manque = ([t["manque_montant"]] if not besoin.get("montant") else []) + [t["manque_specs"], t["manque_delai"]]
    ligne_plan = _ligne_plan_correspondante(db, today, besoin)
    if ligne_plan:
        lines.append(t["plan_correspondance"].format(annee=ligne_plan.annee, numero=ligne_plan.numero,
                                                     objet=ligne_plan.objet))
    else:
        manque.append(t["manque_financement"])
    lines.append(t["besoin_manque"])
    lines.extend(f"- {x}" for x in manque)
    _steps_rows(besoin.get("procedure"), "programmation", None, rules, t, k, out, lines,
                titre=t["etapes_besoin"].format(procedure=_proc_label(besoin.get("procedure"), t)))
    out["donnees"] = {"besoin": besoin, "seuil": seuil, "ligne_plan": ligne_plan.numero if ligne_plan else None,
                      "etapes": out["tableau"]["lignes"] if out.get("tableau") else []}
    out["avertissements"].append("Catégorie et procédure déduites de votre description : à confirmer par le service "
                                 "des marchés. L'assistant prépare ; il ne lance ni n'attribue aucun marché.")
    out["_besoin"], out["_sujet"] = besoin, "besoin"


def _fmt_val(champ: str, v: Any) -> str:
    return fmt_dt(v) if champ == "montant" and isinstance(v, (int, float)) else str(v)


def _ligne_plan_correspondante(db: Session, today: date, besoin: dict[str, Any]) -> PlanLigne | None:
    """Ligne du plan prévisionnel dont l'objet partage un mot significatif avec le besoin (à confirmer)."""
    mots = {w[:7] for w in normalize(str(besoin.get("objet") or "")).split() if len(w) >= 5}
    if besoin.get("categorie") == "etudes_fournitures_informatiques":
        mots |= {"informa", "ordinat", "حاسوب", "اعلامي"}
    if not mots:
        return None
    annees = plan_mod.annees(db)
    if not annees:
        return None
    annee = today.year if today.year in annees else annees[-1]
    for ligne in db.execute(select(PlanLigne).where(PlanLigne.annee == annee).order_by(PlanLigne.numero)).scalars():
        obj = normalize(ligne.objet)
        if any(m in obj for m in mots):
            return ligne
    return None


def _proc_label(proc: str | None, t: dict[str, str]) -> str:
    return {"simplifiee": t["proc_simplifiee"], "appel_offres": t["proc_appel_offres"]}.get(proc or "",
                                                                                          t["proc_a_determiner"])


def _steps_rows(proc: str | None, depuis: str, faits: set[str] | None, rules: dict[str, dict[str, Any]],
                t: dict[str, str], k: str, out: dict[str, Any], lines: list[str], *, titre: str,
                limite: int = 6) -> None:
    """Étapes à venir (catalogue etapes_marches.yaml) en liste numérotée et en tableau."""
    c = COLONNES[k]
    rows, texte = [], []
    for e in conv.etapes(proc, depuis):
        if faits and e.get("evenement") in faits:
            continue
        etape = e["etape"]
        if e.get("seulement"):
            etape += " (" + ", ".join(_proc_label(x, t) for x in e["seulement"]) + ")"
        resp = e["responsable"] + (f" — {t['decision_reservee']}" if e.get("decision") else "")
        delai = conv.delai_etape(e, rules)
        rows.append([str(len(rows) + 1), etape, resp, delai, e.get("piece") or "—"])
        texte.append(f"{len(rows)}. {etape} — {resp}" + (f" ; {delai}" if delai != "—" else ""))
    lines.append(titre)
    detail = out.get("format") in ("detail", "tableau")
    lines.extend(texte if detail else texte[:limite])
    if not detail and len(texte) > limite:
        lines.append(t["etapes_suite"].format(n=len(texte) - limite))
    out["tableau"] = {"titre": titre, "colonnes": [c["n"], c["etape"], c["responsable"], c["delai"], c["piece"]],
                      "lignes": rows}
    cat = conv.catalogue_etapes()
    src = source_citation(cat.get("source"))
    out["sources"].append({"regle": "ETAPES-MARCHES", **src})
    if cat.get("statut_validation") != "valide":
        out["avertissements"].append("Enchaînement indicatif des étapes (cadrage AFI) : à valider par le service des "
                                     "marchés ; les délais cités gardent le statut de leur règle.")


def _steps_market(db: Session, m: Marche, rules: dict[str, dict[str, Any]], cal: Any, today: date,
                  t: dict[str, str], k: str, out: dict[str, Any], lines: list[str]) -> None:
    """Prochaines étapes d'un marché : échéances à traiter d'abord, puis étapes restantes depuis sa phase."""
    out["intention"] = "prochaines_etapes"
    out["_ref"], out["_sujet"] = m.reference, "marche"
    proc = conv.procedure_de(m.procedure)
    urgent = []
    for d in market_deadlines(m, rules, cal, today):
        if d["alerte"]["niveau"] in ("depassement", "escalade", "echeance", "rappel"):
            urgent.append("- " + t["delai"].format(libelle=d["regle"]["libelle"], echeance=_fr_date(d["echeance"]),
                                                   alerte=ALERTES[k].get(d["alerte"]["niveau"], "—")))
    cs = contract_status(m, rules, cal, today, effective_penalty_rule(db))
    if cs and cs["retard_jours"] and cs["penalites"].get("montant") is not None:
        urgent.append(f"- Retard : {cs['retard_jours']} j — pénalités estimées {fmt_dt(cs['penalites']['montant'])} "
                      "(note AFI) : à constater par l'organe habilité.")
    entete = t["etapes_marche"].format(ref=m.reference, phase=PHASE_LIBELLES.get(m.phase, m.phase),
                                       procedure=_proc_label(proc, t))
    lines.append(f"{m.reference} — {m.objet}")
    if urgent:
        lines.append(t["etapes_urgent"])
        lines.extend(urgent)
    out["_avant_tableau"] = len(lines)
    faits = {e.type for e in m.evenements}
    _steps_rows(proc, m.phase, faits, rules, t, k, out, lines, titre=entete)
    out["_resume"] = [lines[0]] + urgent[:2] + [x for x in lines if re.match(r"^[12]\. ", x)][:2]
    out["donnees"] = {"marche": m.reference, "phase": m.phase, "procedure": proc,
                      "urgent": urgent, "etapes": out["tableau"]["lignes"]}


def _desc_besoin(besoin: dict[str, Any], categorie: str | None = None) -> str:
    """« 50 ordinateurs — Études et fournitures informatiques — 150 000 DT TTC » (parties absentes omises)."""
    parts = [" ".join(str(x) for x in (besoin.get("quantite"), besoin.get("objet")) if x), categorie]
    if besoin.get("montant"):
        parts.append(f"{fmt_dt(besoin['montant'])} {'HT' if besoin.get('est_ht') else 'TTC'}")
    return " — ".join(x for x in parts if x)


def _steps_need(db: Session, besoin: dict[str, Any], rules: dict[str, dict[str, Any]], t: dict[str, str], k: str,
                out: dict[str, Any], lines: list[str]) -> None:
    out["intention"] = "prochaines_etapes"
    out["_besoin"], out["_sujet"] = besoin, "besoin"
    if besoin.get("quantite") or besoin.get("objet"):
        lines.append(t["besoin_compris"].format(besoin=_desc_besoin(besoin)))
    proc = besoin.get("procedure")
    _steps_rows(proc, "programmation", None, rules, t, k, out, lines,
                titre=t["etapes_besoin"].format(procedure=_proc_label(proc, t)))
    out["_resume"] = lines[:4]
    out["donnees"] = {"besoin": besoin, "procedure": proc, "etapes": out["tableau"]["lignes"]}


def _progress_answer(db: Session, message: str, m: Marche | None, rules: dict[str, dict[str, Any]], cal: Any,
                     today: date, t: dict[str, str], k: str, out: dict[str, Any], lines: list[str]) -> None:
    """Analyse d'avancement : écart entre avancement physique et délai consommé, projection, rattrapage."""
    out["intention"] = "analyse_avancement"
    pcts = conv.pourcentages(message)
    av = next((v for v, kind in pcts if kind == "avancement"), None)
    dl = next((v for v, kind in pcts if kind == "delai"), None)
    source_dl = "declare"
    regle_pen = effective_penalty_rule(db)
    if m is not None:
        out["_ref"], out["_sujet"] = m.reference, "marche"
        lines.append(t["av_marche"].format(ref=m.reference, objet=m.objet))
        cs = contract_status(m, rules, cal, today, regle_pen)
        if dl is None and cs and cs.get("echeance_contractuelle"):
            ci = contract_input(m, today)
            dl = conv.delai_ecoule_pct(ci.fait_generateur if ci else None,
                                       date.fromisoformat(cs["echeance_contractuelle"]), today)
            source_dl = "calcule"
    if av is None or dl is None or dl <= 0:
        lines.append(t["av_infos"])
        return
    params = indicative_params()
    res = conv.analyse_avancement(av, dl, params)
    lines.append(t["av_constat"].format(av=_n(av, k), dl=_n(dl, k), ecart=_n(res["ecart_points"], k),
                                        spi=_n(res["indice_rythme"], k)))
    jours_prevus = None
    if dl >= 100 and av < 100:
        lines.append(t["av_hors_delai"])
    elif res["depassement_prevu_pct"] and res["depassement_prevu_pct"] > 0:
        jours = ""
        if m is not None and m.delai_execution_jours:
            jours_prevus = round(m.delai_execution_jours * res["depassement_prevu_pct"] / 100)
            jours = t["av_jours"].format(n=jours_prevus, delai=m.delai_execution_jours)
        lines.append(t["av_projection"].format(proj=_n(res["projection_duree_pct"], k),
                                               dep=_n(res["depassement_prevu_pct"], k), jours=jours))
        if res.get("facteur_acceleration"):
            lines.append(t["av_rattrapage"].format(reste_av=_n(res["reste_avancement_pct"], k),
                                                   reste_dl=_n(res["reste_delai_pct"], k),
                                                   facteur=_n(res["facteur_acceleration"], k)))
    niv = NIVEAUX[k]
    seuils = res["seuils_indicatifs"]
    lines.append(t["av_niveau"].format(niveau=niv[res["niveau"]], ecart=_n(res["ecart_points"], k),
                                       vig=_n(seuils["vigilance_points"], k), crit=_n(seuils["critique_points"], k)))
    out["_resume"] = [x for x in lines if x][:3] + [lines[-1]]
    if m is not None and jours_prevus:
        est = penalty_estimate(m, jours_prevus, regle_pen)
        if est.get("montant") is not None:
            lines.append(t["av_penalites"].format(jours=jours_prevus, montant=fmt_dt(est["montant"]),
                                                  base=est["base_calcul"]))
            out["sources"].append({"regle": regle_pen.get("id", "P-RETARD"), **source_citation(regle_pen.get("source"))})
    if res["niveau"] in ("critique", "vigilance"):
        lines.append(t["av_verifier"])
        lines.extend(f"- {x}" for x in AV_VERIFIER[k])
        lines.append(t["av_actions"])
        lines.extend(f"{i}. {x}" for i, x in enumerate(AV_ACTIONS[k], 1))
    ind, c = INDICATEURS[k], COLONNES[k]
    pts, du = ind["points"], ind["du_delai"]
    rows = [[ind["avancement"], f"{_n(av, k)} %", ind["declare"]],
            [ind["delai"], f"{_n(dl, k)} %", ind[source_dl]],
            [ind["ecart"], f"{_n(res['ecart_points'], k)} {pts}", f"{_n(av, k)} − {_n(dl, k)}"],
            [ind["rythme"], _n(res["indice_rythme"], k), f"{_n(av, k)} / {_n(dl, k)}"],
            [ind["projection"], f"{_n(res['projection_duree_pct'], k)} % {du}", f"{_n(dl, k)} / {_n(av, k)} × 100"],
            [ind["requis"], _n(res.get("rythme_requis"), k),
             f"{_n(res.get('reste_avancement_pct'), k)} / {_n(res.get('reste_delai_pct'), k)}"],
            [ind["niveau"], niv[res["niveau"]],
             f"{_n(seuils['vigilance_points'], k)} / {_n(seuils['critique_points'], k)} {pts}"]]
    out["tableau"] = {"titre": lines[0], "colonnes": [c["indicateur"], c["valeur"], c["base"]], "lignes": rows}
    out["donnees"] = {"analyse": res, "marche": m.reference if m else None, "delai_ecoule_source": source_dl}
    out["sources"].append({"regle": "PARAM-INDICATIFS", **source_citation({"texte": params.get("source"),
                                                                           "version": "paramètres indicatifs"})})
    out["avertissements"].append("Analyse fondée sur les pourcentages indiqués, à rythme supposé constant ; seuils "
                                 "d'alerte indicatifs, à valider par la Direction Générale.")


def _dg_answer(db: Session, user: User, visibles: list[Marche], rules: dict[str, dict[str, Any]], cal: Any,
               today: date, norm: str, t: dict[str, str], k: str, out: dict[str, Any], lines: list[str]) -> None:
    """Tableau de bord ; marchés les plus critiques ; synthèse structurée pour la Direction Générale."""
    projets = db.execute(select(ProjetDocument)).scalars().all()
    _an, etats = plan_mod.charger_etats(db, today, lambda x: user.sees_marche(x.reference, x.direction,
                                                                              x.confidentialite))
    dash = build_dashboard(visibles, projets, rules, cal, indicative_params(), today,
                           regle_penalite=effective_penalty_rule(db), plan_etats=etats)
    mt = dash["montants"]
    taux = f"{mt['taux_paiement_pct']} %" if mt["taux_paiement_pct"] is not None else "—"
    critiques = conv.classer_critiques(dash, {m.reference: m.objet for m in visibles})
    niv, actions, c = NIVEAUX[k], ACTIONS_RISQUE[k], COLONNES[k]
    out["intention"] = "tableau_de_bord"
    out["donnees"] = {**dash, "critiques": critiques}
    synthese = re.search(r"\b(synthese|note|rapport|fiche|briefing|report)\b|(مذكره|تقرير|ملخص)", norm)
    critique = re.search(r"\b(critiques?|risques?|prioritaires?|urgents?|critical|risks?|akhtar)\b|(خطر|حرج|اخطر|مخاطر)", norm)

    def ligne_critique(g: dict[str, Any]) -> list[str]:
        motifs = " ; ".join(x.rstrip(". ") for x in g["motifs"])
        out_l = [t["dg_critique_ligne"].format(rang=g["rang"], ref=g["reference"], objet=g["objet"],
                                               niveau=niv.get(g["niveau"], g["niveau"]), motifs=motifs)]
        out_l.extend(t["dg_action"].format(action=actions[ty]) for ty in g["types"][:2] if ty in actions)
        return out_l

    out["tableau"] = {"titre": t["dg_critiques"],
                      "colonnes": [c["n"], c["marche"], c["objet"], c["niveau"], c["motifs"], c["action"]],
                      "lignes": [[str(g["rang"]), g["reference"], g["objet"], niv.get(g["niveau"], g["niveau"]),
                                  " ; ".join(x.rstrip(". ") for x in g["motifs"]),
                                  " ; ".join(actions[ty] for ty in g["types"] if ty in actions)]
                                 for g in critiques]}
    portefeuille = t["dg"].format(n=dash["portefeuille"]["nombre_marches"], eng=fmt_dt(mt["engage"]),
                                  paye=fmt_dt(mt["paye"]), taux=taux, nret=len(dash["retards"]),
                                  nrisk=len(dash["risques"]), ndec=len(dash["decisions_attendues"]))
    pp = dash.get("plan_previsionnel")
    if synthese:
        if out["format"] == "synthese" and not re.search(r"\b(courte?|bref|short)\b", norm):
            out["format"] = None  # « synthèse pour la DG » est le contenu demandé, pas un format court
        lines.append(t["dg_synthese_titre"].format(date=_fr_date(today.isoformat())))
        lines.append(t["dg_s1"].format(n=dash["portefeuille"]["nombre_marches"], eng=fmt_dt(mt["engage"]),
                                       paye=fmt_dt(mt["paye"]), taux=taux))
        lines.append(t["dg_s2"])
        if critiques:
            for g in critiques[:3]:
                lines.extend("   " + x if not x.startswith("   ") else x for x in ligne_critique(g))
        else:
            lines.append(t["dg_aucun"])
        if pp:
            lines.append(t["dg_s3"].format(annee=pp["annee"], g=pp["par_statut"]["en_glissement"],
                                           r=pp["par_statut"]["non_renseigne"], n=pp["nombre_lignes"]))
        lines.append(t["dg_s4"].format(n=len(dash["decisions_attendues"])))
        for d in dash["decisions_attendues"][:4]:
            lines.append(f"- {d.get('reference') or ''} {d['type']} → {d['organe_habilite']}")
        lines.append(t["dg_s5"])
        recos = []
        for g in critiques[:5]:
            for ty in g["types"]:
                if ty in actions:
                    r = f"- {g['reference']} : {actions[ty]}"
                    if r not in recos:
                        recos.append(r)
        lines.extend(recos[:6] or [f"- {t['dg_aucun']}"])
        out["_resume"] = [lines[0], lines[1]] + [x.strip() for x in lines if re.match(r"^\s+1\) ", x)][:1]
        out["avertissements"].append("Synthèse préparée par l'assistant à partir des données de l'outil : à relire "
                                     "avant diffusion ; classement selon des seuils indicatifs à valider par la DG.")
        return
    lines.append(portefeuille)
    if pp:
        lines.append(t["plan_dg"].format(annee=pp["annee"], g=pp["par_statut"]["en_glissement"],
                                         r=pp["par_statut"]["non_renseigne"], n=pp["nombre_lignes"]))
    out["_resume"] = list(lines)
    if critique:
        lines.append(t["dg_critiques"])
        if critiques:
            for g in critiques:
                lines.extend(ligne_critique(g))
        else:
            lines.append(t["dg_aucun"])
        out["_resume"] += [x for x in lines if re.match(r"^1\) ", x)][:1]
        return
    for r in dash["risques"][:5]:
        lines.append(f"- [{r['niveau']}] {r['reference']} : {r['description']}")
    for d in dash["decisions_attendues"][:5]:
        lines.append(f"- {d.get('reference') or ''} {d['type']} → {d['organe_habilite']}")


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
    fmt = out.get("format")
    resume = out.pop("_resume", None)
    avant_tableau = out.pop("_avant_tableau", 1)  # lignes gardées au-dessus du tableau
    sans_format = out["intention"] in (None, "aide", "hors_perimetre", "action_reservee", "format")
    if fmt == "synthese" and not sans_format:
        # Synthèse courte : l'essentiel, sans le détail des sources ni des points d'attention (gardés dans `donnees`)
        lines = list(resume or lines[:2]) + [t["synthese_note"]]
    else:
        if fmt == "tableau" and out.get("tableau") and out["tableau"]["lignes"] and not sans_format:
            lines = lines[:avant_tableau] + [t["tableau_note"].format(n=len(out["tableau"]["lignes"]))]
        if warnings:
            lines.append(t["avertissements"])
            lines.extend(f"- {w}" for w in (warnings if fmt == "detail" else warnings[:6]))
    if k != "fr" and t.get("langue_referentiel"):
        lines.append(t["langue_referentiel"])
    lines.append(t["decision"])
    out["message"] = "\n".join(lines)
    if fmt != "tableau" or sans_format:
        out["format"] = None if fmt == "tableau" else fmt
    # Garantie : toute source citée porte un article ou le marqueur explicite « à confirmer ».
    for s in out["sources"]:
        if isinstance(s, dict) and not s.get("article"):
            s["article"] = source_citation(None)["article"]
    out["contexte"] = _contexte(out)
    return out


def _marche_inconnu(out: dict[str, Any], lines: list[str], t: dict[str, str], ref: str) -> None:
    """Marché absent du périmètre de l'utilisateur : on le dit, et le contexte renvoyé ne le garde pas."""
    lines.append(t["marche_inconnu"].format(ref=ref))
    out["_ref_inconnue"] = ref


def _contexte(out: dict[str, Any]) -> dict[str, Any]:
    """Contexte renvoyé au client : marché ou besoin en cours, dernière question traitée (sans données sensibles
    au-delà de ce que l'utilisateur a lui-même écrit ; revalidé au tour suivant)."""
    ctx_in = out.pop("_ctx_in", {}) or {}
    question = out.pop("_question", None)
    ref, besoin, sujet = out.pop("_ref", None), out.pop("_besoin", None), out.pop("_sujet", None)
    ctx = {"marche_ref": ref or ctx_in.get("marche_ref"), "besoin": besoin or ctx_in.get("besoin"),
           "sujet": sujet or ctx_in.get("sujet"),
           "derniere_question": ctx_in.get("derniere_question"), "derniere_intention": ctx_in.get("derniere_intention")}
    if question and out["intention"] not in (None, "aide", "hors_perimetre", "action_reservee", "format"):
        ctx["derniere_question"], ctx["derniere_intention"] = question[:1000], out["intention"]
    inconnue = out.pop("_ref_inconnue", None)
    if ctx["marche_ref"] and ctx["marche_ref"] == inconnue:
        ctx["marche_ref"] = None
        if ctx["sujet"] == "marche":
            ctx["sujet"] = None
    return {k2: v for k2, v in ctx.items() if v}
