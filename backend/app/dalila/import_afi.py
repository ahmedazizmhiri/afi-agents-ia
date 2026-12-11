"""Import du référentiel réel de l'AFI depuis l'export afi.sql (phpMyAdmin), sans serveur MariaDB.

    python -m app.dalila.import_afi data/private/afi.sql            # base configurée (AFI_DATABASE_URL)
    python -m app.dalila.import_afi data/private/afi.sql --base sqlite:///var/afi_reel.db

Ce qui est repris : zones (noms français et arabe, gouvernorat, coordonnées, superficie, développement régional,
visibilité publique), lots (numéro, superficie, prix au m² de la zone, statut commercial, contour), commodités
et capacités des réseaux, base de connaissances validée de l'AFI, fiches de procédure et pages sources.

Ce qui n'est PAS repris, volontairement : nom des acquéreurs (LOT_PROMOTEUR), projets déclarés (LOT_PROJET),
références de contrat, journaux et besoins des visiteurs de l'ancien chatbot (données personnelles, sans utilité
pour répondre). Le fichier afi.sql et la base produite restent hors du dépôt public (.gitignore).

Les correspondances de codes (gouv_id, LOT_ETAPE) ont été déduites des données et sont à confirmer par l'AFI :
elles sont rappelées dans le rapport d'import (var/import_afi_rapport.json).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..core import sqldump
from ..core.textnorm import normalize
from .lexicon import GOUVERNORATS
from .models import (ChatbotConnaissance, ChatbotSource, Commodite, Gouvernorat, Lot, Procedure, Zone,
                     ZoneActivite, ZoneCommodite)
from .seed import PROCEDURES, seed_base

# Numérotation des gouvernorats dans afi.sql (colonne zones.gouv_id) — déduite des noms et coordonnées des zones :
# Grand Tunis d'abord, puis ordre alphabétique français.
AFI_GOUV = {
    1: "tunis", 2: "ariana", 3: "ben_arous", 4: "manouba", 5: "beja", 6: "bizerte", 7: "gabes", 8: "gafsa",
    9: "jendouba", 10: "kairouan", 11: "kasserine", 12: "kebili", 13: "kef", 14: "mahdia", 15: "medenine",
    16: "monastir", 17: "nabeul", 18: "sidi_bouzid", 19: "siliana", 20: "sfax", 21: "sousse", 22: "tataouine",
    23: "tozeur", 24: "zaghouan",
}

# zone_commodites.com_id → commodité du référentiel (et nature de la valeur)
COMMODITES_AFI = {
    1: ("aeroport", "distance"), 2: ("port", "distance"), 3: ("gare", "distance"), 4: ("autoroute", "distance"),
    6: ("electricite", "capacite"), 7: ("eau", "capacite"), 8: ("gaz", "capacite"), 11: ("telecom", "capacite"),
}
UNITES = {"kva/hec": "kVA/ha", "m3/j/hec": "m³/j/ha", "bar": "bar", "paires": "paires"}

# LOT_ETAPE : 1 = proposé à la vente, 2 = attribué sans contrat ; un acquéreur ou un contrat = vendu.
ETAPE_DISPONIBLE, ETAPE_RESERVE, ETAPES_VENDU = 1, 2, (3, 4)
NATURE_LOT_INDUSTRIEL = 1

TUNISIE = (30.0, 37.6, 7.4, 11.8)  # lat min, lat max, lon min, lon max
SOURCE_SERVICES = ("Site officiel de l'AFI — rubrique « Nos services »", "https://www.afi.nat.tn/fr/nos-services/")
SOURCE_REFERENTIEL = "Référentiel AFI (afi.sql)"
KB_URL = "afi://chatbot_connaissances"

# Fiches de procédure : (code, champ, motif de la question de la base de connaissances). Premier motif gagnant ;
# l'ordre compte (« copie conforme … de l'acte de précision » relève de COPIE, pas d'ACTE).
PROCEDURE_KB = [
    ("COPIE", "conditions", r"copie conforme"),
    ("ATT_FONC", "conditions", r"situation fonci"),
    ("ATT_HYPO", "conditions", r"insertion d.hypoth"),
    ("ATT_MAIN", "conditions", r"mainlev"),
    ("ACTE", "conditions", r"acte de pr[ée]cision|contrat final"),
    ("AUT_VENTE", "conditions", r"autorisation de vente"),
    ("ENCH", "pieces", r"documents?.*ench[èe]res"),
    ("ENCH", "conditions", r"ench[èe]res"),
    ("ACQ", "conditions", r"[ée]tapes pour acqu[ée]rir"),
    ("ACQ", "pieces", r"documents? fournir pour acheter un lot dans une zone de d[ée]veloppement r[ée]gional"),
    ("ACQ", "lieu_depot", r"conditions pour acheter un lot industriel dans une zone de d[ée]veloppement r[ée]gional"),
]
_SOURCE_LINE = re.compile(r"\n*\(Source\s*:\s*(?P<titre>[^)]*?)\s*[—-]\s*(?P<url>(?:https?://)?www\.[^\s)]+)\)\s*$")


@dataclass
class Rapport:
    compteurs: Counter = field(default_factory=Counter)
    anomalies: list[str] = field(default_factory=list)
    hypotheses: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"compteurs": dict(self.compteurs), "anomalies": self.anomalies, "hypotheses": self.hypotheses,
                "genere_le": datetime.now(timezone.utc).isoformat(timespec="seconds")}


# ---------------------------------------------------------------------------------------------------------
# Mise en forme
# ---------------------------------------------------------------------------------------------------------
_ROMAN = re.compile(r"^(?:i{1,3}|iv|v|vi{0,3}|ix|x)$", re.I)
_SIGLES = {"ZI", "ZA", "AFI", "GP", "RN", "RR", "OTC"}


def nom_affiche(nom: str) -> str:
    """Casse homogène : « ZONE ALPHA II » → « Zone Alpha II », « EL Waha tranche 2 » → « El Waha tranche 2 »."""
    nom = re.sub(r"\s+", " ", (nom or "").strip())
    mots = []
    for i, w in enumerate(nom.split(" ") if nom else []):
        if _ROMAN.match(w) and (w.isupper() or i > 0):
            mots.append(w.upper())
        elif w.upper() in _SIGLES or not re.search(r"[A-Za-zÀ-ÿ]", w):
            mots.append(w)
        elif w.isupper() or i == 0:
            mots.append("-".join(p[:1].upper() + p[1:].lower() if p.isupper() or i == 0 else p
                                 for p in w.split("-")))
        else:
            mots.append(w)
    return " ".join(mots)


def _coord(v) -> float | None:
    try:
        x = float(str(v).replace(",", "."))
    except (TypeError, ValueError):
        return None
    return x if math.isfinite(x) else None


def _en_tunisie(lat: float | None, lon: float | None) -> bool:
    return lat is not None and lon is not None and TUNISIE[0] <= lat <= TUNISIE[1] and TUNISIE[2] <= lon <= TUNISIE[3]


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    return 111.2 * math.hypot(a[0] - b[0], (a[1] - b[1]) * math.cos(math.radians(a[0])))


def anneau(coordonnees: str) -> list[list[float]] | None:
    """« lon,lat,0 lon,lat,0 … » (KML) → anneau GeoJSON fermé, ou None s'il est inexploitable."""
    pts = []
    for triple in (coordonnees or "").split():
        parts = triple.split(",")
        if len(parts) < 2:
            continue
        lon, lat = _coord(parts[0]), _coord(parts[1])
        if not _en_tunisie(lat, lon):
            return None
        pts.append([round(lon, 7), round(lat, 7)])
    if len(pts) < 3:
        return None
    if pts[0] != pts[-1]:
        pts.append(pts[0])
    return pts if len(pts) >= 4 else None


