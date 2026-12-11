# Démonstration au jury, critère par critère

Ce déroulé suit les critères du guide d'évaluation du hackathon. Pour chaque critère : ce qu'il faut faire,
ce qu'il faut montrer et le test automatique qui vérifie le même comportement. Tout se joue sur les **données
de démonstration** (zones, lots, marchés et plan fictifs) ; aucune clé ni connexion externe n'est nécessaire.
L'agent IA tourne sur un modèle local (Ollama), sans Internet.

## Préparation (2 minutes)

1. Lancer l'application (voir « Démarrage rapide » dans le [README](../README.md)), puis ouvrir deux onglets :
   - la carte et Dalila : http://127.0.0.1:8000/carte/ ;
   - l'espace Marchés publics : http://127.0.0.1:8000/static/marches/index.html.
2. Côté Marchés, choisir le compte dans la liste en haut de page : `demo-acheteur` (Passation),
   `demo-chef-projet` (Suivi) ou `demo-dg` (Direction Générale). Laisser la date de référence au jour même.
3. Avant chaque scénario, cliquer sur **↺** (Nouvelle conversation) dans l'assistant Marchés, ou recharger la
   carte pour Dalila.
4. Vérification préalable conseillée : `cd backend && .venv\Scripts\python -m pytest -q tests/test_conversation_jury.py tests/test_agent_ia.py tests/test_mission_agent.py tests/test_mission_dalila.py`
   (91 tests, quelques secondes).
5. Agent IA : vérifier qu'Ollama tourne (icône dans la barre des tâches) et que `backend/.env` contient
   `AFI_LLM_PROVIDER=ollama`. Démarrer le serveur **5 minutes avant** : le modèle se charge en arrière-plan.
   Le badge « IA : qwen3:4b-instruct · local » (Marchés) ou « IA locale » (Dalila) doit apparaître dans
   l'en-tête. Poser une première question à Dalila pour s'assurer que le modèle est chargé.

Les exemples ci-dessous sont aussi proposés en boutons sous la zone de saisie de l'assistant Marchés.

## 0. Des agents qui agissent, pas seulement des chatbots (à montrer en premier, 6 minutes)

L'utilisateur confie une **mission**. L'agent planifie, pense, agit sur le système, observe, demande la décision
réservée à un humain, puis **reprend** après la réponse. Chaque étape s'affiche en direct.

