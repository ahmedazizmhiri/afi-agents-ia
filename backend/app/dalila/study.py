"""Étude de projet guidée (10 questions) et rapport PDF.

Les réponses du visiteur sont anonymisées avant stockage. L'analyse est 100 % déterministe : recherche de lots,
compatibilité, avantages estimés, orientation et procédure d'acquisition — mêmes outils et mêmes chiffres que le
chat. Le PDF est produit en français, anglais ou arabe (selon la langue de la conversation).
"""
from __future__ import annotations

import json
import re
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fpdf import FPDF
from sqlalchemy.orm import Session

from ..core.config import FRONTEND_DIR, VAR_DIR, get_settings
from ..core.textnorm import fmt_num, normalize, numbers_in
from . import i18n, tools
from .lang import LangResult
from .lexicon import COMMODITES, GOUVERNORATS
from .models import ChatbotEtude
from .nlu import Parsed, PhraseIndex, parse

N_QUESTIONS = 10
ETUDES_DIR = VAR_DIR / "etudes"

FOREIGN = re.compile(r"(etrang|foreign|abroad|non[- ]?resident|ajnabi|ajnbi|اجنبي|أجنبي|خارج|auslan|yabanci|"
                      r"international|expatri|diaspora|\btre\b)")
_NO = re.compile(r"^(non|no|nein|hayir|la|لا|le|lala|mouch|mich|ma nhebch|aucun|aucune|none|rien|pas besoin)\b")
_ENERGY = {"gaz": "gaz", "moyenne tension": "mt", "medium voltage": "mt", "haute tension": "ht", "high voltage": "ht",
           "mt": "mt", "electricite": "elec", "electricity": "elec", "كهرباء": "elec", "ضغط متوسط": "mt"}


def _now() -> datetime:
    return datetime.now(timezone.utc)


def start(db: Session, session_id: str, variant: str) -> tuple[ChatbotEtude, int]:
    etude = ChatbotEtude(session_id=session_id[:64], statut="en_cours", etape=1, reponses_json="{}",
                         langue=variant[:8])
    db.add(etude)
    db.flush()
    return etude, 1


def cancel(db: Session, etude_id: int) -> None:
    etude = db.get(ChatbotEtude, etude_id)
    if etude and etude.statut == "en_cours":
        etude.statut = "abandonnee"


def _first_number(text: str) -> float | None:
    values = [v for v in numbers_in(text) if v > 0]
    return values[0] if values else None


def _interpret(step: int, text: str, p: Parsed) -> dict[str, Any]:
    """Valeurs structurées tirées de la réponse à la question `step` (le texte brut anonymisé est aussi gardé)."""
    norm = normalize(text)
    if step == 1:
        return {"secteurs": p.secteurs}
    if step == 3:
        surface = p.surface_cible or p.surface_min or p.surface_max
        if surface is None:
            n = _first_number(text)
            surface = n * 10000 if n is not None and re.search(r"\b(ha|hectares?|هكتار|hektar)\b", norm) else n
        return {"surface": surface}
    if step == 4:
        budget = p.budget_max
        if budget is None and not p.ambiguites:
            budget = _first_number(text)
        return {"budget": budget, "hypotheses": p.hypotheses, "ambiguites": p.ambiguites}
    if step == 5:
        return {"gouvernorats": p.gouvernorats, "zones": p.zones}
    if step == 6:
        return {"proximites": [] if _NO.search(norm) else [c for c in p.proximites if c in COMMODITES]}
    if step == 7:
        n = _first_number(text)
        return {"emplois": int(n) if n is not None else None}
    if step == 8:
        return {"energie": sorted({code for word, code in _ENERGY.items() if word in norm})}
    if step == 10:
        return {"etranger": bool(FOREIGN.search(norm))}
    return {}


