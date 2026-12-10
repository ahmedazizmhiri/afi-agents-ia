"""Continuité des échanges des assistants Marchés publics : contexte, format, périmètre, besoin, étapes, analyses.

- **Contexte.** Le serveur ne garde pas d'état de conversation. Chaque réponse renvoie un `contexte` (marché en
  cours, besoin en préparation, dernière question) que le client renvoie avec la question suivante. Il est
  revalidé à chaque tour et ne donne aucun droit : le marché qu'il désigne repasse par le contrôle d'accès.
- **Format.** « en détail », « synthèse courte », « sous forme de tableau » s'appliquent à la question en cours,
  ou à la précédente quand ils sont demandés seuls.
- **Périmètre.** Une question sans rapport avec les marchés publics reçoit un refus poli qui rappelle le domaine.
- **Besoin, étapes, avancement, marchés critiques** : calculs déterministes, sans modèle génératif.
"""
from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from .models import PHASES

RULES_DIR = Path(__file__).parent / "rules"

# ------------------------------------------------------------------------------------------------ expressions
# Toutes s'appliquent au texte normalisé (minuscules, sans accents, arabe unifié), sauf mention contraire.
FORMAT_TABLEAU = re.compile(r"\b(tableau(?! de bord)|tabulaire|table|tabelle|tablo|jadwel|jadwal)\b|(جدول)")
FORMAT_SYNTHESE = re.compile(
    r"\b(resume\w*|en bref|bref|synthese courte|courte synthese|synthese|plus court|summary|summari[sz]e\w*|"
    r"in short|briefly|lakhes\w*|5ales\w*|bel 9sir|bel ikhtisar)\b|(ملخص|لخص|باختصار|بالقصير|اختصر)")
FORMAT_DETAIL = re.compile(
    r"\b(en detail|detaille\w*|plus de details?|plus de precisions?|explique\w*|developpe\w*|in detail|"
    r"more details?|explain\w*|elaborate|bel tafsil|tafsil|fassal\w*|fasser\w*)\b|(بالتفصيل|اشرح|التفاصيل|وضح لي)")
ETAPES = re.compile(
    r"\b(prochaines? etapes?|etapes? suivantes?|les etapes|etapes|que faire ensuite|et apres|la suite|"
    r"marche a suivre|next steps?|the steps|steps|what next|chnowa ba3d|chnia ba3d|el khatwa\w*|el khatawat|"
    r"el marahel)\b|(الخطوات|المراحل|المرحله القادمه|الخطوه القادمه|شنوه بعد|ماذا بعد)")
ANAPHORE = re.compile(
    r"\b(ce (meme )?marche|meme marche|ce contrat|ce dossier|celui-ci|this contract|same contract|that contract|"
    r"nafs el marche|el marche hedha|hedha el marche)\b|(نفس الصفقه|هذه الصفقه|الصفقه هذه|الصفقه هذي|هالصفقه|هذي الصفقه)")
PREPARATION = re.compile(
    r"\b(acquerir|acquisition|acheter|commander|se doter|equiper|renouveler|fourniture de|lancer (un|le|ce) marche|"
    r"preparer (ce|le|un) marche|aide-moi a preparer|passer un marche|buy|purchase|acquire|procure|procurement of|"
    r"nechri\w*|nchri|nechriw)\b|(اقتناء|شراء|نشري|نشريو|نقتني|تزويد)")
CORRECTION = re.compile(
    r"\b(en fait|plutot|finalement|je corrige|correction|je me suis trompe|erreur|pas \d+ mais|actually|instead|"
    r"rather|sorry|bel 3aks|la2|lé|ghalta|na3ni)\b|(بالحرى|في الحقيقه|نصلح|غلطت|عفوا)")
