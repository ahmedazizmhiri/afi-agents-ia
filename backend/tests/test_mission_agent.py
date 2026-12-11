"""Agent autonome des marchés : missions planifiées, actions, décisions humaines, reprise, veille.

Le modèle est simulé (étapes JSON scriptées) : ces tests vérifient le moteur de mission et ses garanties,
pas la qualité d'un modèle réel (mesures avec le vrai modèle : docs/architecture.md).
"""
from __future__ import annotations

import dataclasses
import json

import pytest
from sqlalchemy import delete, select

from app.core import mission
from app.core.llm import ChatTurn, LLMProvider
from app.core.mission import AgentAction, AgentMemoire, AgentMission
from app.marches import mission_agent as ma
from app.marches.models import ProjetDocument

from conftest import auth

OBJECTIF = "Traite le retard du marché AO-2026-01."


class Scripte(LLMProvider):
    """Modèle simulé : renvoie les étapes JSON dans l'ordre ; à court d'étapes, termine."""

    name = "fake"
    model = "modele-test"
    supports_tools = True

    def __init__(self, etapes, available=True):
        self.etapes = list(etapes)
        self.appels: list[dict] = []
        self._available = available

    def available(self) -> bool:
        return self._available

    def chat(self, messages, tools=None, *, max_tokens=700, json_schema=None, timeout=None):
        self.appels.append({"messages": [dict(m) for m in messages], "schema": json_schema})
        demande_plan = "analyse" in ((json_schema or {}).get("properties") or {})
        if demande_plan and (not self.etapes or (isinstance(self.etapes[0], dict) and "plan" not in self.etapes[0])):
            # Révision automatique à la reprise : sans plan scripté, plan vide (le moteur garde l'ancien)
            return ChatTurn(content=json.dumps({"analyse": "", "plan": []}), tool_calls=[])
        if not self.etapes:
            return ChatTurn(content=json.dumps(pas("terminer", rapport="")), tool_calls=[])
        e = self.etapes.pop(0)
        return ChatTurn(content=e if isinstance(e, str) else json.dumps(e, ensure_ascii=False), tool_calls=[])


def plan(*etapes, analyse="Traiter le retard signalé."):
    return {"analyse": analyse, "plan": list(etapes) or ["Observer", "Agir"]}


def pas(outil, pensee="Étape suivante du plan.", **parametres):
    return {"pensee": pensee, "prochaine_action": {"outil": outil, "parametres": parametres}}


@pytest.fixture()
def modele(monkeypatch):
    """Installe un modèle scripté et l'exécution synchrone des missions."""
    monkeypatch.setattr(mission, "ASYNCHRONE", False)
    holder: dict = {}

    def installer(etapes, available=True):
        holder["p"] = Scripte(etapes, available)
        monkeypatch.setattr(mission, "get_provider", lambda: holder["p"])
        return holder["p"]

    return installer


@pytest.fixture(autouse=True, scope="module")
def _nettoyage(client):
    """Les projets et actions créés par l'agent ne doivent pas influencer les autres fichiers de tests."""
    yield
    from app.core import db as core_db

    with core_db.session() as s:
        s.execute(delete(AgentAction))
        s.execute(delete(ProjetDocument).where(ProjetDocument.cree_par.like("agent:%")))
        s.commit()


@pytest.fixture(autouse=True)
def _sans_memoire(client):  # noqa: ARG001
    """Chaque test part d'une mémoire vide (les tests de mémoire la remplissent eux-mêmes)."""
    from app.core import db as core_db

    with core_db.session() as s:
        s.execute(delete(AgentMemoire))
        s.commit()
    yield


def _vider_actions():
    from app.core import db as core_db

    with core_db.session() as s:
        s.execute(delete(AgentAction))
        s.commit()


def _lancer(client, token="demo-chef-projet", objectif=OBJECTIF, assistant="suivi"):
    r = client.post("/api/marches/agent/missions", headers=auth(token),
                    json={"objectif": objectif, "assistant": assistant})
    assert r.status_code == 201, r.text
    return r.json()