def _centre(anneaux: list[list[list[float]]]) -> tuple[float, float] | None:
    pts = [p for a in anneaux for p in a[:-1]]
    if not pts:
        return None
    return sum(p[1] for p in pts) / len(pts), sum(p[0] for p in pts) / len(pts)


def _geojson(anneaux: list[list[list[float]]]) -> str | None:
    if not anneaux:
        return None
    if len(anneaux) == 1:
        return json.dumps({"type": "Polygon", "coordinates": [anneaux[0]]}, separators=(",", ":"))
    return json.dumps({"type": "MultiPolygon", "coordinates": [[a] for a in anneaux]}, separators=(",", ":"))


def reference_lot(code_zone: str, numero: str, lot_id: int) -> str:
    num = re.sub(r"\s+", "", (numero or "").strip()).upper()
    if not re.fullmatch(r"[0-9A-Z][0-9A-Z:.\-]{0,24}", num):
        num = f"ID{lot_id}"
    return f"{code_zone}-{num}"


def statut_lot(r: dict) -> str:
    acheteur = bool((r.get("LOT_PROMOTEUR") or "").strip()) or bool(r.get("LOT_CONTRAT_DATE"))
    etape = r.get("LOT_ETAPE")
    if etape == ETAPE_DISPONIBLE and r.get("LOT_NATURE") == NATURE_LOT_INDUSTRIEL:
        return "disponible"
    if etape == ETAPE_RESERVE:
        return "reserve"
    if acheteur or etape in ETAPES_VENDU:
        return "vendu"
    return "indisponible"


