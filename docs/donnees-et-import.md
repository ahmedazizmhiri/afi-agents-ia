# Données et import du référentiel AFI

## Ce qui est livré

Les données livrées sont **fictives et signalées comme telles** : `demo = true` en base, bandeau dans
l'interface, mention dans les réponses et dans les rapports PDF.

| Domaine | Contenu de démonstration |
|---|---|
| Gouvernorats | Les 24 gouvernorats, avec leurs noms en français, arabe et anglais et leurs variantes dialectales. Les groupes de développement régional sont **fictifs** |
| Zones | 14 zones nommées « ZI Démo … », avec secteurs autorisés, activités interdites et distances aux commodités |
| Lots | 62 lots : 34 disponibles, 14 réservés, 6 aux enchères, 8 vendus (occupants qui illustrent le voisinage) |
| Procédures | Les 8 procédures AFI. Les champs non connus sont laissés vides **exprès** : Dalila répond alors « non disponible » |
| Incitations | Taux fictifs par groupe (`INCITATIONS_DEMO` dans `dalila/tools.py`), à remplacer par les textes en vigueur |
| Marchés | Marchés, événements et règles de démonstration ; articles « à confirmer » |

## Tables

Dalila :

- référentiel : `gouvernorats`, `zones`, `commodites`, `zone_commodites`, `activites`, `zone_activites`, `lots`,
  `procedures_afi`, `organismes` ;
- exploitation : `chatbot_sources`, `chatbot_sources_versions`, `chatbot_connaissances`, `chatbot_logs`,
  `chatbot_sessions`, `chatbot_apprentissage`, `ontologie_libelles`, `chatbot_etudes`.

Marchés publics : `marches`, `marches_evenements`, `marches_projets`, `marches_validations_humaines`,
`marches_regles_validations`, `marches_calculs`, `juridique_documents`, `juridique_passages`.

Transverse : `audit_journal`.

## Remplacer la démo par les données réelles

Le fichier **afi.sql**, les fichiers Excel de suivi et les cahiers des charges **ne doivent jamais être versionnés**.
Le `.gitignore` exclut `*.sql`, `*.xlsx` et `data/private/`. Les placer dans `backend/data/private/`.

1. Restaurer afi.sql dans MariaDB et renseigner `AFI_DATABASE_URL=mysql+pymysql://…`.
2. Écrire les vues ou le script de correspondance entre les tables d'afi.sql et les tables ci-dessus. Le plus
   important : `zones` (nom officiel, coordonnées, gouvernorat), `lots` (référence, superficie, prix au m²,
   statut), `zone_activites` (cahier des charges) et `procedures_afi` (fiches officielles, avec source et lien).
3. Passer `AFI_DEMO_MODE=false`. Les mentions de démonstration disparaissent, et la source citée devient
   « Référentiel AFI ».
4. Enregistrer les sources officielles (pages et PDF de l'AFI, de l'APII, de la FIPA) avec
   `POST /api/dalila/sources`, puis planifier `python -m app.dalila.sources` chaque semaine (cron ou tâche
   Windows).
5. Lancer `pytest` : les tests d'exactitude comparent chaque chiffre affiché à la base, quelle qu'elle soit.

Les coordonnées des lots ne figurent pas dans la démo : la carte les place de façon **indicative** autour du
centre de la zone et le dit. Si afi.sql contient des géométries de lots, les exposer dans `GET /api/dalila/zones/{id}/lots`.