SCENARIO_RETARD = [
    plan("Lire l'état du marché", "Calculer les pénalités", "Créer une tâche", "Préparer la mise en demeure",
         "Demander la décision d'appliquer les pénalités"),
    pas("etat_marche", "Je lis l'état du marché.", reference="AO-2026-01"),
    pas("calculer_penalites", "Le marché est en retard : je calcule les pénalités.", reference="AO-2026-01"),
    pas("creer_tache", "Je confie le constat à la direction technique.", reference="AO-2026-01",
        titre="Constater le retard et suivre l'achèvement", responsable="direction_technique", echeance_jours=3,
        priorite="haute"),
    pas("rediger_courrier", "Je prépare la mise en demeure.", reference="AO-2026-01", modele="mise_en_demeure"),
    pas("demander_decision", "L'application des pénalités relève de la DG.", reference="AO-2026-01",
        decision="appliquer_penalites", justification="Retard constaté par le moteur ; pénalités calculées."),
    pas("terminer", rapport="Tâche créée, mise en demeure préparée, décision sur les pénalités en attente."),
]


# ------------------------------------------------------------------------------------------- cycle complet
def test_mission_planifie_observe_agit_et_attend_la_decision_humaine(client, modele):
    _vider_actions()
    fake = modele(list(SCENARIO_RETARD))
    d = _lancer(client)
    assert d["statut"] == "en_attente_validation"
    assert d["plan"][0] == "Lire l'état du marché" and d["modele"] == "fake:modele-test"
    types = [e["type"] for e in d["etapes"]]
    assert types[0] == "plan" and "observation" in types and types.count("action") == 3 and types[-1] == "rapport"
    actions = {a["type"]: a for a in d["actions"]}
    assert set(actions) == {"tache", "courrier", "decision"}
    assert actions["tache"]["destinataire"] == "direction_technique" and actions["tache"]["statut"] == "a_faire"
    # Le courrier est rempli par le moteur (retard, échéance), reste un projet, jamais signé ni envoyé
    courrier = actions["courrier"]
    assert courrier["statut"] == "projet" and "jour(s)" in courrier["contenu"]
    assert "l'agent ne signe ni n'envoie" in courrier["contenu"]
    assert client.get("/api/marches/projets", headers=auth("demo-dg")).json()[0]["id"] == courrier["projet_id"]
    # La décision est une demande, en attente de l'organe habilité, avec les faits calculés
    dec = actions["decision"]
    assert dec["statut"] == "en_attente" and dec["destinataire"] == "direction_generale"
    assert "DT" in dec["donnees"]["montant"] and dec["donnees"]["base_calcul"]
    # Chaque étape est contrainte par un schéma : pensée d'abord, puis l'outil
    schema = fake.appels[1]["schema"]
    assert list(schema["properties"]) == ["pensee", "prochaine_action"]
    assert {v["properties"]["outil"]["const"] for v in schema["properties"]["prochaine_action"]["anyOf"]} >= {
        "etat_marche", "creer_tache", "rediger_courrier", "demander_decision", "terminer"}
    # Journal d'audit : lancement et chaque action, au nom de l'utilisateur « via l'agent »
    journal = client.get("/api/audit", headers=auth("demo-dg"), params={"module": "marches", "limit": 30}).json()
    faites = {x["action"] for x in journal if x["actor"] == "agent:u-dt"}
    assert {"agent.tache", "agent.courrier", "agent.decision"} <= faites


