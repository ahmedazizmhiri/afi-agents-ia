"""Gabarits de Dalila : chaque variante est complète, garde les mêmes faits que le français, et rend les libellés
de données (secteurs, gouvernorats, organismes) dans sa langue et son écriture."""
from __future__ import annotations

import re
import string
import uuid

import pytest

from app.dalila import agent, i18n
from app.dalila.i18n import FALLBACK, NEUTRAL_KEYS, T
from app.dalila.lang import detect
from app.dalila.nlu import parse

VARIANTES = sorted(T)
ARABE = re.compile(r"[؀-ۿ]")


def _champs(template: str) -> set[str]:
    return {name for _, name, _, _ in string.Formatter().parse(template) if name}


def _rendu(db, question: str, variante: str) -> str:
    lang = detect(question)
    p = parse(question, lang.lang, agent.get_index(db))
    plan = agent.decide(db, p, {}, {}, lang, uuid.uuid4().hex, message=question)
    return agent.render(plan, variante, True)


# ------------------------------------------------------------------------------------------------ gabarits
@pytest.mark.parametrize("variante", VARIANTES)
def test_chaque_variante_definit_toutes_les_cles(variante):
    attendues = set(T["fr"]) - NEUTRAL_KEYS
    manquantes = attendues - set(T[variante])
    assert not manquantes, sorted(manquantes)
    assert set(T[variante]) <= set(T["fr"]), sorted(set(T[variante]) - set(T["fr"]))


@pytest.mark.parametrize("variante", VARIANTES)
def test_memes_champs_que_le_francais(variante):
    differences = {k: (sorted(_champs(v)), sorted(_champs(T["fr"][k])))
                   for k, v in T[variante].items() if _champs(v) != _champs(T["fr"][k])}
    assert not differences, differences


def test_cles_neutres_sans_mot_a_traduire():
    for key in NEUTRAL_KEYS:
        texte = re.sub(r"\{[a-z0-9_]+\}", "", T["fr"][key])
        assert not re.search(r"[A-Za-zÀ-ÿ]{3,}", texte.replace("km", "")), (key, T["fr"][key])


def test_dialectes_algerien_et_libyen_ne_passent_pas_par_le_tunisien():
    for variante in ("dz_latn", "dz_arab", "ly_latn", "ly_arab"):
        assert not any(v.startswith("tn_") for v in FALLBACK[variante]), variante


@pytest.mark.parametrize("variante", [v for v in VARIANTES if v in i18n.ARABIC_SCRIPT])
def test_variantes_arabes_sans_phrase_latine(variante):
    for key, template in T[variante].items():
        texte = re.sub(r"\{[a-z0-9_]+\}|https?://\S+|\b(AFI|APII|PDF|DT|km|m²)\b", "", template)
        assert not re.search(r"[A-Za-z]{4,}", texte), (key, template)


# ------------------------------------------------------------------------------------------------ libellés de données
def test_secteurs_traduits_avec_repli():
    assert i18n.secteur("fr", "textile") == "Textile et habillement"
    assert i18n.secteur("tn_latn", "textile") == "Textile et habillement"
    assert i18n.secteur("de", "textile") == "Textil und Bekleidung"
    assert i18n.secteur("tr", "tic") == "Bilişim hizmetleri"
    assert i18n.secteur("ly_latn", "textile") == "Textiles and clothing"
    assert i18n.secteur("dz_arab", "textile") == "النسيج والملابس"
    assert i18n.secteur("de", "inconnu") == "inconnu"


def test_gouvernorats_en_ecriture_arabe():
    assert i18n.gouvernorat("ar", "sfax") == "صفاقس"
    assert i18n.gouvernorat("ly_arab", "sfax") == "صفاقس"
    assert i18n.gouvernorat("fr", "sfax") == "Sfax"
    assert i18n.gouvernorat("de", "inconnu", "Nom en base") == "Nom en base"


