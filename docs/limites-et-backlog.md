# Limites connues, points à valider, suite

## À fournir ou valider par l'AFI

1. **Données réelles** : afi.sql est importé (voir [donnees-et-import.md](donnees-et-import.md)). Restent à
   fournir ou confirmer :
   - les correspondances de codes déduites des données (gouvernorats, étapes et nature des lots, commodités) ;
   - les cahiers des charges des zones (activités autorisées) ;
   - les contours des zones publiées (3 sur 50 en ont un) ;
   - les pièces et le lieu de dépôt des procédures que la base de connaissances ne détaille pas.
2. **Incitations** : taux et plafonds par groupe de développement régional, avec les textes de référence (APII).
3. **Marchés publics**, détail dans le rapport du module :
   - articles, versions et liens de chaque règle de délai et de seuil, ainsi que le titre et la date exacts du
     décret 2018-416 ;
   - bornes des seuils, inclusives ou exclusives ;
   - jours calendaires ou ouvrés pour les délais de 20 jours ;
   - événements de départ des délais de décompte, de notification et de mandatement, et le cas particulier des
     45 jours ;
   - note AFI à l'origine de la règle interne des 15 jours ;
   - calendrier officiel des jours fériés 2026–2027 (les fêtes religieuses sont estimées) ;
   - seuils de compétence des commissions ;
   - manuel de procédure simplifiée et CCAG ;
   - paramètres indicatifs du tableau de bord DG ;
   - numéro et date de la note AFI sur les pénalités de retard, à saisir lors de la validation de la règle
     `P-RETARD` par le juriste ;
   - pour chaque marché suivi : montant attribué hors TVA, montant final hors TVA et taux journalier de
     pénalité du contrat (1/400, 1/600, 1/1000…) ;
   - relecture de la transcription du plan prévisionnel 2026 (`data/private/plan_2026.yaml`), confirmation de la
     ligne dont la notification est prévue après le démarrage, et avancement réel des 26 lignes ;
   - enchaînement des étapes de passation et d'exécution (`rules/etapes_marches.yaml`, cadrage indicatif) et
     seuils d'alerte de l'analyse d'avancement (écart de 10 et 20 points, `parametres_indicatifs.yaml`), à valider
     par le service des marchés et la Direction Générale.
4. **Relecture des dialectes** (tunisien, algérien, libyen) par des locuteurs natifs : les lexiques et les
   gabarits sont complets mais n'ont pas été relus, y compris les phrases ajoutées pour la conversation
   (informations manquantes, correction, hors-sujet, formes de réponse) et les assistants Marchés en tunisien. À faire relire aussi : les noms des secteurs et des
   organismes traduits en anglais, en arabe, en allemand et en turc (`dalila/i18n.py`).
5. **SSO** : enregistrement de l'application chez le fournisseur d'identité de l'AFI, groupes de l'annuaire à
   faire correspondre aux rôles, aux directions et aux niveaux de confidentialité, mode de preuve de la MFA
   (`amr`, `acr` ou accès conditionnel). Voir [exploitation.md](exploitation.md).
6. **Exploitation** : nom de domaine et certificat, emplacement de la copie hors site des sauvegardes,
   conservation de la clé de sauvegarde.
