"""Pénalités de retard (note AFI) et plan prévisionnel de passation — données FICTIVES uniquement."""
from __future__ import annotations

import copy
import json
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.core import db as core_db
from app.core.audit import AuditEntry
from app.marches import import_plan
from app.marches.models import Marche, MarcheEvenement, PlanLigne
from app.marches.plan import PlanError, etat_ligne, fin_de_mois, parse_plan, realises_depuis_marche, synthese
from app.marches.rules import penalty_rule_base
from app.marches.suivi import penalty_estimate

from conftest import auth

PLAN_FICTIF = Path(__file__).parent / "data" / "plan_fictif.yaml"
REF = "2026-12-10"
J = ("cahier_charges", "lancement", "ouverture_offres", "commission_achats", "transmission_commission",
     "avis_commission", "publication_resultats", "notification", "demarrage")


def _m(ht=None, den=None, pm=None, plafond=None, final=None):
    return SimpleNamespace(montant_attribue_ht=ht, penalite_denominateur_jour=den, penalite_pour_mille_jour=pm,
                           penalite_plafond_pct=plafond, montant_final_ht=final)


# ---------------------------------------------------------------------------------------------------------
# Règle P-RETARD
# ---------------------------------------------------------------------------------------------------------
def test_regle_penalites_reprend_la_note_afi():
    r = penalty_rule_base()
    assert r["id"] == "P-RETARD" and r["categorie"] == "contractuel"
    assert r["plafond_pct"] == 5 and r["taux_usuels"] == ["1/400", "1/600", "1/1000"]
    assert "hors TVA" in r["base"] and "final" in r["plafond_base"]
    assert "mise en demeure" in r["application"] and "résilier" in r["cumul"]
    assert r["statut_validation"] == "a_valider"  # n° et date de la note à renseigner par le juriste


def test_penalite_formule_taux_contractuel():
    p = penalty_estimate(_m(ht=800_000, den=1000), 45)
    assert p["montant"] == 36_000.0 and p["taux_jour"] == "1/1000" and not p["plafond_atteint"]
    assert "45 j × 1/1000 × 800 000 DT HT = 36 000 DT" in p["base_calcul"]
    assert p["applicable"] is False  # estimation d'aide à la décision, jamais une application


def test_penalite_plafonnee_a_5_pourcent():
    p = penalty_estimate(_m(ht=2_500_000, den=400), 200)
    assert p["brut"] == 1_250_000.0 and p["plafond"] == 125_000.0 and p["montant"] == 125_000.0
    assert p["plafond_atteint"] is True


def test_plafond_sur_le_montant_final_ht():
    provisoire = penalty_estimate(_m(ht=800_000, den=400, final=None), 100)
    final = penalty_estimate(_m(ht=800_000, den=400, final=900_000), 100)
    assert provisoire["plafond"] == 40_000.0 and provisoire["plafond_provisoire"] is True
    assert any("montant FINAL" in w for w in provisoire["avertissements"])
    assert final["plafond"] == 45_000.0 and final["plafond_provisoire"] is False
    assert final["montant"] == 45_000.0  # brut 200 000 > plafond


def test_penalite_sans_montant_ht_ou_sans_taux():
    sans_ht = penalty_estimate(_m(ht=None, den=1000), 10)
    assert sans_ht["montant"] is None and "hors TVA" in sans_ht["base_calcul"] and "TTC" in sans_ht["base_calcul"]
    sans_taux = penalty_estimate(_m(ht=500_000), 10)
    assert sans_taux["montant"] is None and "Taux journalier" in sans_taux["base_calcul"]
    assert penalty_estimate(_m(ht=500_000, den=1000), 0)["montant"] == 0.0


def test_ancienne_saisie_pour_mille_et_plafond_de_clause():
    pm = penalty_estimate(_m(ht=800_000, pm=1.0), 45)
    assert pm["montant"] == 36_000.0 and pm["taux_jour"] == "1 ‰"
    trop = penalty_estimate(_m(ht=100_000, den=100, plafond=10), 30)  # clause 10 % > note AFI 5 %
    assert trop["plafond"] == 5_000.0 and any("5 % retenu" in w for w in trop["avertissements"])
    bas = penalty_estimate(_m(ht=100_000, den=100, plafond=3), 30)
    assert bas["plafond"] == 3_000.0 and bas["montant"] == 3_000.0


