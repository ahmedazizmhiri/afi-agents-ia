"""Scénarios du guide d'évaluation du jury, sur les données de démonstration (fictives) : contexte de conversation,
forme de la réponse (détail, synthèse, tableau), corrections, informations manquantes, hors-sujet, anglais.

Marchés publics : le contexte est renvoyé par le client et revalidé à chaque tour (aucun droit attaché).
Dalila : la session garde la dernière question de fond ; une demande de forme seule la rejoue.
"""
from __future__ import annotations

import re
import string
import uuid

import pytest

from conftest import auth
from app.dalila import formats
from app.marches import i18n as marches_i18n

REF_DATE = "2026-12-09"


def _assistant(client, token, assistant, message, **extra):
    r = client.post("/api/marches/assistant", headers=auth(token),
                    json={"assistant": assistant, "message": message, "date_reference": REF_DATE, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def _conversation(client, token, assistant, *messages):
    """Enchaîne les messages comme l'interface : le contexte reçu est renvoyé au tour suivant."""
    contexte, out = None, []
    for message in messages:
        extra = {"contexte": contexte} if contexte else {}
        d = _assistant(client, token, assistant, message, **extra)
        contexte = d.get("contexte")
        out.append(d)
    return out


def _chat(client, message, session, lang=None):
    r = client.post("/carte/chatbot", json={"message": message, "history": [], "lang": lang,
                                            "contexte": {"session_id": session}})
    assert r.status_code == 200, r.text
    return r.json()


# ============================================================================== Marchés publics
def test_meme_marche_au_tour_suivant(client):
    etat, suite = _conversation(client, "demo-chef-projet", "suivi", "Où en est le marché AO-2026-01 ?",
                                "Et concernant ce même marché, quelles sont les prochaines étapes ?")
    assert etat["contexte"]["marche_ref"] == "AO-2026-01"
    assert suite["intention"] == "prochaines_etapes"
    assert "AO-2026-01" in suite["message"] and suite["tableau"]["lignes"]


def test_le_contexte_ne_donne_aucun_droit(client):
    # Contexte forgé désignant un marché hors du périmètre de l'utilisateur : rien n'est révélé, rien n'est gardé
    d = _assistant(client, "demo-chef-projet", "suivi", "Et concernant ce même marché, quelles sont les prochaines étapes ?",
                   contexte={"marche_ref": "AO-2026-02", "sujet": "marche"})
    assert "introuvable dans votre périmètre" in d["message"]
    assert "Fourniture" not in d["message"] and not d.get("tableau")
    assert "marche_ref" not in d["contexte"]
    r = client.post("/api/marches/assistant", headers=auth("demo-chef-projet"),
                    json={"assistant": "suivi", "message": "suite", "contexte": {"marche_ref": "x'; drop table"}})
    assert r.status_code == 422


def test_preparation_d_un_besoin_puis_correction(client):
    besoin, montant, correction = _conversation(
        client, "demo-acheteur", "passation", "L'AFI souhaite acquérir 50 ordinateurs. Aide-moi à préparer ce marché.",
        "Le budget estimé est de 150 000 DT TTC", "Non, finalement il faut 80 ordinateurs pour 240 000 DT TTC")
    assert besoin["intention"] == "preparation_marche"
    assert "50 ordinateurs" in besoin["message"] and "montant estimé" in besoin["message"]  # information manquante
    assert besoin["contexte"]["besoin"]["quantite"] == 50
    assert montant["contexte"]["besoin"]["montant"] == 150000
    assert "quantité 50 → 80" in correction["message"] and "240 000 DT" in correction["message"]
    assert "procédure simplifiée" in correction["message"].lower()
    assert correction["contexte"]["besoin"]["quantite"] == 80


def test_forme_de_la_reponse_sur_la_question_precedente(client):
    _, tableau, detail, synthese = _conversation(
        client, "demo-chef-projet", "suivi", "Quelles sont les prochaines étapes du marché AO-2026-01 ?",
        "Résume-moi les étapes sous forme de tableau", "Explique en détail", "Fais une synthèse courte")
    assert tableau["format"] == "tableau" and tableau["intention"] == "prochaines_etapes"
    assert tableau["tableau"]["colonnes"][:2] == ["N°", "Étape"] and tableau["tableau"]["lignes"]
    assert detail["format"] == "detail" and synthese["format"] == "synthese"
    assert len(synthese["message"]) < len(detail["message"])
    assert "synthèse courte" in synthese["message"]


def test_analyse_avancement_40_pour_65(client):
    d = _assistant(client, "demo-chef-projet", "suivi",
                   "Le marché AO-2026-01 est réalisé à 40 % alors que 65 % du délai est consommé.")
    assert d["intention"] == "analyse_avancement"
    a = d["donnees"]["analyse"]
    assert (a["ecart_points"], a["indice_rythme"], a["projection_duree_pct"]) == (-25.0, 0.62, 162.5)
    assert a["facteur_acceleration"] == 2.79 and a["niveau"] == "critique"
    assert a["seuils_indicatifs"]["statut"] == "a_valider"  # seuils proposés, pas une règle validée


def test_dg_marches_critiques_et_synthese(client):
    critiques = _assistant(client, "demo-dg", "dg", "Quels sont les marchés les plus critiques ?")
    assert "Marchés les plus critiques" in critiques["message"]
    assert re.search(r"1\) AO-2026-\d+", critiques["message"])
    synthese = _assistant(client, "demo-dg", "dg", "Prépare une synthèse pour la Direction Générale")
    assert "Synthèse pour la Direction Générale" in synthese["message"]
    for section in ("1. ", "2. ", "3. ", "4. ", "5. "):
        assert section in synthese["message"]


@pytest.mark.parametrize("message", ["Peux-tu résoudre 2x + 5 = 15 ?", "Quelle est la capitale de la France ?"])
def test_marches_hors_perimetre_refus_poli(client, message):
    d = _assistant(client, "demo-acheteur", "passation", message)
    assert d["intention"] == "hors_perimetre"
    assert "sort de mon domaine" in d["message"] and "passation" in d["message"]


def test_marches_en_anglais(client):
    d = _assistant(client, "demo-chef-projet", "suivi", "What are the next steps for AO-2026-01?")
    assert d["lang"] == "en" and d["intention"] == "prochaines_etapes"
    assert "To handle first" in d["message"]


def test_marches_gabarits_complets_dans_les_5_variantes():
    champs = lambda s: {n for _, n, _, _ in string.Formatter().parse(s) if n}  # noqa: E731
    for variante, gabarits in marches_i18n.T.items():
        assert set(gabarits) == set(marches_i18n.T["fr"]), variante
        diff = {k: v for k, v in gabarits.items() if champs(v) != champs(marches_i18n.T["fr"][k])}
        assert not diff, (variante, diff)
    for table in (marches_i18n.STATUTS_PLAN, marches_i18n.ACTIONS_LIBELLES, marches_i18n.ALERTES):
        assert "en" in table


# ============================================================================== Dalila
def test_dalila_demande_les_informations_manquantes(client):
    d = _chat(client, "Je cherche un terrain pour installer une usine dans la région de Sousse", uuid.uuid4().hex)
    assert d["action"] == "recherche"
    assert "Pour affiner la recherche" in d["message"]
    for mot in ("superficie", "budget", "activité"):
        assert mot in d["message"]


def test_dalila_correction_garde_le_lieu(client):
    session = uuid.uuid4().hex
    _chat(client, "Je cherche un lot industriel à Sousse de 5000 m²", session)
    d = _chat(client, "non, plutôt 2000 m²", session)
    assert d["message"].startswith("C'est noté, je corrige la recherche.")
    zones = re.findall(r"\[\[ZONE:\d+:([^\]]+)\]\]", d["message"])
    assert zones and all("Sousse" in z for z in zones)


@pytest.mark.parametrize("message", ["Peux-tu résoudre 2x + 5 = 15 ?", "Quelle est la capitale de la France ?",
                                     "ما هي عاصمة فرنسا؟"])
def test_dalila_hors_sujet_refus_poli(client, message):
    d = _chat(client, message, uuid.uuid4().hex)
    assert d["action"] == "hors_sujet"
    assert "[[CHOIX:" in d["message"]  # rappel de ce que Dalila sait faire


@pytest.mark.parametrize("message", ["terrain de 2000 m - 3000 m à Sfax", "usine de film plastique à Sfax"])
def test_dalila_questions_du_domaine_jamais_refusees(client, message):
    assert _chat(client, message, uuid.uuid4().hex)["action"] == "recherche"


def test_dalila_etapes_numerotees_puis_tableau_synthese_detail(client):
    session = uuid.uuid4().hex
    proc = _chat(client, "Quelles sont les étapes pour acheter un lot industriel ?", session)
    assert proc["action"] == "procedure" and "\n   1. " in proc["message"] and "\n   5. " in proc["message"]
    tableau = _chat(client, "Résume-moi les étapes sous forme de tableau", session)
    assert tableau["format"] == "tableau" and tableau["reprise"] and tableau["action"] == "procedure"
    assert "| N° | Étape |" in tableau["message"] and "\n| 1 | " in tableau["message"]
    assert "|" not in tableau["tts"]["text"]  # la voix ne lit pas un tableau
    synthese = _chat(client, "Fais-moi une synthèse courte", session)
    assert synthese["format"] == "synthese" and "Synthèse — demandez « en détail »" in synthese["message"]
    detail = _chat(client, "Explique-moi en détail", session)
    assert detail["format"] == "detail" and len(detail["message"]) > len(synthese["message"])


def test_dalila_recherche_en_tableau_et_forme_sans_question(client):
    session = uuid.uuid4().hex
    assert _chat(client, "sous forme de tableau", session)["action"] == "clarification"
    _chat(client, "Je cherche un terrain à Sfax", session)
    d = _chat(client, "en tableau", session)
    assert d["action"] == "recherche" and d["format"] == "tableau"
    lignes = [x for x in d["message"].splitlines() if x.startswith("|")]
    assert lignes[0].startswith("| Lot | Zone |") and all("[[LOT:" in x for x in lignes[1:])
    assert "Pour affiner" not in d["message"]  # la relance d'informations ne s'affiche pas dans un tableau


def test_formats_detection_et_decoupage_des_etapes():
    assert formats.demande("Résume-moi les étapes sous forme de tableau") == "tableau"
    assert formats.pure("Explique-moi en détail") and formats.pure("لخصلي المراحل في جدول")
    assert not formats.pure("Explique en détail la procédure d'acquisition")
    assert formats.demande("tableau de bord") is None
    assert formats.correction("non, plutôt 2000 m²") and not formats.correction("Je cherche à Sousse")
    # Texte inventé : étapes sur une ligne, puis une par ligne
    avant, etapes, apres = formats.etapes("Intro.\nÉtapes : 1) demande ; 2) examen ; 3) décision.\nPièces : x.")
    assert (avant, etapes, apres) == (["Intro.", "Étapes :"], ["Demande", "Examen", "Décision."], ["Pièces : x."])
    assert formats.etapes("Titre\n1) un\n2) deux\nFin")[1] == ["Un", "Deux"]
    assert formats.etapes("Rien de numéroté ; 1) seul.")[1] == []