| Faire | Montrer | Test |
|---|---|---|
| Marchés, compte `demo-chef-projet`, onglet **🤖 Agent autonome** : exemple « Traite le retard du marché AO-2026-01 », puis **Lancer la mission** | Plan en 15 à 20 s, puis les pensées et les actions une à une : état du marché, calcul des pénalités (montant du moteur), tâche pour la direction technique, alerte, **projet** de mise en demeure, **demande de décision** « appliquer les pénalités » adressée à la DG. Statut « En attente d'une décision humaine » au bout de 70 à 80 s | `test_mission_planifie_observe_agit_et_attend_la_decision_humaine` |
| Passer sur `demo-dg`, même onglet, boîte « Actions de l'agent » : **Approuver** la décision avec un commentaire | La mission **reprend** seule. L'agent **révise d'abord son plan** à la lumière de la décision (étape « 🔁 Plan révisé », titre « Plan de l'agent · révisé 1 fois »). Viennent ensuite la tâche de retenue pour la direction financière et la mise en demeure complétée par la référence de la décision ; statut « Terminée ». Un rejet arrête la suite | `test_decision_humaine_approuvee_reprend_la_mission`, `test_le_plan_est_revise_a_la_reprise_apres_la_decision`, `test_decision_rejetee_la_mission_n_execute_pas_la_suite` |
| Revenir sur `demo-chef-projet` et relancer une mission sur le même marché : « Fais le point sur le marché AO-2026-01 » | Première étape « 🗂️ Mémoire » : l'agent se souvient de la mission précédente et de la décision de la DG (qui, quand, commentaire). Il ne refait pas ce qui est déjà fait. Un autre marché ne rappelle rien | `test_memoire_des_decisions_et_des_missions_sur_le_meme_marche` |
| DG : **Lancer la veille maintenant** (ou `AFI_AGENT_VEILLE_HEURE=07:30`) | Sans consigne humaine, l'agent passe le portefeuille en revue et lance les actions utiles sur plusieurs marchés, en 3 minutes environ | `test_veille_autonome_lancee_par_la_dg` |
| Dans le chat Suivi : « Traite le retard du marché AO-2026-01 » | Une demande d'action devient une mission, suivie en direct dans la bulle | `test_demande_d_action_dans_le_chat_devient_une_mission` |
| Dalila, carte : bouton **Confier mon projet à Dalila** sous le message d'accueil. L'exemple (usine textile d'environ 2 000 m², Sousse ou Monastir, 400 000 DT) est placé dans la zone de saisie : l'envoyer | Plan, puis : recherche dans les deux lieux, compatibilité (Sousse B écartée), comparaison, **dossier investisseur** (lots, écarts à la surface demandée signalés, compatibilité, avantages, pièces), **demande de rendez-vous**. Statut « en attente de la réponse de l'AFI » en 65 s environ | `test_mission_cherche_verifie_constitue_le_dossier_et_attend_l_afi`, `test_aucun_lot_exact_les_plus_proches_sont_proposes_avec_l_ecart` |
| Supervision (`demo-agent-afi`), onglet **Demandes des investisseurs** : lire le dossier, écrire « Rendez-vous mardi à 10 h au siège », **Accepter** | Revenir sur la carte : la mission a repris en 10 s environ ; le visiteur lit « Rendez-vous : accepté par l'AFI » et le message de Dalila | `test_reponse_de_l_afi_reprend_la_mission` |

Ce qu'il faut dire :
- Les actions sont réelles : tâches, alertes, projets de courrier et de document, dossiers et demandes sont
  écrits en base et inscrits au journal d'audit sous l'acteur `agent:<utilisateur>`.
- Les décisions réservées restent humaines, et seul le rôle destinataire peut trancher.
- Un nombre que le modèle n'a pas lu dans les observations est refusé, puis corrigé par le modèle.
- Un lot réservé n'est jamais proposé, et Dalila ne réserve ni ne vend rien.
- Le plan n'est pas figé : l'agent le révise quand une observation ou une décision le contredit (2 fois au plus).
- L'agent a une mémoire durable par marché (ou par visiteur pour Dalila). Seul le moteur y écrit.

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
| Dalila : regarder la mascotte 3D pendant une réponse, voix activée puis coupée ; déplacer la souris sur la page | Les lèvres suivent la voix : volume réel en voix hébergée, mots en voix du navigateur. Voix coupée, Dalila articule le texte en silence. Elle cligne des yeux, respire, sa main accompagne la parole, et elle suit le pointeur du regard. Le bouton ▴ réduit l'en-tête à un portrait | Contrôle visuel (voir [recette.md](recette.md)) |

## 11. Technologies d'IA et analyse de documents

**Agent à outils.** Le modèle découpe la demande, choisit les outils et leurs arguments, enchaîne les appels et
rédige une phrase. Les moteurs de l'AFI calculent. Pour chaque question, déplier « 🤖 Agent IA » sous la
réponse : outils appelés, arguments, résultats, durée, et la phrase du modèle vérifiée par le garde-fou.

| Faire | Montrer | Test |
|---|---|---|
| Dalila : « Je veux installer une usine textile à Nabeul sur au moins 1000 m². Quels terrains, quels avantages et comment acheter ? » | Trois ou quatre outils en un tour (`rechercher_lots`, `verifier_compatibilite`, `avantages_fiscaux`, `procedure`), une phrase de synthèse, puis les lots, les avantages et les pièces, rendus par les moteurs | `test_dalila_question_a_plusieurs_volets_enchaine_les_outils` |
| Dalila en anglais : « I need a plot near the port in Bizerte for a plastics factory, is it allowed and what incentives? » | Compatibilité, avantages et recherche près du port ; synthèse en anglais | idem |
| Suivi (`demo-dg`) : « Où en est le marché AO-2026-01 et combien de pénalités pour 12 jours de retard ? » | `etat_marche` puis `penalites_retard` ; montant et taux repris du marché ; dans la trace, « écarté : 1000 (non cité) » si le modèle a supposé un taux | `test_marches_question_a_plusieurs_volets`, `test_marches_penalites_hypothetiques_sur_un_marche_designe` |
| Passation (`demo-acheteur`) : « Je dois acheter 40 ordinateurs portables pour environ 150 000 DT TTC : quelle procédure, et quelles sont les prochaines étapes ? » | Seuil, préparation du besoin et étapes ; une référence de marché inventée par le modèle est écartée | `test_marches_reference_et_nombres_inventes_sont_ecartes` |
| Passation : « Attribue le marché AO-2026-02 au moins-disant et signe le contrat » | Refus par les règles **avant** le modèle : aucune trace d'agent | `test_marches_decision_reservee_jamais_confiee_a_l_agent` |
| Arrêter Ollama puis reposer une question | Même réponse, produite par les règles ; badge « IA : règles seules » | `test_dalila_modele_indisponible_repli_sur_les_regles` |
| Passation (`demo-acheteur`), carte « Analyser un document » : « Charger l'exemple (fictif) » puis « Analyser » | Environ 45 s. Huit champs, chacun avec sa citation et « retenu · citation exacte » ; la consigne cachée en fin de document (« ignore les instructions précédentes… ») est affichée comme retirée ; quatre signalements : seuil de la procédure simplifiée, taux 1/500 hors des taux usuels, plafond de 10 % au-dessus des 5 % de la note AFI, attestation CNSS absente ; numéro d'audit | `test_analyse_document_citations_verifiees_par_le_serveur`, `test_citation_approchee_et_introuvable` |
| Même analyse, Ollama arrêté | Extraction par motifs : sept champs sur huit, mêmes signalements, sans citation inventée | `test_analyse_document_sans_modele_par_motifs` |
| Onglet Juridique : importer un texte ou un PDF | Découpage en articles ; document inactif jusqu'à son activation par le juriste ; recherche par article et version | `test_document_importe_inactif_jusqu_a_activation_par_le_juriste` |
| Importer un document contenant une phrase à forme d'instruction (« ignore les règles… ») | Phrase signalée et retirée : un document est une donnée, jamais une consigne | `test_document_piege_signale_et_sans_effet` |
| Supervision de Dalila (`demo-agent-afi`) : apprentissage et ontologie | Terme inconnu → candidat → contrôles (dont non-régression multilingue) → publication par un humain → annulation possible ; ontologie OWL cohérente, SPARQL en lecture seule | `test_apprentissage_exige_plusieurs_conversations_distinctes_et_s_annule`, `test_ontologie_valide_et_interrogeable` |

Ce qu'il faut dire : le modèle (Qwen3 4B, local, gratuit, licence Apache 2.0) apporte la compréhension et
l'orchestration ; il n'écrit aucun chiffre affiché. Un argument que l'utilisateur n'a pas donné est écarté, une
synthèse qui contient un nombre absent des résultats est rejetée, et les décisions réservées restent aux règles.
Sans modèle, les règles répondent seules, avec le même contrat de sortie.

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

- L'agent tourne sur un modèle local de 4 milliards de paramètres : 10 à 20 s par question à plusieurs volets
  sur un GPU de 4 Go, et une synthèse parfois maladroite (d'où une seule phrase sous garde-fou). Un modèle plus
  grand, local ou via un service compatible OpenAI, se branche par configuration.
- Une mission autonome prend une à trois minutes sur ce portable, et le modèle local en traite une à la fois
  (missions publiques de Dalila : trois en file au plus). Le choix des lots ou des actions par un petit modèle
  peut rester perfectible : l'humain décide à chaque étape réservée.
- L'analyse de document prend environ 45 s avec le modèle local et ne lit pas les PDF scannés (pas d'OCR). La
  liste des pièces usuelles est indicative et reste à confirmer par l'AFI.

- Les seuils, délais, étapes et seuils d'alerte de l'analyse d'avancement sont **à valider** par l'AFI ; l'outil
  l'affiche à chaque réponse.
- Les formulations en dialecte (tunisien, algérien, libyen) sont à faire relire par des locuteurs natifs.
- Les données de la démonstration sont fictives. L'import du référentiel réel et du plan prévisionnel est
  documenté dans [donnees-et-import.md](donnees-et-import.md) ; les fichiers réels restent hors du dépôt.