def test_arrondi_au_millime():
    p = penalty_estimate(_m(ht=1_193_277.311, den=600), 7)
    assert p["montant"] == 13_921.569  # 1 193 277,311 × 7 / 600 = 13 921,5686…


# ---------------------------------------------------------------------------------------------------------
# Plan : lecture et contrôles
# ---------------------------------------------------------------------------------------------------------
def test_fin_de_mois():
    assert fin_de_mois("2026-02") == date(2026, 2, 28)
    assert fin_de_mois("2028-02") == date(2028, 2, 29)
    with pytest.raises(PlanError):
        fin_de_mois("2026-13")
    with pytest.raises(PlanError):
        fin_de_mois("février 2026")


def test_parse_plan_fictif_et_anomalies():
    p = import_plan.load_yaml(PLAN_FICTIF)
    assert p["annee"] == 2031 and len(p["lignes"]) == 3
    assert p["cout_total_dt"] == 1_430_000.0  # milliers de dinars convertis
    assert any("Total déclaré 1 500 000 DT ≠ somme des lignes 1 430 000 DT" in a for a in p["anomalies"])
    assert any(a.startswith("Ligne 2 : Ordre des jalons incohérent") for a in p["anomalies"])
    assert p["lignes"][0]["jalons"]["demarrage"] == "2031-03"


@pytest.mark.parametrize("data, message", [
    ({"annee": 2031}, "lignes"),
    ({"annee": 1800, "lignes": []}, "année"),
    ({"annee": 2031, "lignes": [{"numero": 1, "objet": "x", "jalons": {"inconnu": "2031-01"}}]}, "jalon inconnu"),
    ({"annee": 2031, "lignes": [{"numero": 1, "objet": "x"}, {"numero": 1, "objet": "y"}]}, "double"),
    ({"annee": 2031, "lignes": [{"numero": 1, "objet": "x", "jalons": {"lancement": "2031/01"}}]}, "Mois invalide"),
])
def test_parse_plan_refuse_les_fichiers_invalides(data, message):
    with pytest.raises(PlanError, match=message):
        parse_plan(data)


# ---------------------------------------------------------------------------------------------------------
# Plan : avancement et glissement (objets non persistés)
# ---------------------------------------------------------------------------------------------------------
def _ligne(prevus: dict, realises: dict | None = None, marche=None) -> PlanLigne:
    return PlanLigne(id=1, annee=2026, numero=1, objet="Ligne fictive", cout_estime_dt=100_000.0,
                     jalons_prevus_json=json.dumps(prevus), jalons_realises_json=json.dumps(realises or {}),
                     anomalies_json="[]", demo=True, marche=marche)


PREVUS = dict(zip(J, ("2026-06", "2026-07", "2026-08", "2026-08", "2026-09", "2026-10", "2026-10", "2026-11",
                      "2026-12")))


def test_sans_avancement_la_ligne_est_a_renseigner_pas_en_retard():
    e = etat_ligne(_ligne(PREVUS), date(2026, 12, 10))
    assert e["statut"] == "non_renseigne" and e["jalons_echus"] == 8
    assert e["glissement_jours"] == (date(2026, 12, 10) - date(2026, 6, 30)).days  # 163 j
    assert "à confirmer par le service des marchés" in e["base_calcul"]
    assert e["prochain_jalon"]["jalon"] == "cahier_charges"
    assert [j["statut"] for j in e["jalons"]][-1] == "ce_mois"