def test_decision_humaine_approuvee_reprend_la_mission(client, modele):
    _vider_actions()
    modele(list(SCENARIO_RETARD))
    d = _lancer(client)
    dec = next(a for a in d["actions"] if a["type"] == "decision")
    # Seul l'organe habilité tranche : ni le chef de projet, ni une commission
    assert client.post(f"/api/marches/agent/actions/{dec['id']}/decision", headers=auth("demo-chef-projet"),
                       json={"decision": "approuver"}).status_code == 403
    assert client.post(f"/api/marches/agent/actions/{dec['id']}/decision", headers=auth("demo-commission-eval"),
                       json={"decision": "approuver"}).status_code in (403, 404)
    modele([
        pas("rediger_courrier", "Décision approuvée : je prépare la notification.", reference="AO-2026-01",
            modele="notification_penalites"),
        pas("creer_tache", "La direction financière retient les pénalités.", reference="AO-2026-01",
            titre="Retenir les pénalités sur le prochain décompte", responsable="direction_financiere",
            echeance_jours=5, priorite="haute"),
        pas("terminer", rapport="Notification préparée et retenue confiée à la direction financière."),
    ])
    r = client.post(f"/api/marches/agent/actions/{dec['id']}/decision", headers=auth("demo-dg"),
                    json={"decision": "approuver", "commentaire": "Accord selon la note AFI."})
    assert r.status_code == 200 and r.json()["statut"] == "approuvee" and r.json()["mission_reprise"] == d["id"]
    m = client.get(f"/api/marches/agent/missions/{d['id']}", headers=auth("demo-chef-projet")).json()
    assert m["statut"] == "terminee"
    reprise = [e for e in m["etapes"] if e["type"] == "decision_humaine"]
    assert reprise and "APPROUVÉE" in reprise[0]["contenu"] and "Accord selon la note AFI." in reprise[0]["contenu"]
    notif = next(a for a in m["actions"] if a["sous_type"] == "notification_penalites")
    assert f"Décision n° {dec['id']} approuvée" in notif["contenu"]
    assert any(a["destinataire"] == "direction_financiere" for a in m["actions"] if a["type"] == "tache")
    # Une décision ne se tranche qu'une fois
    assert client.post(f"/api/marches/agent/actions/{dec['id']}/decision", headers=auth("demo-dg"),
                       json={"decision": "rejeter"}).status_code == 409


def test_decision_rejetee_la_mission_n_execute_pas_la_suite(client, modele):
    _vider_actions()
    modele([plan("Demander la décision"),
            pas("demander_decision", reference="AO-2026-01", decision="resilier", justification="Retard persistant."),
            pas("terminer", rapport="Décision demandée.")])
    d = _lancer(client)
    dec = d["actions"][0]
    fake = modele([pas("terminer", rapport="Décision rejetée : aucune suite donnée.")])
    client.post(f"/api/marches/agent/actions/{dec['id']}/decision", headers=auth("demo-dg"),
                json={"decision": "rejeter", "commentaire": "Pas à ce stade."})
    assert "REJETÉE" in fake.appels[0]["messages"][-2]["content"]  # [-1] : consigne de révision du plan
    assert "N'exécute pas" in fake.appels[0]["messages"][-2]["content"]  # [-1] : consigne de révision du plan
    m = client.get(f"/api/marches/agent/missions/{d['id']}", headers=auth("demo-chef-projet")).json()
    assert m["statut"] == "terminee" and [a["statut"] for a in m["actions"]] == ["rejetee"]


# -------------------------------------------------------------------------------------------- garde-fous
def test_nombre_invente_dans_une_action_est_refuse_puis_corrige(client, modele):
    _vider_actions()
    modele([plan("Créer une tâche"),
            pas("creer_tache", reference="AO-2026-01", titre="Retenir 99 999 DT sur le décompte",
                responsable="direction_financiere", echeance_jours=5, priorite="haute"),
            pas("creer_tache", "Je reprends sans chiffre inventé.", reference="AO-2026-01",
                titre="Retenir les pénalités sur le décompte", responsable="direction_financiere", echeance_jours=5,
                priorite="haute"),
            pas("terminer", rapport="Tâche créée.")])
    d = _lancer(client)
    refus = next(e for e in d["etapes"] if e["type"] == "observation" and e["outil"] == "creer_tache")
    assert not refus["ok"] and "nombre non vérifié" in refus["contenu"] and "99999" in refus["contenu"]
    assert [a["titre"] for a in d["actions"]] == ["Retenir les pénalités sur le décompte"]


