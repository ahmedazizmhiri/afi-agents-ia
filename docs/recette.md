# Critères de recette et tests associés

Pour lancer les tests : `cd backend && .venv\Scripts\python -m pytest -q`. Résultat : 441 tests, durée inférieure
à 25 secondes, sans réseau. Les tests de l'agent IA utilisent un modèle simulé (scripté) : ils vérifient
l'orchestration et les garde-fous, pas la qualité d'un modèle réel. Le test d'aller-retour avec les vrais modèles vocaux est ignoré, sauf si
`AFI_TEST_MODELES_VOIX` désigne le dossier produit par `python -m app.dalila.voice telecharger`.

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
| Gabarits complets dans les 11 variantes, mêmes champs que le français | `test_dalila_langues.py::test_chaque_variante_definit_toutes_les_cles`, `test_memes_champs_que_le_francais` (11 cas chacun) |
| Variantes arabes sans phrase en écriture latine ; algérien et libyen sans repli sur le tunisien | `test_variantes_arabes_sans_phrase_latine`, `test_dialectes_algerien_et_libyen_ne_passent_pas_par_le_tunisien` |
| Secteurs, gouvernorats et organismes dans la langue de la réponse ; texte d'organisme modifié en base jamais remplacé par une traduction périmée | `test_reponse_arabe_avec_noms_et_ponctuation_arabes`, `test_secteur_dans_la_langue_de_la_reponse`, `test_organismes_dans_la_langue_de_la_reponse`, `test_traduction_d_organisme_seulement_pour_le_texte_relu` |
| Aucune phrase de repli (français, anglais, tunisien) en allemand, turc, algérien et libyen ; lecture vocale d'un dialecte avec les noms arabes | `test_pas_de_phrase_de_repli`, `test_lecture_vocale_du_dialecte_avec_noms_arabes` |
| Mémoire de conversation (relance) ; un lieu nouveau remplace l'ancien, les autres critères sont repris | `test_relance_reprend_les_criteres`, `test_zone_citee_apres_une_recherche_reprend_les_criteres` |
| « aide » seul présente Dalila ; « quelles aides ? » ou « aide à Kasserine » parle des incitations | `test_aide_seule_presente_dalila`, `test_dalila_lang_nlu.py::test_aide_ou_incitations` (16 cas) |
| Une zone citée seule ou « fiche de la ZI… » donne la fiche de la zone ; avec un critère de lot, une recherche dans la zone | `test_fiche_de_zone`, `test_fiche_de_zone_ou_recherche` (11 cas) |
| 8 procédures : conditions, pièces, frais, lieu, source, lien ; inconnu explicite | `test_8_procedures_avec_inconnu_explicite` (8 cas) |
| Compatibilité, voisinage et alternatives | `test_compatibilite_et_alternatives` |
| Avantages : estimation expliquée | `test_avantages_estimation_explicable` |
| URL piégée : donnée, jamais consigne ; dernière copie valide conservée | `test_url_piegee_donnee_jamais_consigne` |
| URL donnée par un visiteur jamais lue ; adresses internes refusées | `test_url_fournie_par_un_visiteur_jamais_lue`, `test_adresses_internes_refusees` |
| Données personnelles masquées et exclues de l'apprentissage | `test_donnees_personnelles_masquees_et_exclues_de_l_apprentissage` |
| Apprentissage : conversations distinctes, contrôles, publication, annulation, audit | `test_apprentissage_exige_plusieurs_conversations_distinctes_et_s_annule` |
| Jamais apprendre un prix, une disponibilité ou une règle | `test_jamais_apprendre_un_prix_ou_une_regle` |
| Non-régression multilingue (36 cas) | `test_jeu_de_non_regression_complet` |
| Ontologie valide (Turtle), cohérente (OWL RL), interrogeable en SPARQL en lecture seule | `test_ontologie_valide_et_interrogeable` |
| Étude de projet en 10 questions, rapport PDF, pas de traversée de chemin | `test_etude_de_projet_10_questions_et_pdf`, `test_etude_annulable` |
| Rapport PDF sur un serveur sans police Unicode (ex. Vercel) : signes en Latin-1, arabe remplacé par le français | `test_rapport_pdf_sans_police_unicode` |
| Accès réservés (sources, apprentissage) | `test_sources_reservees_aux_agents`, `test_apprentissage_reserve_aux_agents_afi` |

