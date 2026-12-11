"""Dalila en mode agent : le visiteur confie son projet, Dalila cherche, vérifie, constitue le dossier et demande
un rendez-vous ; l'AFI répond depuis la supervision, puis la mission reprend.

Le modèle est simulé (étapes JSON scriptées) : ces tests vérifient les outils, les garde-fous et le cycle de vie,
pas la qualité d'un modèle réel (mesures avec le vrai modèle : docs/architecture.md).
"""
from __future__ import annotations

import json

import pytest
from sqlalchemy import delete

from app.core import mission
from app.core.llm import ChatTurn, LLMProvider
from app.core.mission import AgentAction, AgentMemoire, AgentMission
from app.dalila import mission_dalila as md

from conftest import auth

AGENT_AFI = auth("demo-agent-afi")
SESSION = "session-test-0001"
OBJECTIF = ("Je veux installer une usine textile d'environ 2 000 m² à Sousse ou Monastir avec un budget de "
            "400 000 DT : trouve-moi le meilleur terrain et prépare mon dossier.")


class Scripte(LLMProvider):
    name = "fake"
    model = "modele-test"
    supports_tools = True

    def __init__(self, etapes, available=True):
        self.etapes = list(etapes)
        self._available = available

    def available(self) -> bool:
        return self._available

    def chat(self, messages, tools=None, *, max_tokens=700, json_schema=None, timeout=None):
        demande_plan = "analyse" in ((json_schema or {}).get("properties") or {})
        if demande_plan and (not self.etapes or "plan" not in self.etapes[0]):
            return ChatTurn(content=json.dumps({"analyse": "", "plan": []}), tool_calls=[])
        if not self.etapes:
            return ChatTurn(content=json.dumps(pas("terminer", rapport="")), tool_calls=[])
        e = self.etapes.pop(0)
        return ChatTurn(content=json.dumps(e, ensure_ascii=False), tool_calls=[])


def plan(*etapes):
    return {"analyse": "Chercher, vérifier, constituer le dossier, demander un rendez-vous.",
            "plan": list(etapes) or ["Chercher", "Constituer le dossier"]}


def pas(outil, pensee="Étape suivante.", **parametres):
    return {"pensee": pensee, "prochaine_action": {"outil": outil, "parametres": parametres}}


@pytest.fixture()
def modele(monkeypatch):
    monkeypatch.setattr(mission, "ASYNCHRONE", False)
    holder: dict = {}

    def installer(etapes, available=True):
        holder["p"] = Scripte(etapes, available)
        monkeypatch.setattr(mission, "get_provider", lambda: holder["p"])
        return holder["p"]

    return installer


@pytest.fixture(autouse=True)
def _nettoyage(client):  # noqa: ARG001
    yield
    from app.core import db as core_db

    with core_db.session() as s:
        s.execute(delete(AgentAction).where(AgentAction.module == "dalila"))
        s.execute(delete(AgentMemoire).where(AgentMemoire.module == "dalila"))
        for m in s.query(AgentMission).filter(AgentMission.module == "dalila",
                                              AgentMission.statut.in_(("en_file", "planification", "en_cours"))):
            m.statut = "arretee"
        s.commit()


def _lancer(client, objectif=OBJECTIF, session=SESSION):
    r = client.post("/api/dalila/missions", json={"objectif": objectif, "session_id": session})
    assert r.status_code == 201, r.text
    return r.json()


SCENARIO = [
    plan("Chercher les lots", "Vérifier l'activité", "Constituer le dossier", "Demander un rendez-vous"),
    pas("rechercher_lots", "Je cherche à Sousse.", lieu="Sousse", secteur="textile"),
    pas("verifier_compatibilite", "Je vérifie l'activité.", lieu="Sousse", secteur="textile"),
    pas("constituer_dossier", "Je constitue le dossier.", lots="SOU-A-L03, SOU-A-L01", secteur="textile"),
    pas("demander_rendez_vous", "Je demande un rendez-vous.", motif="Présentation du projet textile."),
    pas("terminer", rapport="Votre dossier est prêt avec SOU-A-L03 et SOU-A-L01 ; un rendez-vous est demandé."),
]


def _etapes(m, outil=None, type_=None):
    return [e for e in m["etapes"] if (outil is None or e["outil"] == outil) and (type_ is None or e["type"] == type_)]