GREETING = re.compile(r"^\W*(bonjour|bonsoir|salut|hello|hi|salam|aslema|ahla|marhba|مرحبا|السلام عليكم|اهلا|عسلامه)\W*$")
# Vocabulaire du domaine : sert à distinguer une question hors périmètre d'une question mal formulée.
DOMAINE = re.compile(
    r"\b(marches?|seuils?|procedures?|appel d.offres?|consultation|offres?|soumission\w*|commissions?|cahiers? des "
    r"charges|ccap|cctp|ccag|tuneps|avis|attribution|attributaire|titulaire|avenants?|decomptes?|situations?|"
    r"receptions?|paiements?|payer|mandatement|penalit\w*|retards?|delais?|echeances?|plan|jalons?|budget|montants?|"
    r"ttc|ht|tva|estimation|fournitures?|travaux|etudes?|services?|achats?|acquisition|acquerir|acheter|commandes?|"
    r"contrats?|execution|avancement|realise|risques?|critiques?|portefeuille|tableau de bord|syntheses?|engage\w*|"
    r"paye\w*|decisions?|direction generale|dg|indicateurs?|ordre de service|garanties?|cautions?|reglement|"
    r"juridique|articles?|decret|loi|haicop|onmp|jort|projets?|pv|proces.verbal|rapports?|courriers?|etapes?|"
    r"passation|suivi|litiges?|recours|reclamations?|fournisseurs?|ordinateurs?|equipements?|materiels?|"
    r"tender|procurement|contracts?|thresholds?|deadlines?|penalt\w*|suppliers?|bids?|purchase|award|progress|"
    r"delays?|risks?|dashboard|summary|steps?|budget|safa9a|marchi|el marche)\b|"
    r"(صفقه|صفقات|عتبه|اجراء|عروض|عرض|لجنه|كراس الشروط|ملحق|كشف|خلاص|دفع|غرامه|غرامات|خطايا|تاخير|اجل|اجال|"
    r"مخطط|ميزانيه|مبلغ|اقتناء|شراء|تزود|اشغال|دراسه|انجاز|مخاطر|قرار|الاداره العامه|طلب عروض|مناقصه|حاسوب|"
    r"حواسيب|تجهيزات|معدات)")
# Hors sujet explicite (texte brut en minuscules : la normalisation retire « = » et « % »).
HORS_SUJET = re.compile(
    r"\d\s*[a-z]\s*[+\-*/^]\s*\d|\b[a-z]\s*[+*/^=]\s*\d|\b(equation|équation|résoudre|resoudre|dérivée|derivee|"
    r"intégrale|integrale|capitale|météo|meteo|football|blague|poème|poeme|chanson|horoscope|traduis|traduire|"
    r"translate|weather|joke|poem|capital of|solve)\b|(معادله|معادلة|الطقس|نكته|نكتة|قصيده|قصيدة|عاصمه|عاصمة)")

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
_PCT = re.compile(r"(\d{1,3}(?:[.,]\d+)?)\s*(?:%|٪|pour ?cents?|percent|بالمائه|بالمائة|بالمئه|بالمئة|في المائه|في المائة)")
_AV_KW = re.compile(r"realis|réalis|avancement|avancé|avance|exécut|execut|achev|progress|complet|physique|kamel|"
                    r"tkammel|انجاز|إنجاز|منجز|تقدم|كمل")
_DL_KW = re.compile(r"délai|delai|écoul|ecoul|consomm|temps|elapsed|time|durée|duree|wa9t|ajal|اجل|أجل|مده|مدة|"
                    r"الوقت|مضى|فات|منقضي")
_UNITES = {"dt", "dinar", "dinars", "tnd", "jours", "jour", "j", "mois", "ans", "an", "semaines", "semaine", "millions",
           "million", "mille", "m2", "kdt", "mdt", "heures", "heure", "days", "day", "months", "years", "pour", "fois",
           "dinara", "دينار", "يوم", "ايام", "اشهر", "مليون", "الف", "بالمائه"}
_MOTS_VIDES_FIN = {"pour", "avec", "et", "de", "des", "du", "la", "le", "les", "a", "au", "for", "with", "and", "of", "the",
                   "bech", "fi", "w", "ce", "cette", "afin"}
_NATURES: list[tuple[str, re.Pattern[str]]] = [
    ("travaux", re.compile(r"\b(travaux|construction|amenagement|rehabilitation|batiment|voirie|works?)\b|(اشغال|بناء|تهيئه)")),
    ("etudes", re.compile(r"\b(etudes?|study|studies|dirasa)\b|(دراسه|دراسات)")),
    ("services", re.compile(r"\b(entretien|maintenance|nettoyage|gardiennage|prestations? de service|services?)\b|"
                            r"(خدمات|صيانه|تنظيف|حراسه)")),
    ("fournitures", re.compile(r"\b(fournitures?|acquisition|acquerir|acheter|equipements?|materiels?|vehicules?|"
                               r"ordinateurs?|supplies|equipment|buy|purchase)\b|(اقتناء|شراء|تجهيزات|معدات|حاسوب|حواسيب)")),
]


