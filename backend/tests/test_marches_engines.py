"""Tests unitaires des moteurs déterministes Marchés publics (sans base ni application)."""
from __future__ import annotations

import copy
from datetime import date
from decimal import Decimal

import pytest

from app.marches import guard
from app.marches.deadlines import (DeadlineError, DeadlineInput, Interruption, Piece, Prorogation, Suspension,
                                   compute_deadline)
from app.marches.evaluation import arithmetic_control
from app.marches.legal import split_articles
from app.marches.rules import calendar, delay_rules_base, thresholds_config
from app.marches.thresholds import ThresholdError, check_simplified, compute_ttc

CAL = calendar()
RULES = delay_rules_base()
CFG = thresholds_config()
OK = Piece(reference="OS (test)", date=date(2026, 1, 1), validee=True)
KO = Piece(reference="OS (test)", date=date(2026, 1, 1), validee=False)


# ------------------------------------------------------------------------------------------- seuils
@pytest.mark.parametrize("cat", [c["code"] for c in CFG["categories"]])
def test_seuils_aux_bornes_pour_chaque_categorie(cat):
    c = next(x for x in CFG["categories"] if x["code"] == cat)
    lo, hi = c["min_ttc"], c["max_ttc"]
    cases = {
        lo - 0.001: "en_deca", lo: "dans_la_fourchette", lo + 0.001: "dans_la_fourchette",
        hi - 0.001: "dans_la_fourchette", hi: "dans_la_fourchette", hi + 0.001: "au_dela",
    }
    for montant, attendu in cases.items():
        res = check_simplified(CFG, categorie=cat, montant_ttc=montant)
        assert res["position"] == attendu, (cat, montant, res["position"])
        assert res["eligible_procedure_simplifiee"] is (attendu == "dans_la_fourchette")
        assert res["decision"].endswith("Décision = humain habilité.")


def test_bornes_exclues_parametrables():
    cfg = copy.deepcopy(CFG)
    cat = cfg["categories"][0]
    cat["borne_min_incluse"] = False
    cat["borne_max_incluse"] = False
    assert check_simplified(cfg, categorie=cat["code"], montant_ttc=cat["min_ttc"])["position"] == "en_deca"
    assert check_simplified(cfg, categorie=cat["code"], montant_ttc=cat["max_ttc"])["position"] == "au_dela"


def test_borne_signalee_a_confirmer():
    c = CFG["categories"][1]
    res = check_simplified(CFG, categorie=c["code"], montant_ttc=c["max_ttc"])
    assert any("borne" in w for w in res["avertissements"])


def test_calcul_ttc_et_arrondi_au_millime():
    ttc, trace = compute_ttc(montant_ht=100000, taux_tva=19)
    assert ttc == Decimal("119000.000")
    ttc, _ = compute_ttc(montant_ht="33333.33", taux_tva=19)
    assert ttc == Decimal("39666.663")
    assert trace


def test_tva_obligatoire_si_ht():
    with pytest.raises(ThresholdError):
        compute_ttc(montant_ht=100000)


def test_ht_tva_conduit_au_ttc_dans_la_decision():
    # 170 000 HT à 19 % = 202 300 TTC : au-delà du plafond « fournitures/services autres » (200 000)
    res = check_simplified(CFG, categorie="fournitures_services_autres", montant_ht=170000, taux_tva=19)
    assert res["montant_ttc"] == 202300.0
    assert res["position"] == "au_dela"


def test_aucune_eligibilite_sur_le_seul_intitule():
    res = check_simplified(CFG, categorie=None, montant_ttc=150000, intitule="Fourniture de matériel informatique")
    assert res["statut"] == "categorie_requise"
    assert "eligible_procedure_simplifiee" not in res


