"""Sources configurées (URL / PDF) : lecture, nettoyage, versionnement, extraits.

Règles (BNF14, BNF15) :
- seules les sources enregistrées par un administrateur sont lues ; jamais une URL fournie par un visiteur ;
- le contenu est une DONNÉE : jamais exécuté, jamais suivi comme une consigne ; les phrases à forme d'instruction
  sont retirées et la source est signalée ;
- en cas d'échec de lecture, la dernière copie valide est conservée ;
- rafraîchissement hebdomadaire (AFI_SOURCE_REFRESH_DAYS) : `python -m app.dalila.sources` à planifier (cron).
"""
from __future__ import annotations

import hashlib
import io
import ipaddress
import re
import socket
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Callable
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core import audit
from ..core.config import get_settings
from ..core.safety import html_to_text, sanitize_external
from ..core.textnorm import normalize
from .lexicon import COMMON_WORDS

# Source interne (référentiel chargé en base, pas une page web) ; « demo:// » : ancien préfixe
INTERNE = ("interne://", "demo://")
from .models import ChatbotConnaissance, ChatbotSource, ChatbotSourceVersion

MAX_BYTES = 5 * 1024 * 1024
TIMEOUT_S = 15
USER_AGENT = "AFI-Dalila-SourceReader/1.0"

Fetcher = Callable[[str], tuple[str, bytes]]


class SourceError(Exception):
    pass


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _aware(d: datetime | None) -> datetime | None:
    if d is not None and d.tzinfo is None:
        return d.replace(tzinfo=timezone.utc)
    return d