def answer(db: Session, etude_id: int, scrubbed_text: str, lang: LangResult, index: PhraseIndex) -> dict[str, Any]:
    etude = db.get(ChatbotEtude, etude_id)
    if etude is None or etude.statut != "en_cours":
        raise LookupError("Étude introuvable ou terminée")
    reponses = json.loads(etude.reponses_json or "{}")
    step = etude.etape
    p = parse(scrubbed_text, lang.lang, index)
    reponses[f"q{step}"] = {"texte": scrubbed_text[:300], **_interpret(step, scrubbed_text, p)}
    etude.reponses_json = json.dumps(reponses, ensure_ascii=False, default=str)
    if step < N_QUESTIONS:
        etude.etape = step + 1
        return {"done": False, "step": etude.etape}
    analysis = analyse(db, reponses)
    etude.analyse_json = json.dumps(_jsonable(analysis), ensure_ascii=False, default=str)
    etude.statut = "terminee"
    etude.fichier_pdf = f"etude-{etude.id}-{secrets.token_urlsafe(9)}.pdf"
    write_pdf(ETUDES_DIR / etude.fichier_pdf, etude, reponses, analysis)
    return {"done": True, "lots": analysis["recherche"].lots, "pdf_url": f"/api/dalila/etudes/{etude.fichier_pdf}"}


# ---------------------------------------------------------------------------------------------------------
# Analyse (outils déterministes)
# ---------------------------------------------------------------------------------------------------------
def _get(reponses: dict, q: int, key: str, default: Any = None) -> Any:
    return (reponses.get(f"q{q}") or {}).get(key, default) or default


def analyse(db: Session, reponses: dict) -> dict[str, Any]:
    secteurs = _get(reponses, 1, "secteurs", [])
    surface = _get(reponses, 3, "surface")
    p = Parsed(intents=["search"], secteurs=list(secteurs), gouvernorats=list(_get(reponses, 5, "gouvernorats", [])),
               zones=list(_get(reponses, 5, "zones", [])), budget_max=_get(reponses, 4, "budget"),
               proximites=list(_get(reponses, 6, "proximites", [])))
    if surface:
        p.surface_cible, p.surface_min, p.surface_max = surface, surface * 0.8, surface * 1.5
    recherche = tools.search_lots(db, p, limit=3)
    zone_ids = sorted({lot.zone_id for lot in recherche.lots})
    gov_codes = sorted({lot.gouvernorat_code for lot in recherche.lots}) or p.gouvernorats
    return {
        "recherche": recherche,
        "compatibilite": tools.compatibility(db, secteurs, zone_ids, []) if secteurs and zone_ids else None,
        "avantages": tools.incentives(db, gov_codes, []) if gov_codes else [],
        "orientation": tools.orientation(db, secteurs, etranger=bool(_get(reponses, 10, "etranger", False))),
        "procedure": tools.procedure(db, "ACQ"),
        "hypotheses": list(_get(reponses, 4, "hypotheses", [])),
        "demo": tools.donnees_demo(db),
    }


