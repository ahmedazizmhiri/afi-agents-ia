"""Évaluation assistée : contrôles arithmétiques, pièces manquantes, offres potentiellement anormalement basses.

L'assistant SIGNALE ; il n'élimine jamais une offre et ne classe pas les soumissionnaires à la place de la
commission. La méthodologie publiée dans le dossier reste la seule référence.
"""
from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal
from typing import Any

MILLIME = Decimal("0.001")


def _d(x: Any) -> Decimal:
    return Decimal(str(x))


def arithmetic_control(offres: list[dict[str, Any]], *, estimation_ttc: float | None,
                       seuil_anormalement_bas_pct: float, tolerance_dt: float = 0.001,
                       pieces_requises: list[str] | None = None) -> dict[str, Any]:
    tol = _d(tolerance_dt)
    results = []
    for offre in offres:
        nom = str(offre.get("soumissionnaire", "?"))
        anomalies: list[str] = []
        total = Decimal("0")
        lignes_out = []
        for i, ligne in enumerate(offre.get("lignes", []), start=1):
            q, pu = _d(ligne.get("quantite", 0)), _d(ligne.get("prix_unitaire", 0))
            calc = (q * pu).quantize(MILLIME, rounding=ROUND_HALF_UP)
            total += calc
            declare = ligne.get("montant_declare")
            ecart = None
            if declare is not None:
                ecart = (_d(declare) - calc).quantize(MILLIME)
                if abs(ecart) > tol:
                    anomalies.append(f"Ligne {i} ({ligne.get('designation', '')}) : montant déclaré "
                                     f"{_d(declare)} ≠ quantité × prix unitaire = {calc} (écart {ecart}).")
            lignes_out.append({"ligne": i, "designation": ligne.get("designation"), "montant_recalcule": float(calc),
                               "montant_declare": declare, "ecart": float(ecart) if ecart is not None else None})
        total = total.quantize(MILLIME)
        lu = offre.get("montant_lu")
        ecart_total = None
        if lu is not None:
            ecart_total = (_d(lu) - total).quantize(MILLIME)
            if abs(ecart_total) > tol:
                anomalies.append(f"Montant lu en séance {_d(lu)} ≠ total recalculé {total} (écart {ecart_total}).")
        ecart_estimation_pct = None
        signal_aob = False
        if estimation_ttc:
            ecart_estimation_pct = float(((total - _d(estimation_ttc)) / _d(estimation_ttc) * 100).quantize(
                Decimal("0.01"), rounding=ROUND_HALF_UP))
            if ecart_estimation_pct <= -abs(seuil_anormalement_bas_pct):
                signal_aob = True
                anomalies.append(
                    f"Offre inférieure de {abs(ecart_estimation_pct)} % à l'estimation (seuil d'alerte indicatif "
                    f"{seuil_anormalement_bas_pct} %) : potentiellement anormalement basse — justification à demander "
                    "par la commission.")
        manquantes = []
        if pieces_requises:
            fournies = {p.strip().lower() for p in offre.get("pieces_fournies", [])}
            manquantes = [p for p in pieces_requises if p.strip().lower() not in fournies]
            if manquantes:
                anomalies.append("Pièces non trouvées dans la liste fournie : " + ", ".join(manquantes)
                                 + " (à vérifier par la commission).")
        results.append({
            "soumissionnaire": nom,
            "total_recalcule": float(total),
            "montant_lu": lu,
            "ecart_montant_lu": float(ecart_total) if ecart_total is not None else None,
            "ecart_estimation_pct": ecart_estimation_pct,
            "signal_anormalement_basse": signal_aob,
            "pieces_manquantes": manquantes,
            "anomalies": anomalies,
            "lignes": lignes_out,
            "statut": "signalements à examiner par la commission" if anomalies else "aucune anomalie arithmétique",
        })
    return {
        "offres": results,
        "parametres": {"estimation_ttc": estimation_ttc, "seuil_anormalement_bas_pct": seuil_anormalement_bas_pct,
                       "tolerance_dt": tolerance_dt, "categorie_parametre": "indicatif — à valider"},
        "avertissement": ("Aucune offre n'est éliminée ni classée par l'assistant. Les signalements sont soumis à la "
                          "commission d'évaluation, qui applique strictement la méthodologie publiée."),
        "decision": "Aide à la décision — Décision = humain habilité.",
    }
