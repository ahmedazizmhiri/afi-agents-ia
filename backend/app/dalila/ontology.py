"""Ontologie OWL 2 (sérialisée en RDF/Turtle) de Dalila, interrogeable en SPARQL 1.1.

Neuf familles : Lieu, Lot, SecteurActivite, Commodite, Demarche, Incitation, Organisme, Projet, ServiceAFI.
Les faits (zones, lots, commodités, autorisations) sont générés depuis la base ; les synonymes sont des
libellés SKOS avec balise de langue (fr, en, ar, de, tr, aeb = tunisien, arq = algérien, ayl = libyen ;
suffixe -Latn pour l'arabizi). Les synonymes appris sont ajoutés avec leur provenance et une version.
"""
from __future__ import annotations

import json
import re
from typing import Any

from rdflib import RDF, RDFS, XSD, BNode, Graph, Literal, Namespace, URIRef
from rdflib.collection import Collection
from rdflib.namespace import OWL, SKOS, DCTERMS
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .lexicon import COMMODITES, SECTEURS
from .models import Activite, Gouvernorat, Lot, OntologyLabel, Organisme, Procedure, Zone, ZoneActivite, ZoneCommodite

AFI = Namespace("https://w3id.org/afi/dalila#")
PROV = Namespace("http://www.w3.org/ns/prov#")

LANG_TAGS = {"fr": "fr", "en": "en", "ar": "ar", "de": "de", "tr": "tr",
             "tn_latn": "aeb-Latn", "tn_arab": "aeb-Arab", "dz_latn": "arq-Latn", "dz_arab": "arq-Arab",
             "ly_latn": "ayl-Latn", "ly_arab": "ayl-Arab"}

FAMILIES = {
    "Lieu": {"fr": "Lieu", "en": "Location", "ar": "مكان", "de": "Ort", "tr": "Konum", "aeb-Latn": "blasa"},
    "Lot": {"fr": "Lot", "en": "Plot", "ar": "مقسم", "de": "Grundstück", "tr": "Arsa", "aeb-Latn": "lot"},
    "SecteurActivite": {"fr": "Secteur d'activité", "en": "Business sector", "ar": "قطاع النشاط", "de": "Branche", "tr": "Sektör", "aeb-Latn": "secteur"},
    "Commodite": {"fr": "Commodité / proximité", "en": "Amenity / proximity", "ar": "مرافق", "de": "Infrastruktur", "tr": "Altyapı", "aeb-Latn": "commodités"},
    "Demarche": {"fr": "Démarche", "en": "Procedure step", "ar": "إجراء", "de": "Verfahrensschritt", "tr": "İşlem", "aeb-Latn": "démarche"},
    "Incitation": {"fr": "Incitation", "en": "Incentive", "ar": "حافز", "de": "Förderung", "tr": "Teşvik", "aeb-Latn": "avantage"},
    "Organisme": {"fr": "Organisme", "en": "Agency", "ar": "هيكل", "de": "Behörde", "tr": "Kurum", "aeb-Latn": "idara"},
    "Projet": {"fr": "Projet", "en": "Project", "ar": "مشروع", "de": "Projekt", "tr": "Proje", "aeb-Latn": "machrou3"},
    "ServiceAFI": {"fr": "Service AFI", "en": "AFI service", "ar": "خدمة الوكالة", "de": "AFI-Dienstleistung", "tr": "AFI hizmeti", "aeb-Latn": "service AFI"},
}