# ------------------------------------------------------------------------------------------- cycle complet
def test_mission_cherche_verifie_constitue_le_dossier_et_attend_l_afi(client, modele):
    modele(SCENARIO)
    m = _lancer(client)
    assert m["statut"] == "en_attente_validation", m.get("erreur")
    assert "user_id" not in m and "user_role" not in m  # vue visiteur : pas d'identifiant de session

    # La recherche applique d'office les critères du visiteur et marque chaque lot (faits déterministes)
    recherche = json.loads(_etapes(m, "rechercher_lots", "observation")[0]["contenu"])
    assert recherche["criteres_appliques"]["budget_max"] == 400000
    assert recherche["lieux"] and all("Sousse" in z for z in recherche["lieux"])
    assert all(lot["statut"] != "reserve" for lot in recherche["lots"])
    assert all("dans_le_budget" in lot and lot["activite"] == "autorisee" for lot in recherche["lots"])

    types = {a["type"]: a for a in m["actions"]}
    assert set(types) == {"dossier", "rendez_vous"}
    dossier = types["dossier"]["contenu"]
    assert "SOU-A-L03" in dossier and "SOU-A-L01" in dossier and "Textile" in dossier
    assert "1 500 m²" in dossier and "Démarche d'acquisition" in dossier
    assert types["rendez_vous"]["statut"] == "en_attente"
    assert "SOU-A-L03" in m["rapport"]

    # Une autre session ne voit pas la mission
    assert client.get(f"/api/dalila/missions/{m['id']}", params={"session_id": "autre-session-99"}).status_code == 404
    assert client.get(f"/api/dalila/missions/{m['id']}", params={"session_id": SESSION}).status_code == 200


def test_reponse_de_l_afi_reprend_la_mission(client, modele):
    modele(SCENARIO)
    m = _lancer(client)
    demandes = client.get("/api/dalila/agent/demandes", headers=AGENT_AFI).json()
    demande = next(d for d in demandes if d["mission_id"] == m["id"])
    assert demande["dossier"]["type"] == "dossier" and demande["mission"]["objectif"].startswith("Je veux")

    modele([pas("terminer", rapport="L'AFI a accepté le rendez-vous : le service commercial vous recontacte.")])
    r = client.post(f"/api/dalila/agent/demandes/{demande['id']}/reponse", headers=AGENT_AFI,
                    json={"decision": "approuver", "commentaire": "Rendez-vous mardi matin au siège."})
    assert r.status_code == 200, r.text
    assert r.json()["mission_reprise"] == m["id"]

    fin = client.get(f"/api/dalila/missions/{m['id']}", params={"session_id": SESSION}).json()
    assert fin["statut"] == "terminee"
    assert _etapes(fin, type_="decision_humaine")
    rdv = next(a for a in fin["actions"] if a["type"] == "rendez_vous")
    assert rdv["statut"] == "approuvee" and "mardi" in rdv["commentaire"]
    assert "accepté" in fin["rapport"]

    # Une seule réponse ; réservée aux agents AFI
    again = client.post(f"/api/dalila/agent/demandes/{demande['id']}/reponse", headers=AGENT_AFI,
                        json={"decision": "rejeter"})
    assert again.status_code == 409


def test_demandes_reservees_aux_agents_afi(client, modele):
    modele(SCENARIO)
    _lancer(client)
    assert client.get("/api/dalila/agent/demandes").status_code == 401
    assert client.get("/api/dalila/agent/demandes", headers=auth("demo-acheteur")).status_code == 403
    assert client.post("/api/dalila/agent/demandes/999999/reponse", headers=AGENT_AFI,
                       json={"decision": "approuver"}).status_code == 404


# ------------------------------------------------------------------------------------------- garde-fous
def test_lot_reserve_jamais_propose_et_budget_invente_ecarte(client, modele):
    modele([plan(),
            pas("rechercher_lots", lieu="Sousse", secteur="textile", budget_max_dt=9000000),
            pas("constituer_dossier", lots="SOU-A-L05", secteur="textile"),
            pas("constituer_dossier", lots="XYZ-INCONNU", secteur="textile"),
            pas("terminer", rapport="Aucun dossier constitué.")])
    m = _lancer(client)
    recherche = json.loads(_etapes(m, "rechercher_lots", "observation")[0]["contenu"])
    assert recherche["criteres_appliques"]["budget_max"] == 400000  # budget du visiteur, pas celui du modèle
    assert any("non cité" in x for x in recherche["arguments_ecartes"])
    obs = [json.loads(e["contenu"]) for e in _etapes(m, "constituer_dossier", "observation")]
    assert "réservé" in obs[0]["erreur"] and "aucun lot" in obs[1]["erreur"]
    assert m["actions"] == [] and m["statut"] == "terminee"


def test_message_final_avec_chiffre_invente_remplace(client, modele):
    modele([plan(), pas("rechercher_lots", lieu="Monastir", secteur="textile"),
            pas("terminer", rapport="Le lot coûte 123 456 DT et vous fera économiser 30 %.")])
    m = _lancer(client)
    assert "123" not in m["rapport"] and "30" not in m["rapport"]
    assert "Aucune action" in m["rapport"]


