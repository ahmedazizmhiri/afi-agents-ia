"""Normalisation de texte multilingue : accents, arabe, arabizi, nombres."""
from __future__ import annotations

import re
import unicodedata

_AR_DIACRITICS = re.compile(r"[ؐ-ًؚ-ٰٟۖ-ۭـ]")
_AR_MAP = str.maketrans({
    "أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا",
    "ة": "ه", "ى": "ي", "ؤ": "و", "ئ": "ي",
    "٠": "0", "١": "1", "٢": "2", "٣": "3", "٤": "4", "٥": "5", "٦": "6", "٧": "7", "٨": "8", "٩": "9",
    "۰": "0", "۱": "1", "۲": "2", "۳": "3", "۴": "4", "۵": "5", "۶": "6", "۷": "7", "۸": "8", "۹": "9",
    "،": ",", "؟": "?", "٫": ",", "٬": " ",
})
_ARABIC_CHAR = re.compile(r"[؀-ۿ]")
_LATIN_CHAR = re.compile(r"[A-Za-zÀ-ÿĞğİıŞşÇçÖöÜüßÄä]")


def strip_accents(text: str) -> str:
    # Conserver ı/ş/ğ distincts serait utile pour la détection : on la fait AVANT de normaliser.
    text = text.replace("ı", "i").replace("İ", "i").replace("ß", "ss")
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def normalize_arabic(text: str) -> str:
    return _AR_DIACRITICS.sub("", text).translate(_AR_MAP)


def normalize(text: str) -> str:
    """Forme canonique pour la recherche lexicale : minuscules, sans accents, arabe normalisé."""
    text = normalize_arabic(text)
    text = strip_accents(text.lower())
    text = text.replace("’", "'").replace("m²", "m2")
    text = re.sub(r"[^\w\s'/%.,+-]", " ", text, flags=re.UNICODE)
    return re.sub(r"\s+", " ", text).strip()


def script_counts(text: str) -> tuple[int, int]:
    return len(_ARABIC_CHAR.findall(text)), len(_LATIN_CHAR.findall(text))


def tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[\s,;:!?()\"'«»/]+", normalize(text)) if t]


_NUM = re.compile(r"\d{1,3}(?:[   .]\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?")


def parse_number(raw: str) -> float | None:
    """Convertit « 12 500 », « 12.500 », « 1,5 », « 12500 » en nombre."""
    s = raw.strip().replace(" ", " ").replace(" ", " ")
    if re.fullmatch(r"\d{1,3}(?:[ .]\d{3})+(?:,\d+)?", s):
        s = s.replace(" ", "").replace(".", "").replace(",", ".")
    else:
        s = s.replace(" ", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def numbers_in(text: str) -> list[float]:
    """Tous les nombres d'un texte (utilisé par le garde-fou factuel)."""
    out = []
    for m in _NUM.finditer(normalize_arabic(text)):
        value = parse_number(m.group(0))
        if value is not None:
            out.append(value)
    return out


def fmt_num(value: float | int | None, lang: str = "fr", decimals: int = 0) -> str:
    """Format unique pour toutes les langues : séparateur de milliers = espace (cohérence BNF13)."""
    if value is None:
        return "—"
    if decimals == 0 or float(value).is_integer():
        s = f"{round(value):,}".replace(",", " ")
    else:
        s = f"{value:,.{decimals}f}".replace(",", " ")
        if lang != "en":
            s = s.replace(".", ",")
    return s