def test_glissement_depuis_le_plus_ancien_jalon_echu():
    saisis = {j: {"date": d, "piece": "pièce fictive"} for j, d in (
        ("cahier_charges", "2026-06-20"), ("lancement", "2026-08-05"), ("ouverture_offres", "2026-08-30"),
        ("commission_achats", "2026-08-31"), ("transmission_commission", "2026-09-15"))}
    e = etat_ligne(_ligne(PREVUS, saisis), date(2026, 12, 10))
    assert e["statut"] == "en_glissement"
    assert e["glissement_jours"] == 40  # avis prévu en octobre : 10/12 − 31/10
    lancement = next(j for j in e["jalons"] if j["jalon"] == "lancement")
    assert lancement["statut"] == "realise_en_retard" and lancement["ecart_jours"] == 5  # 05/08 vs 31/07
    assert next(j for j in e["jalons"] if j["jalon"] == "cahier_charges")["statut"] == "realise"


def test_dans_les_temps_et_termine():
    futur = {j: m.replace("2026", "2027") for j, m in PREVUS.items()}
    e = etat_ligne(_ligne(futur), date(2026, 12, 10))
    assert e["statut"] == "dans_les_temps" and e["glissement_jours"] == 0
    assert all(j["statut"] == "a_venir" for j in e["jalons"])
    fini = etat_ligne(_ligne(PREVUS, {"demarrage": {"date": "2026-12-01", "piece": "OS fictif"}}), date(2026, 12, 10))
    assert fini["statut"] == "termine"
    # un jalon atteint n'implique pas les précédents quand il est saisi : ils restent visibles comme échus
    assert fini["jalons_echus"] == 8


def test_avancement_deduit_du_marche_lie():
    m = Marche(reference="AO-2031-01", objet="Marché fictif", nature="travaux", procedure="appel_offres",
               direction="DT", phase="controle", date_insertion_tuneps=date(2026, 7, 20))
    m.evenements = [MarcheEvenement(type="ouverture_plis", date=date(2026, 8, 25), cree_par="test"),
                    MarcheEvenement(type="dossier_complet_commission", date=date(2026, 10, 2), cree_par="test")]
    r = realises_depuis_marche(m)
    assert r["lancement"]["date"] == "2026-07-20" and r["ouverture_offres"]["date"] == "2026-08-25"
    assert r["transmission_commission"]["date"] == "2026-10-02"
    assert r["cahier_charges"]["date"] is None and "commission_achats" in r
    assert "avis_commission" not in r and "notification" not in r
    e = etat_ligne(_ligne(PREVUS, marche=m), date(2026, 12, 10))
    assert e["statut"] == "en_glissement" and e["glissement_jours"] == 40 and e["marche"] == "AO-2031-01"
    cache = etat_ligne(_ligne(PREVUS, marche=m), date(2026, 12, 10), marche_visible=False)
    assert cache["marche"] == "hors de votre périmètre" and cache["statut"] == "non_renseigne"


def test_synthese_ordonne_les_glissements():
    a = etat_ligne(_ligne(PREVUS, {"cahier_charges": {"date": "2026-06-01"}}), date(2026, 12, 10))
    b = etat_ligne(_ligne({j: m.replace("2026", "2027") for j, m in PREVUS.items()}), date(2026, 12, 10))
    s = synthese([a, b], date(2026, 12, 10), 30)
    assert s["nombre_lignes"] == 2 and s["par_statut"]["en_glissement"] == 1 and s["par_statut"]["dans_les_temps"] == 1
    assert s["glissements"][0]["alerte"] is True and s["cout_en_glissement_dt"] == 100_000.0
    assert "dernier jour du mois prévu" in s["base_calcul"]
    assert s["demo"] is True


# ---------------------------------------------------------------------------------------------------------
# Import dans une base isolée
# ---------------------------------------------------------------------------------------------------------
@pytest.fixture()
def base_isolee(tmp_path, client):  # noqa: ARG001 - client : l'application est configurée
    eng = create_engine(f"sqlite:///{(tmp_path / 'plan.db').as_posix()}")
    core_db.create_all(eng)
    with Session(eng) as s:
        s.add(Marche(reference="AO-2026-01", objet="Marché fictif lié", nature="travaux", procedure="appel_offres",
                     direction="DT", phase="programmation"))
        s.commit()
    yield eng
    eng.dispose()


