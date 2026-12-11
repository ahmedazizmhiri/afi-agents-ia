# AFI — Agents IA (Hackathon AGENTIC, 9 décembre 2026)

Prototype de deux agents IA pour l'Agence Foncière Industrielle (AFI) :

1. **Dalila** — assistante publique des investisseurs : carte interactive des zones industrielles, 8 langues
   (français, anglais, arabe, tunisien, algérien, libyen, allemand, turc) en écriture arabe, latine et arabizi,
   à l'écrit et à la voix.
2. **Agent Marchés publics** — trois assistants internes (Passation, Suivi de l'exécution, Direction Générale),
   en français, arabe et tunisien.

**Principe directeur : le modèle orchestre, les moteurs calculent.** Les deux agents fonctionnent en **agent à
outils** : un modèle de langage lit la demande, la découpe en volets (« un terrain à Nabeul, les avantages et la
démarche d'achat »), choisit les outils et leurs arguments, enchaîne les appels puis rédige une phrase de
synthèse. Les outils sont les moteurs déterministes du projet : prix, surfaces, statuts, seuils, délais,
pénalités et procédures proviennent uniquement des données de l'AFI. Garde-fous :
- un argument que l'utilisateur n'a pas donné (lieu, secteur, référence de marché, montant) est écarté ;
- la synthèse est rejetée si elle contient un nombre absent des résultats des outils ;
- les décisions réservées (attribuer, signer, payer…) ne passent jamais par le modèle ;
- chaque réponse montre les outils appelés.

**Au-delà des réponses : des agents autonomes qui agissent.** On peut confier une **mission** à chaque agent,
pas seulement lui poser une question :
- côté marchés, « Traite le retard du marché AO-2026-01 » ;
- côté Dalila, « trouve-moi le meilleur terrain et prépare mon dossier ».

L'agent planifie, puis enchaîne pensée, action et observation jusqu'au résultat. Ses actions changent l'état du
système : tâches assignées à un service, alertes, projets de courrier, projets de document, dossier investisseur,
demande de rendez-vous. Quand une décision revient à un humain (appliquer des pénalités, accepter un
rendez-vous), l'agent la demande au bon rôle et **s'arrête**. Il **reprend** la mission dès la réponse. Une
**veille quotidienne** passe aussi les marchés en revue d'elle-même et lance les actions nécessaires.

L'agent **révise son plan** quand une observation ou une décision humaine le contredit. Il garde une
**mémoire** durable : bilans de mission et décisions humaines, rappelés à la mission suivante sur le même marché
(ou pour le même visiteur, côté Dalila).

Chaque pas est visible en direct et journalisé. Tout texte rédigé par le modèle est contrôlé : un nombre qui
n'apparaît ni dans l'objectif ni dans les observations est refusé. Le moteur bloque aussi les doublons et le
dépassement du budget d'étapes.

Dalila a une **mascotte en 3D** (WebGL) : ses lèvres suivent la voix (ou articulent en silence quand la voix
est coupée), elle cligne des yeux, suit le pointeur du regard, respire et accompagne la parole de la main. Elle
porte le badge de l'AFI, dont le logo figure aussi dans l'en-tête des trois écrans et dans les rapports PDF.

Le modèle recommandé est **local et gratuit** (Qwen3 4B servi par Ollama, aucune donnée ne quitte le serveur).
Sans modèle joignable, les mêmes réponses sont produites par les règles seules ; les missions autonomes, elles,
exigent un modèle.

> ⚠️ **Données de démonstration.** Les zones (« ZI Démo … »), lots, prix, procédures, incitations, marchés et
> règles juridiques livrés sont **fictifs ou à valider**. L'interface ne l'affiche pas en bandeau : c'est ce
> document qui le précise. Les numéros d'article juridique sont marqués « à confirmer ». Les données réelles (afi.sql, fichiers Excel,
> cahiers des charges) restent hors du dépôt public. Le référentiel réel s'importe en une commande
> (`python -m app.dalila.import_afi data/private/afi.sql`) : voir [docs/donnees-et-import.md](docs/donnees-et-import.md).

---

## Démarrage rapide

Prérequis : Python 3.11 ou plus récent. Aucune clé ni service externe n'est nécessaire.

```bash
cd backend
python -m venv .venv
# Windows
.venv\Scripts\python -m pip install -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python -m uvicorn app.main:app --reload
# Linux / macOS
.venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/python -m uvicorn app.main:app --reload
```

Au premier lancement, la base SQLite (`backend/var/afi.db`) est créée puis remplie avec les données de
démonstration.

| Adresse | Contenu |
|---|---|
| http://127.0.0.1:8000/carte/ | Carte des zones et assistante **Dalila** (public) |
| http://127.0.0.1:8000/supervision/ | **Supervision de Dalila** pour les agents AFI (compte `demo-agent-afi`) |
| http://127.0.0.1:8000/static/marches/index.html | Espace interne **Marchés publics** (connexion par compte de démo) |
| http://127.0.0.1:8000/docs | Documentation OpenAPI de toutes les routes |

### Comptes de démonstration (jetons porteurs)

| Jeton | Rôle | Accès |
|---|---|---|
| `demo-agent-afi` | Agent AFI | Supervision de l'apprentissage, sources, ontologie, journal d'audit |
| `demo-acheteur` | Service des marchés (DAF, DT ; confidentialité 2) | Passation |
| `demo-chef-projet` | Direction technique (DT ; confidentialité 1) | Suivi |
| `demo-finances` | Direction financière | Suivi |
| `demo-commission-eval` | Commission d'évaluation | Dossiers soumis à la commission |
| `demo-juriste` | Administrateur juridique | Validation des règles et des textes |
| `demo-dg` | Direction Générale | Tableau de bord consolidé, audit |
| `demo-admin` | Administrateur | Configuration |

Ces jetons sont publics : ils ne fonctionnent qu'en mode démo. En production (`AFI_AUTH_MODE=oidc`), les
agents se connectent par le SSO de l'AFI avec authentification à plusieurs facteurs, et l'application refuse de
démarrer si les jetons de démonstration restent actifs hors mode démo. Voir
[docs/exploitation.md](docs/exploitation.md).

### Tests

```bash
cd backend
.venv\Scripts\python -m pytest -q        # Windows (Linux : .venv/bin/python)
```

436 tests : 200 pour Dalila, 14 pour sa voix hébergée, 98 pour Marchés publics, 33 pour la sécurité
d'exploitation (SSO, HTTPS, sauvegardes), 20 pour les scénarios de conversation du guide d'évaluation et 71 pour
l'agent IA. Ces derniers utilisent un modèle simulé et couvrent l'orchestration, les garde-fous, le repli,
l'analyse de documents et les missions autonomes (planification, actions, décision humaine, reprise, veille). Le test d'aller-retour avec les vrais modèles vocaux ne s'exécute que
si `AFI_TEST_MODELES_VOIX` désigne leur dossier. Voir [docs/recette.md](docs/recette.md), qui fait le lien
entre chaque critère de recette du cahier de conception et le test qui le vérifie.

### Activer l'agent IA (modèle local, gratuit)

1. Installer [Ollama](https://ollama.com) (Windows : `winget install Ollama.Ollama`), puis télécharger le modèle
   (2,5 Go) : `ollama pull qwen3:4b-instruct`.
2. Dans `backend/.env` : `AFI_LLM_PROVIDER=ollama`, `AFI_LLM_MODEL=qwen3:4b-instruct`, `AFI_LLM_TIMEOUT_S=30`.
3. Redémarrer le serveur. Le modèle est chargé en arrière-plan au démarrage. Les écrans affichent le badge
   « IA : qwen3:4b-instruct · local », et sous chaque réponse un volet « 🤖 Agent IA » liste les outils appelés,
   leurs arguments et leurs résultats.

Sur un portable avec un GPU de 4 Go, une question à trois volets prend de 10 à 20 s. La première question après
le démarrage peut prendre jusqu'à une minute, le temps de charger le modèle. Au-delà de 30 s, ou si le modèle
est absent, la réponse vient des règles seules. Un service compatible OpenAI (Groq, Gemini, OpenRouter…) peut
remplacer le modèle local : `AFI_LLM_PROVIDER=openai`, `AFI_LLM_BASE_URL`, `AFI_LLM_MODEL`, et la clé dans
`AFI_LLM_API_KEY`, variable d'environnement du serveur, jamais dans le dépôt. Voir
[docs/architecture.md](docs/architecture.md#agent-ia-à-outils).

### Supervision de Dalila

L'écran `/supervision/` permet aux agents AFI de piloter Dalila sans toucher au code. Il compte sept onglets :

- **Tableau de bord** : échanges, taux de compréhension global et par langue (dialectes distingués), temps de
  réponse, avis des visiteurs, points d'attention.
- **Demandes des investisseurs** : projets confiés à Dalila en mode agent. L'agent AFI lit le dossier préparé,
  accepte le rendez-vous (avec un message au visiteur) ou ne le retient pas ; la mission reprend alors et
  informe le visiteur dans son fil de discussion.
- **Apprentissage** : termes inconnus avec leurs exemples anonymisés. L'agent les rattache à un concept, lance
  les contrôles (aperçu sans publication), publie si tout est conforme, rejette ou annule une publication.
  Chaque geste est journalisé.
- **Questions incomprises** : questions non comprises, après masquage, filtrables par langue.
- **Sources** : activation, relecture, ajout, versions, copie conservée, alertes d'injection.
- **Ontologie** : version, contrôle de cohérence OWL RL, téléchargement Turtle, console SPARQL en lecture seule
  avec des requêtes d'exemple.
- **Journal** : actions Dalila et vérification de l'intégrité de la chaîne d'audit.

Un compte sans habilitation voit « Accès refusé ». Le serveur vérifie chaque appel, et l'écran se contente de
masquer ce qui n'est pas permis.

### Mise en production

[docs/exploitation.md](docs/exploitation.md) décrit les éléments d'exploitation :

- **HTTPS** derrière nginx, avec les en-têtes de sécurité posés par l'application : HSTS, politique de sécurité
  du contenu (CSP) stricte, Leaflet chargé avec contrôle d'intégrité.
- **SSO de l'AFI avec MFA** par OpenID Connect (Entra ID, AD FS, Keycloak…). Rôles, directions et niveau de
  confidentialité viennent des groupes de l'annuaire. La session est portée par un cookie `HttpOnly`, avec un
  jeton anti-CSRF.
- **Sauvegardes** quotidiennes chiffrées de la base et du journal d'audit, vérifiables, restaurables dans une
  base vide, avec contrôle du journal par des ancres.
- **Voix hébergée** de Dalila, facultative : dictée (Whisper) et lecture (Piper) sur le serveur de l'AFI, sans
  service tiers et sans conservation de l'audio. Elle s'installe avec `requirements-voix.txt` et des modèles
  téléchargés une fois.

Les fichiers de déploiement sont dans `deploy/` : configuration nginx, service systemd et minuterie de
sauvegarde.

---

## Dalila en bref

- **Contrat** : `POST /carte/chatbot` avec `{message, history, lang, contexte}` en entrée et
  `{message, log_id, source, action, …}` en sortie. Les réponses contiennent des balises
  `[[ZONE:id:nom]]`, `[[LOT:id:réf]]`, `[[CHOIX:texte]]` et `[[PDF:url:libellé]]`, que la carte rend cliquables.
- **Recherche de lots** par lieu, surface (valeur, intervalle, hectares), budget, prix au m² et proximité
  (port, aéroport, autoroute, gare). Dalila propose les lots disponibles ou aux enchères ; les lots réservés
  restent visibles sur la carte. Chaque lot est accompagné de la raison de sa recommandation. Les critères sont
  assouplis progressivement, et cet assouplissement est annoncé.
- **Filtres de la carte** : activité, surface, prix au m², budget et statut. Ils appliquent les règles de la
  recherche de Dalila : un lot sans prix ne passe pas un critère de prix, et une zone dont le cahier des charges
  interdit l'activité est écartée. Une zone sans cahier des charges dans la base est marquée « activité à
  confirmer ». Les zones et lots hors filtres sont grisés. Le résumé indique combien de lots sont réservés, et
  « Demander à Dalila » transmet les mêmes critères à l'assistante.
- **Compatibilité** avec le cahier des charges et le voisinage (activités nuisantes ou sensibles), avec des zones
  alternatives.
- **Avantages** : estimation de l'aide au développement régional avec un exemple chiffré. Les paramètres sont à
  valider par l'APII.
- **Orientation** vers l'AFI, l'APII, l'APIA, la TIA et la FIPA.
- **Les 8 procédures AFI** : conditions, pièces, frais, lieu de dépôt, source et lien. Une information absente
  est **dite** comme telle, jamais inventée. Les étapes « 1) … 2) … » des fiches sont présentées numérotées.
- **Conversation** : une recherche incomplète demande ce qui manque (superficie, budget, activité) ;
  « non, plutôt 2 000 m² » corrige la recherche en gardant le lieu ; « en détail », « synthèse courte » ou
  « sous forme de tableau » change la forme de la dernière réponse ; une question hors du domaine (calcul,
  culture générale) reçoit un refus poli avec un rappel de ce que Dalila sait faire.
- **Projet confié (agent autonome)** : « je veux une usine textile d'environ 2 000 m² à Sousse ou Monastir,
  400 000 DT : trouve-moi le meilleur terrain et prépare mon dossier ». Dalila planifie et cherche dans chaque
  lieu, vérifie le cahier des charges, compare zones et avantages. Elle constitue ensuite le **dossier
  investisseur** : lots présélectionnés avec leurs écarts aux critères, compatibilité, avantages, pièces et lieu
  de dépôt. Enfin elle **demande un rendez-vous** au service commercial et attend sa réponse, donnée dans la
  supervision, avant d'informer le visiteur. Le visiteur suit chaque étape dans le widget. Garde-fous :
  - les critères du visiteur s'appliquent d'office ;
  - « dans le budget », « surface conforme » et « activité autorisée » sont calculés, pas déduits par le modèle ;
  - un lot réservé n'est jamais proposé ;
  - Dalila ne réserve ni ne vend rien.

  Le mode est déclenché par une demande de ce type dans le chat (`POST /api/dalila/missions`). Le bouton
  « Confier mon projet à Dalila » place un exemple dans la zone de saisie.
- **Étude de projet** en 10 questions, qui produit un rapport PDF en français, anglais ou arabe.
- **Langues** : détection du dialecte et de l'arabizi, et alternance de langues dans un même message. La réponse
  est donnée dans la langue et l'écriture du visiteur, secteurs, gouvernorats et organismes compris. L'arabe
  s'affiche de droite à gauche. Les noms de zones ne sont jamais traduits. Les formulations dialectales restent
  à faire relire par des locuteurs natifs.
- **Voix** : dictée et lecture vocale, après consentement, au choix par le navigateur (par défaut) ou sur le
  serveur de l'AFI (`AFI_VOICE_MODE=heberge`, sans service tiers). Aucun audio n'est conservé. Le texte dicté
  est relu par l'investisseur avant l'envoi. Un dialecte sans voix disponible est lu en arabe standard, et
  l'interface le signale.
- **Ontologie** OWL 2 / RDF (Turtle, SPARQL 1.1 en lecture seule) en 9 familles de concepts, avec des synonymes
  étiquetés par langue (`aeb-Latn` pour le tunisien en arabizi, `arq` pour l'algérien, `ayl` pour le libyen…).
- **Apprentissage contrôlé** : seuls des synonymes sont appris, jamais un prix, une disponibilité ou une règle.
  Un synonyme n'est publié qu'après au moins 3 conversations distinctes, l'appui d'une source ou des données AFI,
  un contrôle de non-régression multilingue et l'anonymisation. Chaque décision est journalisée et peut être
  annulée.
- **Sources configurées** (URL et PDF) : elles sont traitées comme des données, jamais comme des consignes. Les
  injections sont neutralisées, chaque lecture est versionnée, la dernière copie valide est conservée en cas
  d'échec, et la relecture est hebdomadaire (`python -m app.dalila.sources`).

## Marchés publics en bref

- **Trois assistants** (Passation, Suivi, Direction Générale) qui répondent selon le rôle, la direction, le marché
  et le niveau de confidentialité de l'utilisateur, en français, en arabe, en tunisien et en anglais.
- **Conversation suivie** : « ce même marché », besoin en cours de préparation et corrections (« quantité
  50 → 80 ») sont repris au tour suivant ; le contexte est renvoyé par l'interface et revalidé, sans aucun droit
  attaché. Formes « en détail », « synthèse courte », « sous forme de tableau » ; bouton « Nouvelle conversation » ;
  dictée (vocabulaire des marchés publics en mode hébergé).
- **Préparation d'un besoin** (« acquérir 50 ordinateurs ») : catégorie, seuil et procédure dès que le montant est
  connu, informations manquantes, ligne du plan prévisionnel, étapes de la passation
  (`rules/etapes_marches.yaml`, à valider).
- **Suivi** : prochaines étapes d'un marché avec les échéances urgentes ; analyse d'avancement (« 40 % réalisé
  pour 65 % du délai » : écart, rythme, projection, effort de rattrapage, pénalités projetées, seuils indicatifs).
- **Direction Générale** : marchés les plus critiques classés avec leurs motifs et actions recommandées, et
  synthèse en cinq parties.
- **Analyse de document** (Passation) : un cahier des charges, un avis ou une offre (PDF avec texte, ou texte
  collé) ; le modèle extrait huit informations (objet, nature, montant, délai, date limite, pénalités, caution,
  pièces) avec une citation du document. Le serveur vérifie chaque citation et écarte ce qu'il ne retrouve pas,
  puis les règles signalent les écarts : seuil, taux et plafond de pénalités différents de la note AFI, pièces
  usuelles absentes. Les consignes cachées dans le document sont retirées avant l'envoi au modèle. Sans modèle,
  une extraction par motifs prend le relais (`POST /api/marches/documents/analyser`).
- **Agent autonome** (onglet « 🤖 Agent autonome », ou une demande d'action dans le chat : « traite le retard du
  marché AO-2026-01 »). L'agent planifie, lit l'état du marché et calcule les pénalités, puis il **agit** :
  - il crée une tâche pour la direction concernée ;
  - il prépare la mise en demeure, qui reste un projet de courrier ;
  - il alerte ;
  - il **demande la décision** à l'organe habilité (« appliquer les pénalités » à la DG), puis s'arrête.

  La décision se prend dans la boîte « Actions de l'agent ». La mission reprend alors et exécute la suite, par
  exemple la tâche de retenue pour la direction financière. La **veille quotidienne**
  (`AFI_AGENT_VEILLE_HEURE`, ou le bouton de la DG) passe le portefeuille en revue sans intervention humaine.
  Les décisions réservées ne sont jamais prises par l'agent. Chaque action est inscrite au journal d'audit sous
  l'acteur `agent:<utilisateur>` (`/api/marches/agent/…`).
- **Hors périmètre** : une question sans rapport (calcul, culture générale) reçoit un refus poli avec le rappel du
  domaine de l'assistant.
- **Moteurs déterministes** de seuils et de délais (jours fériés, suspensions, prorogations), règles versionnées
  dans `backend/app/marches/rules/`. Chaque réponse juridique cite l'article, la version et le lien, ou indique
  « article à confirmer ».
- **Hiérarchie des sources** : JORT, puis ONMP/HAICOP, puis notes AFI, puis contrat, puis recommandation.
- **Actions interdites**, refusées et journalisées : éliminer une offre, attribuer, approuver ou signer, notifier,
  payer, changer une règle. L'assistant propose à la place de **préparer** un projet soumis à l'organe habilité.
- **Pénalités de retard** selon la note AFI : retard × taux du contrat (1/400, 1/600, 1/1000…) × montant hors
  TVA, plafonnées à 5 % du montant final hors TVA. Le calcul est détaillé ; sans montant HT ou sans taux, l'outil
  dit ce qui manque au lieu d'estimer. Règle `P-RETARD` dans `rules/penalites.yaml`, à valider par le juriste.
- **Plan prévisionnel de passation** : import d'un fichier privé
  (`python -m app.marches.import_plan data/private/plan_2026.yaml`), suivi des neuf jalons par ligne,
  glissements dans les vues Passation et DG (`GET /api/marches/plan`). Une ligne sans avancement enregistré est
  « à renseigner », jamais « en retard ». Voir [docs/donnees-et-import.md](docs/donnees-et-import.md).
- **Journal d'audit** en ajout seul, chaîné par SHA-256. Des déclencheurs SQL bloquent toute modification ou
  suppression. Vérification : `GET /api/audit/verify`.

---

## Configuration

Copier `backend/.env.example` vers `backend/.env` puis l'adapter. Le fichier `.env` n'est jamais versionné.

| Variable | Défaut | Rôle |
|---|---|---|
| `AFI_DATABASE_URL` | SQLite `backend/var/afi.db` | Pour MariaDB : `mysql+pymysql://user:pass@host/afi` |
| `AFI_DEMO_MODE` | `true` | Authentification et documentation de démonstration |
| `AFI_LLM_PROVIDER` | `none` | `none` (100 % déterministe), `ollama` (modèle local), `openai` (service compatible OpenAI) ou `anthropic` |
| `AFI_LLM_MODEL` | selon le fournisseur | `qwen3:4b-instruct` (Ollama), `claude-opus-5-5` (Anthropic) ; obligatoire pour `openai` |
| `AFI_LLM_BASE_URL` | `http://127.0.0.1:11434` (Ollama) | Adresse du serveur de modèle (`…/v1` pour un service compatible OpenAI) |
| `AFI_LLM_API_KEY` | — | Clé du service compatible OpenAI (environnement du serveur uniquement, jamais affichée) |
| `AFI_LLM_AGENT` | `true` | Agent à outils actif dès qu'un modèle est joignable |
| `AFI_LLM_TIMEOUT_S` | `20` | Délai de l'agent (au moins 30 s), au-delà : réponse des règles |
| `AFI_LLM_REFORMULATE` | `false` | Reformulation des réponses, sous garde-fou factuel |
| `AFI_AGENT_VEILLE_HEURE` | — | Heure de la veille autonome quotidienne des marchés (`07:30`) ; vide : désactivée |
| `AFI_MAX_QUESTION_CHARS` | `500` | Longueur maximale d'une question |
| `AFI_MAX_HISTORY` | `20` | Nombre de messages d'historique pris en compte |
| `AFI_LEARNING_MIN_SESSIONS` | `3` | Conversations distinctes exigées avant d'apprendre un synonyme |
| `AFI_SOURCE_REFRESH_DAYS` | `7` | Périodicité de relecture des sources |
| `AFI_AUTH_MODE` | `demo` | `demo` (jetons publics, exige `AFI_DEMO_MODE=true`) ou `oidc` (SSO de l'AFI) |
| `AFI_PUBLIC_URL` | — | Adresse publique HTTPS, obligatoire avec le SSO |
| `AFI_OIDC_*` | — | Fournisseur d'identité, correspondance des groupes et exigence de MFA ([exploitation](docs/exploitation.md)) |
| `AFI_SESSION_HOURS` / `AFI_SESSION_IDLE_MINUTES` | `8` / `30` | Durée maximale de session et déconnexion après inactivité |
| `AFI_BACKUP_DIR` / `AFI_BACKUP_KEEP` / `AFI_BACKUP_KEY` | `backend/var/sauvegardes` / `14` / — | Sauvegardes chiffrées |
| `AFI_VOICE_MODE` | `navigateur` | `navigateur` (Web Speech) ou `heberge` (dictée et lecture sur le serveur de l'AFI) |
| `AFI_STT_MODEL` / `AFI_TTS_VOIX` | — | Dossier du modèle Whisper ; voix Piper par langue (`fr=…onnx;ar=…onnx`) ([exploitation](docs/exploitation.md)) |
| `AFI_VOICE_MAX_SECONDS` / `AFI_VOICE_MAX_BYTES` / `AFI_VOICE_WORKERS` | `30` / `1500000` / `2` | Durée et taille d'une dictée ; calculs vocaux simultanés par worker |

Les questions sont **anonymisées avant tout envoi** au modèle, même local, et le contenu des sources externes est
transmis encadré comme document non fiable. Avec `anthropic`, le serveur bascule automatiquement sur un modèle
de secours en cas de surcharge (`fallbacks: "default"`).

## Documentation

- [docs/architecture.md](docs/architecture.md) — composants, flux d'une question, choix justifiés, ajout d'un
  assistant ou d'une règle, sécurité
- [docs/donnees-et-import.md](docs/donnees-et-import.md) — schéma, remplacement des données de démo par afi.sql,
  import du plan prévisionnel de passation
- [docs/exploitation.md](docs/exploitation.md) — HTTPS, SSO/MFA, sauvegarde et restauration, voix hébergée,
  liste de contrôle
- [docs/deploiement-vercel.md](docs/deploiement-vercel.md) — démonstration en ligne sur Vercel (données de
  démonstration seulement) et ses limites
- [docs/recette.md](docs/recette.md) — critères de recette et tests associés
- [docs/demonstration-jury.md](docs/demonstration-jury.md) — déroulé de démonstration, critère par critère du
  guide d'évaluation
- [docs/limites-et-backlog.md](docs/limites-et-backlog.md) — limites connues, points à valider par l'AFI, suite
- [docs/licences-et-couts.md](docs/licences-et-couts.md) — dépendances, licences, coûts d'exploitation

## Arborescence

```
backend/
  app/core/      sécurité transverse : configuration, base, audit chaîné, RBAC, SSO/sessions, en-têtes HTTP,
                 sauvegardes, données personnelles, injection, LLM (Ollama, compatible OpenAI, Anthropic),
                 boucle d'agent à outils (agent_loop.py), moteur de missions autonomes (mission.py)
  app/dalila/    langue, compréhension, outils, rendu multilingue, ontologie, apprentissage, sources, étude PDF, API,
                 agent IA (orchestrateur.py), projet confié (mission_dalila.py, mission_api.py)
  app/marches/   règles, moteurs de seuils et de délais, garde-fou, référentiel juridique, assistants, agent IA
                 (agent_ia.py), analyse de document (analyse_document.py), agent autonome (mission_agent.py,
                 mission_api.py), API
  data/          comptes de démo, jeu de non-régression de la compréhension
  tests/         tests de recette (pytest)
frontend/
  carte/         carte Leaflet et widget Dalila
  supervision/   supervision de Dalila (agents AFI)
  marches/       espace interne Marchés publics (et cahier des charges d'exemple, fictif)
deploy/          nginx (HTTPS), service systemd, sauvegarde quotidienne
index.py         point d'entrée de la démonstration en ligne sur Vercel (avec requirements.txt, .vercelignore)
```