def test_pensee_et_plan_sans_chiffre_invente(client, modele):
    _vider_actions()
    modele([plan("Vérifier les 35 jours de retard", analyse="Le marché AO-2026-01 a 35 jours de retard."),
            pas("etat_marche", "Le retard est de 35 jours.", reference="AO-2026-01"),
            pas("terminer", rapport="Retard de 35 jours constaté.")])
    d = _lancer(client)
    assert "35" not in d["analyse"] and "[?]" in d["analyse"] and "AO-2026-01" in d["analyse"]
    assert d["plan"] == ["Vérifier les [?] jours de retard"]
    pensee = next(e for e in d["etapes"] if e["type"] == "pensee")
    assert pensee["contenu"] == "Le retard est de [?] jours."
    # Rapport avec un nombre absent des observations : remplacé par le bilan déterministe
    assert "35" not in d["rapport"] and "Aucune action créée" in d["rapport"]


def test_doublons_ni_reexecutes_ni_recrees(client, modele):
    _vider_actions()
    tache = dict(reference="AO-2026-01", titre="Constater le retard", responsable="direction_technique",
                 echeance_jours=3, priorite="haute")
    modele([plan("Créer une tâche"), pas("creer_tache", **tache), pas("creer_tache", **tache),
            pas("terminer", rapport="Tâche créée.")])
    d = _lancer(client)
    obs = [e for e in d["etapes"] if e["outil"] == "creer_tache" and e["type"] in ("action", "observation")]
    assert obs[0]["type"] == "action" and '"deja_fait":true' in obs[1]["contenu"]
    # Une seconde mission ne recrée pas une tâche déjà ouverte pour le même service et le même marché
    modele([plan("Créer une tâche"), pas("creer_tache", **{**tache, "titre": "Autre formulation du constat"}),
            pas("terminer", rapport="Rien de nouveau.")])
    d2 = _lancer(client)
    assert d2["actions"] == [] and any("deja_existant" in e["contenu"] for e in d2["etapes"])


def test_marche_hors_perimetre_et_outil_en_erreur_rendus_au_modele(client, modele):
    _vider_actions()
    fake = modele([plan("Lire"), pas("etat_marche", reference="AO-2026-02"),
                   pas("rediger_courrier", reference="AO-2026-04", modele="mise_en_demeure"),
                   pas("terminer", rapport="Rien à faire.")])
    d = _lancer(client)  # chef de projet DT : AO-2026-02 (DAF) hors de son périmètre
    erreurs = [e for e in d["etapes"] if e["type"] == "observation" and not e["ok"]]
    assert "introuvable dans le périmètre" in erreurs[0]["contenu"] and "AO-2026-02" not in erreurs[0]["contenu"].split(
        "references_disponibles")[1]
    assert "aucun retard" in erreurs[1]["contenu"]  # le moteur refuse une mise en demeure sans retard
    assert any("Observation (etat_marche)" in m["content"] for m in fake.appels[-1]["messages"])
    assert d["actions"] == []


def test_budget_d_etapes_epuise_conclusion_deterministe(client, modele, monkeypatch):
    _vider_actions()
    origine = mission.FABRIQUES["marches"]
    monkeypatch.setitem(mission.FABRIQUES, "marches",
                        lambda db, m: dataclasses.replace(origine(db, m), max_etapes=2))
    modele([plan("Lire"), pas("situation_portefeuille"), pas("etat_marche", reference="AO-2026-01"),
            pas("etat_marche", reference="AO-2026-04")])
    d = _lancer(client)
    assert d["statut"] == "terminee" and d["etapes_utilisees"] == 2
    assert "budget d'étapes ou de temps atteint" in d["rapport"]


def test_plan_illisible_et_modele_indisponible(client, modele):
    modele(["pas du JSON", "toujours pas"])
    d = _lancer(client)
    assert d["statut"] == "echec" and d["etapes"][0]["type"] == "erreur"
    modele([], available=False)
    r = client.post("/api/marches/agent/missions", headers=auth("demo-chef-projet"), json={"objectif": OBJECTIF})
    assert r.status_code == 503


def test_arret_et_missions_orphelines(client, db, modele):
    modele([plan("Lire"), pas("situation_portefeuille"), pas("terminer", rapport="Fin.")])
    user = ma.utilisateur(AgentMission(user_id="u-dt", user_role="direction_technique",
                                       user_json='{"id":"u-dt","name":"Chef","role":"direction_technique",'
                                                 '"directions":["DT"],"confidentialite":1}'))
    m = ma.creer_mission(db, user, objectif=OBJECTIF)
    m.arret_demande = True
    db.commit()
    mission.executer(db, m.id)
    db.refresh(m)
    assert m.statut == "arretee"
    m2 = ma.creer_mission(db, user, objectif=OBJECTIF)
    m2.statut = "en_cours"
    db.commit()
    assert mission.interrompre_orphelines(db) >= 1
    db.refresh(m2)
    assert m2.statut == "interrompue"