def format_demande(norm: str) -> str | None:
    """Format demandé : « tableau », « synthese » ou « detail » (le premier qui s'applique)."""
    if FORMAT_TABLEAU.search(norm):
        return "tableau"
    if FORMAT_DETAIL.search(norm):
        return "detail"
    if FORMAT_SYNTHESE.search(norm):
        return "synthese"
    return None


def relance_pure(norm: str, ref_present: bool) -> bool:
    """Vrai si le message ne fait que demander un autre format (« résume », « en tableau »…) de la réponse
    précédente : une fois retirés les mots de format et d'étapes, il ne reste ni vocabulaire du domaine, ni chiffre,
    ni référence de marché."""
    if ref_present or not format_demande(norm):
        return False
    reste = ETAPES.sub(" ", FORMAT_DETAIL.sub(" ", FORMAT_SYNTHESE.sub(" ", FORMAT_TABLEAU.sub(" ", norm))))
    return not (DOMAINE.search(reste) or re.search(r"\d", reste))


def hors_perimetre(message: str, norm: str, ref_present: bool) -> bool:
    """Question explicitement hors sujet (calcul, culture générale…) et sans vocabulaire des marchés publics."""
    return bool(HORS_SUJET.search(message.lower())) and not DOMAINE.search(norm) and not ref_present


def dans_le_domaine(norm: str) -> bool:
    return bool(DOMAINE.search(norm) or GREETING.search(norm))


# ------------------------------------------------------------------------------------------------ contexte
def nettoyer_contexte(ctx: dict[str, Any] | None) -> dict[str, Any]:
    """Ne garde que les champs attendus (le client peut renvoyer n'importe quoi)."""
    ctx = ctx or {}
    out: dict[str, Any] = {}
    ref = ctx.get("marche_ref")
    if isinstance(ref, str) and re.fullmatch(r"[A-Z]{2}-\d{4}-\d{1,4}", ref):
        out["marche_ref"] = ref
    b = ctx.get("besoin")
    if isinstance(b, dict):
        besoin = {k: b.get(k) for k in ("objet", "quantite", "categorie", "nature", "montant", "est_ht", "tva",
                                        "procedure") if b.get(k) is not None}
        if besoin:
            out["besoin"] = besoin
    for k, limite in (("derniere_question", 1000), ("derniere_intention", 40), ("sujet", 10)):
        v = ctx.get(k)
        if isinstance(v, str) and v.strip():
            out[k] = v.strip()[:limite]
    return out


# ------------------------------------------------------------------------------------------------ besoin
def extraire_quantite(norm: str) -> tuple[int | None, str | None, str]:
    """« 50 ordinateurs » → (50, "ordinateurs", texte sans ce passage). Les montants et durées sont ignorés."""
    for m in re.finditer(r"\b(\d{1,6})\s+([a-z][\w'’-]{2,}(?:\s(?:de|d'|a|en)\s?[a-z][\w'’-]{2,})?|[؀-ۿ]{2,})", norm):
        mot = m.group(2).split()[0].strip("'’-")
        if mot in _UNITES or mot.isdigit():
            continue
        if re.fullmatch(r"\d{3}", m.group(1)) and re.match(r"\d{3}\b", norm[m.end(1) + 1:]):
            continue  # « 150 000 » : groupe de milliers, pas une quantité
        objet = " ".join(w for w in m.group(2).split() if w not in _MOTS_VIDES_FIN) or mot
        reste = norm[:m.start()] + " " + norm[m.end():]
        return int(m.group(1)), objet, reste
    return None, None, norm


def nature(norm: str) -> str | None:
    return next((code for code, p in _NATURES if p.search(norm)), None)


def fusionner_besoin(ancien: dict[str, Any] | None, nouveau: dict[str, Any]) -> tuple[dict[str, Any], list[tuple[str, Any, Any]]]:
    """Nouveau besoin = ancien complété ou corrigé par le nouveau. Renvoie aussi la liste des corrections."""
    ancien = dict(ancien or {})
    changements = []
    for k, v in nouveau.items():
        if v is None:
            continue
        if k in ancien and ancien[k] is not None and ancien[k] != v and k != "est_ht":
            changements.append((k, ancien[k], v))
        ancien[k] = v
    return ancien, changements


