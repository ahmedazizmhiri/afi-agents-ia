# Critères de recette et tests associés

Pour lancer les tests : `cd backend && .venv\Scripts\python -m pytest -q`. Résultat : 122 tests, durée inférieure
à 15 secondes, sans LLM ni réseau.

## Dalila

| Critère (cahier de conception) | Test |
|---|---|
| Contrat `POST /carte/chatbot` (message, log_id, source, action, balises) | `test_dalila_api.py::test_contrat_carte_chatbot` |
| Question de plus de 500 caractères : refus poli | `test_message_trop_long_refuse_poliment` |
| Fonctionne sans LLM | `test_sans_llm_repond_de_facon_deterministe` |
| Temps de réponse inférieur ou égal à 35 s | `test_temps_de_reponse` (en pratique moins de 100 ms) |
| 100 % de chiffres exacts | `test_prix_et_surfaces_exacts` : chaque surface, prix au m² et total affiché est comparé à la base |
| Mêmes chiffres dans les 8 langues | `test_memes_chiffres_dans_les_8_langues` : même question en fr, en, ar, tn, dz, ly, de et tr, mêmes lots et mêmes valeurs |
| Détection des langues, des dialectes et de l'arabizi | `test_dalila_lang_nlu.py::test_detection_langues_et_dialectes` (9 cas) et `test_code_switching…` |
| Arabe de droite à gauche ; dialecte lu en arabe standard, avec mention | `test_arabe_affiche_de_droite_a_gauche_et_dialecte_lu_en_arabe_standard` |
| Noms de zones jamais traduits | `test_les_noms_de_zones_ne_sont_jamais_traduits` |
| Mémoire de conversation (relance) | `test_relance_reprend_les_criteres` |
| 8 procédures : conditions, pièces, frais, lieu, source, lien ; inconnu explicite | `test_8_procedures_avec_inconnu_explicite` (8 cas) |
| Compatibilité, voisinage et alternatives | `test_compatibilite_et_alternatives` |
| Avantages : estimation expliquée | `test_avantages_estimation_explicable` |
| URL piégée : donnée, jamais consigne ; dernière copie valide conservée | `test_url_piegee_donnee_jamais_consigne` |
| URL donnée par un visiteur jamais lue ; adresses internes refusées | `test_url_fournie_par_un_visiteur_jamais_lue`, `test_adresses_internes_refusees` |
| Données personnelles masquées et exclues de l'apprentissage | `test_donnees_personnelles_masquees_et_exclues_de_l_apprentissage` |
| Apprentissage : conversations distinctes, contrôles, publication, annulation, audit | `test_apprentissage_exige_plusieurs_conversations_distinctes_et_s_annule` |
| Jamais apprendre un prix, une disponibilité ou une règle | `test_jamais_apprendre_un_prix_ou_une_regle` |
| Non-régression multilingue (30 cas) | `test_jeu_de_non_regression_complet` |
| Ontologie valide (Turtle), cohérente (OWL RL), interrogeable en SPARQL en lecture seule | `test_ontologie_valide_et_interrogeable` |
| Étude de projet en 10 questions, rapport PDF, pas de traversée de chemin | `test_etude_de_projet_10_questions_et_pdf`, `test_etude_annulable` |
| Accès réservés (sources, apprentissage) | `test_sources_reservees_aux_agents`, `test_apprentissage_reserve_aux_agents_afi` |

### Supervision de Dalila

Fichier : `test_dalila_supervision.py`.

| Critère | Test |
|---|---|
| Page servie, identité et permissions du compte connecté (`/api/me`) | `test_page_et_identite` |
| Refus pour les rôles sans habilitation (403) et sans jeton (401) | `test_supervision_refusee_aux_autres_roles` |
| Concepts proposés avec un libellé lisible, groupés par famille | `test_catalogue_des_concepts_lisible` |
| Lancer les contrôles ne publie jamais rien | `test_apercu_des_controles_sans_publication` |
| Fiche d'une source, désactivation, relecture, versions conservées, journalisation | `test_source_detail_activation_et_relecture` |
| Statistiques par langue et par dialecte | `test_statistiques_par_langue` |

## Marchés publics

Les fichiers sont `test_marches_engines.py` (48 tests) et `test_marches_api.py` (19 tests). Ils couvrent :

- les seuils et leurs bornes ;
- les délais en jours calendaires ou ouvrés, avec jours fériés, suspensions, prorogations et interruptions ;
- le refus des actions interdites en français, en arabe et en tunisien ;
- le RBAC par direction et par niveau de confidentialité ;
- la citation article, version et lien, ou « à confirmer » ;
- la gouvernance des règles (validation par le juriste) ;
- l'injection dans un document importé ;
- l'intégrité du journal d'audit.

## Vérification de l'interface

La carte et le widget ont été pilotés dans Chrome sans interface, en bureau (1440 px) et en mobile (390 px).
Les parcours vérifiés :

- recherche, puis clic sur un lot, puis ouverture de sa fiche sur la carte ;
- question en arabe, affichée de droite à gauche ;
- procédure en tunisien ;
- étude complète jusqu'au lien PDF ;
- sur mobile, absence de défilement horizontal.

L'écran de supervision a été vérifié de la même façon, en bureau et en mobile :

- un compte acheteur reçoit le message « accès refusé » ;
- le tableau de bord affiche les indicateurs et la compréhension par langue ;
- le terme inconnu « hangar » est rattaché au secteur Logistique, contrôlé puis publié. Dalila comprend ensuite « nheb hangar fi sfax » ;
- les questions incomprises s'affichent anonymisées ;
- l'ontologie reste cohérente et la requête SPARQL retrouve le libellé appris ;
- la vérification de la chaîne du journal est conforme.

Aucune erreur JavaScript n'a été relevée.