### Import du référentiel AFI

Sur un export fictif (`tests/data/afi_mini.sql`) qui reproduit la structure d'afi.sql
(`tests/test_dalila_import.py`) :

| Critère | Test |
|---|---|
| Lecture de l'export phpMyAdmin sans MariaDB (échappements, NULL, blocs multiples) | `test_sqldump_lit_valeurs_et_echappements` |
| Statut des lots, références, noms, contours hors Tunisie écartés | `test_statut_lot` (8 cas), `test_reference_nom_et_contour` |
| Compteurs et anomalies du rapport d'import | `test_import_compteurs_et_anomalies` |
| Zones, lots, contours et capacités des réseaux | `test_import_zones_lots_et_reseaux` |
| Ni acquéreurs, ni projets, ni questions des visiteurs dans la base importée | `test_import_ne_reprend_aucune_donnee_personnelle` |
| Procédures tirées des fiches de l'AFI ; champ absent laissé vide | `test_import_procedures_connaissances_sources` |
| Réponses sans mention de démonstration ; liste des zones ; « zone subventionnée » | `test_dalila_reponses_sans_mention_demo`, `test_dalila_zone_subventionnee` |
| Zone homonyme d'un gouvernorat : le gouvernorat reste compris | `test_dalila_lieu_homonyme_du_gouvernorat`, `test_noms_de_zones` (12 cas) |
| Cahier des charges absent : rien n'est présumé ; avantages par zone sans taux inventé, source TIA | `test_dalila_fiche_compatibilite_avantages` |
| Lot vendu sans prix ; lot cité par son numéro dans la zone ; lot introuvable | `test_dalila_lots_par_reference_et_numero`, `test_references_et_numeros_de_lots` |
| Contact et présentation de l'AFI tirés de la base de connaissances | `test_dalila_connaissances_reelles` |
| Carte : contours, statuts, lot vendu sans prix ni fiche | `test_api_carte_contours_et_statuts`, `test_api_carte_demo_signalee` |

### Filtres de la carte

Fichier : `test_dalila_carte_filtres.py`. Route : `GET /api/dalila/zones/filtre`.

| Critère | Test |
|---|---|
| Sans filtre : tous les lots disponibles, aux enchères ou réservés des zones publiées ; réservés comptés à part | `test_sans_filtre_tous_les_lots_proposes` |
| Bornes de surface, de prix au m² et de budget : rien de trop, rien d'oublié | `test_bornes_de_surface_de_prix_et_de_budget` |
| Un lot sans prix ne passe pas un critère de prix ou de budget | `test_un_lot_sans_prix_ne_passe_pas_un_critere_de_prix` |
| Statuts choisis seulement | `test_statuts_choisis_seulement` |
| Activité interdite par le cahier des charges : zone écartée et comptée | `test_activite_interdite_ecarte_la_zone` |
| Zone sans cahier des charges : activité « à confirmer », jamais présumée | `test_zone_sans_cahier_des_charges_activite_a_confirmer` |
| Zone non publiée absente | `test_zone_non_publiee_absente` |
| Paramètres refusés (422) : activité ou statut inconnu, surface minimale supérieure à la maximale, valeur négative ou non numérique | `test_parametres_refuses` (7 cas) |
| Liste des activités du filtre, triée par libellé | `test_liste_des_activites_pour_le_filtre` |
| « Demander à Dalila » : la question composée par la carte est comprise telle quelle | `test_question_composee_par_les_filtres_comprise` |
| « 3 000 m² maximum » est un plafond, pas une cible | `test_borne_de_surface_apres_le_nombre` (5 cas) |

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

## Voix hébergée de Dalila

Le fichier est `test_dalila_voix.py` (14 tests). Les moteurs de dictée et de lecture y sont simulés ; le décodage
de l'audio, lui, est réel.