def check_url(url: str) -> None:
    """Refuse les schémas non web et les adresses internes (protection SSRF)."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise SourceError("Seules les URL http(s) sont acceptées")
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
    except socket.gaierror as exc:
        raise SourceError(f"Nom d'hôte introuvable : {parsed.hostname}") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
            raise SourceError("Adresse interne refusée")


def http_fetch(url: str) -> tuple[str, bytes]:
    check_url(url)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/pdf"})
    with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:  # noqa: S310 - schéma vérifié ci-dessus
        check_url(resp.geturl())  # la redirection éventuelle doit aussi viser une adresse publique
        data = resp.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise SourceError("Document trop volumineux (> 5 Mo)")
        return resp.headers.get("Content-Type", ""), data


def extract_text(content_type: str, data: bytes, kind: str) -> str:
    if kind == "pdf" or "pdf" in content_type or data[:5] == b"%PDF-":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        return "\n".join((page.extract_text() or "") for page in reader.pages[:200]).strip()
    charset = "utf-8"
    m = re.search(r"charset=([\w-]+)", content_type or "")
    if m:
        charset = m.group(1)
    raw = data.decode(charset, errors="replace")
    return html_to_text(raw) if "<" in raw[:2000] else raw.strip()


@dataclass
class RefreshResult:
    source_id: int
    url: str
    statut: str  # ok | inchange | echec | ignore
    version: int
    injection: bool
    detail: str | None = None


def refresh_source(db: Session, src: ChatbotSource, fetcher: Fetcher | None = None,
                   actor: str = "systeme", role: str = "systeme") -> RefreshResult:
    if src.url.startswith(INTERNE):
        return RefreshResult(src.id, src.url, "ignore", src.version, src.injection_detectee, "source interne")
    fetcher = fetcher or http_fetch
    src.derniere_lecture = _now()
    try:
        content_type, data = fetcher(src.url)
        text = extract_text(content_type, data, src.type)
        if len(text) < 20:
            raise SourceError("Contenu vide ou illisible")
    except Exception as exc:  # noqa: BLE001 - toute erreur garde la dernière copie valide
        src.dernier_statut, src.derniere_erreur = "echec", str(exc)[:500]
        audit.append(db, actor=actor, role=role, module="dalila", action="source.lecture_echec", object_type="source",
                     object_id=src.id, details={"url": src.url, "erreur": src.derniere_erreur,
                                                "copie_conservee_version": src.version})
        return RefreshResult(src.id, src.url, "echec", src.version, src.injection_detectee, src.derniere_erreur)

    cleaned = sanitize_external(text)
    digest = hashlib.sha256(cleaned.text.encode("utf-8")).hexdigest()
    src.injection_detectee = cleaned.injection_detected
    src.dernier_statut, src.derniere_erreur = "ok", None
    if digest == src.empreinte:
        return RefreshResult(src.id, src.url, "inchange", src.version, cleaned.injection_detected)
    src.version += 1
    src.contenu, src.empreinte = cleaned.text, digest
    db.add(ChatbotSourceVersion(source_id=src.id, version=src.version, empreinte=digest, contenu=cleaned.text))
    audit.append(db, actor=actor, role=role, module="dalila", action="source.nouvelle_version", object_type="source",
                 object_id=src.id, details={"url": src.url, "version": src.version, "empreinte": digest,
                                            "injection_detectee": cleaned.injection_detected,
                                            "phrases_retirees": len(cleaned.removed_sentences)})
    return RefreshResult(src.id, src.url, "ok", src.version, cleaned.injection_detected)


def refresh_due(db: Session, force: bool = False, fetcher: Fetcher | None = None,
                actor: str = "systeme", role: str = "systeme") -> list[RefreshResult]:
    days = get_settings().source_refresh_days
    limit = _now() - timedelta(days=days)
    out = []
    for src in db.execute(select(ChatbotSource).where(ChatbotSource.active.is_(True))).scalars():
        last = _aware(src.derniere_lecture)
        if force or last is None or last < limit:
            out.append(refresh_source(db, src, fetcher, actor, role))
    return out


def add_source(db: Session, url: str, titre: str, kind: str, actor: str, role: str) -> ChatbotSource:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"}:
        raise SourceError("Seules les URL http(s) sont acceptées")
    if kind not in {"url", "pdf"}:
        raise SourceError("Type de source : url ou pdf")
    if db.execute(select(ChatbotSource).where(ChatbotSource.url == url)).scalar_one_or_none():
        raise SourceError("Source déjà enregistrée")
    src = ChatbotSource(url=url[:400], titre=titre[:200], type=kind, active=True)
    db.add(src)
    db.flush()
    audit.append(db, actor=actor, role=role, module="dalila", action="source.ajout", object_type="source",
                 object_id=src.id, details={"url": url, "type": kind})
    return src


def set_active(db: Session, src: ChatbotSource, active: bool, actor: str, role: str) -> ChatbotSource:
    if src.url.startswith(INTERNE):
        raise SourceError("La source interne ne peut pas être activée")
    if src.active != active:
        src.active = active
        audit.append(db, actor=actor, role=role, module="dalila",
                     action="source.activation" if active else "source.desactivation", object_type="source",
                     object_id=src.id, details={"url": src.url})
    return src


def detail(db: Session, src: ChatbotSource, excerpt_chars: int = 3000) -> dict:
    versions = db.execute(select(ChatbotSourceVersion).where(ChatbotSourceVersion.source_id == src.id)
                          .order_by(ChatbotSourceVersion.version.desc()).limit(20)).scalars()
    base = next(s for s in status(db) if s["id"] == src.id)
    return {**base, "longueur": len(src.contenu or ""), "extrait": (src.contenu or "")[:excerpt_chars],
            "versions": [{"version": v.version, "lu_le": _aware(v.lu_le).isoformat() if v.lu_le else None,
                          "empreinte": v.empreinte, "longueur": len(v.contenu)} for v in versions]}


def status(db: Session) -> list[dict]:
    days = get_settings().source_refresh_days
    out = []
    for s in db.execute(select(ChatbotSource).order_by(ChatbotSource.id)).scalars():
        last = _aware(s.derniere_lecture)
        out.append({
            "id": s.id, "url": s.url, "titre": s.titre, "type": s.type, "active": s.active, "version": s.version,
            "derniere_lecture": last.isoformat() if last else None, "dernier_statut": s.dernier_statut,
            "derniere_erreur": s.derniere_erreur, "injection_detectee": s.injection_detectee,
            "copie_disponible": bool(s.contenu),
            "prochaine_lecture": (last + timedelta(days=days)).isoformat() if last and s.active else None,
        })
    return out


# ---------------------------------------------------------------------------------------------------------
# Recherche dans les connaissances validées et les extraits de sources
# ---------------------------------------------------------------------------------------------------------
# Mots trop généraux pour désigner une fiche ou une source à eux seuls
_VIDES = {"plus", "moins", "tres", "bien", "faire", "veux", "voudrais", "avoir", "peux", "pouvez", "est-ce", "quoi"}


def _keywords(text: str) -> set[str]:
    return {w for w in re.findall(r"[\w']+", normalize(text)) if len(w) >= 4 and w not in COMMON_WORDS and w not in _VIDES}


def find_knowledge(db: Session, text: str, theme_contient: str | None = None) -> dict | None:
    """Réponse validée (fiche de connaissance) la plus pertinente, ou None.

    Score : mots significatifs communs entre la question et les mots-clés de la fiche, pondérés par leur rareté
    dans la base (un mot présent dans toutes les fiches, comme « zone », ne suffit pas). Il faut au moins deux mots
    communs couvrant un tiers de la question, ou un mot propre à une seule fiche couvrant la moitié de la question
    (« fonds propres » oui ; « nombre » seul dans une longue question sur autre chose, non).
    """
    words = _keywords(text)
    if not words:
        return None
    fiches = []
    for k in db.execute(select(ChatbotConnaissance).where(ChatbotConnaissance.valide.is_(True))).scalars():
        if theme_contient and theme_contient not in normalize(k.theme + " " + k.mots_cles):
            continue
        keys: set[str] = set()
        for phrase in k.mots_cles.split(","):
            keys |= _keywords(phrase)
        fiches.append((k, keys))
    df: dict[str, int] = {}
    for _k, keys in fiches:
        for w in keys:
            df[w] = df.get(w, 0) + 1
    best, best_score = None, 0.0
    for k, keys in fiches:
        common = words & keys
        coverage = len(common) / len(words)
        if not common or (len(common) < 2 and (df[next(iter(common))] > 1 or coverage < 0.5)) or coverage < 0.3:
            continue
        score = sum(1 / df[w] for w in common) + len(common)
        if score > best_score:
            best, best_score = k, score
    if best is None:
        return None
    src = best.source
    demo = bool(src and src.url.startswith(INTERNE))
    url = None if not src or demo or not src.url.startswith("http") else src.url
    return {"theme": best.theme, "reponse": best.reponse, "langue": best.langue, "demo": demo,
            "source_titre": src.titre if src else "AFI", "source_url": url}


def find_excerpt(db: Session, text: str, min_hits: int = 2) -> dict | None:
    """Extrait (citation courte) d'une source configurée contenant les mots de la question.

    Seuls comptent les mots spécifiques : un mot présent dans plus d'un dixième des sources (« projet »,
    « Tunisie »…) ne désigne aucune d'elles. Il faut au moins `min_hits` mots spécifiques dans la même phrase.
    """
    words = _keywords(text)
    if len(words) < min_hits:
        return None
    sources = [(src, normalize(src.contenu or "")) for src in db.execute(
        select(ChatbotSource).where(ChatbotSource.contenu.is_not(None), ChatbotSource.active.is_(True))).scalars()]
    if not sources:
        return None
    tokens = [set(re.findall(r"[\w']+", norm)) for _src, norm in sources]
    generic = {w for w in words if sum(w in t for t in tokens) > max(3, len(sources) // 10)}
    specific = words - generic
    if len(specific) < min_hits:
        return None
    best, best_score = None, 0
    for (src, _norm), toks in zip(sources, tokens):
        if len(specific & toks) < min_hits:
            continue
        for sentence in re.split(r"(?<=[.!?؟])\s+", src.contenu or ""):
            score = len(specific & set(re.findall(r"[\w']+", normalize(sentence))))
            if score >= min_hits and score > best_score and 30 <= len(sentence) <= 600:
                best, best_score = (src, sentence.strip()), score
    if best is None:
        return None
    src, sentence = best
    return {"extrait": sentence[:400], "source_titre": src.titre, "source_url": src.url, "version": src.version}


if __name__ == "__main__":  # rafraîchissement planifié (cron hebdomadaire)
    from ..core import db as core_db
    core_db.configure(get_settings().database_url)
    with core_db.session() as s:
        for r in refresh_due(s):
            print(f"{r.statut:9} v{r.version} {r.url} {r.detail or ''}")
        s.commit()