def _capacite(valeur: str | None, unite: str | None) -> str | None:
    """« 100 Kva/Hec » → « 100 kVA/ha » ; valeur vide ou nulle → None."""
    m = re.search(r"(\d+(?:[.,]\d+)?)", valeur or "")
    if not m or float(m.group(1).replace(",", ".")) <= 0:
        return None
    u = UNITES.get((unite or "").strip().lower(), (unite or "").strip())
    return f"{m.group(1)} {u}".strip()


def _sans_source(texte: str) -> tuple[str, str | None, str | None]:
    m = _SOURCE_LINE.search(texte or "")
    if not m:
        return (texte or "").strip(), None, None
    url = m.group("url")
    return texte[:m.start()].strip(), m.group("titre").strip(), url if url.startswith("http") else f"https://{url}"


def _liste_pieces(texte: str) -> list[str]:
    """Documents requis : une ligne par phase (« I. Phase de réservation : … »)."""
    corps = re.sub(r"^[^:\n]*:\s*\n?", "", texte.strip(), count=1)  # retire l'intitulé « Documents requis — … : »
    phases = [p.strip(" ;\n") for p in re.split(r"\s*(?=\b(?:I{1,3}|IV)\.\s)", corps) if p.strip(" ;\n")]
    if len(phases) > 1:
        return phases
    return [p.strip() for p in re.split(r"\s*;\s*", corps) if p.strip()]


def _lieu_depot(texte: str) -> str | None:
    items = re.findall(r"^\s*[12]\)\s*(.+)$", texte, flags=re.M)
    return " ".join(items).strip() or None


def _frais(texte: str) -> str | None:
    m = re.search(r"frais\s*:\s*([^.;\n]*?\d[^.;\n]*?DT(?: par [a-zé]+)?)", texte, flags=re.I)
    return m.group(1).strip() if m else None


# ---------------------------------------------------------------------------------------------------------
# Import
# ---------------------------------------------------------------------------------------------------------
def _vider_referentiel(db: Session) -> None:
    db.execute(delete(ZoneActivite))
    db.execute(delete(ZoneCommodite))
    db.execute(delete(Lot))
    db.execute(delete(Zone))
    db.execute(delete(Procedure))
    db.execute(delete(ChatbotConnaissance))
    db.execute(delete(ChatbotSource).where(ChatbotSource.url.like("demo://%") | ChatbotSource.url.like("interne://%")))
    db.flush()


def _source(db: Session, url: str, titre: str, contenu: str | None, lu_le: datetime | None, active: bool) -> ChatbotSource:
    src = db.execute(select(ChatbotSource).where(ChatbotSource.url == url)).scalar_one_or_none()
    if src is None:
        src = ChatbotSource(url=url, titre=titre[:200], type="pdf" if url.lower().endswith(".pdf") else "url")
        db.add(src)
    src.titre, src.active = titre[:200], active
    if contenu:
        src.contenu = contenu
        src.empreinte = hashlib.sha256(contenu.encode("utf-8")).hexdigest()
        src.version = max(src.version or 0, 1)
        src.dernier_statut = "ok"
        src.derniere_lecture = lu_le
    db.flush()
    return src


def _date(v) -> datetime | None:
    try:
        return datetime.fromisoformat(str(v)).replace(tzinfo=timezone.utc) if v else None
    except ValueError:
        return None