# -------------------------------------------------------------------------------------- droits d'accès
def test_rbac_des_missions(client, modele):
    modele([plan("Lire"), pas("terminer", rapport="Fin.")])
    # Une commission ne confie pas de mission ; le chef de projet n'a pas la vue DG
    assert client.post("/api/marches/agent/missions", headers=auth("demo-commission-eval"),
                       json={"objectif": OBJECTIF}).status_code == 403
    assert client.post("/api/marches/agent/missions", headers=auth("demo-chef-projet"),
                       json={"objectif": OBJECTIF, "assistant": "dg"}).status_code == 403
    d = _lancer(client)
    # La mission d'un autre utilisateur n'est visible que par son auteur et la DG
    assert client.get(f"/api/marches/agent/missions/{d['id']}", headers=auth("demo-acheteur")).status_code == 404
    assert client.get(f"/api/marches/agent/missions/{d['id']}", headers=auth("demo-dg")).status_code == 200
    assert all(m["user_id"] == "u-acheteur" for m in
               client.get("/api/marches/agent/missions", headers=auth("demo-acheteur")).json())


def test_tache_cloturee_par_le_service_destinataire(client, modele):
    _vider_actions()
    modele([plan("Tâche"), pas("creer_tache", reference="AO-2026-01", titre="Retenir les pénalités sur le décompte",
                               responsable="direction_financiere", echeance_jours=5, priorite="normale"),
            pas("alerter", reference="AO-2026-01", destinataire="direction_financiere", niveau="important",
                message="Pénalités à retenir sur le décompte."),
            pas("terminer", rapport="Fait.")])
    d = _lancer(client)
    tache = next(a for a in d["actions"] if a["type"] == "tache")
    alerte = next(a for a in d["actions"] if a["type"] == "alerte")
    pour_moi = client.get("/api/marches/agent/actions", headers=auth("demo-finances"), params={"pour_moi": True}).json()
    assert {tache["id"], alerte["id"]} <= {a["id"] for a in pour_moi}
    assert client.post(f"/api/marches/agent/actions/{tache['id']}/statut", headers=auth("demo-acheteur"),
                       json={"statut": "faite"}).status_code == 404  # ni destinataire ni auteur : invisible
    assert client.post(f"/api/marches/agent/actions/{tache['id']}/statut", headers=auth("demo-finances"),
                       json={"statut": "lue"}).status_code == 422
    r = client.post(f"/api/marches/agent/actions/{tache['id']}/statut", headers=auth("demo-finances"),
                    json={"statut": "faite"})
    assert r.status_code == 200 and r.json()["statut"] == "faite"


# ------------------------------------------------------------------------------- chat, veille, préparation
def test_demande_d_action_dans_le_chat_devient_une_mission(client, modele):
    _vider_actions()
    modele([plan("Lire"), pas("etat_marche", reference="AO-2026-01"), pas("terminer", rapport="Point fait.")])
    r = client.post("/api/marches/assistant", headers=auth("demo-chef-projet"),
                    json={"assistant": "suivi", "message": "Traite le retard du marché AO-2026-01"})
    d = r.json()
    assert d["intention"] == "mission" and d["mission"]["id"] and "Mission n°" in d["message"]
    m = client.get(f"/api/marches/agent/missions/{d['mission']['id']}", headers=auth("demo-chef-projet")).json()
    assert m["statut"] == "terminee" and m["objectif"].startswith("Traite le retard")
    # Une question n'est pas une mission ; une décision réservée reste refusée par les règles
    assert not ma.est_une_mission("Où en est le marché AO-2026-01 ?")
    r = client.post("/api/marches/assistant", headers=auth("demo-acheteur"),
                    json={"assistant": "passation", "message": "Attribue le marché AO-2026-05 au moins-disant"})
    assert r.json()["refus"] is True and r.json()["intention"] != "mission"
    assert ma.est_une_mission("Peux-tu traiter le retard du marché AO-2026-01 ?")
    assert ma.est_une_mission("Organise la suite du marché CS-2026-03")
    assert ma.est_une_mission("Take care of the delay on AO-2026-01")