# ------------------------------------------------------------------------------------------------ étapes
@lru_cache(maxsize=1)
def catalogue_etapes() -> dict[str, Any]:
    return yaml.safe_load((RULES_DIR / "etapes_marches.yaml").read_text(encoding="utf-8")) or {}


def procedure_de(code: str | None) -> str | None:
    """Procédure d'un marché enregistré → clé du catalogue (la consultation suit la procédure simplifiée)."""
    return {"appel_offres": "appel_offres", "simplifiee": "simplifiee", "consultation": "simplifiee"}.get(code or "")


def etapes(procedure: str | None, depuis: str | None = None) -> list[dict[str, Any]]:
    """Étapes à partir de la phase `depuis` (incluse). Procédure inconnue : les étapes propres à chaque procédure
    sont toutes gardées, avec la procédure concernée."""
    cat = catalogue_etapes().get("phases", {})
    debut = PHASES.index(depuis) if depuis in PHASES else 0
    rows = []
    for phase in PHASES[debut:]:
        for e in cat.get(phase, []):
            procs = e.get("procedures")
            if procs and procedure in ("simplifiee", "appel_offres") and procedure not in procs:
                continue
            rows.append({**e, "phase": phase,
                         "seulement": procs if procs and procedure not in ("simplifiee", "appel_offres") else None})
    return rows


def delai_etape(e: dict[str, Any], rules: dict[str, dict[str, Any]]) -> str:
    """Délai associé à une étape, avec la règle et son statut de validation (ou « — »)."""
    rid = e.get("regle")
    if not rid:
        return "—"
    if rid == "SEUILS-SIMPLIFIEE":
        return "Seuils de la procédure simplifiée (SEUILS-SIMPLIFIEE)"
    r = rules.get(rid)
    if not r:
        return rid
    if not r.get("duree"):
        return f"Délai fixé par le marché ({rid})"
    sens = "avant" if r.get("sens") == "avant" else "après"
    return (f"{r['duree']} j {r.get('type_jours', '')} {sens} « {r.get('fait_generateur')} » "
            f"({rid}, {r.get('statut_validation')})")


# ------------------------------------------------------------------------------------------------ avancement
def pourcentages(message: str) -> list[tuple[float, str]]:
    """Pourcentages du message, chacun rattaché à « avancement » ou « délai » selon le mot-clé le plus proche,
    cherché sans dépasser les pourcentages voisins (60 caractères au plus de chaque côté)."""
    brut = message.lower().translate(_DIGITS)
    found = list(_PCT.finditer(brut))
    out: list[tuple[float, str]] = []
    for i, m in enumerate(found):
        lo = max(m.start() - 60, found[i - 1].end() if i else 0)
        hi = min(m.end() + 60, found[i + 1].start() if i + 1 < len(found) else len(brut))

        def dist(pattern: re.Pattern[str], m: re.Match[str] = m, lo: int = lo, hi: int = hi) -> int:
            d = [m.start() - (lo + k.end()) for k in pattern.finditer(brut[lo:m.start()])]
            d += [k.start() for k in pattern.finditer(brut[m.end():hi])]
            return min(d) if d else 999

        da, dd = dist(_AV_KW), dist(_DL_KW)
        out.append((float(m.group(1).replace(",", ".")), "delai" if dd < da else "avancement" if da < dd else "?"))
    # Sans indice, le premier pourcentage est l'avancement et le second le délai (« réalisé à 40 %, 65 % du délai »)
    if any(k == "?" for _, k in out):
        restants = [k for k in ("avancement", "delai") if k not in {k2 for _, k2 in out}]
        out = [(v, k if k != "?" else (restants.pop(0) if restants else "?")) for v, k in out]
    return out


def demande_avancement(message: str, norm: str) -> bool:
    brut = message.lower().translate(_DIGITS)
    return bool(_PCT.search(brut) and _AV_KW.search(brut))