# Synonymes de référence, balisés par langue (exemples du cahier des charges : terrain, plot, 9at3a, أرض)
CORE_SYNONYMS = {
    "Lot": {"fr": ["terrain", "parcelle", "lot industriel"], "en": ["plot", "land", "industrial plot"], "ar": ["أرض", "قطعة أرض", "مقسم صناعي"],
            "aeb-Latn": ["9at3a", "ard", "terrain"], "aeb-Arab": ["قطعة", "أرض"], "arq-Latn": ["9et3a"], "ayl-Latn": ["gat3a"],
            "de": ["Grundstück", "Parzelle"], "tr": ["arsa", "parsel"]},
    "Incitation": {"fr": ["avantage", "aide", "prime"], "en": ["incentive", "grant"], "ar": ["امتيازات", "منحة"],
                   "aeb-Latn": ["avantages", "mezaya"], "de": ["Förderung", "Zuschuss"], "tr": ["teşvik", "hibe"]},
    "Demarche": {"fr": ["procédure", "dossier", "pièces"], "en": ["procedure", "documents"], "ar": ["إجراءات", "وثائق"],
                 "aeb-Latn": ["wra9", "ewra9"], "de": ["Verfahren", "Unterlagen"], "tr": ["prosedür", "belge"]},
}

# Correspondance clé de concept (NLU) → URI de l'ontologie
CONCEPT_KINDS = {"gov", "secteur", "commodite", "service", "intent"}
INTENT_TO_CLASS = {"search": "Lot", "procedure": "Demarche", "incentives": "Incitation", "orientation": "Organisme",
                   "study": "Projet"}


def concept_uri(concept: str) -> URIRef | None:
    kind, _, key = concept.partition(":")
    if kind == "gov":
        return AFI[f"gouvernorat_{key}"]
    if kind == "secteur":
        return AFI[f"secteur_{key}"]
    if kind == "commodite":
        return AFI[f"commodite_{key}"]
    if kind == "service":
        return AFI[f"service_{key}"]
    if kind == "intent" and key in INTENT_TO_CLASS:
        return AFI[INTENT_TO_CLASS[key]]
    return None


def _guess_tag(term: str) -> str | None:
    if re.search(r"[؀-ۿ]", term):
        return "ar"
    if re.search(r"[a-z][235789]|[235789][a-z]", term.lower()):
        return "aeb-Latn"
    if re.search(r"[äöüß]", term.lower()):
        return "de"
    if re.search(r"[şğı]", term.lower()):
        return "tr"
    return None


def current_version(db: Session) -> int:
    return int(db.execute(select(func.coalesce(func.max(OntologyLabel.version), 0))).scalar_one())


def learned_labels(db: Session) -> list[tuple[str, str, str]]:
    rows = db.execute(select(OntologyLabel).where(OntologyLabel.actif.is_(True))).scalars()
    return [(r.concept, r.libelle, r.langue) for r in rows]