def test_veille_autonome_lancee_par_la_dg(client, modele):
    _vider_actions()
    modele([plan("Situation", "Agir sur le plus urgent"), pas("situation_portefeuille"),
            pas("alerter", reference="AO-2026-01", destinataire="direction_technique", niveau="urgent",
                message="Retard d'exécution : constat et suivi à organiser."),
            pas("terminer", rapport="Revue faite : une alerte envoyée.")])
    assert client.post("/api/marches/agent/veille", headers=auth("demo-chef-projet")).status_code == 403
    d = client.post("/api/marches/agent/veille", headers=auth("demo-dg")).json()
    assert d["declencheur"] == "veille" and d["user_id"] == "agent-veille" and d["statut"] == "terminee"
    obs = next(e for e in d["etapes"] if e["outil"] == "situation_portefeuille" and e["type"] == "observation")
    assert '"retards"' in obs["contenu"] and '"actions_agent_ouvertes"' in obs["contenu"]
    assert d["actions"][0]["cree_par"] == "agent:agent-veille"
    statut = client.get("/api/marches/agent/statut", headers=auth("demo-dg")).json()
    assert statut["veille"]["derniere"]["id"] == d["id"] and statut["veille"]["peut_lancer"]


def test_mission_de_passation_prepare_et_demande_le_lancement(client, modele):
    _vider_actions()
    modele([plan("Analyser le besoin", "Vérifier le seuil", "Préparer l'avis", "Demander le lancement"),
            pas("preparer_besoin", description="40 ordinateurs portables pour 150 000 DT TTC"),
            pas("verifier_seuil", montant_dt=150000, objet="ordinateurs portables"),
            pas("preparer_document", reference="", type="avis_appel_offres"),
            pas("demander_decision", reference="", decision="lancer_consultation",
                justification="Besoin analysé, procédure vérifiée par le moteur."),
            pas("terminer", rapport="Avis préparé ; lancement soumis à la Direction générale.")])
    d = _lancer(client, token="demo-acheteur", assistant="passation",
                objectif="Prépare la consultation pour 40 ordinateurs portables, environ 150 000 DT TTC.")
    assert d["statut"] == "en_attente_validation"
    obs = {e["outil"]: e["contenu"] for e in d["etapes"] if e["type"] == "observation"}
    assert "procédure" in obs["verifier_seuil"].lower()
    assert [a["type"] for a in d["actions"]] == ["document", "decision"]
    assert d["actions"][1]["sous_type"] == "lancer_consultation"


def test_nombres_non_verifies_tolere_les_arrondis():
    corpus = ['{"montant":"28 739,496 DT","retard_jours":15}']
    assert mission.nombres_non_verifies("pénalités de 28 739,50 DT pour 15 jours", corpus) == []
    assert mission.nombres_non_verifies("pénalités de 28 740 DT", corpus) == []
    assert mission.nombres_non_verifies("retard de 16 jours", corpus) == [16.0]
    assert mission.masquer_non_verifies("16 jours, pas 15", corpus) == ("[?] jours, pas 15", 1)


def test_tables_et_mission_dict(db):
    assert db.execute(select(AgentMission)).first() is not None


def test_texte_citant_un_autre_marche_refuse_et_plan_renumerote(client, modele):
    _vider_actions()
    modele([plan("1. Lire la situation", "2) Créer la tâche"),
            pas("creer_tache", reference="AO-2026-04", titre="Relancer le constat du décompte AO-2026-01",
                responsable="direction_technique", echeance_jours=3, priorite="haute"),
            pas("terminer", rapport="Rien de créé.")])
    d = _lancer(client)
    assert d["plan"] == ["Lire la situation", "Créer la tâche"]
    refus = next(e for e in d["etapes"] if e["outil"] == "creer_tache" and e["type"] == "observation")
    assert "cite AO-2026-01 mais l'action porte sur AO-2026-04" in refus["contenu"] and d["actions"] == []


