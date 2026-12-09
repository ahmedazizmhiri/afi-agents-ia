"""Détection de langue, de dialecte et d'écriture (8 langues + arabizi, code-switching).

Règles :
- l'écriture de la question décide de l'écriture de la réponse (arabizi → arabizi, arabe → arabe RTL) ;
- le tunisien, l'algérien, le libyen et l'arabe standard sont distingués par des marqueurs dialectaux ;
- un message court ou ambigu (« ok », « 3000 m2 ») garde la langue précédente de la conversation ;
- l'indication `lang` de l'interface n'est utilisée que si la détection n'est pas concluante.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..core.textnorm import normalize, normalize_arabic, script_counts
from .lexicon import ARABIC_DIALECT_MARKERS, ARABIZI_MARKERS, STOPWORDS

LANGS = ("tn", "fr", "en", "ar", "dz", "ly", "de", "tr")
DIALECTS = ("tn", "dz", "ly")
RTL_VARIANTS = {"ar", "tn_arab", "dz_arab", "ly_arab"}

_ARABIZI_TOKEN = re.compile(r"^(?=.*[a-z])(?=.*[235789])[a-z235789']+$")
_NOT_ARABIZI = re.compile(r"^(\d+(km|m2|m|ha|dt|k|mn|md|h|min|eme|er|e|x)|[a-z]{1,2}\d)$")
_AR_PREFIXES = ("وبال", "فال", "بال", "وال", "لل", "ال", "و", "ب", "ف", "ل", "ك")

_N_ARABIZI = {k: {normalize(w) for w in v} for k, v in ARABIZI_MARKERS.items()}
_N_ARABIC = {k: {normalize_arabic(w) for w in v} for k, v in ARABIC_DIALECT_MARKERS.items()}
_N_STOP = {k: {normalize(w) for w in v} for k, v in STOPWORDS.items()}


@dataclass
class LangResult:
    lang: str
    script: str  # "arab" | "latn"
    confidence: float
    scores: dict[str, float] = field(default_factory=dict)

    @property
    def variant(self) -> str:
        if self.lang in DIALECTS:
            return f"{self.lang}_{self.script}"
        return self.lang

    @property
    def rtl(self) -> bool:
        return self.variant in RTL_VARIANTS


def variant_of(lang: str, script: str) -> str:
    return f"{lang}_{script}" if lang in DIALECTS else lang


def _arabic_tokens(text: str) -> list[str]:
    toks = re.findall(r"[؀-ۿ]+", normalize_arabic(text))
    out = []
    for t in toks:
        out.append(t)
        for p in _AR_PREFIXES:
            if t.startswith(p) and len(t) - len(p) >= 2:
                out.append(t[len(p):])
                break
    return out


def detect(text: str, hint: str | None = None, previous: LangResult | None = None) -> LangResult:
    n_ar, n_lat = script_counts(text)
    hint = hint if hint in LANGS else None

    if n_ar == 0 and n_lat == 0:  # chiffres, ponctuation, émoji…
        if previous:
            return LangResult(previous.lang, previous.script, 0.3)
        return LangResult(hint or "fr", "arab" if hint in {"ar"} else "latn", 0.2)

    if n_ar >= n_lat:
        toks = set(_arabic_tokens(text))
        scores = {k: float(len(toks & markers)) for k, markers in _N_ARABIC.items()}
        best_dialect = max(DIALECTS, key=lambda d: (scores[d], d == "tn"))
        if scores[best_dialect] > 0 and scores[best_dialect] >= scores["ar"]:
            if previous and previous.lang in DIALECTS and scores.get(previous.lang, 0) == scores[best_dialect]:
                best_dialect = previous.lang
            return LangResult(best_dialect, "arab", min(1.0, 0.5 + 0.2 * scores[best_dialect]), scores)
        if scores["ar"] == 0 and previous and previous.script == "arab":
            return LangResult(previous.lang, "arab", 0.5, scores)
        if scores["ar"] == 0 and hint in DIALECTS:
            return LangResult(hint, "arab", 0.5, scores)
        return LangResult("ar", "arab", 0.6 + 0.1 * scores["ar"], scores)

    # Écriture latine : langues européennes ou arabizi
    raw_lower = text.lower()
    toks = normalize(text).split()
    tokset = set(toks)
    digit_tokens = sum(1 for t in toks if _ARABIZI_TOKEN.match(t) and not _NOT_ARABIZI.match(t))
    dialect_scores = {k: float(len(tokset & m)) for k, m in _N_ARABIZI.items()}
    euro_scores = {k: float(len(tokset & m)) for k, m in _N_STOP.items()}
    euro_scores["de"] += 2 * len(re.findall(r"[äöüß]", raw_lower))
    euro_scores["tr"] += 2 * len(re.findall(r"[şğı]", raw_lower)) + (1 if "İ" in text else 0)
    euro_scores["fr"] += 0.5 * len(re.findall(r"[éèêàùç]", raw_lower))

    best_dialect = max(DIALECTS, key=lambda d: (dialect_scores[d], d == "tn"))
    arabizi_score = dialect_scores[best_dialect] + 1.5 * digit_tokens
    best_euro = max(euro_scores, key=lambda k: euro_scores[k])
    scores = {**{f"arabizi_{k}": v for k, v in dialect_scores.items()}, **euro_scores, "digit_tokens": float(digit_tokens)}

    if arabizi_score >= 1 and arabizi_score >= euro_scores[best_euro]:
        if dialect_scores[best_dialect] == 0:
            best_dialect = previous.lang if previous and previous.lang in DIALECTS else (hint if hint in DIALECTS else "tn")
        elif previous and previous.lang in DIALECTS and dialect_scores[previous.lang] == dialect_scores[best_dialect]:
            best_dialect = previous.lang
        return LangResult(best_dialect, "latn", min(1.0, 0.4 + 0.15 * arabizi_score), scores)

    if euro_scores[best_euro] == 0:
        if previous:
            return LangResult(previous.lang, previous.script, 0.3, scores)
        if hint:
            return LangResult(hint, "arab" if hint == "ar" else "latn", 0.3, scores)
        return LangResult("fr", "latn", 0.2, scores)
    # Égalité ou quasi-égalité : la langue précédente l'emporte
    if previous and previous.script == "latn" and previous.lang in euro_scores and \
            euro_scores[previous.lang] >= euro_scores[best_euro] - 0.5:
        return LangResult(previous.lang, "latn", 0.5, scores)
    return LangResult(best_euro, "latn", min(1.0, 0.4 + 0.15 * euro_scores[best_euro]), scores)