7. **Voix hébergée**, si elle est retenue :
   - choix du mode (navigateur ou serveur de l'AFI) et mémoire du serveur ;
   - quelques enregistrements réels, recueillis avec consentement, pour évaluer la dictée en français, en
     arabe et en dialectes ;
   - validation de la licence de chaque voix.

## Limites actuelles

- **Voix** : par défaut, la dictée et la lecture utilisent l'API Web Speech du navigateur. Selon le navigateur,
  l'audio peut alors être transcrit par un service en ligne de l'éditeur, et l'écran de consentement l'indique.
  Le mode hébergé (`AFI_VOICE_MODE=heberge`, Whisper et Piper sur le serveur de l'AFI) supprime ce transfert.
  Il a ses propres limites :
  - la dictée a été évaluée seulement sur des voix de synthèse, et les dialectes ne l'ont pas été ;
  - la dictée reste approximative sur certains noms propres, et le visiteur relit le texte avant l'envoi ;
  - la lecture en arabe utilise une voix d'arabe classique au ton de livre audio, et il n'y a pas de voix
    dialectale ;
  - aucune voix turque n'a de licence ouverte, et la licence de chaque voix reste à valider ;
  - chaque worker uvicorn charge ses propres modèles, soit environ 0,9 Go de mémoire.
  Voir [exploitation.md](exploitation.md).
- **Dialectes à l'écrit** : les 11 variantes (dont l'algérien et le libyen, en écriture arabe et latine, et
  l'allemand et le turc) ont des gabarits complets, mais les formulations dialectales n'ont pas été relues par
  des locuteurs natifs. En écriture latine, l'algérien garde les termes techniques en français et le libyen
  les rend en anglais.
- **Libellés de données** : les secteurs, les gouvernorats (en écriture arabe pour les variantes arabes) et les
  organismes sont rendus dans la langue de la réponse. Une mission d'organisme modifiée en base s'affiche en
  français jusqu'à ce que sa traduction soit refaite. Restent en français, car ils viennent des données de
  l'AFI : les activités des voisins d'une zone, la source des incitations et le détail des procédures.
- **Fiches de connaissance et procédures** : rédigées en français. Une note le signale quand le visiteur écrit
  dans une autre langue.
- **Rapport PDF** : produit en français, en anglais ou en arabe. Les secteurs sont traduits ; les activités
  voisines restent en français.
- **Positions des lots** : les contours du plan de lotissement de l'AFI sont affichés quand l'export en contient
  (4 199 lots). Les autres lots proposés sont placés de façon indicative autour du centre de la zone, et la carte
  le dit.
- **Authentification** : le SSO OpenID Connect avec MFA est prêt, mais il n'a été éprouvé qu'avec un
  fournisseur de test. Il reste à le raccorder à l'IdP de l'AFI. Un agent garde un seul rôle (le premier trouvé
  dans la table de correspondance), et un changement de groupe s'applique à la connexion suivante. La
  déconnexion à l'initiative de l'IdP (back-channel logout) n'est pas gérée.
- **Sauvegardes** : export logique chargé en mémoire, adapté à la volumétrie de l'AFI (quelques centaines de
  Mo au plus). Au-delà, compléter par une sauvegarde native de MariaDB (`mariabackup`). Le chemin MariaDB de
  l'instantané cohérent n'a pas été exécuté ici (tests sous SQLite).
- **Marchés publics** : pas d'OCR des PDF scannés, pas de connecteur TUNEPS.
- **Agent IA** : le modèle local de 4 milliards de paramètres demande 10 à 20 s par question à plusieurs volets
  sur un GPU de 4 Go. Il peut oublier un volet ou en ajouter un. Un argument non cité est écarté ; un critère
  compris par les règles mais oublié par le modèle est repris. Sa phrase de synthèse peut rester maladroite :
  le garde-fou contrôle les nombres, pas les nuances. Les requêtes sont traitées une à une par Ollama : en cas
  d'affluence, les questions au-delà de 30 s d'attente reçoivent la réponse des règles. L'agent des marchés ne
  reçoit pas l'historique de la conversation, seulement le contexte (marché ou besoin en cours, dernière
  question). Pour la production : un GPU de 8 Go ou plus, ou un modèle plus grand derrière un service interne
  compatible OpenAI, puis une évaluation sur les questions réelles avant mise en service.
- **Analyse de document** : environ 45 s par document avec le modèle local ; au-delà de 9 000 caractères, seuls
  les paragraphes les plus pertinents (mots-clés des marchés) sont transmis ; pas d'OCR, donc un PDF scanné
  n'est pas lu. La liste des pièces usuelles et les catégories déduites de l'objet sont indicatives et à valider
  par l'AFI. Les champs sont fixes (huit) ; comparer plusieurs offres entre elles n'est pas encore proposé.