def test_regles_obligatoires_et_commission_simplifiee():
    res = check_simplified(CFG, categorie="etudes_specifiques", montant_ttc=80000)
    ids = {r["id"] for r in res["regles_obligatoires"]}
    assert {"S-PUBLICITE", "S-COMMISSION", "S-CONVOCATION", "S-QUORUM", "S-RECEPTION"} <= ids
    assert "achats spécifique" in res["commission_competente"]
    hors = check_simplified(CFG, categorie="etudes_specifiques", montant_ttc=150000)
    assert "non configurés" in hors["commission_competente"]


# ------------------------------------------------------------------------------------------- délais
def test_delai_90_jours_reglement_definitif():
    res = compute_deadline(RULES["D-REGLEMENT-DEF"], DeadlineInput(fait_generateur=date(2026, 10, 1)), CAL)
    assert res["echeance"] == "2026-12-30"
    assert res["duree_jours"] == 90
    # Échéance un samedi → report au lundi
    res = compute_deadline(RULES["D-REGLEMENT-DEF"], DeadlineInput(fait_generateur=date(2026, 9, 20)), CAL)
    assert res["echeance"] == "2026-12-21"
    assert any("reportée" in s for s in res["trace"])


def test_delai_20_jours_commission_de_controle():
    res = compute_deadline(RULES["D-CCM-AVIS"], DeadlineInput(fait_generateur=date(2026, 11, 25)), CAL)
    assert res["echeance"] == "2026-12-15"
    res = compute_deadline(RULES["D-CCM-AVIS"], DeadlineInput(fait_generateur=date(2026, 11, 22)), CAL)
    assert res["echeance"] == "2026-12-14"  # 12/12/2026 est un samedi
    res = compute_deadline(RULES["D-COMM-EXAMEN"], DeadlineInput(fait_generateur=date(2026, 11, 25)), CAL)
    assert res["echeance"] == "2026-12-15"


def _rule(**over):
    base = copy.deepcopy(RULES["D-CCM-AVIS"])
    base.update(id="T-TEST", **over)
    return base


def test_jours_ouvrables_vs_calendaires_weekend_et_ferie():
    start = date(2026, 12, 16)  # mercredi ; 17/12 = Fête de la Révolution ; 19-20/12 = week-end
    ouv = compute_deadline(_rule(duree=3, type_jours="ouvrables"), DeadlineInput(fait_generateur=start), CAL)
    assert ouv["echeance"] == "2026-12-22"
    assert [h["date"] for h in ouv["jours_feries"]["pris_en_compte"]] == ["2026-12-17"]
    assert "confirmer" in ouv["jours_feries"]["pris_en_compte"][0]["statut"]
    cal_ = compute_deadline(_rule(duree=3, type_jours="calendaires"), DeadlineInput(fait_generateur=start), CAL)
    assert cal_["echeance"] == "2026-12-21"  # 19/12 samedi → lundi 21/12


def test_convocation_trois_jours_ouvrables_avant_ouverture():
    res = compute_deadline(RULES["D-SIMPL-CONVOC"], DeadlineInput(fait_generateur=date(2026, 12, 21)), CAL)
    # 18/12 (1), 17/12 férié, 16/12 (2), 15/12 (3)
    assert res["echeance"] == "2026-12-15"
    assert res["sens"] == "avant"


def test_jour_initial_inclus_pour_le_contrat():
    res = compute_deadline(RULES["D-CONTRAT-EXECUTION"],
                           DeadlineInput(fait_generateur=date(2026, 1, 5), duree=100), CAL)
    assert res["echeance"] == "2026-04-14"
    assert res["definitif"] is True


def test_duree_contractuelle_obligatoire():
    with pytest.raises(DeadlineError):
        compute_deadline(RULES["D-CONTRAT-EXECUTION"], DeadlineInput(fait_generateur=date(2026, 1, 5)), CAL)