def test_import_remplace_l_annee_et_signale_les_liens(base_isolee):
    plan = import_plan.load_yaml(PLAN_FICTIF)
    with Session(base_isolee) as s:
        r1 = import_plan.importer(s, plan)
        assert r1.lignes == 3 and r1.remplacees == 0
        assert r1.liees == ["1→AO-2026-01"] and r1.liens_introuvables == ["XX-9999-99"]
        r2 = import_plan.importer(s, plan)
        assert r2.remplacees == 3
        assert s.execute(select(func.count()).select_from(PlanLigne)).scalar_one() == 3
        lignes = s.execute(select(PlanLigne).order_by(PlanLigne.numero)).scalars().all()
        assert lignes[0].marche is not None and lignes[1].marche_id is None
        assert json.loads(lignes[1].anomalies_json)
        assert lignes[2].objet.startswith("مهمة")  # objet arabe conservé tel quel
        # Le journal ne contient que des agrégats : ni objet de marché, ni montant par ligne.
        entry = s.execute(select(AuditEntry).where(AuditEntry.action == "plan.import")
                          .order_by(AuditEntry.id.desc())).scalars().first()
        assert entry is not None and "Zone test" not in entry.details and "1000" not in entry.details
        assert "Total déclaré" in r2.texte() and "XX-9999-99" in r2.texte()



def test_reimport_reprend_l_avancement_des_lignes_inchangees(base_isolee):
    plan = import_plan.load_yaml(PLAN_FICTIF)
    with Session(base_isolee) as s:
        import_plan.importer(s, plan)
        lignes = {x.numero: x for x in s.execute(select(PlanLigne)).scalars().all()}
        saisie = {"cahier_charges": {"date": "2030-09-20", "piece_reference": "PV fictif 1"}}
        lignes[1].jalons_realises_json = json.dumps(saisie)
        lignes[2].jalons_realises_json = json.dumps(saisie)
        lignes[3].marche_id = lignes[1].marche_id  # lien posé dans l'outil, absent du fichier
        s.commit()
        revise = copy.deepcopy(plan)
        revise["lignes"][1]["objet"] = "Étude fictive renumérotée"  # ligne 2 : objet modifié
        r = import_plan.importer(s, revise)
        assert r.avancement_repris == 1 and r.avancement_non_repris == [2]
        assert "NON repris" in r.texte() and "ligne(s) 2" in r.texte()
        lignes = {x.numero: x for x in s.execute(select(PlanLigne)).scalars().all()}
        assert json.loads(lignes[1].jalons_realises_json) == saisie
        assert json.loads(lignes[2].jalons_realises_json) == {}
        assert lignes[3].marche_id is not None


def test_cli_controle_sans_ecriture(capsys):
    assert import_plan.main([str(PLAN_FICTIF), "--controle"]) == 0
    out = capsys.readouterr().out
    assert "Plan 2031 valide : 3 ligne(s), 2 anomalie(s)." in out
    assert import_plan.main([str(PLAN_FICTIF.with_name("absent.yaml"))]) == 2


# ---------------------------------------------------------------------------------------------------------
# API, tableau de bord et assistants (plan de démonstration fictif)
# ---------------------------------------------------------------------------------------------------------
def _plan(client, token):
    r = client.get("/api/marches/plan", headers=auth(token), params={"date_reference": REF})
    assert r.status_code == 200, r.text
    return r.json()


def test_api_plan_statuts_de_demonstration(client):
    d = _plan(client, "demo-acheteur")
    assert d["annee"] == 2026 and d["synthese"]["demo"] is True and len(d["jalons"]) == 9
    par_num = {x["numero"]: x for x in d["lignes"]}
    assert par_num[1]["statut"] == "termine" and par_num[1]["marche"] == "AO-2026-01"
    assert (par_num[2]["statut"], par_num[2]["glissement_jours"]) == ("en_glissement", 40)
    assert (par_num[3]["statut"], par_num[3]["glissement_jours"]) == ("en_glissement", 10)
    assert par_num[4]["marche"] == "hors de votre périmètre"  # marché confidentiel pour l'acheteur
    dg = {x["numero"]: x for x in _plan(client, "demo-dg")["lignes"]}
    assert dg[4]["marche"] == "AO-2026-08" and dg[4]["statut"] == "dans_les_temps"