- **Agents autonomes (missions)** :
  - **Durée et file** : une mission prend une à trois minutes avec le modèle local. Un seul travailleur traite
    les missions l'une après l'autre ; Dalila accepte trois missions publiques en file au plus.
  - **Redémarrage** : une mission coupée par un redémarrage est marquée « interrompue » et n'est pas relancée
    automatiquement.
  - **Notifications** : les tâches et alertes créées par l'agent vivent dans l'application (boîte « Actions de
    l'agent »), sans e-mail ni calendrier.
  - **Rendez-vous Dalila** : le visiteur ne voit la réponse de l'AFI que dans son fil, tant que la session du
    navigateur reste ouverte. Aucun contact n'est collecté par conception.
  - **Qualité des choix** : un petit modèle peut choisir un lot ou une action perfectible. Les faits viennent
    des moteurs (budget, surface, compatibilité, pénalités), et les décisions réservées restent humaines.
  - **Rôle de veille** : la veille utilise le rôle technique `agent_veille`, qui reste à intégrer à la gestion des
    habilitations de l'AFI.
  - **Mémoire** : les souvenirs sont des faits datés (bilans, décisions), rappelés par référence de marché ou
    par session. Il n'y a ni recherche sémantique, ni durée de conservation, ni écran pour les corriger ou les
    effacer : une purge par module est à prévoir avec la politique de conservation de l'AFI. La mémoire d'un
    visiteur de Dalila ne dure que le temps de sa session.
  - **Révision du plan** : deux révisions au plus par mission, et la révision à la reprise ajoute un appel au
    modèle (5 à 10 s en local).
- **Mascotte de Dalila** : un personnage 3D stylisé, modélisé dans le code. Ce n'est ni un avatar scanné ni un
  personnage animé par squelette. Avec la voix du navigateur, la bouche suit les syllabes des mots annoncés et
  non les phonèmes exacts ; avec la voix hébergée, elle suit le volume. Sans WebGL, la version 2D s'affiche. Le
  style du personnage reste à valider par la communication de l'AFI.
- **Conversation** : le contexte des assistants Marchés vit dans l'onglet du navigateur (il disparaît au
  rechargement ou avec ↺). Les corrections reconnues portent sur la quantité, le montant, la catégorie et
  l'objet d'un besoin, et, pour Dalila, sur les critères de recherche. Les formes « détail », « synthèse » et
  « tableau » s'appliquent aux recherches et aux procédures de Dalila, et aux réponses de fond des assistants
  Marchés ; ailleurs, la réponse garde sa forme habituelle. Le hors-sujet est reconnu par motifs (calcul,
  culture générale) ; une question hors sujet non reconnue reçoit la réponse « je n'ai pas compris » avec des
  choix, jamais une réponse inventée.
- **Sessions de Dalila** : l'état de conversation (critères, dernière question anonymisée) reste en base sans
  purge automatique ; une durée de conservation est à fixer avec l'AFI.
- **Pénalités de retard** : l'estimation porte sur le retard du délai global d'exécution. Les retards sur une
  partie des prestations (tranches, délais partiels), que la note couvre aussi, ne sont pas encore calculés. Sans
  montant hors TVA ou sans taux contractuel, l'outil n'estime rien et dit ce qui manque ; il n'utilise jamais le
  montant TTC. Tant que le montant final n'est pas connu, le plafond de 5 % est calculé sur le montant initial et
  signalé comme provisoire. L'estimation n'est pas une décision : l'application reste à l'organe habilité.
- **Plan prévisionnel** : les jalons sont prévus au mois près, donc le glissement l'est aussi. L'avancement vient
  des saisies de la passation et des marchés liés : un marché conduit hors de l'outil reste « à renseigner ».
- **Filtres de la carte** : afi.sql ne contient pas les cahiers des charges des zones. Sur le référentiel réel,
  le filtre par activité n'écarte donc aucune zone : toutes sont marquées « activité à confirmer » jusqu'à la
  saisie des cahiers des charges. Sans carte (mode hors ligne), les filtres ne s'appliquent pas à la liste des
  zones ; « Demander à Dalila » reste utilisable.
- **Carte** : les fonds OpenStreetMap et Leaflet sont chargés depuis Internet. En mode hors ligne, une liste des
  zones s'affiche à la place.

## Feuille de route

| Priorité | Élément |
|---|---|
| P0 | Confirmation des correspondances d'afi.sql par l'AFI, cahiers des charges des zones, validation juridique des règles (dont `P-RETARD`) |
| P1 | Saisie de l'avancement réel du plan 2026 et liaison de ses lignes aux marchés suivis ; pénalités des retards partiels |
| P0 | Raccordement au fournisseur d'identité de l'AFI, mise en service HTTPS et des sauvegardes (voir [exploitation.md](exploitation.md)) |
| P1 | Évaluation de la voix hébergée avec de vrais enregistrements (dialectes compris) et choix du modèle ; relecture native des gabarits dialectaux et des libellés traduits |
| P2 | Connecteur TUNEPS, OCR, alertes par e-mail pour les échéances des marchés |
| P1 | Agents autonomes : notification des tâches et décisions (e-mail ou messagerie interne), reprise automatique d'une mission interrompue, plusieurs travailleurs avec un modèle plus grand, prise de rendez-vous dans l'agenda du service commercial (avec le consentement du visiteur pour être recontacté) |
| P1 | Purge des sessions de Dalila selon la durée de conservation retenue |
