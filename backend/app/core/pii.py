"""Anonymisation des données personnelles avant apprentissage ou envoi à un moteur externe (BNF9, BNF16).

Masque : e-mails, téléphones, CIN (8 chiffres), RNE / matricule fiscal, IBAN/RIB, noms introduits par une
formule (« je m'appelle », « my name is », « اسمي », « esmi »…) ou par une civilité (M., Mme, السيد…).
Le masquage est volontairement large : mieux vaut perdre un mot que d'apprendre une donnée personnelle.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

_UNIT_AFTER = r"(?!\s*(?:dt|tnd|dinars?|د|دينار|m2|m²|m\b|ha\b|metres?|mètres?|€|eur|euros?|%|k\b|alf|malyoun|ألف|الف|مليون))"

_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+", re.UNICODE)),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){3,7}\b")),
    ("RIB", re.compile(r"\b\d{2}\s?\d{3}\s?\d{13}\s?\d{2}\b")),
    # RNE / matricule fiscal tunisien : 7 chiffres + lettre, éventuellement /A/M/000
    ("RNE", re.compile(r"\b\d{7}\s?[/-]?\s?[A-Za-z](?:\s?[/-]?\s?[A-Za-z]){0,2}(?:\s?[/-]?\s?\d{3})?\b")),
    # Téléphones : +216 xx xxx xxx, 00216…, formats internationaux
    ("TEL", re.compile(r"(?:\+|00)\d{1,3}[\s.-]?\d{1,4}(?:[\s.-]?\d{2,4}){2,4}")),
    ("TEL", re.compile(r"\b[2-9]\d[\s.-]\d{3}[\s.-]\d{3}\b")),
    # CIN : 8 chiffres isolés qui ne sont pas un montant / une surface
    ("CIN", re.compile(r"\b\d{8}\b" + _UNIT_AFTER, re.IGNORECASE)),
]

_NAME_INTRO = re.compile(
    r"(?P<intro>je m['’]appelle|mon nom est|mon nom c['’]est|my name is|i am called|ich heiße|ich heisse|"
    r"mein name ist|benim adım|adım|ismim|esmi|ismi|smiti|ana esmi|اسمي|إسمي|انا اسمي)\s+"
    r"(?P<name>[\w’'-]+(?:\s+[\w’'-]+){0,2})",
    re.IGNORECASE | re.UNICODE,
)
_CIVILITY = re.compile(
    r"\b(?P<civ>M\.|Mr\.?|Mrs\.?|Mme|Mlle|Monsieur|Madame|Herr|Frau|Bay|Bayan|Si)\s+"
    r"(?P<name>[A-ZÀ-Ý][\w’'-]+(?:\s+[A-ZÀ-Ý][\w’'-]+){0,2})",
    re.UNICODE,
)
_CIVILITY_AR = re.compile(r"(?P<civ>السيد|السيدة|الآنسة|سي)\s+(?P<name>[؀-ۿ]+(?:\s+[؀-ۿ]+)?)")


@dataclass
class ScrubResult:
    text: str
    found: list[str] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not self.found


def scrub(text: str) -> ScrubResult:
    found: list[str] = []
    out = text

    def _sub_name(match: re.Match[str]) -> str:
        found.append("NOM")
        prefix = match.group("intro") if "intro" in match.groupdict() and match.group("intro") else match.group("civ")
        return f"{prefix} [NOM]"

    out = _NAME_INTRO.sub(_sub_name, out)
    out = _CIVILITY.sub(_sub_name, out)
    out = _CIVILITY_AR.sub(_sub_name, out)
    for label, pattern in _PATTERNS:
        def _sub(match: re.Match[str], _label: str = label) -> str:
            found.append(_label)
            return f"[{_label}]"
        out = pattern.sub(_sub, out)
    return ScrubResult(text=out, found=found)


def contains_pii(text: str) -> bool:
    return not scrub(text).clean