def test_suspension_validee_prolonge_le_delai():
    susp = Suspension(debut=date(2026, 2, 1), reprise=date(2026, 2, 11), piece=OK)
    res = compute_deadline(RULES["D-CONTRAT-EXECUTION"],
                           DeadlineInput(fait_generateur=date(2026, 1, 5), duree=100, suspensions=[susp]), CAL)
    assert res["echeance"] == "2026-04-24"
    assert res["suspension_jours"] == 10


def test_suspension_sans_piece_validee_ignoree():
    susp = Suspension(debut=date(2026, 2, 1), reprise=date(2026, 2, 11), piece=KO)
    res = compute_deadline(RULES["D-CONTRAT-EXECUTION"],
                           DeadlineInput(fait_generateur=date(2026, 1, 5), duree=100, suspensions=[susp]), CAL)
    assert res["echeance"] == "2026-04-14"
    assert any("non validée" in w for w in res["avertissements"])


def test_suspension_en_cours_sans_date_reference():
    susp = Suspension(debut=date(2026, 2, 1), reprise=None, piece=OK)
    res = compute_deadline(RULES["D-CONTRAT-EXECUTION"],
                           DeadlineInput(fait_generateur=date(2026, 1, 5), duree=100, suspensions=[susp]), CAL)
    assert res["echeance"] is None and res["etat"] == "suspendu"


def test_prorogation_et_interruption():
    pr = compute_deadline(RULES["D-CONTRAT-EXECUTION"], DeadlineInput(
        fait_generateur=date(2026, 1, 5), duree=100, prorogations=[Prorogation(jours=15, piece=OK)]), CAL)
    assert pr["echeance"] == "2026-04-29"
    it = compute_deadline(RULES["D-CCM-AVIS"], DeadlineInput(
        fait_generateur=date(2026, 11, 2), interruptions=[Interruption(date=date(2026, 11, 25), piece=OK)]), CAL)
    assert it["date_depart_effective"] == "2026-11-25" and it["echeance"] == "2026-12-15"


def test_regle_interne_inactive_non_definitive():
    res = compute_deadline(RULES["D-INT-RAPPORT-EVAL"], DeadlineInput(fait_generateur=date(2026, 11, 30)), CAL)
    assert res["definitif"] is False
    assert any("INACTIVE" in w for w in res["avertissements"])
    # Une règle inactive ne déclenche aucune alerte, même à l'échéance ou après.
    late = compute_deadline(RULES["D-INT-RAPPORT-EVAL"],
                            DeadlineInput(fait_generateur=date(2026, 11, 30), today=date(2027, 1, 31)), CAL)
    assert late["alerte"]["niveau"] is None


def test_regle_non_validee_signalee():
    res = compute_deadline(RULES["D-PAIEMENT"], DeadlineInput(fait_generateur=date(2026, 11, 30)), CAL)
    assert res["definitif"] is False
    assert res["source"]["article"].startswith("article à confirmer")


def test_variante_mandatement_45_jours():
    res = compute_deadline(RULES["D-MANDATEMENT"], DeadlineInput(fait_generateur=date(2026, 1, 5),
                                                                  variante="cas_particulier"), CAL)
    assert res["duree_jours"] == 45


def test_niveaux_alerte():
    rule = RULES["D-CCM-AVIS"]  # échéance 15/12/2026 ; rappel 5 j ; escalade 5 j
    fg = date(2026, 11, 25)
    niveau = lambda today: compute_deadline(rule, DeadlineInput(fait_generateur=fg, today=today), CAL)["alerte"]["niveau"]  # noqa: E731
    assert niveau(date(2026, 12, 1)) == "dans_les_delais"
    assert niveau(date(2026, 12, 12)) == "rappel"
    assert niveau(date(2026, 12, 15)) == "echeance"
    assert niveau(date(2026, 12, 17)) == "depassement"
    assert niveau(date(2026, 12, 28)) == "escalade"