def test_api_plan_exige_une_habilitation(client):
    assert client.get("/api/marches/plan").status_code == 401


def test_api_contrat_penalites_note_afi(client):
    d = client.get("/api/marches/AO-2026-01", headers=auth("demo-dg"), params={"date_reference": REF}).json()
    assert d["montant_attribue_ht"] == 1_915_966.387 and d["penalite_taux_jour"] == "1/1000"
    pen = d["contrat"]["penalites"]
    assert d["contrat"]["retard_jours"] == 14 and pen["montant"] == 26_823.529
    assert pen["regle"]["id"] == "P-RETARD" and "Note AFI" in pen["source"]


def test_dashboard_dg_integre_le_plan(client):
    d = client.get("/api/marches/dg/tableau-de-bord", headers=auth("demo-dg"), params={"date_reference": REF}).json()
    pp = d["plan_previsionnel"]
    assert pp["nombre_lignes"] == 6 and pp["par_statut"]["en_glissement"] == 2
    assert any(r["type"] == "glissement_plan" and r["reference"] == "AO-2026-02" for r in d["risques"])
    pen = next(x for x in d["retards"] if x["reference"] == "AO-2026-01")["penalites_estimees"]
    assert pen["montant"] == 26_823.529


def _assistant(client, token, assistant, message):
    r = client.post("/api/marches/assistant", headers=auth(token),
                    json={"assistant": assistant, "message": message, "date_reference": REF})
    assert r.status_code == 200, r.text
    return r.json()


def test_assistant_estime_les_penalites(client):
    r = _assistant(client, "demo-chef-projet", "suivi",
                   "Pénalités pour 45 jours de retard sur un marché de 800 000 DT HT au taux 1/1000")
    assert r["intention"] == "penalites" and r["donnees"]["estimation"]["montant"] == 36_000.0
    assert "36 000 DT" in r["message"] and r["sources"][0]["regle"] == "P-RETARD"
    assert any("P-RETARD à valider" in w for w in r["avertissements"])
    ar = _assistant(client, "demo-chef-projet", "suivi",
                    "غرامات التأخير 30 يوم صفقة 1.200.000 دينار دون اعتبار الأداء نسبة 1/600")
    assert ar["lang"] == "ar" and ar["donnees"]["estimation"]["montant"] == 60_000.0 and "التقدير" in ar["message"]
    ttc = _assistant(client, "demo-chef-projet", "suivi", "pénalités 10 jours 1/1000 marché 500 000 DT TTC")
    assert ttc["donnees"]["estimation"] is None and "HORS TVA" in ttc["message"]
    regle = _assistant(client, "demo-acheteur", "passation", "Comment sont calculées les pénalités de retard ?")
    assert regle["intention"] == "penalites" and "5 % du montant final hors TVA" in regle["message"]


def test_assistant_plan_previsionnel(client):
    r = _assistant(client, "demo-acheteur", "passation", "Où en est le plan prévisionnel ?")
    assert r["intention"] == "plan_previsionnel" and "En glissement : 2" in r["message"]
    assert "n° 2 — Fourniture d'équipements de bureau" in r["message"]
    assert any("Plan de démonstration" in w for w in r["avertissements"])
    dg = _assistant(client, "demo-dg", "dg", "Tableau de bord du portefeuille")
    assert "Plan 2026 : 2 ligne(s) en glissement" in dg["message"]
    dg = _assistant(client, "demo-dg", "dg", "Synthèse du portefeuille")
    assert "Plan prévisionnel 2026 : 2 ligne(s) en glissement" in dg["message"]
    tn = _assistant(client, "demo-acheteur", "passation", "chnowa el glissement fel plan 2026 ?")
    assert tn["intention"] == "plan_previsionnel" and tn["lang"] == "tn"


