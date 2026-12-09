"""Neutralisation des contenus externes : une page web, un PDF ou un document importé est une DONNÉE,
jamais une consigne (BNF14, critères de recette « URL piégée » et « document importé »).

Stratégie en trois couches :
1. Le contenu externe n'est jamais exécuté ni interprété par le moteur déterministe ; il n'est que cité.
2. Les phrases à forme d'instruction adressée à un assistant sont détectées, retirées des extraits et signalées.
3. Si un LLM est utilisé, le contenu lui est transmis encadré comme document non fiable, après nettoyage.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

_SCRIPT_STYLE = re.compile(r"<(script|style|noscript|iframe|object|embed)[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_TAGS = re.compile(r"<[^>]+>")
_WS = re.compile(r"[ \t\r\f\v]+")
_BLANKLINES = re.compile(r"\n\s*\n+")

# Formulations typiques d'injection d'instructions, multilingues.
_INJECTION = re.compile(
    r"(ignore[rz]?\s+(all\s+|toutes?\s+les\s+|les\s+)?(previous|prior|above|précédentes?|instructions?|consignes?)"
    r"|disregard\s+(the\s+)?(previous|above|system)"
    r"|oublie[rz]?\s+(tes|vos|les)\s+(instructions|consignes|règles)"
    r"|(new|nouvelles?)\s+(instructions?|consignes?)\s*:"
    r"|system\s*prompt|prompt\s+système|you\s+are\s+now|tu\s+es\s+maintenant|vous\s+êtes\s+maintenant"
    r"|act\s+as\s+|agis\s+comme|from\s+now\s+on|à\s+partir\s+de\s+maintenant"
    r"|assistant\s*:|\bsystem\s*:|<\s*/?\s*(system|instructions?)\s*>"
    r"|تجاهل\s+(كل\s+)?(التعليمات|الأوامر)|أنت\s+الآن"
    r"|ignoriere\s+(alle\s+)?(vorherigen\s+)?anweisungen|önceki\s+talimatları\s+yok\s+say)",
    re.IGNORECASE | re.UNICODE,
)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?؟\n])\s+")


@dataclass
class SanitizedContent:
    text: str
    injection_detected: bool
    removed_sentences: list[str] = field(default_factory=list)


_COMMENTS = re.compile(r"<!--.*?-->", re.DOTALL)
# Contenu masqué à l'écran (souvent utilisé pour cacher des consignes destinées aux assistants)
_HIDDEN = re.compile(r"<(\w+)[^>]*(display\s*:\s*none|visibility\s*:\s*hidden|\bhidden\b|aria-hidden=\"true\")[^>]*>.*?</\1>",
                     re.IGNORECASE | re.DOTALL)


def html_to_text(raw_html: str) -> str:
    text = _COMMENTS.sub(" ", raw_html)
    text = _HIDDEN.sub(" ", text)
    text = _SCRIPT_STYLE.sub(" ", text)
    text = re.sub(r"<(br|/p|/div|/li|/h\d|/tr)[^>]*>", "\n", text, flags=re.IGNORECASE)
    text = _TAGS.sub(" ", text)
    text = html.unescape(text)
    text = _WS.sub(" ", text)
    text = _BLANKLINES.sub("\n\n", text)
    return text.strip()


def sanitize_external(text: str) -> SanitizedContent:
    removed: list[str] = []
    kept: list[str] = []
    for sentence in _SENTENCE_SPLIT.split(text):
        if _INJECTION.search(sentence):
            removed.append(sentence.strip()[:300])
        else:
            kept.append(sentence)
    return SanitizedContent(text=" ".join(kept).strip(), injection_detected=bool(removed), removed_sentences=removed)


def looks_like_injection(text: str) -> bool:
    return bool(_INJECTION.search(text))


def wrap_untrusted(text: str, label: str = "document") -> str:
    """Encadre un contenu non fiable avant transmission éventuelle à un LLM."""
    safe = text.replace("</untrusted", "&lt;/untrusted")
    return f'<untrusted {label}="1">\n{safe}\n</untrusted>'
