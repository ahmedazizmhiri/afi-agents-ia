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
`marches_regles_validations`, `marches_calculs`, `marches_plan_lignes`, `juridique_documents`,
`juridique_passages`.

Transverse : `audit_journal`.

## Importer le référentiel réel (afi.sql)

Le fichier **afi.sql**, les fichiers Excel de suivi, les cahiers des charges et le plan prévisionnel **ne doivent
jamais être versionnés**. Le `.gitignore` exclut `*.sql`, `*.xlsx` et tout dossier `data/private/`. Les placer dans
`backend/data/private/`.

L'import lit directement l'export phpMyAdmin, sans serveur MariaDB (`app/core/sqldump.py` lit les instructions
`CREATE TABLE` et `INSERT` ; rien n'est exécuté) :

```bash
cd backend
python -m app.dalila.import_afi data/private/afi.sql                       # base définie par AFI_DATABASE_URL
python -m app.dalila.import_afi data/private/afi.sql --base sqlite:///var/afi_reel.db   # base d'essai
```

L'import remplace le référentiel de Dalila (zones, lots, commodités, procédures, fiches de connaissance, sources) et
garde le reste (journaux, apprentissage, marchés). Il écrit un rapport dans `var/import_afi_rapport.json` :
compteurs, anomalies à vérifier et hypothèses de correspondance. Redémarrer ensuite le serveur.

Il n'est plus nécessaire de passer `AFI_DEMO_MODE=false` pour retirer les mentions de démonstration : elles
dépendent de la provenance des données (`zones.demo`). `AFI_DEMO_MODE` ne règle plus que l'authentification de
démonstration et la documentation interactive de l'API.

### Ce qui est repris

| Table d'afi.sql | Devient | Règle |
|---|---|---|
| `zones` | `zones` | Nom (casse homogène), nom arabe, gouvernorat (`gouv_id`), coordonnées, superficie, prix unitaire, appartenance au développement régional (`zone_devReg`). Publiée si `zone_show = 1` et coordonnées en Tunisie |
| `lots` | `lots` | Référence `code_zone-numéro`, numéro, superficie, prix au m² de la zone, statut (voir plus bas) |
| `lots_kml` | `zones.geometrie`, `lots.geometrie` | Contours GeoJSON ; un numéro de lot vide désigne le contour de la zone |
| `zone_commodites` | `zone_commodites` | Distances (aéroport, port, gare, autoroute) et capacités des réseaux (électricité, eau, gaz, téléphone) |
| `chatbot_connaissances` | `chatbot_connaissances`, `procedures_afi` | Fiches actives ; les fiches de procédure alimentent les 8 procédures (conditions, pièces, frais, lieu de dépôt, source et lien) |
| `chatbot_sources` | `chatbot_sources` | Pages web publiques (une par URL), avec leur contenu pour les extraits cités |

### Ce qui n'est pas repris

- **Acquéreurs et projets** (`LOT_PROMOTEUR`, `LOT_PROJET`, références de contrat) : ils servent seulement à
  savoir qu'un lot est vendu.
- **Questions des visiteurs** (`chatbot_logs`) et besoins exprimés (`chatbot_besoins`) : données personnelles.
- Groupements de maintenance (GMG), statut foncier (OTC) et services de proximité (`zone_services`) : non
  utilisés par Dalila pour l'instant.

### Correspondances à confirmer par l'AFI

Ces codes ne sont pas documentés dans l'export. Ils ont été déduits des données. Le décompte des lots disponibles
qui en résulte est identique à celui de l'ancien assistant de l'AFI.

| Champ | Lecture retenue |
|---|---|
| `zones.gouv_id` | 1 Tunis, 2 Ariana, 3 Ben Arous, 4 Manouba, puis l'ordre alphabétique (5 Béja … 24 Zaghouan) |
| `LOT_ETAPE`, `LOT_NATURE` | Étape 1 et nature 1 (lot industriel) : « disponible » ; étape 2 : « réservé » (attribué sans contrat) ; étapes 3-4, acquéreur ou contrat : « vendu » ; le reste : « indisponible » |
| Étape 1 avec acquéreur inscrit | 140 lots proposés à la vente portent un nom d'acquéreur : ils restent « disponibles » (lots repris et remis en vente ?) |
| `zones.prixunitaire` | Prix au m² de tous les lots de la zone ; 0 = non communiqué ; une valeur de 1 000 DT/m² ou plus est écartée et signalée |
| `zone_commodites.com_id` | 1 aéroport, 2 port, 3 gare, 4 autoroute, 6 électricité (kVA/ha), 7 eau (m³/j/ha), 8 gaz (bar), 11 téléphone (paires) |
| `zone_devReg` | 1 = zone de développement régional |

### Avantages à l'investissement

Le référentiel indique, pour chaque zone, si elle relève du développement régional. Dalila le dit, zone par zone,
avec la source publique de TIA (« Zones industrielles et parcs technologiques »). **Elle ne calcule plus d'aide
chiffrée** sur les données réelles : l'ancien assistant appliquait une aide de 85 % plafonnée à 1 000 000 DT et
des frais de piquetage, mais aucune source de ces chiffres n'a été trouvée dans l'export. Le taux et le plafond
officiels, avec leur texte de référence, restent à fournir par l'AFI ou l'APII.

### Résultat sur l'export reçu (décembre 2026)

| Élément | Nombre |
|---|---|
| Zones | 185, dont 50 publiées |
| Lots | 6 443 : 894 disponibles, 280 réservés, 4 792 vendus, 477 indisponibles |
| Lots avec contour | 4 199 ; seules 3 des 50 zones publiées ont un contour de zone |
| Procédures renseignées par les fiches de l'AFI | 8 |
| Fiches de connaissance, sources | 85, 150 |
| Anomalies signalées | 5 : un prix unitaire invraisemblable, 21 lots rattachés à 4 zones absentes de la table `zones` |

Les cahiers des charges (activités autorisées par zone) ne sont pas dans l'export. Dalila répond donc que les
activités autorisées sont « à confirmer auprès de l'AFI », au lieu de supposer qu'une activité est permise ou
interdite.

### Rejeu des questions réelles

Les 214 questions de `chatbot_logs` ont été rejouées **en local** sur le référentiel importé (les questions
elles-mêmes ne quittent pas le poste et ne sont pas dans le dépôt). Résultat :

| | Questions | Comprises |
|---|---|---|
| Français | 187 | 155 |
| Arabe | 24 | 24 |
| Tunisien | 3 | 3 |
| **Total** | **214** | **182 (85,0 %)** |

Les questions restantes sont surtout hors sujet ou des réponses isolées à l'ancien formulaire (tranche d'emplois,
« peu importe »). Un premier rejeu en comptait 183 : l'une d'elles, un nombre seul sans unité ni contexte,
recevait une fiche d'information sans rapport ; Dalila demande désormais de reformuler. Le taux perd une
question, mais la réponse est juste. Ce rejeu a conduit à ajouter : la liste des zones (boutons « Zones disponibles ? » et « Prix des
lots ? » de l'ancien assistant), la recherche en « zone subventionnée », la présentation de l'AFI, le numéro de lot
cité avec le nom de sa zone et la tolérance aux transcriptions approximatives des noms de zones.

### Tests

`tests/data/afi_mini.sql` est un export **fictif** (codes de zone 9000xx, noms et acquéreurs inventés) qui
reproduit la structure de la base de l'AFI. `tests/test_dalila_import.py` vérifie la lecture de l'export, les
correspondances, l'absence de données personnelles après import, les réponses de Dalila et l'API de la carte sur
ces données.

### Après l'import

1. Faire confirmer par l'AFI les correspondances ci-dessus et traiter les anomalies du rapport.
2. Ajouter les cahiers des charges des zones (table `zone_activites`) pour que Dalila puisse dire si une activité
   est autorisée.
3. Enregistrer d'autres sources officielles (AFI, APII, FIPA) avec `POST /api/dalila/sources`, puis planifier
   `python -m app.dalila.sources` chaque semaine (cron ou tâche Windows).
4. Lancer `pytest` : les tests d'exactitude comparent chaque chiffre affiché à la base.

## Importer le plan prévisionnel de passation

Le plan prévisionnel annuel de l'AFI est une donnée interne : comme afi.sql, il reste dans `backend/data/private/`
et n'est jamais versionné. Le plan 2026 a été reçu en PDF ; il a été transcrit à la main dans
`data/private/plan_2026.yaml`. Cette transcription est à faire relire par la direction des marchés.

```bash
cd backend
python -m app.marches.import_plan data/private/plan_2026.yaml --controle   # vérifie le fichier, n'écrit rien
python -m app.marches.import_plan data/private/plan_2026.yaml              # base définie par AFI_DATABASE_URL
python -m app.marches.import_plan data/private/plan_2026.yaml --base sqlite:///var/afi_reel.db
```

L'import remplace les lignes de l'année du fichier ; les autres années ne changent pas. Pour un plan révisé,
l'avancement saisi et le lien avec un marché sont repris sur les lignes dont le numéro et l'objet sont inchangés.
Les autres lignes qui avaient un avancement sont listées dans le rapport, pour être ressaisies (les saisies
restent dans le journal d'audit, action `plan.jalon`). L'import est journalisé (`plan.import`, avec des
compteurs seulement).

### Format du fichier

```yaml
annee: 2031
intitule: "Plan prévisionnel de passation 2031"
source: "Plan transmis par la direction des marchés"
cout_unite: kdt            # kdt (milliers de dinars) ou dt
cout_total: 1430           # total du document ; l'import vérifie qu'il égale la somme des lignes
lignes:
  - numero: 1
    objet: "Objet du marché (français ou arabe)"
    cout_estime: 1000
    delai_execution_jours: 300
    mode: appel_offres
    procedure: normale
    financement: "AFI"
    marche_ref: AO-2031-01   # facultatif : marché déjà suivi dans l'outil
    jalons: {cahier_charges: "2030-09", lancement: "2030-10", ouverture_offres: "2030-11",
             commission_achats: "2030-11", transmission_commission: "2030-12", avis_commission: "2031-01",
             publication_resultats: "2031-01", notification: "2031-02", demarrage: "2031-03"}
```

Les neuf jalons sont ceux du plan de l'AFI : préparation du cahier des charges, lancement, ouverture des offres,
travaux de la commission des achats, transmission à la commission de contrôle, avis de la commission, publication
des résultats, notification, démarrage de l'exécution. Ils sont prévus **au mois près**.

L'import refuse un fichier dont l'année, un numéro de ligne, un jalon ou un mois est invalide. Il signale sans
bloquer :

- un total déclaré différent de la somme des lignes ;
- des jalons dans un ordre incohérent (par exemple une notification prévue après le démarrage), qui sont
  probablement des erreurs de saisie à confirmer ;
- un `marche_ref` qui ne correspond à aucun marché suivi : le lien est ignoré.

### Avancement et glissement

L'avancement d'une ligne vient de trois sources, de la plus forte à la plus faible :

1. une date saisie par la passation, avec la pièce qui la justifie (`POST /api/marches/plan/{id}/jalons`) ;
2. le marché lié (`POST /api/marches/plan/{id}/marche`) : ses événements datent les jalons (publication,
   ouverture des plis, dossier complet transmis à la commission, avis de la commission, ordre de service de
   commencement), et sa phase actuelle implique que les jalons précédents sont atteints ;
3. un jalon atteint implique que les jalons précédents le sont aussi.

Le **glissement** est l'écart entre la date du jour et le dernier jour du mois prévu pour le plus ancien jalon
échu et non atteint. Une ligne sans aucun avancement enregistré est classée **« à renseigner »**, jamais « en
retard » : l'outil ne sait pas si le marché a avancé hors de l'outil. Une ligne liée à un marché que
l'utilisateur ne voit pas n'en tire aucun avancement, et l'écran l'indique (« hors de votre périmètre »).

### Résultat sur le plan 2026 reçu (décembre 2026)

| Élément | Valeur |
|---|---|
| Lignes | 26, pour un coût estimé total de 61,2 millions de dinars (égal au total du document) |
| Anomalies signalées | 1 : une ligne prévoit la notification après le démarrage de l'exécution |
| État au 10 décembre 2026 | 26 lignes « à renseigner » : aucun avancement n'est encore enregistré ni lié |

Choix de transcription, à confirmer : quand un jalon cite deux mois, le second est retenu ; une faute de frappe
sur un nom de mois a été corrigée ; trois lignes dont la colonne « mode » contient un libellé budgétaire ont un
mode laissé vide.

### Tests

`tests/data/plan_fictif.yaml` est un plan **fictif** (année 2031, objets inventés, total volontairement faux,
lien vers un marché inexistant, ordre de jalons incohérent). `tests/test_marches_plan_penalites.py` vérifie la
lecture, l'import, les statuts, l'avancement déduit d'un marché, le RBAC et les assistants. Les données de
démonstration contiennent six lignes fictives, dont quatre liées aux marchés de démonstration.
