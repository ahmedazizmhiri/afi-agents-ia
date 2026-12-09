"""Écran de supervision Dalila : habilitations, aperçu des contrôles, sources, statistiques."""
from __future__ import annotations

import uuid

from sqlalchemy import select

from conftest import auth
from app.dalila import sources
from app.dalila.models import ChatbotSource

AGENT = auth("demo-agent-afi")


def test_page_et_identite(client):
    assert client.get("/supervision/").status_code == 200
    me = client.get("/api/me", headers=AGENT).json()
    assert me["role"] == "agent_afi"
    assert {"dalila.learning.review", "dalila.sources.manage", "audit.read"} <= set(me["permissions"])
    assert client.get("/api/me").json()["role"] == "visiteur"


def test_supervision_refusee_aux_autres_roles(client):
    for path in ("/api/dalila/statistiques", "/api/dalila/apprentissage/concepts", "/api/dalila/sources/1"):
        assert client.get(path, headers=auth("demo-dg")).status_code == 403, path
        assert client.get(path).status_code == 401, path
    assert client.post("/api/dalila/sources/1/activation", headers=auth("demo-acheteur"),
                       json={"active": True}).status_code == 403


def test_catalogue_des_concepts_lisible(client):
    groups = client.get("/api/dalila/apprentissage/concepts", headers=AGENT).json()
    kinds = {g["kind"]: g for g in groups}
    assert {"secteur", "commodite", "gov", "service", "intent"} == set(kinds)
    textile = next(c for c in kinds["secteur"]["concepts"] if c["code"] == "secteur:textile")
    assert textile["libelle"] == "Textile et habillement"


def test_apercu_des_controles_sans_publication(client):
    client.post("/carte/chatbot", json={"message": "nheb mkhazen kbir", "history": [], "lang": None,
                                        "contexte": {"session_id": uuid.uuid4().hex}})
    cand = next(c for c in client.get("/api/dalila/apprentissage", headers=AGENT, params={"statut": "candidat"}).json()
                if c["terme"] == "mkhazen")
    client.post(f"/api/dalila/apprentissage/{cand['id']}/proposer", headers=AGENT,
                json={"concept": "secteur:logistique", "source_ref": "test"})
    r = client.post(f"/api/dalila/apprentissage/{cand['id']}/controler", headers=AGENT)
    assert r.status_code == 200
    body = r.json()
    assert body["statut"] == "candidat"  # un aperçu ne publie jamais
    assert body["concept_libelle"] == "Secteur d'activité — Logistique et entreposage"
    assert body["controles"]["controles"]["concept_valide"]["ok"]
    assert not body["controles"]["controles"]["conversations_distinctes"]["ok"]


def test_source_detail_activation_et_relecture(client, db, monkeypatch):
    src = db.execute(select(ChatbotSource).where(ChatbotSource.url == "https://www.afi.nat.tn")).scalar_one()
    sid = src.id
    r = client.post(f"/api/dalila/sources/{sid}/activation", headers=AGENT, json={"active": True})
    assert r.json() == {"id": sid, "active": True}

    page = "<html><body><p>L'AFI aménage et commercialise des zones industrielles en Tunisie.</p></body></html>"
    monkeypatch.setattr(sources, "http_fetch", lambda url: ("text/html; charset=utf-8", page.encode()))
    r = client.post(f"/api/dalila/sources/{sid}/rafraichir", headers=AGENT).json()
    assert r["statut"] == "ok" and r["version"] == 1

    detail = client.get(f"/api/dalila/sources/{sid}", headers=AGENT).json()
    assert detail["active"] and detail["version"] == 1
    assert "zones industrielles" in detail["extrait"]
    assert detail["versions"][0]["version"] == 1

    demo = db.execute(select(ChatbotSource).where(ChatbotSource.url.like("demo://%"))).scalar_one()
    assert client.post(f"/api/dalila/sources/{demo.id}/activation", headers=AGENT,
                       json={"active": True}).status_code == 400
    assert client.post(f"/api/dalila/sources/{sid}/activation", headers=AGENT, json={"active": False}).json()["active"] is False

    actions = [e["action"] for e in client.get("/api/audit", headers=AGENT, params={"module": "dalila"}).json()]
    assert {"source.activation", "source.nouvelle_version", "source.desactivation"} <= set(actions)


def test_statistiques_par_langue(client):
    client.post("/carte/chatbot", json={"message": "nheb 9at3a fi sfax", "history": [], "lang": None,
                                        "contexte": {"session_id": uuid.uuid4().hex}})
    s = client.get("/api/dalila/statistiques", headers=AGENT).json()
    assert s["echanges"] > 0 and 0 <= s["taux_compris"] <= 1
    assert "tn_latn" in s["par_langue"]
    assert s["par_langue"]["tn_latn"]["compris"] <= s["par_langue"]["tn_latn"]["total"]
    assert {"actives", "en_echec", "injection"} == set(s["sources"])