def test_une_mission_a_la_fois_et_modele_indisponible(client, db, modele):
    modele([], available=False)
    r = client.post("/api/dalila/missions", json={"objectif": OBJECTIF, "session_id": SESSION})
    assert r.status_code == 503
    assert client.get("/api/dalila/missions/statut").json()["disponible"] is False

    modele(SCENARIO)
    en_file = md.creer(db, objectif=OBJECTIF, session_id=SESSION)  # mission encore en file pour cette session
    r = client.post("/api/dalila/missions", json={"objectif": OBJECTIF, "session_id": SESSION})
    assert r.status_code == 409
    for i in range(2):  # plafond global : le modèle local traite une requête à la fois
        md.creer(db, objectif=OBJECTIF, session_id=f"autre-session-{i:04d}")
    r = client.post("/api/dalila/missions", json={"objectif": OBJECTIF, "session_id": "encore-une-session"})
    assert r.status_code == 429
    assert en_file.statut == "en_file"


# ------------------------------------------------------------------------------------------- chat
def test_projet_confie_dans_le_chat_devient_une_mission(client, modele):
    modele(SCENARIO)
    r = client.post("/carte/chatbot", json={"message": OBJECTIF, "history": [], "lang": None,
                                            "contexte": {"session_id": "session-chat-0001"}})
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["action"] == "mission" and out["mission"]["id"]
    m = client.get(f"/api/dalila/missions/{out['mission']['id']}", params={"session_id": "session-chat-0001"}).json()
    assert m["statut"] == "en_attente_validation"

    # Une simple question reste une réponse du chatbot ; sans modèle, « prépare mon dossier » aussi
    q = client.post("/carte/chatbot", json={"message": "Quels lots à Sousse ?", "history": [], "lang": None,
                                            "contexte": {"session_id": "session-chat-0002"}}).json()
    assert q["action"] != "mission" and q.get("mission") is None
    modele([], available=False)
    q = client.post("/carte/chatbot", json={"message": OBJECTIF, "history": [], "lang": None,
                                            "contexte": {"session_id": "session-chat-0003"}}).json()
    assert q["action"] != "mission"


def test_detection_d_un_projet_confie():
    for t in ("Trouve-moi un terrain et prépare mon dossier", "occupe-toi de mon projet",
              "Please prepare my file for a plot in Sfax", "جهز لي ملف المشروع", "تكفل بمشروعي"):
        assert md.est_une_mission(t), t
    for t in ("Quels lots à Sousse ?", "Quel est le prix du m² à Monastir ?", "ما هي المقاسم في سوسة"):
        assert not md.est_une_mission(t), t


def test_aucun_lot_exact_les_plus_proches_sont_proposes_avec_l_ecart(client, modele):
    modele([plan(), pas("rechercher_lots", lieu="Sousse, Monastir", secteur="textile"),
            pas("constituer_dossier", lots="aucun", secteur="textile"),
            pas("constituer_dossier", lots="sou-a-l03 (1 500 m²) et MON-A-L02", secteur="textile"),
            pas("terminer", rapport="Dossier constitué.")])
    m = _lancer(client)
    recherche = json.loads(_etapes(m, "rechercher_lots", "observation")[0]["contenu"])
    assert not any(lot["surface_conforme"] for lot in recherche["lots"])  # rien entre 1 600 et 3 000 m²
    assert "propose-les" in recherche["conseil"]
    refus, cree = [json.loads(e["contenu"]) for e in _etapes(m, "constituer_dossier", "observation")
                   ] + [json.loads(e["contenu"]) for e in _etapes(m, "constituer_dossier", "action")]
    assert refus["references_trouvees"] and "SOU-A-L03" in refus["references_trouvees"]
    assert sorted(cree["lots"]) == ["MON-A-L02", "SOU-A-L03"]  # références relues dans un texte libre
    dossier = next(a for a in m["actions"] if a["type"] == "dossier")["contenu"]
    assert dossier.count("surface différente de celle demandée") == 2


def test_dalila_se_souvient_du_visiteur_et_seulement_de_lui(client, modele):
    modele(SCENARIO)
    m = _lancer(client, session="session-memoire-01")
    demande = next(d for d in client.get("/api/dalila/agent/demandes", headers=AGENT_AFI).json()
                   if d["mission_id"] == m["id"])
    modele([pas("terminer", rapport="Rendez-vous confirmé.")])
    client.post(f"/api/dalila/agent/demandes/{demande['id']}/reponse", headers=AGENT_AFI,
                json={"decision": "approuver", "commentaire": "Mardi matin au siège."})

    # Le même visiteur revient : Dalila se souvient du rendez-vous accordé
    modele([plan("Reprendre le projet"), pas("terminer", rapport="Votre rendez-vous de mardi est confirmé.")])
    retour = _lancer(client, objectif="Prépare aussi mon dossier pour un entrepôt à Sousse.",
                     session="session-memoire-01")
    souvenir = retour["etapes"][0]
    assert souvenir["type"] == "memoire" and "Mardi matin au siège." in souvenir["contenu"]
    assert "session-memoire-01" not in json.dumps(retour)  # vue visiteur : jamais l'identifiant de session

    # Un autre visiteur ne voit rien de ce qui précède
    modele([plan(), pas("terminer", rapport="Dossier en cours.")])
    autre = _lancer(client, session="session-memoire-02")
    assert all(e["type"] != "memoire" for e in autre["etapes"])