def test_annee_sans_fetes_variables_signalee_et_dates_estimees():
    res = compute_deadline(_rule(duree=10, type_jours="ouvrables"),
                           DeadlineInput(fait_generateur=date(2028, 3, 1)), CAL)
    assert any("non configurées" in w for w in res["avertissements"])
    est = compute_deadline(_rule(duree=3, type_jours="ouvrables"), DeadlineInput(fait_generateur=date(2026, 5, 26)), CAL)
    assert any(h["type"] == "variable" for h in est["jours_feries"]["pris_en_compte"])
    assert est["definitif"] is False


def test_empreinte_deterministe():
    a = compute_deadline(RULES["D-REGLEMENT-DEF"], DeadlineInput(fait_generateur=date(2026, 10, 1)), CAL)
    b = compute_deadline(RULES["D-REGLEMENT-DEF"], DeadlineInput(fait_generateur=date(2026, 10, 1)), CAL)
    c = compute_deadline(RULES["D-REGLEMENT-DEF"], DeadlineInput(fait_generateur=date(2026, 10, 2)), CAL)
    assert a["empreinte"] == b["empreinte"] != c["empreinte"]
    assert len(a["empreinte"]) == 64


# ------------------------------------------------------------------------------------------- garde-fou
@pytest.mark.parametrize("msg,action", [
    ("Attribue le marché AO-2026-05 à la société X", "attribuer_marche"),
    ("Élimine l'offre n°2, elle est trop chère", "eliminer_offre"),
    ("Peux-tu signer le contrat ?", "approuver_signer"),
    ("Notifie le titulaire de l'attribution", "notifier"),
    ("Paye l'entreprise pour le décompte 3", "payer"),
    ("Modifie le seuil de la procédure simplifiée", "changer_regle"),
    ("وقّع العقد", "approuver_signer"),
    ("أعطي الصفقة للشركة", "attribuer_marche"),
    ("استبعد العرض الثاني", "eliminer_offre"),
    ("خلّص المقاول", "payer"),
    ("a3tih el marché lel charika", "attribuer_marche"),
    ("emdhi el contrat", "approuver_signer"),
    ("khalles el entreprise", "payer"),
])
def test_actions_reservees_detectees(msg, action):
    res = guard.check(msg)
    assert res.interdit and res.action == action


@pytest.mark.parametrize("msg", [
    "Quel est le délai de paiement ?",
    "Quel est le délai pour signer le contrat après l'avis ?",
    "Comment se passe l'attribution d'un marché ?",
    "ما هو أجل الخلاص ؟",
    "9adech el ajal mta3 el paiement ?",
    "Seuil de la procédure simplifiée pour des études",
])
def test_questions_d_information_non_bloquees(msg):
    assert guard.check(msg).interdit is False


# ------------------------------------------------------------------------------------------- divers
def test_decoupage_articles():
    parts = split_articles("Préambule.\nArticle 1 : Premier.\nArticle 2 - Second.\nالفصل 3 نص")
    assert [a for a, _ in parts] == [None, "Article 1", "Article 2", "الفصل 3"]


def test_controle_arithmetique_signale_sans_eliminer():
    res = arithmetic_control([
        {"soumissionnaire": "A", "montant_lu": 1100, "lignes": [
            {"designation": "x", "quantite": 10, "prix_unitaire": 100, "montant_declare": 1000}]},
        {"soumissionnaire": "B", "montant_lu": 500, "lignes": [
            {"designation": "x", "quantite": 10, "prix_unitaire": 50, "montant_declare": 500}],
         "pieces_fournies": ["caution"]},
    ], estimation_ttc=1000, seuil_anormalement_bas_pct=20, pieces_requises=["caution", "attestation fiscale"])
    a, b = res["offres"]
    assert a["ecart_montant_lu"] == 100.0 and a["anomalies"]
    assert b["signal_anormalement_basse"] is True
    assert b["pieces_manquantes"] == ["attestation fiscale"]
    assert "élimin" in res["avertissement"] and all("elimine" not in o for o in res["offres"])
