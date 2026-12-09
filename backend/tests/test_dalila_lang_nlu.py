"""Compréhension multilingue : détection de langue / dialecte / arabizi et extraction des critères."""
from __future__ import annotations

import pytest

from app.dalila.lang import detect
from app.dalila.nlu import build_index, parse

INDEX = build_index([(8, "ZI Démo Sfax A"), (9, "ZI Démo Sfax B")])


@pytest.mark.parametrize("text,lang,script", [
    ("Je cherche un terrain de 3000 m2 à Sfax près du port", "fr", "latn"),
    ("I am looking for a plot near the airport in Sousse", "en", "latn"),
    ("أريد قطعة أرض في صفاقس قريبة من الميناء", "ar", "arab"),
    ("نحب قطعة أرض في سوسة قريبة من الطريق السيارة", "tn", "arab"),
    ("nheb 9at3a fi sfax 9rib lel port", "tn", "latn"),
    ("wesh kayen terrain f gabes bezzaf mlih", "dz", "latn"),
    ("nbi gat3a fi sfax hala", "ly", "latn"),
    ("Ich suche ein Grundstück in Bizerte in der Nähe vom Hafen", "de", "latn"),
    ("Monastir'da limana yakın bir arsa arıyorum", "tr", "latn"),
])
def test_detection_langues_et_dialectes(text, lang, script):
    r = detect(text)
    assert (r.lang, r.script) == (lang, script), r


def test_code_switching_francais_tunisien_reste_dialecte():
    assert detect("bonjour nheb terrain fi sousse").lang == "tn"


def test_message_court_garde_la_langue_precedente():
    prev = detect("nheb 9at3a fi sfax")
    assert detect("3000 m2", previous=prev).lang == "tn"


def test_criteres_complets_fr():
    p = parse("terrain de 3000 m2 à Sfax près du port, budget 300 mille dinars", "fr", INDEX)
    assert p.intents[0] == "search"
    assert p.gouvernorats == ["sfax"]
    assert (p.surface_min, p.surface_max) == (2400, 4500)
    assert p.budget_max == 300000
    assert p.proximites == ["port"]


@pytest.mark.parametrize("text,bounds", [
    ("between 2000 and 5000 m2 in Sousse", (2000, 5000)),
    ("entre 1 et 2 ha à Gabès", (10000, 20000)),
])
def test_intervalles_de_surface(text, bounds):
    p = parse(text, "fr", INDEX)
    assert (p.surface_min, p.surface_max) == bounds


def test_malyoun_hypothese_explicite_et_alf_ambigu():
    p = parse("nheb terrain b 200 malyoun", "tn", INDEX)
    assert p.budget_max == 200000 and "malyoun" in p.hypotheses
    q = parse("nheb terrain b 300 alf", "tn", INDEX)
    assert q.ambiguites and q.budget_max is None  # on demande plutôt que deviner


def test_enchere_comment_participer_est_une_procedure():
    p = parse("comment participer à une vente aux enchères", "fr", INDEX)
    assert p.intents[0] == "procedure" and p.service == "ENCH"


def test_faute_de_frappe_sur_un_lieu():
    assert parse("terrain a Kairouann", "fr", INDEX).gouvernorats == ["kairouan"]


def test_jeu_de_non_regression_complet(db):
    from app.dalila import learning
    assert learning.regression_score(db) == 1.0