def test_traduction_d_organisme_seulement_pour_le_texte_relu():
    nom_fr, mission_fr = i18n.ORGANISMES_I18N["AFI"]["fr"]
    assert i18n.organisme("ar", "AFI", nom_fr, mission_fr)[0] == "الوكالة العقارية الصناعية"
    assert i18n.organisme("de", "AFI", nom_fr, mission_fr)[1].startswith("Erschließung")
    assert i18n.organisme("fr", "AFI", nom_fr, mission_fr) == (nom_fr, mission_fr)
    # Texte modifié par l'AFI en base : affiché tel quel tant que la traduction n'a pas été refaite
    nom, mission = i18n.organisme("en", "AFI", nom_fr, "Nouvelle mission.")
    assert (nom, mission) == ("Industrial Land Agency", "Nouvelle mission.")
    assert i18n.organisme("en", "XYZ", "Organisme", "Mission.") == ("Organisme", "Mission.")


# ------------------------------------------------------------------------------------------------ rendu
RECHERCHE = "Je cherche un terrain de 2000 à 6000 m2 à Sfax près du port avec un budget de 400000 DT"


@pytest.mark.parametrize("variante", ["ar", "tn_arab", "dz_arab", "ly_arab"])
def test_reponse_arabe_avec_noms_et_ponctuation_arabes(db, variante):
    message = _rendu(db, RECHERCHE, variante)
    assert "(صفاقس)" in message and "(Sfax)" not in message
    assert "؛" in message and "; " not in message
    assert "ZI Démo Sfax A" in message  # noms de zones jamais traduits


@pytest.mark.parametrize("variante,attendu,absent", [
    ("de", "Textil und Bekleidung", "Textile et habillement"),
    ("tr", "Tekstil ve hazır giyim", "Textile et habillement"),
    ("ly_latn", "Textiles and clothing", "Textile et habillement"),
    ("dz_arab", "النسيج والملابس", "Textile"),
    ("dz_latn", "Textile et habillement", "Textiles and clothing"),
])
def test_secteur_dans_la_langue_de_la_reponse(db, variante, attendu, absent):
    message = _rendu(db, "textile autorisé à Sfax ?", variante)
    assert attendu in message and absent not in message, message


@pytest.mark.parametrize("variante,attendu", [
    ("de", "Information und Begleitung ausländischer Investoren."),
    ("tr", "Yabancı yatırımcılara bilgi ve destek."),
    ("ly_arab", "إرشاد المستثمرين الأجانب ومرافقتهم."),
    ("dz_latn", "Information et accompagnement des investisseurs étrangers."),
])
def test_organismes_dans_la_langue_de_la_reponse(db, variante, attendu):
    message = _rendu(db, "qui contacter pour un investisseur étranger ?", variante)
    assert attendu in message, message


@pytest.mark.parametrize("variante,repli", [
    ("de", ["Why:", "available", "Distances:"]),
    ("tr", ["Why:", "available", "Distances:"]),
    ("dz_latn", ["Pourquoi", "Les plus pertinents"]),
    ("ly_latn", ["Pourquoi", "Les plus pertinents", "Hethom", "lots mte3"]),
])
def test_pas_de_phrase_de_repli(db, variante, repli):
    message = "\n".join(_rendu(db, q, variante) for q in (RECHERCHE, "comparer Sfax et Sousse"))
    for phrase in repli:
        assert phrase not in message, (phrase, message)


def test_lecture_vocale_du_dialecte_avec_noms_arabes(client):
    r = client.post("/carte/chatbot", json={"message": "nheb 9at3a fi sfax", "history": [], "lang": None,
                                            "contexte": {"session_id": uuid.uuid4().hex}})
    tts = r.json()["tts"]
    assert tts["lang"] == "ar-SA" and "صفاقس" in tts["text"] and "(Sfax)" not in tts["text"]
    assert ARABE.search(tts["text"])