| Critère | Test |
|---|---|
| Mode navigateur par défaut : routes vocales désactivées (404) | `test_mode_navigateur_par_defaut` |
| Configuration publiée au navigateur (mode, langues lues, durée maximale) | `test_configuration_publiee` |
| Dictée sans conservation : aucun fichier écrit, dialecte transcrit par le modèle arabe, noms du référentiel en indices | `test_dictee_hebergee_sans_conservation` |
| Dictée des assistants Marchés guidée par le vocabulaire des marchés publics (`domaine=marches`) ; domaine inconnu refusé (422) | `test_dictee_des_assistants_marches_guidee_par_leur_vocabulaire` |
| Limites : type de contenu (415), taille et durée (413), audio illisible (400), audio trop court | `test_limites_de_la_dictee` |
| Un fichier très compressé ne peut pas dépasser la durée permise : refus pendant le décodage | `test_decodage_compresse_borne_pendant_le_decodage` |
| Format imposé par le type déclaré (pas de détection automatique), liste de lecture jamais suivie, codecs audio courants seulement | `test_format_impose_par_le_type_declare` |
| Silence : réponse vide immédiate, sans calcul de reconnaissance | `test_silence_sans_calcul_de_reconnaissance` |
| Calculs simultanés bornés : « service occupé » (503), invitation à écrire | `test_service_occupe` |
| Lecture : balises remplacées par leur libellé, mise en cache, langue sans voix signalée (404) | `test_lecture_hebergee` |
| Texte lu borné ; éléments de liste lus comme des phrases | `test_texte_a_lire_borne` |
| Démarrage refusé si un modèle, une voix ou un module manque | `test_configuration_verifiee_au_demarrage` |
| CSP : audio autorisé depuis l'application et `blob:` seulement (`media-src 'self' blob:`) | `test_csp_autorise_la_lecture_audio` |
| Aller-retour lecture → dictée avec les vrais modèles (si fournis) | `test_aller_retour_avec_les_vrais_modeles` |

Le parcours a aussi été vérifié dans Chrome, avec un faux micro qui diffuse une phrase lue par Piper :

- consentement propre au mode hébergé ;
- enregistrement, transcription, puis texte placé dans la zone de saisie pour relecture ;
- lecture de la réponse par groupes de phrases : son au bout de 0,5 s, groupes suivants préparés pendant la
  lecture, et arrêt immédiat quand la lecture est coupée ;
- aucune violation de CSP, aucun débordement à 390 px.

## Marchés publics

Les fichiers sont `test_marches_engines.py` (48 tests), `test_marches_api.py` (19 tests) et
`test_marches_plan_penalites.py` (31 tests). Ils couvrent :

- les seuils et leurs bornes ;
- les délais en jours calendaires ou ouvrés, avec jours fériés, suspensions, prorogations et interruptions ;
- le refus des actions interdites en français, en arabe et en tunisien ;
- le RBAC par direction et par niveau de confidentialité ;
- la citation article, version et lien, ou « à confirmer » ;
- la gouvernance des règles (validation par le juriste) ;
- l'injection dans un document importé ;
- l'intégrité du journal d'audit.

Pénalités de retard et plan prévisionnel, sur des données fictives seulement :