def importer(db: Session, tables: dict[str, list[dict]], aujourd_hui: date | None = None) -> Rapport:
    """Remplace le référentiel de Dalila (zones, lots, procédures, connaissances) par celui d'afi.sql."""
    rapport = Rapport()
    maj = aujourd_hui or date.today()
    rapport.hypotheses += [
        "zones.gouv_id : 1 Tunis, 2 Ariana, 3 Ben Arous, 4 Manouba, puis ordre alphabétique (5 Béja … 24 Zaghouan).",
        "LOT_ETAPE = 1 et LOT_NATURE = 1 : lot industriel proposé à la vente (« disponible ») ; LOT_ETAPE = 2 : "
        "attribué sans contrat (« réservé ») ; acquéreur, contrat ou LOT_ETAPE 3-4 : « vendu » ; autre : « indisponible ».",
        "Un lot à l'étape 1 reste « disponible » même si LOT_PROMOTEUR est renseigné (lot repris et remis en vente ?).",
        "Prix au m² d'un lot = prix unitaire de sa zone (zones.prixunitaire) ; 0 = prix non communiqué.",
        "Zone publiée = zones.zone_show = 1 avec des coordonnées en Tunisie (ou des contours de lots).",
        "zone_commodites.com_id : 1 aéroport, 2 port, 3 gare, 4 autoroute, 6 électricité, 7 eau, 8 gaz, 11 téléphone.",
    ]
    if db.execute(select(Gouvernorat)).first() is None:
        seed_base(db)
    _vider_referentiel(db)
    # Les groupes de développement régional du jeu de départ sont provisoires : l'information réelle est par zone
    for g in db.execute(select(Gouvernorat)).scalars():
        g.groupe_zdr = None
    govs = {g.code: g for g in db.execute(select(Gouvernorat)).scalars()}
    gov_pos = {code: (lat, lon) for code, _fr, _ar, _en, lat, lon, _v in GOUVERNORATS}
    commodites = {c.code: c for c in db.execute(select(Commodite)).scalars()}

    # Contours : lots_kml (une ligne par lot ; numéro vide = contour de la zone)
    contours_lots: dict[tuple[str, str], list] = defaultdict(list)
    contours_lots_zone: dict[str, list] = defaultdict(list)
    contours_zones: dict[str, list] = defaultdict(list)
    for r in tables.get("lots_kml", []):
        ring = anneau(r.get("LOT_COORDINATES") or "")
        if ring is None:
            rapport.compteurs["contours_illisibles"] += 1
            continue
        num = (r.get("LOT_NUM") or "").strip()
        if num:
            contours_lots[(str(r["ZONE_ID"]), num)].append(ring)
            contours_lots_zone[str(r["ZONE_ID"])].append(ring)
        else:
            contours_zones[str(r["ZONE_ID"])].append(ring)

    lots_par_zone: dict[str, list[dict]] = defaultdict(list)
    for r in tables.get("lots", []):
        lots_par_zone[str(r["ZONE_ID"]).strip()].append(r)

    zones: dict[str, Zone] = {}
    prix_zone: dict[str, float | None] = {}
    noms_pris: set[str] = set()
    # Zones publiées d'abord : en cas d'homonymie, c'est le nom affiché au public qui reste sans suffixe
    for r in sorted(tables.get("zones", []), key=lambda z: (z.get("zone_show") != 1, z["code_zone"])):
        code = str(r["code_zone"])
        gov_code = AFI_GOUV.get(r.get("gouv_id"))
        if gov_code is None:
            rapport.anomalies.append(f"zone {code} : gouvernorat {r.get('gouv_id')!r} inconnu — zone ignorée")
            continue
        nom = nom_affiche(r.get("zone_libelle_francais") or r.get("zone_libelle_arabe") or code)
        if normalize(nom) in noms_pris:
            nom = f"{nom} ({code})"
        noms_pris.add(normalize(nom))
        lat, lon = _coord(r.get("zone_lat")), _coord(r.get("zone_long"))
        anneaux_lots = contours_lots_zone.get(code, [])
        if not _en_tunisie(lat, lon):
            centre = _centre(contours_zones.get(code) or anneaux_lots)
            if centre:
                rapport.anomalies.append(f"zone {code} {nom} : coordonnées absentes ou hors Tunisie — centre des contours")
                lat, lon = centre
            else:
                lat, lon = None, None
        elif _km((lat, lon), gov_pos[gov_code]) > 120:
            rapport.anomalies.append(f"zone {code} {nom} : à {round(_km((lat, lon), gov_pos[gov_code]))} km du chef-lieu "
                                     f"de son gouvernorat ({gov_code}) — coordonnées à vérifier")
        visible = r.get("zone_show") == 1 and lat is not None
        if r.get("zone_show") == 1 and lat is None:
            rapport.anomalies.append(f"zone {code} {nom} : publiée mais sans coordonnées — non affichée")
        prix = r.get("prixunitaire")
        if prix and prix >= 1000:
            rapport.anomalies.append(f"zone {code} {nom} : prix unitaire {prix} DT/m² invraisemblable — non repris")
            prix = None
        prix_zone[code] = float(prix) if prix and prix > 0 else None
        sup = r.get("zone_sup_total") or r.get("zone_sup_amenager") or 0
        dev = r.get("zone_devReg")
        zone = Zone(
            nom=nom, nom_ar=(r.get("zone_libelle_arabe") or "").strip() or None, gouvernorat_id=govs[gov_code].id,
            lat=round(lat, 6) if lat is not None else 0.0, lon=round(lon, 6) if lon is not None else 0.0,
            superficie_ha=round(sup / 10000, 1) if sup and sup > 0 else None, visible=visible, demo=False,
            code_afi=code, dev_regional=None if dev is None else bool(dev),
            geometrie=_geojson(contours_zones.get(code, [])),
            description=_description(nom, govs[gov_code].nom_fr, code, dev, r.get("zone_assainie")),
        )
        db.add(zone)
        zones[code] = zone
        rapport.compteurs["zones"] += 1
        rapport.compteurs["zones_publiees"] += int(visible)
    db.flush()

    # Commodités et capacités des réseaux
    for r in tables.get("zone_commodites", []):
        zone = zones.get(str(r["code_zone"]))
        spec = COMMODITES_AFI.get(r.get("com_id"))
        if zone is None or spec is None or spec[0] not in commodites:
            continue
        code, nature = spec
        if nature == "distance":
            km = r.get("zc_distance")
            if km is None:
                continue
            detail = (r.get("zc_libelle_francais") or "").strip() or None
            zc = ZoneCommodite(zone_id=zone.id, commodite_id=commodites[code].id, distance_km=float(km), disponible=True,
                               detail=detail[:80] if detail else None)
        else:
            cap = _capacite(r.get("value"), r.get("zc_unite"))
            zc = ZoneCommodite(zone_id=zone.id, commodite_id=commodites[code].id, distance_km=0 if cap else None,
                               disponible=cap is not None, detail=cap)
        db.merge(zc)
        rapport.compteurs["commodites"] += 1

    # Lots
    refs: set[str] = set()
    for code, rows in lots_par_zone.items():
        zone = zones.get(code)
        if zone is None:
            rapport.anomalies.append(f"{len(rows)} lot(s) rattaché(s) à une zone absente de la table zones ({code})")
            rapport.compteurs["lots_sans_zone"] += len(rows)
            continue
        for r in rows:
            surface = r.get("LOT_SUP_LOTIS") or 0
            if surface <= 0:
                rapport.compteurs["lots_sans_surface"] += 1
                continue
            numero = (r.get("LOT_NUM") or "").strip()
            ref = reference_lot(code, numero, r["LOT_ID"])
            if ref in refs:
                ref = reference_lot(code, "", r["LOT_ID"])
            refs.add(ref)
            rings = contours_lots.get((code, numero), [])
            statut = statut_lot(r)
            db.add(Lot(zone_id=zone.id, reference=ref, numero=numero or None, superficie_m2=float(surface),
                       prix_m2=prix_zone.get(code), statut=statut, maj=maj, geometrie=_geojson(rings)))
            rapport.compteurs["lots"] += 1
            rapport.compteurs[f"lots_{statut}"] += 1
            rapport.compteurs["lots_avec_contour"] += int(bool(rings))
    db.flush()

    _importer_connaissances(db, tables, rapport)
    _importer_sources(db, tables, rapport)
    db.flush()
    return rapport