def build_graph(db: Session) -> Graph:
    g = Graph()
    g.bind("afi", AFI)
    g.bind("skos", SKOS)
    g.bind("owl", OWL)
    g.bind("dcterms", DCTERMS)
    g.bind("prov", PROV)
    onto = URIRef(str(AFI).rstrip("#"))
    g.add((onto, RDF.type, OWL.Ontology))
    g.add((onto, OWL.versionInfo, Literal(f"1.{current_version(db)}")))
    g.add((onto, RDFS.label, Literal("Ontologie Dalila — AFI", lang="fr")))
    for prop in (SKOS.prefLabel, SKOS.altLabel, SKOS.hiddenLabel, DCTERMS.source, PROV.wasDerivedFrom):
        g.add((prop, RDF.type, OWL.AnnotationProperty))

    # Classes (9 familles) + sous-classes de Lieu
    for name, labels in FAMILIES.items():
        g.add((AFI[name], RDF.type, OWL.Class))
        for tag, label in labels.items():
            g.add((AFI[name], RDFS.label, Literal(label, lang=tag)))
        for tag, syns in CORE_SYNONYMS.get(name, {}).items():
            for s in syns:
                g.add((AFI[name], SKOS.altLabel, Literal(s, lang=tag)))
    for sub, labels in {"Gouvernorat": {"fr": "Gouvernorat", "ar": "ولاية", "en": "Governorate"},
                        "ZoneIndustrielle": {"fr": "Zone industrielle", "ar": "منطقة صناعية", "en": "Industrial zone"}}.items():
        g.add((AFI[sub], RDF.type, OWL.Class))
        g.add((AFI[sub], RDFS.subClassOf, AFI.Lieu))
        for tag, label in labels.items():
            g.add((AFI[sub], RDFS.label, Literal(label, lang=tag)))
    g.add((AFI.Activite, RDF.type, OWL.Class))
    g.add((AFI.Activite, RDFS.label, Literal("Activité", lang="fr")))
    # Familles mutuellement disjointes (OWL 2 AllDisjointClasses)
    disjoint = BNode()
    g.add((disjoint, RDF.type, OWL.AllDisjointClasses))
    members = BNode()
    Collection(g, members, [AFI[n] for n in FAMILIES])
    g.add((disjoint, OWL.members, members))

    def obj_prop(name: str, domain: str, rng: str, label: str) -> None:
        g.add((AFI[name], RDF.type, OWL.ObjectProperty))
        g.add((AFI[name], RDFS.domain, AFI[domain]))
        g.add((AFI[name], RDFS.range, AFI[rng]))
        g.add((AFI[name], RDFS.label, Literal(label, lang="fr")))

    def data_prop(name: str, domain: str, dtype: URIRef, label: str) -> None:
        g.add((AFI[name], RDF.type, OWL.DatatypeProperty))
        g.add((AFI[name], RDFS.domain, AFI[domain]))
        g.add((AFI[name], RDFS.range, dtype))
        g.add((AFI[name], RDFS.label, Literal(label, lang="fr")))

    obj_prop("situeDansZone", "Lot", "ZoneIndustrielle", "situé dans la zone")
    obj_prop("situeDansGouvernorat", "ZoneIndustrielle", "Gouvernorat", "situé dans le gouvernorat")
    obj_prop("disposeDe", "ZoneIndustrielle", "Commodite", "dispose de")
    obj_prop("autoriseSecteur", "ZoneIndustrielle", "SecteurActivite", "autorise le secteur")
    obj_prop("autoriseActivite", "ZoneIndustrielle", "Activite", "autorise l'activité")
    obj_prop("interditActivite", "ZoneIndustrielle", "Activite", "interdit l'activité")
    obj_prop("releveDuSecteur", "Activite", "SecteurActivite", "relève du secteur")
    obj_prop("accompagnePar", "SecteurActivite", "Organisme", "accompagné par")
    obj_prop("eligibleA", "Gouvernorat", "Incitation", "éligible à")
    obj_prop("fourniPar", "ServiceAFI", "Organisme", "fourni par")
    data_prop("superficieM2", "Lot", XSD.decimal, "superficie (m²)")
    data_prop("prixM2", "Lot", XSD.decimal, "prix au m² (DT)")
    data_prop("statut", "Lot", XSD.string, "statut")
    data_prop("groupeDeveloppementRegional", "Gouvernorat", XSD.integer, "groupe de développement régional")

    # Individus
    for code, (label, syns) in SECTEURS.items():
        u = AFI[f"secteur_{code}"]
        g.add((u, RDF.type, AFI.SecteurActivite))
        g.add((u, SKOS.prefLabel, Literal(label, lang="fr")))
        for s in syns:
            tag = _guess_tag(s)
            g.add((u, SKOS.altLabel, Literal(s, lang=tag)) if tag else (u, SKOS.hiddenLabel, Literal(s)))
    for code, (label, syns) in COMMODITES.items():
        u = AFI[f"commodite_{code}"]
        g.add((u, RDF.type, AFI.Commodite))
        g.add((u, SKOS.prefLabel, Literal(label, lang="fr")))
        for s in syns:
            tag = _guess_tag(s)
            g.add((u, SKOS.altLabel, Literal(s, lang=tag)) if tag else (u, SKOS.hiddenLabel, Literal(s)))
    for gov in db.execute(select(Gouvernorat)).scalars():
        u = AFI[f"gouvernorat_{gov.code}"]
        g.add((u, RDF.type, AFI.Gouvernorat))
        g.add((u, SKOS.prefLabel, Literal(gov.nom_fr, lang="fr")))
        g.add((u, SKOS.prefLabel, Literal(gov.nom_ar, lang="ar")))
        g.add((u, SKOS.prefLabel, Literal(gov.nom_en, lang="en")))
        if gov.groupe_zdr:
            g.add((u, AFI.groupeDeveloppementRegional, Literal(gov.groupe_zdr, datatype=XSD.integer)))
            inc = AFI[f"incitation_zdr_groupe{gov.groupe_zdr}"]
            g.add((inc, RDF.type, AFI.Incitation))
            g.add((inc, SKOS.prefLabel, Literal(f"Développement régional — groupe {gov.groupe_zdr}", lang="fr")))
            g.add((u, AFI.eligibleA, inc))
    for act in db.execute(select(Activite)).scalars():
        u = AFI[f"activite_{act.code}"]
        g.add((u, RDF.type, AFI.Activite))
        g.add((u, SKOS.prefLabel, Literal(act.libelle_fr, lang="fr")))
        g.add((u, AFI.releveDuSecteur, AFI[f"secteur_{act.secteur}"]))
    # Zones publiées seulement (l'export Turtle est public ; une zone non publiée reste interne à l'AFI)
    zones = db.execute(select(Zone).where(Zone.visible.is_(True)).options(selectinload(Zone.gouvernorat),
                                            selectinload(Zone.commodites).selectinload(ZoneCommodite.commodite),
                                            selectinload(Zone.activites).selectinload(ZoneActivite.activite))).scalars()
    for z in zones:
        u = AFI[f"zone_{z.id}"]
        g.add((u, RDF.type, AFI.ZoneIndustrielle))
        g.add((u, SKOS.prefLabel, Literal(z.nom)))  # noms de zones : jamais traduits
        g.add((u, AFI.situeDansGouvernorat, AFI[f"gouvernorat_{z.gouvernorat.code}"]))
        for zc in z.commodites:
            if zc.disponible:
                g.add((u, AFI.disposeDe, AFI[f"commodite_{zc.commodite.code}"]))
        secteurs = set()
        for za in z.activites:
            prop = AFI.autoriseActivite if za.statut == "autorisee" else AFI.interditActivite
            g.add((u, prop, AFI[f"activite_{za.activite.code}"]))
            if za.statut == "autorisee":
                secteurs.add(za.activite.secteur)
        for s in secteurs:
            g.add((u, AFI.autoriseSecteur, AFI[f"secteur_{s}"]))
    for lot in db.execute(select(Lot).join(Zone).where(Zone.visible.is_(True))).scalars():
        u = AFI[f"lot_{lot.id}"]
        g.add((u, RDF.type, AFI.Lot))
        g.add((u, SKOS.prefLabel, Literal(lot.reference)))
        g.add((u, AFI.situeDansZone, AFI[f"zone_{lot.zone_id}"]))
        g.add((u, AFI.superficieM2, Literal(lot.superficie_m2, datatype=XSD.decimal)))
        if lot.prix_m2 is not None:
            g.add((u, AFI.prixM2, Literal(lot.prix_m2, datatype=XSD.decimal)))
        g.add((u, AFI.statut, Literal(lot.statut)))
    orgs = {o.code: o for o in db.execute(select(Organisme)).scalars()}
    for o in orgs.values():
        u = AFI[f"organisme_{o.code}"]
        g.add((u, RDF.type, AFI.Organisme))
        g.add((u, SKOS.prefLabel, Literal(o.nom, lang="fr")))
        g.add((u, SKOS.altLabel, Literal(o.code)))
    if "APII" in orgs:
        for s in SECTEURS:
            if s not in {"tic", "logistique"}:
                g.add((AFI[f"secteur_{s}"], AFI.accompagnePar, AFI["organisme_APII"]))
    for proc in db.execute(select(Procedure)).scalars():
        u = AFI[f"service_{proc.code}"]
        g.add((u, RDF.type, AFI.ServiceAFI))
        g.add((u, AFI.fourniPar, AFI["organisme_AFI"]))
        for tag, title in json.loads(proc.titres_json).items():
            g.add((u, SKOS.prefLabel, Literal(title, lang=tag)))

    # Synonymes publiés par l'apprentissage contrôlé (avec provenance)
    for row in db.execute(select(OntologyLabel).where(OntologyLabel.actif.is_(True))).scalars():
        u = concept_uri(row.concept)
        if u is None:
            continue
        tag = LANG_TAGS.get(row.langue, row.langue)
        g.add((u, SKOS.altLabel, Literal(row.libelle, lang=tag)))
        note = BNode()
        g.add((note, RDF.type, PROV.Entity))
        g.add((note, RDFS.label, Literal(row.libelle, lang=tag)))
        g.add((note, PROV.wasDerivedFrom, Literal(f"apprentissage:{row.candidat_id}")))
        g.add((note, DCTERMS.source, Literal(row.origine)))
        g.add((note, OWL.versionInfo, Literal(row.version)))
        g.add((note, DCTERMS.subject, u))
    return g


