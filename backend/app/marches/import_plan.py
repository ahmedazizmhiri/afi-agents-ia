"""Import du plan prévisionnel annuel de passation (fichier YAML privé, hors dépôt public).

Usage :  python -m app.marches.import_plan data/private/plan_2026.yaml [--base sqlite:///…]

Le fichier réel reste dans `backend/data/private/` (ignoré par git). Format attendu (exemple fictif dans
`backend/tests/data/plan_fictif.yaml`) :

    annee: 2026
    intitule: "Plan prévisionnel de passation 2026"
    source: "Plan prévisionnel — mise à jour de septembre"
    cout_unite: kdt            # coûts en milliers de dinars (ou dt)
    cout_total: 1234           # facultatif : contrôlé contre la somme des lignes
    lignes:
      - numero: 1
        objet: "Travaux d'aménagement de la zone X"
        cout_estime: 1000
        delai_execution_jours: 360
        mode: appel_offres
        procedure: normale     # ou simplifiee
        financement: "AFI"
        marche_ref: AO-2026-01 # facultatif : lien avec un marché suivi
        jalons: {cahier_charges: "2026-02", lancement: "2026-03", …, demarrage: "2026-07"}

L'import REMPLACE les lignes de la même année (y compris les lignes de démonstration). L'avancement saisi et le
lien avec un marché sont repris pour les lignes dont le numéro et l'objet sont inchangés ; les autres sont
signalés dans le rapport (les saisies restent dans le journal d'audit, action `plan.jalon`). Il est journalisé.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..core import audit
from .models import Marche, PlanLigne
from .plan import load_yaml, parse_plan  # noqa: F401  (parse_plan réexporté)


@dataclass
class RapportPlan:
    annee: int
    lignes: int = 0
    remplacees: int = 0
    liees: list[str] = field(default_factory=list)
    liens_introuvables: list[str] = field(default_factory=list)
    anomalies: list[str] = field(default_factory=list)
    cout_total_dt: float = 0.0
    avancement_repris: int = 0
    avancement_non_repris: list[int] = field(default_factory=list)

    def texte(self) -> str:
        cout = f"{self.cout_total_dt:,.0f}".replace(",", " ")
        out = [f"Plan {self.annee} : {self.lignes} ligne(s) importée(s) ({self.remplacees} remplacée(s)), "
               f"coût total {cout} DT."]
        if self.liees:
            out.append(f"Lignes liées à un marché : {', '.join(self.liees)}")
        if self.liens_introuvables:
            out.append(f"Marchés introuvables (lien ignoré) : {', '.join(self.liens_introuvables)}")
        if self.avancement_repris:
            out.append(f"Avancement repris pour {self.avancement_repris} ligne(s) inchangée(s).")
        if self.avancement_non_repris:
            nums = ", ".join(str(n) for n in self.avancement_non_repris)
            out.append(f"Avancement NON repris (numéro ou objet modifié) : ligne(s) {nums}. Les saisies restent "
                       "dans le journal d'audit (plan.jalon) : les ressaisir sur la bonne ligne.")
        if self.anomalies:
            out.append("Anomalies à faire confirmer :")
            out.extend(f"- {a}" for a in self.anomalies)
        return "\n".join(out)


def importer(db: Session, plan: dict[str, Any], *, par: str = "import-plan", source: str | None = None,
             demo: bool = False) -> RapportPlan:
    """Écrit un plan déjà validé par `parse_plan` (remplace les lignes de la même année)."""
    rapport = RapportPlan(annee=plan["annee"], anomalies=list(plan["anomalies"]),
                          cout_total_dt=plan["cout_total_dt"])
    # Avancement et lien des lignes existantes, copiés avant suppression. Ils ne sont repris que si le numéro ET
    # l'objet sont inchangés : un plan révisé peut renuméroter ses lignes.
    anciens: dict[tuple[int, str], tuple[str, int | None]] = {}
    for o in db.execute(select(PlanLigne).where(PlanLigne.annee == plan["annee"])).scalars().all():
        anciens[(o.numero, (o.objet or "").strip())] = (o.jalons_realises_json or "{}", o.marche_id)
    rapport.remplacees = len(anciens)
    if anciens:
        db.execute(delete(PlanLigne).where(PlanLigne.annee == plan["annee"]))
    for x in plan["lignes"]:
        marche_id = None
        realises, ancien_lien = anciens.pop((x["numero"], str(x["objet"]).strip()), ("{}", None))
        if json.loads(realises or "{}"):
            rapport.avancement_repris += 1
        if not x.get("marche_ref") and ancien_lien is not None and db.get(Marche, ancien_lien) is not None:
            marche_id = ancien_lien  # lien posé dans l'outil (POST /plan/{id}/marche), le fichier n'en donne pas
        if x.get("marche_ref"):
            m = db.execute(select(Marche).where(Marche.reference == str(x["marche_ref"]).upper())).scalar_one_or_none()
            if m is None:
                rapport.liens_introuvables.append(str(x["marche_ref"]))
            else:
                marche_id = m.id
                rapport.liees.append(f"{x['numero']}→{m.reference}")
        db.add(PlanLigne(
            annee=plan["annee"], numero=x["numero"], objet=x["objet"], cout_estime_dt=x["cout_estime_dt"],
            delai_execution_jours=x["delai_execution_jours"], mode_passation=x["mode_passation"],
            procedure=x["procedure"], financement=x["financement"], jalons_prevus_json=json.dumps(x["jalons"]),
            jalons_realises_json=realises or "{}", marche_id=marche_id, source=source or plan.get("source"),
            anomalies_json=json.dumps(x["anomalies"], ensure_ascii=False), demo=demo,
        ))
        rapport.lignes += 1
    rapport.avancement_non_repris = sorted(num for (num, _), (r, _) in anciens.items() if json.loads(r or "{}"))
    db.flush()
    # Agrégats seulement dans le journal : pas d'objet de marché ni de montant par ligne.
    audit.append(db, actor=par, role="systeme", module="marches", action="plan.import",
                 object_type="plan", object_id=str(plan["annee"]),
                 details={"lignes": rapport.lignes, "remplacees": rapport.remplacees,
                          "anomalies": len(rapport.anomalies), "avancement_repris": rapport.avancement_repris,
                          "avancement_non_repris": len(rapport.avancement_non_repris), "demo": demo},
                 commit=False)
    db.commit()
    return rapport


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Importe le plan prévisionnel de passation (YAML privé).")
    ap.add_argument("fichier", type=Path)
    ap.add_argument("--base", help="URL SQLAlchemy de la base cible (défaut : configuration courante)")
    ap.add_argument("--controle", action="store_true", help="Valide le fichier sans rien écrire")
    args = ap.parse_args(argv)

    if not args.fichier.is_file():
        print(f"Fichier introuvable : {args.fichier}", file=sys.stderr)
        return 2
    plan = load_yaml(args.fichier)
    if args.controle:
        print(f"Plan {plan['annee']} valide : {len(plan['lignes'])} ligne(s), {len(plan['anomalies'])} anomalie(s).")
        for a in plan["anomalies"]:
            print(f"- {a}")
        return 0

    from ..core import db as core_db
    from ..core.config import get_settings

    url = args.base or get_settings().database_url
    core_db.configure(url)
    core_db.create_all()
    with core_db.session() as s:
        rapport = importer(s, plan, source=plan.get("source") or args.fichier.name)
    print(f"Base : {url}")
    print(rapport.texte())
    return 0


__all__ = ["RapportPlan", "importer", "main", "parse_plan"]

if __name__ == "__main__":
    sys.exit(main())