def _description(nom: str, gov: str, code: str, dev, assainie) -> str:
    parts = [f"Zone industrielle AFI « {nom} » ({gov}), code {code}."]
    if dev is not None:
        parts.append("Zone de développement régional." if dev else "Zone hors développement régional (littoral ou Grand Tunis).")
    if assainie:
        parts.append("Situation foncière assainie.")
    return " ".join(parts)


def _importer_connaissances(db: Session, tables: dict[str, list[dict]], rapport: Rapport) -> None:
    kb_src = _source(db, KB_URL, "Base de connaissances de l'AFI", None, None, active=False)
    kb_src.dernier_statut = "ok"
    fiches: dict[str, dict] = {}
    for r in tables.get("chatbot_connaissances", []):
        if not r.get("actif"):
            continue
        question, reponse = (r.get("question") or "").strip(), (r.get("reponse") or "").strip()
        if not question or not reponse:
            continue
        corps, titre_src, url_src = _sans_source(reponse)
        mots = ", ".join(x for x in [(r.get("mots_cles") or "").strip(), question] if x)
        langue = "ar" if r.get("lang") == "ar" else "fr"
        db.add(ChatbotConnaissance(theme=normalize(question)[:60], mots_cles=mots, langue=langue, reponse=reponse,
                                   source_id=kb_src.id, valide=True))
        rapport.compteurs["connaissances"] += 1
        qn = question.lower()
        for code, champ, motif in PROCEDURE_KB:
            if re.search(motif, qn):
                fiche = fiches.setdefault(code, {})
                if champ not in fiche:
                    fiche[champ] = corps
                    if titre_src and "source" not in fiche:
                        fiche["source"], fiche["lien"] = titre_src, url_src
                break
    for code, titres, *_demo_fields in PROCEDURES:
        f = fiches.get(code, {})
        texte = f.get("conditions")
        pieces = _liste_pieces(f["pieces"]) if f.get("pieces") else None
        frais = _frais(texte) if texte else None
        lieu = _lieu_depot(f["lieu_depot"]) if f.get("lieu_depot") else None
        src_titre = f"Site officiel de l'AFI — {f['source'].split(',', 1)[-1].strip()}" if f.get("source") else SOURCE_SERVICES[0]
        db.add(Procedure(code=code, titres_json=json.dumps(titres, ensure_ascii=False), conditions=texte,
                         pieces_json=json.dumps(pieces, ensure_ascii=False) if pieces else None, frais=frais,
                         lieu_depot=lieu, source=src_titre if texte else SOURCE_REFERENTIEL,
                         lien=f.get("lien") or (SOURCE_SERVICES[1] if texte else None), maj=date.today(), demo=False))
        rapport.compteurs["procedures"] += 1
        if not texte:
            rapport.anomalies.append(f"procédure {code} : aucune fiche correspondante dans chatbot_connaissances")