_FORBIDDEN_SPARQL = re.compile(r"\b(INSERT|DELETE|LOAD|CLEAR|DROP|CREATE|COPY|MOVE|ADD|SERVICE)\b", re.IGNORECASE)


def sparql(db: Session, query: str, graph: Graph | None = None) -> dict[str, Any]:
    """Exécute une requête SPARQL 1.1 en lecture seule (SELECT / ASK)."""
    if _FORBIDDEN_SPARQL.search(query):
        raise ValueError("Seules les requêtes de lecture (SELECT, ASK) sont autorisées.")
    g = graph or build_graph(db)
    result = g.query(query, initNs={"afi": AFI, "skos": SKOS, "rdfs": RDFS, "owl": OWL, "xsd": XSD})
    if result.type == "ASK":
        return {"type": "ASK", "boolean": bool(result.askAnswer)}
    if result.type != "SELECT":
        raise ValueError("Seules les requêtes de lecture (SELECT, ASK) sont autorisées.")
    vars_ = [str(v) for v in result.vars]
    rows = [{v: (str(r[v]) if r[v] is not None else None) for v in vars_} for r in result]
    return {"type": "SELECT", "vars": vars_, "rows": rows}


def resolve_term(db: Session, term: str, graph: Graph | None = None) -> list[dict[str, str]]:
    """Retrouve les concepts portant ce libellé (toutes langues) — similarité par libellés SKOS/RDFS."""
    q = """
    SELECT DISTINCT ?concept ?type WHERE {
      ?concept (skos:prefLabel|skos:altLabel|skos:hiddenLabel|rdfs:label) ?l .
      OPTIONAL { ?concept a ?type . }
      FILTER(LCASE(STR(?l)) = LCASE(?term))
    }"""
    g = graph or build_graph(db)
    res = g.query(q, initNs={"skos": SKOS, "rdfs": RDFS}, initBindings={"term": Literal(term)})
    return [{"concept": str(r.concept), "type": str(r.type) if r.type else None} for r in res]


