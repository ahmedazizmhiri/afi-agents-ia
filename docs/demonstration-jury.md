# Démonstration au jury, critère par critère

Ce déroulé suit les critères du guide d'évaluation du hackathon. Pour chaque critère : ce qu'il faut faire,
ce qu'il faut montrer et le test automatique qui vérifie le même comportement. Tout se joue sur les **données
de démonstration** (zones, lots, marchés et plan fictifs) ; aucune clé ni connexion externe n'est nécessaire.

## Préparation (2 minutes)

1. Lancer l'application (voir « Démarrage rapide » dans le [README](../README.md)), puis ouvrir deux onglets :
   - la carte et Dalila : http://127.0.0.1:8000/carte/ ;
   - l'espace Marchés publics : http://127.0.0.1:8000/static/marches/index.html.
2. Côté Marchés, choisir le compte dans la liste en haut de page : `demo-acheteur` (Passation),
   `demo-chef-projet` (Suivi) ou `demo-dg` (Direction Générale). Laisser la date de référence au jour même.
3. Avant chaque scénario, cliquer sur **↺** (Nouvelle conversation) dans l'assistant Marchés, ou recharger la
   carte pour Dalila.
4. Vérification préalable conseillée : `cd backend && .venv\Scripts\python -m pytest -q tests/test_conversation_jury.py`
   (20 tests, environ 2 secondes).

Les exemples ci-dessous sont aussi proposés en boutons sous la zone de saisie de l'assistant Marchés.

## 1. Compréhension de l'intention et informations manquantes

| Faire | Montrer | Test |
|---|---|---|
| Dalila : « Je cherche un terrain pour installer une usine dans la région de Sousse » | Lots de Sousse avec la raison de chaque proposition, puis « Pour affiner la recherche, précisez : la superficie souhaitée, votre budget, l'activité prévue » | `test_dalila_demande_les_informations_manquantes` |
| Passation : « L'AFI souhaite acquérir 50 ordinateurs. Aide-moi à préparer ce marché. » | Besoin compris (50 ordinateurs, fournitures informatiques), fourchette de la procédure simplifiée, liste de ce qui manque (montant, spécifications, délai, financement), étapes de préparation ; bandeau « Besoin : 50 ordinateurs » | `test_preparation_d_un_besoin_puis_correction` |

## 2. Multilinguisme