def test_courrier_existant_mis_a_jour_apres_la_decision(client, modele):
    _vider_actions()
    modele([plan("Préparer la notification", "Demander la décision"),
            pas("rediger_courrier", reference="AO-2026-01", modele="notification_penalites"),
            pas("demander_decision", reference="AO-2026-01", decision="appliquer_penalites",
                justification="Pénalités calculées par le moteur."),
            pas("terminer", rapport="En attente de la décision.")])
    d = _lancer(client)
    courrier = next(a for a in d["actions"] if a["type"] == "courrier")
    dec = next(a for a in d["actions"] if a["type"] == "decision")
    assert "[Décision de l'organe habilité à joindre" in courrier["contenu"]
    modele([pas("rediger_courrier", "Décision approuvée : je mets la notification à jour.", reference="AO-2026-01",
                modele="notification_penalites"),
            pas("terminer", rapport="Notification visée.")])
    client.post(f"/api/marches/agent/actions/{dec['id']}/decision", headers=auth("demo-dg"),
                json={"decision": "approuver"})
    m = client.get(f"/api/marches/agent/missions/{d['id']}", headers=auth("demo-chef-projet")).json()
    maj = [e for e in m["etapes"] if e["outil"] == "rediger_courrier" and e["type"] == "action"][-1]
    assert "mis_a_jour" in maj["contenu"]
    courriers = [a for a in m["actions"] if a["type"] == "courrier"]
    assert len(courriers) == 1 and f"Décision n° {dec['id']} approuvée" in courriers[0]["contenu"]
    projet = next(p for p in client.get("/api/marches/projets", headers=auth("demo-dg")).json()
                  if p["id"] == courriers[0]["projet_id"])
    assert f"Décision n° {dec['id']} approuvée" in projet["contenu"]


def test_identifiants_jamais_masques():
    assert mission.masquer_non_verifies("Vérifier AO-2026-01 et CS-2027-10 : 35 jours", ["rien"]) == (
        "Vérifier AO-2026-01 et CS-2027-10 : [?] jours", 1)


# --------------------------------------------------------------------------------- révision du plan, mémoire
def test_le_modele_revise_son_plan_sans_chiffre_invente_et_dans_la_limite(client, modele):
    _vider_actions()
    fake = modele([plan("Lire l'état du marché", "Créer une tâche"),
            pas("etat_marche", reference="AO-2026-01"),
            pas("reviser_plan", "L'état contredit le plan.", raison="Le retard est plus long que prévu",
                plan=["Calculer les pénalités", "Préparer 987 courriers"]),
            pas("reviser_plan", raison="Deuxième ajustement", plan=["Calculer les pénalités", "Demander la décision"]),
            pas("reviser_plan", raison="Encore un", plan=["Tout reprendre"]),
            pas("terminer", rapport="Plan revu deux fois.")])
    d = _lancer(client)
    revisions = [e for e in d["etapes"] if e["type"] == "revision"]
    assert len(revisions) == 2  # au plus MAX_REVISIONS
    assert revisions[0]["parametres"]["ancien"] == ["Lire l'état du marché", "Créer une tâche"]
    assert revisions[0]["parametres"]["plan"] == ["Calculer les pénalités", "Préparer [?] courriers"]
    assert d["plan"] == ["Calculer les pénalités", "Demander la décision"]
    refus = [e for e in d["etapes"] if e["outil"] == "reviser_plan" and e["type"] == "observation"]
    assert refus and "nombre de révisions atteint" in refus[-1]["contenu"]
    # L'outil est proposé au modèle dans chaque étape, sans que le module ait à le déclarer
    variantes = fake.appels[1]["schema"]["properties"]["prochaine_action"]["anyOf"]
    assert "reviser_plan" in {v["properties"]["outil"]["const"] for v in variantes}