| Critère | Test |
|---|---|
| Règle reprise de la note AFI (base HT, plafond 5 % du montant final HT, sans mise en demeure), à valider | `test_regle_penalites_reprend_la_note_afi` |
| Formule retard × taux contractuel × montant HT, arrondie au millime | `test_penalite_formule_taux_contractuel`, `test_arrondi_au_millime` |
| Plafond de 5 % sur le montant final HT, provisoire sur le montant initial ; plafond de clause ramené à 5 % | `test_penalite_plafonnee_a_5_pourcent`, `test_plafond_sur_le_montant_final_ht`, `test_ancienne_saisie_pour_mille_et_plafond_de_clause` |
| Sans montant HT ou sans taux : pas d'estimation, ce qui manque est dit ; jamais de base TTC | `test_penalite_sans_montant_ht_ou_sans_taux`, `test_assistant_estime_les_penalites` |
| Validation de `P-RETARD` : numéro de la note exigé | `test_validation_de_la_regle_penalites` |
| Lecture du plan : contrôle du total, ordre des jalons, fichiers invalides refusés | `test_parse_plan_fictif_et_anomalies`, `test_parse_plan_refuse_les_fichiers_invalides` |
| Ligne sans avancement « à renseigner », jamais « en retard » ; glissement depuis le plus ancien jalon échu | `test_sans_avancement_la_ligne_est_a_renseigner_pas_en_retard`, `test_glissement_depuis_le_plus_ancien_jalon_echu` |
| Avancement déduit du marché lié (phase et événements) | `test_avancement_deduit_du_marche_lie` |
| Import : remplacement de l'année, liens signalés, journal sans objet ni montant ; avancement repris au réimport | `test_import_remplace_l_annee_et_signale_les_liens`, `test_reimport_reprend_l_avancement_des_lignes_inchangees`, `test_cli_controle_sans_ecriture` |
| RBAC : aucun avancement tiré d'un marché hors périmètre ; saisie réservée à la passation | `test_api_plan_statuts_de_demonstration`, `test_api_plan_exige_une_habilitation`, `test_saisie_d_un_jalon_et_lien_marche` |
| Tableau de bord DG : plan et pénalités estimées ; assistants en français, en arabe et en tunisien | `test_dashboard_dg_integre_le_plan`, `test_assistant_estime_les_penalites`, `test_assistant_plan_previsionnel` |

## Scénarios du guide d'évaluation : conversation

Le fichier est `test_conversation_jury.py` (20 tests), sur les données de démonstration (fictives). Le
déroulé de démonstration correspondant est dans [demonstration-jury.md](demonstration-jury.md).

| Critère | Test |
|---|---|
| « Ce même marché » au tour suivant (contexte renvoyé par l'interface) | `test_meme_marche_au_tour_suivant` |
| Contexte forgé : aucun accès, marché hors périmètre retiré du contexte ; contexte invalide refusé (422) | `test_le_contexte_ne_donne_aucun_droit` |
| « Acquérir 50 ordinateurs » : besoin compris, informations manquantes, puis montant et correction (« quantité 50 → 80 ») | `test_preparation_d_un_besoin_puis_correction` |
| Tableau, détail et synthèse courte de la réponse précédente | `test_forme_de_la_reponse_sur_la_question_precedente` |
| 40 % réalisé pour 65 % du délai : écart, rythme, projection, rattrapage, seuils « à valider » | `test_analyse_avancement_40_pour_65` |
| DG : marchés les plus critiques classés, synthèse en 5 parties | `test_dg_marches_critiques_et_synthese` |
| Hors périmètre (calcul, culture générale) : refus poli avec rappel du domaine | `test_marches_hors_perimetre_refus_poli` (2 cas), `test_dalila_hors_sujet_refus_poli` (3 cas) |
| Assistants en anglais ; gabarits complets dans les 5 variantes | `test_marches_en_anglais`, `test_marches_gabarits_complets_dans_les_5_variantes` |
| Dalila : recherche incomplète, informations manquantes demandées | `test_dalila_demande_les_informations_manquantes` |
| Dalila : « non, plutôt 2 000 m² » corrige la surface et garde le lieu | `test_dalila_correction_garde_le_lieu` |
| Dalila : une question du domaine n'est jamais prise pour du hors-sujet | `test_dalila_questions_du_domaine_jamais_refusees` (2 cas) |
| Dalila : étapes numérotées, puis tableau, synthèse et détail rejouant la dernière question ; la voix ne lit pas le tableau | `test_dalila_etapes_numerotees_puis_tableau_synthese_detail` |
| Dalila : résultats de recherche en tableau ; demande de forme sans question préalable | `test_dalila_recherche_en_tableau_et_forme_sans_question` |
| Détection des formes, des corrections et découpage des étapes « 1) … 2) … » | `test_formats_detection_et_decoupage_des_etapes` |

Vérifié aussi dans Chrome (1 440 px et 390 px) : bandeau du sujet en cours, tableau rendu sans HTML venu du
serveur (boutons de lot cliquables dans les cellules de la carte), bouton « Nouvelle conversation », langue EN,
bouton de dictée, aucune erreur de console ni débordement.