def _importer_sources(db: Session, tables: dict[str, list[dict]], rapport: Rapport) -> None:
    vues: set[str] = set()
    for r in tables.get("chatbot_sources", []):
        url = (r.get("url") or "").strip()
        if not url or url in vues or not url.startswith(("http://", "https://")):
            continue
        vues.add(url)
        contenu = (r.get("contenu") or "").strip() or None
        _source(db, url, (r.get("titre") or url).strip(), contenu, _date(r.get("updated_at") or r.get("created_at")),
                active=True)
        rapport.compteurs["sources"] += 1


def main(argv: list[str] | None = None) -> int:
    from ..core import db as core_db
    from ..core.config import VAR_DIR, get_settings

    parser = argparse.ArgumentParser(description="Import du référentiel AFI (afi.sql) dans la base de Dalila")
    parser.add_argument("fichier", type=Path, help="export phpMyAdmin afi.sql")
    parser.add_argument("--base", help="URL SQLAlchemy de la base cible (défaut : AFI_DATABASE_URL)")
    parser.add_argument("--rapport", type=Path, default=VAR_DIR / "import_afi_rapport.json")
    args = parser.parse_args(argv)
    if not args.fichier.is_file():
        print(f"Fichier introuvable : {args.fichier}", file=sys.stderr)
        return 2
    url = args.base or get_settings().database_url
    core_db.configure(url)
    core_db.create_all()
    tables = sqldump.load(args.fichier)
    with core_db.session() as s:
        rapport = importer(s, tables)
        s.commit()
    args.rapport.parent.mkdir(parents=True, exist_ok=True)
    args.rapport.write_text(json.dumps(rapport.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
    c = rapport.compteurs
    print(f"Base : {url}")
    print(f"Zones : {c['zones']} (publiées : {c['zones_publiees']}) — lots : {c['lots']} "
          f"(disponibles {c['lots_disponible']}, réservés {c['lots_reserve']}, vendus {c['lots_vendu']}, "
          f"indisponibles {c['lots_indisponible']}, avec contour {c['lots_avec_contour']})")
    print(f"Procédures : {c['procedures']} — fiches de connaissance : {c['connaissances']} — sources : {c['sources']}")
    print(f"{len(rapport.anomalies)} anomalie(s) à vérifier par l'AFI ; rapport complet : {args.rapport}")
    print("Redémarrez le serveur pour que Dalila utilise le nouveau référentiel.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