def _jsonable(obj: Any) -> Any:
    from dataclasses import asdict, is_dataclass
    if is_dataclass(obj):
        return asdict(obj)
    if isinstance(obj, dict):
        return {k: _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    return obj


# ---------------------------------------------------------------------------------------------------------
# Rapport PDF
# ---------------------------------------------------------------------------------------------------------
L = {
    "fr": {
        "title": "Étude de projet d'implantation", "sub": "Rapport généré par Dalila, assistante de l'AFI",
        "demo": "DONNÉES DE DÉMONSTRATION — zones, lots, prix et procédures fictifs, à remplacer par le référentiel AFI.",
        "projet": "1. Votre projet", "lots": "2. Lots recommandés", "compat": "3. Compatibilité et voisinage",
        "avantages": "4. Avantages estimés", "orient": "5. Organismes à contacter", "proc": "6. Prochaine étape : acquisition d'un lot",
        "sources": "Sources et limites",
        "q": ["Secteur", "Produit / service", "Surface souhaitée", "Budget terrain", "Gouvernorat(s)", "Proximités",
              "Emplois prévus", "Énergie", "Démarrage", "Profil investisseur"],
        "foreign": "étranger", "local": "tunisien", "none": "non précisé", "unknown": "non disponible dans les données",
        "nolot": "Aucun lot ne correspond ; élargissez vos critères ou contactez l'AFI.",
        "relaxed": "Critères assouplis pour trouver des lots : {what}.",
        "lot": "{ref} — {zone} ({gov}) : {surface} m², {prix} DT/m², total {total} DT, statut {statut}.",
        "why": "Pourquoi : {why}",
        "ok": "{secteur} autorisé dans {zone}.", "ko": "{secteur} NON autorisé dans {zone}.",
        "unk": "{secteur} dans {zone} : cahier des charges non disponible dans les données, à confirmer auprès de l'AFI.",
        "neigh": "Voisinage à forte nuisance dans {zone} : {v}.", "neigh_s": "Activités sensibles voisines dans {zone} : {v}.",
        "inc": "{gov} : groupe de développement régional {g} ; aide terrain estimée {taux} %.",
        "inc_ex": "Exemple lot {lot} : {total} DT → coût net estimé {net} DT.",
        "inc_none": "{gov} : pas de groupe de développement régional dans les données.",
        "inc_note": "Estimation indicative ; l'APII confirme l'éligibilité et les montants.",
        "inc_zone_yes": "{gov} : zones de développement régional — {zones}.",
        "inc_zone_no": "{gov} : zones hors développement régional — {zones}.",
        "inc_zone_note": "Les avantages dépendent de la zone et du projet ; l'APII confirme l'éligibilité et les montants.",
        "conditions": "Conditions", "pieces": "Pièces", "frais": "Frais", "lieu": "Lieu de dépôt", "source": "Source", "lien": "Lien",
        "src_data": "Données zones et lots : {src}.", "date": "Date", "ref": "Référence de l'étude",
        "statut": {"disponible": "disponible", "reserve": "réservé", "enchere": "enchère"},
        "reasons": {"lieu": "lieu demandé", "surface": "surface adaptée", "budget": "dans le budget", "prix_m2": "prix/m² respecté",
                    "proximite": "proche {c} ({km} km)", "autorise": "activité autorisée", "zdr": "zone de développement régional",
                    "zdr_zone": "zone de développement régional", "autorise_inconnu": "activités autorisées à confirmer",
                    "moins_cher": "le moins cher", "enchere": "vente aux enchères"},
    },
    "en": {
        "title": "Investment project study", "sub": "Report generated by Dalila, AFI assistant",
        "demo": "DEMONSTRATION DATA — zones, plots, prices and procedures are fictitious, to be replaced by AFI data.",
        "projet": "1. Your project", "lots": "2. Recommended plots", "compat": "3. Compatibility and neighbourhood",
        "avantages": "4. Estimated incentives", "orient": "5. Organisations to contact", "proc": "6. Next step: acquiring a plot",
        "sources": "Sources and limits",
        "q": ["Sector", "Product / service", "Land needed", "Land budget", "Governorate(s)", "Proximity",
              "Planned jobs", "Energy", "Start", "Investor profile"],
        "foreign": "foreign", "local": "Tunisian", "none": "not specified", "unknown": "not available in the data",
        "nolot": "No plot matches; widen your criteria or contact AFI.",
        "relaxed": "Criteria relaxed to find plots: {what}.",
        "lot": "{ref} — {zone} ({gov}): {surface} m², {prix} DT/m², total {total} DT, status {statut}.",
        "why": "Why: {why}",
        "ok": "{secteur} allowed in {zone}.", "ko": "{secteur} NOT allowed in {zone}.",
        "unk": "{secteur} in {zone}: specifications not available in the data, to be confirmed with AFI.",
        "neigh": "High-nuisance neighbours in {zone}: {v}.", "neigh_s": "Sensitive neighbours in {zone}: {v}.",
        "inc": "{gov}: regional development group {g}; estimated land aid {taux} %.",
        "inc_ex": "Example plot {lot}: {total} DT → estimated net cost {net} DT.",
        "inc_none": "{gov}: no regional development group in the data.",
        "inc_note": "Indicative estimate; APII confirms eligibility and amounts.",
        "inc_zone_yes": "{gov}: regional development areas — {zones}.",
        "inc_zone_no": "{gov}: outside regional development areas — {zones}.",
        "inc_zone_note": "Incentives depend on the area and the project; APII confirms eligibility and amounts.",
        "conditions": "Conditions", "pieces": "Documents", "frais": "Fees", "lieu": "Where to file", "source": "Source", "lien": "Link",
        "src_data": "Zone and plot data: {src}.", "date": "Date", "ref": "Study reference",
        "statut": {"disponible": "available", "reserve": "reserved", "enchere": "auction"},
        "reasons": {"lieu": "requested location", "surface": "suitable size", "budget": "within budget", "prix_m2": "price/m² met",
                    "proximite": "near {c} ({km} km)", "autorise": "activity allowed", "zdr": "regional development area",
                    "zdr_zone": "regional development area", "autorise_inconnu": "allowed activities to be confirmed",
                    "moins_cher": "cheapest", "enchere": "auction sale"},
    },
    "ar": {
        "title": "دراسة مشروع استثماري", "sub": "تقرير أعدته دليلة، مساعدة الوكالة العقارية الصناعية",
        "demo": "بيانات تجريبية — المناطق والمقاسم والأسعار والإجراءات وهمية وتعوض ببيانات الوكالة.",
        "projet": "1. مشروعك", "lots": "2. المقاسم المقترحة", "compat": "3. التوافق والجوار",
        "avantages": "4. الامتيازات التقديرية", "orient": "5. الهياكل التي يجب الاتصال بها", "proc": "6. الخطوة الموالية: اقتناء مقسم",
        "sources": "المصادر والحدود",
        "q": ["القطاع", "المنتوج / الخدمة", "المساحة المطلوبة", "ميزانية الأرض", "الولاية", "القرب من",
              "مواطن الشغل", "الطاقة", "تاريخ الانطلاق", "صفة المستثمر"],
        "foreign": "أجنبي", "local": "تونسي", "none": "غير محدد", "unknown": "غير متوفر في البيانات",
        "nolot": "لا يوجد مقسم مطابق؛ وسع معاييرك أو اتصل بالوكالة.",
        "relaxed": "تم تخفيف المعايير لإيجاد مقاسم: {what}.",
        "lot": "{ref} — {zone} ({gov}): {surface} م²، {prix} د/م²، الجملة {total} د، الحالة: {statut}.",
        "why": "السبب: {why}",
        "ok": "{secteur} مسموح به في {zone}.", "ko": "{secteur} غير مسموح به في {zone}.",
        "unk": "{secteur} في {zone}: كراس الشروط غير متوفر في البيانات، يجب التأكد لدى الوكالة.",
        "neigh": "جوار ذو إزعاج مرتفع في {zone}: {v}.", "neigh_s": "أنشطة حساسة مجاورة في {zone}: {v}.",
        "inc": "{gov}: مجموعة التنمية الجهوية {g}؛ منحة تقديرية على الأرض {taux} %.",
        "inc_ex": "مثال المقسم {lot}: {total} د ← الكلفة الصافية التقديرية {net} د.",
        "inc_none": "{gov}: لا توجد مجموعة تنمية جهوية في البيانات.",
        "inc_note": "تقدير أولي؛ وكالة النهوض بالصناعة والتجديد تؤكد الأهلية والمبالغ.",
        "inc_zone_yes": "{gov}: مناطق تنمية جهوية — {zones}.",
        "inc_zone_no": "{gov}: مناطق خارج التنمية الجهوية — {zones}.",
        "inc_zone_note": "الامتيازات مرتبطة بالمنطقة وبالمشروع؛ وكالة النهوض بالصناعة والتجديد تؤكد الأهلية والمبالغ.",
        "conditions": "الشروط", "pieces": "الوثائق", "frais": "المعاليم", "lieu": "مكان الإيداع", "source": "المصدر", "lien": "الرابط",
        "src_data": "بيانات المناطق والمقاسم: {src}.", "date": "التاريخ", "ref": "مرجع الدراسة",
        "statut": {"disponible": "متاح", "reserve": "محجوز", "enchere": "بتة"},
        "reasons": {"lieu": "المكان المطلوب", "surface": "مساحة مناسبة", "budget": "في حدود الميزانية", "prix_m2": "سعر المتر مناسب",
                    "proximite": "قريب من {c} ({km} كم)", "autorise": "النشاط مسموح", "zdr": "منطقة تنمية جهوية",
                    "zdr_zone": "منطقة تنمية جهوية", "autorise_inconnu": "الأنشطة المسموح بها للتأكيد",
                    "moins_cher": "الأرخص", "enchere": "بيع بالبتة"},
    },
}
_COM_AR = {"port": "الميناء", "aeroport": "المطار", "autoroute": "الطريق السيارة", "gare": "محطة القطار"}
_COM_EN = {"port": "port", "aeroport": "airport", "autoroute": "motorway", "gare": "railway station"}


def pdf_lang(variant: str) -> str:
    if variant.endswith("_arab") or variant == "ar":
        return "ar"
    if variant in {"en", "de", "tr"}:
        return "en"
    return "fr"


def langue_du_rapport(variant: str) -> str:
    """Langue du PDF. L'arabe exige une police Unicode : sans elle, un rapport lisible en français."""
    lang = pdf_lang(variant)
    if lang == "ar" and _font_paths()[0] is None:
        return "fr"
    return lang


def _font_paths() -> tuple[Path | None, Path | None]:
    candidates = [
        (Path("C:/Windows/Fonts/arial.ttf"), Path("C:/Windows/Fonts/arialbd.ttf")),
        (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"), Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf")),
        (Path("/usr/share/fonts/dejavu/DejaVuSans.ttf"), Path("/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf")),
        (Path("/Library/Fonts/Arial Unicode.ttf"), None),
    ]
    for regular, bold in candidates:
        if regular.exists():
            return regular, bold if bold and bold.exists() else None
    return None, None