def check_consistency(graph: Graph) -> dict[str, Any]:
    """Contrôle de cohérence : clôture OWL-RL puis recherche de violations (disjonction, owl:Nothing)."""
    import owlrl

    closed = Graph()
    for triple in graph:
        closed.add(triple)
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics, rdfs_closure=False, axiomatic_triples=False,
                           datatype_axioms=False).expand(closed)
    problems: list[str] = []
    for s in closed.subjects(RDF.type, OWL.Nothing):
        problems.append(f"{s} est de type owl:Nothing (incohérence)")
    families = [AFI[n] for n in FAMILIES]
    for s in set(closed.subjects(RDF.type, None)):
        types = set(closed.objects(s, RDF.type)) & set(families)
        if len(types) > 1:
            problems.append(f"{s} appartient à des familles disjointes : {sorted(str(t) for t in types)}")
    # owlrl matérialise les violations détectées sous forme de triplets de diagnostic
    for s, _p, o in closed.triples((None, RDFS.comment, None)):
        if "violation" in str(o).lower() or "inconsistency" in str(o).lower():
            problems.append(str(o))
    return {"coherent": not problems, "triplets": len(graph), "triplets_infere": len(closed), "problemes": problems[:20]}


def export_turtle(db: Session) -> str:
    return build_graph(db).serialize(format="turtle")