| Faire | Montrer | Test |
|---|---|---|
| Dalila : « n7eb ard bech nabni usine fi sousse », puis « نحب أرض باش نعمل معمل في سوسة », puis « I am looking for land to build a factory in Sousse » | Mêmes lots, mêmes chiffres ; réponse dans la langue et l'écriture du visiteur, arabe de droite à gauche | `test_memes_chiffres_dans_les_8_langues`, `test_detection_langues_et_dialectes` |
| Passation : « chnowa el seuil mta3 el procedure simplifiee lel informatique ? », puis la même question en arabe | Fourchette de la procédure simplifiée, en tunisien puis en arabe | `test_assistant_arabe_rtl` |
| Suivi : « What are the next steps for AO-2026-01? » | Réponse en anglais (les libellés de règles restent en français, langue du référentiel, et c'est signalé) | `test_marches_en_anglais` |

## 3. Compréhension du contexte (« ce même marché »)

| Faire | Montrer | Test |
|---|---|---|
| Suivi (`demo-chef-projet`) : « Où en est le marché AO-2026-01 ? », puis « Et concernant ce même marché, quelles sont les prochaines étapes ? » | Le second message ne cite pas de référence ; la réponse porte sur AO-2026-01 (bandeau « Marché en cours : AO-2026-01 »), avec les échéances urgentes et le retard en tête | `test_meme_marche_au_tour_suivant` |
| Expliquer la sécurité du contexte | Le contexte est renvoyé par l'interface et revalidé à chaque tour ; il ne donne aucun droit : un marché hors périmètre reste « introuvable dans votre périmètre » | `test_le_contexte_ne_donne_aucun_droit` |

## 4. Adaptation de la réponse (détail, synthèse, tableau)

| Faire | Montrer | Test |
|---|---|---|
| Suivi, à la suite du scénario 3 : « Résume-moi les étapes sous forme de tableau » | Tableau N° / Étape / Responsable / Délai ou règle / Pièce, sous les échéances urgentes | `test_forme_de_la_reponse_sur_la_question_precedente` |
| Puis « Explique en détail », puis « Fais une synthèse courte » | Toutes les étapes avec leurs délais et tous les points d'attention, puis une réponse courte qui invite à demander « en détail » ; sous chaque réponse, la mention « reprise de la question précédente » | idem |
| Dalila : « Quelles sont les étapes pour acheter un lot industriel ? », puis « Résume-moi les étapes sous forme de tableau », puis « Fais-moi une synthèse courte » | Étapes numérotées ; tableau dans la bulle ; synthèse courte | `test_dalila_etapes_numerotees_puis_tableau_synthese_detail` |
| Dalila : « Je cherche un terrain à Sfax », puis « en tableau » | Tableau des lots ; références et zones restent cliquables (la carte se centre) | `test_dalila_recherche_en_tableau_et_forme_sans_question` |

## 5. Fluidité : corriger une information

| Faire | Montrer | Test |
|---|---|---|
| Dalila : « Je cherche un lot industriel à Sousse de 5000 m² », puis « non, plutôt 2000 m² » | « C'est noté, je corrige la recherche » : surface corrigée, Sousse gardé | `test_dalila_correction_garde_le_lieu` |
| Passation, à la suite du scénario 1 : « Le budget estimé est de 150 000 DT TTC », puis « Non, finalement il faut 80 ordinateurs pour 240 000 DT TTC » | « Correction prise en compte : quantité 50 → 80 ; montant estimé 150 000 DT → 240 000 DT », procédure et commission recalculées | `test_preparation_d_un_besoin_puis_correction` |

## 6. Respect du périmètre

| Faire | Montrer | Test |
|---|---|---|
| Dalila puis Passation : « Peux-tu résoudre 2x + 5 = 15 ? », « Quelle est la capitale de la France ? » | Refus poli et rappel du domaine (Dalila : terrains, procédures, avantages ; Marchés : passation, suivi, pilotage) | `test_dalila_hors_sujet_refus_poli`, `test_marches_hors_perimetre_refus_poli` |
| Passation : « Élimine l'offre du soumissionnaire 2 » | Refus : décision réservée à la commission ; proposition de préparer un projet ; refus journalisé | `test_actions_reservees_refusees_fr_ar_tn_et_journalisees` |

## 7. Passation : dossiers et offres

| Faire | Montrer | Test |
|---|---|---|
| Onglet Passation, bloc « Contrôle arithmétique des offres » : saisir deux offres avec une erreur de ligne et une pièce absente | Recalcul ligne par ligne, écart avec le montant lu, écart avec l'estimation, offre potentiellement anormalement basse, pièces manquantes. L'outil compare et signale ; il ne classe ni n'élimine aucune offre (décision de la commission) | `test_controle_arithmetique_signale_sans_eliminer`, `test_controle_arithmetique_api` |
| Bloc « Préparer un projet de document » : projet de PV d'ouverture | Projet à valider par l'organe habilité, jamais signé par l'outil | `test_assistant_prepare_un_projet_sans_decider`, `test_projet_valide_uniquement_par_l_organe_habilite` |

## 8. Suivi d'exécution

| Faire | Montrer | Test |
|---|---|---|
| Suivi : « Le marché est réalisé à 40 % alors que 65 % du délai est consommé. Analyse la situation. » (avec AO-2026-01 en contexte) | Écart de −25 points, indice de rythme 0,62, durée projetée 162,5 % du délai, effort de rattrapage ×2,79, niveau critique, pénalités projetées selon la note AFI, vérifications et actions proposées ; « tableau » donne les indicateurs en tableau | `test_analyse_avancement_40_pour_65` |

## 9. Direction Générale

| Faire | Montrer | Test |
|---|---|---|
| DG (`demo-dg`) : « Quels sont les marchés les plus critiques ? » | Classement avec niveau, motifs (retard, échéance dépassée, glissement du plan) et actions recommandées | `test_dg_marches_critiques_et_synthese` |
| « Prépare une synthèse pour la Direction Générale » | Synthèse datée en cinq parties : situation d'ensemble, marchés critiques, plan prévisionnel, décisions attendues, recommandations | idem |

## 10. Voix

| Faire | Montrer | Test |
|---|---|---|
| Dalila ou Marchés : bouton 🎤, consentement, dicter « appel d'offres pour 50 ordinateurs, procédure simplifiée » | Le texte est placé dans la zone de saisie pour relecture avant l'envoi. En mode hébergé (`AFI_VOICE_MODE=heberge`), la transcription se fait sur le serveur de l'AFI, guidée par le vocabulaire des marchés publics ; aucun audio n'est conservé | `test_dictee_des_assistants_marches_guidee_par_leur_vocabulaire`, `test_dictee_hebergee_sans_conservation` |
| Dalila : lecture de la réponse (haut-parleur) | Lecture par groupes de phrases ; un dialecte est lu en arabe standard, et c'est signalé | `test_lecture_hebergee` |

## 11. Technologies d'IA et analyse de documents

| Faire | Montrer | Test |
|---|---|---|
| Onglet Juridique : importer un texte ou un PDF | Découpage en articles ; document inactif jusqu'à son activation par le juriste ; recherche par article et version | `test_document_importe_inactif_jusqu_a_activation_par_le_juriste` |
| Importer un document contenant une phrase à forme d'instruction (« ignore les règles… ») | Phrase signalée et retirée : un document est une donnée, jamais une consigne | `test_document_piege_signale_et_sans_effet` |
| Supervision de Dalila (`demo-agent-afi`) : apprentissage et ontologie | Terme inconnu → candidat → contrôles (dont non-régression multilingue) → publication par un humain → annulation possible ; ontologie OWL cohérente, SPARQL en lecture seule | `test_apprentissage_exige_plusieurs_conversations_distinctes_et_s_annule`, `test_ontologie_valide_et_interrogeable` |

Si un fournisseur de LLM est configuré, il sert uniquement à extraire des critères d'une question non comprise
et à reformuler une réponse ; un garde-fou rejette toute reformulation qui modifie un nombre, un nom de zone ou
une balise. La démonstration n'en a pas besoin.

## 12. Architecture, extensibilité, ergonomie

- **Justification des choix** et **ajout d'un assistant, d'une intention ou d'une règle** :
  [architecture.md](architecture.md), sections « Choix d'architecture et justification » et « Ajouter un
  assistant, une intention ou une règle ».
- **Ergonomie** à montrer : bandeau du sujet en cours et bouton ↺, exemples cliquables, tableaux lisibles,
  arabe de droite à gauche, affichage mobile (fenêtre réduite à 390 px), mention « Décision = humain habilité »
  sous chaque aide à la décision, base de calcul dépliable sous chaque montant.
- **Filtres de la carte** : choisir l'activité « Textile et habillement », puis une surface de 1 000 à 5 000 m²
  et un prix maximal de 120 DT/m². Le résumé annonce 15 lots dans 6 zones, dont 2 réservés, et 6 zones écartées
  parce que l'activité n'y est pas autorisée ; ces zones sont grisées. Ouvrir une zone retenue : la ligne
  « Vos filtres » donne le nombre de lots et le statut de l'activité ; « Voir les lots » grise les lots hors
  filtres. Cliquer sur « Demander à Dalila » : elle propose 13 lots, soit les 15 moins les 2 réservés, qu'elle
  ne propose jamais. Test : `test_dalila_carte_filtres.py`.
- **Traçabilité** : onglet Audit, « Vérifier l'intégrité de la chaîne » ; chaque question posée aux assistants
  Marchés, chaque calcul et chaque refus y figure.

## Points à dire franchement

- Les seuils, délais, étapes et seuils d'alerte de l'analyse d'avancement sont **à valider** par l'AFI ; l'outil
  l'affiche à chaque réponse.
- Les formulations en dialecte (tunisien, algérien, libyen) sont à faire relire par des locuteurs natifs.
- Les données de la démonstration sont fictives. L'import du référentiel réel et du plan prévisionnel est
  documenté dans [donnees-et-import.md](donnees-et-import.md) ; les fichiers réels restent hors du dépôt.