## Agent IA à outils

Tests : `test_agent_ia.py` (42 tests).

| Critère | Test |
|---|---|
| Question à plusieurs volets : plusieurs outils enchaînés, phrase de synthèse, blocs déterministes et balises conservés | `test_dalila_question_a_plusieurs_volets_enchaine_les_outils`, `test_marches_question_a_plusieurs_volets` |
| Synthèse contenant un nombre absent des résultats : rejetée, les blocs restent (séparateurs de milliers français et anglais reconnus) | `test_dalila_synthese_avec_un_nombre_invente_est_rejetee`, `test_garde_fou_de_synthese`, `test_garde_fou_accepte_le_separateur_anglais_des_milliers` |
| Synthèse dans une autre langue que celle du visiteur : rejetée ; une seule ligne gardée | `test_dalila_synthese_dans_une_autre_langue_est_rejetee`, `test_dalila_seule_la_premiere_ligne_de_la_synthese_est_gardee` |
| Argument non cité par l'utilisateur (secteur, lieu, référence, montant) : écarté et signalé dans la trace | `test_dalila_secteur_invente_par_le_modele_est_ecarte`, `test_dalila_lieu_invente_par_le_modele_est_ecarte`, `test_marches_reference_et_nombres_inventes_sont_ecartes`, `test_dalila_nombre_invente_par_le_modele_est_ecarte`, `test_trace_signale_les_arguments_ecartes` ; un secteur évoqué par un mot composé (« Textilfabrik ») est gardé : `test_dalila_secteur_evoque_par_un_mot_compose_est_garde` |
| Critère compris par les règles mais oublié par le modèle : repris | `test_dalila_critere_oublie_par_le_modele_est_repris_de_la_question` |
| Modèle indisponible ou aucun outil choisi : réponse des règles, identique | `test_dalila_modele_indisponible_repli_sur_les_regles`, `test_dalila_aucun_outil_choisi_repli_sur_les_regles` |
| Outil inconnu ou en échec : erreur rendue au modèle, réponse maintenue | `test_dalila_outil_inconnu_ne_casse_pas_la_reponse`, `test_outil_en_echec_rend_une_erreur_au_modele` |
| Boucle bornée en nombre d'étapes et en durée (réponse sous 35 s) | `test_boucle_bornee_en_etapes_et_en_duree` |
| Décision réservée : refus par les règles, jamais confiée au modèle ; un outil ne contourne pas le garde-fou | `test_marches_decision_reservee_jamais_confiee_a_l_agent`, `test_marches_question_libre_ne_contourne_pas_le_garde_fou` |
| RBAC : l'outil « vue Direction générale » n'est proposé qu'aux habilités | `test_marches_vue_dg_reservee_aux_habilites` |
| Dialecte : pas de synthèse du modèle (blocs rédigés dans le dialecte) | `test_dalila_dialecte_sans_synthese_du_modele` |
| Fournisseurs : Ollama natif, compatible OpenAI, appel d'outil écrit dans le texte, serveur injoignable | `test_fournisseur_ollama_format_natif`, `test_fournisseur_compatible_openai`, `test_appel_d_outil_ecrit_dans_le_texte`, `test_fournisseur_injoignable_renvoie_none` |
| Clé d'API jamais affichée | `test_cle_d_api_jamais_affichee` |
| Analyse de document : chaque citation du modèle est vérifiée par le serveur ; citation introuvable ou valeur dont un nombre manque à la citation : champ écarté ; consigne cachée retirée avant l'envoi, document encadré comme donnée ; signalements (seuil, taux et plafond de pénalités, pièces usuelles) ; audit | `test_analyse_document_citations_verifiees_par_le_serveur` |
| Analyse de document sans modèle : extraction par motifs, mêmes signalements | `test_analyse_document_sans_modele_par_motifs` |
| Analyse d'un PDF avec texte (retours à la ligne du PDF recollés) | `test_analyse_document_pdf` |
| Document vide ou trop court : refusé (422) | `test_analyse_document_vide_refusee` |
| Citation exacte malgré typographie (apostrophes, espaces), citation retrouvée à quelques mots près, citation introuvable | `test_citation_approchee_et_introuvable` |

