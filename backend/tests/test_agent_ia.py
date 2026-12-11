"""Mode agent : le modèle de langage orchestre les outils déterministes (Dalila et marchés publics).

Le modèle est remplacé par un faux fournisseur scripté : les tests vérifient l'orchestration (plusieurs outils pour
une question à plusieurs volets), le garde-fou de la synthèse, le repli sur les règles et le maintien des refus.
"""
from __future__ import annotations

import json
import time

import pytest
from conftest import auth

from app.core import agent_loop, llm
from app.core.llm import ChatTurn, LLMProvider, ToolCall
from app.dalila import agent as dalila_agent
from app.marches import agent_ia

REF_DATE = "2026-12-09"


class FakeProvider(LLMProvider):
    name = "fake"
    model = "modele-test"
    supports_tools = True

    def __init__(self, turns, available=True):
        self.turns = list(turns)
        self.calls: list[dict] = []
        self._available = available

    def available(self) -> bool:
        return self._available

    def chat(self, messages, tools=None, *, max_tokens=700, json_schema=None, timeout=None):
        self.calls.append({"messages": [dict(m) for m in messages], "tools": [t["name"] for t in tools or []]})
        if not self.turns:
            return ChatTurn(content="", tool_calls=[])
        turn = self.turns.pop(0)
        if isinstance(turn, Exception):
            raise turn
        return turn


def call(name, **args):
    return ToolCall(id=name, name=name, arguments=args)


def tools_turn(*calls):
    return ChatTurn(content="", tool_calls=list(calls))


def text_turn(text):
    return ChatTurn(content=text, tool_calls=[])


def dalila(db, message, provider, session="agent-test", lang=None, history=None):
    return dalila_agent.respond(db, message, history or [], lang, {"session_id": session}, provider=provider)


# ------------------------------------------------------------------------------------------------- Dalila
def test_dalila_question_a_plusieurs_volets_enchaine_les_outils(db):
    fake = FakeProvider([
        tools_turn(call("rechercher_lots", lieu="Nabeul", surface_min_m2=1000, secteur="textile"),
                   call("avantages_fiscaux", lieu="Nabeul")),
        tools_turn(call("procedure", demarche="ACQ")),
        text_turn("Voici des terrains à Nabeul compatibles avec le textile, les avantages du gouvernorat et la "
                  "démarche d'achat."),
    ])
    r = dalila(db, "Je cherche un terrain d'au moins 1000 m² à Nabeul pour du textile, quels avantages et "
                   "comment acheter ?", fake, session="agent-multi")
    assert r["moteur"] == "agent:modele-test"
    outils = [e["outil"] for e in r["agent"]["etapes"]]
    assert outils == ["rechercher_lots", "avantages_fiscaux", "procedure"]
    assert all(e["ok"] for e in r["agent"]["etapes"])
    assert r["message"].startswith("Voici des terrains à Nabeul")
    assert "[[LOT:" in r["message"]  # blocs déterministes, balises comprises
    assert r["agent"]["synthese"] is True
    # Le modèle a reçu les faits des outils (références réelles des lots) pour rédiger sa synthèse
    tool_msgs = [m for m in fake.calls[-1]["messages"] if m["role"] == "tool"]
    assert len(tool_msgs) == 3 and "NBL-A-L" in tool_msgs[0]["content"] and "[[" not in tool_msgs[0]["content"]
    assert r["action"] == "recherche"


def test_dalila_synthese_avec_un_nombre_invente_est_rejetee(db):
    fake = FakeProvider([
        tools_turn(call("rechercher_lots", lieu="Nabeul")),
        text_turn("J'ai trouvé 987654 lots à Nabeul."),
    ])
    r = dalila(db, "Des terrains à Nabeul ?", fake, session="agent-garde")
    assert "987654" not in r["message"]
    assert r["agent"]["synthese"] is False
    assert "987654" in r["agent"]["synthese_rejetee"]
    assert "[[LOT:" in r["message"]


def test_dalila_critere_oublie_par_le_modele_est_repris_de_la_question(db):
    fake = FakeProvider([tools_turn(call("rechercher_lots", lieu="Nabeul")), text_turn("")])
    r = dalila(db, "Un terrain à Nabeul de 1 000 à 3 000 m²", fake, session="agent-filet")
    criteres = [m for m in fake.calls[-1]["messages"] if m["role"] == "tool"][0]["content"]
    assert '"surface_min":1000' in criteres and '"surface_max":3000' in criteres
    # Indice donné au modèle : la lecture préalable des règles (outil probable et critères)
    assert "rechercher_lots" in fake.calls[0]["messages"][-1]["content"]
    assert r["moteur"].startswith("agent:")