# Sans police Unicode (serveur sans polices système, ex. Vercel) : équivalents Latin-1 plutôt que « ? »
_LATIN1 = str.maketrans({"—": "-", "–": "-", "‑": "-", "’": "'", "‘": "'", "“": '"', "”": '"', "…": "...",
                         "•": "-", "≤": "<=", "≥": ">=", "→": "->", " ": " ", " ": " ", "‏": ""})


class _Report(FPDF):
    def __init__(self, lang: str, demo: bool) -> None:
        super().__init__(format="A4")
        self.lang, self.demo = lang, demo
        self.rtl = lang == "ar"
        regular, bold = _font_paths()
        self.unicode = regular is not None
        if self.unicode:
            self.add_font("body", "", str(regular))
            self.add_font("body", "B", str(bold or regular))
            self.family_name = "body"
            if self.rtl:
                try:
                    self.set_text_shaping(use_shaping_engine=True, direction="rtl", script="arab", language="ara")
                except Exception:  # noqa: BLE001 - uharfbuzz absent : texte non lié, mais lisible
                    pass
        else:
            self.family_name = "helvetica"
        self.set_auto_page_break(True, margin=18)
        self.set_margins(16, 16, 16)

    def _t(self, text: str) -> str:
        if self.unicode:
            return text
        return text.translate(_LATIN1).encode("latin-1", "replace").decode("latin-1")

    def header(self) -> None:
        # Logo de l'AFI (côté début de lecture), titre du rapport à l'opposé, filet bleu
        logo = FRONTEND_DIR / "img" / "afi-logo-512.png"
        if logo.is_file():
            self.image(str(logo), x=178 if self.rtl else 16, y=5, h=15)
        else:
            self.set_font(self.family_name, "B", 12)
            self.set_text_color(25, 90, 141)
            self.set_xy(16, 9)
            self.cell(30, 6, "AFI", align="R" if self.rtl else "L")
        self.set_text_color(25, 90, 141)
        self.set_font(self.family_name, "B", 9)
        self.set_xy(16, 10)
        self.cell(178, 6, self._t("AFI — Dalila"), align="L" if self.rtl else "R")
        self.set_draw_color(11, 179, 227)
        self.set_line_width(0.6)
        self.line(16, 22.5, 194, 22.5)
        self.set_line_width(0.2)
        self.set_text_color(18, 64, 106)
        self.set_y(27)

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font(self.family_name, "", 8)
        self.set_text_color(110, 110, 110)
        self.cell(0, 6, f"{self.page_no()}", align="C")

    def h1(self, text: str) -> None:
        self.set_font(self.family_name, "B", 17)
        self.set_text_color(18, 64, 106)
        self.multi_cell(0, 9, self._t(text), align="R" if self.rtl else "L", new_x="LMARGIN", new_y="NEXT")

    def h2(self, text: str) -> None:
        self.ln(3)
        self.set_font(self.family_name, "B", 12.5)
        self.set_text_color(25, 90, 141)
        self.multi_cell(0, 7, self._t(text), align="R" if self.rtl else "L", new_x="LMARGIN", new_y="NEXT")
        self.set_draw_color(11, 179, 227)
        self.line(16, self.get_y(), 194, self.get_y())
        self.ln(1.5)

    def para(self, text: str, size: float = 10, bold: bool = False, color: tuple[int, int, int] = (30, 30, 30)) -> None:
        self.set_font(self.family_name, "B" if bold else "", size)
        self.set_text_color(*color)
        self.multi_cell(0, 5.4, self._t(text), align="R" if self.rtl else "L", new_x="LMARGIN", new_y="NEXT")

    def banner(self, text: str) -> None:
        self.set_fill_color(255, 230, 0)
        self.set_text_color(18, 64, 106)
        self.set_font(self.family_name, "B", 9)
        self.multi_cell(0, 6, self._t(text), align="C", fill=True, new_x="LMARGIN", new_y="NEXT")
        self.ln(2)