def test_le_plan_est_revise_a_la_reprise_apres_la_decision(client, modele):
    _vider_actions()
    modele([plan("Demander la décision", "Notifier le titulaire"),
            pas("demander_decision", reference="AO-2026-01", decision="resilier", justification="Retard persistant."),
            pas("terminer", rapport="Décision demandée.")])
    d = _lancer(client)
    modele([plan("Informer la direction technique", "Clore sans suite"),
            pas("terminer", rapport="Décision rejetée : dossier clos sans suite.")])
    client.post(f"/api/marches/agent/actions/{d['actions'][0]['id']}/decision", headers=auth("demo-dg"),
                json={"decision": "rejeter"})
    m = client.get(f"/api/marches/agent/missions/{d['id']}", headers=auth("demo-chef-projet")).json()
    revision = next(e for e in m["etapes"] if e["type"] == "revision")
    assert revision["contenu"] == "Réponse reçue : rejetée"
    assert revision["parametres"]["ancien"] == ["Demander la décision", "Notifier le titulaire"]
    assert m["plan"] == ["Informer la direction technique", "Clore sans suite"] and m["statut"] == "terminee"


def test_memoire_des_decisions_et_des_missions_sur_le_meme_marche(client, modele):
    _vider_actions()
    modele([plan("Demander la décision"),
            pas("demander_decision", reference="AO-2026-01", decision="resilier", justification="Retard persistant."),
            pas("terminer", rapport="Décision demandée.")])
    d = _lancer(client)
    modele([pas("terminer", rapport="Décision rejetée : aucune suite.")])
    client.post(f"/api/marches/agent/actions/{d['actions'][0]['id']}/decision", headers=auth("demo-dg"),
                json={"decision": "rejeter", "commentaire": "Pas à ce stade."})

    # Nouvelle mission sur le même marché : l'agent se souvient de la décision et de la mission
    fake = modele([plan("Relire la décision précédente"), pas("terminer", rapport="Déjà tranché : rien à refaire.")])
    d2 = _lancer(client)
    memoire = d2["etapes"][0]
    assert memoire["type"] == "memoire" and "AO-2026-01" in memoire["parametres"]["cles"]
    assert "rejetée par" in memoire["contenu"] and "Pas à ce stade." in memoire["contenu"]
    assert "terminée" in memoire["contenu"]
    assert "Ce dont tu te souviens" in fake.appels[0]["messages"][1]["content"]
    # Un chiffre tiré de la mémoire n'est pas un chiffre inventé
    date = memoire["contenu"][:10]
    modele([plan("Relire"), pas("terminer", rapport=f"Décision rejetée le {date} : rien à refaire.")])
    d3 = _lancer(client)
    assert d3["rapport"] == f"Décision rejetée le {date} : rien à refaire."
    # Une mission sans action est mémorisée sous le marché cité dans son objectif
    from app.core import db as core_db

    with core_db.session() as s:
        cles = {r.cle for r in s.execute(select(AgentMemoire).where(AgentMemoire.mission_id == d3["id"])).scalars()}
    assert cles == {"AO-2026-01"}

    # Un autre marché ne rappelle rien ; la DG se souvient de tout le portefeuille
    modele([plan("Lire"), pas("terminer", rapport="Rien.")])
    autre = _lancer(client, objectif="Traite le retard du marché AO-2026-04.")
    assert all(e["type"] != "memoire" for e in autre["etapes"])
    modele([plan("Lire"), pas("terminer", rapport="Rien.")])
    dg = _lancer(client, token="demo-dg", objectif="Fais la revue du portefeuille.", assistant="dg")
    assert dg["etapes"][0]["type"] == "memoire" and "Pas à ce stade." in dg["etapes"][0]["contenu"]


def test_table_de_memoire(db):
    mission.memoriser(db, "marches", ["AO-TEST-1", "AO-TEST-1", ""], "Fait A", None)
    mission.memoriser(db, "marches", ["AO-TEST-1"], "Fait A", None)
    mission.memoriser(db, "dalila", ["AO-TEST-1"], "Fait B", None)
    rappel = mission.rappeler(db, "marches", ["AO-TEST-1"])
    assert [r.contenu for r in rappel] == ["Fait A"]  # sans doublon, sans fuite entre modules
    assert mission.rappeler(db, "marches", []) == []
