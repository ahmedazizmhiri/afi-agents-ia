"""Référentiel juridique versionné : documents, passages, hiérarchie des sources, recherche et détection de conflits.

Règles (cadrage §4.6) :
- hiérarchie : 1 texte réglementaire publié (JORT) > 2 doctrine ONMP/HAICOP > 3 instruction interne AFI
  > 4 document/clauses du marché > 5 recommandation ;
- en cas de contradiction ou de doute : exposer les sources, indiquer le conflit, demander une validation
  humaine — ne jamais trancher silencieusement ;
- un document importé est une DONNÉE : il est nettoyé (core.safety), ses passages à forme d'instruction sont
  retirés et signalés ; il reste inactif (« projet ») jusqu'à activation par l'administrateur juridique.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from ..core.safety import sanitize_external
from ..core.textnorm import normalize
from .models import DocumentJuridique, PassageJuridique

RANGS = {
    1: "Texte réglementaire publié (JORT)",
    2: "Doctrine / interprétation ONMP-HAICOP",
    3: "Instruction interne AFI",
    4: "Document / clauses du marché",
    5: "Recommandation",
}
STATUTS = ("en_vigueur", "modifie", "abroge", "remplace", "projet")

_STOP = {
    "le", "la", "les", "de", "des", "du", "un", "une", "et", "ou", "en", "a", "au", "aux", "pour", "par", "sur",
    "dans", "est", "quel", "quelle", "quels", "quelles", "que", "qui", "quoi", "ce", "cette", "il", "elle", "on",
    "delai", "regle", "article", "selon", "apres", "avant", "jours", "jour", "texte",
    "في", "من", "على", "ما", "هو", "هي", "الى", "عن", "ان", "متاع", "شنوه", "اش",
}
_ARTICLE_SPLIT = re.compile(r"(?im)^(?:\s*)(article\s+\d+[\w-]*|art\.\s*\d+[\w-]*|الفصل\s+\d+)\s*[.:\-–]?\s*")


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _history(doc: DocumentJuridique) -> list[dict[str, Any]]:
    return json.loads(doc.historique_json or "[]")


def _add_history(doc: DocumentJuridique, event: str, by: str, **extra: Any) -> None:
    hist = _history(doc)
    hist.append({"le": datetime.now(timezone.utc).isoformat(timespec="seconds"), "evenement": event, "par": by,
                 **extra})
    doc.historique_json = json.dumps(hist, ensure_ascii=False)


def citation(passage: PassageJuridique) -> dict[str, Any]:
    doc = passage.document
    return {
        "document_id": doc.id,
        "document": doc.intitule,
        "reference": doc.reference,
        "rang": doc.rang,
        "rang_libelle": RANGS.get(doc.rang, "?"),
        "statut_document": doc.statut,
        "actif": doc.actif,
        "article": passage.article or "article à confirmer — règle non validée",
        "version": passage.version or doc.version or "version à confirmer",
        "lien": doc.url or "lien non disponible",
        "page": passage.page,
    }


def document_dict(doc: DocumentJuridique, with_passages: bool = False) -> dict[str, Any]:
    out = {
        "id": doc.id, "intitule": doc.intitule, "reference": doc.reference,
        "date_texte": doc.date_texte.isoformat() if doc.date_texte else None,
        "auteur": doc.auteur,
        "date_publication": doc.date_publication.isoformat() if doc.date_publication else None,
        "date_entree_vigueur": doc.date_entree_vigueur.isoformat() if doc.date_entree_vigueur else None,
        "champ": doc.champ, "statut": doc.statut, "version": doc.version, "url": doc.url,
        "empreinte": doc.empreinte, "rang": doc.rang, "rang_libelle": RANGS.get(doc.rang),
        "actif": doc.actif, "injection_detectee": doc.injection_detectee, "origine": doc.origine,
        "historique": _history(doc), "note": doc.note, "nb_passages": len(doc.passages),
    }
    if with_passages:
        out["passages"] = [
            {"id": p.id, "article": p.article, "cle": p.cle, "valeur": p.valeur, "theme": p.theme,
             "texte": p.texte, "version": p.version, "page": p.page}
            for p in doc.passages
        ]
    return out


def _query_terms(q: str) -> list[str]:
    return [t for t in re.split(r"[\s,;:!?()\"'«»/]+", normalize(q)) if len(t) > 2 and t not in _STOP]


def search(db: Session, *, q: str | None = None, article: str | None = None, version: str | None = None,
           date_ref: date | None = None, rang: int | None = None, theme: str | None = None,
           include_inactive: bool = False, limit: int = 10) -> dict[str, Any]:
    stmt = select(PassageJuridique).join(DocumentJuridique)
    if not include_inactive:
        stmt = stmt.where(DocumentJuridique.actif.is_(True))
    if rang:
        stmt = stmt.where(DocumentJuridique.rang == rang)
    passages = db.execute(stmt).scalars().all()

    terms = _query_terms(q or "")
    art_norm = normalize(article) if article else None
    scored: list[tuple[float, PassageJuridique]] = []
    for p in passages:
        doc = p.document
        if date_ref and doc.date_entree_vigueur and doc.date_entree_vigueur > date_ref:
            continue
        if date_ref and doc.statut in ("abroge", "remplace"):
            continue
        if version and version.lower() not in f"{p.version or ''} {doc.version or ''}".lower():
            continue
        if theme and normalize(theme) not in normalize(p.theme or ""):
            continue
        hay = normalize(" ".join(filter(None, [p.texte, p.theme, p.cle, p.article, doc.intitule, doc.reference])))
        score = float(sum(1 for t in terms if t in hay))
        if art_norm:
            if p.article and art_norm in normalize(p.article):
                score += 3
            else:
                continue
        if terms and score == 0:
            continue
        # À pertinence égale, la source de rang supérieur passe devant (information, pas arbitrage).
        scored.append((score - doc.rang * 0.01, p))
    scored.sort(key=lambda x: x[0], reverse=True)
    top = [p for _, p in scored[:limit]]

    results = [{"passage_id": p.id, "extrait": p.texte[:600], "cle": p.cle, "valeur": p.valeur,
                "theme": p.theme, **citation(p)} for p in top]
    conflicts = detect_conflicts(db, {p.cle for p in top if p.cle}, include_inactive=include_inactive)
    return {
        "requete": {"q": q, "article": article, "version": version,
                    "date": date_ref.isoformat() if date_ref else None, "rang": rang, "theme": theme},
        "resultats": results,
        "conflits": conflicts,
        "validation_humaine_requise": bool(conflicts) or any(
            r["article"].startswith("article à confirmer") for r in results),
        "hierarchie": RANGS,
    }


def detect_conflicts(db: Session, keys: set[str], include_inactive: bool = False) -> list[dict[str, Any]]:
    """Pour chaque clé de règle, compare les valeurs portées par les documents actifs. Ne tranche jamais."""
    out: list[dict[str, Any]] = []
    for key in sorted(k for k in keys if k):
        stmt = select(PassageJuridique).join(DocumentJuridique).where(PassageJuridique.cle == key)
        if not include_inactive:
            stmt = stmt.where(DocumentJuridique.actif.is_(True))
        rows = [p for p in db.execute(stmt).scalars().all() if p.valeur]
        values = {normalize(p.valeur) for p in rows}
        if len(values) > 1:
            positions = sorted(
                ({"valeur": p.valeur, **citation(p)} for p in rows), key=lambda x: x["rang"])
            out.append({
                "cle": key,
                "positions": positions,
                "message": ("Contradiction entre sources : les positions sont exposées selon la hiérarchie des "
                            "sources, sans arbitrage automatique. Validation humaine requise (administrateur "
                            "juridique)."),
            })
    return out


def split_articles(text: str) -> list[tuple[str | None, str]]:
    """Découpe un texte en (article, contenu) sur les marqueurs « Article N », « Art. N », « الفصل N »."""
    parts = _ARTICLE_SPLIT.split(text)
    if len(parts) == 1:
        body = text.strip()
        return [(None, body)] if body else []
    out: list[tuple[str | None, str]] = []
    head = parts[0].strip()
    if head:
        out.append((None, head))
    for i in range(1, len(parts), 2):
        label = re.sub(r"\s+", " ", parts[i]).strip().rstrip(".:-–").strip()
        body = parts[i + 1].strip() if i + 1 < len(parts) else ""
        if body:
            out.append((label, body))
    return out


def pdf_to_pages(data: bytes) -> list[str]:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover
        raise RuntimeError("Lecture PDF indisponible (pypdf non installé).") from exc
    reader = PdfReader(io.BytesIO(data))
    return [(page.extract_text() or "") for page in reader.pages]


def ingest(db: Session, *, by: str, intitule: str, reference: str, rang: int, texte: str | None = None,
           pages: list[str] | None = None, passages: list[dict[str, Any]] | None = None,
           statut_cible: str = "en_vigueur", version: str = "1", url: str | None = None,
           date_texte: date | None = None, auteur: str | None = None, date_publication: date | None = None,
           date_entree_vigueur: date | None = None, champ: str | None = None,
           origine: str = "import") -> tuple[DocumentJuridique, dict[str, Any]]:
    """Enregistre un document comme DONNÉE inactive (statut « projet »). Renvoie (document, rapport)."""
    if rang not in RANGS:
        raise ValueError(f"Rang inconnu : {rang}")
    if statut_cible not in STATUTS:
        raise ValueError(f"Statut inconnu : {statut_cible}")
    raw_parts: list[tuple[int | None, str]] = []
    if pages:
        raw_parts = [(i + 1, t) for i, t in enumerate(pages)]
    elif texte:
        raw_parts = [(None, texte)]
    raw_all = "\n".join(t for _, t in raw_parts) + json.dumps(passages or [], ensure_ascii=False, sort_keys=True)

    removed: list[str] = []
    doc = DocumentJuridique(
        intitule=intitule[:400], reference=reference[:120], rang=rang, statut="projet", version=version,
        url=url, date_texte=date_texte, auteur=auteur, date_publication=date_publication,
        date_entree_vigueur=date_entree_vigueur, champ=champ, empreinte=sha256_text(raw_all), actif=False,
        origine=origine, note=f"Statut cible à l'activation : {statut_cible}",
    )
    db.add(doc)
    db.flush()
    n = 0
    for page, raw in raw_parts:
        # Découpage sur le texte brut (marqueurs en début de ligne), puis nettoyage de chaque passage.
        for art, body in split_articles(raw):
            clean = sanitize_external(body)
            removed.extend(clean.removed_sentences)
            if not clean.text:
                continue
            db.add(PassageJuridique(document_id=doc.id, article=art, texte=clean.text, version=version, page=page))
            n += 1
    for item in passages or []:
        clean = sanitize_external(str(item.get("texte", "")))
        removed.extend(clean.removed_sentences)
        if not clean.text:
            continue
        db.add(PassageJuridique(
            document_id=doc.id, article=item.get("article"), cle=item.get("cle"), valeur=item.get("valeur"),
            theme=item.get("theme"), texte=clean.text, version=item.get("version") or version, page=item.get("page")))
        n += 1
    doc.injection_detectee = bool(removed)
    _add_history(doc, "import", by, passages=n, injection_detectee=bool(removed), statut_cible=statut_cible)
    db.flush()
    db.refresh(doc)
    report = {
        "passages": n,
        "injection_detectee": bool(removed),
        "phrases_retirees": removed,
        "texte_vide": n == 0,
        "message": ("Document enregistré comme donnée, inactif (statut « projet ») jusqu'à validation juridique."
                    + (" Des phrases à forme d'instruction ont été retirées et signalées." if removed else "")
                    + (" Aucun texte extrait : document scanné, à traiter par reconnaissance de caractères (OCR)." if n == 0 else "")),
    }
    return doc, report


def activate(db: Session, doc: DocumentJuridique, *, by: str, statut: str | None = None,
             commentaire: str | None = None) -> DocumentJuridique:
    target = statut
    if not target:
        m = re.search(r"Statut cible à l'activation : (\w+)", doc.note or "")
        target = m.group(1) if m else "en_vigueur"
    if target not in STATUTS or target == "projet":
        raise ValueError(f"Statut d'activation invalide : {target}")
    doc.statut = target
    doc.actif = target in ("en_vigueur", "modifie")
    _add_history(doc, "activation", by, statut=target, commentaire=commentaire)
    db.flush()
    return doc