def _n(value: float | None, lang: str) -> str:
    return fmt_num(value, "en" if lang == "en" else "fr")


def _gov_name(code: str, lang: str) -> str:
    for g in GOUVERNORATS:
        if g[0] == code:
            return g[2] if lang == "ar" else g[3] if lang == "en" else g[1]
    return code


def _com_name(code: str, lang: str) -> str:
    if lang == "ar":
        return _COM_AR.get(code, code)
    if lang == "en":
        return _COM_EN.get(code, code)
    return COMMODITES.get(code, (code, []))[0].lower()


def _reasons_text(raisons: list, lang: str) -> str:
    tr = L[lang]["reasons"]
    out = []
    for code, params in raisons:
        if code == "proximite":
            out.append(tr["proximite"].format(c=_com_name(params["commodite"], lang), km=_n(params["km"], lang)))
        elif code in tr:
            out.append(tr[code])
    return ", ".join(out)


def write_pdf(path: Path, etude: ChatbotEtude, reponses: dict, analysis: dict) -> Path:
    settings = get_settings()
    lang = langue_du_rapport(etude.langue)
    tx = L[lang]
    demo = bool(analysis.get("demo", settings.demo_mode))
    pdf = _Report(lang, demo)
    pdf.add_page()
    pdf.h1(tx["title"])
    pdf.para(tx["sub"], 10, color=(80, 80, 80))
    pdf.para(f"{tx['date']} : {_now().strftime('%d/%m/%Y')} — {tx['ref']} : E-{etude.id:05d}", 9, color=(80, 80, 80))
    pdf.ln(2)

    # 1. Projet
    pdf.h2(tx["projet"])
    for i, label in enumerate(tx["q"], start=1):
        rep = reponses.get(f"q{i}") or {}
        value = rep.get("texte") or tx["none"]
        if i == 1 and rep.get("secteurs"):
            value = ", ".join(i18n.secteur(lang, s) for s in rep["secteurs"]) + f" ({rep.get('texte', '')})"
        elif i == 3 and rep.get("surface"):
            value = f"{_n(rep['surface'], lang)} m²"
        elif i == 4 and rep.get("budget"):
            value = f"{_n(rep['budget'], lang)} DT"
        elif i == 5 and rep.get("gouvernorats"):
            value = ", ".join(_gov_name(c, lang) for c in rep["gouvernorats"])
        elif i == 6 and rep.get("proximites") is not None and "texte" in rep:
            value = ", ".join(_com_name(c, lang) for c in rep["proximites"]) or tx["none"]
        elif i == 7 and rep.get("emplois") is not None:
            value = _n(rep["emplois"], lang)
        elif i == 10 and "etranger" in rep:
            value = tx["foreign"] if rep["etranger"] else tx["local"]
        pdf.para(f"• {label} : {value}", 10)

    # 2. Lots
    pdf.h2(tx["lots"])
    res: tools.SearchResult = analysis["recherche"]
    if not res.lots:
        pdf.para(tx["nolot"])
    else:
        if res.relaxe:
            pdf.para(tx["relaxed"].format(what=", ".join(res.relaxe)), 9, color=(232, 80, 30))
        for f in res.lots:
            pdf.para(tx["lot"].format(ref=f.reference, zone=f.zone_nom, gov=_gov_name(f.gouvernorat_code, lang),
                                      surface=_n(f.surface, lang), prix=_n(f.prix_m2, lang), total=_n(f.prix_total, lang),
                                      statut=tx["statut"].get(f.statut, f.statut)), 10, bold=True)
            why = _reasons_text(f.raisons, lang)
            if why:
                pdf.para(tx["why"].format(why=why), 9, color=(60, 60, 60))
            pdf.ln(1)

    # 3. Compatibilité
    compat: tools.CompatResult | None = analysis["compatibilite"]
    if compat and compat.resultats:
        pdf.h2(tx["compat"])
        for r in compat.resultats:
            key = {"autorisee": "ok", "interdite": "ko"}.get(r.statut, "unk")
            pdf.para(tx[key].format(secteur=i18n.secteur(lang, r.secteur), zone=r.zone_nom), 10,
                     color={"ok": (0, 143, 57), "ko": (232, 80, 30)}.get(key, (80, 80, 80)))
            if r.voisins_nuisants:
                pdf.para(tx["neigh"].format(zone=r.zone_nom, v=", ".join(r.voisins_nuisants)), 9, color=(232, 80, 30))
            if r.voisins_sensibles:
                pdf.para(tx["neigh_s"].format(zone=r.zone_nom, v=", ".join(r.voisins_sensibles)), 9, color=(232, 80, 30))

    # 4. Avantages
    if analysis["avantages"]:
        pdf.h2(tx["avantages"])
        for inc in analysis["avantages"]:
            gov = _gov_name(inc.gouvernorat_code, lang)
            if inc.par_zone:
                if inc.zones_zdr:
                    pdf.para(tx["inc_zone_yes"].format(gov=gov, zones=", ".join(n for _i, n in inc.zones_zdr)), 10)
                if inc.zones_hors_zdr:
                    pdf.para(tx["inc_zone_no"].format(gov=gov, zones=", ".join(n for _i, n in inc.zones_hors_zdr)), 10)
            elif inc.groupe_zdr and inc.taux:
                pdf.para(tx["inc"].format(gov=gov, g=inc.groupe_zdr, taux=_n(inc.taux * 100, lang)), 10)
                if inc.exemple_lot and inc.cout_net is not None:
                    pdf.para(tx["inc_ex"].format(lot=inc.exemple_lot.reference, total=_n(inc.exemple_lot.prix_total, lang),
                                                 net=_n(inc.cout_net, lang)), 9, color=(60, 60, 60))
            else:
                pdf.para(tx["inc_none"].format(gov=gov), 10)
        first = analysis["avantages"][0]
        note = tx["inc_zone_note"] if first.par_zone else tx["inc_note"]
        pdf.para(note + f" ({first.source})" + (f" — {first.lien}" if first.lien else ""), 8.5, color=(100, 100, 100))

    # 5. Orientation
    if analysis["orientation"]:
        pdf.h2(tx["orient"])
        for o in analysis["orientation"]:
            pdf.para(f"• {o.nom} — {o.url or tx['unknown']}", 10)

    # 6. Procédure d'acquisition
    proc: tools.ProcedureFact | None = analysis["procedure"]
    if proc:
        pdf.h2(tx["proc"])
        unknown = tx["unknown"]
        pdf.para(f"{tx['conditions']} : {proc.conditions or unknown}", 9.5)
        pdf.para(f"{tx['pieces']} : {'; '.join(proc.pieces) if proc.pieces else unknown}", 9.5)
        pdf.para(f"{tx['frais']} : {proc.frais or unknown}", 9.5)
        pdf.para(f"{tx['lieu']} : {proc.lieu_depot or unknown}", 9.5)
        pdf.para(f"{tx['source']} : {proc.source or unknown}", 9.5)
        pdf.para(f"{tx['lien']} : {proc.lien or unknown}", 9.5)

    # Sources
    pdf.h2(tx["sources"])
    src = "Référentiel AFI"
    pdf.para(tx["src_data"].format(src=src), 8.5, color=(100, 100, 100))
    for h in analysis.get("hypotheses") or []:
        pdf.para(f"• {h}", 8.5, color=(100, 100, 100))

    path.parent.mkdir(parents=True, exist_ok=True)
    pdf.output(str(path))
    return path


def pdf_path(filename: str) -> Path | None:
    """Chemin d'un rapport à partir de son nom public (aucun accès hors du dossier des études)."""
    if not re.fullmatch(r"etude-\d+-[A-Za-z0-9_-]{8,20}\.pdf", filename or ""):
        return None
    path = ETUDES_DIR / filename
    return path if path.is_file() else None