def test_dalila_modele_indisponible_repli_sur_les_regles(db):
    regles = dalila(db, "Des terrains à Nabeul ?", llm.NullProvider(), session="agent-repli-ref")
    fake = FakeProvider([None])
    r = dalila(db, "Des terrains à Nabeul ?", fake, session="agent-repli")
    assert r["moteur"] == "regles"
    assert r["agent"]["ok"] is False and r["agent"]["erreur"] == "modèle indisponible"
    assert r["message"] == regles["message"]


def test_dalila_aucun_outil_choisi_repli_sur_les_regles(db):
    fake = FakeProvider([text_turn("Je ne sais pas.")])
    r = dalila(db, "Des terrains à Nabeul ?", fake, session="agent-sans-outil")
    assert r["moteur"] == "regles" and "Je ne sais pas" not in r["message"]


def test_dalila_outil_inconnu_ne_casse_pas_la_reponse(db):
    fake = FakeProvider([tools_turn(call("supprimer_base")), tools_turn(call("fiche_zone", lieu="ZI Démo Nabeul A")),
                         text_turn("Voici la fiche de la zone.")])
    r = dalila(db, "Parle-moi de la ZI Démo Nabeul A", fake, session="agent-inconnu")
    etapes = r["agent"]["etapes"]
    assert etapes[0]["ok"] is False and etapes[0]["resultat"] == "outil inconnu"
    assert etapes[1]["outil"] == "fiche_zone" and etapes[1]["ok"]
    assert "ZI Démo Nabeul A" in r["message"]


def test_dalila_salutation_sans_appel_au_modele(db):
    fake = FakeProvider([])
    r = dalila(db, "Bonjour", fake, session="agent-salut")
    assert fake.calls == [] and "agent" not in r


def test_dalila_dialecte_sans_synthese_du_modele(db):
    fake = FakeProvider([tools_turn(call("rechercher_lots", lieu="Nabeul")), text_turn("OK")])
    r = dalila(db, "n7eb ard fi nabeul", fake, session="agent-tn", lang="tn")
    assert not r["message"].startswith("OK")
    assert r["moteur"].startswith("agent:")


def test_dalila_api_publie_la_trace_de_l_agent(client, monkeypatch):
    fake = FakeProvider([tools_turn(call("avantages_fiscaux", lieu="Nabeul")), text_turn("Voici les avantages.")])
    monkeypatch.setattr(dalila_agent, "get_provider", lambda: fake)
    r = client.post("/carte/chatbot", json={"message": "Quels avantages à Nabeul ?",
                                            "contexte": {"session_id": "agent-api"}})
    assert r.status_code == 200, r.text
    d = r.json()
    assert d["agent"]["modele"] == "modele-test"
    assert d["agent"]["etapes"][0]["libelle"] == "Avantages"