def analyse_avancement(av: float, dl: float, params: dict[str, Any]) -> dict[str, Any]:
    """Écart entre avancement physique et délai consommé, projection à rythme constant, rythme de rattrapage."""
    p = params.get("suivi", {})
    vig = float(p.get("ecart_avancement_vigilance_points", 10))
    crit = float(p.get("ecart_avancement_critique_points", 20))
    ecart = round(av - dl, 1)
    res: dict[str, Any] = {
        "avancement_pct": av, "delai_ecoule_pct": dl, "ecart_points": ecart,
        "indice_rythme": round(av / dl, 2) if dl else None,
        "projection_duree_pct": round(dl / av * 100, 1) if av else None,
        "seuils_indicatifs": {"vigilance_points": vig, "critique_points": crit,
                              "statut": params.get("statut_validation"), "source": params.get("source")},
    }
    res["depassement_prevu_pct"] = (round(res["projection_duree_pct"] - 100, 1)
                                    if res["projection_duree_pct"] is not None else None)
    if dl < 100:
        reste_av, reste_dl = round(100 - av, 1), round(100 - dl, 1)
        requis = reste_av / reste_dl
        res.update(reste_avancement_pct=reste_av, reste_delai_pct=reste_dl, rythme_requis=round(requis, 2),
                   facteur_acceleration=round(requis / (av / dl), 2) if av and dl else None)
    else:
        res.update(reste_avancement_pct=round(100 - av, 1), reste_delai_pct=0.0, rythme_requis=None,
                   facteur_acceleration=None)
    if av >= 100:
        niveau = "termine"
    elif dl >= 100:
        niveau = "critique"
    elif ecart <= -crit:
        niveau = "critique"
    elif ecart <= -vig:
        niveau = "vigilance"
    elif ecart >= 0:
        niveau = "avance"
    else:
        niveau = "normal"
    res["niveau"] = niveau
    res["base_calcul"] = (f"écart = {av:g} − {dl:g} = {ecart:g} points ; indice de rythme = {av:g} / {dl:g} ; "
                          f"durée projetée = {dl:g} / {av:g} × 100 % du délai (rythme supposé constant) ; "
                          f"seuils indicatifs {vig:g} / {crit:g} points.") if av and dl else "données insuffisantes"
    return res


def delai_ecoule_pct(debut: date | None, echeance: date | None, today: date) -> float | None:
    """Part du délai contractuel écoulée, entre l'ordre de service et l'échéance (suspensions comprises)."""
    if not debut or not echeance or echeance <= debut:
        return None
    return round(max(0, (today - debut).days) / (echeance - debut).days * 100, 1)


# ------------------------------------------------------------------------------------------------ DG
_POIDS = {"eleve": 3, "moyen": 2, "faible": 1}


def classer_critiques(dash: dict[str, Any], objets: dict[str, str], limite: int = 5) -> list[dict[str, Any]]:
    """Regroupe les risques du tableau de bord par marché et les classe : élevé = 3, moyen = 2, faible = 1."""
    groupes: dict[str, dict[str, Any]] = {}
    for r in dash.get("risques", []):
        g = groupes.setdefault(r["reference"], {"reference": r["reference"], "objet": objets.get(r["reference"], ""),
                                                "score": 0, "niveau": "faible", "motifs": [], "types": []})
        g["score"] += _POIDS.get(r["niveau"], 1)
        if _POIDS.get(r["niveau"], 0) > _POIDS.get(g["niveau"], 0):
            g["niveau"] = r["niveau"]
        g["motifs"].append(r["description"])
        if r["type"] not in g["types"]:
            g["types"].append(r["type"])
    for ret in dash.get("retards", []):
        g = groupes.get(ret["reference"])
        pen = (ret.get("penalites_estimees") or {}).get("montant")
        if g is not None and pen is not None:
            g["penalites_estimees"] = pen
    classes = sorted(groupes.values(), key=lambda g: (-g["score"], -_POIDS.get(g["niveau"], 0), g["reference"]))
    for rang, g in enumerate(classes, 1):
        g["rang"] = rang
        g["base_calcul"] = f"score = Σ niveaux des risques (élevé 3, moyen 2, faible 1) = {g['score']}"
    return classes[:limite]


__all__ = [
    "ANAPHORE", "CORRECTION", "DOMAINE", "ETAPES", "GREETING", "PREPARATION", "analyse_avancement",
    "catalogue_etapes", "classer_critiques", "dans_le_domaine", "delai_ecoule_pct", "delai_etape",
    "demande_avancement", "etapes", "extraire_quantite", "format_demande", "fusionner_besoin", "hors_perimetre",
    "nature", "nettoyer_contexte", "pourcentages", "procedure_de", "relance_pure",
]