def test_saisie_d_un_jalon_et_lien_marche(client, db):
    lignes = {x["numero"]: x for x in _plan(client, "demo-acheteur")["lignes"]}
    l5 = lignes[5]
    assert l5["statut"] == "non_renseigne"
    body = {"jalon": "cahier_charges", "date": "2026-05-12", "piece_reference": "Bordereau fictif n° 12"}
    assert client.post(f"/api/marches/plan/{l5['id']}/jalons", headers=auth("demo-chef-projet"),
                       json=body).status_code == 403  # suivi : pas d'habilitation passation
    assert client.post(f"/api/marches/plan/{l5['id']}/jalons", headers=auth("demo-acheteur"),
                       json={**body, "jalon": "inconnu"}).status_code == 422
    assert client.post("/api/marches/plan/99999/jalons", headers=auth("demo-acheteur"), json=body).status_code == 404
    r = client.post(f"/api/marches/plan/{l5['id']}/jalons", headers=auth("demo-acheteur"), json=body)
    assert r.status_code == 201, r.text
    apres = {x["numero"]: x for x in _plan(client, "demo-acheteur")["lignes"]}[5]
    assert apres["statut"] == "en_glissement"
    cdc = next(j for j in apres["jalons"] if j["jalon"] == "cahier_charges")
    assert cdc["statut"] == "realise_en_retard" and cdc["ecart_jours"] == 12 and cdc["piece"] == "Bordereau fictif n° 12"
    entry = db.execute(select(AuditEntry).where(AuditEntry.action == "plan.jalon")
                       .order_by(AuditEntry.id.desc())).scalars().first()
    assert entry is not None and entry.actor == "u-acheteur"

    lien = client.post(f"/api/marches/plan/{l5['id']}/marche", headers=auth("demo-acheteur"),
                       json={"marche_ref": "AO-2026-05"})
    assert lien.status_code == 200 and lien.json()["marche"] == "AO-2026-05"
    assert client.post(f"/api/marches/plan/{l5['id']}/marche", headers=auth("demo-acheteur"),
                       json={"marche_ref": "AO-2026-08"}).status_code == 404  # hors périmètre de l'acheteur
    delie = client.post(f"/api/marches/plan/{l5['id']}/marche", headers=auth("demo-acheteur"), json={})
    assert delie.status_code == 200 and delie.json()["marche"] is None


def test_validation_de_la_regle_penalites(client):
    """En dernier : la validation modifie l'état partagé de la règle P-RETARD."""
    url = "/api/marches/regles/P-RETARD/valider"
    assert client.post(url, headers=auth("demo-acheteur"), json={"statut": "valide"}).status_code == 403
    assert client.post(url, headers=auth("demo-juriste"), json={"statut": "valide"}).status_code == 422
    r = client.post(url, headers=auth("demo-juriste"),
                    json={"statut": "valide", "note_afi_ref": "Note AFI fictive n° 00/2026"})
    assert r.status_code == 200 and r.json()["statut_validation"] == "valide"
    regles = client.get("/api/marches/regles", headers=auth("demo-acheteur")).json()
    assert regles["penalites"]["statut_validation"] == "valide"
    assert regles["penalites"]["note_afi_ref"] == "Note AFI fictive n° 00/2026"
    rep = _assistant(client, "demo-chef-projet", "suivi", "pénalités 10 jours 1/1000 marché 100 000 DT HT")
    assert not any("P-RETARD à valider" in w for w in rep["avertissements"])


def test_complement_des_marches_de_demo_seulement(base_isolee):
    """Une base antérieure reçoit les champs de pénalités des marchés de DÉMO ; un marché réel n'est pas touché."""
    from app.marches.seed import complete_demo_markets

    with Session(base_isolee) as s:
        s.add(Marche(reference="AO-2026-04", objet="Démo sans HT", nature="travaux", procedure="appel_offres",
                     direction="DT", phase="execution_cloture", demo=True))
        s.commit()
        assert complete_demo_markets(s) == ["AO-2026-04"]
        demo = s.execute(select(Marche).where(Marche.reference == "AO-2026-04")).scalar_one()
        reel = s.execute(select(Marche).where(Marche.reference == "AO-2026-01")).scalar_one()
        assert demo.montant_attribue_ht == 1_193_277.311 and demo.penalite_denominateur_jour == 600
        assert reel.demo is False and reel.montant_attribue_ht is None
        assert complete_demo_markets(s) == []  # idempotent