Mesures avec le vrai modèle (Qwen3 4B sur Ollama, portable avec RTX 2050 4 Go) : voir
[architecture.md](architecture.md#agent-ia-à-outils).

## Agents autonomes (missions)

Tests : `test_mission_agent.py` (24 tests, marchés publics) et `test_mission_dalila.py` (10 tests, Dalila). Le
modèle est simulé par des étapes JSON scriptées.

| Critère | Test |
|---|---|
| Mission complète : plan, pensées, lectures, actions écrites en base (tâche, alerte, projet de courrier), demande de décision au bon rôle, arrêt « en attente de validation », audit | `test_mission_planifie_observe_agit_et_attend_la_decision_humaine` |
| Décision approuvée par l'organe habilité : la mission reprend et exécute la suite ; rejetée : la suite n'est pas exécutée ; un autre rôle ne peut pas trancher | `test_decision_humaine_approuvee_reprend_la_mission`, `test_decision_rejetee_la_mission_n_execute_pas_la_suite` |
| Nombre inventé dans une action : refusé, puis corrigé par le modèle ; arrondis tolérés | `test_nombre_invente_dans_une_action_est_refuse_puis_corrige`, `test_nombres_non_verifies_tolere_les_arrondis` |
| Pensée et plan : nombre non vérifié masqué « [?] », identifiants jamais masqués, numérotation du plan retirée | `test_pensee_et_plan_sans_chiffre_invente`, `test_identifiants_jamais_masques`, `test_texte_citant_un_autre_marche_refuse_et_plan_renumerote` |
| Révision du plan par le modèle : plan affiché remplacé, ancien plan conservé, nombre non vérifié masqué, 2 révisions au plus ; révision automatique à la reprise après une décision | `test_le_modele_revise_son_plan_sans_chiffre_invente_et_dans_la_limite`, `test_le_plan_est_revise_a_la_reprise_apres_la_decision` |
| Mémoire : décision humaine et bilan de mission mémorisés, rappelés dans la mission suivante sur le même marché (étape « mémoire », chiffres acceptés) ; rien pour un autre marché ; tout le portefeuille pour la DG ; pas de doublon ni de fuite entre modules | `test_memoire_des_decisions_et_des_missions_sur_le_meme_marche`, `test_table_de_memoire` |
| Dalila : mémoire propre à chaque visiteur, identifiant de session jamais affiché | `test_dalila_se_souvient_du_visiteur_et_seulement_de_lui` |
| Doublons : appel identique non réexécuté, action ouverte non recréée, projet de courrier mis à jour après la décision | `test_doublons_ni_reexecutes_ni_recrees`, `test_courrier_existant_mis_a_jour_apres_la_decision` |
| Marché hors périmètre, texte citant un autre marché, outil en erreur : rendus au modèle sans casser la mission | `test_marche_hors_perimetre_et_outil_en_erreur_rendus_au_modele` |
| Budget d'étapes épuisé : rapport déterministe ; plan illisible : échec ; modèle indisponible : 503 | `test_budget_d_etapes_epuise_conclusion_deterministe`, `test_plan_illisible_et_modele_indisponible` |
| Arrêt à la demande ; missions coupées par un redémarrage marquées « interrompue » | `test_arret_et_missions_orphelines` |
| RBAC des missions et des actions ; tâche close par le service destinataire seulement | `test_rbac_des_missions`, `test_tache_cloturee_par_le_service_destinataire` |
| Demande d'action dans le chat transformée en mission ; veille quotidienne lancée par la DG ; mission de passation | `test_demande_d_action_dans_le_chat_devient_une_mission`, `test_veille_autonome_lancee_par_la_dg`, `test_mission_de_passation_prepare_et_demande_le_lancement` |
| Dalila : recherche avec les critères du visiteur appliqués d'office, lots marqués (budget, surface, activité), jamais réservés ; dossier investisseur ; demande de rendez-vous ; vue limitée à la session | `test_mission_cherche_verifie_constitue_le_dossier_et_attend_l_afi` |
| Dalila : réponse de l'agent AFI (supervision) qui relance la mission ; une seule réponse ; demandes réservées aux agents AFI | `test_reponse_de_l_afi_reprend_la_mission`, `test_demandes_reservees_aux_agents_afi` |
| Dalila : lot réservé refusé, budget inventé par le modèle écarté, référence inconnue signalée avec les références trouvées ; aucun lot exactement conforme : les plus proches proposés, écart signalé dans le dossier | `test_lot_reserve_jamais_propose_et_budget_invente_ecarte`, `test_aucun_lot_exact_les_plus_proches_sont_proposes_avec_l_ecart` |
| Dalila : message final avec un chiffre inventé remplacé par un bilan ; une mission par session, trois au plus (429), modèle absent (503) ; « prépare mon dossier » dans le chat (français, anglais, arabe) | `test_message_final_avec_chiffre_invente_remplace`, `test_une_mission_a_la_fois_et_modele_indisponible`, `test_projet_confie_dans_le_chat_devient_une_mission`, `test_detection_d_un_projet_confie` |

## Sécurité d'exploitation

Les fichiers sont `test_auth_oidc.py` (22 tests) et `test_exploitation.py` (10 tests). Le fournisseur d'identité
est simulé, mais ses jetons RS256 sont réellement signés et il contrôle PKCE.

| Critère | Test |
|---|---|
| Connexion SSO complète : cookie `HttpOnly; Secure; SameSite=Lax`, empreinte seule en base, trace d'audit | `test_connexion_sso_complete` |
| Jeton anti-CSRF exigé, déconnexion avec révocation et lien de déconnexion de l'IdP | `test_csrf_et_deconnexion` |
| Jetons de démonstration refusés quand le SSO est actif | `test_jetons_de_demo_refuses_avec_le_sso` |
| Expiration après inactivité et après la durée maximale | `test_session_expiree_ou_inactive` |
| Nouvelle connexion dans le même navigateur : l'ancienne session est révoquée | `test_nouvelle_connexion_revoque_l_ancienne_session` |
| MFA exigée (`amr` ou `acr`), refus journalisé | `test_mfa_exigee`, `test_mfa_par_acr` |
| Compte sans rôle AFI refusé (pas de rôle par défaut) | `test_compte_sans_role_afi` |
| Jeton d'identité invalide : autre clé, audience, émetteur, expiré, nonce, HS256, clé inconnue | `test_jetons_d_identite_invalides` (7 cas) |
| `state` à usage unique, lié au navigateur, impossible à annuler par un tiers | `test_etat_a_usage_unique_et_lie_au_navigateur` |
| PKCE vérifié par le fournisseur | `test_pkce_verifie_par_le_fournisseur` |
| Pas de redirection ouverte après connexion | `test_pas_de_redirection_ouverte` |
| Rôles, directions (refus par défaut) et confidentialité issus des groupes ; DN LDAP ; revendication imbriquée | `test_correspondance_roles_directions_confidentialite` |
| Démarrage refusé sur une configuration dangereuse | `test_configurations_refusees_au_demarrage` |
| En-têtes de sécurité des pages et de l'API ; HSTS en HTTPS uniquement | `test_en_tetes_des_pages`, `test_en_tetes_api_et_hsts_en_https` |
| Leaflet chargé avec contrôle d'intégrité (SRI) | `test_leaflet_charge_avec_controle_d_integrite` |
| Sauvegarde chiffrée, vérifiée, restaurée à l'identique ; jamais d'écrasement | `test_sauvegarde_chiffree_verifiee_puis_restauree` |
| Archive altérée ou mauvaise clé détectée ; altération d'une archive en clair détectée | `test_archive_alteree_ou_mauvaise_cle`, `test_archive_en_clair_alteree_detectee` |
| Chiffrement obligatoire hors mode démo | `test_production_exige_le_chiffrement` |
| Rotation des archives, ancres conservées | `test_retention_et_ancres` |
| Réécriture du journal détectée par les ancres | `test_controle_du_journal_par_les_ancres` |
| Ligne de commande et codes de retour | `test_ligne_de_commande` |
| Démonstration Vercel : dépendances alignées sur le backend, données réelles exclues de l'envoi | `test_deploiement_vercel_dependances_et_exclusions` |

## Vérification de l'interface

La carte et le widget ont été pilotés dans Chrome sans interface, en bureau (1440 px) et en mobile (390 px).
Les parcours vérifiés :

- recherche, puis clic sur un lot, puis ouverture de sa fiche sur la carte ;
- question en arabe, affichée de droite à gauche ;
- procédure en tunisien ;
- étude complète jusqu'au lien PDF ;
- filtres de la carte : activité, puis surface et prix, zones grisées, ligne « Vos filtres » dans la fiche de
  zone, lots hors filtres grisés, message d'erreur si la surface minimale dépasse la maximale, « Effacer », et
  « Demander à Dalila » (les lots proposés par Dalila correspondent à ceux de la carte, hors réservés) ;
- sur mobile, filtres repliés par défaut, et absence de défilement horizontal, filtres ouverts ou non.

L'écran de supervision a été vérifié de la même façon, en bureau et en mobile :

- un compte acheteur reçoit le message « accès refusé » ;
- le tableau de bord affiche les indicateurs et la compréhension par langue ;
- le terme inconnu « hangar » est rattaché au secteur Logistique, contrôlé puis publié. Dalila comprend ensuite « nheb hangar fi sfax » ;
- les questions incomprises s'affichent anonymisées ;
- l'ontologie reste cohérente et la requête SPARQL retrouve le libellé appris ;
- la vérification de la chaîne du journal est conforme.

Le parcours SSO a été vérifié dans Chrome avec un fournisseur OpenID Connect de test :

- sans session, la supervision affiche « Connexion requise » ;
- après connexion avec mot de passe et OTP, l'agent revient sur l'onglet demandé, et le cookie de session est
  invisible pour JavaScript ;
- une requête SPARQL lancée depuis l'écran passe, la même requête sans jeton anti-CSRF est refusée (403) ;
- la déconnexion passe par l'IdP, puis l'API répond 401 ;
- une connexion avec mot de passe seul est refusée ;
- un acheteur de la Direction technique ne voit que les marchés de la DT, et l'assistant lui répond ;
- la carte publique charge Leaflet (SRI) et les tuiles OSM sans violation de la CSP ;
- l'écran de connexion ne défile pas horizontalement sur mobile.

Derrière le proxy, une requête transmise avec `X-Forwarded-Proto: https` reçoit l'en-tête HSTS, et une requête
HTTP directe ne le reçoit pas.

Les missions autonomes ont été pilotées dans Chrome avec le vrai modèle local :
- Marchés, mission sur AO-2026-01 lancée par le chef de projet : en attente de la DG au bout de 72 s ; la DG
  approuve dans la boîte de l'agent, puis la mission reprend et se termine en 31 s ;
- Marchés, mémoire et révision avec le vrai modèle : après l'approbation de la DG, plan révisé en 10 s puis
  mission terminée ; une nouvelle mission sur AO-2026-01 rappelle la décision et le bilan, et ne recrée rien ;
- Dalila, bouton « Confier mon projet » : dossier et demande de rendez-vous en 64 s. L'agent AFI accepte dans la
  supervision, puis la mission reprend en 10 s et le visiteur lit le créneau dans le widget.

Aucune erreur JavaScript n'a été relevée.

La mascotte 3D de Dalila a été contrôlée dans Chrome (1500 px) par captures successives :
- au repos : respiration, clignement des yeux, sourire ;
- en parole : ouverture et fermeture de la bouche (dents et langue visibles), hochement, mouvement de la main ;
- regard : la tête et les yeux suivent le pointeur ;
- logo de l'AFI dans les trois en-têtes, sur le badge de la mascotte et dans le rapport PDF ;
- mode compact (bouton ▴) : portrait rond, choix restauré au rechargement ;
- aucun bandeau ni mention « démonstration » sur les trois écrans, et aucune erreur JavaScript.