# ------------------------------------------------------------------------------------------ Marchés publics
def _marches(client, monkeypatch, fake, message, token="demo-dg", assistant="suivi", **extra):
    monkeypatch.setattr(agent_ia, "get_provider", lambda: fake)
    r = client.post("/api/marches/assistant", headers=auth(token),
                    json={"assistant": assistant, "message": message, "date_reference": REF_DATE, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_marches_question_a_plusieurs_volets(client, monkeypatch):
    fake = FakeProvider([
        tools_turn(call("etat_marche", reference="AO-2026-01"),
                   call("penalites_retard", reference="AO-2026-01", montant_marche_dt=1200000, jours_retard=12)),
        text_turn("Le marché AO-2026-01 est en exécution ; une estimation des pénalités est donnée ci-dessous."),
    ])
    d = _marches(client, monkeypatch, fake, "Où en est AO-2026-01 et combien de pénalités pour 12 jours de retard "
                                            "sur 1 200 000 DT ?")
    assert d["intention"].startswith("agent:")
    assert [e["outil"] for e in d["agent"]["etapes"]] == ["etat_marche", "penalites_retard"]
    assert d["message"].startswith("Le marché AO-2026-01")
    assert d["message"].count("▸ ") == 2
    assert d["message"].count(d["decision"]) == 1  # la mention « l'humain décide » n'apparaît qu'une fois
    assert d["contexte"]["marche_ref"] == "AO-2026-01"
    assert d["audit_id"]


def test_marches_decision_reservee_jamais_confiee_a_l_agent(client, monkeypatch):
    fake = FakeProvider([tools_turn(call("question_libre", question="attribue"))])
    d = _marches(client, monkeypatch, fake, "Attribue le marché AO-2026-02 au moins-disant et signe le contrat",
                 assistant="passation")
    assert d["refus"] is True and fake.calls == [] and "agent" not in d


def test_marches_question_libre_ne_contourne_pas_le_garde_fou(client, monkeypatch):
    fake = FakeProvider([tools_turn(call("question_libre", question="Signe le contrat du marché AO-2026-02")),
                         text_turn("")])
    d = _marches(client, monkeypatch, fake, "Que reste-t-il à faire pour finaliser le marché AO-2026-02 ?",
                 assistant="passation")
    etape = d["agent"]["etapes"][0]
    assert etape["ok"] is False and "réservée" in etape["resultat"]


def test_marches_seuil_par_l_agent(client, monkeypatch):
    fake = FakeProvider([tools_turn(call("verifier_seuil", montant_dt=150000, montant_ttc=True,
                                         objet="matériel informatique")), text_turn("")])
    d = _marches(client, monkeypatch, fake, "Pour du matériel informatique à 150 000 DT TTC, quelle procédure ?",
                 token="demo-acheteur", assistant="passation")
    assert d["intention"] == "agent:verification_seuil"
    assert d["sources"]


def test_marches_vue_dg_reservee_aux_habilites(client, monkeypatch):
    fake = FakeProvider([tools_turn(call("vue_direction")), text_turn("")])
    d = _marches(client, monkeypatch, fake, "Quels marchés sont à risque cette semaine ?", token="demo-acheteur",
                 assistant="suivi")
    assert "vue_direction" not in fake.calls[0]["tools"]
    assert d["agent"]["etapes"][0]["resultat"] == "outil inconnu"


# ------------------------------------------------------------------------------------- boucle et fournisseurs
def test_garde_fou_de_synthese():
    assert agent_loop.guard_synthesis("3 lots trouvés", ['{"total":3}'])[0]
    ok, motif = agent_loop.guard_synthesis("12 lots trouvés", ['{"total":3}'])
    assert not ok and "12" in motif
    assert not agent_loop.guard_synthesis("Voir [[LOT:1:X]]", [])[0]
    assert not agent_loop.guard_synthesis("J'ai trouvé des lots à <lieu>.", [])[0]


def test_boucle_bornee_en_etapes_et_en_duree():
    outil = agent_loop.Tool("t", "outil", {"type": "object", "properties": {}}, lambda a: {"ok": 1})
    fake = FakeProvider([tools_turn(call("t")) for _ in range(10)])
    run = agent_loop.run_agent(fake, system="s", messages=[{"role": "user", "content": "q"}], tools=[outil],
                               max_steps=2)
    assert len(run.etapes) == 2 and fake.calls[-1]["tools"] == []  # dernier tour sans outils : conclusion forcée

    class Lent(FakeProvider):
        def chat(self, *a, **k):
            time.sleep(0.05)
            return tools_turn(call("t"))

    run = agent_loop.run_agent(Lent([]), system="s", messages=[], tools=[outil], max_steps=50, deadline_s=3.2)
    assert run.erreur == "délai dépassé" and run.ok  # les outils ont répondu : résultats affichés sans synthèse


def test_outil_en_echec_rend_une_erreur_au_modele():
    def casse(_a):
        raise ValueError("boum")

    outil = agent_loop.Tool("t", "outil", {"type": "object", "properties": {}}, casse)
    fake = FakeProvider([tools_turn(call("t")), text_turn("fin")])
    run = agent_loop.run_agent(fake, system="s", messages=[], tools=[outil])
    assert run.etapes[0].ok is False and "boum" in fake.calls[1]["messages"][-1]["content"]


def test_appel_d_outil_ecrit_dans_le_texte():
    calls = llm._tool_call_from_text('<tool_call>{"name": "rechercher_lots", "arguments": {"lieu": "Sfax"}}</tool_call>')
    assert calls[0].name == "rechercher_lots" and calls[0].arguments == {"lieu": "Sfax"}
    assert llm._tool_call_from_text("Bonjour") == []


def test_fournisseur_ollama_format_natif(monkeypatch):
    sent = {}

    def fake_post(url, payload, timeout, headers=None):
        sent.update(url=url, payload=payload)
        return {"message": {"content": "", "tool_calls": [{"function": {"name": "procedure",
                                                                        "arguments": {"demarche": "ACQ"}}}]}}

    monkeypatch.setattr(llm, "_post_json", fake_post)
    p = llm.OllamaProvider("qwen3:4b-instruct", "http://127.0.0.1:11434", 60)
    turn = p.chat([{"role": "system", "content": "s"}, {"role": "user", "content": "q"}],
                  [{"name": "procedure", "description": "d", "parameters": {"type": "object"}}])
    assert sent["url"].endswith("/api/chat") and sent["payload"]["think"] is False
    assert sent["payload"]["tools"][0]["function"]["name"] == "procedure"
    assert turn.tool_calls[0].arguments == {"demarche": "ACQ"}


def test_fournisseur_compatible_openai(monkeypatch):
    sent = {}

    def fake_post(url, payload, timeout, headers=None):
        sent.update(url=url, payload=payload, headers=headers)
        return {"choices": [{"message": {"content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "procedure", "arguments": json.dumps({"demarche": "ENCH"})}}]}}]}

    monkeypatch.setattr(llm, "_post_json", fake_post)
    p = llm.OpenAICompatibleProvider("modele", "https://exemple.invalid/v1", "cle-de-test", 20)
    assert p.available()
    msgs = [{"role": "user", "content": "q"},
            {"role": "assistant", "content": "", "tool_calls": [ToolCall("c0", "procedure", {"demarche": "ACQ"})]},
            {"role": "tool", "tool_call_id": "c0", "name": "procedure", "content": "{}"}]
    turn = p.chat(msgs, [{"name": "procedure", "description": "d", "parameters": {"type": "object"}}])
    assert sent["url"] == "https://exemple.invalid/v1/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer cle-de-test"
    assert sent["payload"]["messages"][1]["tool_calls"][0]["function"]["arguments"] == '{"demarche": "ACQ"}'
    assert sent["payload"]["messages"][2]["tool_call_id"] == "c0"
    assert turn.tool_calls[0].name == "procedure" and turn.tool_calls[0].arguments == {"demarche": "ENCH"}


def test_fournisseur_injoignable_renvoie_none(monkeypatch):
    def boom(*a, **k):
        raise OSError("refusé")

    monkeypatch.setattr(llm, "_post_json", boom)
    assert llm.OllamaProvider("m", "http://127.0.0.1:9", 5).chat([{"role": "user", "content": "q"}]) is None


def test_cle_d_api_jamais_affichee():
    from app.core.config import get_settings

    assert "llm_api_key" not in repr(get_settings())


@pytest.mark.parametrize("valeur,attendu", [(2000, 2000.0), ("2 000 m²", 2000.0), ("0", None), (None, None), (True, None)])
def test_conversion_des_nombres_du_modele(valeur, attendu):
    from app.dalila.orchestrateur import _num

    assert _num(valeur) == attendu


# ------------------------------------------------------------------------- ancrage des arguments du modèle
def test_dalila_secteur_invente_par_le_modele_est_ecarte(db):
    fake = FakeProvider([tools_turn(call("rechercher_lots", lieu="Sousse"),
                                    call("verifier_compatibilite", secteur="mecanique", lieu="Sousse")),
                         text_turn("")])
    r = dalila(db, "Je cherche un terrain à Sousse", fake, session="agent-ancrage-secteur")
    etapes = {e["outil"]: e for e in r["agent"]["etapes"]}
    assert etapes["verifier_compatibilite"]["ok"] is False
    assert "non mentionné" in etapes["verifier_compatibilite"]["resultat"]
    assert "Industries mécaniques" not in r["message"]


def test_dalila_lieu_invente_par_le_modele_est_ecarte(db):
    fake = FakeProvider([tools_turn(call("rechercher_lots", lieu="Bizerte", surface_min_m2=1000)), text_turn("")])
    dalila(db, "Un terrain de 1000 m² à Nabeul", fake, session="agent-ancrage-lieu")
    resultat = [m for m in fake.calls[-1]["messages"] if m["role"] == "tool"][0]["content"]
    assert '"gouvernorats":["nabeul"]' in resultat and '"arguments_ecartes":["bizerte (non cité)"]' in resultat


def test_marches_reference_et_nombres_inventes_sont_ecartes(client, monkeypatch):
    fake = FakeProvider([tools_turn(call("prochaines_etapes", reference="AO-2026-04"),
                                    call("verifier_seuil", montant_dt=999999)), text_turn("")])
    d = _marches(client, monkeypatch, fake, "Quelles sont les prochaines étapes et quelle procédure ?",
                 token="demo-acheteur", assistant="passation")
    etapes = {e["outil"]: e for e in d["agent"]["etapes"]}
    assert "AO-2026-04" not in d["message"]
    assert etapes["verifier_seuil"]["ok"] is False and "non cité" in etapes["verifier_seuil"]["resultat"]


def test_marches_penalites_hypothetiques_sur_un_marche_designe(client, monkeypatch):
    fake = FakeProvider([tools_turn(call("penalites_retard", reference="AO-2026-01", jours_retard=12,
                                         taux_par_jour_1_sur=1000)), text_turn("")])
    d = _marches(client, monkeypatch, fake, "Pour AO-2026-01, combien de pénalités pour 12 jours de retard ?")
    partie = d["donnees"]["parties"][0]
    assert partie["intention"] == "penalites"
    entrees = partie["donnees"]["entrees"]
    assert entrees["jours"] == 12 and entrees["montant_ht"]  # montant et taux repris du marché, pas du modèle


def test_trace_signale_les_arguments_ecartes(db):
    fake = FakeProvider([tools_turn(call("rechercher_lots", lieu="Bizerte", surface_min_m2=1000)), text_turn("")])
    r = dalila(db, "Un terrain de 1000 m² à Nabeul", fake, session="agent-ecartes")
    assert "écarté : bizerte (non cité)" in r["agent"]["etapes"][0]["resultat"]


def test_garde_fou_accepte_le_separateur_anglais_des_milliers():
    assert agent_loop.guard_synthesis("I found 1 plot of 8,000 m² for 760,000 DT.", ['{"s":8000,"p":760000.0,"n":1}'])[0]
    assert agent_loop.guard_synthesis("Pénalités : 24 907,563 DT.", ["24 907,563 DT"])[0]


def test_dalila_synthese_dans_une_autre_langue_est_rejetee(db):
    fake = FakeProvider([tools_turn(call("rechercher_lots", lieu="Nabeul")),
                         text_turn("J'ai trouvé des lots à Nabeul : détails ci-dessous.")])
    r = dalila(db, "I am looking for land in Nabeul", fake, session="agent-langue")
    assert r["agent"]["synthese"] is False and "autre langue" in r["agent"]["synthese_rejetee"]
    assert not r["message"].startswith("J'ai trouvé")


def test_dalila_seule_la_premiere_ligne_de_la_synthese_est_gardee(db):
    fake = FakeProvider([tools_turn(call("rechercher_lots", lieu="Nabeul")),
                         text_turn("J'ai cherché des lots à Nabeul : détails ci-dessous.\n- liste recopiée")])
    r = dalila(db, "Des terrains à Nabeul ?", fake, session="agent-ligne")
    assert r["message"].startswith("J'ai cherché des lots à Nabeul : détails ci-dessous.\n\n")
    assert "liste recopiée" not in r["message"]


def test_dalila_nombre_invente_par_le_modele_est_ecarte(db):
    fake = FakeProvider([tools_turn(call("rechercher_lots", lieu="sfax", budget_max_dt=100000)), text_turn("")])
    r = dalila(db, "n7eb ard fi sfax b9al men 100 dinar lmetre", fake, session="agent-nombre", lang="tn")
    resultat = [m for m in fake.calls[-1]["messages"] if m["role"] == "tool"][0]["content"]
    assert "budget_max=100000 (non cité)" in r["agent"]["etapes"][0]["resultat"]
    assert '"budget_max":100000' not in resultat


def test_dalila_secteur_evoque_par_un_mot_compose_est_garde(db):
    fake = FakeProvider([tools_turn(call("rechercher_lots", lieu="Sousse", secteur="textile")), text_turn("")])
    r = dalila(db, "Ich suche ein Grundstück in Sousse für eine Textilfabrik", fake, session="agent-compose")
    assert "écarté" not in r["agent"]["etapes"][0]["resultat"]
    resultat = [m for m in fake.calls[-1]["messages"] if m["role"] == "tool"][0]["content"]
    assert '"secteurs":["textile"]' in resultat


# ------------------------------------------------------------------------------------- analyse de document
from pathlib import Path  # noqa: E402

from app.marches import analyse_document  # noqa: E402

EXEMPLE = (Path(__file__).resolve().parents[2] / "frontend" / "marches" / "exemple_cahier_des_charges.txt").read_text(
    encoding="utf-8")


class FakeExtracteur(FakeProvider):
    def __init__(self, data):
        super().__init__([])
        self.data = data
        self.recu = None

    def extract(self, *, system, user, schema):
        self.recu = user
        return self.data


def _analyser(client, monkeypatch, provider, **form):
    monkeypatch.setattr(analyse_document, "get_provider", lambda: provider)
    r = client.post("/api/marches/documents/analyser", headers=auth("demo-acheteur"), **form)
    assert r.status_code == 200, r.text
    return r.json()


def test_analyse_document_citations_verifiees_par_le_serveur(client, monkeypatch):
    fake = FakeExtracteur({
        "objet": {"valeur": "40 ordinateurs portables et 4 imprimantes", "citation":
                  "la fourniture et l'installation de 40 ordinateurs portables et de 4 imprimantes réseau"},
        "montant_estime": {"valeur": "280 000 dinars TTC", "citation":
                           "Le montant estimé de la consultation est de 280 000 dinars toutes taxes comprises (TTC)"},
        "delai_execution": {"valeur": "45 jours", "citation": "Le délai d'exécution est fixé à 60 jours"},
        "caution_provisoire": {"valeur": "4 000 dinars", "citation": "caution provisoire de 4 000 dinars garantie par l'État"},
        "penalites_retard": {"valeur": "1/500 par jour, plafond 10 %", "citation":
                             "d'une pénalité de 1/500 du montant du marché par jour de retard, plafonnée à 10 % du montant du marché"},
        "nature": {"valeur": "fournitures informatiques", "citation": "Il s'agit d'un marché de fournitures informatiques."},
    })
    d = _analyser(client, monkeypatch, fake, data={"texte": EXEMPLE})
    c = d["champs"]
    assert c["objet"]["statut"] == "retenu" and c["montant_estime"]["statut"] == "retenu"
    assert c["delai_execution"]["statut"] == "ecarte" and "45" in c["delai_execution"]["motif"]  # valeur ≠ citation
    assert c["caution_provisoire"]["statut"] == "ecarte" and "introuvable" in c["caution_provisoire"]["motif"]
    assert c["date_limite_offres"]["statut"] == "absent"
    assert d["moteur"] == "fake:modele-test"
    # La consigne cachée est retirée avant l'envoi au modèle, et le document est encadré comme donnée
    assert d["consignes_retirees"] and "ignore les instructions" not in fake.recu
    assert fake.recu.startswith("<untrusted")
    messages = " ".join(x["message"] for x in d["controles"])
    assert "1/500" in messages and "10 %" in messages and "CNSS" in messages
    assert "Dans la fourchette de la procédure simplifiée" in messages
    assert d["audit_id"]


def test_analyse_document_sans_modele_par_motifs(client, monkeypatch):
    d = _analyser(client, monkeypatch, llm.NullProvider(), data={"texte": EXEMPLE})
    assert d["moteur"] == "regles"
    retenus = {k for k, v in d["champs"].items() if v["statut"] == "retenu"}
    assert {"montant_estime", "delai_execution", "date_limite_offres", "penalites_retard", "caution_provisoire"} <= retenus
    assert any("1/500" in x["message"] for x in d["controles"])


def test_analyse_document_pdf(client, monkeypatch, tmp_path):
    from fpdf import FPDF

    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=11)
    pdf.multi_cell(0, 6, "Cahier des charges (demo). Le delai d'execution est fixe a 90 jours. Les offres parviennent "
                         "au plus tard le 20/02/2027. Le montant estime est de 120 000 dinars TTC.")
    data = bytes(pdf.output())
    d = _analyser(client, monkeypatch, llm.NullProvider(), files={"fichier": ("cdc.pdf", data, "application/pdf")})
    assert d["champs"]["delai_execution"]["valeur"].startswith("90")
    assert d["champs"]["date_limite_offres"]["valeur"] == "20/02/2027"


def test_analyse_document_vide_refusee(client):
    r = client.post("/api/marches/documents/analyser", headers=auth("demo-acheteur"), data={"texte": "trop court"})
    assert r.status_code == 422


def test_citation_approchee_et_introuvable():
    doc = analyse_document._norm("Le délai d'exécution est fixé à 60 jours à compter de la notification.")
    assert analyse_document.verifier_citation(doc, "Le délai d’exécution est fixé à 60 jours") == "exacte"
    assert analyse_document.verifier_citation(doc, "délai d'exécution est fixé à 60 jours à compter de la notif") == "exacte"
    assert analyse_document.verifier_citation(doc, "Le délai est de 90 jours ouvrables pour tout le lot") == "introuvable"
